// Command obmesh is a client-side sidecar for the Online Boutique checkout path.
//
// It sits between checkoutservice and each dependency, forwards unary gRPC calls
// byte for byte, and adds the two things a service mesh adds: fault injection
// (Istio-style delay and abort, drawn at run time from its own random source) and
// traffic policies (response cache, hedging, retry, asynchronous delivery). The
// services themselves are unmodified; their own latency is whatever they take.
//
// Control API (HTTP): POST /config applies faults and policies and resets the
// cache, the call log and the clock; POST /dump?path=... writes the call log.
package main

import (
	"bufio"
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"hash/fnv"
	"log"
	"math"
	"math/rand"
	"net"
	"net/http"
	"os"
	"strings"
	"sync"
	"time"

	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/credentials/insecure"
	"google.golang.org/grpc/status"
)

// raw passes protobuf frames through without decoding them.
type raw struct{}

type frame struct{ b []byte }

func (raw) Marshal(v any) ([]byte, error) { return v.(*frame).b, nil }
func (raw) Unmarshal(data []byte, v any) error {
	v.(*frame).b = append([]byte(nil), data...)
	return nil
}
func (raw) Name() string { return "proto" }

// Fault is an Istio-style fault: each attempt is refused by this mesh with
// probability AbortP before anything is forwarded, otherwise delayed with
// probability DelayP by a lognormal amount.
type Fault struct {
	DelayP        float64 `json:"delay_p"`
	DelayMedianMs float64 `json:"delay_median_ms"`
	DelaySigma    float64 `json:"delay_sigma"`
	AbortP        float64 `json:"abort_p"`
}

// Policy lists the traffic policies, keyed by short method name.
type Policy struct {
	Cache []string           `json:"cache"`    // cache successful responses by request bytes
	Hedge map[string]float64 `json:"hedge_ms"` // send a second attempt after this many ms
	// Retry gives extra attempts only after this mesh refused the request before
	// forwarding it. An error from a forwarded attempt has an unknown outcome (the
	// service may have acted and the response been lost) and is returned as is,
	// whatever its status code.
	Retry map[string]int `json:"retry"`
	// Async acknowledges at once (the response must be google.protobuf.Empty) and
	// delivers from an in-memory goroutine: best effort, not durable, lost if the
	// mesh stops, and unordered with later calls.
	Async []string `json:"async"`
}

type Setting struct {
	Fault  Fault  `json:"fault"`
	Policy Policy `json:"policy"`
}

type Record struct {
	T        float64 `json:"t"` // ms since the last /config
	Route    string  `json:"route"`
	Method   string  `json:"method"`
	Ms       float64 `json:"ms"`
	Code     string  `json:"code"`
	Hit      bool    `json:"hit,omitempty"`
	Async    bool    `json:"async,omitempty"`
	Attempts int     `json:"attempts"`
	Hedged   bool    `json:"hedged,omitempty"`
	Aborts   int     `json:"aborts,omitempty"` // kept for schema 1 readers; equals PreDispatch
	// Schema 2. Every attempt is exactly one of: refused by this mesh before
	// forwarding, cancelled by the caller during its injected delay (never
	// forwarded), or forwarded to the service. Unknown counts forwarded attempts
	// that ended in an error: the service may have acted.
	PreDispatch int `json:"pre_dispatch_refusals"`
	Cancelled   int `json:"cancelled_before_dispatch"`
	Forwarded   int `json:"forwarded"`
	Unknown     int `json:"unknown_outcome"`
	DelayMs  float64 `json:"delay_ms,omitempty"`
	UpMs     float64 `json:"up_ms,omitempty"` // service time of the attempt that answered
}

type route struct {
	name string
	conn *grpc.ClientConn

	mu    sync.Mutex
	set   Setting
	rng   *rand.Rand
	cache map[string][]byte
}

type mesh struct {
	mu      sync.Mutex
	origin  time.Time
	records []Record
	pending sync.WaitGroup
	accepted int // asynchronous calls acknowledged to the caller
	sent     int // asynchronous deliveries that succeeded
	failed   int
	routes  map[string]*route
}

var m = &mesh{origin: time.Now(), routes: map[string]*route{}}

func since(t time.Time) float64 { return float64(time.Since(t).Nanoseconds()) / 1e6 }

func short(method string) string { return method[strings.LastIndex(method, "/")+1:] }

func has(list []string, s string) bool {
	for _, x := range list {
		if x == s {
			return true
		}
	}
	return false
}

// draw decides one attempt's fault.
func (r *route) draw() (abort bool, delay time.Duration) {
	r.mu.Lock()
	defer r.mu.Unlock()
	f := r.set.Fault
	u, v, z := r.rng.Float64(), r.rng.Float64(), r.rng.NormFloat64()
	if u < f.AbortP {
		return true, 0
	}
	if v < f.DelayP {
		ms := f.DelayMedianMs * math.Exp(f.DelaySigma*z)
		return false, time.Duration(ms * float64(time.Millisecond))
	}
	return false, 0
}

