package main

import (
	"encoding/binary"
	"errors"
	"fmt"

	"github.com/danomagnum/gologix"
)

// Register the entire contiguous array as one slot. AddTagGroup would
// expand it into an entry for every DINT. The second slot guards ownership.
type tableClient interface {
	CreateDataTableBuffer() (uint16, error)
	DataTableAddTag(uint16, uint16, []byte) (uint16, error)
	DataTableReadBuffer(uint16) (*gologix.CIPItem, error)
	DeleteDataTableBuffer(uint16) error
}

type videoTable struct {
	client             tableClient
	id, video, command uint16
	created            bool
}

func (t *videoTable) register(s *session) error {
	return t.registerRange(s, "GbVideo", 0, len(packet{}), "GbCommand")
}

func (t *videoTable) registerRange(s *session, tag string, start, count int, guard string) error {
	path := gologix.NewPathBuilder().Symbolic(tag)
	if start > 0 {
		path.Element(gologix.CIPElement(start))
	}
	if path.Err != nil {
		return path.Err
	}
	s.requests++
	id, err := t.client.CreateDataTableBuffer()
	if err != nil {
		return fmt.Errorf("create video table: %w", err)
	}
	t.id, t.created = id, true
	s.requests++
	t.video, err = t.client.DataTableAddTag(id, uint16(4*count), path.Bytes())
	if err != nil {
		return fmt.Errorf("register %s: %w", tag, err)
	}
	s.requests++
	t.command, err = t.client.DataTableAddTag(id, 4, gologix.NewPathBuilder().Symbolic(guard).Bytes())
	if err != nil {
		return fmt.Errorf("register %s: %w", guard, err)
	}
	if t.video == t.command {
		return errors.New("duplicate video table batch ID")
	}
	return nil
}

func (t *videoTable) close() error {
	if !t.created {
		return nil
	}
	t.created = false
	if err := t.client.DeleteDataTableBuffer(t.id); err != nil {
		return fmt.Errorf("delete video table %d: %w", t.id, err)
	}
	return nil
}

func (t *videoTable) read(p *packet) (int32, error) {
	return t.readRange(p[:])
}

func (t *videoTable) readRange(p []int32) (int32, error) {
	videoBytes := len(p) * 4
	item, err := t.client.DataTableReadBuffer(t.id)
	if err != nil {
		return 0, fmt.Errorf("read video table: %w", err)
	}
	// Each registration contributes its two-byte batch ID followed by
	// exactly the number of bytes requested. Reject partial or shifted data.
	if item == nil || item.Pos < 0 || item.Pos > len(item.Data) || len(item.Data)-item.Pos != 2+videoBytes+2+4 {
		return 0, errors.New("invalid video table response length")
	}
	b := item.Rest()
	if binary.LittleEndian.Uint16(b) != t.video || binary.LittleEndian.Uint16(b[2+videoBytes:]) != t.command {
		return 0, errors.New("video table batch mismatch")
	}
	for i := range p {
		p[i] = int32(binary.LittleEndian.Uint32(b[2+4*i:]))
	}
	return int32(binary.LittleEndian.Uint32(b[4+videoBytes:])), nil
}
