package main

import (
	"bufio"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"time"
)

// One connected read contains the published command twice, the frame's
// counters and up to 96 ordered writes to the LCD address space.
const videoVersion = 47001
const changes = 96
const end = 8 + changes

type packet [end + 1]int32

type session struct {
	clocked  bool
	c        controller
	limit    time.Duration
	last     int32
	mem      [65536]byte
	requests int
	fast     *fastCIP
}

func (s *session) Read(name string, v any) error {
	s.requests++
	return s.c.Read(name, v)
}
func (s *session) Write(name string, v any) error {
	s.requests++
	return s.c.Write(name, v)
}

type picture struct {
	Raster                                       []int32 `json:",omitempty"`
	Command, PC, Blocks, Scans, FrameUs, Changes int32
	Requests                                     int
	Full                                         bool
	Video                                        []byte
}

const displayBytes = 8192 + 160 + 6

var areas = [][2]int{{0x8000, 0xa000}, {0xfe00, 0xfea0}, {0xff40, 0xff41}, {0xff42, 0xff44}, {0xff47, 0xff4a}}

func (s *session) refresh() error {
	if s.fast != nil {
		var ranges []sample
		for _, span := range areas {
			ranges = append(ranges, sample{span[0], s.mem[span[0]:span[1]]})
		}
		return s.bulk("GbMem", ranges)
	}
	for _, span := range areas {
		for i := span[0]; i < span[1]; i += 110 {
			data := make([]int32, min(110, span[1]-i))
			if err := readWords(s, i, data); err != nil {
				return err
			}
			for j, n := range data {
				if n < 0 || n > 255 {
					return fmt.Errorf("bad byte at $%04X", i+j)
				}
				s.mem[i+j] = byte(n)
			}
		}
	}
	return nil
}

func (s *session) apply(words []int32) error {
	for _, x := range words {
		addr := int(x >> 8)
		valid := false
		for _, span := range areas {
			if span[0] <= addr && addr < span[1] {
				valid = true
				break
			}
		}
		if !valid {
			return fmt.Errorf("invalid video address $%04X", addr)
		}
		s.mem[addr] = byte(x)
	}
	return nil
}

func (s *session) poll(cmd int32) (packet, error) {
	var p packet
	version, name := int32(videoVersion), "GbVideo[0]"
	if f := s.fast; f != nil && f.pages != nil {
		version = pageVersion
		if pageIndex(cmd) == 1 {
			name = "GbVideo[105]"
		}
	}
	// Before table registration, take a plain read to verify the layout.
	if f := s.fast; f != nil && (f.table == nil || f.table.created) {
		s.requests++
		read := f.readVideo
		if f.pages != nil && pageIndex(cmd) == 1 {
			read = f.pages.odd.read
		}
		command, err := read(&p)
		if err != nil {
			return p, err
		}
		if command != cmd {
			return p, errors.New("controller command changed during video read")
		}
	} else if err := s.Read(name, p[:]); err != nil {
		return p, fmt.Errorf("read GbVideo (requires a video-enabled build): %w", err)
	}
	if f := s.fast; f != nil && f.pages != nil {
		if f.pages.version != 0 {
			version = f.pages.version
		} else if s.clocked && p[1] == bandVersion {
			version = bandVersion
		}
	}
	if p[1] != version {
		return p, errors.New("unsupported video protocol")
	}
	if p[2] != 0 {
		return p, fmt.Errorf("guest fault %d at $%04X", p[2], p[3])
	}
	return p, nil
}