// schema versions the call log; 2 adds the dispatch counters.
const schema = 2

type result struct {
	b         []byte
	err       error
	aborted   bool // refused by this mesh before forwarding (every attempt, for a hedge)
	forwarded bool // reached r.conn.Invoke
	cancelled bool // caller gave up during the injected delay, before forwarding
	unknown   int  // forwarded attempts that ended in an error
	delayMs float64
	upMs    float64
}

func (r *route) attempt(ctx context.Context, method string, req []byte) result {
	abort, delay := r.draw()
	if abort {
		return result{err: status.Error(codes.Unavailable, "obmesh: injected connection refusal"), aborted: true}
	}
	res := result{delayMs: float64(delay) / 1e6}
	if delay > 0 {
		t := time.NewTimer(delay)
		select {
		case <-t.C:
		case <-ctx.Done():
			t.Stop()
			res.err = status.FromContextError(ctx.Err()).Err()
			res.cancelled = true
			return res
		}
	}
	var out frame
	t0 := time.Now()
	res.forwarded = true
	res.err = r.conn.Invoke(ctx, method, &frame{req}, &out)
	if res.err != nil {
		res.unknown = 1
	}
	res.upMs = since(t0)
	res.b = out.b
	return res
}

// hedged sends a second attempt if the first has not answered after h; the first
// success wins and the other attempt is cancelled.
func (r *route) hedged(ctx context.Context, method string, req []byte, h time.Duration, rec *Record) result {
	ctx, cancel := context.WithCancel(ctx)
	defer cancel()
	ch := make(chan result, 2)
	go func() { ch <- r.attempt(ctx, method, req) }()
	out, launched := 1, 1
	timer := time.NewTimer(h)
	defer timer.Stop()
	var last result
	allRefused, forwarded, unknown := true, false, 0
	for out > 0 {
		select {
		case res := <-ch:
			out--
			count(rec, res)
			allRefused = allRefused && res.aborted
			forwarded = forwarded || res.forwarded
			unknown += res.unknown
			if res.err == nil {
				// Cancel the other attempt and count it: it may have been forwarded.
				cancel()
				for ; out > 0; out-- {
					count(rec, <-ch)
				}
				return res
			}
			last = res
			last.aborted, last.forwarded, last.unknown = allRefused, forwarded, unknown
			if launched == 1 { // first attempt failed fast: hedge now
				launched++
				out++
				rec.Hedged = true
				go func() { ch <- r.attempt(ctx, method, req) }()
			}
		case <-timer.C:
			if launched == 1 {
				launched++
				out++
				rec.Hedged = true
				go func() { ch <- r.attempt(ctx, method, req) }()
			}
		}
	}
	return last
}

// count adds one attempt's dispatch counters to the record.
func count(rec *Record, res result) {
	rec.Aborts += b2i(res.aborted)
	rec.PreDispatch += b2i(res.aborted)
	rec.Cancelled += b2i(res.cancelled)
	rec.Forwarded += b2i(res.forwarded)
	rec.Unknown += res.unknown
	rec.DelayMs += res.delayMs
}

func b2i(b bool) int {
	if b {
		return 1
	}
	return 0
}

func (r *route) call(ctx context.Context, method string, req []byte, pol Policy, rec *Record) result {
	name := short(method)
	tries := 1 + pol.Retry[name]
	var res result
	for a := 0; a < tries; a++ {
		rec.Attempts++
		if h := pol.Hedge[name]; h > 0 {
			res = r.hedged(ctx, method, req, time.Duration(h*float64(time.Millisecond)), rec)
		} else {
			res = r.attempt(ctx, method, req)
			count(rec, res)
		}
		// Retry only what this mesh refused before forwarding. Never infer delivery
		// from the status code, the message or the time taken.
		if !res.aborted || ctx.Err() != nil {
			break
		}
	}
	return res
}

