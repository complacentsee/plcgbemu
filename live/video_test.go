package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"strings"
	"testing"
	"time"
)

type videoPLC struct {
	*fake
	p      packet
	resets int
}

func newPLC(cmd int32) *videoPLC {
	v := &videoPLC{fake: fresh()}
	v.regs["GbCommand"], v.regs["GbDone"] = cmd, cmd
	v.p = packet{cmd, videoVersion, 0, 418, 7, 1, 5500, 0}
	v.p[end] = cmd
	return v
}

func (v *videoPLC) Read(name string, dst any) error {
	if name == "GbVideo[0]" {
		copy(dst.([]int32), v.p[:])
		return nil
	}
	return v.fake.Read(name, dst)
}
func (v *videoPLC) Write(name string, val any) error {
	cmd := val.(int32)
	if cmd == -1 {
		v.resets++
		cmd = 0
	}
	v.echo = cmd
	v.p[0], v.p[end] = cmd, cmd
	return v.fake.Write(name, cmd)
}

func TestLiveAttachAndReset(t *testing.T) {
	v := newPLC(513)
	v.mem[0x8000] = 14
	v.mem[0xff49] = 123
	s := session{c: v, limit: time.Second}
	got, err := s.attach(make([]byte, 32768))
	if err != nil || v.writes != 0 || !got.Full || got.Command != 513 ||
		len(got.Video) != 8358 || got.Video[0] != 14 || got.Video[8357] != 123 {
		t.Fatalf("attach %v, %d writes, %d bytes", err, v.writes, len(got.Video))
	}
	// Both writes to the same address count. The last write wins.
	v.p[7], v.p[8], v.p[9], v.p[10] = 3, 0x800001, 0x800002, 0xfe0163
	got, err = s.advance(2)
	if err != nil || got.Command != 770 || got.Full || got.Requests != 3 || got.Video[0] != 2 || got.Video[8193] != 99 {
		t.Fatalf("update %v, command %d", err, got.Command)
	}
	v.p[7] = 97
	got, err = s.advance(0)
	if err != nil || !got.Full || got.Video[0] != 14 {
		t.Fatal("overflow requires refresh", err)
	}
	got, err = s.advance(-1)
	if err != nil || v.resets != 1 || got.Command != 256 || !got.Full {
		t.Fatal("bad reset", err)
	}
	v.regs["GbCommand"] = 999
	if _, err = s.advance(1); err == nil || v.writes != 4 {
		t.Fatal("overwrote another client")
	}
}

func TestLiveRefusesUnsafeInput(t *testing.T) {
	for _, tc := range []struct {
		name   string
		change func(*videoPLC)
	}{
		{"wrong cartridge", func(v *videoPLC) { v.mem[32767] = 1 }},
		{"wrong version", func(v *videoPLC) { v.p[1] = 0 }},
		{"fault", func(v *videoPLC) { v.p[2] = 5 }},
		{"busy", func(v *videoPLC) { v.regs["GbCommand"] = 513 }},
	} {
		t.Run(tc.name, func(t *testing.T) {
			v := newPLC(0)
			tc.change(v)
			s := session{c: v}
			if _, err := s.attach(make([]byte, 32768)); err == nil || v.writes != 0 {
				t.Fatal("unsafe attach")
			}
		})
	}
	for _, bad := range []packet{
		{0: 256, 1: videoVersion, 4: 2, 5: 1, end: 0},
		{0: 256, 1: videoVersion, 4: 2, 5: 1, 7: 1, 8: 0xc00005, end: 256},
		{0: 256, 1: videoVersion, 4: 2, 5: 1, 7: 98, end: 256},
		{0: 256, 1: videoVersion, 4: 2, 5: 1, 7: -1, end: 256},
		{0: 513, 1: videoVersion, 4: 2, 5: 1, end: 513},
	} {
		v := newPLC(0)
		v.p = bad
		s := session{c: v}
		if _, err := s.capture(256, false); err == nil {
			t.Fatal("accepted malformed packet")
		}
	}
}

