// Command lab runs one measured arm of the Reflow checkout testbed.
//
//	lab run -spec spec.json -out dir [-profile ledger,mixed,tail] [-tailseed N]
//	lab probe
//	lab version
package main

import (
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"net/http"
	"os"
	"path/filepath"
	"runtime"
	"runtime/debug"
	"sort"
	"strings"
	"sync"
	"time"

	"reflow/internal/load"
	"reflow/internal/service"
	"reflow/internal/telemetry"
)

const Version = "reflow-lab/1.0.0"

func fail(err error) {
	fmt.Fprintln(os.Stderr, "lab:", err)
	os.Exit(1)
}

// timerProbe measures sleep overshoot with concurrent timers of 1..20 ms.
func timerProbe(n int) map[string]any {
	res := make([]int64, n)
	var wg sync.WaitGroup
	for i := 0; i < n; i++ {
		wg.Add(1)
		go func(i int) {
			defer wg.Done()
			d := time.Duration(1+i%20) * time.Millisecond
			t := time.Now()
			time.Sleep(d)
			res[i] = (time.Since(t) - d).Microseconds()
		}(i)
	}
	wg.Wait()
	sort.Slice(res, func(i, j int) bool { return res[i] < res[j] })
	var sum int64
	for _, v := range res {
		sum += v
	}
	q := func(p float64) int64 { return res[int(float64(n-1)*p)] }
	return map[string]any{"samples": n, "p50Us": q(0.5), "p95Us": q(0.95), "maxUs": res[n-1], "minUs": res[0], "meanUs": float64(sum) / float64(n)}
}

// clockProbe measures the smallest observable step of Go's monotonic clock and of the arm clock.
func clockProbe() map[string]any {
	steps := []int64{}
	last := time.Now()
	for len(steps) < 200 {
		now := time.Now()
		if d := now.Sub(last); d > 0 {
			steps = append(steps, d.Nanoseconds())
			last = now
		}
	}
	sort.Slice(steps, func(i, j int) bool { return steps[i] < steps[j] })
	c := telemetry.NewClock()
	us := []int64{}
	prev := c.Us()
	for len(us) < 200 {
		if v := c.Us(); v != prev {
			us = append(us, v-prev)
			prev = v
		}
	}
	sort.Slice(us, func(i, j int) bool { return us[i] < us[j] })
	return map[string]any{"goMonotonicMinStepNs": steps[0], "goMonotonicMedianStepNs": steps[len(steps)/2],
		"armClockTickNs": telemetry.ResolutionNs(), "armClockMedianStepUs": us[len(us)/2]}
}

func env() map[string]any {
	info, _ := debug.ReadBuildInfo()
	deps := map[string]string{}
	if info != nil {
		for _, d := range info.Deps {
			if strings.HasPrefix(d.Path, "go.opentelemetry.io") {
				deps[d.Path] = d.Version
			}
		}
	}
	return map[string]any{"lab": Version, "go": runtime.Version(), "os": runtime.GOOS, "arch": runtime.GOARCH,
		"numCPU": runtime.NumCPU(), "gomaxprocs": runtime.GOMAXPROCS(0), "otel": deps}
}

func writeJSON(path string, v any) {
	b, _ := json.MarshalIndent(v, "", " ")
	if err := os.WriteFile(path, b, 0o644); err != nil {
		fail(err)
	}
}

