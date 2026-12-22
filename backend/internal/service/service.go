// Package service runs the six checkout services of one arm as separate
// loopback HTTP listeners with independent FIFO queues and worker pools.
package service

import (
	"bytes"
	"context"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"hash/fnv"
	"io"
	"math"
	"net"
	"net/http"
	"net/http/httptrace"
	"os"
	"path/filepath"
	"sync"
	"sync/atomic"
	"time"

	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/propagation"
	"go.opentelemetry.io/otel/trace"

	"reflow/internal/telemetry"
)

var Names = [6]string{"gateway", "checkout", "inventory", "payment", "stockdb", "ledger"}

// Profile holds bench-only hidden regimes. The planner and analyzer never see it.
type Profile struct {
	LedgerStall bool
	Mixed       bool
	Tail        bool
	TailSeed    uint32
}

// Spec is the exogenous design of one arm: schedule, per-call uniforms and settings.
type Tuning struct {
	Drop    bool `json:"drop"`
	Timeout int  `json:"timeout"`
	Retries int  `json:"retries"`
	Jitter  bool `json:"jitter"`
	Queue   int  `json:"queue"`
	Pay     int  `json:"pay"`
	Stock   int  `json:"stock"`
	Ledger  int  `json:"ledger"`
}

func (t Tuning) Valid() bool {
	return t.Timeout >= 60 && t.Timeout <= 440 && t.Timeout%20 == 0 &&
		t.Retries >= 0 && t.Retries <= 3 && t.Queue >= 1 && t.Queue <= 12 &&
		t.Pay >= 4 && t.Pay <= 12 && t.Stock >= 3 && t.Stock <= 9 && t.Ledger >= 2 && t.Ledger <= 6
}

type Spec struct {
	Tuning   *Tuning            `json:"tuning,omitempty"`
	Run      string             `json:"run"`
	Arm      string             `json:"arm"`
	Mask     int                `json:"mask"`
	Deadline int                `json:"deadline"`
	Payment  int                `json:"payment"`
	Stock    int                `json:"stock"`
	Failure  int                `json:"failure"`
	Schedule []int              `json:"schedule"`
	Draws    [][6][4][2]float64 `json:"service"`
	Jitter   [][2]float64       `json:"jitter"`
	Tracing  bool               `json:"tracing"`
	Spans    bool               `json:"spans"`
}

func Capacities(mask int) [6]int {
	c := [6]int{6, 8, 5, 4, 3, 2}
	if mask&8 != 0 {
		c[3] = 8
	}
	if mask&16 != 0 {
		c[4] = 6
	}
	if mask&32 != 0 {
		c[5] = 4
	}
	return c
}

func Wave(ms int64) int {
	switch {
	case ms >= 4000 && ms < 10000:
		return 0
	case ms >= 14000 && ms < 20000:
		return 1
	}
	return -1
}

type Call struct {
	ID       int   `json:"id"`
	Attempt  int   `json:"attempt"`
	Branch   int   `json:"branch"`
	Until    int64 `json:"until"`
	Deadline int64 `json:"deadline"`
	Sched    int64 `json:"sched"`
}

type Reply struct {
	OK     bool   `json:"ok"`
	Status string `json:"status"`
}

// Work is one server-side unit of local work, in monotonic microseconds.
type Work struct {
	Kind      string  `json:"kind"`
	ID        int     `json:"id"`
	Node      int     `json:"node"`
	Branch    int     `json:"branch"`
	Attempt   int     `json:"attempt"`
	Trace     string  `json:"trace"`
	Span      string  `json:"span"`
	Parent    string  `json:"parent"`
	Sched     int64   `json:"sched"`
	Arrival   int64   `json:"arrival"`
	Queued    int64   `json:"queued"`
	Start     int64   `json:"start"`
	End       int64   `json:"end"`
	Until     int64   `json:"until"`
	Demand    int64   `json:"demand"`
	Responded int64   `json:"responded"`
	Status    string  `json:"status"`
	Reply     string  `json:"reply"`
	Depth     int     `json:"depth"`
	Commit    *string `json:"commit"`
	Late      bool    `json:"late"`
}

// CallRec is the caller's view of one RPC, including responses observed after the caller stopped waiting.
type CallRec struct {
	Kind     string `json:"kind"`
	ID       int    `json:"id"`
	From     int    `json:"from"`
	To       int    `json:"to"`
	Branch   int    `json:"branch"`
	Attempt  int    `json:"attempt"`
	Trace    string `json:"trace"`
	Span     string `json:"span"`
	Parent   string `json:"parent"`
	Issued   int64  `json:"issued"`
	Until    int64  `json:"until"`
	Observed int64  `json:"observed"`
	Reply    string `json:"reply"`
	Outcome  string `json:"outcome"`
}

