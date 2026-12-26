# DMG support matrix

The [seven game replays](homebrew.md#measured-agreement) measure gameplay and image agreement against PyBoy. The tables below describe individual emulator features. Use both when evaluating a change. A game can reach a victory screen while exercising only a few hardware features.

## Clocked execution

Add `--clocked` to `--runtime` for the four-dot machine-cycle scheduler. In the offline model, byte decoding, prelinked ROM-AOT and [clocked ROM blocks](design.md#clocked-rom-blocks) passed **66 of 66** selected Mooneye ROMs. All three matched all **23,040** DMG Acid2 shades on request nine. The default runtime still prioritizes PLC throughput. Its results are recorded separately below.

| Feature | What the clocked model exercises | Remaining boundary |
|---|---|---|
| CPU and interrupts | Delayed EI, DI cancellation, HALT wake and repeated fetch, priority, five-cycle interrupt entry, bytewise stack access and wrapped IE writes | STOP is unsupported. The instruction model still batches some operand reads. |
| Divider and timer | All four TAC rates, DIV and TAC falling edges, delayed TIMA reload, interrupt assertion, TMA and TIMA writes during reload | Events have machine-cycle resolution. |
| LCD timing | LY, LYC, combined STAT edges, VBlank, display restart, scroll and sprite fetch delays, access windows | No dot-by-dot pixel FIFO or full window timing model. |
| Display | Per-row LCDC, scroll, palettes, WX and internal window row. A hidden window pauses its row counter. | VRAM and OAM come from frame publication. Mid-line writes and earlier versions of tile and object memory are lost. |
| DMA and memory | OAM DMA startup, restart, source mapping and contention, HRAM and echo RAM execution | No general bus-conflict model. No battery persistence. |
| Cartridges | Fixed 32 KiB layouts including the two-bank MBC5 DMA probe, plus [64 KiB MBC1](design.md#banked-cartridges) with banked instruction fetches, operands and DMA | The four-bank profile requires type 1 with no cartridge RAM. Larger ROMs and banked RAM are unsupported. |
| Serial | Internal clock and completion interrupt with an unconnected input | No external link, audio or CGB support. |

Without idle skipping, each dispatch slot advances four dots even in HALT. A request ends at VBlank or after a frame interval with the LCD disabled. A partially executed instruction continues on the next request. A steady LCD frame takes 17,556 slots, or 138 scans at 16 blocks of eight slots per scan. See the [physical L61 measurements](validation.md#clocked-idle-performance). Hot blocks bypass cycle scheduling and cannot be combined with this mode.

Use `--clocked --skip-idle` on the build or offline command. On a live connection, specify only `--clocked` for timing. The controller already has the selected scheduler.

The whole-row shortcut advances one scanline at a time between late HBlank intervals. HALT advances 456 dots. A supported loop reads a zero byte from high RAM with LDH, tests A with AND A, then branches back on zero. Once the registers and flags are stable, the scheduler advances 16 or 17 complete iterations (448 or 476 dots). This preserves the instruction phase relative to the next interrupt. The skipped line still updates DIV, LY, STAT coincidence, the window counter and all three raster words.

Both shortcuts stop before VBlank and require no pending enabled interrupt, outstanding instruction, delayed EI, HALT bug, timer reload, serial transfer or DMA. The polling loop also requires an inactive timer and no enabled STAT sources. HALT can cross a row with a running timer by counting falling edges of the selected divider bit. A possible TIMA overflow, mode interrupt or enabled coincidence interrupt on the next line keeps the shorter waits. These decisions use the current machine state and instructions independently of the cartridge name and address.

For shorter waits, a halted CPU advances to the next display event or the tick before a timer transition. DMA, serial transfers and timer reloads keep their individual ticks. The normal clock logic handles interrupt arrival and wake-up.

The same option combines instruction cycles when the display has no intervening event. For an ordinary instruction whose fetch cannot observe the timer, it can decode before advancing the clock. If the entire instruction stays inside a stable LCD mode after sprite search and before the next timer edge, it advances DIV and the display clocks directly, then retires the instruction. Otherwise the normal clock path samples the first tick and checks how many dots remain before the selected divider bit changes. It combines the rest of the instruction only when it can finish before that transition. A pending timer reload always takes individual ticks. The scheduler can combine both bytes of a complete stack operation in work RAM or high RAM. Mapped or partially completed stack transfers keep their individual bus cycles. A two-byte store of SP always stops for the first write. This path retires one instruction at a time.

Clocked builds with `--rom-aot --skip-idle --hot-blocks N` can combine trained blocks and ordinary ROM instructions in a window of up to 256 dots (64 instructions). The LCD-off limit is 128 dots. An enabled timer also limits each window to one period and stops it before any overflow. The controller checks the device clocks, memory mapping and bus access at runtime. Reads of STAT, LY, VRAM and OAM follow the [display timing rules](design.md#clocked-rom-blocks) even when a window crosses a transition. A trained register loop can repeat inside the window while preserving each timed read and the final branch outcome. The controller can also group [high-RAM countdowns during VBlank DMA](design.md#sprite-transfers) while preserving every transfer byte. Set the budget `N` to 1–256. The compiler selects entry points from a representative input sequence supplied via `--keys` or `--buttons`. Any other input remains valid during play. Start with a small budget and check the compiled controller memory before downloading. The [128-entry benchmark](validation.md#clocked-instruction-windows) used considerably more memory than standard ROM-AOT.

During sprite search the first four dots still run separately for STAT and window timing. Later HALT waits and eligible instructions can cover multiple four-dot ticks. A bounded loop visits the corresponding OAM entries in order before the last tick’s CPU access. It stops at the tenth intersecting sprite, including sprites clipped horizontally, or at the end of the 40-entry table. A batch reaching dot 84 finishes the search before computing the line’s drawing time. A timer edge can split the search without restarting it.

A 29-bit mask records groups of five scanlines that could contain a sprite, using the taller 16-pixel size for both heights. A clear bit allows the scheduler to omit Y comparisons. A set bit always uses the ordered search. Accepted writes to OAM Y bytes and DMA invalidate the mask. A dirty mask allows all lines until the next search starts with DMA idle. Horizontal movement, scrolling and height changes require no rebuild. The two lookup tables use 400 DINTs.

Joypad sampling checks both the host key mask and the guest's row selection. A change to either recomputes the input lines and checks for a falling edge before interrupt sampling.

The model accelerates the fixed instruction and device logic from the same intermediate representation used for Structured Text. Specialized blocks use integer operands decoded from the local cartridge. Use `--clocked` on both the build and live commands. With `--buffered` the [clocked raster transfer](design.md#clocked-raster-transfer) can return up to eight groups of scanlines in the command guard. More complex scenes, older buffered projects and unbuffered builds use four 108-DINT reads of `GbRaster`. Every response still includes 432 raster words. Rebuild the Go bridge for new clocked buffered projects.

Timing references include Pan Docs on [interrupts](https://gbdev.io/pandocs/Interrupts.html), [timer edges and reloads](https://gbdev.io/pandocs/Timer_Obscure_Behaviour.html), [rendering](https://gbdev.io/pandocs/Rendering.html) and [OAM DMA](https://gbdev.io/pandocs/OAM_DMA_Transfer.html).

## Default runtime capabilities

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

| Group | Clocked pass | Default pass | Default failure | Default blocked | Default timeout |
|---|---:|---:|---:|---:|---:|
| Bits and OAM memory | 3/3 | 2 | 1 | 0 | 0 |
| Boot | 3/3 | 1 | 2 | 0 | 0 |
| Decimal adjust | 1/1 | 1 | 0 | 0 | 0 |
| Control flow, divider and interrupts | 27/27 | 2 | 8 | 17 | 0 |
| OAM DMA | 6/6 | 0 | 0 | 6 | 0 |
| Display timing | 12/12 | 0 | 3 | 4 | 5 |
| Serial | 1/1 | 0 | 1 | 0 | 0 |
| Timer | 13/13 | 0 | 0 | 13 | 0 |
| **Total** | **66/66** | **6** | **15** | **40** | **5** |

The [clocked results](../tools/mooneye-clocked.json) use an 8,388,608 machine-cycle or 512-request limit per ROM. The longest test, sprite timing, completed in 4,181,760 cycles. Both decoders agreed on the result and iteration count for every test. This covers the selected DMG acceptance set only.

The default runtime passes are `bits/mem_oam`, `bits/reg_f`, `boot_regs-dmgABC`, `div_timing`, `halt_ime0_ei` and `instr/daa`. A reported failure is the test's own failure signature. Blocked includes 17 unsupported interrupt states, 15 HRAM/DMA faults, five stack bounds faults, two invalid execution targets and one unsupported cartridge. The diagnostic budget is 262,144 iterations or 64 waits. Runtime and ROM-AOT agreed on every result and iteration count. See the [individual outcomes](../tools/mooneye.json).

[DMG Acid2](https://github.com/mattcurrie/dmg-acid2) is a separate visual check. PyBoy 2.9.1 reached the [official 160×144 image](https://github.com/mattcurrie/dmg-acid2/blob/master/img/reference-dmg.png) on tick 12 with the project entry shim. Both default decoders stopped with fault 6 at `$021D` on the second request, with only LCD interrupts enabled. The clocked decoders ran the same unmodified ROM through its LCD interrupts and matched the reference. The comparison uses a digest of the decoded shade indices in row order, with zero for white.

## Reproduce

Place the original [Mooneye ZIP](https://gekkio.fi/files/mooneye-test-suite/mts-20240926-1737-443f6e1/mts-20240926-1737-443f6e1.zip) and optional [DMG Acid2 v1.0 ROM](https://github.com/mattcurrie/dmg-acid2/releases/download/v1.0/dmg-acid2.gb) outside the repository. The runner verifies their SHA-256 hashes and reads the ZIP in memory.

```sh
python3 -m tools.mooneye /path/to/mts-20240926-1737-443f6e1.zip --acid2 /path/to/dmg-acid2.gb
python3 -m tools.mooneye /path/to/mts-20240926-1737-443f6e1.zip --clocked --strict --acid2 /path/to/dmg-acid2.gb
python3 -m tools.mooneye /path/to/mts-20240926-1737-443f6e1.zip --clocked --skip-idle --strict --acid2 /path/to/dmg-acid2.gb
python3 -m tools.roundtrip --acd acd --runtime --rom-aot --clocked --skip-idle --buffered --rom /path/to/dmg-acid2.gb
python3 -m tools.compare_alu
python3 -m tools.compare_cb
python3 -m tools.compare_daa
```

The default Mooneye command checks for changes to the recorded results, including improvements that require review. Add `--strict` to require every test to pass or `--report /path/to/results.json` to save individual Mooneye outcomes. These checks run offline. An ACD round-trip verifies project generation separately. None of these results measures physical PLC execution.
