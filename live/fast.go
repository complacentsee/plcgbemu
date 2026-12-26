package main

import (
	"bytes"
	"errors"
	"fmt"
	"sync"
	"time"
)

// Fast mode is for a dedicated, single-writer session. The last slot in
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
	pages          *displayPages
	table          *videoTable
	multi          func(any, ...any) error
	open           func() (bulkReader, error)
	checked        time.Time
	previous, last time.Duration
	backoff        time.Duration
}

func (f *fastCIP) readVideo(p *packet) (int32, error) {
	if f.table != nil {
		return f.table.read(p)
	}
	m := videoRead{Video: p[:]}
	if err := f.multi(&m); err != nil {
		return 0, fmt.Errorf("read video and command: %w", err)
	}
	return m.Command, nil
}

func (f *fastCIP) consume(now time.Time) bool {
	if f == nil {
		return false
	}
	age := now.Sub(f.checked)
	f.checked = time.Time{}
	return age >= 0 && age < guardLifetime
}

// Start the read while the controller is still working. A quick round trip
// can reach it before publication, costing an entire additional request.
const maxLead = 5 * time.Millisecond

func (f *fastCIP) delay() time.Duration {
	if f == nil {
		return 0
	}
	return min(31*time.Millisecond, max(0, min(f.previous, f.last)-maxLead+f.backoff))
}

func (f *fastCIP) observe(full bool, us int32, now time.Time, polls int) {
	if f == nil {
		return
	}
	if full || us <= 0 {
		f.checked = time.Time{}
		f.previous, f.last, f.backoff = 0, 0, 0
		return
	}
	elapsed := time.Duration(us) * time.Microsecond
	predicted := min(f.previous, f.last)
	// Only learn from comparable frames. A scene change or a capped wait
	// tells us little about the network. Back off faster than we probe.
	if predicted > 0 && f.delay() < 31*time.Millisecond &&
		elapsed >= predicted-2*time.Millisecond && elapsed <= predicted+2*time.Millisecond {
		if polls > 1 {
			f.backoff = min(maxLead, f.backoff+500*time.Microsecond)
		} else {
			f.backoff = max(0, f.backoff-75*time.Microsecond)
		}
	}
	f.checked = now
	f.previous, f.last = f.last, elapsed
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
			if pages := s.fast.pages; pages != nil && pages.readers[0] != nil {
				if i <= len(pages.readers) {
					results[i] = read(pages.readers[i-1])
				}
				return
			}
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

// Clocked updates on slower controllers can run for hundreds of ms.
// Allow a 25% early finish and cap the wait to service connection
// keepalives and to bound the cost of a sudden scene change.
func (f *fastCIP) clockDelay() time.Duration {
	early := min(f.previous, f.last) * 3 / 4
	return max(f.delay(), min(early, 300*time.Millisecond))
}