type result struct {
	status             string
	queued, start, end int64
	demand             int64
	depth              int
	commit             *string
}

type item struct {
	id, attempt int
	expire      int64
	queued      int64
	depth       int
	done        chan result
}

type node struct {
	idx       int
	mu        sync.Mutex
	slots     int
	busy      int
	limit     int
	q         []*item
	head      int
	peakBusy  int
	peakQueue int
	processed int64
	rejected  int64
	skipped   int64
	errors    int64
	busyUs    int64
	orphanUs  int64
	late      int64
}

func (n *node) waiting() int { return len(n.q) - n.head }

// Lab is one arm: six listeners, their clients and shared state.
type Lab struct {
	Spec     *Spec
	Profile  Profile
	Clock    *telemetry.Clock
	Tr       *telemetry.Tracer
	SpanSink *telemetry.Sink
	nodes    [6]*node
	servers  [6]*http.Server
	URLs     [6]string
	clients  [6]*http.Client
	Inflight atomic.Int64
	Attempts atomic.Int64
	reused   [7]atomic.Int64
	dialed   [7]atomic.Int64
	unitsMs  float64 // mixed-regime JSON/data units per ms; fixed by SetUnits or measured once per arm
	ledgerMu sync.Mutex
	ledger   map[string]int
	commits  int64
	dupes    int64
	stockMu  sync.Mutex
	stock    [64][2]int64
}

// Socks maps a host name to a Unix-domain socket path when the arm uses -net unix.
var Socks = map[string]string{}

func Transport() *http.Transport {
	d := &net.Dialer{Timeout: 5 * time.Second, KeepAlive: 30 * time.Second}
	return &http.Transport{
		Proxy: nil,
		DialContext: func(ctx context.Context, network, addr string) (net.Conn, error) {
			host, _, _ := net.SplitHostPort(addr)
			if p, ok := Socks[host]; ok {
				return d.DialContext(ctx, "unix", p)
			}
			return d.DialContext(ctx, network, addr)
		},
		MaxIdleConns:        0,
		MaxIdleConnsPerHost: 8192,
		MaxConnsPerHost:     0,
		IdleConnTimeout:     5 * time.Minute,
		DisableCompression:  true,
		ForceAttemptHTTP2:   false,
	}
}

func New(spec *Spec, prof Profile, tr *telemetry.Tracer, spans *telemetry.Sink) *Lab {
	l := &Lab{Spec: spec, Profile: prof, Tr: tr, SpanSink: spans, ledger: map[string]int{}}
	caps := Capacities(spec.Mask)
	queue := 6
	if t := spec.Tuning; t != nil {
		caps[3], caps[4], caps[5], queue = t.Pay, t.Stock, t.Ledger, t.Queue
	}
	for i := range l.nodes {
		limit := -1
		if i >= 2 {
			limit = queue * caps[i]
		}
		l.nodes[i] = &node{idx: i, slots: caps[i], limit: limit}
		l.clients[i] = &http.Client{Transport: Transport()}
	}
	for i := 0; i < 64; i++ {
		l.stock[i] = [2]int64{1_000_000, 0}
	}
	return l
}

// Start binds six listeners: TCP on 127.0.0.1 with OS-assigned ports, or Unix-domain sockets in sockDir.
func (l *Lab) Start(network, sockDir string) error {
	for i := range l.nodes {
		var ln net.Listener
		var err error
		if network == "unix" {
			path := filepath.Join(sockDir, Names[i]+".sock")
			os.Remove(path)
			ln, err = net.Listen("unix", path)
			Socks[Names[i]] = path
		} else {
			ln, err = net.Listen("tcp", "127.0.0.1:0")
		}
		if err != nil {
			return err
		}
		mux := http.NewServeMux()
		mux.HandleFunc("POST /work", l.handle(i))
		mux.HandleFunc("GET /warm", func(w http.ResponseWriter, r *http.Request) {
			time.Sleep(25 * time.Millisecond)
			w.Write([]byte("{}"))
		})
		srv := &http.Server{Handler: mux, ReadHeaderTimeout: 30 * time.Second}
		l.servers[i] = srv
		if network == "unix" {
			l.URLs[i] = "http://" + Names[i] + ":80"
		} else {
			l.URLs[i] = "http://" + ln.Addr().String()
		}
		go srv.Serve(ln)
	}
	return nil
}

