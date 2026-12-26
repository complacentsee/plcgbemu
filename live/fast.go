package main

import (
	"bytes"
	"errors"
	"fmt"
	"sync"
	"time"
)

// Fast mode is for a dedicated, single-writer session. The last service in
// each video poll reads the command, just as a separate preflight read would.
// Consume that result at most once and never after a pause, reset or refresh.
const guardLifetime = 5 * time.Millisecond

type reader interface{ Read(string, any) error }
type bulkReader interface {
	reader
	Disconnect() error
}

type videoRead struct {
	Video   []int32 `gologix:"GbVideo[0]"`
	Command int32   `gologix:"GbCommand"`
}

type fastCIP struct {
	multi          func(any, ...any) error
	open           func() (bulkReader, error)
	checked        time.Time
	previous, last time.Duration
}

func (f *fastCIP) consume(now time.Time) bool {
	if f == nil {
		return false
	}
	age := now.Sub(f.checked)
	f.checked = time.Time{}
	return age >= 0 && age < guardLifetime
}

// Start the read slightly before the predicted yield. Prefer an extra
// poll to waiting through a transition on the next short frame.
func (f *fastCIP) delay() time.Duration {
	if f == nil {
		return 0
	}
	return max(0, min(f.previous, f.last, 36*time.Millisecond)-5*time.Millisecond)
}

func (f *fastCIP) observe(full bool, us int32, now time.Time) {
	if f == nil {
		return
	}
	if full || us <= 0 {
		f.checked = time.Time{}
		f.previous, f.last = 0, 0
		return
	}
	f.checked = now
	f.previous, f.last = f.last, time.Duration(us)*time.Microsecond
}

// The main connection participates in bulk reads. Up to three temporary
// readers take disjoint chunks, then disconnect before any further command.
// Failure to open an extra connection simply leaves more work for the others.
func (s *session) bulk(tag string, ranges []sample) error {
	const chunkSize = 110
	count := 0
	for _, area := range ranges {
		count += (len(area.Data) + chunkSize - 1) / chunkSize
	}
	jobs := make(chan sample, count)
	for _, area := range ranges {
		for off := 0; off < len(area.Data); off += chunkSize {
			jobs <- sample{area.Start + off, area.Data[off:min(off+chunkSize, len(area.Data))]}
		}
	}
	close(jobs)
	s.requests += count
	read := func(c reader) error {
		for chunk := range jobs {
			data := make([]int32, len(chunk.Data))
			if err := readArray(c, tag, chunk.Start, data); err != nil {
				return err
			}
			for i, n := range data {
				if n < 0 || n > 255 {
					return fmt.Errorf("bad byte at $%04X", chunk.Start+i)
				}
				chunk.Data[i] = byte(n)
			}
		}
		return nil
	}
	var wg sync.WaitGroup
	var results [4]error
	for i := 1; i < len(results); i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			c, err := s.fast.open()
			if err != nil {
				return
			}
			results[i] = errors.Join(read(c), c.Disconnect())
		}()
	}
	results[0] = read(s.c)
	wg.Wait()
	return errors.Join(results[:]...)
}

func (s *session) compareROM(rom []byte) error {
	if s.fast == nil {
		return compareImage(s, rom)
	}
	tag := "GbMem"
	if len(rom) == 65536 {
		tag = "GbRom"
	}
	actual := make([]byte, len(rom))
	if err := s.bulk(tag, []sample{{0, actual}}); err != nil {
		return err
	}
	if !bytes.Equal(actual, rom) {
		return errors.New("controller cartridge differs")
	}
	return nil
}
