"""Check clocked ROM blocks against the four-dot scheduler on synthetic programs."""

import unittest
from xml.etree import ElementTree as ET

from plcgb import clockcode, logix, runtime
from plcgb.cycle_eval import compile_actions
from plcgb.model import Machine
from plcgb.target import Schedule
from tests.test_clocked_banks import cartridge
from tools.idle_cost import OAM_SCRATCH, check_boundary, elapsed, measure


def model(rom, starts=()):
    return Machine(
        rom,
        runtime=True,
        clocked=True,
        rom_aot=True,
        skip_idle=bool(starts),
        clock_blocks=starts,
    )


class ClockCodeTests(unittest.TestCase):
    def compare(self, rom, start=256, *, pc=256, setup=None, compiled=True, **initial):
        full, fast = model(rom), model(rom, (start,))
        for m in (full, fast):
            m.state.update(GbPC=pc, GbLine=5, GbMode=3, GbDot=104, GbBlank=252)
            m.state.update(initial)
            if setup:
                setup(m)
        fast.cycle_step(fast.state)
        self.assertEqual(fast.state["GbRetire"] == 2, compiled)
        for _ in range(fast.state["GbStride"] // 4):
            full.cycle_step(full.state)
        check_boundary(full, fast, pc)
        for tag in OAM_SCRATCH:
            self.assertEqual(full.state[tag], fast.state[tag], tag)
        return fast

    def test_branch_latency_and_condition_flags(self):
        def interrupt(m):
            m.mem[0xFF41] |= 8

        rom = cartridge("05 20 fd 76")
        for b, dots, pc in ((2, 16, 256), (1, 12, 259)):
            # Leave room for exactly one branch before HBlank.
            m = self.compare(rom, GbB=b, GbDot=232, setup=interrupt)
            self.assertEqual((m.state["GbStride"], m.state["GbPC"]), (dots, pc))
        # A possible taken jump would reach HBlank. Keep even an untaken
        # branch on the normal path until its outcome is known.
        self.compare(rom, GbB=1, GbDot=236, setup=interrupt, compiled=False)

    def test_bank_identity_and_lower_bank_alias(self):
        rom = cartridge("3e 11 76")
        rom[0x8100:0x8103] = bytes.fromhex("3e 22 76")
        m = self.compare(rom, start=0x8100, pc=0x4100, GbOffset=16384)
        self.assertEqual(m.state["GbA"], 34)
        self.assertEqual(m.state["GbPC"], 0x4102)
        # The same logical address in another bank has no trained
        # entry. An ordinary window must use its own operand there.
        rom[0x4100:0x4103] = bytes.fromhex("3e 33 76")
        other = self.compare(rom, start=0x8100, pc=0x4100, GbOffset=0)
        self.assertEqual(other.state["GbA"], 51)
        self.assertFalse(other.state["GbEntry"][0x4100] & clockcode.TRAINED)
        m = self.compare(rom, pc=0x4100, GbOffset=-16384, compiled=False)
        self.assertEqual((m.state["GbA"], m.state["GbPC"]), (17, 0x4102))
        for edge in (0x3FFE, 0x3FFF, 0x7FFE, 0x7FFF, 0xFFFE):
            self.assertFalse(tuple(clockcode.decode(rom, edge)))

    def test_bank_write_ends_block_before_fetch_in_new_bank(self):
        rom = cartridge()
        rom[0x4000:0x4006] = bytes.fromhex("3e 03 ea 00 20 d3")
        rom[0xC005:0xC008] = bytes.fromhex("3e 17 76")
        m = self.compare(rom, start=0x4000, pc=0x4000)
        self.assertEqual((m.state["GbPC"], m.state["GbOffset"]), (0x4005, 32768))
        m.cycle_step(m.state)
        self.assertEqual(m.state["GbA"], 23)

    def test_divider_reads_use_each_bus_cycle(self):
        rom = cartridge("f0 04 47 f0 04 76")
        m = self.compare(rom, GbPhase=65516)
        self.assertEqual((m.state["GbB"], m.state["GbA"]), (255, 0))
        # Reading through a dynamic address must see the same divider.
        self.compare(cartridge("7e 47 7e 76"), GbPhase=65524, GbH=255, GbL=4)

    def test_timed_load_matches_bus_at_every_address(self):
        from plcgb import cycle

        # Keep the entire load in a stable mode. DIV is the only clock
        # register that ticks here and its high byte stays unchanged.
        base = model(cartridge()).state
        base.update(GbPhase=0, GbStride=0, GbBlank=252, GbTimerBit=0, GbOffset=16384)
        base["GbMem"][:] = bytes((i // 8192 + 3 * i) & 255 for i in range(65536))
        base["GbMem"][0xFF04] = 0
        base["GbRom"] = bytes((i // 16384 + 5 * i) & 255 for i in range(65536))
        for banked, ram, mode, dot in ((False, 1, 0, 300), (True, 0, 3, 104)):
            port = cycle.bank_port if banked else cycle.read_port
            reference = compile_actions(runtime.access("GbWord", port=port))
            load = compile_actions(clockcode.actions(0xFA, banked, runtime.clocks(0xFA)))
            actual = dict(base, GbMode=mode, GbDot=dot, GbRam=ram)
            expected = actual.copy()
            for addr in range(65536):
                actual["GbWord"] = expected["GbWord"] = addr
                reference(expected)
                load(actual)
                for tag in ("GbAddr", "GbData", "GbA"):
                    self.assertEqual(actual[tag], expected[tag], (banked, addr, tag))

    def test_high_page_matches_general_bus_at_every_address(self):
        from functools import partial

        # Compare each immediate and register-indexed LDH operation with
        # the general bus, including I/O, HRAM and the interrupt mask.
        base = model(cartridge()).state
        base.update(GbA=71, GbPhase=65532, GbStride=4 * clockcode.DOT_UNIT, GbTimerBit=8)
        for op in (0xE0, 0xE2, 0xF0, 0xF2):
            dots = runtime.clocks(op)
            fast = compile_actions(clockcode.actions(op, True, dots))
            port = partial(clockcode.read, banked=True, when=dots)
            source = "GbA" if op in (0xE0, 0xE2) else None
            general = compile_actions(runtime.access("GbWord", source, port=port))
            for index in range(256):
                state = dict(base, GbWord=0xFF00 + index, GbC=index, GbLo=index)
                expected = state.copy()
                general(expected)
                fast(state)
                self.assertEqual(state, expected, (op, index))

    def test_only_guarded_ram_writes_skip_display_tracking(self):
        from plcgb import buffered, cycle

        for record in (buffered.record, logix.record_video):
            for op in clockcode.stack(0xC5):
                self.assertEqual(list(op.st("", record)), list(op.st("")))
            # A store that reaches the full bus can still touch VRAM.
            bus = cycle.write_bus(True, coverage=True)
            lines = [line for op in bus for line in op.st("", record)]
            self.assertTrue(any("GbTiles" in line or "GbVideo" in line for line in lines))

    def test_interrupt_and_device_guards(self):
        rom = cartridge("06 07 05 20 fd")
        for changes in (
            {"GbLate": 1},
            {"GbReload": 1},
            {"GbSerial": 1},
            {"GbDma": 2},
            {"GbEnable": 1},
            {"GbBug": 1},
            {"GbTimerBit": 8},
            {"GbDot": 0},
            {"GbDot": 60, "GbMode": 0},
            {"GbDot": 440, "GbMode": 0, "GbLine": 143},
        ):
            with self.subTest(changes=changes):
                self.compare(rom, compiled=False, **changes)

        def irq(m):
            m.mem[0xFFFF] = 1

        self.compare(rom, setup=irq, GbIME=1, compiled=False)

    def test_display_loads_sample_their_own_tick(self):
        # LD A,(HL) samples eight dots after dispatch. The second load
        # samples twelve dots later, after the intervening LD B,A.
        for mode, dot, addr, before, after in (
            (2, 68, 0x8000, 42, 255),
            (2, 72, 0x8000, 255, 255),
            (2, 72, 0xFF41, 130, 131),
            (2, 76, 0xFF41, 131, 131),
            (3, 244, 0x8000, 255, 42),
            (3, 244, 0xFE00, 255, 42),
            (3, 244, 0xFF41, 131, 128),
            (0, 444, 0xFF44, 5, 6),
            (0, 448, 0xFF44, 6, 6),
            (0, 448, 0xFF41, 128, 130),
            (0, 448, 0xFE00, 255, 255),
        ):

            def setup(m, mode=mode):
                m.mem[0x8000] = m.mem[0xFE00] = 42
                m.mem[0xFF41] = 128 | mode
                m.mem[0xFF44] = 5

            rom = cartridge("7e 47 7e 76")
            rom[512:516] = rom[256:260]
            for pc in (256, 512):
                with self.subTest(pc=pc, addr=addr, dot=dot):
                    m = self.compare(
                        rom,
                        setup=setup,
                        pc=pc,
                        GbMode=mode,
                        GbDot=dot,
                        GbH=addr >> 8,
                        GbL=addr & 255,
                    )
                    self.assertEqual((m.state["GbB"], m.state["GbA"]), (before, after))

    def test_rollover_search_and_interrupt_guards(self):
        def setup(m):
            m.mem[0xFF40] = 0x93
            m.mem[0xFF41] = 128
            m.mem[0xFF4A] = 6
            m.mem[0xFE00:0xFE02] = bytes([22, 28])

        rom = cartridge("3e 03 06 04 76")
        m = self.compare(
            rom, setup=setup, GbDot=448, GbMode=0, GbSprites=10, GbCover=-1
        )
        self.assertEqual(
            (m.state["GbDot"], m.state["GbSprites"], m.state["GbWyHit"]), (8, 1, 1)
        )

        for addr, value in ((0xFF41, 160), (0xFF45, 6)):

            def guard(m, addr=addr, value=value):
                setup(m)
                m.mem[addr] = value

            self.compare(rom, setup=guard, GbDot=448, GbMode=0, compiled=False)

    def test_mode_two_search_precedes_store(self):
        def setup(m):
            m.mem[0xFF40] = 0x93
            m.mem[0xFE08:0xFE0A] = bytes([21, 28])

        rom = cartridge("3e 00 ea 08 fe")
        m = self.compare(rom, setup=setup, GbDot=4, GbMode=2)
        self.assertEqual(m.state["GbSprites"], 1)
        self.assertEqual(m.mem[0xFE08], 21)

    def test_bounded_loop_and_window_tail(self):
        m = self.compare(cartridge("05 20 fd 76"), GbB=17)
        self.assertEqual((m.state["GbStride"], m.state["GbB"]), (256, 1))
        self.assertEqual(m.state["GbPC"], 256)
        # A write to WRAM is visible to the next instruction in the
        # same group, while the I/O store at the end goes via the bus.
        m = self.compare(cartridge("77 7e 3c e0 42 3c 76"), GbH=192, GbL=0, GbA=7)
        self.assertEqual((m.mem[0xC000], m.mem[0xFF42], m.state["GbA"]), (7, 8, 8))

    def test_timed_loads_across_timer_transition(self):
        def init(m):
            m.mem[0xFF05] = 23

        rom = cartridge("f0 05 47 f0 05 76")
        m = self.compare(
            rom, GbPhase=65516, GbClockHigh=128, GbTimerBit=128, setup=init
        )
        self.assertEqual((m.state["GbB"], m.state["GbA"], m.mem[0xFF05]), (23, 24, 24))

        def overflow(m):
            m.mem[0xFF05] = 255

        self.compare(
            rom,
            GbPhase=65516,
            GbClockHigh=128,
            GbTimerBit=128,
            setup=overflow,
            compiled=False,
        )

    def test_timer_period_and_exact_edge(self):
        def setup(m):
            m.mem[0xFF05] = 254

        # Each trip costs 16 dots. Enter low and leave low after a
        # full period, or reach a falling edge at the window limit.
        rom = cartridge("05 20 fd 76")
        for bit in (8, 32, 128, 512):
            duration = min(2 * bit, 256)
            phase = 65536 - duration
            with self.subTest(bit=bit):
                m = self.compare(
                    rom,
                    GbB=18,
                    setup=setup,
                    GbTimerBit=bit,
                    GbClockHigh=phase & bit,
                    GbPhase=phase,
                )
                self.assertEqual(
                    (m.state["GbStride"], m.state["GbPhase"]), (duration, 0)
                )
                self.assertEqual((m.mem[0xFF05], m.state["GbClockHigh"]), (255, 0))

    def test_fast_timer_loads_and_overflow(self):
        def setup(m):
            m.mem[0xFF05] = 23

        # The clock starts low, rises four dots later, falls at dot
        # twelve and is low again at the end of the second load.
        m = self.compare(
            cartridge("7e 46 76"),
            setup=setup,
            GbH=255,
            GbL=5,
            GbTimerBit=8,
            GbPhase=65524,
            GbClockHigh=0,
        )
        self.assertEqual((m.state["GbA"], m.state["GbB"], m.mem[0xFF05]), (23, 24, 24))

        def overflow(m):
            m.mem[0xFF05] = 255

        # With overflow pending, cross the rising edge but leave the
        # trip ending exactly on the falling edge to the scheduler.
        m = self.compare(
            cartridge("05 20 fd 76"),
            setup=overflow,
            GbB=8,
            GbTimerBit=32,
            GbPhase=0,
            GbClockHigh=0,
        )
        self.assertEqual(
            (m.state["GbStride"], m.state["GbClockHigh"], m.mem[0xFF05]), (48, 32, 255)
        )

    def test_grouped_stat_edges_match_full_interrupt_line(self):
        from plcgb import cycle

        full = compile_actions(cycle.active_stat())
        grouped = compile_actions(cycle.active_stat(coincidence_only=True))
        # On entering drawing only coincidence can assert the line. A
        # grouped HBlank is allowed only with its mode interrupt disabled.
        for mode in (0, 3):
            for stat in range(0, 128, 8):
                if mode == 0 and stat & 8:
                    continue
                for lyc in (5, 6):
                    for previous in (0, 1):
                        mem = bytearray(65536)
                        mem[0xFF40:0xFF42] = bytes((0x80, stat | 7))
                        mem[0xFF44:0xFF46] = bytes((5, lyc))
                        a = {
                            "GbMode": mode, "GbStatLine": previous, "GbLine": 5,
                            "GbDot": 84 if mode == 3 else 252, "GbMem": mem,
                        }
                        b = dict(a, GbMem=mem.copy())
                        full(a)
                        grouped(b)
                        self.assertEqual(a, b, (mode, stat, lyc, previous))

    def test_search_and_lcd_off_limits(self):
        rom = cartridge("05 20 fd 76")
        # A long group starting in sprite search must stop before the
        # earliest HBlank even if the previous line had a large penalty.
        m = self.compare(rom, GbB=25, GbDot=8, GbMode=2, GbBlank=332)
        self.assertEqual((m.state["GbDot"], m.state["GbMode"]), (248, 3))

        def off(m):
            m.mem[0xFF40] = 0

        m = self.compare(rom, setup=off, GbB=25, GbLine=0, GbDot=0, GbMode=0)
        self.assertEqual((m.state["GbStride"], m.state["GbB"]), (128, 17))

    def test_long_window_reaches_quiet_poll(self):
        # A 256-dot window starting at dot 240 would otherwise carry
        # nine complete trips past HBlank into the following line.
        rom = cartridge("f0 80 a7 28 fb 76")
        full, fast = model(rom), model(rom, (256,))
        for m in (full, fast):
            m.state.update(GbPC=256, GbLine=5, GbMode=3, GbDot=240, GbBlank=252)
            m.mem[0xFF41] = 131
            m.mem[0xFF44] = 5
            m.mem[0xFFFF] = 0
        for expected in (140, 476):
            fast.cycle_step(fast.state)
            self.assertEqual(fast.state["GbStride"], expected)
            for _ in range(expected // 4):
                full.cycle_step(full.state)
            check_boundary(full, fast, expected)

    def test_counted_loop_registers_and_live_flags(self):
        # ADD HL,BC / DEC D / JR NZ. The penultimate addition wraps
        # but the final one clears carry and must keep its exact sum.
        rom = cartridge("09 15 20 fc 76")
        m = self.compare(rom, GbB=0, GbC=2, GbD=3, GbH=255, GbL=252)
        self.assertEqual((m.state["GbStride"], m.state["GbD"], m.state["GbPC"]), (68, 0, 260))
        self.assertEqual((m.state["GbTmp"], m.state["GbCarry"]), (2, 0))

        # A zero counter wraps. The timer deadline permits two complete
        # 24-dot trips. A third would cross the deadline.
        m = self.compare(rom, GbD=0, GbTimerBit=32, GbPhase=0, GbClockHigh=0)
        self.assertEqual((m.state["GbStride"], m.state["GbD"], m.state["GbPC"]), (48, 254, 256))

        # RLA consumes the carry produced by the preceding trip.
        m = self.compare(cartridge("17 05 20 fc 76"), GbA=128, GbB=3, GbCarry=0)
        self.assertEqual((m.state["GbStride"], m.state["GbA"]), (56, 2))

    def test_banked_counted_loop_samples_each_read(self):
        # LDH A,(DIV) / INC C / JP NZ,$4000. The first load precedes
        # divider wrap and the other two follow it. The target is logical.
        rom = cartridge()
        rom[0xC000:0xC007] = bytes.fromhex("f0 04 0c c2 00 40 76")
        m = self.compare(
            rom, start=0xC000, pc=0x4000, GbOffset=0x8000, GbPhase=65500, GbC=253
        )
        self.assertEqual((m.state["GbStride"], m.state["GbPC"]), (92, 0x4006))
        self.assertEqual((m.state["GbA"], m.state["GbC"]), (0, 0))

    def test_loop_rejects_counter_alias_and_other_target(self):
        for text in ("06 01 05 20 fb 76", "cb 80 05 20 fb 76", "05 20 00 76"):
            rom = cartridge(text)
            block = tuple(clockcode.decode(rom, 256))
            self.assertIsNone(clockcode.counter_loop(block, list(clockcode.chunks(block, True))))
            self.compare(rom, GbB=9)

    def test_folded_pair_steps_keep_final_unwrapped_sum(self):
        for op, start, expected in ((3, 65533, 65536), (3, 65534, 1), (11, 2, -1), (11, 1, 65534)):
            with self.subTest(op=op, start=start):
                m = self.compare(
                    cartridge(f"{op:02x} " * 3 + "76"), GbB=start >> 8, GbC=start & 255
                )
                self.assertEqual((m.state["GbStride"], m.state["GbTmp"]), (24, expected))

    def test_stack_transfers_inside_window(self):
        rom = cartridge("00 cd 10 01 76")
        rom[0x110:0x112] = bytes.fromhex("04 c9")
        for sp in (0xC200, 0xFFFC):
            m = self.compare(rom, GbSP=sp, GbB=8)
            self.assertEqual(
                (m.state["GbPC"], m.state["GbB"], m.state["GbSP"]), (260, 9, sp)
            )
            self.assertEqual(m.mem[sp - 2 : sp], bytes([4, 1]))
        for sp in (0xC001, 0xFF81, 0xFFFF):
            m = self.compare(rom, GbSP=sp)
            self.assertEqual((m.state["GbPC"], m.state["GbSP"]), (257, sp))

    def test_lcd_off_clock_and_request_limit(self):
        def off(m):
            m.mem[0xFF40] = 0
            m.state.update(GbLine=0, GbMode=0, GbDot=0)

        rom = cartridge("00 00 00 76")
        m = self.compare(rom, setup=off, GbFrameDots=70000)
        self.assertEqual((m.state["GbDot"], m.state["GbFrameDots"]), (0, 70012))
        self.compare(rom, setup=off, GbFrameDots=70212, compiled=False)

    def test_every_ordinary_dispatch_slot(self):
        # A single trained NOP enables the window. Exercise all other
        # opcodes through ordinary dispatch, with HALT at each exit.
        ops = sorted(runtime.SIZES.keys() - clockcode.BARRIER)
        self.assertEqual(set(clockcode.SELECTOR), set(ops))
        self.assertEqual(len(set(clockcode.SELECTOR.values())), len(ops))
        for banked in (False, True):
            rom = bytearray([0x76]) * (65536 if banked else 32768)
            rom[0x147:0x14A] = bytes((1, 1, 0)) if banked else bytes(3)
            rom[256] = 0
            offset = 0x4000 if banked else 0
            start = 0x4000 + offset
            for i, op in enumerate(ops):
                pos = start + i * 4
                rom[pos] = op
                if runtime.SIZES[op] > 1:
                    # A relative jump lands in the last byte of a slot.
                    rom[pos + 1] = 0x75

            full, fast = model(rom), model(rom, (256,))
            initial = [m.state.copy() for m in (full, fast)]
            memory = bytes(full.mem)
            for i, op in enumerate(ops):
                with self.subTest(op=hex(op), banked=banked):
                    for m, state in zip((full, fast), initial):
                        m.state.update(state)
                        m.mem[:] = memory
                        m.mem[0xC100:0xC102] = bytes([0x76, 0x76])
                        m.state.update(
                            GbPC=0x4000 + 4 * i,
                            GbOffset=offset,
                            GbSP=0xC100,
                            GbH=0xC1,
                            GbL=0,
                            GbLine=5,
                            GbMode=3,
                            GbDot=104,
                            GbBlank=252,
                        )
                    fast.cycle_step(fast.state)
                    self.assertEqual(fast.state["GbRetire"], 2)
                    self.assertEqual(fast.state["GbOp"], op)
                    for _ in range(fast.state["GbStride"] // 4):
                        full.cycle_step(full.state)
                    check_boundary(full, fast, op)

    def test_cb_registers_and_full_selector_range(self):
        # One entry per possible CB operand. A leading NOP gives even
        # memory operations a valid entry and tests the barrier before HL.
        rom = cartridge()
        starts = tuple(range(0x8000, 0x8400, 4))
        for code, pos in enumerate(starts):
            rom[pos : pos + 4] = bytes((0, 0xCB, code, 0x76))
        full, fast = model(rom), model(rom, starts)
        for code, pos in enumerate(starts):
            with self.subTest(code=code):
                for m in (full, fast):
                    m.state.update(
                        GbPC=pos - 0x4000,
                        GbOffset=0x4000,
                        GbLine=5,
                        GbMode=3,
                        GbDot=104,
                        GbBlank=252,
                        GbCarry=1,
                        GbB=255,
                        GbC=9,
                        GbD=35,
                        GbE=22,
                        GbH=65,
                        GbL=129,
                        GbA=99,
                    )
                self.assertEqual(fast.state["GbEntry"][pos] >> 22, code)
                fast.cycle_step(fast.state)
                self.assertEqual(fast.state["GbRetire"], 2)
                dots = 4 if code & 7 == 6 else 12
                self.assertEqual(fast.state["GbStride"], dots)
                for _ in range(dots // 4):
                    full.cycle_step(full.state)
                check_boundary(full, fast, code)

    def test_untrained_cb_registers_in_switched_bank(self):
        # Train a different address. The shared two-byte handler must use
        # the operand from the selected bank, even for an unvisited PC.
        rom = cartridge("00 76")
        for code in range(256):
            pos = 0xC000 + 3 * code
            rom[pos : pos + 3] = bytes((0xCB, code, 0x76))
        full, fast = model(rom), model(rom, (256,))
        for code in range(256):
            with self.subTest(code=code):
                pc = 0x4000 + 3 * code
                entry = fast.state["GbEntry"][pc + 0x8000]
                self.assertFalse(entry & clockcode.TRAINED)
                span = (entry & clockcode.SPAN_MASK) // clockcode.DOT_UNIT
                if code & 7 == 6:
                    self.assertEqual(span, 0)
                    continue
                self.assertEqual(span, 8)
                for m in (full, fast):
                    m.state.update(
                        GbPC=pc, GbOffset=0x8000, GbDot=104, GbBlank=252, GbMode=3,
                        GbLine=5, GbCarry=1, GbA=99, GbB=255, GbC=9, GbD=35,
                        GbE=22, GbH=65, GbL=129,
                    )
                fast.cycle_step(fast.state)
                self.assertEqual(fast.state["GbRetire"], 2)
                self.assertEqual(fast.state["GbStride"], 8)
                for _ in range(2):
                    full.cycle_step(full.state)
                check_boundary(full, fast, code)

    def test_untrained_cb_respects_hblank_and_bank_edges(self):
        def interrupt(m):
            m.mem[0xFF41] |= 8

        # The first instruction takes four dots. The following register
        # operation needs eight more and cannot land on the HBlank IRQ.
        rom = cartridge("00 cb 37 76")
        for dot, dots in ((236, 12), (240, 4)):
            fast = self.compare(rom, start=0x120, GbDot=dot, GbA=0x34, setup=interrupt)
            self.assertEqual(fast.state["GbStride"], dots)
        # A prefix at the end of the fixed bank must fetch the next byte
        # from the selected bank, which can substitute a memory operation.
        rom[0x3FFF:0x4001] = bytes.fromhex("cb 37")
        rom[0x8000] = 0x36
        for offset in (0, 0x4000):
            self.compare(rom, start=0x120, pc=0x3FFF, GbOffset=offset, compiled=False)

    def test_vblank_dma_loops(self):
        # High RAM is mutable and never selected by the ROM profiler.
        # Cover all seven DEC registers. Include wrap, half borrow, the
        # final taken trip, remapped ROM, echo and an exact DMA end.
        rom = cartridge("00 76")
        rom[0x8000:0x80A0] = bytes(range(160))
        full, fast = model(rom), model(rom, (256,))
        for n, reg in enumerate(clockcode.rt.REGS):
            if reg is None:
                continue
            for initial, left, source, dots in [
                (0, 160, 0x40, 256),
                (2, 160, 0xC0, 16),
                (17, 8, 0xE0, 32),
                (9, 31, 0xC0, 112),
                (1, 160, 0xC0, 4),
            ]:
                with self.subTest(reg=reg, initial=initial):
                    for m in (full, fast):
                        m.state.update(
                            GbPC=0xFFB2,
                            GbOffset=0x4000,
                            GbLine=146,
                            GbMode=1,
                            GbDot=144,
                            GbDma=left,
                            GbDmaBusy=1,
                            GbCarry=1,
                            GbTimerBit=128,
                            GbPhase=0xFFB0,
                            GbClockHigh=128,
                            GbCover=0,
                        )
                        m.state[reg] = initial
                        m.mem[0xFFB2:0xFFB6] = bytes((5 + 8 * n, 0x20, 0xFD, 0xC9))
                        m.mem[0xFF46] = source
                        m.mem[0xFF04] = 255
                        m.mem[0xFF05] = 51
                        m.mem[0xFFFF] = 0
                        m.mem[0xC000:0xC0A0] = bytes(reversed(range(160)))
                        m.mem[0xFE00:0xFEA0] = bytes([0xAA]) * 160
                    fast.cycle_step(fast.state)
                    self.assertEqual(fast.state["GbStride"], dots)
                    for _ in range(dots // 4):
                        full.cycle_step(full.state)
                    check_boundary(full, fast, n)
                    self.assertEqual(fast.state["GbCover"], -1)
                    self.assertEqual(fast.state["GbDma"], left - dots // 4)

    def test_dma_trip_at_exclusive_line_and_timer_deadlines(self):
        def setup(m):
            m.mem[0xFF80:0xFF84] = bytes.fromhex("0d 20 fd c9")
            m.mem[0xFF46] = 0xC0
            m.mem[0xFF05] = 255

        # A trip can consume the last DMA byte, but must finish strictly
        # before a line change or timer overflow, even on an exact multiple.
        for room, expected in ((20, 16), (32, 16), (36, 32), (48, 32), (52, 48)):
            for timer in (False, True):
                with self.subTest(room=room, timer=timer):
                    m = self.compare(
                        cartridge("00 76"), pc=0xFF80, setup=setup,
                        GbDma=160, GbDmaBusy=1, GbC=0, GbLine=150, GbMode=1,
                        GbDot=100 if timer else 456 - room,
                        GbTimerBit=128 if timer else 0, GbPhase=256 - room,
                        GbClockHigh=128 if timer else 0,
                    )
                    self.assertEqual(m.state["GbStride"], expected)
                    self.assertEqual(m.state["GbC"], 256 - expected // 16)

    def test_only_buffered_vblank_dma_uses_range_copies(self):
        for banked in (False, True):
            transfer = clockcode.DmaBytes(banked)
            scalar = list(transfer.st("", logix.record_video))
            self.assertTrue(any("GbVideo" in line for line in scalar))
            self.assertFalse(any("COP(" in line for line in scalar))
            bulk = [line.strip() for line in transfer.st("", bulk_dma=True)]
            copies = [line for line in bulk if line.startswith("COP(")]
            sources = ["GbMem[GbOrigin + (160 - GbDma)]"]
            if banked:
                sources.insert(0, "GbRom[(GbOrigin + GbOffset) + (160 - GbDma)]")
            self.assertEqual(
                copies,
                [
                    f"COP({source},GbMem[65184 - GbDma],{size});"
                    for source in sources
                    for size in (32, 16, 8, 4)
                ],
            )
            self.assertEqual(bulk.count("WHILE GbRoom >= 128 DO"), len(sources))
            for size in (32, 16, 8, 4):
                self.assertEqual(bulk.count(f"GbDma := GbDma - {size};"), len(sources))
                self.assertEqual(bulk.count(f"GbRoom := GbRoom - {4 * size};"), len(sources))

    def test_halt_rows_preserve_timer_raster_and_window_trigger(self):
        from plcgb.cycle import HALT_ROWS

        rom = cartridge("00 76")
        line = 143 - HALT_ROWS
        dots = HALT_ROWS * 456
        phase = 65532
        falls = (phase % 256 + dots) // 256
        for wy in (line, line + 1, 143, 144):
            full, fast = model(rom), model(rom, (256,))
            for m in (full, fast):
                m.state.update(
                    GbHalted=1, GbLine=line, GbMode=0, GbDot=380, GbPhase=phase,
                    GbTimerBit=128, GbClockHigh=128, GbWin=3, GbWyHit=0,
                )
                m.state["GbRaster"][:] = [-1] * 432
                m.mem[0xFF04] = 255
                m.mem[0xFF05] = 255 - falls
                m.mem[0xFF40:0xFF46] = bytes((0x91, 0xC0, 3, 9, line, 144))
                m.mem[0xFF47:0xFF4B] = bytes((0xE4, 0xFC, 0xFF, wy))
            fast.cycle_step(fast.state)
            self.assertEqual(fast.state["GbStride"], dots)
            self.assertEqual(fast.state["GbWyHit"], int(line < wy <= 143))
            self.assertEqual(fast.mem[0xFF05], 255)
            for _ in range(dots // 4):
                full.cycle_step(full.state)
            check_boundary(full, fast, wy)

    def test_halt_rows_stop_before_an_event_or_visible_window(self):
        from plcgb.cycle import HALT_ROWS

        rom = cartridge("00 76")
        for line, lyc, lcd, tima in (
            (144 - HALT_ROWS, 240, 0x91, 0),  # Would enter VBlank.
            (32, 32 + HALT_ROWS, 0x91, 0),  # LYC matches the final row.
            (32, 36, 0x91, 0),  # LYC matches an interior row.
            (32, 240, 0xB1, 0),  # A window may appear.
            (32, 240, 0x91, 254),  # Timer overflow during the group.
        ):
            full, fast = model(rom), model(rom, (256,))
            for m in (full, fast):
                m.state.update(
                    GbLine=line, GbDot=380, GbMode=0, GbHalted=1, GbPhase=0,
                    GbTimerBit=128, GbClockHigh=0,
                )
                m.mem[0xFF04:0xFF06] = bytes((0, tima))
                m.mem[0xFF40:0xFF42] = bytes((lcd, 0xC0))
                m.mem[0xFF44:0xFF46] = bytes((line, lyc))
                m.mem[0xFF4A] = line + 1
            fast.cycle_step(fast.state)
            self.assertEqual(fast.state["GbStride"], 456)
            for _ in range(456 // 4):
                full.cycle_step(full.state)
            check_boundary(full, fast, (line, lyc, lcd, tima))

    def test_vblank_dma_barriers(self):
        rom = cartridge("00 76")

        def setup(m):
            m.mem[0xFF80:0xFF84] = bytes.fromhex("0d 20 fd c9")
            m.mem[0xFF46] = 0xC0
            m.mem[0xFF05] = 255

        initial = {"GbDma": 160, "GbDmaBusy": 1, "GbC": 20, "GbLine": 150, "GbMode": 1}
        for guard in (
            {"GbDma": 161},
            {"GbDma": 3},
            {"GbLine": 143},
            {"GbDot": 440},
            {"GbLine": 153, "GbDot": 0},
            {"GbSerial": 1},
            {"GbTimerBit": 128, "GbPhase": 240, "GbClockHigh": 128},
            {"GbEnable": 1},
            {"GbBug": 1},
        ):
            with self.subTest(guard=guard):
                m = self.compare(
                    rom, pc=0xFF80, setup=setup, compiled=False, **(initial | guard)
                )
                self.assertEqual(m.state["GbStride"], 4)

    def test_window_exit_keeps_pending_store(self):
        # A following stack instruction with a bad SP must leave the
        # earlier store for the mapped bus exactly once.
        for hi in (0xC0, 0xFF):
            rom = cartridge("77 c5 76")
            m = self.compare(rom, GbH=hi, GbL=0x42, GbA=17, GbSP=0x8000)
            self.assertEqual(m.mem[hi * 256 + 0x42], 17)
            self.assertEqual(
                (m.state["GbWrite"], m.state["GbPC"]), (hi * 256 + 0x42, 257)
            )

    def test_last_plan_across_stack_and_immediates(self):
        for tail in ("00", "06 12", "21 34 56"):
            # An untaken conditional return clears GbTaken. The following
            # instruction restores both stack latches before leaving.
            m = self.compare(cartridge(f"00 c0 {tail} 76"), GbSP=0xC200, GbNZ=0)
            self.assertEqual((m.state["GbStack"], m.state["GbTaken"]), (0, 1))
            self.assertEqual(m.state["GbOp"], int(tail[:2], 16))

    def test_high_ram_fetch_during_dma(self):
        for pc in (0xFF80, 0xFFFC, 0xFFFD, 0xFFFE):

            def setup(m, pc=pc):
                m.mem[pc] = 0x04
                m.mem[pc + 1] = 0x13

            with self.subTest(pc=pc):
                m = self.compare(
                    cartridge("00 76"),
                    pc=pc,
                    setup=setup,
                    GbDma=101,
                    GbDmaBusy=1,
                    compiled=False,
                )
                self.assertEqual(m.state["GbLo"], 0x13)

    def test_case_order_preserves_ordinary_and_trained_entries(self):
        from plcgb import cycle

        rom = cartridge("04 18 fd")
        # Two physical banks share a logical address. One site is
        # trained and the other still uses ordinary dispatch.
        rom[0x4000:0x4003] = bytes.fromhex("04 18 fd")
        rom[0x8000:0x8003] = bytes.fromhex("05 18 fd")
        rom[0xC000:0xC003] = bytes.fromhex("05 18 fd")
        starts = (256, 0x4000)

        def build(visits):
            image = cycle.tables(rom, True)
            layout = clockcode.link(rom, starts, image, visits=visits)
            return image["GbEntry"], clockcode.dispatch(layout, True)

        entries, plain = build({})
        visits = {256: 2, 0x4000: 7, 0x8000: 6, 0xC000: 5, 0x3FFF: 100}
        ranked_entries, ranked = build(visits)
        self.assertEqual(entries, ranked_entries)
        # Compare the code under every label, including unobserved arms.
        self.assertEqual(plain, ranked)
        row = entries[0x8000] & clockcode.ROW_MASK
        self.assertEqual(next(iter(ranked.arms)), row)
        for pc in (0x4000, 0x8000):
            code = entries[pc]
            columns = ranked.arms[code & clockcode.ROW_MASK][-1].arms
            self.assertEqual(next(iter(columns)), code & clockcode.COLUMN_MASK)
        self.assertNotEqual(list(plain.arms), list(ranked.arms))

    def test_repacked_selectors_keep_every_instruction_and_fallback(self):
        from plcgb import cycle

        # Cover all ordinary opcodes, including barriers and stack guards.
        # Each pair of trained sites has the same logical PC in two banks.
        rom = cartridge()
        rom[0x200:0x300] = bytes(range(256))
        starts = [bank + 4 * i for bank in (0x4000, 0x8000) for i in range(16)]
        for i, pc in enumerate(starts):
            rom[pc : pc + 3] = bytes((0x06, i, 0x76))
        visits = {0x200 + op: 256 - op for op in range(256)}
        visits.update({pc: 1000 - 30 * i for i, pc in enumerate(starts)})
        visits[0x3FFF] = 10000

        def build(counts):
            image = cycle.tables(rom, True)
            layout = clockcode.link(rom, starts, image, visits=counts)
            return image["GbEntry"], clockcode.dispatch(layout, True)

        def handler(tree, code):
            row = tree.arms[code & clockcode.ROW_MASK]
            return row[:-1] + row[-1].arms[code & clockcode.COLUMN_MASK]

        original, plain = build(None)
        packed, ranked = build(visits)
        self.assertEqual(packed, build(dict(reversed(visits.items())))[0])
        replay = Machine(
            rom,
            runtime=True,
            clocked=True,
            rom_aot=True,
            skip_idle=True,
            clock_blocks=starts,
            clock_visits=visits,
        )
        self.assertEqual(replay.state["GbEntry"], packed)
        self.assertTrue(any(original[pc] != packed[pc] for pc in starts))
        self.assertNotEqual(original[0x200:0x300], packed[0x200:0x300])
        for pc in visits:
            a, b = original[pc], packed[pc]
            if a < clockcode.DOT_UNIT:
                self.assertEqual(a, b)
                continue
            self.assertEqual((a ^ b) & ~(255 * clockcode.ID_UNIT), 0)
            self.assertEqual(handler(plain, a), handler(ranked, b), pc)

    def test_cold_slot_in_short_final_row_can_take_a_hot_block(self):
        from plcgb import cycle

        # The unvisited second slot of row two costs fewer comparisons
        # than the fourth slot of row one.
        rom = cartridge()
        starts = tuple(256 + 4 * i for i in range(18))
        for i, pc in enumerate(starts):
            rom[pc : pc + 3] = bytes((0x06, i, 0x76))
        visits = dict(zip(starts[:4], (100, 80, 60, 40)))
        visits[starts[16]] = 90
        image = cycle.tables(rom, True)
        layout = clockcode.link(rom, starts, image, visits=visits)
        self.assertEqual(layout.blocks[17][0][0], starts[3])
        self.assertEqual(len(layout.weights), 5)
        for addr in starts:
            code = image["GbEntry"][addr]
            self.assertTrue(code & clockcode.TRAINED)
            self.assertEqual(layout.blocks[code // clockcode.ID_UNIT][0][0], addr)
        last = clockcode.TRAINED | (16 * clockcode.ID_UNIT)
        self.assertEqual(len(clockcode.dispatch(layout, True).arms[last][0].arms), 2)

    def test_cold_ordinary_handlers_still_reach_the_right_opcode(self):
        from plcgb import cycle

        rom = cartridge("04 76")
        rom[0x200:0x300] = bytes(range(256))
        ops = next(row for row in clockcode.ROWS if len(row) == 16 and runtime.SIZES[row[0]] == 1)
        visits = {0x200 + op: 100 - i for i, op in enumerate(ops)}
        image = cycle.tables(rom, True)
        layout = clockcode.link(rom, (256,), image, visits=visits)
        moved = set()
        for op, original in clockcode.SELECTOR.items():
            code = image["GbEntry"][0x200 + op]
            if code < clockcode.DOT_UNIT:
                continue
            slot = (code // clockcode.ID_UNIT) & 255
            self.assertEqual(layout.rows[slot // 16][slot % 16], op)
            if slot != original and op not in ops:
                moved.add(op)
        self.assertTrue(moved)

    def test_case_search_cost_drops_for_skewed_rows(self):
        # Two trained rows. After sorting each row by frequency, the
        # fourth handler in row one still costs more than the first in two.
        keys = [clockcode.TRAINED | i * clockcode.ID_UNIT for i in (0, 1, 2, 3, 16)]
        weights = dict(zip(keys, (10, 9, 8, 7, 1)))
        slots = clockcode.arrange(weights)
        self.assertEqual(set(slots.values()), set(keys))
        self.assertGreater(weights[slots[keys[4]]], weights[slots[keys[3]]])

    def test_profile_round_trip_and_held_out_replay(self):
        rom = cartridge("04 18 fd")
        starts = clockcode.profile(rom, Schedule(), b"", 4)
        self.assertIn(256, starts)
        entries = model(rom, starts).state["GbEntry"]
        self.assertTrue(all(0 <= x < 2**31 for x in entries))
        self.assertEqual(len(entries), 65536)
        root = ET.fromstring(
            logix.project(
                rom,
                runtime=True,
                clocked=True,
                rom_aot=True,
                skip_idle=True,
                hot_blocks=4,
            )
        )
        table = root.find('.//Tag[@Name="GbEntry"]')
        self.assertEqual(int(table.get("Dimensions")), len(entries))
        self.assertEqual(
            int(table.find('.//Element[@Index="[256]"]').get("Value")), entries[256]
        )
        rows = list(measure(rom, b"\x01\x11", rom_aot=True, hot_blocks=4, train=0))
        self.assertEqual(rows[-1]["dots"], 70224)
        self.assertLess(rows[-1]["slots"], rows[-1]["reference_slots"])

    def test_case_cost_counts_actual_arm_order_before_an_exit(self):
        from plcgb.ir import Exit, While

        inner = runtime.Case("GbOp", {17: [], 8: [], 3: [Exit()]})
        outer = runtime.Case("GbCode", {55: [], 1: [inner]})
        run = compile_actions(
            [While(1, [outer, Exit()])], label_keys=("GbCode", "GbOp")
        )
        state = {"GbMem": [], "GbCode": 1, "GbOp": 3, "_case_labels": [0, 0]}
        run(state)
        self.assertEqual(state["_case_labels"], [2, 3])
        state["GbCode"] = 55
        run(state)
        self.assertEqual(state["_case_labels"], [3, 3])

    def test_dispatch_label_cost_resets_between_updates(self):
        rom = cartridge("04 76")
        options = {"rom_aot": True, "hot_blocks": 4, "train": 0, "scan_ir": True, "dispatch": True}
        plain = list(measure(rom, bytes(1), **options))
        first, idle = measure(rom, bytes(1), case_cost=True, **options)
        self.assertEqual(first.pop("case_labels"), {"row": 1, "column": 1})
        self.assertEqual(idle.pop("case_labels"), {"row": 0, "column": 0})
        self.assertEqual(plain, [first, idle])
        with self.assertRaisesRegex(ValueError, "--hot-blocks"):
            list(measure(rom, b"", case_cost=True))

    def test_optional_work_count_leaves_execution_unchanged(self):
        rom = cartridge("04 18 fd")
        options = {"rom_aot": True, "hot_blocks": 4, "train": 0}
        plain = list(measure(rom, bytes(2), **options))
        counted = list(measure(rom, bytes(2), count_ir=True, **options))
        work = [row.pop("ir_statements") for row in counted]
        self.assertEqual(plain, counted)
        self.assertGreater(work[1], plain[1]["slots"])
        self.assertEqual(work[1], work[2])

    def test_shared_blocks_use_the_calling_pc_in_each_bank(self):
        for code, initial, delta in (
            ("05 20 fd 76", 3, 3),     # Counted JR NZ loop
            ("04 20 01 76 76", 0, 4),  # Taken relative jump
            ("04 20 01 76 76", 255, 3),
            ("03 03 76", 255, 2),      # Folded register pair with fall-through
        ):
            rom = cartridge(code)
            data = bytes.fromhex(code)
            for addr in (0x4210, 0x8ABC, 0xC321):
                rom[addr : addr + len(data)] = data
            for addr in (256, 0x4210, 0x8ABC, 0xC321):
                with self.subTest(code=code, addr=addr, initial=initial):
                    pc = clockcode.logical(addr)
                    fast = self.compare(rom, pc=pc, GbOffset=addr - pc, GbB=initial, GbC=255)
                    entries = fast.state["GbEntry"]
                    self.assertTrue(entries[addr] & clockcode.TRAINED)
                    self.assertEqual(entries[addr], entries[256])
                    self.assertEqual(fast.state["GbPC"], pc + delta)

    def test_shared_blocks_preserve_overlaps_bank_edges_and_explicit_starts(self):
        from plcgb import cycle

        rom = cartridge("04 04 76")
        rom[0x200:0x204] = bytes.fromhex("04 04 04 76")
        rom[0x3FFC:0x4002] = bytes.fromhex("04 04 04 04 04 76")
        ordinary = cycle.tables(rom, True)
        original = clockcode.table(ordinary["GbEntry"], (), rom)
        entries = model(rom, (256,)).state["GbEntry"]
        for pc in (0x200, 0x201, 0x3FFC):
            self.assertEqual(entries[pc], entries[256])
        # The last opcode needs room for a three-byte fetch in this bank.
        for pc in (0x3FFD, 0x3FFE, 0x3FFF):
            self.assertEqual(entries[pc], original[pc])
        explicit = model(rom, (256, 0x200)).state["GbEntry"]
        self.assertNotEqual(explicit[0x200], explicit[256])
        self.assertEqual(explicit[0x201], explicit[256])

    def test_absolute_counted_loop_cannot_be_relocated(self):
        rom = cartridge("05 c2 00 01 76")
        rom[0x8100:0x8105] = rom[256:261]
        # The second JP points at the original copy in the fixed bank.
        # Leave only enough room for the decrement and the taken jump.
        def interrupt(m):
            m.mem[0xFF41] |= 8

        fast = self.compare(
            rom, pc=0x4100, GbOffset=0x4000, GbB=3, GbDot=228, setup=interrupt
        )
        self.assertFalse(fast.state["GbEntry"][0x8100] & clockcode.TRAINED)
        self.assertEqual((fast.state["GbPC"], fast.state["GbB"]), (256, 2))

    def test_training_charges_copies_to_one_slot(self):
        rom = cartridge("04 18 01 76 04 18 01 76 18 f6")
        starts, visits = clockcode.train(rom, Schedule(), b"", 16)
        self.assertEqual(len({256, 260}.intersection(starts)), 1)
        self.assertIn(256, visits)
        self.assertIn(260, visits)
        fast = model(rom, starts)
        self.assertEqual(fast.state["GbEntry"][256], fast.state["GbEntry"][260])

    def test_case_training_counts_only_admitted_physical_entries(self):
        rom = cartridge("3e 02 ea 00 20 c3 00 40")
        rom[0x8000:0x8005] = bytes.fromhex("c5 c1 04 18 fb")
        starts, visits = clockcode.train(rom, Schedule(), b"", 16)
        self.assertEqual(starts, clockcode.profile(rom, Schedule(), b"", 16))
        # The first block absorbs the bank write. Its successor jumps
        # to the switchable window, where only physical bank 2 runs.
        self.assertIn(256, visits)
        self.assertNotIn(258, visits)
        self.assertTrue(any(pc >= 0x8000 for pc in visits))
        self.assertFalse(any(0x4000 <= pc < 0x8000 for pc in visits))
        self.assertIn(0x8001, visits)  # Ordinary POP, not a trained entry.
        self.assertNotIn(0x8001, starts)
        self.assertEqual((starts, visits), clockcode.train(rom, Schedule(), b"", 16))

    def test_dispatch_counts_only_admitted_handlers_in_the_mapped_bank(self):
        # Select bank 2, then loop there through PUSH, POP, INC and JR.
        rom = cartridge("3e 02 ea 00 20 c3 00 40")
        rom[0x8000:0x8005] = bytes.fromhex("c5 c1 04 18 fb")
        opts = {"rom_aot": True, "hot_blocks": 16, "train": 0, "scan_ir": True}
        plain = list(measure(rom, bytes(1), **opts))
        observed = list(measure(rom, bytes(1), dispatch=True, **opts))
        first, steady = [row.pop("dispatch") for row in observed]
        self.assertEqual(plain, observed)
        self.assertGreater(first["banks"][0], 0)
        self.assertEqual(steady["banks"][0], 0)
        for row in (first, steady):
            self.assertEqual(row["banks"][1::2], [0, 0])
            self.assertGreater(row["banks"][2], 0)
            self.assertGreater(row["trained"], 0)
            self.assertGreater(row["stack"], 0)
            self.assertEqual(sum(row["banks"]), row["trained"] + row["stack"] + row["ordinary"])

    def test_dispatch_ignores_the_halt_after_a_trained_block(self):
        rom = cartridge("04 76")
        rom = rom[:32768]
        rom[0x147:0x14A] = bytes(3)
        options = {"rom_aot": True, "hot_blocks": 1, "train": 0, "dispatch": True}
        first, steady = measure(rom, bytes(1), **options)
        self.assertEqual(first["dispatch"], {"banks": [1, 0], "trained": 1, "stack": 0, "ordinary": 0})
        self.assertEqual(steady["dispatch"], {"banks": [0, 0], "trained": 0, "stack": 0, "ordinary": 0})
        with self.assertRaisesRegex(ValueError, "--hot-blocks"):
            list(measure(rom, b"", dispatch=True))

    def test_scan_work_includes_partial_and_full_final_scans(self):
        rom = cartridge("04 18 fd")
        opts = {"rom_aot": True, "hot_blocks": 4, "train": 0, "scan_ir": True}
        for row in measure(rom, bytes(2), **opts):
            self.assertEqual(len(row["scan_ir"]), row["scans"])
            self.assertEqual(sum(row["scan_ir"]), row["ir_statements"])
            self.assertGreater(min(row["scan_ir"]), 0)

        m = model(rom)
        m.cycle_step = compile_actions(m.actions, count=True)
        m.mem[0xFF40] = 0
        m.state.update(GbFrameDots=70224 - 4 * 128, _ir_count=0)
        work = []
        self.assertEqual(elapsed(m, 0, work), (512, 128))
        self.assertEqual(work, [m.state["_ir_count"]])

    def test_bad_selections_and_ineligible_instructions(self):
        rom = cartridge("cd 34 12")
        for starts in ((256,), (0, 0), (-1,), (65536,), (0x3FFF,), (1.5,)):
            with self.assertRaises(ValueError):
                model(rom, starts)
        with self.assertRaises(ValueError):
            clockcode.profile(rom, Schedule(), b"", clockcode.MAX_BLOCKS + 1)
        with self.assertRaises(ValueError):
            Machine(rom, runtime=True, clocked=True, clock_blocks=(0,))
        with self.assertRaises(ValueError):
            logix.project(rom, runtime=True, clocked=True, hot_blocks=4, skip_idle=True)