func (l *Lab) Stop() {
	for _, s := range l.servers {
		if s != nil {
			s.Close()
		}
	}
}

// Warm opens the given number of concurrent connections on every edge, then drains.
func (l *Lab) Warm(gateway *http.Client, conns [6]int) {
	edges := []struct {
		c  *http.Client
		to int
		k  int
	}{{gateway, 0, conns[0]}, {l.clients[0], 1, conns[1]}, {l.clients[1], 2, conns[2]}, {l.clients[1], 3, conns[3]}, {l.clients[2], 4, conns[4]}, {l.clients[3], 5, conns[5]}}
	var wg sync.WaitGroup
	for _, e := range edges {
		for k := 0; k < e.k; k++ {
			wg.Add(1)
			go func(c *http.Client, url string) {
				defer wg.Done()
				res, err := c.Get(url + "/warm")
				if err == nil {
					io.Copy(io.Discard, res.Body)
					res.Body.Close()
				}
			}(e.c, l.URLs[e.to])
		}
	}
	wg.Wait()
	l.calibrate()
	for i := range l.reused {
		l.reused[i].Store(0)
		l.dialed[i].Store(0)
	}
}

// SetUnits fixes the mixed-regime work rate so paired arms execute the same work for the same demand.
func (l *Lab) SetUnits(perMs float64) { l.unitsMs = perMs }

// calibrate measures single-goroutine JSON/data units per millisecond for the mixed regime.
func (l *Lab) calibrate() {
	if !l.Profile.Mixed || l.unitsMs > 0 {
		return // a fixed rate (-units) keeps both arms of a pair on the same instruction count
	}
	t := time.Now()
	burn(3000, 7)
	l.unitsMs = 3000 / (float64(time.Since(t).Microseconds()) / 1000)
}

type doc struct {
	Order int              `json:"order"`
	SKU   int              `json:"sku"`
	Lines []map[string]any `json:"lines"`
	Note  string           `json:"note"`
}

// burn performs real JSON encode/decode and table updates.
func burn(units int, seed int) int {
	table := map[int]int{}
	d := doc{Order: seed, SKU: seed % 64, Lines: []map[string]any{{"sku": seed % 64, "qty": 1, "price": 1999}, {"sku": (seed + 7) % 64, "qty": 2, "price": 499}}, Note: "reflow checkout line items"}
	var out doc
	for i := 0; i < units; i++ {
		b, _ := json.Marshal(d)
		json.Unmarshal(b, &out)
		table[out.SKU+i%3]++
		d.Order++
	}
	return len(table)
}

func mix(seed uint32, id, nodeIdx, attempt int) float64 {
	h := fnv.New64a()
	var b [16]byte
	binary.LittleEndian.PutUint32(b[0:], seed)
	binary.LittleEndian.PutUint32(b[4:], uint32(id))
	binary.LittleEndian.PutUint32(b[8:], uint32(nodeIdx))
	binary.LittleEndian.PutUint32(b[12:], uint32(attempt))
	h.Write(b[:])
	x := h.Sum64()
	x ^= x >> 33
	x *= 0xff51afd7ed558ccd
	x ^= x >> 33
	return float64(x>>11) / float64(1<<53)
}

// demand returns the planned service time in microseconds, from the shared uniform and the entry time.
func (l *Lab) demand(n, id, attempt int, queued int64) int64 {
	s := l.Spec
	means := [6]float64{7, 12, 20, 52, 32, 36}
	if Wave(queued/1000) >= 0 {
		means[3] = float64(s.Payment)
		means[4] = float64(s.Stock)
	}
	u := s.Draws[id][n][attempt][0]
	x := means[n] * (0.68 + 0.64*u)
	if l.Profile.Tail {
		if mix(l.Profile.TailSeed, id, n, attempt) < 0.05 {
			x *= 3
		} else {
			x *= 0.89473684
		}
	}
	ms := math.Max(1, math.Floor(x+0.5))
	return int64(ms) * 1000
}

