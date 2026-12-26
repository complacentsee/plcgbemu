package main

import (
	"encoding/binary"
	"errors"
	"fmt"
	"sync"
	"time"
)

const (
	pageVersion = 47002
	prefixWords = 24
	tailWords   = (256 - prefixWords) / 2
)

// The main connection owns both page tables. Each additional connection
// owns the same half of each map. A steady scene only needs one page poll.
type displayPages struct {
	version int32
	odd     videoTable
	readers [2]bulkReader
	maps    [2][2]videoTable
	rev     [3]int32
	stamps  [2]int32
	lastUse time.Time
}

func pageIndex(cmd int32) int { return int(cmd >> 8 & 1) }

func (d *displayPages) register(s *session, cmd int32, ref packet) error {
	d.version = ref[1]
	other := 1 - pageIndex(cmd)
	var second packet
	if err := s.Read(fmt.Sprintf("GbVideo[%d]", other*len(second)), second[:]); err != nil {
		return err
	}
	if second[1] != ref[1] || second[0] != second[end] || second[2] != 0 {
		return errors.New("invalid alternate video page")
	}
	if err := d.odd.registerRange(s, "GbVideo", len(second), len(second), "GbCommand"); err != nil {
		return err
	}
	for i, t := range []*videoTable{s.fast.table, &d.odd} {
		want := ref
		if i == other {
			want = second
		}
		var got packet
		s.requests++
		v, err := t.read(&got)
		if err != nil {
			return err
		}
		if v != cmd || got != want {
			return errors.New("display page differs from idle read")
		}
		d.stamps[i] = got[0]
	}
	for half := range d.readers {
		c, err := s.fast.open()
		if err != nil {
			return fmt.Errorf("open map reader: %w", err)
		}
		d.readers[half] = c
		tc, ok := c.(tableClient)
		if !ok {
			return errors.New("map reader lacks data table support")
		}
		for m := range d.maps {
			t := &d.maps[m][half]
			t.client = tc
			start := m*256 + prefixWords + half*tailWords
			if err := t.registerRange(s, "GbMaps", start, tailWords, "GbDone"); err != nil {
				return err
			}
			var want, got [tailWords]int32
			if err := readArray(s, "GbMaps", start, want[:]); err != nil {
				return err
			}
			s.requests++
			done, err := t.readRange(got[:])
			if err != nil {
				return err
			}
			if done != cmd || want != got {
				return errors.New("map table differs from idle read")
			}
		}
	}
	d.lastUse = time.Now()
	return checkIdle(s, cmd)
}

func (d *displayPages) close() error {
	err := d.odd.close()
	for half, c := range d.readers {
		if c != nil {
			for m := range d.maps {
				err = errors.Join(err, d.maps[m][half].close())
			}
			err = errors.Join(err, c.Disconnect())
			d.readers[half] = nil
		}
	}
	return err
}

// Service the idle map connections during the wait for the next page.
func (d *displayPages) keepAlive(s *session, cmd int32) error {
	if time.Since(d.lastUse) < time.Second {
		return nil
	}
	for _, c := range d.readers {
		var owner int32
		s.requests++
		if err := c.Read("GbCommand", &owner); err != nil {
			return err
		}
		if owner != cmd {
			return errors.New("command changed during map reader keepalive")
		}
	}
	d.lastUse = time.Now()
	return nil
}

func unpackWords(dst []byte, words []int32) {
	for i, w := range words {
		binary.LittleEndian.PutUint32(dst[4*i:], uint32(w))
	}
}

func (d *displayPages) fetchMap(s *session, m int, cmd int32, dst []byte) error {
	var wg sync.WaitGroup
	var failures [2]error
	for half := range d.readers {
		s.requests++
		wg.Add(1)
		go func() {
			defer wg.Done()
			var w [tailWords]int32
			done, err := d.maps[m][half].readRange(w[:])
			if err != nil {
				failures[half] = err
				return
			}
			if done != cmd {
				failures[half] = errors.New("map generation changed during transfer")
				return
			}
			unpackWords(dst[half*tailWords*4:], w[:])
		}()
	}
	wg.Wait()
	d.lastUse = time.Now()
	return errors.Join(failures[:]...)
}

