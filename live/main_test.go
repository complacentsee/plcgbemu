package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"strings"
	"testing"
	"time"
)

type fake struct {
	regs   map[string]int32
	mem    [65536]int32
	writes int
	echo   int32
}

func fresh() *fake {
	return &fake{regs: map[string]int32{"GbReady": 1, "GbPC": 418, "GbBlocks": 7, "GbScans": 1}, echo: 256}
}
func (f *fake) Read(name string, dst any) error {
	var addr int
	if _, err := fmt.Sscanf(name, "GbMem[%d]", &addr); err == nil {
		switch d := dst.(type) {
		case *int32:
			*d = f.mem[addr]
		case []int32:
			if len(d) == 1 || len(d) > 110 {
				return fmt.Errorf("invalid chunk %d", len(d))
			}
			copy(d, f.mem[addr:])
		}
		return nil
	}
	*dst.(*int32) = f.regs[name]
	return nil
}
func (f *fake) Write(name string, v any) error {
	if name != "GbCommand" {
		return fmt.Errorf("unexpected write %s", name)
	}
	f.writes++
	f.regs[name] = v.(int32)
	f.regs["GbDone"] = f.echo
	return nil
}

func TestVerify(t *testing.T) {
	for _, tc := range []struct {
		name   string
		change func(*fake, *frame)
		want   string
		writes int
	}{
		{"match", func(*fake, *frame) {}, "", 1},
		{"wrong ROM", func(c *fake, _ *frame) { c.mem[32767] = 1 }, "image check", 0},
		{"busy", func(c *fake, _ *frame) { c.regs["GbCommand"] = 1 }, "exclusive session", 0},
		{"latched fault", func(c *fake, _ *frame) { c.regs["GbFault"] = 1 }, "guest fault", 0},
		{"bad order", func(_ *fake, f *frame) { f.Command = 512 }, "sequence", 0},
		{"empty trace ranges", func(_ *fake, f *frame) { f.Ranges = nil }, "missing samples", 0},
		{"cross boundary", func(_ *fake, f *frame) { f.Ranges[0].Start = 65535 }, "invalid sample", 0},
		{"echo", func(c *fake, _ *frame) { c.echo = 999 }, "unexpected echo", 1},
		{"timeout", func(c *fake, _ *frame) { c.echo = 0 }, "no echo", 1},
		{"wrong data", func(c *fake, _ *frame) { c.mem[65535] = 1 }, "$FFFF", 1},
		{"wrong telemetry", func(c *fake, _ *frame) { c.regs["GbBlocks"] = 6 }, "PC/blocks/scans", 1},
	} {
		t.Run(tc.name, func(t *testing.T) {
			c := fresh()
			f := frame{256, 418, 7, 1, []sample{{65425, make([]byte, 111)}}}
			tc.change(c, &f)
			var in, out bytes.Buffer
			enc := json.NewEncoder(&in)
			enc.Encode(map[string][]byte{"ROM": make([]byte, 32768)})
			enc.Encode(f)
			err := verify(c, &in, &out, time.Millisecond)
			if c.writes != tc.writes {
				t.Fatalf("writes %d, want %d", c.writes, tc.writes)
			}
			if tc.want != "" {
				if err == nil || !strings.Contains(err.Error(), tc.want) {
					t.Fatalf("wanted %q, got %v", tc.want, err)
				}
				if out.Len() != 0 {
					t.Fatal("published a failed frame")
				}
			} else if err != nil || !strings.Contains(out.String(), `"Bytes":111`) {
				t.Fatalf("result %s: %v", out.String(), err)
			}
		})
	}
}
