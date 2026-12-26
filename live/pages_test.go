package main

import (
	"encoding/binary"
	"errors"
	"fmt"
	"testing"
	"time"

	"github.com/danomagnum/gologix"
)

type mapPLC struct {
	*videoPLC
	data  [tailWords]int32
	done  int32
	reads int
	fail  bool
}

func (m *mapPLC) Disconnect() error { return nil }
func (m *mapPLC) CreateDataTableBuffer() (uint16, error) {
	return 0, errors.New("unexpected registration")
}
func (m *mapPLC) DataTableAddTag(uint16, uint16, []byte) (uint16, error) {
	return 0, errors.New("unexpected registration")
}
func (m *mapPLC) DeleteDataTableBuffer(uint16) error { return nil }
func (m *mapPLC) DataTableReadBuffer(id uint16) (*gologix.CIPItem, error) {
	m.reads++
	if m.fail {
		return nil, errors.New("lost map reader")
	}
	b := make([]byte, 4*tailWords+8)
	binary.LittleEndian.PutUint16(b, 4)
	for i, n := range m.data {
		binary.LittleEndian.PutUint32(b[2+4*i:], uint32(n))
	}
	binary.LittleEndian.PutUint16(b[len(b)-6:], 5)
	binary.LittleEndian.PutUint32(b[len(b)-4:], uint32(m.done))
	return &gologix.CIPItem{Data: b}, nil
}

func mapSession(cmd int32) (*session, *displayPages, packet) {
	v := newPLC(cmd)
	d := new(displayPages)
	for half := range d.readers {
		c := &mapPLC{videoPLC: v, done: cmd}
		c.data[0] = int32(half + 1)
		c.data[tailWords-1] = -1
		d.readers[half] = c
		for i := range d.maps {
			d.maps[i][half] = videoTable{client: c, video: 4, command: 5}
		}
	}
	v.p[1] = pageVersion
	v.p[8], v.p[9] = 256, 256
	return &session{c: v, limit: time.Second, fast: &fastCIP{pages: d}}, d, v.p
}

func TestPageSkippingAndMapRefresh(t *testing.T) {
	s, d, p := mapSession(1024)
	p[10], p[49], p[50], p[55], p[56], p[103] = -2147483648, -1, 147, 228, 33, -1
	p[8] = 768 // map was changed by a skipped command
	if _, full, err := d.decode(s, &p, false); err != nil || full {
		t.Fatal(full, err)
	}
	for addr, want := range map[int]byte{0xfe03: 128, 0xfe9f: 255, 0xff40: 147, 0xff49: 228,
		0x9800: 33, 0x9860: 1, 0x9a30: 2, 0x9c5f: 255, 0x9fff: 255} {
		if s.mem[addr] != want {
			t.Fatalf("%x=%d want %d", addr, s.mem[addr], want)
		}
	}
	s.requests = 0
	p[10] = 0
	n, _, err := d.decode(s, &p, false)
	if err != nil || n != 1 || s.requests != 0 || s.mem[0xfe03] != 0 {
		t.Fatal(n, err, s.requests)
	}
	p[9] = 1024
	if _, _, err := d.decode(s, &p, false); err != nil {
		t.Fatal(err)
	}
	for _, r := range d.readers {
		if r.(*mapPLC).reads != 3 {
			t.Fatal("expected just one map refresh")
		}
	}
}

func TestMixedPageRejection(t *testing.T) {
	for _, fault := range []string{"lost", "torn", "revision", "lcd", "owner"} {
		t.Run(fault, func(t *testing.T) {
			s, d, p := mapSession(768)
			c := d.readers[1].(*mapPLC)
			switch fault {
			case "lost":
				c.fail = true
			case "torn":
				c.done = 512
			case "revision":
				p[8] = 1024
			case "lcd":
				p[55] = 256
			case "owner":
				c.regs["GbCommand"] = 1024
			}
			if _, _, err := d.decode(s, &p, false); err == nil || d.rev != [3]int32{} {
				t.Fatal("accepted invalid page")
			}
		})
	}
}

func TestPageTileRefresh(t *testing.T) {
	s, d, p := mapSession(768)
	v := s.c.(*videoPLC)
	v.mem[0x97ff] = 199
	p[7] = 512
	if _, full, err := d.decode(s, &p, false); err != nil || !full || s.mem[0x97ff] != 199 {
		t.Fatal(full, err)
	}
	d.lastUse = time.Time{}
	v.regs["GbCommand"] = 1024
	if err := d.keepAlive(s, 768); err == nil {
		t.Fatal("lost command ownership")
	}
}

// A reused page initially holds the command from two updates back.
// It must not be accepted until both stamps match, even on a fast link.
type pageSequence struct {
	*tablePLC
	queue []packet
}

