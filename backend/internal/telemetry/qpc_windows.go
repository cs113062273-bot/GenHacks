//go:build windows

package telemetry

import (
	"syscall"
	"unsafe"
)

var (
	kernel32 = syscall.NewLazyDLL("kernel32.dll")
	qpc      = kernel32.NewProc("QueryPerformanceCounter")
	qpf      = kernel32.NewProc("QueryPerformanceFrequency")
	freq     int64
)

func init() { qpf.Call(uintptr(unsafe.Pointer(&freq))) }

// ticks reads QueryPerformanceCounter (100 ns resolution on this platform).
func ticks() int64 {
	var v int64
	qpc.Call(uintptr(unsafe.Pointer(&v)))
	return v
}

func tickHz() int64 { return freq }
