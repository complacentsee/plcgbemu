package main

import (
	"bytes"
	"encoding/binary"
	"errors"
	"io"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/danomagnum/gologix"
)

type tablePLC struct {
	*videoPLC
	creates, adds, reads, deletes int
	fail                          string
}

func (c *tablePLC) CreateDataTableBuffer() (uint16, error) {
	c.creates++
	if c.fail == "create" {
		return 0, errors.New("create failed")
	}
	return 23, nil
}
func (c *tablePLC) DataTableAddTag(id, size uint16, path []byte) (uint16, error) {
	c.adds++
	name, n := "GbVideo", uint16(420)
	if c.adds == 2 {
		name, n = "GbCommand", 4
	}
	if id != 23 || c.adds > 2 || size != n || !bytes.Equal(path, gologix.NewPathBuilder().Symbolic(name).Bytes()) {
		return 0, errors.New("unexpected slot")
	}
	if c.fail == name {
		return 0, errors.New("registration failed")
	}
	return uint16(c.adds + 6), nil
}
func (c *tablePLC) DeleteDataTableBuffer(id uint16) error {
	c.deletes++
	if id != 23 || c.fail == "delete" {
		return errors.New("delete failed")
	}
	return nil
}
func (c *tablePLC) DataTableReadBuffer(id uint16) (*gologix.CIPItem, error) {
	c.reads++
	if id != 23 || c.fail == "read" {
		return nil, errors.New("read failed")
	}
	// Include a consumed prefix to check the CIPItem cursor.
	b := make([]byte, 430)
	binary.LittleEndian.PutUint16(b[2:], 7)
	for i, n := range c.p {
		binary.LittleEndian.PutUint32(b[4+i*4:], uint32(n))
	}
	binary.LittleEndian.PutUint16(b[424:], 8)
	binary.LittleEndian.PutUint32(b[426:], uint32(c.regs["GbCommand"]))
	switch c.fail {
	case "short":
		b = b[:len(b)-1]
	case "long":
		b = append(b, 0)
	case "first":
		b[2]++
	case "last":
		b[424]++
	case "stale":
		b[4+4*99]++
	case "owner":
		b[426]++
	case "fault":
		b[4+4*2]++
	}
	return &gologix.CIPItem{Data: b, Pos: 2}, nil
}

func streamTable(c *tablePLC, keys string) error {
	s := fastSession(c.videoPLC, new(atomic.Int32))
	s.fast.table = &videoTable{client: c}
	s.fast.multi = nil // No multi-service request, including on attach.
	input := bytes.NewBuffer(make([]byte, 32768))
	input.WriteString(keys)
	return stream(c, input, io.Discard, time.Second, false, false, s.fast)
}

func TestDataTableStream(t *testing.T) {
	c := &tablePLC{videoPLC: newPLC(513)}
	c.p[7], c.p[8], c.p[9], c.p[10] = 3, 0x800001, 0x800002, 0xfe0163
	if err := streamTable(c, "1\n-1\n2\n"); err != nil {
		t.Fatal(err)
	}
	if c.creates != 1 || c.adds != 2 || c.reads != 5 || c.deletes != 1 || c.writes != 4 || c.resets != 1 {
		t.Fatalf("lifecycle %d %d %d %d, writes %d, resets %d", c.creates, c.adds, c.reads, c.deletes, c.writes, c.resets)
	}
}

func TestDataTableRejectsBeforeWriteAndCleansUp(t *testing.T) {
	for _, name := range []string{"create", "GbVideo", "GbCommand", "read", "short", "long", "first", "last", "stale", "owner", "fault", "delete"} {
		t.Run(name, func(t *testing.T) {
			c := &tablePLC{videoPLC: newPLC(513), fail: name}
			keys := "1\n"
			if name == "delete" {
				keys = ""
			}
			err := streamTable(c, keys)
			want := 1
			if name == "create" {
				want = 0
			}
			if err == nil || c.deletes != want || c.writes != 0 {
				t.Fatalf("err %v, deletes %d, writes %d", err, c.deletes, c.writes)
			}
		})
	}
	c := &tablePLC{videoPLC: newPLC(513)}
	c.mem[100] = 1
	if err := streamTable(c, "1\n"); err == nil || !strings.Contains(err.Error(), "image check") || c.creates != 0 {
		t.Fatalf("unexpected registration for a different cartridge: %v", err)
	}
}
