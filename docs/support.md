# DMG support matrix

The [seven game replays](homebrew.md#measured-agreement) measure gameplay and image agreement against PyBoy. The tables below describe individual emulator features. Use both when evaluating a change. A game can reach a victory screen while exercising only a few hardware features.

## Capabilities

| Feature | Runtime and whole-ROM translation | Evidence or boundary |
|---|---|---|
| CPU instructions | Partial | 244 primary byte values including the CB prefix, plus all 256 CB encodings. STOP is unsupported. Memory and stack guards apply. |
| ALU and flags | Tested subset | PyBoy matched 720 accumulator, 1,024 CB and 2,048 DAA cases. Mooneye passed DAA and the F register test. |
| Startup | Partial | DMG A/B/C register test passes. Startup DIV and I/O values differ. H and C depend on the header checksum as described in [Pan Docs](https://gbdev.io/pandocs/Power_Up_Sequence.html). |
| Stack and control flow | Partial | Calls, returns, computed jumps and signed stack offsets are supported. LD (a16),SP checks that both bytes fit in one of VRAM, WRAM, OAM or HRAM. Push and pop require WRAM or HRAM. |
| Memory and cartridges | Partial | 32 KiB ROM-only, or 32 KiB MBC1 with one 8 KiB session RAM bank. No battery save. The separate static compiler has a [64 KiB MBC1 profile](design.md#banked-cartridges). |
| Joypad | Partial | Both active-low rows and falling edges sampled at supported waits. A busy polling loop can exhaust the request budget. GB Bugs uses Start on reset. |
| Divider and timer | Partial | DIV timing passes. Runtime supports free-running 4,096 Hz TIMA with zero reload and interrupts masked. The [static timer profile](design.md) has separate scheduling. |
| Interrupts | Partial | VBlank at supported waits and a joypad edge before VBlank. Precise EI delay, interrupt priority during execution and LCD status interrupts remain gaps. |
| Graphics | Partial | Scrolling, signed and unsigned tiles, palettes, a fixed window, 8×8 and 8×16 sprites, clipping and priority. Snapshot rendering cannot reproduce mid-frame register changes. |
| OAM and DMA | Partial | OAM storage passes. Recognized DMA routines transfer 160 bytes. Arbitrary HRAM execution, contention and transfer timing remain gaps. |
| Audio, link, CGB-only | Unsupported | Sound and serial registers act as latches. Color-only cartridges are rejected. |

## Hardware acceptance tests

The [Mooneye Test Suite](https://github.com/Gekkio/mooneye-test-suite) uses an instruction breakpoint and a register signature to report a result. The runner reads the original bytes. It never patches the game or injects a passing result. This run uses the 66 acceptance ROMs for the DMG A/B/C family in the pinned release. Other models, manual tests, mapper-specific emulator tests and utilities are excluded.

| Group | Pass | Reported failure | Blocked | Timeout |
|---|---:|---:|---:|---:|
| Bits and OAM memory | 2 | 1 | 0 | 0 |
| Boot | 1 | 2 | 0 | 0 |
| Decimal adjust | 1 | 0 | 0 | 0 |
| Control flow, divider and interrupts | 2 | 8 | 17 | 0 |
| OAM DMA | 0 | 0 | 6 | 0 |
| Display timing | 0 | 3 | 4 | 5 |
| Serial | 0 | 1 | 0 | 0 |
| Timer | 0 | 0 | 13 | 0 |
| **Total** | **6** | **15** | **40** | **5** |

The passes are `bits/mem_oam`, `bits/reg_f`, `boot_regs-dmgABC`, `div_timing`, `halt_ime0_ei` and `instr/daa`. A reported failure is the test's own failure signature. Blocked includes 17 unsupported interrupt states, 15 HRAM/DMA faults, five stack bounds faults, two invalid execution targets and one unsupported cartridge. The diagnostic budget is 262,144 iterations or 64 waits. Runtime and ROM-AOT agreed on every result and iteration count. See the [individual outcomes](../tools/mooneye.json).

[DMG Acid2](https://github.com/mattcurrie/dmg-acid2) is a separate visual check. PyBoy 2.9.1 reached the [official 160×144 image](https://github.com/mattcurrie/dmg-acid2/blob/master/img/reference-dmg.png) on tick 12 with the project entry shim. Both PLC models stopped with fault 6 at `$021D` on the second request, with only LCD interrupts enabled. Supporting the test will require LY/LYC interrupts and scanline rendering. The comparison uses a digest of the decoded shade indices in row order, with zero for white.

## Reproduce

Place the original [Mooneye ZIP](https://gekkio.fi/files/mooneye-test-suite/mts-20240926-1737-443f6e1/mts-20240926-1737-443f6e1.zip) and optional [DMG Acid2 v1.0 ROM](https://github.com/mattcurrie/dmg-acid2/releases/download/v1.0/dmg-acid2.gb) outside the repository. The runner verifies their SHA-256 hashes and reads the ZIP in memory.

```sh
python3 -m tools.mooneye /path/to/mts-20240926-1737-443f6e1.zip --acid2 /path/to/dmg-acid2.gb
python3 -m tools.compare_alu
python3 -m tools.compare_cb
python3 -m tools.compare_daa
```

The default Mooneye command checks for changes to the recorded results, including improvements that require review. Add `--strict` to require every test to pass or `--report /path/to/results.json` to save individual Mooneye outcomes. These checks run offline. An ACD round-trip verifies project generation separately. None of these results measures physical PLC execution.
