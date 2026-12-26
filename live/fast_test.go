package main

import (
	"errors"
	"sync/atomic"
	"testing"
	"time"
)

type testReader struct {
	reader
	closed *atomic.Int32
}

func (r testReader) Disconnect() error { r.closed.Add(1); return nil }

func fastSession(v *videoPLC, closed *atomic.Int32) *session {
	return &session{c: v, limit: time.Second, fast: &fastCIP{
		open: func() (bulkReader, error) { return testReader{v, closed}, nil },
		multi: func(dest any, _ ...any) error {
			r := dest.(*videoRead)
			copy(r.Video, v.p[:])
			r.Command = v.regs["GbCommand"]
			return nil
		},
	}}
}

func TestFastBulkAndGuard(t *testing.T) {
	v := newPLC(513)
	v.mem[0xff49] = 123
	var closed atomic.Int32
	s := fastSession(v, &closed)
	p, err := s.attach(make([]byte, 32768))
	if err != nil || p.Video[8357] != 123 || v.writes != 0 || closed.Load() != 6 || p.Requests != 393 {
		t.Fatalf("attach: %v, %d closes, %d calls", err, closed.Load(), p.Requests)
	}
	// A full transfer must never leave a cached guard.
	if !s.fast.checked.IsZero() {
		t.Fatal("guard from full transfer")
	}
	p, err = s.advance(0)
	if err != nil || p.Requests != 3 || p.Command != 768 {
		t.Fatal("expected separate check", p.Requests, err)
	}
	if s.fast.checked.IsZero() {
		t.Fatal("missing command sample")
	}
	s.fast.checked = time.Now()
	p, err = s.advance(2)
	if err != nil || p.Requests != 2 || p.Command != 1026 {
		t.Fatal("expected write and combined read", p.Requests, err)
	}
	v.p[7] = changes + 1
	v.mem[0x8000] = 23
	p, err = s.advance(0)
	if err != nil || !p.Full || p.Video[0] != 23 || closed.Load() != 9 || !s.fast.checked.IsZero() {
		t.Fatal("bad overflow refresh", err)
	}
	v.regs["GbCommand"] = 777
	s.fast.checked = time.Now()
	if _, err = s.advance(-1); err == nil || v.resets != 0 {
		t.Fatal("reset without fresh read")
	}
	s.fast.checked = time.Now().Add(-guardLifetime)
	if _, err = s.advance(0); err == nil || v.writes != 3 {
		t.Fatal("stale check allowed another write")
	}
}

func TestFastPollRejectsChangedOwnerAndFaults(t *testing.T) {
	v := newPLC(512)
	s := fastSession(v, new(atomic.Int32))
	v.regs["GbCommand"] = 769
	if _, err := s.capture(512, false); err == nil || !s.fast.checked.IsZero() {
		t.Fatal("ignored command change")
	}
	v.regs["GbCommand"] = 512
	v.p[2] = 6
	if _, err := s.capture(512, false); err == nil || !s.fast.checked.IsZero() {
		t.Fatal("ignored guest fault")
	}
	s.fast.multi = func(any, ...any) error { return errors.New("unsupported service") }
	if _, err := s.capture(512, false); err == nil {
		t.Fatal("ignored multi-service failure")
	}
}

func TestFastExpiryAndDelay(t *testing.T) {
	f := new(fastCIP)
	now := time.Now()
	f.observe(false, 35000, now, 1)
	if !f.consume(now) || f.consume(now) || f.delay() != 0 {
		t.Fatal("guard reuse or early delay")
	}
	f.observe(false, 50000, now, 1)
	if f.consume(now.Add(guardLifetime)) || f.delay() != 30*time.Millisecond {
		t.Fatal("expiration or delay")
	}
	f.observe(false, 1000000, now, 1)
	if f.delay() != 31*time.Millisecond {
		t.Fatal("delay must be bounded")
	}
	f.observe(true, 5000000, now, 1)
	if f.consume(now) || f.delay() != 0 {
		t.Fatal("stale estimate after transition")
	}
}

func TestFastBulkReaderFallbackAndBadROM(t *testing.T) {
	v := newPLC(256)
	s := fastSession(v, new(atomic.Int32))
	s.fast.open = func() (bulkReader, error) { return nil, errors.New("connection capacity") }
	if _, err := s.attach(make([]byte, 32768)); err != nil {
		t.Fatal(err)
	}
	for _, bad := range []int32{1, 256, -1} {
		v.mem[32767] = bad
		if _, err := s.attach(make([]byte, 32768)); err == nil || v.writes != 0 {
			t.Fatal("accepted invalid ROM", bad)
		}
	}
}

func TestFastPollBackoff(t *testing.T) {
	f := new(fastCIP)
	now := time.Now()
	const us = 20000
	f.observe(false, us, now, 2)
	f.observe(false, us, now, 2)
	if f.delay() != 15*time.Millisecond {
		t.Fatal("learned without two samples")
	}
	f.observe(false, us, now, 2)
	if f.delay() != 15500*time.Microsecond {
		t.Fatal("miss did not delay next poll")
	}
	f.observe(false, us, now, 1)
	if f.delay() != 15425*time.Microsecond {
		t.Fatal("first read did not move earlier")
	}
	f.observe(false, 50000, now, 5)
	if f.delay() != 15425*time.Microsecond {
		t.Fatal("learned from a slow transition")
	}
	for i := 0; i < 30; i++ {
		f.observe(false, us, now, 2)
	}
	if f.delay() != 20*time.Millisecond {
		t.Fatal("delayed past predicted publication")
	}
	for i := 0; i < 100; i++ {
		f.observe(false, us, now, 1)
	}
	if f.delay() != 15*time.Millisecond {
		t.Fatal("exceeded maximum lead")
	}
	f.observe(false, us, now, 2)
	f.observe(true, us, now, 2)
	if f.backoff != 0 || f.delay() != 0 || f.consume(now) {
		t.Fatal("learned state after refresh")
	}
}