func main() {
	if len(os.Args) < 2 {
		fail(fmt.Errorf("usage: lab run|probe|version"))
	}
	switch os.Args[1] {
	case "version":
		runtime.GOMAXPROCS(6)
		b, _ := json.Marshal(env())
		fmt.Println(string(b))
		return
	case "probe":
		fs := flag.NewFlagSet("probe", flag.ExitOnError)
		procs := fs.Int("gomaxprocs", 6, "GOMAXPROCS")
		fs.Parse(os.Args[2:])
		runtime.GOMAXPROCS(*procs)
		b, _ := json.Marshal(map[string]any{"env": env(), "timer": timerProbe(2000)})
		fmt.Println(string(b))
		return
	case "run":
	default:
		fail(fmt.Errorf("unknown command %q", os.Args[1]))
	}
	fs := flag.NewFlagSet("run", flag.ExitOnError)
	specPath := fs.String("spec", "", "arm spec JSON")
	out := fs.String("out", "", "output directory")
	prof := fs.String("profile", "", "bench-only hidden regimes: ledger,mixed,tail")
	tailSeed := fs.Uint("tailseed", 0, "seed of the independent tail draws")
	procs := fs.Int("gomaxprocs", 6, "GOMAXPROCS")
	drainMs := fs.Int("drain", 60000, "drain limit after the last deadline, ms")
	units := fs.Float64("units", 0, "mixed regime: fixed JSON/data units per ms (0 = calibrate on this arm)")
	network := fs.String("net", "unix", "transport between services: unix (Unix-domain sockets) or tcp (127.0.0.1)")
	fs.Parse(os.Args[2:])
	if *specPath == "" || *out == "" {
		fail(fmt.Errorf("-spec and -out are required"))
	}
	runtime.GOMAXPROCS(*procs)
	raw, err := os.ReadFile(*specPath)
	if err != nil {
		fail(err)
	}
	spec := &service.Spec{}
	if err := json.Unmarshal(raw, spec); err != nil {
		fail(err)
	}
	if (spec.Mask == 64) != (spec.Tuning != nil) || spec.Mask < 0 || spec.Mask > 64 || (spec.Tuning != nil && !spec.Tuning.Valid()) {
		fail(fmt.Errorf("invalid tuned settings or mask"))
	}
	if len(spec.Draws) != len(spec.Schedule) || len(spec.Jitter) != len(spec.Schedule) || len(spec.Schedule) == 0 {
		fail(fmt.Errorf("schedule and draws disagree"))
	}
	profile := service.Profile{TailSeed: uint32(*tailSeed)}
	for _, p := range strings.Split(*prof, ",") {
		switch p {
		case "ledger":
			profile.LedgerStall = true
		case "mixed":
			profile.Mixed = true
		case "tail":
			profile.Tail = true
		case "":
		default:
			fail(fmt.Errorf("unknown profile %q", p))
		}
	}
	if err := os.MkdirAll(*out, 0o755); err != nil {
		fail(err)
	}
	started := time.Now()
	probe := timerProbe(400)
	tr, err := telemetry.NewTracer(*out, spec.Tracing, spec.Run+"/"+spec.Arm)
	if err != nil {
		fail(err)
	}
	sinks := map[string]*telemetry.Sink{}
	for _, name := range []string{"spans", "offered", "orders", "queues"} {
		s, err := telemetry.NewSink(*out, name+".jsonl")
		if err != nil {
			fail(err)
		}
		sinks[name] = s
	}
	lab := service.New(spec, profile, tr, sinks["spans"])
	lab.Clock = telemetry.NewClock()
	if *units > 0 {
		lab.SetUnits(*units)
	}
	if *network != "unix" && *network != "tcp" {
		fail(fmt.Errorf("-net must be unix or tcp"))
	}
	sockDir, err := os.MkdirTemp("", "rf")
	if err != nil {
		fail(err)
	}
	defer os.RemoveAll(sockDir)
	if err := lab.Start(*network, sockDir); err != nil {
		fail(err)
	}
	client := &http.Client{Transport: service.Transport()}
	// Size idle pools to the peak number of orders inside one deadline window.
	peak, j := 0, 0
	for i, at := range spec.Schedule {
		for spec.Schedule[j] < at-spec.Deadline {
			j++
		}
		peak = max(peak, i-j+1)
	}
	warm := min(1024, peak+16)
	conns := [6]int{warm, warm, warm, warm, max(32, warm/2), max(32, warm/2)}
	warmStart := time.Now()
	lab.Warm(client, conns)
	for !lab.Idle() {
		time.Sleep(time.Millisecond)
	}
	warmMs := time.Since(warmStart).Milliseconds()

	// Measured window: one monotonic epoch shared by all listeners and the client.
	lab.Clock = telemetry.NewClock()
	stop := make(chan struct{})
	samplerDone := make(chan struct{})
	go func() {
		defer close(samplerDone)
		for k := int64(0); ; k++ {
			t := k * 250_000
			if w := lab.Clock.Until(t); w > 0 {
				select {
				case <-stop:
					return
				case <-time.After(w):
				}
			}
			sinks["queues"].Put(lab.Sample(lab.Clock.Us()))
		}
	}()
	lastDeadline := int64(spec.Schedule[len(spec.Schedule)-1]+spec.Deadline) * 1000
	limit := lastDeadline + int64(*drainMs)*1000
	ctx, cancel := context.WithDeadline(context.Background(), lab.Clock.At(limit))
	defer cancel()
	sum := load.Run(ctx, lab, client, sinks["offered"], sinks["orders"])
	clientDone := lab.Clock.Us()
	complete := ctx.Err() == nil
	for complete && !lab.Idle() {
		if lab.Clock.Us() > limit {
			complete = false
			break
		}
		time.Sleep(time.Millisecond)
	}
	idleAt := lab.Clock.Us()
	close(stop)
	<-samplerDone
	stats := lab.Stats()
	lab.Stop()
	for _, s := range sinks {
		s.Close()
	}
	tr.Close()
	var ms runtime.MemStats
	runtime.ReadMemStats(&ms)
	writeJSON(filepath.Join(*out, "workers.json"), stats)
	writeJSON(filepath.Join(*out, "meta.json"), map[string]any{
		"tuning": spec.Tuning, "env": env(), "run": spec.Run, "arm": spec.Arm, "mask": spec.Mask, "orders": len(spec.Schedule),
		"wallEpoch": lab.Clock.Wall.Format(time.RFC3339Nano), "timer": probe, "warm": map[string]any{"connections": conns, "ms": warmMs},
		"dispatch": sum, "clientDoneUs": clientDone, "idleUs": idleAt, "drainUs": idleAt - max(clientDone, lastDeadline),
		"drainLimitUs": int64(*drainMs) * 1000, "complete": complete, "tracing": spec.Tracing, "spans": spec.Spans,
		"ports": lab.URLs, "network": *network, "clock": clockProbe(), "wallSeconds": time.Since(started).Seconds(), "goSysBytes": ms.Sys,
	})
	os.RemoveAll(sockDir)
	if !complete {
		fmt.Fprintln(os.Stderr, "lab: drain limit exceeded, arm incomplete")
		os.Exit(3)
	}
}
