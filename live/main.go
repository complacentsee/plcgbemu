// Command live validates deterministic traces on an already running PLCGBemu project.
// The only write path is GbCommand. Project deployment and mode changes are separate.
package main

import (
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"os"
	"time"

	"github.com/danomagnum/gologix"
	"github.com/danomagnum/gologix/canned"
)

type controller interface {
	reader
	Write(string, any) error
}

type sample struct {
	Start int
	Data  []byte
}
type frame struct {
	Command, PC, Blocks, Scans int32
	Ranges                     []sample
}
type result struct {
	Command, PC, Blocks, Scans, FrameUs int32
	RoundTripUs                         int64
	Bytes                               int
}

func read(c controller, name string) (int32, error) {
	var v int32
	if err := c.Read(name, &v); err != nil {
		return 0, fmt.Errorf("read %s: %w", name, err)
	}
	return v, nil
}

func (r sample) valid() error {
	if r.Start < 0 || r.Start >= 65536 || len(r.Data) == 0 || len(r.Data) > 65536-r.Start {
		return errors.New("invalid sample range")
	}
	return nil
}

func validImage(rom []byte) bool {
	if len(rom) != 32768 && len(rom) != 65536 {
		return false
	}
	kind := byte(len(rom)/32768 - 1)
	return rom[0x147] == kind && rom[0x148] == kind && rom[0x149] == 0
}

func compareImage(c controller, rom []byte) error {
	if !validImage(rom) {
		return errors.New("invalid cartridge header or size")
	}
	// A banked image lives in a separate, read-only global array. Never
	// substitute the initial 32 KiB view for a complete cartridge check.
	if len(rom) == 65536 {
		return compareTag(c, "GbRom", sample{0, rom})
	}
	return compare(c, sample{0, rom})
}

func compare(c controller, r sample) error {
	return compareTag(c, "GbMem", r)
}

func compareTag(c controller, tag string, r sample) error {
	if err := r.valid(); err != nil {
		return err
	}
	for i := 0; i < len(r.Data); i += 110 {
		end := min(i+110, len(r.Data))
		data := make([]int32, end-i)
		if err := readArray(c, tag, r.Start+i, data); err != nil {
			return err
		}
		for j, b := range data {
			if b != int32(r.Data[i+j]) {
				return fmt.Errorf("guest $%04X: PLC %d, expected %d", r.Start+i+j, b, r.Data[i+j])
			}
		}
	}
	return nil
}

func healthy(c controller) error {
	fault, err := read(c, "GbFault")
	if err != nil {
		return err
	}
	if fault != 0 {
		pc, _ := read(c, "GbFaultPC")
		return fmt.Errorf("guest fault %d at block $%04X", fault, pc)
	}
	return nil
}

func checkIdle(c controller, previous int32) error {
	if err := healthy(c); err != nil {
		return err
	}
	for _, reg := range []string{"GbReady", "GbCommand", "GbDone"} {
		v, err := read(c, reg)
		if err != nil {
			return err
		}
		want := previous
		if reg == "GbReady" {
			want = 1
		}
		if v != want {
			return fmt.Errorf("%s=%d, expected %d; need a ready project and exclusive session", reg, v, want)
		}
	}
	return nil
}

func step(c controller, prev int32, f frame, limit time.Duration) (result, error) {
	var r result
	if f.Command < 256 || f.Command>>8 != (prev>>8)+1 || f.PC < 256 || f.PC >= 32768 || f.Scans < 1 || f.Blocks < 1 {
		return r, errors.New("invalid trace or out-of-order sequence")
	}
	if len(f.Ranges) == 0 || (prev == 0 && f.Command != 256) {
		return r, errors.New("missing samples or invalid initial command")
	}
	for _, v := range f.Ranges {
		if err := v.valid(); err != nil {
			return r, err
		}
	}
	if err := checkIdle(c, prev); err != nil {
		return r, err
	}
	start := time.Now()
	if err := c.Write("GbCommand", f.Command); err != nil {
		return r, err
	}
	for {
		done, err := read(c, "GbDone")
		if err != nil {
			return r, err
		}
		if done == f.Command {
			break
		}
		if done != 0 && done != prev {
			return r, fmt.Errorf("unexpected echo %d", done)
		}
		if err := healthy(c); err != nil {
			return r, err
		}
		if time.Since(start) > limit {
			return r, fmt.Errorf("no echo after %s", limit)
		}
		time.Sleep(2 * time.Millisecond)
	}
	r.Command = f.Command
	r.RoundTripUs = time.Since(start).Microseconds()
	for _, field := range []struct {
		name string
		dst  *int32
	}{
		{"GbPC", &r.PC}, {"GbScans", &r.Scans}, {"GbBlocks", &r.Blocks}, {"GbFrameUs", &r.FrameUs},
	} {
		v, err := read(c, field.name)
		if err != nil {
			return r, err
		}
		*field.dst = v
	}
	if f.PC != r.PC || f.Blocks != r.Blocks || f.Scans != r.Scans {
		return r, fmt.Errorf("PC/blocks/scans: PLC $%04X/%d/%d, model $%04X/%d/%d", r.PC, r.Blocks, r.Scans, f.PC, f.Blocks, f.Scans)
	}
	for _, v := range f.Ranges {
		if err := compare(c, v); err != nil {
			return r, err
		}
		r.Bytes += len(v.Data)
	}
	return r, checkIdle(c, f.Command)
}

