package main

// In-memory tests of the retry rule: no order, payment or network call is made.

import (
	"context"
	"math/rand"
	"testing"
	"time"

	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/credentials/insecure"
	"google.golang.org/grpc/status"
)

// stub returns a connection whose first n invocations fail with code after the
// call has been "forwarded" (the service may have acted), then succeed.
func stub(t *testing.T, n int, code codes.Code, calls *int) *grpc.ClientConn {
	cc, err := grpc.NewClient("passthrough:///unused",
		grpc.WithTransportCredentials(insecure.NewCredentials()),
		grpc.WithUnaryInterceptor(func(ctx context.Context, name string, req, reply any, conn *grpc.ClientConn, next grpc.UnaryInvoker, opts ...grpc.CallOption) error {
			*calls++
			if *calls <= n {
				return status.Error(code, "response lost")
			}
			return nil
		}))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { cc.Close() })
	return cc
}

func TestForwardedErrorIsNeverRetried(t *testing.T) {
	for _, method := range []string{"Charge", "ShipOrder", "SendOrderConfirmation", "GetQuote"} {
		for _, code := range []codes.Code{codes.Unavailable, codes.Internal, codes.ResourceExhausted} {
			calls := 0
			r := route{conn: stub(t, 1, code, &calls), rng: rand.New(rand.NewSource(1))}
			var rec Record
			res := r.call(context.Background(), "/demo.Test/"+method, nil, Policy{Retry: map[string]int{method: 3}}, &rec)
			if calls != 1 || status.Code(res.err) != code {
				t.Errorf("%s %s: dispatched %d times, final %s", method, code, calls, status.Code(res.err))
			}
			if rec.Attempts != 1 || rec.Forwarded != 1 || rec.Unknown != 1 || rec.PreDispatch != 0 {
				t.Errorf("%s %s: counters %+v", method, code, rec)
			}
		}
	}
}

func TestPreDispatchRefusalIsRetried(t *testing.T) {
	calls := 0
	r := route{conn: stub(t, 0, codes.OK, &calls), rng: rand.New(rand.NewSource(1)), set: Setting{Fault: Fault{AbortP: 1}}}
	var rec Record
	res := r.call(context.Background(), "/demo.Test/Charge", nil, Policy{Retry: map[string]int{"Charge": 1}}, &rec)
	if status.Code(res.err) != codes.Unavailable || calls != 0 {
		t.Fatalf("refused call reached the service %d times, final %s", calls, status.Code(res.err))
	}
	if rec.Attempts != 2 || rec.PreDispatch != 2 || rec.Aborts != 2 || rec.Forwarded != 0 || rec.Unknown != 0 {
		t.Errorf("counters %+v", rec)
	}
}

func TestRefusalThenSuccess(t *testing.T) {
	calls := 0
	r := route{conn: stub(t, 0, codes.OK, &calls), set: Setting{Fault: Fault{AbortP: 0.5}}}
	// Find a seed whose first draw refuses and second does not.
	for seed := int64(0); ; seed++ {
		g := rand.New(rand.NewSource(seed))
		a, _, _ := g.Float64(), g.Float64(), g.NormFloat64()
		b := g.Float64()
		if a < 0.5 && b >= 0.5 {
			r.rng = rand.New(rand.NewSource(seed))
			break
		}
	}
	var rec Record
	res := r.call(context.Background(), "/demo.Test/Charge", nil, Policy{Retry: map[string]int{"Charge": 1}}, &rec)
	if res.err != nil || calls != 1 || rec.PreDispatch != 1 || rec.Forwarded != 1 || rec.Unknown != 0 {
		t.Errorf("err %v calls %d counters %+v", res.err, calls, rec)
	}
}

func TestHedgeCountsBothAttempts(t *testing.T) {
	calls := 0
	r := route{conn: stub(t, 1, codes.Unavailable, &calls), rng: rand.New(rand.NewSource(1))}
	var rec Record
	res := r.call(context.Background(), "/demo.Test/GetQuote", nil, Policy{Hedge: map[string]float64{"GetQuote": 10}}, &rec)
	// The first attempt fails after forwarding, so the hedge fires at once and succeeds; no retry.
	if res.err != nil || calls != 2 || rec.Forwarded != 2 || rec.Unknown != 1 || !rec.Hedged {
		t.Errorf("err %v calls %d counters %+v", res.err, calls, rec)
	}
}

func TestCancelledDuringDelayIsNotForwarded(t *testing.T) {
	calls := 0
	r := route{conn: stub(t, 0, codes.OK, &calls), rng: rand.New(rand.NewSource(1)),
		set: Setting{Fault: Fault{DelayP: 1, DelayMedianMs: 10000}}}
	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Millisecond)
	defer cancel()
	var rec Record
	res := r.call(ctx, "/demo.Test/Charge", nil, Policy{Retry: map[string]int{"Charge": 3}}, &rec)
	if calls != 0 || res.err == nil || rec.Attempts != 1 || rec.Cancelled != 1 || rec.Forwarded != 0 || rec.PreDispatch != 0 {
		t.Errorf("err %v calls %d counters %+v", res.err, calls, rec)
	}
}