func (l *Lab) submit(n int, id, attempt int, expire int64) result {
	nd := l.nodes[n]
	it := &item{id: id, attempt: attempt, expire: expire, done: make(chan result, 1)}
	nd.mu.Lock()
	it.queued = l.Clock.Us()
	it.depth = nd.waiting()
	if nd.busy < nd.slots {
		nd.busy++
		if nd.busy > nd.peakBusy {
			nd.peakBusy = nd.busy
		}
		nd.mu.Unlock()
		go l.run(nd, it)
	} else if nd.limit >= 0 && nd.waiting() >= nd.limit {
		nd.rejected++
		nd.mu.Unlock()
		return result{status: "rejected", queued: it.queued, start: it.queued, end: it.queued, depth: it.depth}
	} else {
		nd.q = append(nd.q, it)
		if w := nd.waiting(); w > nd.peakQueue {
			nd.peakQueue = w
		}
		nd.mu.Unlock()
	}
	return <-it.done
}

// run executes local work on one slot, then hands the slot to the next FIFO item.
func (l *Lab) run(nd *node, it *item) {
	for it != nil {
		start := l.Clock.Us()
		if (l.Spec.Mask&1 != 0 || (l.Spec.Tuning != nil && l.Spec.Tuning.Drop)) && start > it.expire {
			nd.mu.Lock()
			nd.skipped++
			nd.mu.Unlock()
			it.done <- result{status: "skipped", queued: it.queued, start: start, end: start, depth: it.depth}
		} else {
			d := l.demand(nd.idx, it.id, it.attempt, it.queued)
			if nd.idx == 5 && l.Profile.LedgerStall && (start/1000)%2000 < 150 {
				d += 70_000
			}
			if l.Profile.Mixed && l.unitsMs > 0 {
				burn(int(float64(d)/1000*0.35*l.unitsMs), it.id)
			}
			if w := l.Clock.Until(start + d); w > 0 {
				time.Sleep(w)
			}
			status := "ok"
			if (nd.idx == 2 || nd.idx == 3) && l.Spec.Draws[it.id][nd.idx][it.attempt][1] < float64(l.Spec.Failure)/100 {
				status = "error"
			}
			var commit *string
			switch nd.idx {
			case 4:
				l.stockMu.Lock()
				row := &l.stock[it.id%64]
				row[1]++
				l.stockMu.Unlock()
			case 5:
				key := fmt.Sprintf("%s/%s/%d", l.Spec.Run, l.Spec.Arm, it.id)
				l.ledgerMu.Lock()
				c := "commit"
				if l.ledger[key] > 0 {
					c = "duplicate"
					l.dupes++
				} else {
					l.commits++
				}
				l.ledger[key]++
				l.ledgerMu.Unlock()
				commit = &c
			}
			end := l.Clock.Us()
			nd.mu.Lock()
			nd.processed++
			nd.busyUs += end - start
			if o := end - max(start, it.expire); o > 0 {
				nd.orphanUs += o
				nd.late++
			}
			if status == "error" {
				nd.errors++
			}
			nd.mu.Unlock()
			it.done <- result{status: status, queued: it.queued, start: start, end: end, demand: d, depth: it.depth, commit: commit}
		}
		nd.mu.Lock()
		if nd.waiting() > 0 {
			it = nd.q[nd.head]
			nd.q[nd.head] = nil
			nd.head++
		} else {
			it = nil
			nd.busy--
		}
		nd.mu.Unlock()
	}
}

type posted struct {
	reply            Reply
	issued, observed int64
	trace, span      string
	parent           string
}

// post performs a real HTTP call with W3C trace context propagation and a detached context.
func (l *Lab) post(ctx context.Context, from, to int, c Call) posted {
	ctx, sp := l.Tr.Tracer.Start(ctx, "call "+Names[to], trace.WithSpanKind(trace.SpanKindClient),
		trace.WithAttributes(attribute.Int("order", c.ID), attribute.Int("attempt", c.Attempt)))
	defer sp.End()
	p := posted{}
	p.trace, p.span = telemetry.IDs(sp.SpanContext())
	body, _ := json.Marshal(c)
	req, _ := http.NewRequestWithContext(context.WithoutCancel(ctx), "POST", l.URLs[to]+"/work", bytes.NewReader(body))
	req.Header.Set("Content-Type", "application/json")
	l.Tr.Prop.Inject(ctx, propagation.HeaderCarrier(req.Header))
	req = l.Traced(req, from)
	p.issued = l.Clock.Us()
	res, err := l.clients[from].Do(req)
	if err != nil {
		p.observed = l.Clock.Us()
		p.reply = Reply{false, "transport"}
		return p
	}
	// Read to EOF so the keep-alive connection returns to the idle pool.
	b, err := io.ReadAll(res.Body)
	res.Body.Close()
	p.observed = l.Clock.Us()
	if err != nil || json.Unmarshal(b, &p.reply) != nil {
		p.reply = Reply{false, "transport"}
	}
	return p
}