func (s *session) capture(cmd int32, full bool) (picture, error) {
	var out picture
	deadline := time.Now().Add(s.limit)
	var pages *displayPages
	if s.fast != nil {
		pages = s.fast.pages
	}
	old := s.last
	if pages != nil {
		old = pages.stamps[pageIndex(cmd)]
	}
	if !full {
		started := time.Now()
		if pages != nil {
			if err := pages.keepAlive(s, cmd); err != nil {
				return out, err
			}
		}
		wait := s.fast.delay()
		if pages != nil && s.clocked {
			wait = s.fast.clockDelay()
		}
		if wait > 0 && wait < s.limit {
			time.Sleep(wait - time.Since(started))
		}
	}
	for polls := 1; ; polls++ {
		if pages != nil && polls > 1 {
			if err := pages.keepAlive(s, cmd); err != nil {
				return out, err
			}
		}
		p, err := s.poll(cmd)
		received := time.Now()
		if err != nil {
			return out, err
		}
		if p[0] == cmd && p[end] == cmd {
			if p[4] < 1 || p[5] < 1 || pages == nil && (p[7] < 0 || p[7] > changes+1) {
				return out, errors.New("invalid video packet")
			}
			if pages != nil {
				p[7], full, err = pages.decode(s, &p, full)
				if err != nil {
					return out, err
				}
			} else if full || p[7] > changes {
				full = true
				if err := s.refresh(); err != nil {
					return out, err
				}
				if err := checkIdle(s, cmd); err != nil {
					return out, err
				}
			} else if err := s.apply(p[8 : 8+p[7]]); err != nil {
				return out, err
			}
			// Older layouts omit WY and WX. The compact layout returns
			// both registers in the same packet as the raster guard.
			compact := pages != nil && p[1] == bandVersion
			var window []byte
			if !compact && s.mem[0xff40]&0x20 != 0 {
				var pos [2]int32
				if err := readWords(s, 0xff4a, pos[:]); err != nil {
					return out, err
				}
				if pos[0] < 0 || pos[0] > 255 || pos[1] < 0 || pos[1] > 255 {
					return out, errors.New("invalid window position")
				}
				if err := checkIdle(s, cmd); err != nil {
					return out, err
				}
				window = []byte{byte(pos[0]), byte(pos[1])}
			}
			var raster []int32
			if s.clocked {
				raster = make([]int32, 432)
				if compact {
					window, err = pages.bands(s, cmd, raster)
					if err != nil {
						return out, err
					}
					received = time.Now()
				} else if pages != nil {
					if err := pages.raster(s, cmd, raster); err != nil {
						return out, err
					}
					received = time.Now()
				} else {
					for start := 0; start < len(raster); start += 108 {
						if err := readArray(s, "GbRaster", start, raster[start:start+108]); err != nil {
							return out, err
						}
					}
					if err := checkIdle(s, cmd); err != nil {
						return out, err
					}
				}
			}
			s.last = cmd
			s.fast.observe(full, p[6], received, polls)
			out = picture{Raster: raster, Command: cmd, PC: p[3], Blocks: p[4], Scans: p[5], FrameUs: p[6], Changes: p[7], Requests: s.requests, Full: full}
			out.Video = make([]byte, 0, displayBytes+len(window))
			for _, area := range areas {
				out.Video = append(out.Video, s.mem[area[0]:area[1]]...)
			}
			out.Video = append(out.Video, window...)
			return out, nil
		}
		if (p[0] != 0 && p[0] != old && p[0] != cmd) || (p[end] != 0 && p[end] != old && p[end] != cmd) {
			return out, errors.New("another client advanced the display")
		}
		if time.Now().After(deadline) {
			return out, fmt.Errorf("no video echo for %d", cmd)
		}
		// Startup and scene changes can take seconds. Stop issuing
		// a read every millisecond after sustained misses.
		interval := time.Millisecond
		if s.fast != nil && polls >= 10 {
			interval = 15 * time.Millisecond
		}
		if remaining := time.Until(deadline); remaining > 0 {
			time.Sleep(min(remaining, interval))
		}
	}
}

func (s *session) attach(rom []byte) (picture, error) {
	prev, err := read(s, "GbDone")
	if err != nil {
		return picture{}, err
	}
	if !validImage(rom) || (prev != 0 && prev < 256) {
		return picture{}, errors.New("invalid cartridge or command")
	}
	if err := checkIdle(s, prev); err != nil {
		return picture{}, err
	}
	reference, err := s.poll(prev)
	if err != nil {
		return picture{}, err
	}
	if err := s.compareROM(rom); err != nil {
		return picture{}, fmt.Errorf("image check: %w", err)
	}
	if err := checkIdle(s, prev); err != nil {
		return picture{}, err
	}
	if s.fast != nil && s.fast.table != nil {
		// Compare a plain array read with the registered layout on the idle
		// project. Never issue a command until all 105 DINTs agree.
		if err := s.fast.table.register(s); err != nil {
			return picture{}, err
		}
		if d := s.fast.pages; d != nil {
			if err := d.register(s, prev, reference); err != nil {
				return picture{}, err
			}
		} else {
			actual, err := s.poll(prev)
			if err != nil {
				return picture{}, err
			}
			if actual != reference {
				return picture{}, errors.New("video table differs from idle GbVideo")
			}
		}
	}
	s.last = prev
	if prev == 0 {
		return s.advance(0)
	}
	return s.capture(prev, true)
}

