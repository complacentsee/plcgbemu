"""ROM-only runtime checks using small original programs and the Orbit demo."""

import unittest
from xml.etree import ElementTree as ET

from examples.orbit import build
from plcgb import decode, runtime
from plcgb.display import pixels
from plcgb.logix import project
from plcgb.model import Machine
from plcgb.probe import cartridge
from plcgb.target import Schedule
from tools.compat import screen
from tools.live_trace import trace


def flag_demo():
    # Work RAM stack, C-indexed high RAM, a flag poll and an indirect jump.
    # The VBlank handler signals $FF92. Main clears it, counts the event
    # and jumps back to the load. No HALT or direct JP destination.
    setup = bytes.fromhex("31 ff cf 3e 01 ea ff ff 0e 92 fb 00")
    poll = 0x150 + len(setup)
    loop = bytes.fromhex("f0 92 a7 28 fb af e2 04 21") + poll.to_bytes(2, "little") + b"\xe9"
    irq = bytes.fromhex("f5 3e 01 e2 f2 5f f1 d9")
    return cartridge(setup + loop + irq, vblank=poll + len(loop))


class RuntimeTests(unittest.TestCase):
    def test_divider_moves_between_reads_before_first_yield(self):
        # Reset DIV, sample it twice in quick succession, then wait 256 clocks.
        code = bytes.fromhex("e0 04 f0 04 47 f0 04 4f") + bytes(64) + bytes.fromhex("fa 04 ff 76")
        for size in (1, 16):
            m = Machine(cartridge(code), Schedule(size), runtime=True)
            m.frame()
            self.assertEqual(tuple(m.state["Gb" + r] for r in "BCA"), (0, 0, 1))

    def test_divider_reset_preserves_frame_position(self):
        # Entry JP, LD A, LDH IE, EI, LDH DIV finish at clock 52.
        code = bytes.fromhex("3e 01 e0 ff fb e0 04 76 76")
        m = Machine(cartridge(code, vblank=0x158), runtime=True)
        m.frame()
        self.assertEqual((m.state["GbPhase"] + m.state["GbTicks"]) & 65535, 4)
        m.frame()
        self.assertEqual(m.state["GbPhase"], (70224 - 52) & 65535)
        self.assertEqual(m.state["GbTicks"], 20 + 16 + 4)

    def test_overrun_delivers_pending_interrupt_without_rewinding_div(self):
        rom = cartridge(bytes.fromhex("3e 01 e0 ff fb 76 76"), vblank=0x156)
        m = Machine(rom, runtime=True)
        m.frame()
        m.state.update(GbPhase=32768, GbTicks=80000)
        m.frame()
        self.assertEqual(m.state["GbPhase"], (32768 + 80000) & 65535)
        self.assertEqual(m.state["GbTicks"], 20 + 16 + 4)

    def test_dma_wait_counts_elapsed_clocks(self):
        for prefix, extra in [(b"", 0), (bytes.fromhex("3e c0"), 8)]:
            m = Machine(flag_demo(), runtime=True)
            m.state.update(GbPC=0xFF80, GbSP=0xC000, GbA=0xC0)
            code = prefix + decode.DMA_STUB
            m.mem[0xFF80 : 0xFF80 + len(code)] = code
            for action in runtime.step():
                action.run(m.state)
            self.assertEqual(m.state["GbFault"], 0)
            self.assertEqual(m.state["GbTicks"], 672 + extra)

    def test_conditional_dma_reads_the_high_ram_page(self):
        code = bytes.fromhex("f0 a0 b7 c8") + decode.DMA_STUB
        for page, elapsed in ((0, 36), (0xC0, 696)):
            m = Machine(flag_demo(), runtime=True)
            m.state.update(GbPC=0xFF80, GbSP=0xC100, GbA=0x99)
            m.mem[0xFF80 : 0xFF80 + len(code)] = code
            m.mem[0xFFA0] = page
            m.mem[0xC000] = 0x65
            m.mem[0xC100:0xC102] = b"\x34\x12"
            for action in runtime.step():
                action.run(m.state)
            self.assertEqual((m.state["GbPC"], m.state["GbFault"]), (0x1234, 0))
            self.assertEqual((m.state["GbA"], m.state["GbTicks"]), (0, elapsed))
            self.assertEqual(m.mem[0xFE00], 0x65 if page else 0)

    def test_flag_and_work_stack(self):
        rom = flag_demo()
        with self.assertRaises(decode.Unsupported):
            Machine(rom)
        m = Machine(rom, runtime=True)
        m.frame()
        parked = m.state["GbPC"]
        self.assertEqual(m.mem[parked], 0xF0)
        for n in range(1, 5):
            m.frame()
            self.assertEqual(m.state["GbPC"], parked)
            self.assertEqual(m.state["GbSP"], 0xCFFF)
            self.assertEqual(m.mem[0xCFFD:0xCFFF], parked.to_bytes(2, "little"))
            self.assertEqual(m.mem[0xFF92], 0)
            self.assertEqual((m.state["GbB"], m.state["GbE"]), (n, 1))
            self.assertEqual(m.mem[0xFF04], (70224 * n >> 8) & 255)

    def test_rejects_missing_target_and_out_of_bounds(self):
        for code, fault in [
            ("21 00 80 e9", 1),
            ("d3", 1),
            ("31 00 c0 c5", 4),
            ("31 ff df c1", 4),
            ("31 80 ff f5", 4),
            ("31 fe ff f1", 4),
            ("31 00 80", 4),
            ("cd 80 ff", 7),
            ("3e 05 e0 07", 6),
            ("3e 04 e0 07 e0 ff", 6),
            ("3e 04 e0 07 e0 04", 6),
            ("3e 01 e0 06 3e 04 e0 07", 6),
            ("3e 01 e0 ff fb af e0 40 76 00", 3),
        ]:
            with self.subTest(code=code):
                m = Machine(cartridge(bytes.fromhex(code)), runtime=True)
                with self.assertRaisesRegex(RuntimeError, f"fault {fault}"):
                    m.frame()
                    m.frame()
                with self.assertRaisesRegex(RuntimeError, "latched"):
                    m.frame()
        for rom in (bytes(65536), bytes(10)):
            with self.assertRaises(decode.Unsupported):
                Machine(rom, runtime=True)

    def test_computed_jump_budget_and_truncation(self):
        m = Machine(cartridge(bytes.fromhex("21 50 01 e9")), Schedule(2, 3), runtime=True)
        with self.assertRaisesRegex(RuntimeError, "scan limit"):
            m.frame()
        self.assertEqual((m.scans, m.blocks, m.state["GbFault"]), (3, 6, 5))
        image = bytearray(cartridge(bytes.fromhex("c3 ff 7f")))
        image[-1] = 0x21
        with self.assertRaisesRegex(RuntimeError, "fault 1"):
            Machine(image, runtime=True).frame()

    def test_cb_memory_and_inert_rom(self):
        rom = cartridge(
            bytes.fromhex("3e 01 ea 00 20 21 00 e0 36 01 cb 06 cb 4e cb 86 cb fe 76 00")
        )
        m = Machine(rom, runtime=True)
        m.frame()
        self.assertEqual(m.mem[:32768], rom)
        self.assertEqual(m.mem[0xC000], 0x82)
        self.assertEqual(m.state["GbNZ"], 2)

    def test_indirect_read_region_boundaries(self):
        machine = Machine(flag_demo(), runtime=True)
        state = machine.state
        # Make stale shadow bytes different from their work RAM aliases.
        machine.mem[0x8000:] = bytes([23]) * 0x8000
        machine.mem[0xC000:0xE000] = bytes([81]) * 0x2000
        for address, expected in [
            (0x9FFF, 23), (0xA000, 255), (0xBFFF, 255), (0xC000, 81),
            (0xDFFF, 81), (0xE000, 81), (0xFDFF, 81), (0xFE00, 23),
            (0xFE9F, 23), (0xFEA0, 255), (0xFEFF, 255), (0xFF80, 23),
        ]:
            state.update(GbH=address >> 8, GbL=address & 255)
            for action in runtime.opcode(0x7E, 1):
                action.run(state)
            self.assertEqual(state["GbA"], expected, hex(address))

    def test_high_page_reads_match_absolute_reads(self):
        for offset in range(256):
            for op in (0xF0, 0xF2):
                with self.subTest(offset=offset, op=op):
                    machine = Machine(flag_demo(), runtime=True)
                    state = machine.state
                    state.update(GbC=offset, GbLo=offset, GbWord=0xFF00 + offset, GbKeys=17)
                    if offset != 0:
                        machine.mem[0xFF00 + offset] = offset ^ 0xA5
                    ref = dict(state, GbMem=machine.mem.copy())
                    for action in runtime.opcode(0xFA, 3):
                        action.run(ref)
                    for action in runtime.opcode(op, 2 if op == 0xF0 else 1):
                        action.run(state)
                    if offset < 128:
                        # These encodings reach the same port at different times.
                        self.assertEqual(ref.pop(runtime.PORT_OFFSET), 16)
                        self.assertEqual(state.pop(runtime.PORT_OFFSET), 12 if op == 0xF0 else 8)
                    self.assertEqual(state, ref)

    def test_orbit_equivalence_and_trace(self):
        rom = build(tall=True)
        static = Machine(rom)
        dynamic = Machine(rom, runtime=True)
        for mask in [0, 1, 2, 4, 8, 5, 10, 0]:
            static.frame(mask)
            dynamic.frame(mask)
            self.assertEqual(pixels(static.mem), pixels(dynamic.mem))
            self.assertEqual(static.mem[0xC000:0xE000], dynamic.mem[0xC000:0xE000])
        rows = list(trace(flag_demo(), "RL", 2, runtime=True))
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[-1]["Command"], 770)

    def test_runtime_screen_only_claims_observed_addresses(self):
        report = screen(flag_demo(), "R.L.", runtime=True)
        self.assertEqual(report["stage"], "sampled")
        self.assertGreater(report["visited_addresses"], 0)
        self.assertNotIn("unvisited", report)
        self.assertEqual(screen(flag_demo(), "R.L.")["stage"], "decode")

    def test_project_has_only_command_writable(self):
        root = ET.fromstring(project(flag_demo(), runtime=True))
        self.assertEqual(
            [t.get("Name") for t in root.findall('.//Tag[@ExternalAccess="Read/Write"]')],
            ["GbCommand"],
        )
        code = "\n".join(x.text for x in root.findall('.//Routine[@Name="ExecuteBlock"]//Line'))
        self.assertIn("JSR(ReadPort,0);", code)
        self.assertNotIn("GbAddr = 65348", code)
        ports = root.findall('.//Routine[@Name="ReadPort"]')
        self.assertEqual(len(ports), 1)
        lines = "\n".join(x.text for x in ports[0].iter("Line"))
        self.assertIn("GbAddr = 65348", lines)
        self.assertIn("GbPortOffset", lines)
        self.assertNotRegex(code, r"GbMem\[[^\]\n]*GbMem\[")
        self.assertIn("CASE (GbOp AND 240) OF", code)
        self.assertEqual(code.count("CASE GbOp OF"), 16)
        self.assertIn("GbCount := ((GbBatch + 7) AND -8) / 8;", code)
        self.assertIn(f"GbBatch < {16 * runtime.BATCH}", code)
        self.assertIn("GbVideo[GbCursor]", code)
