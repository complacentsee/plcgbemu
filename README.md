# PLCGBemu

PLCGBemu translates a bounded subset of monochrome Game Boy programs into Logix Structured Text with a ladder entry point. Each compatible cartridge becomes its own controller project. Game state, input and graphics memory live on the PLC. The browser can display a live controller over CIP or run an offline model.

**Original validation** — a 1756-L61/B on firmware 20.12 ran startup and 300 updates of the soundless [Unbricked tutorial’s bricks stage](https://github.com/gbdev/gb-asm-tutorial/tree/702fe91e997a1a1defd5d1ab0333f4cb300add85/unbricked/bricks) with no mismatches or faults. Median controller time was **5.096 ms per update**. Median command-to-echo time over CIP was **19.979 ms** before graphics reads. See [measurements and limits](docs/validation.md#controller-results).

[Project design](docs/design.md) · [Reproduce the experiments](docs/validation.md) · [Live CIP validation](docs/validation.md#live-cip-validation)

On the physical L61/B, [optimized playable Bricks](docs/validation.md#physical-l61-comparison) reduced median PLC time from **6.009 to 3.343 ms** and median time from input to display data from **28.710 to 21.680 ms** across 512 updates per build.

[Block optimization measurements](docs/validation.md#block-optimization) cover controller time and compiled instruction counts. To check a cartridge offline, run `python3 -m tools.block_cost --rom build/chrono.gb` after building Chrono. Regenerate saved traces with the same translator revision used to build the PLC project.

## Play Frost Relay

Slide a courier across six ice rooms. Collect the three diamonds, then reach the unlocked gate. Each arrow press starts a slide that continues until the next obstacle. **X** (B) retries the current room, **Z** (A) advances after a clear, and **Enter** (Start) returns to room one.

With Python 3.12+ and RGBDS 1.0.5 on PATH, run the following commands.

```sh
python3 -m examples.frost.build
python3 -m plcgb play --rom build/frost.gb --port 8866
```

Open [Frost Relay](http://127.0.0.1:8866/). The [cartridge source](examples/frost/main.asm) runs the movement, collision checks, scoring and graphics updates. The [validation guide](docs/validation.md#frost-relay) includes a complete campaign replay.

## Try runtime dispatch

[Play seven homebrew games](docs/homebrew.md) in the offline viewer with locally supplied cartridges. The [support matrix](docs/support.md) covers CPU, graphics, interrupts and cartridge support, including Mooneye and DMG Acid2 results.

```sh
python3 -m tools.homebrew /path/to/cartridges --play
```

For games that depend on LCD interrupts or timer edges, try the opt-in [clocked runtime](docs/support.md#clocked-execution). It passes the 66 selected DMG Mooneye acceptance tests and DMG Acid2 offline. Use `--skip-idle` to combine safe instruction cycles, sprite searches and idle waits. The earlier scanline shortcut cut median time on a static screen from 2,278 ms to 177 ms on a [physical L61/B](docs/validation.md#clocked-idle-performance). The updated scheduler reduced median gameplay scans from 26 to 13 in an offline replay. Keep the default runtime for throughput. For a trained clocked build, add `--hot-blocks 128` and representative inputs to the build command. This option requires `--rom-aot --skip-idle` and uses extra controller memory. See the [measurement and build recipe](docs/validation.md#clocked-rom-blocks).

```sh
python3 -m tools.homebrew /path/to/cartridges --play --clocked --skip-idle
python3 -m plcgb play --runtime --clocked --skip-idle --rom-aot --rom /path/to/cartridge.gb
python3 -m plcgb build --runtime --clocked --skip-idle --rom-aot --buffered --rom /path/to/cartridge.gb
```

The clocked commands above also accept [64 KiB MBC1 cartridges](docs/design.md#banked-cartridges) without external RAM. For live play, rebuild the Go bridge with `(cd live && go build -o ../build/live .)` and use `--clocked` with the same local ROM. The bridge checks all four banks before sending a command. In two [physical L61/B movement replays](docs/validation.md#physical-l61-with-compact-raster-transfer), the 128-entry build delivered 4.45 and 4.46 completed updates/s over CIP on a 64 KiB cartridge, with 4.21 and 4.23 visible changes/s. It occupied 485,295 of 524,288 user-memory DINTs. Check memory use for each new build, since the selected instructions affect code size.

For a 32 KiB DMG cartridge with computed jumps (ROM-only or MBC1 with one 8 KiB RAM bank), try the experimental `--runtime` mode. It generates a bounded SM83 interpreter in Structured Text. Static translation remains the default. You can test the alternate path with Orbit.

```sh
python3 -m examples.orbit
python3 -m tools.compat --runtime --keys RULD build/orbit.gb
python3 -m plcgb play --runtime --rom build/orbit.gb --port 8869
```

The [runtime divider](docs/design.md#runtime-divider) advances with guest instruction timing, including between reads in one update. Games that sample it can produce different results when button timing changes. Rebuild and download the project to update an older PLC runtime. The [execution limits](docs/design.md#runtime-dispatch) describe the supported waits and silent single-player I/O. `build`, `trace`, `tools.live_trace` and `tools.roundtrip` accept the same option. Generated project files and validation traces contain the cartridge. Keep them private when using your own backup.

### Translate frequently used code at build time

For the default runtime, use `--hot-blocks` with a representative input sequence to generate a single L5X with short sections of guest code translated directly to Structured Text. By default the build runs the offline model once and links up to four sections that frequently run together. The PLC executes translated blocks when possible and handles other paths with the grouped opcode dispatcher. You can play with different inputs after downloading. No host-side translation runs during live play.

```sh
python3 -m plcgb build --runtime --hot-blocks 64 --rom build/orbit.gb --keys RULDRULD
python3 -m tools.roundtrip --acd acd --runtime --hot-blocks 64 --rom build/orbit.gb --keys RULDRULD
python3 -m tools.runtime_cost --rom build/orbit.gb --keys RULDRULD --train 4 --hot-blocks 64
```

The second command optionally checks the generated project with `acd_go`. The third trains on reset and the first four inputs, then estimates what fraction of guest steps would use translated sections over the remaining four inputs. It also reports how many sections ran through a direct link. Add `translated_dispatches` and `interpreted_steps` to count trips through the main dispatcher. Measure elapsed time separately on the target controller.

Choose a budget from 1 to 384, or up to 576 with `--rom-aot`. Frequent single instructions qualify too. Larger budgets increase project size and can slow unprofiled paths. Omit the option to use only runtime dispatch. See [execution rules](docs/design.md#build-time-specialization) and [timing measurements](docs/validation.md#runtime-performance).

### Compile all ROM entry points

For an unbanked 32 KiB cartridge, add `--rom-aot` to `--runtime`. The build resolves instructions and operands at every byte offset, so even a computed jump to an unprofiled address has a prebuilt entry. The PLC still selects a shared ST body at runtime. Unsupported or truncated instructions fault if reached. See [the table layout and limits](docs/design.md#whole-rom-translation).

```sh
python3 -m plcgb inspect --runtime --rom-aot --rom build/orbit.gb
python3 -m plcgb play --runtime --rom-aot --rom build/orbit.gb
python3 -m plcgb build --runtime --rom-aot --hot-blocks 64 --rom build/orbit.gb --keys RULDRULD
python3 -m tools.roundtrip --acd acd --runtime --rom-aot --hot-blocks 64 --rom build/orbit.gb --keys RULDRULD
python3 -m tools.runtime_cost --rom-aot --rom build/orbit.gb --keys RULDRULD --train 4 --hot-blocks 64 --per-update
```

To investigate slow frames, add `--per-update` to `tools.runtime_cost`. Match each update to the viewer trace using reset as update zero. Compare `table_steps` and `translated_dispatches` across budgets with the same inputs and training prefix. Use controller timing to check the result. The [larger profile measurements](docs/validation.md#larger-rom-profiles) cover code size and frame times. On a [physical L61/B](docs/validation.md#physical-l61-rom-profile), the 576-section ROM build reduced median PLC time by 11.4% compared with the earlier 384-section runtime build and left only 59.84 KiB of user memory free.

Offline play and trace use the generated tables for all ROM instructions. In the default runtime, combining `--rom-aot` and `--hot-blocks` lets the compiler fit sections to scan boundaries and link up to eight of them, including guarded work RAM writes. The compiler also keeps frequently used jumps into the middle of a chain available as direct entries. This trades additional ST code for fewer lookups. See the [performance measurements](docs/validation.md#direct-entry-into-chains). Omit `--hot-blocks` to build without training. The live viewer uses the same CIP interface for either project. The L5X, ACD and controller snapshots contain the cartridge and should stay private.

## Try Orbit

[Orbit](examples/orbit.py) is a small interactive demo of VBlank interrupts, mirrored RAM and sprite DMA. It needs only Python 3.12 or later.

```sh
python3 -m examples.orbit
python3 -m plcgb play --rom build/orbit.gb --port 8864
```

Open [Orbit](http://127.0.0.1:8864/) and use the arrow keys to move the ship. **Space** pauses the animation. **Step** runs one interrupt and returns to the next wait. To try 8×16 sprites, build with `python3 -m examples.orbit --tall` and use `build/orbit-tall.gb`. See [validation results](docs/validation.md#orbit).

## Exercise banked code and timers

[Chrono](examples/chrono.py) uses Orbit's graphics to test 64 KiB MBC1 bank switching, AF stack operations, decimal arithmetic and timer interrupts together. The timer handler counts overflows and the VBlank handler calls different code at the same guest address. The [validation guide](docs/validation.md#chrono) explains what to check and how to compare generated instructions with `acd_go`.

```sh
python3 -m examples.chrono
python3 -m tools.compat --emit build/chrono --keys RULD build/chrono.gb
python3 -m plcgb play --rom build/chrono.gb --port 8865
```

## Try Lampbank

[Lampbank](examples/lampbank/main.asm) is an original four-board puzzle for the same translator. From the checkout root with Python 3.12+ and RGBDS 1.0.5 on PATH, run the following.

```sh
python3 examples/lampbank/build.py
python3 -m plcgb play --rom build/lampbank.gb --port 8863
```

Open [Lampbank](http://127.0.0.1:8863/). Light all nine lamps. The arrows move the cursor. **Z** (A) flips a lamp and its horizontal and vertical neighbors. Press it again after solving to advance. **X** (B) retries the board. **Enter** (Start) returns to the first board. The game runs entirely in guest instructions. The example includes [a solution replay](examples/lampbank/solve.txt) and [validation instructions](docs/validation.md#lampbank).

## Play on a lab controller

The live viewer reached **about 26 FPS** in a local browser against a physical L61/B running Bricks. It reads PLC graphics and timing over CIP. The browser sends button inputs and displays pixels. The host never executes the guest in live mode.

Use a dedicated test controller with the current generated project already running and no other writer. For Bricks, build the [playable cartridge](docs/validation.md#playable-bricks) with the paddle fix first. Earlier projects lack the read-only `GbVideo` tag. Set `PLC_ADDR` to the controller address and use the ROM that generated the project. For Pulse, omit `--rom`. Use Python 3.12+ and Go 1.22+.

```sh
mkdir -p build
(cd live && go build -o ../build/live .)
python3 -m plcgb live --controller "$PLC_ADDR" --slot 0 --rom build/bricks-play.gb
```

Open the [live monitor](http://127.0.0.1:8862/). The viewer checks the entire ROM before allowing input. It initializes a fresh game or attaches to the current frame and starts paused. **Space** plays or pauses, **← →** move the paddle, **Step** advances one update and **Reset** restarts the game on the PLC. Switching away from the tab pauses play. Stop the server with Ctrl+C to release the connection.

For an exclusive lab session on a controller that supports CIP Multiple Service Packet, add `--fast-cip` to the live command. Rebuild `build/live` first. This mode combines video and command reads, adjusts poll timing using recent PLC execution times and retries and temporarily opens up to three additional readers for bulk transfers. An immediate next input can use the command check from the last video packet for up to 5 ms. **Only one writer may use the controller.** The default keeps a separate pre-write check and uses one connection. See [adaptive polling measurements](docs/validation.md#adaptive-cip-polling).

To use a registered data table, add `--data-table` to the live command. This selects fast polling and reads the complete video packet and command by table ID. It needs CIP class `0xB2` support and the same exclusive access as `--fast-cip`. No project download is needed. See [table setup](docs/design.md#registered-video-table) and [L61 results](docs/validation.md#registered-video-table).

For [alternating display pages](docs/design.md#buffered-display-pages), add `--buffered` to **both** the build and live commands. Rebuild the Go bridge and download the matching project. This mode needs exclusive access and CIP class `0xB2`. It uses one connection for commands and page polls and two more for background updates. With `--clocked`, the bridge can fetch [up to eight groups of scanlines](docs/design.md#clocked-raster-transfer) in the final frame check. This requires CIP Multiple Service Packet support. More complex scenes and older clocked projects use both readers to fetch the full raster. The viewer caches tile graphics and maps until the PLC reports a write. It checks the protocol before sending input. [L61 measurements](docs/validation.md#buffered-pages-on-the-physical-l61) show faster scene changes and similar gameplay speed.

For the dedicated L61/B lab setup, add `--profile profiles/l61-v20-live.json` to the **build** command to try a 50% system overhead time slice. This requires a new project download. The default stays at 20%. The viewer flag and the project setting are independent. See the [hardware comparison](docs/validation.md#live-controller-profile).

**Target FPS** sets the desired update rate for both viewers. The default is 30. Each browser remembers its choice per address and port. Choose a lower rate for steadier play when the link time varies. For example, 20 FPS allows 50 ms per update and 4 FPS allows 250 ms. Late updates appear as soon as they arrive. The viewer keeps one request in flight and never queues extra moves to catch up. Link time includes PLC time. Browser drawing adds a little more time.

The only writable tag is `GbCommand`. The viewer never downloads projects or changes controller modes. For connection errors check the terminal, resolve the cause and relaunch. See the [video protocol](docs/design.md#live-display) and [hardware results](docs/validation.md#live-display-results).

## Try the model

Run from the checkout root with Python 3.12 or later. The default demo needs no downloads, emulator, PLC or external packages.

```sh
python3 -m plcgb play
```

Open [the local monitor](http://127.0.0.1:8861/). Use **←** and **→** to move the cross. **Space** pauses. **Step** advances one update. **Reset** restarts the program. Stop the server with Ctrl+C.

Pulse is a small, original 32 KiB diagnostic generated by [probe.py](plcgb/probe.py). Its guest instructions draw a sprite, read the joypad and increment a byte in working RAM. The monitor presents the offline model at up to 30 updates per second. The displayed scan count measures how the compiler divides work into batches.

## Inspect and build

```sh
python3 -m unittest -v
python3 -m plcgb inspect
python3 -m plcgb trace --keys ..RRRRLL
python3 -m plcgb build
```

The trace prints the program counter, blocks, modeled scans, heartbeat and sprite position. It writes a grayscale snapshot to `build/frame.pgm`. The build writes `build/PlcGbEmu.L5X`. These commands run offline. The separate Go validator connects only to an explicitly selected controller.

For Bricks, [assemble the tutorial cartridge](docs/validation.md#external-test-cartridge) to keep the original reference image. Build the playable variant separately for paddle collisions and automatic serves after a miss.

```sh
python3 -m tools.build_bricks
python3 -m plcgb build --rom build/bricks-play.gb --out build/bricks-play
python3 -m plcgb play --rom build/bricks-play.gb
```

## Screen other programs

Run the offline checker on one or more ROMs. Without paths it tests Pulse.

```sh
python3 -m tools.compat build/*.gb
python3 -m tools.compat --emit build/candidates build/*.gb
python3 -m tools.compat --buttons "01 01 02 00" --profile profiles/l62-v20.json build/bricks.gb
python3 -m plcgb build --profile profiles/l62-v20.json --rom build/bricks.gb --out build/l62
```

Each JSON line reports the first failure or a sampled run. The checker follows reachable code, translates the instructions, executes startup and the selected button sequence, and decodes each display snapshot. The default sequence exercises each joypad bit. A sampled run covers only those inputs. The checker exits nonzero if any image fails.

With `--emit`, each passing sample gets a separate folder with `PlcGbEmu.L5X`, a full CIP validation trace (`trace.jsonl`) and a manifest containing the target profile, inputs, coverage and SHA-256 checksums. The destination name depends on the contents. Identical builds reuse the folder. The tool refuses to overwrite changed files. Keep these outputs private. They embed cartridge data. Screening and generation are offline and do not certify a project for hardware.

Compatibility checks, traces and PyBoy comparisons share the same input notation. Use `--keys "R.A."` for Right, release, A, release. Letters `R L U D A B S T` correspond to bits 0 through 7, with S for Select and T for Start. Use `--buttons "11 00"` for simultaneous Right+A followed by release. The browser accepts arrow keys, Z, X, left Shift and Enter, or the on-screen controls.

The supported DMG profiles cover 32 KiB ROM-only, 32 KiB MBC1 with 8 KiB session RAM in runtime mode, and a [64 KiB MBC1 subset](docs/design.md#banked-cartridges). Frames use LCD polling or HALT with VBlank and an optional timer. The viewer supports a scrolling background, a window and 8×8 or 8×16 sprites. [Target profiles](docs/design.md#target-profiles) configure controller metadata and scan budgets separately from guest compatibility. The default targets the L61 on v20. The v19 and L62 profiles have offline coverage only.

The project omits audio, persistent saves and a full pixel processor. Use the clocked runtime for active interrupts and machine-cycle timing. It does not include a third-party cartridge, boot ROM, firmware or controller emulator. Generated Logix files embed the selected cartridge. Keep those outputs private.