func (r *route) handle(_ any, stream grpc.ServerStream) error {
	method, _ := grpc.MethodFromServerStream(stream)
	var in frame
	if err := stream.RecvMsg(&in); err != nil {
		return err
	}
	start := time.Now()
	r.mu.Lock()
	pol := r.set.Policy
	r.mu.Unlock()
	name := short(method)
	m.mu.Lock()
	rec := Record{T: float64(start.Sub(m.origin).Nanoseconds()) / 1e6, Route: r.name, Method: name}
	m.mu.Unlock()
	finish := func(code codes.Code) {
		rec.Ms = since(start)
		rec.Code = code.String()
		m.mu.Lock()
		m.records = append(m.records, rec)
		m.mu.Unlock()
	}

	if has(pol.Async, name) {
		// Acknowledge now (the response is google.protobuf.Empty) and deliver in the
		// background with its own deadline and retries.
		rec.Async = true
		m.mu.Lock()
		m.accepted++
		m.mu.Unlock()
		m.pending.Add(1)
		go func(req []byte) {
			defer m.pending.Done()
			ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
			defer cancel()
			var drec Record
			p := pol
			p.Retry = map[string]int{name: 3}
			res := r.call(ctx, method, req, p, &drec)
			m.mu.Lock()
			if res.err == nil {
				m.sent++
			} else {
				m.failed++
			}
			m.mu.Unlock()
		}(in.b)
		finish(codes.OK)
		return stream.SendMsg(&frame{})
	}

	cached := has(pol.Cache, name)
	key := method + "\x00" + string(in.b)
	if cached {
		r.mu.Lock()
		b, ok := r.cache[key]
		r.mu.Unlock()
		if ok {
			rec.Hit = true
			finish(codes.OK)
			return stream.SendMsg(&frame{b})
		}
	}
	res := r.call(stream.Context(), method, in.b, pol, &rec)
	rec.UpMs = res.upMs
	if res.err != nil {
		finish(status.Code(res.err))
		return res.err
	}
	if cached {
		r.mu.Lock()
		r.cache[key] = res.b
		r.mu.Unlock()
	}
	finish(codes.OK)
	return stream.SendMsg(&frame{res.b})
}

type configBody struct {
	Seed   int64              `json:"seed"`
	Routes map[string]Setting `json:"routes"`
}

func configure(w http.ResponseWriter, req *http.Request) {
	var body configBody
	if err := json.NewDecoder(req.Body).Decode(&body); err != nil {
		http.Error(w, err.Error(), 400)
		return
	}
	for name := range body.Routes {
		if _, ok := m.routes[name]; !ok {
			http.Error(w, "unknown route "+name, 400)
			return
		}
	}
	m.pending.Wait()
	for name, r := range m.routes {
		h := fnv.New64a()
		h.Write([]byte(name))
		r.mu.Lock()
		r.set = body.Routes[name]
		r.rng = rand.New(rand.NewSource(body.Seed ^ int64(h.Sum64())))
		r.cache = map[string][]byte{}
		r.mu.Unlock()
	}
	m.mu.Lock()
	m.records = nil
	m.accepted, m.sent, m.failed = 0, 0, 0
	m.origin = time.Now()
	m.mu.Unlock()
	fmt.Fprintln(w, `{"ok":true}`)
}

func dump(w http.ResponseWriter, req *http.Request) {
	m.pending.Wait()
	m.mu.Lock()
	recs := append([]Record(nil), m.records...)
	accepted, sent, failed := m.accepted, m.sent, m.failed
	m.mu.Unlock()
	path := req.URL.Query().Get("path")
	f, err := os.Create(path)
	if err != nil {
		http.Error(w, err.Error(), 500)
		return
	}
	bw := bufio.NewWriter(f)
	enc := json.NewEncoder(bw)
	for _, r := range recs {
		enc.Encode(r)
	}
	bw.Flush()
	f.Close()
	json.NewEncoder(w).Encode(map[string]int{"schema": schema, "calls": len(recs), "async_accepted": accepted,
		"async_sent": sent, "async_delivered": sent, "async_failed": failed})
}

func main() {
	routes := flag.String("routes", "", "name=listen>upstream,... e.g. payment=127.0.0.1:15052>127.0.0.1:50052")
	control := flag.String("control", "127.0.0.1:19000", "control API address")
	flag.Parse()
	for _, spec := range strings.Split(*routes, ",") {
		name, rest, _ := strings.Cut(spec, "=")
		listen, upstream, _ := strings.Cut(rest, ">")
		conn, err := grpc.NewClient(upstream,
			grpc.WithTransportCredentials(insecure.NewCredentials()),
			grpc.WithDefaultCallOptions(grpc.ForceCodec(raw{})))
		if err != nil {
			log.Fatal(err)
		}
		r := &route{name: name, conn: conn, rng: rand.New(rand.NewSource(1)), cache: map[string][]byte{}}
		m.routes[name] = r
		lis, err := net.Listen("tcp", listen)
		if err != nil {
			log.Fatal(err)
		}
		srv := grpc.NewServer(grpc.UnknownServiceHandler(r.handle), grpc.ForceServerCodec(raw{}))
		go srv.Serve(lis)
	}
	http.HandleFunc("POST /config", configure)
	http.HandleFunc("POST /dump", dump)
	http.HandleFunc("GET /health", func(w http.ResponseWriter, _ *http.Request) { fmt.Fprintln(w, "ok") })
	log.Printf("obmesh: %d routes, control on %s", len(m.routes), *control)
	log.Fatal(http.ListenAndServe(*control, nil))
}