func (s *session) advance(keys int) (picture, error) {
	s.requests = 0
	if keys < -1 || keys > 255 {
		return picture{}, errors.New("expected a button byte or reset")
	}
	fresh := s.fast.consume(time.Now())
	if keys == -1 || !fresh {
		if err := s.exclusive(); err != nil {
			return picture{}, err
		}
	}
	if keys == -1 {
		if err := s.Write("GbCommand", int32(-1)); err != nil {
			return picture{}, err
		}
		deadline := time.Now().Add(s.limit)
		for {
			v, err := read(s, "GbCommand")
			if err != nil {
				return picture{}, err
			}
			if v == 0 {
				ready, err := read(s, "GbReady")
				if err != nil {
					return picture{}, err
				}
				if ready == 1 {
					break
				}
			} else if v != -1 {
				return picture{}, fmt.Errorf("unexpected reset response %d", v)
			}
			if time.Now().After(deadline) {
				return picture{}, errors.New("reset timed out")
			}
			time.Sleep(10 * time.Millisecond)
		}
		if err := checkIdle(s, 0); err != nil {
			return picture{}, err
		}
		if s.fast != nil && s.fast.pages != nil {
			s.fast.pages.stamps = [2]int32{}
			s.fast.pages.rev = [3]int32{}
		}
		s.last = 0
		keys = 0
	}
	cmd := (s.last &^ 255) + 256 | int32(keys)
	if cmd < 256 {
		return picture{}, errors.New("sequence exhausted, start a fresh session")
	}
	if err := s.Write("GbCommand", cmd); err != nil {
		return picture{}, err
	}
	return s.capture(cmd, s.last == 0)
}

func (s *session) exclusive() error {
	v, err := read(s, "GbCommand")
	if err != nil {
		return err
	}
	if v != s.last {
		return errors.New("controller command changed, stopping viewer")
	}
	return nil
}

// Read one ROM, then a button mask per line. Never advance while idle.
func stream(c controller, in io.Reader, out io.Writer, limit time.Duration, banked, clocked bool, fast *fastCIP) (err error) {
	if fast != nil && fast.table != nil {
		defer func() { err = errors.Join(err, fast.table.close()) }()
		if fast.pages != nil {
			defer func() { err = errors.Join(err, fast.pages.close()) }()
		}
	}
	s := &session{c: c, limit: limit, fast: fast, clocked: clocked}
	src := bufio.NewReader(in)
	size := 32768
	if banked {
		size *= 2
	}
	rom := make([]byte, size)
	if _, err := io.ReadFull(src, rom); err != nil {
		return err
	}
	first, err := s.attach(rom)
	if err != nil {
		return err
	}
	enc := json.NewEncoder(out)
	if err := enc.Encode(first); err != nil {
		return err
	}
	inputs := make(chan int)
	failure := make(chan error, 1)
	go func() {
		for {
			var keys int
			if _, err := fmt.Fscanln(src, &keys); err != nil {
				failure <- err
				return
			}
			inputs <- keys
		}
	}()
	lastActivity := time.Now()
	tick := time.NewTicker(time.Second)
	defer tick.Stop()
	for {
		select {
		case err := <-failure:
			if errors.Is(err, io.EOF) {
				return nil
			}
			return err
		case keys := <-inputs:
			f, err := s.advance(keys)
			if err != nil {
				return err
			}
			if err := enc.Encode(f); err != nil {
				return err
			}
			lastActivity = time.Now()
		case <-tick.C:
			if fast != nil && fast.pages != nil && time.Since(lastActivity) >= 500*time.Millisecond {
				if err := fast.pages.keepAlive(s, s.last); err != nil {
					return err
				}
			}
			if s.fast != nil && time.Since(lastActivity) < 500*time.Millisecond {
				continue
			}
			if err := s.exclusive(); err != nil {
				return err
			}
		}
	}
}
