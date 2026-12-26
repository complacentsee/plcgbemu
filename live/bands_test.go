package main

import (
	"errors"
	"testing"
	"time"
)

func TestExpandBands(t *testing.T) {
	words := []int32{0, 0, 0, 0, 3, 0xffffff, 11, 0x10007, 143, 9, 10, 0x18fa6}
	dst := make([]int32, 432)
	if err := expandBands(words, 3, dst); err != nil {
		t.Fatal(err)
	}
	for i := 0; i < 144; i++ {
		got := [3]int32{dst[i], dst[i+144], dst[i+288]}
		var want [3]int32
		if i >= 3 {
			want = [3]int32{0xffffff, 11, 0x10007 + int32(i-3)*256}
		}
		if i == 143 {
			want = [3]int32{9, 10, 0x18fa6}
		}
		if got != want {
			t.Fatalf("row %d: %v, want %v", i, got, want)
		}
	}
	for _, n := range []int{-1, 0, 4, maxBands + 1} {
		if expandBands(words, n, dst) == nil {
			t.Fatal("accepted count", n)
		}
	}
	for _, change := range [][2]int32{{0, 1}, {4, 0}, {4, -1}, {8, 3}, {8, 144}, {1, -1}, {6, 1 << 24}, {7, 1}, {7, 0x100a7}, {7, 0x10501}, {11, 0x19000}} {
		bad := append([]int32(nil), words...)
		bad[change[0]] = change[1]
		if expandBands(bad, 3, dst) == nil {
			t.Fatal("accepted", change)
		}
	}
}

func TestBandCapture(t *testing.T) {
	for _, fault := range []string{"", "read", "missing", "command", "done", "ready", "fault", "first", "last", "position", "count", "fallback", "torn fallback", "version"} {
		t.Run(fault, func(t *testing.T) {
			s, d, p := mapSession(512)
			s.clocked = true
			s.last = 256
			d.version = bandVersion
			d.lastUse = time.Now()
			p[1] = bandVersion
			p[50] = 32
			if fault == "version" {
				p[1] = pageVersion
			}
			s.fast.multi = func(v any, _ ...any) error {
				switch b := v.(type) {
				case *videoRead:
					b.Command = 512
					copy(b.Video, p[:])
				case *bandRead:
					if fault == "missing" {
						return nil
					}
					b.Ready, b.Command, b.Done, b.Fault = 1, 512, 512, 0
					w := b.Words
					w[0], w[bandWords-1] = 512, 512
					w[1], w[2], w[3] = 1, 55, 77
					w[5] = 0x112233
					switch fault {
					case "read":
						return errors.New("offline")
					case "command":
						b.Command++
					case "done":
						b.Done = 0
					case "ready":
						b.Ready = 0
					case "fault":
						b.Fault = 1
					case "first":
						w[0] = 256
					case "last":
						w[bandWords-1] = 0
					case "position":
						w[3] = 256
					case "count":
						w[1] = maxBands + 1
					case "fallback", "torn fallback":
						w[1] = 0
						for half, r := range d.readers {
							d.readers[half] = &rasterHalf{r.(*mapPLC), half * 216, false}
						}
					}
				case *frameGuard:
					*b = frameGuard{Ready: 1, Command: 512, Done: 512}
					if fault == "torn fallback" {
						b.Command++
					}
				default:
					t.Fatalf("unexpected read %T", v)
				}
				return nil
			}
			out, err := s.capture(512, false)
			if fault != "" && fault != "fallback" {
				if err == nil || s.last != 256 || !s.fast.checked.IsZero() {
					t.Fatal("accepted invalid capture")
				}
				return
			}
			if err != nil || len(out.Video) != displayBytes+2 || out.Video[displayBytes] != 55 || out.Video[displayBytes+1] != 77 {
				t.Fatal(err, len(out.Video))
			}
			// One page read, four map halves and a guarded summary.
			if fault == "" && (out.Requests != 6 || out.Raster[143] != 0x112233) {
				t.Fatal("summary", out.Requests)
			}
			if fault == "fallback" && (out.Requests != 11 || out.Raster[431] != 431) {
				t.Fatal("fallback", out.Requests)
			}
		})
	}
}