func (c *pageSequence) DataTableReadBuffer(id uint16) (*gologix.CIPItem, error) {
	if len(c.queue) == 0 {
		return nil, errors.New("unexpected extra read")
	}
	c.p = c.queue[0]
	c.queue = c.queue[1:]
	return c.tablePLC.DataTableReadBuffer(id)
}

func TestPageAlternation(t *testing.T) {
	v := newPLC(1024)
	d := &displayPages{rev: [3]int32{0, 256, 256}, stamps: [2]int32{512, 768}, lastUse: time.Now()}
	c := &pageSequence{tablePLC: &tablePLC{videoPLC: v}}
	even := &videoTable{client: c, id: 23, video: 7, command: 8, created: true}
	d.odd = *even
	s := &session{c: v, fast: &fastCIP{pages: d, table: even}, last: 768, limit: time.Second}
	for _, cmd := range []int32{1024, 1281, 1538} {
		v.regs["GbCommand"] = cmd
		prev := d.stamps[pageIndex(cmd)]
		old := packet{prev, pageVersion, 0, 512, 7, 1, 1, 0, 256, 256, end: prev}
		partial := old
		partial[0], partial[end] = 0, cmd
		next := partial
		next[0] = cmd
		next[10] = cmd & 255
		c.queue = []packet{old, partial, next}
		got, err := s.capture(cmd, false)
		if err != nil || len(c.queue) != 0 || got.Command != cmd || got.Video[8192] != byte(cmd) {
			t.Fatalf("page %d, %d pending, %v", cmd, len(c.queue), err)
		}
	}
	if d.stamps != [2]int32{1538, 1281} {
		t.Fatal(d.stamps)
	}
	c.queue = []packet{{0: 1024, 1: pageVersion, end: 1024}}
	v.regs["GbCommand"] = 1792
	if _, err := s.capture(1792, false); err == nil || s.last != 1538 {
		t.Fatal("accepted a foreign stamp")
	}
}

type rasterHalf struct {
	*mapPLC
	next int
	fail bool
}

func (r *rasterHalf) Read(tag string, dst any) error {
	if r.fail || tag != fmt.Sprintf("GbRaster[%d]", r.next) {
		return fmt.Errorf("unexpected raster read %s", tag)
	}
	data := dst.([]int32)
	for i := range data {
		data[i] = int32(r.next + i)
	}
	r.next += len(data)
	return nil
}

func TestBufferedRasterGuard(t *testing.T) {
	for _, fault := range []string{"", "read", "service", "fault", "ready", "command", "done", "missing"} {
		t.Run(fault, func(t *testing.T) {
			s, d, _ := mapSession(512)
			for i, r := range d.readers {
				d.readers[i] = &rasterHalf{r.(*mapPLC), i * 216, fault == "read" && i == 1}
			}
			s.fast.multi = func(v any, _ ...any) error {
				for i, c := range d.readers {
					if c.(*rasterHalf).next != (i+1)*216 {
						t.Fatal("guard before final raster chunk")
					}
				}
				g := v.(*frameGuard)
				if fault == "missing" {
					g.Ready, g.Command, g.Done = 1, 512, 512
					return nil
				}
				*g = frameGuard{Ready: 1, Command: 512, Done: 512}
				switch fault {
				case "service":
					return errors.New("lost guard")
				case "fault":
					g.Fault = 1
				case "ready":
					g.Ready = 0
				case "command":
					g.Command++
				case "done":
					g.Done = 0
				}
				return nil
			}
			data := make([]int32, 432)
			err := d.raster(s, 512, data)
			if (err != nil) != (fault != "") {
				t.Fatal("unexpected guard result", err)
			}
			if fault == "read" {
				if s.requests != 3 {
					t.Fatal("read count", s.requests)
				}
				return
			}
			if s.requests != 5 {
				t.Fatal("raster count", s.requests)
			}
			for i, w := range data {
				if int(w) != i {
					t.Fatal("bad raster word", i)
				}
			}
		})
	}
}

func TestClockDelay(t *testing.T) {
	f := new(fastCIP)
	now := time.Now()
	f.observe(false, 400000, now, 1)
	if f.clockDelay() != 0 {
		t.Fatal("delayed on first sample")
	}
	f.observe(false, 200000, now, 1)
	if f.clockDelay() != 150*time.Millisecond {
		t.Fatal("did not use shorter update")
	}
	f.observe(false, 900000, now, 1)
	f.observe(false, 950000, now, 1)
	if f.clockDelay() != 300*time.Millisecond {
		t.Fatal("unbounded delay")
	}
	f.observe(true, 1000000, now, 1)
	if f.clockDelay() != 0 {
		t.Fatal("stale delay after refresh")
	}
}
