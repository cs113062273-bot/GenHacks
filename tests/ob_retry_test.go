// Load with tests/audit_retry.ps1. All calls are in memory. No order or payment is made.
package main

import (
	"context"
	"math/rand"
	"testing"

	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/credentials/insecure"
	"google.golang.org/grpc/status"
)

func TestAuditAmbiguousCompletion(t *testing.T) {
	for _, method := range []string{"Charge", "ShipOrder", "SendOrderConfirmation"} {
		t.Run(method, func(t *testing.T) {
			invocations := 0
			cc, err := grpc.NewClient("passthrough:///unused",
				grpc.WithTransportCredentials(insecure.NewCredentials()),
				grpc.WithUnaryInterceptor(func(ctx context.Context, name string, req, reply any, conn *grpc.ClientConn, next grpc.UnaryInvoker, opts ...grpc.CallOption) error {
					invocations++
					// Simulate a completed operation followed by a lost response.
					if invocations == 1 {
						return status.Error(codes.Unavailable, "response lost")
					}
					return nil
				}))
			if err != nil {
				t.Fatal(err)
			}
			defer cc.Close()
			r := route{conn: cc, rng: rand.New(rand.NewSource(1))}
			policy := Policy{Retry: map[string]int{method: 1}}
			var rec Record
			res := r.call(context.Background(), "/demo.Test/"+method, nil, policy, &rec)
			if invocations != 1 || status.Code(res.err) != codes.Unavailable {
				t.Errorf("ambiguous completion: dispatched=%d attempts=%d aborted=%d final=%s, require one dispatch and a visible error", invocations, rec.Attempts, rec.Aborts, status.Code(res.err))
			}
		})
	}
}

func TestAuditInjectedRefusal(t *testing.T) {
	// Refusal is recorded inside the mesh before dispatch. An eligible retry can never reach the stub in this case.
	r := route{rng: rand.New(rand.NewSource(1)), set: Setting{Fault: Fault{AbortP: 1}}}
	var rec Record
	res := r.call(context.Background(), "/demo.Test/Charge", nil, Policy{Retry: map[string]int{"Charge": 1}}, &rec)
	if status.Code(res.err) != codes.Unavailable || rec.Attempts != 2 || rec.Aborts != 2 {
		t.Errorf("bad pre-dispatch counters %+v", rec)
	}
}