// Traced counts new versus reused connections per calling side (index 6 is the load client).
func (l *Lab) Traced(req *http.Request, from int) *http.Request {
	tr := &httptrace.ClientTrace{GotConn: func(i httptrace.GotConnInfo) {
		if i.Reused {
			l.reused[from].Add(1)
		} else {
			l.dialed[from].Add(1)
		}
	}}
	return req.WithContext(httptrace.WithClientTrace(req.Context(), tr))
}

func (l *Lab) record(c Call, from, to int, p posted, parent, outcome string) {
	if !l.Spec.Spans {
		return
	}
	l.SpanSink.Put(CallRec{Kind: "call", ID: c.ID, From: from, To: to, Branch: c.Branch, Attempt: c.Attempt, Trace: p.trace, Span: p.span, Parent: parent,
		Issued: p.issued, Until: c.Until, Observed: p.observed, Reply: p.reply.Status, Outcome: outcome})
}

func (l *Lab) handle(n int) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		l.Inflight.Add(1)
		defer l.Inflight.Add(-1)
		arrival := l.Clock.Us()
		var c Call
		if err := json.NewDecoder(r.Body).Decode(&c); err != nil {
			http.Error(w, "bad body", 400)
			return
		}
		parentCtx := l.Tr.Prop.Extract(context.WithoutCancel(r.Context()), propagation.HeaderCarrier(r.Header))
		parent := trace.SpanContextFromContext(parentCtx).SpanID().String()
		ctx, sp := l.Tr.Tracer.Start(parentCtx, Names[n], trace.WithSpanKind(trace.SpanKindServer),
			trace.WithAttributes(attribute.Int("order", c.ID), attribute.Int("attempt", c.Attempt)))
		expire := c.Until
		if n < 2 {
			expire = c.Deadline
		}
		res := l.submit(n, c.ID, c.Attempt, expire)
		reply := Reply{false, res.status}
		if res.status == "ok" || res.status == "error" {
			switch n {
			case 0:
				p := l.post(ctx, 0, 1, c)
				l.record(c, 0, 1, p, spanID(sp), "returned")
				reply = p.reply
			case 1:
				reply = l.fanout(ctx, c, spanID(sp))
			case 2, 3:
				if res.status == "error" {
					reply = Reply{false, "error"}
				} else if (l.Spec.Mask&1 != 0 || (l.Spec.Tuning != nil && l.Spec.Tuning.Drop)) && l.Clock.Us() > c.Until {
					reply = Reply{false, "expired"}
				} else {
					p := l.post(ctx, n, n+2, c)
					l.record(c, n, n+2, p, spanID(sp), "returned")
					reply = p.reply
				}
			default:
				reply = Reply{true, "ok"}
			}
		}
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(reply)
		responded := l.Clock.Us()
		branch := -1
		if n >= 2 {
			branch = 2 + (n % 2)
		}
		sp.SetAttributes(attribute.String("status", res.status), attribute.String("reply", reply.Status))
		sp.End()
		if l.Spec.Spans {
			tid, sid := telemetry.IDs(sp.SpanContext())
			l.SpanSink.Put(Work{Kind: "work", ID: c.ID, Node: n, Branch: branch, Attempt: c.Attempt, Trace: tid, Span: sid, Parent: parent,
				Sched: c.Sched, Arrival: arrival, Queued: res.queued, Start: res.start, End: res.end, Until: expire, Demand: res.demand,
				Responded: responded, Status: res.status, Reply: reply.Status, Depth: res.depth, Commit: res.commit,
				Late: (res.status == "ok" || res.status == "error") && res.end > expire})
		}
	}
}

func spanID(sp trace.Span) string { return sp.SpanContext().SpanID().String() }

// fanout starts Inventory and Payment together and waits for both branch coordinators.
func (l *Lab) fanout(ctx context.Context, c Call, parent string) Reply {
	var wg sync.WaitGroup
	var ok [2]bool
	for i, b := range []int{2, 3} {
		wg.Add(1)
		go func() {
			defer wg.Done()
			ok[i] = l.branch(ctx, c, b, parent)
		}()
	}
	wg.Wait()
	if ok[0] && ok[1] {
		return Reply{true, "ok"}
	}
	return Reply{false, "failed"}
}

