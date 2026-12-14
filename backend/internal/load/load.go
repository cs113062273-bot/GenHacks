// Package load is the open-loop client. It sends each order at its absolute
// scheduled instant, never waiting for earlier orders, and records receipt.
package load

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"net/http"
	"runtime"
	"sort"
	"sync"
	"time"

	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/propagation"
	"go.opentelemetry.io/otel/trace"

	"reflow/internal/service"
	"reflow/internal/telemetry"
)

type Offered struct {
	ID         int     `json:"id"`
	Sched      int64   `json:"sched"`
	Dispatched int64   `json:"dispatched"`
	Lag        int64   `json:"lag"`
	Start      int64   `json:"start"` // when the order's goroutine actually began the HTTP call; -1 if never
	Sent       bool    `json:"sent"`
	Miss       *string `json:"miss"`
}

type Order struct {
	ID         int    `json:"id"`
	Sched      int64  `json:"sched"`
	Deadline   int64  `json:"deadline"`
	Dispatched int64  `json:"dispatched"`
	Start      int64  `json:"start"`
	Received   int64  `json:"received"`
	Status     string `json:"status"`
	OK         bool   `json:"ok"`
	OnTime     bool   `json:"onTime"`
	Trace      string `json:"trace"`
	Span       string `json:"span"`
}

type Summary struct {
	LagP50Us     int64          `json:"lagP50Us"`
	LagP95Us     int64          `json:"lagP95Us"`
	LagMaxUs     int64          `json:"lagMaxUs"`
	// Scheduled instant to the start of the HTTP call inside the order's goroutine: separates a slow
	// dispatcher (lag) from goroutine scheduling before the request leaves.
	StartLagP50Us int64 `json:"startLagP50Us"`
	StartLagP95Us int64 `json:"startLagP95Us"`
	StartLagMaxUs int64 `json:"startLagMaxUs"`
	Misses       int            `json:"misses"`
	MissReasons  map[string]int `json:"missReasons"`
	LastReceived int64          `json:"lastReceivedUs"`
	Completed    int            `json:"completed"`
}

func pct(v []int64, p float64) int64 {
	if len(v) == 0 {
		return 0
	}
	s := append([]int64(nil), v...)
	sort.Slice(s, func(i, j int) bool { return s[i] < s[j] })
	k := int(float64(len(s))*p+0.999999999) - 1
	if k < 0 {
		k = 0
	}
	return s[k]
}

// Run dispatches every scheduled order and returns when all responses are in or ctx expires.
func Run(ctx context.Context, l *service.Lab, client *http.Client, offered, orders *telemetry.Sink) Summary {
	clock := l.Clock
	var wg sync.WaitGroup
	var mu sync.Mutex
	lags := make([]int64, 0, len(l.Spec.Schedule))
	startLags := make([]int64, 0, len(l.Spec.Schedule))
	sum := Summary{MissReasons: map[string]int{}}
	deadlineUs := int64(l.Spec.Deadline) * 1000
	for id, at := range l.Spec.Schedule {
		target := int64(at) * 1000
		for {
			d := target - clock.Us()
			if d <= 0 {
				break
			}
			if d > 1500 {
				time.Sleep(time.Duration(d-1000) * time.Microsecond)
			} else {
				runtime.Gosched()
			}
		}
		if ctx.Err() != nil {
			reason := "aborted"
			offered.Put(Offered{ID: id, Sched: target, Dispatched: -1, Lag: -1, Start: -1, Sent: false, Miss: &reason})
			mu.Lock()
			sum.Misses++
			sum.MissReasons[reason]++
			mu.Unlock()
			continue
		}
		dispatched := clock.Us()
		lags = append(lags, dispatched-target)
		wg.Add(1)
		go func(id int, target, dispatched int64) {
			defer wg.Done()
			call := service.Call{ID: id, Attempt: 0, Branch: -1, Until: target + deadlineUs, Deadline: target + deadlineUs, Sched: target}
			sctx, sp := l.Tr.Tracer.Start(context.Background(), "order", trace.WithSpanKind(trace.SpanKindClient), trace.WithAttributes(attribute.Int("order", id)))
			tid, sid := telemetry.IDs(sp.SpanContext())
			body, _ := json.Marshal(call)
			req, _ := http.NewRequestWithContext(sctx, "POST", l.URLs[0]+"/work", bytes.NewReader(body))
			req.Header.Set("Content-Type", "application/json")
			l.Tr.Prop.Inject(sctx, propagation.HeaderCarrier(req.Header))
			req = l.Traced(req, 6)
			var reply service.Reply
			start := clock.Us()
			mu.Lock()
			startLags = append(startLags, start-target)
			mu.Unlock()
			res, err := client.Do(req)
			var miss *string
			if err == nil {
				var b []byte
				b, err = io.ReadAll(res.Body)
				res.Body.Close()
				if err == nil {
					err = json.Unmarshal(b, &reply)
				}
			} else {
				reason := "transport"
				miss = &reason
			}
			received := clock.Us()
			sp.End()
			offered.Put(Offered{ID: id, Sched: target, Dispatched: dispatched, Lag: dispatched - target, Start: start, Sent: miss == nil, Miss: miss})
			status := reply.Status
			if err != nil {
				status = "transport"
				reply.OK = false
			}
			ord := Order{ID: id, Sched: target, Deadline: call.Deadline, Dispatched: dispatched, Start: start, Received: received, Status: status,
				OK: reply.OK, OnTime: reply.OK && received <= call.Deadline, Trace: tid, Span: sid}
			orders.Put(ord)
			mu.Lock()
			if miss != nil {
				sum.Misses++
				sum.MissReasons[*miss]++
			}
			sum.Completed++
			if received > sum.LastReceived {
				sum.LastReceived = received
			}
			mu.Unlock()
		}(id, target, dispatched)
	}
	done := make(chan struct{})
	go func() { wg.Wait(); close(done) }()
	select {
	case <-done:
	case <-ctx.Done():
	}
	mu.Lock()
	defer mu.Unlock()
	sum.LagP50Us, sum.LagP95Us, sum.LagMaxUs = pct(lags, 0.5), pct(lags, 0.95), pct(lags, 1)
	sum.StartLagP50Us, sum.StartLagP95Us, sum.StartLagMaxUs = pct(startLags, 0.5), pct(startLags, 0.95), pct(startLags, 1)
	return sum
}
