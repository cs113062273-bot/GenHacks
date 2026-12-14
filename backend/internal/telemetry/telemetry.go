// Package telemetry owns the arm clock, batched JSONL sinks and the OpenTelemetry tracer.
package telemetry

import (
	"bufio"
	"context"
	"encoding/json"
	"os"
	"path/filepath"
	"sync"
	"time"

	"go.opentelemetry.io/otel"
	"go.opentelemetry.io/otel/exporters/stdout/stdouttrace"
	"go.opentelemetry.io/otel/propagation"
	"go.opentelemetry.io/otel/sdk/resource"
	sdktrace "go.opentelemetry.io/otel/sdk/trace"
	semconv "go.opentelemetry.io/otel/semconv/v1.26.0"
	"go.opentelemetry.io/otel/trace"
)

// Clock is the single monotonic epoch shared by every listener and the load client of one arm.
// It reads the high-resolution performance counter; Go's own monotonic clock steps in ~0.5-1 ms on Windows.
type Clock struct {
	Epoch time.Time
	Wall  time.Time
	t0    int64
	hz    int64
}

func NewClock() *Clock {
	now := time.Now()
	return &Clock{Epoch: now, Wall: now.UTC(), t0: ticks(), hz: tickHz()}
}

// Us returns monotonic microseconds since the arm epoch.
func (c *Clock) Us() int64 { d := ticks() - c.t0; return d/c.hz*1_000_000 + d%c.hz*1_000_000/c.hz }

// Until returns the wait from now until an epoch offset in microseconds (never negative).
func (c *Clock) Until(us int64) time.Duration {
	d := us - c.Us()
	if d < 0 {
		return 0
	}
	return time.Duration(d) * time.Microsecond
}

// At returns an approximate absolute instant of an epoch offset, for coarse deadlines only.
func (c *Clock) At(us int64) time.Time { return c.Epoch.Add(time.Duration(us) * time.Microsecond) }

// ResolutionNs is the period of one counter tick.
func ResolutionNs() float64 { return 1e9 / float64(tickHz()) }

// Sink writes JSON lines from a buffered channel on its own goroutine so that
// request handlers never block on disk.
type Sink struct {
	ch   chan []byte
	done chan struct{}
	f    *os.File
	n    int64
}

func NewSink(dir, name string) (*Sink, error) {
	f, err := os.Create(filepath.Join(dir, name))
	if err != nil {
		return nil, err
	}
	s := &Sink{ch: make(chan []byte, 1<<16), done: make(chan struct{}), f: f}
	go func() {
		w := bufio.NewWriterSize(f, 1<<20)
		for b := range s.ch {
			w.Write(b)
			w.WriteByte('\n')
			s.n++
		}
		w.Flush()
		close(s.done)
	}()
	return s, nil
}

func (s *Sink) Put(v any) {
	if s == nil {
		return
	}
	b, err := json.Marshal(v)
	if err != nil {
		panic(err)
	}
	s.ch <- b
}

func (s *Sink) Close() error {
	if s == nil {
		return nil
	}
	close(s.ch)
	<-s.done
	return s.f.Close()
}

// Tracer wraps the OpenTelemetry SDK provider with a local file exporter.
type Tracer struct {
	Provider *sdktrace.TracerProvider
	Tracer   trace.Tracer
	Prop     propagation.TextMapPropagator
	file     *os.File
}

// NewTracer always propagates W3C traceparent. With record=false spans are
// created unsampled, which keeps trace IDs but skips export.
func NewTracer(dir string, record bool, run string) (*Tracer, error) {
	var opts []sdktrace.TracerProviderOption
	t := &Tracer{Prop: propagation.TraceContext{}}
	if record {
		f, err := os.Create(filepath.Join(dir, "otel.jsonl"))
		if err != nil {
			return nil, err
		}
		t.file = f
		exp, err := stdouttrace.New(stdouttrace.WithWriter(f))
		if err != nil {
			return nil, err
		}
		opts = append(opts,
			sdktrace.WithBatcher(exp, sdktrace.WithMaxQueueSize(1<<16), sdktrace.WithMaxExportBatchSize(2048), sdktrace.WithBatchTimeout(500*time.Millisecond)),
			sdktrace.WithSampler(sdktrace.AlwaysSample()))
	} else {
		opts = append(opts, sdktrace.WithSampler(sdktrace.NeverSample()))
	}
	opts = append(opts, sdktrace.WithResource(resource.NewSchemaless(semconv.ServiceName("reflow-lab"), semconv.ServiceInstanceID(run))))
	t.Provider = sdktrace.NewTracerProvider(opts...)
	t.Tracer = t.Provider.Tracer("reflow/lab")
	otel.SetTextMapPropagator(t.Prop)
	return t, nil
}

func (t *Tracer) Close() {
	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
	defer cancel()
	t.Provider.Shutdown(ctx)
	if t.file != nil {
		t.file.Close()
	}
}

// IDs returns hex trace and span IDs of a span context.
func IDs(sc trace.SpanContext) (string, string) {
	return sc.TraceID().String(), sc.SpanID().String()
}

// Stats is a small concurrency-safe percentile helper for microsecond samples.
type Stats struct {
	mu sync.Mutex
	v  []int64
}

func (s *Stats) Add(x int64) { s.mu.Lock(); s.v = append(s.v, x); s.mu.Unlock() }
func (s *Stats) Values() []int64 {
	s.mu.Lock()
	defer s.mu.Unlock()
	return append([]int64(nil), s.v...)
}