// branch settles exactly once. A response after its attempt deadline is recorded and ignored.
func (l *Lab) branch(ctx context.Context, c Call, b int, parent string) bool {
	timeout := int64(120_000)
	if l.Spec.Mask&2 != 0 {
		timeout = 320_000
	}
	maxRetry := 2
	if l.Spec.Mask&4 != 0 {
		maxRetry = 1
	}
	jitter := l.Spec.Mask&4 != 0
	if t := l.Spec.Tuning; t != nil {
		timeout, maxRetry, jitter = int64(t.Timeout)*1000, t.Retries, t.Jitter
	}
	for a := 0; ; a++ {
		now := l.Clock.Us()
		if now >= c.Deadline {
			return false
		}
		until := min(c.Deadline, now+timeout)
		call := Call{ID: c.ID, Attempt: a, Branch: b, Until: until, Deadline: c.Deadline, Sched: c.Sched}
		l.Attempts.Add(1)
		resp := make(chan posted, 1)
		decision := make(chan string, 1)
		l.Inflight.Add(1)
		go func() {
			defer l.Inflight.Add(-1)
			p := l.post(ctx, 1, b, call)
			resp <- p
			l.record(call, 1, b, p, parent, <-decision)
		}()
		timer := time.NewTimer(l.Clock.Until(until))
		ok := false
		outcome := "timeout"
		select {
		case p := <-resp:
			timer.Stop()
			if p.reply.OK && p.observed <= until {
				ok, outcome = true, "accepted"
			} else if p.reply.OK {
				outcome = "late"
			} else {
				outcome = p.reply.Status
			}
		case <-timer.C:
		}
		decision <- outcome
		if ok {
			return true
		}
		if a >= maxRetry {
			return false
		}
		delay := int64(5_000)
		if jitter {
			delay = int64(10+math.Floor(70*l.Spec.Jitter[c.ID][b-2])) * 1000
		}
		if l.Clock.Us()+delay >= c.Deadline {
			return false
		}
		time.Sleep(time.Duration(delay) * time.Microsecond)
	}
}

// Idle reports whether every queue is empty, every slot free and no handler in flight.
func (l *Lab) Idle() bool {
	if l.Inflight.Load() != 0 {
		return false
	}
	for _, nd := range l.nodes {
		nd.mu.Lock()
		b := nd.busy != 0 || nd.waiting() != 0
		nd.mu.Unlock()
		if b {
			return false
		}
	}
	return true
}

type QueueRec struct {
	T     int64  `json:"t"`
	Queue [6]int `json:"queue"`
	Busy  [6]int `json:"busy"`
	Slots [6]int `json:"slots"`
}

func (l *Lab) Sample(t int64) QueueRec {
	q := QueueRec{T: t}
	for i, nd := range l.nodes {
		nd.mu.Lock()
		q.Queue[i], q.Busy[i], q.Slots[i] = nd.waiting(), nd.busy, nd.slots
		nd.mu.Unlock()
	}
	return q
}

type NodeStats struct {
	Name      string `json:"name"`
	Slots     int    `json:"slots"`
	QueueCap  int    `json:"queueCap"`
	PeakBusy  int    `json:"peakBusy"`
	PeakQueue int    `json:"peakQueue"`
	Processed int64  `json:"processed"`
	Rejected  int64  `json:"rejected"`
	Skipped   int64  `json:"skipped"`
	Errors    int64  `json:"errors"`
	Late      int64  `json:"late"`
	BusyUs    int64  `json:"busyUs"`
	OrphanUs  int64  `json:"orphanUs"`
}

func (l *Lab) Stats() map[string]any {
	var ns []NodeStats
	for i, nd := range l.nodes {
		nd.mu.Lock()
		ns = append(ns, NodeStats{Names[i], nd.slots, nd.limit, nd.peakBusy, nd.peakQueue, nd.processed, nd.rejected, nd.skipped, nd.errors, nd.late, nd.busyUs, nd.orphanUs})
		nd.mu.Unlock()
	}
	var lookups int64
	for _, r := range l.stock {
		lookups += r[1]
	}
	var reused, dialed [7]int64
	for i := range reused {
		reused[i], dialed[i] = l.reused[i].Load(), l.dialed[i].Load()
	}
	return map[string]any{"connReused": reused, "connDialed": dialed, "nodes": ns, "ledgerCommits": l.commits, "ledgerDuplicates": l.dupes, "ledgerKeys": len(l.ledger),
		"stockLookups": lookups, "attempts": l.Attempts.Load(), "mixedUnitsPerMs": l.unitsMs}
}