func TestStreamStartsFreshOnce(t *testing.T) {
	input := bytes.NewBuffer(make([]byte, 32768))
	input.WriteString("1\n0\n")
	var out bytes.Buffer
	v := newPLC(0)
	if err := stream(v, input, &out, time.Second, false, false, nil); err != nil {
		t.Fatal(err)
	}
	dec := json.NewDecoder(&out)
	for _, cmd := range []int32{256, 513, 768} {
		var f picture
		if err := dec.Decode(&f); err != nil || f.Command != cmd {
			t.Fatal(cmd, err)
		}
	}
	if v.writes != 3 {
		t.Fatalf("%d writes", v.writes)
	}
}

func TestWindowCoordinatesFollowIncrementalFrames(t *testing.T) {
	v := newPLC(513)
	v.mem[0xff40] = 0xe1
	v.mem[0xff4a], v.mem[0xff4b] = 100, 4
	s := session{c: v, limit: time.Second}
	got, err := s.attach(make([]byte, 32768))
	if err != nil || !bytes.Equal(got.Video[displayBytes:], []byte{100, 4}) {
		t.Fatal("window missing from refresh", err)
	}
	v.mem[0xff4b] = 17
	got, err = s.advance(0)
	if err != nil || got.Full || !bytes.Equal(got.Video[displayBytes:], []byte{100, 17}) {
		t.Fatal("missed window movement", err)
	}
	v.mem[0xff4a] = -1
	if _, err := s.advance(0); err == nil {
		t.Fatal("accepted invalid coordinate")
	}
}

type rasterPLC struct {
	*videoPLC
	reads int
	race  bool
}

func (v *rasterPLC) Read(name string, dst any) error {
	var start int
	if _, err := fmt.Sscanf(name, "GbRaster[%d]", &start); err == nil {
		data := dst.([]int32)
		if start != 108*v.reads || len(data) != 108 {
			return fmt.Errorf("unexpected raster chunk at %d", start)
		}
		for i := range data {
			data[i] = int32(start + i)
		}
		v.reads++
		if v.race && v.reads == 4 {
			v.regs["GbCommand"]++
		}
		return nil
	}
	return v.videoPLC.Read(name, dst)
}

func TestRasterCommandGuard(t *testing.T) {
	for _, race := range []bool{false, true} {
		v := &rasterPLC{videoPLC: newPLC(513), race: race}
		s := session{c: v, limit: time.Second, clocked: true}
		frame, err := s.capture(513, false)
		if v.reads != 4 || (err != nil) != race {
			t.Fatalf("raster guard reads=%d race=%v err=%v", v.reads, race, err)
		}
		if !race && (len(frame.Raster) != 432 || frame.Raster[431] != 431 || frame.Requests != s.requests) {
			t.Fatal("incomplete raster or uncounted requests")
		}
	}
}

type clockedBankPLC struct {
	*rasterPLC
	rom bankPLC
}

func (c *clockedBankPLC) Read(name string, dst any) error {
	if strings.HasPrefix(name, "GbRom[") {
		return c.rom.Read(name, dst)
	}
	return c.rasterPLC.Read(name, dst)
}

func TestClockedBankStream(t *testing.T) {
	rom := make([]byte, 65536)
	rom[0x147], rom[0x148], rom[65535] = 1, 1, 99
	v := &clockedBankPLC{rasterPLC: &rasterPLC{videoPLC: newPLC(0)}}
	v.rom.banks[0x147], v.rom.banks[0x148] = 1, 1
	play := func() (picture, error) {
		var out bytes.Buffer
		var frame picture
		if err := stream(v, bytes.NewReader(rom), &out, time.Second, true, true, nil); err != nil {
			return frame, err
		}
		err := json.Unmarshal(out.Bytes(), &frame)
		return frame, err
	}
	if _, err := play(); err == nil || v.writes != 0 {
		t.Fatal("accepted a mismatch in the last ROM bank")
	}
	v.rom.banks[65535] = 99
	frame, err := play()
	if err != nil || frame.Command != 256 || len(frame.Raster) != 432 || v.writes != 1 {
		t.Fatalf("clocked bank attach: %v, command %d, raster %d, writes %d", err, frame.Command, len(frame.Raster), v.writes)
	}
}
