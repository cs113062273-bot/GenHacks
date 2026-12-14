//go:build !windows

package telemetry

import "time"

var start = time.Now()

func ticks() int64  { return int64(time.Since(start)) }
func tickHz() int64 { return 1_000_000_000 }