// All ranges belong to one completed command. Do not release the next
// command until the required map tails and any tile refresh have arrived.
func (d *displayPages) decode(s *session, p *packet, full bool) (int32, bool, error) {
	cmd := p[0]
	next := [3]int32{p[7], p[8], p[9]}
	for i, v := range next {
		if v < 0 || v > cmd || v != 0 && v < 256 || i > 0 && v == 0 || !full && v < d.rev[i] {
			return 0, false, errors.New("invalid display revision")
		}
	}
	for _, v := range p[50:56] {
		if v < 0 || v > 255 {
			return 0, false, errors.New("invalid LCD register")
		}
	}
	refresh := full || next[0] != d.rev[0]
	check := refresh
	if refresh {
		if err := s.bulk("GbMem", []sample{{0x8000, s.mem[0x8000:0x9800]}}); err != nil {
			return 0, false, err
		}
		d.lastUse = time.Now()
	}
	var changed int32
	for m := range d.maps {
		if !full && next[m+1] == d.rev[m+1] {
			continue
		}
		check = true
		base := 0x9800 + 1024*m
		var data [1024]byte
		start := 56 + prefixWords*m
		unpackWords(data[:], p[start:start+prefixWords])
		if err := d.fetchMap(s, m, cmd, data[4*prefixWords:]); err != nil {
			return 0, false, err
		}
		changed += replaceBytes(s.mem[base:], data[:])
	}
	// A compact raster always checks all four idle tags after the
	// tile and map reads, even on a full refresh.
	if check && !(s.clocked && p[1] == bandVersion) {
		if err := checkIdle(s, cmd); err != nil {
			return 0, false, err
		}
	}
	var sprite [160]byte
	unpackWords(sprite[:], p[10:50])
	changed += replaceBytes(s.mem[0xfe00:], sprite[:])
	for i, a := range [...]int{0xff40, 0xff42, 0xff43, 0xff47, 0xff48, 0xff49} {
		if s.mem[a] != byte(p[50+i]) {
			s.mem[a] = byte(p[50+i])
			changed++
		}
	}
	d.rev = next
	d.stamps[pageIndex(cmd)] = cmd
	return changed, refresh, nil
}

func replaceBytes(dst, src []byte) int32 {
	var n int32
	for i, b := range src {
		if dst[i] != b {
			n++
			dst[i] = b
		}
	}
	return n
}

// Reuse the two idle map connections for disjoint halves of the raster.
// Keep each connection serial. Both reads must finish before the guard or
// any command, even if one connection fails.
func (d *displayPages) raster(s *session, cmd int32, dst []int32) error {
	const chunk = 108
	var wg sync.WaitGroup
	var failures [2]error
	var calls [2]int
	for half, c := range d.readers {
		wg.Add(1)
		go func() {
			defer wg.Done()
			start := 2 * half * chunk
			for i := start; i < start+2*chunk; i += chunk {
				calls[half]++
				if err := readArray(c, "GbRaster", i, dst[i:i+chunk]); err != nil {
					failures[half] = err
					return
				}
			}
		}()
	}
	wg.Wait()
	s.requests += calls[0] + calls[1]
	if err := errors.Join(failures[:]...); err != nil {
		return err
	}
	d.lastUse = time.Now()
	// Read the same four tags as checkIdle in one service packet.
	// Sentinels also reject missing fields on a reset (command zero).
	g := frameGuard{Fault: -1, Ready: -1, Command: -1, Done: -1}
	s.requests++
	if err := s.fast.multi(&g); err != nil {
		return fmt.Errorf("read raster guard: %w", err)
	}
	if g.Fault != 0 || g.Ready != 1 || g.Command != cmd || g.Done != cmd {
		return fmt.Errorf("invalid raster guard for %d: %+v", cmd, g)
	}
	return nil
}

type frameGuard struct {
	Fault   int32 `gologix:"GbFault"`
	Ready   int32 `gologix:"GbReady"`
	Command int32 `gologix:"GbCommand"`
	Done    int32 `gologix:"GbDone"`
}