func verify(c controller, in io.Reader, out io.Writer, limit time.Duration) error {
	dec := json.NewDecoder(in)
	dec.DisallowUnknownFields()
	enc := json.NewEncoder(out)
	var header struct{ ROM []byte }
	if err := dec.Decode(&header); err != nil {
		return err
	}
	if !validImage(header.ROM) {
		return errors.New("expected a 32 KiB ROM or 64 KiB MBC1 image")
	}
	if err := checkIdle(c, 0); err != nil {
		return err
	}
	if err := compareImage(c, header.ROM); err != nil {
		return fmt.Errorf("image check: %w", err)
	}
	var prev int32
	for {
		var f frame
		err := dec.Decode(&f)
		if errors.Is(err, io.EOF) && prev != 0 {
			return nil
		}
		if err != nil {
			return err
		}
		r, err := step(c, prev, f, limit)
		if err != nil {
			return fmt.Errorf("command %d: %w", f.Command, err)
		}
		if err := enc.Encode(r); err != nil {
			return err
		}
		prev = f.Command
	}
}

func run() error {
	host := flag.String("controller", "", "dedicated test controller address or host:port (required)")
	slot := flag.Int("slot", 0, "controller slot")
	banked := flag.Bool("mbc1", false, "expect a 64 KiB MBC1 image in stream mode")
	fast := flag.Bool("fast-cip", false, "dedicated single-writer stream with multi-service polls and bulk readers")
	buffered := flag.Bool("buffered", false, "exclusive stream with alternating packed display pages and two map readers")
	table := flag.Bool("data-table", false, "exclusive stream with registered CIP video table and fast polling")
	clocked := flag.Bool("clocked", false, "read scanline data from a clocked project")
	video := flag.Bool("stream", false, "drive a local display from stdin, using GbCommand")
	execute := flag.Bool("execute", false, "write GbCommand for a matching trace on stdin")
	limit := flag.Duration("timeout", 15*time.Second, "response deadline per command")
	flag.Parse()
	if *buffered {
		*table = true
	}
	if *table && !*video {
		return errors.New("-data-table requires -stream")
	}
	if *clocked && (!*video || *banked) {
		return errors.New("-clocked requires an unbanked stream")
	}
	if *fast && !*video {
		return errors.New("-fast-cip requires -stream")
	}
	if *banked && !*video {
		return errors.New("-mbc1 requires -stream")
	}
	if *video && *execute {
		return errors.New("choose -stream or -execute")
	}
	if *host == "" || *slot < 0 || *slot > 255 || *limit <= 0 {
		return errors.New("specify -controller and a valid slot/timeout")
	}
	open := func() (*gologix.Client, error) {
		c := gologix.NewClient(*host)
		path, err := gologix.ParsePath(fmt.Sprintf("1,%d", *slot))
		if err != nil {
			return nil, err
		}
		c.Controller.Path = path
		c.AutoConnect = false
		c.ConnectionSize = 500
		if err = c.Connect(); err != nil {
			return nil, err
		}
		return c, nil
	}
	c, err := open()
	if err != nil {
		return err
	}
	defer c.Disconnect()
	check := func() error {
		faults, err := canned.GetFaults(c)
		if err != nil {
			return err
		}
		fmt.Fprintf(os.Stderr, "Controller faults: major=%d minor=%d\n", faults.MajorCount, faults.MinorCount)
		if faults.MajorType != 0 || faults.MinorType != 0 || faults.MajorCount != 0 || faults.MinorCount != 0 {
			return fmt.Errorf("controller faults: %+v", faults)
		}
		return nil
	}
	if err := check(); err != nil {
		return err
	}
	if *video {
		var mode *fastCIP
		if *fast || *table {
			mode = &fastCIP{multi: c.ReadMulti, open: func() (bulkReader, error) { return open() }}
			if *table {
				mode.table = &videoTable{client: c}
				if *buffered {
					mode.pages = &displayPages{odd: videoTable{client: c}}
				}
			}
		}
		return errors.Join(stream(c, os.Stdin, os.Stdout, *limit, *banked, *clocked, mode), check())
	}
	if !*execute {
		for _, name := range []string{"GbReady", "GbDone", "GbCommand", "GbPC", "GbBlocks", "GbScans", "GbFrameUs", "GbFault", "GbFaultPC"} {
			n, err := read(c, name)
			if err != nil {
				return err
			}
			fmt.Println(name, n)
		}
		return healthy(c)
	}
	return errors.Join(verify(c, os.Stdin, os.Stdout, *limit), check())
}
func main() {
	if err := run(); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}

func readWords(c controller, addr int, data []int32) error {
	return readArray(c, "GbMem", addr, data)
}

func readArray(c reader, tag string, addr int, data []int32) error {
	name := fmt.Sprintf("%s[%d]", tag, addr)
	// gologix returns a scalar for a one-element read, including a short tail.
	var dst any = data
	if len(data) == 1 {
		dst = &data[0]
	}
	if err := c.Read(name, dst); err != nil {
		return fmt.Errorf("read %s: %w", name, err)
	}
	return nil
}
