package main

import "errors"

const (
	bandVersion = 47003
	maxBands    = 8
	bandWords   = 5 + 4*maxBands
)

// Fetch the summary and its command guard in one Multiple Service Packet.
// Both ends are stamped after the controller completes the raster.
type bandRead struct {
	Words   []int32 `gologix:"GbBands[0]"`
	Fault   int32   `gologix:"GbFault"`
	Ready   int32   `gologix:"GbReady"`
	Command int32   `gologix:"GbCommand"`
	Done    int32   `gologix:"GbDone"`
}

func (d *displayPages) bands(s *session, cmd int32, dst []int32) ([]byte, error) {
	b := bandRead{Words: make([]int32, bandWords), Fault: -1, Ready: -1, Command: -1, Done: -1}
	s.requests++
	if err := s.fast.multi(&b); err != nil {
		return nil, err
	}
	w := b.Words
	if len(w) != bandWords || w[0] != cmd || w[bandWords-1] != cmd || b.Fault != 0 || b.Ready != 1 || b.Command != cmd || b.Done != cmd {
		return nil, errors.New("invalid raster summary guard")
	}
	if w[2] < 0 || w[2] > 255 || w[3] < 0 || w[3] > 255 {
		return nil, errors.New("invalid window position")
	}
	if w[1] == 0 {
		// More changes than fit. Recheck ownership after the full transfer.
		if err := d.raster(s, cmd, dst); err != nil {
			return nil, err
		}
	} else if err := expandBands(w[4:bandWords-1], int(w[1]), dst); err != nil {
		return nil, err
	}
	if s.mem[0xff40]&0x20 != 0 {
		return []byte{byte(w[2]), byte(w[3])}, nil
	}
	return nil, nil
}

func expandBands(words []int32, count int, dst []int32) error {
	if count < 1 || count > maxBands || len(words) < 4*count || len(dst) != 432 || words[0] != 0 {
		return errors.New("invalid raster band count or first row")
	}
	for i := 0; i < count; i++ {
		b := words[4*i:]
		start, stop := int(b[0]), 144
		if i+1 < count {
			stop = int(b[4])
		}
		if start < 0 || start >= stop || stop > 144 || b[1] < 0 || b[1] > 0xffffff || b[2] < 0 || b[2] > 0xffffff {
			return errors.New("invalid raster band")
		}
		// The low byte is WX. A visible window starts with bit 16
		// set and consumes one window row per displayed scanline.
		win := b[3]
		if win != 0 && (win>>16 != 1 || win&255 >= 167 || int(win>>8&255)+stop-start > 144) {
			return errors.New("invalid raster window")
		}
		for y := start; y < stop; y++ {
			dst[y], dst[y+144], dst[y+288] = b[1], b[2], win
			if win != 0 {
				win += 256
			}
		}
	}
	return nil
}
