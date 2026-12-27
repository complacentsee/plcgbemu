# Reproducing the first experiment

Run from the repository root. The default workflow tests the original Pulse diagnostic. Additional local checks use a separate reference emulator and an optional Logix file converter. Nothing here downloads a project to hardware.

## Clocked idle performance

These physical results use the scanline scheduler at `8157028`, before instruction batching and shorter HALT skips. A dedicated 1756-L61/B running 20.12.79 executed three buffered projects using the same private 32 KiB cartridge and a 50% time slice. The two clocked builds used ROM-AOT without hot blocks. The existing fast build used 576 specialized sections. All used 16 blocks per scan. The clocked projects also sent the 432 scanline words to the Go client over CIP.

The sample covers 40 consecutive no-input updates, indices 12 through 51 after reset. All three builds displayed the same static image throughout this interval. Each clocked update advanced 70,224 guest dots. PLC duration comes from the wall clock on the controller. Link throughput includes the PLC, transport and local bridge through receipt of the display packet. It excludes model comparison and browser rendering.

| Build | Median scans | Median PLC ms | p95 PLC ms | Median link ms | Median CIP calls | Link updates/s |
|---|---:|---:|---:|---:|---:|---:|
| Clocked | 138 | 2,278.22 | 2,283.72 | 2,331.55 | 129 | 0.43 |
| Clocked with idle skipping | 11 | 176.91 | 178.03 | 242.01 | 25 | 4.13 |
| Fast runtime | 3 | 6.22 | 6.79 | 20.71 | 3 | 48.62 |

The idle shortcut reduced median PLC time by 92.2% (12.9×). It reduced total PLC time over the full 52 requests from 119.68 to 34.44 seconds. Work that cannot be skipped costs slightly more with the guards enabled. The first 11 requests spent 25.61 seconds in the baseline and 26.38 seconds with skipping. Use the default runtime when throughput is the priority.

All 52 physical updates on each clocked build matched the corresponding model on command, PC, blocks, scans, display bytes and raster. Both ran with zero controller faults. Two Studio 20.01 download errors surfaced on the emulator before physical testing. Raster initialization now copies from a sufficiently large zero-filled array, and the high RAM lookup uses an intermediate address instead of a nested subscript. Both corrected projects passed Studio export, emulator download and online comparison of all four routines.

### Offline scheduler comparison

The current scheduler matched the four-dot reference at all 733 boundaries on elapsed guest dots, CPU state, device state, memory and raster. The input sequence reached the reference title on update 516, then applied Start at offsets 2, 12 and 22, Left (mask `02`) at 43, A at 48 and Down from 52 through 216.

| Updates | Reference median scans | Row skipping only | Current median scans | Previous slots | Current slots |
|---|---:|---:|---:|---:|---:|
| Static screen, 12–51 | 138 | 11 | 6 | 55,875 | 29,572 |
| Gameplay, 568–727 | 138 | 26 | 13 | 560,890 | 281,238 |

Combining instruction cycles and shorter HALT waits reduced total dispatch slots from 1,868,729 to 1,055,110 over the full replay. Batching sprite searches reduced that to 999,722. During the gameplay sample alone, the last change cut median scans from 15 to 13. The current build still needs physical timing measurements. A scan count alone cannot predict hardware FPS. See also the [seven homebrew replays](homebrew.md#idle-skipping).

Run the paired offline measurement with a local cartridge. It includes startup as update zero and defaults to 51 additional released inputs. Pass `--keys` or `--buttons` for a longer replay.

```sh
python3 -m tools.idle_cost --rom /path/to/cartridge.gb --rom-aot --profile profiles/l61-v20-live.json
```

## Clocked four-bank replay

A private 64 KiB MBC1 cartridge with no RAM used 65,536 prelinked addresses and 5,313 distinct plans. The entry and plan tables occupied 152,324 bytes. Studio 20.01 exported the buffered ROM-AOT project unchanged and downloaded it to a paced **emulated** 1756-L61/B running 20.12.79. With timer-aware batching the controller reported 260,303 of 524,288 user-memory DINTs in use and 263,985 free. That early test used only the emulator. See the [later physical measurements](#dedicated-physical-l61b-201279) and [trained build](#physical-l61-with-trained-blocks).

The input sequence starts with update zero at reset. Press Start on updates 24–27. Hold Right from update 84 and add A when the update is at least 114 and its remainder modulo 42 is less than 15. All other inputs are released. Both builds matched their models on all 160 CIP responses, including command, PC, block count, scan count, display data and all 432 raster words. Both runs reported zero controller faults. One cold boot of the second image timed out before the first request. A fresh copy of the same checkpoint booted successfully.

| Emulated L61, updates 84–159 | Total scans | Median scans | Median controller ms | Median bridge ms | Updates/s |
|---|---:|---:|---:|---:|---:|
| Batching with timer disabled only | 5,540 | 71 | 319.80 | 341.40 | 2.81 |
| Batching before the next timer edge | 3,950 | 51 | 283.68 | 306.17 | 3.23 |

Across these movement inputs, the revised scheduler used 28.7% fewer scans. Throughput including CIP rose 14.7% in this pair of runs. The emulator shares host resources, so the scan counts are more reproducible than elapsed times. The throughput figure excludes model verification and rendering.

### Sprite search during HALT

The same movement inputs at updates 84–159 used 501,724 dispatch slots at `921c729`. Of those, 150,847 started with the CPU halted in mode 2. Batching the sprite search reduced that count to 18,447. Allowing eligible active instructions to cover the same search interval saved another 34,314 dispatches. The combined result was 335,010 slots and 2,657 scans, down 33.2% and 32.7% respectively.

Studio 20.01 exported the updated project unchanged and downloaded it to a temporary emulated L61/B. Its user-memory pool reported 259,909 DINTs in use and 264,379 free. The sprite build and the previous build produced identical PCs and display hashes for all 160 commands. Each also matched its own model on block and scan counts, display bytes and all 432 raster words.

The following three runs used the same movement sample and paced emulator, in the order shown. All three completed without controller faults.

| Updates 84–159 | Median scans | Median controller ms | Median bridge ms | Updates/s |
|---|---:|---:|---:|---:|
| Sprite batching during other validation jobs | 33.5 | 428.10 | 461.54 | 2.16 |
| Previous build, control run | 51 | 287.19 | 309.84 | 2.99 |
| Sprite batching, repeat run | 33.5 | 265.40 | 287.77 | 3.40 |

The repeat run delivered 13.7% more updates per second than the control using unrounded timings. Host load varied across runs, so this pair cannot establish a hardware speedup. The sprite runs used identical block and scan counts on every update.

Offline, the two optimized decoders agreed across 320 updates. Both also matched the four-dot reference on elapsed dots and guest state, including the selected bank. Against PyBoy with audio disabled, 302 of 319 comparable screens matched exactly using the previous snapshot for each completed reference display. Eight differences fell within startup and the title transition through update 40. Nine later differences were confined to the top 15 rows. This checks early gameplay only.

To reproduce the 320-update offline timing and state check with a compatible local image, run the following commands. The first call in `tools.idle_cost` supplies update zero automatically. Omit `--rom-aot` to exercise the byte decoder.

```sh
keys=$(python3 -c 'print(bytes(128 if 24 <= i < 28 else 17 if i >= 114 and i % 42 < 15 else 1 if i >= 84 else 0 for i in range(1, 320)).hex())')
python3 -m tools.idle_cost --rom /path/to/cartridge.gb --rom-aot --buttons "$keys"
```

### Timer-aware HALT, instruction retirement and sprite coverage

These measurements use the same private image, input schedule and buffered clocked ROM-AOT build as the four-bank replay above, with `--skip-idle` and the live L61 profile. The changes use the current bus, timer, LCD and interrupt state. They require no game identifier, PC list, training or change to cartridge bytes. The four-dot scheduler remains available without `--skip-idle`.

On movement updates 84–159 the model dispatched 282,757 slots, down from 335,010 at `aec8712`. Of those, 8,066 started in HALT, down from 60,319. Excluding the 74 wake-ups with pending interrupts leaves 7,992 quiet HALT dispatches. The two schedulers executed the same guest work. The total scan count fell from 2,657 to 2,253. For updates 84–319 it fell from 6,304 to 4,782. This longer interval includes stationary scenes and is unsuitable as a measure of sustained movement.

A private diagnostic counted executed shared-IR statements, including branches, in the same 76 updates. These are a proxy for work. They do not measure elapsed time or CP12 cycles.

| Cumulative change | Executed statements | Static ST instructions from acd_go |
|---|---:|---:|
| Baseline | 23,591,130 | 3,724 |
| Direct instruction retirement and input sampling | 19,431,024 | — |
| Conservative sprite coverage | 18,527,392 | 3,959 |
| Count divider edges during uninterrupted HALT | 15,210,712 | 3,972 |

The sprite search had no intersecting objects on 9,479 of 10,944 lines. Caching a complete search by unchanged OAM would have reused only 432 lines. The new mask rules out groups of empty lines and keeps the original ordered search for all possible hits. It also works for small unbanked games. In a separate snake-game-gameboy sample 10,336 of 10,944 lines had no intersections.

A separate offline experiment trained up to 128 register-only blocks on updates 0–115. It keyed the candidate code by physical ROM address, terminated at branch and bank boundaries and checked for observable clock events. On held-out updates 116–319 the four-bank replay used 9.96% fewer dispatches but only 1.78% fewer executed statements after guard and lookup costs. On seven homebrews, measuring updates 116–219, the reduction in statements ranged from 0.07% to 6.90%. The experiment did not establish a controller speedup and remains outside the shipped runtime. An alias that maps physical bank zero into the upper window would also need to distinguish the two logical PCs before enabling this optimization generally.

A separate trial folded a taken conditional branch’s last bus-free cycle into retirement when the display and timer allowed it. That removed another 16,313 dispatches on the movement replay but saved only 1.7% of executed statements. It remains an offline experiment.

The same statement-count diagnostic on updates 84–159 of seven homebrew input sequences from `tools.homebrew.sequence` showed reductions of 8.1% for gb-pong, 21.5% for DMG-Snake, 15.2% for gb-tictactoe, 17.4% for gameboy-helicopter, 19.1% for GB-BUGS, 22.7% for snake-game-gameboy and 11.6% for pocket-patrick. Tag references increased by 2.8% on gb-pong and fell on the other six. These inputs and the 32 KiB replay used the same scan counts as the baseline. The controller timings below cover only the four-bank cartridge.

#### Validation and timing method

The clocked byte and ROM-AOT models matched the four-dot reference on elapsed guest dots, CPU and device state, memory and raster throughout the 320-update replay. The screen comparison to PyBoy remained at 302 of 319 using the previous snapshot. The 17 existing differences remain. Seven 600-update homebrew replays, the separate 733-update 32 KiB replay, 66 selected Mooneye cases and DMG Acid2 passed. The 32 KiB replay still took 8,008 scans. Studio 20.01 exported the generated ACD unchanged. The acd_go reference check reported zero dangling references. Mint still reported 15 unmeasured and 7 unresolved entries.

Every measured command had to echo the next sequence number and match the input, PC, blocks, scans, display bytes and all 432 raster words. Elapsed bridge time runs from sending input until the client returns the complete response. This includes transport, polling and display reads. Offline reference execution and comparison sit outside this interval. Rate is completed updates divided by the sum of bridge intervals. A repeated poll never counts as an update. The updates column counts completed guest frames. The changes column counts only screens different from the previous completed frame, including the comparison with update 83. There were 73 distinct screen hashes among the 76 movement updates. The client uses 500-byte connected messaging and alternating display pages. Values in the time, scan and request columns are medians.

To reproduce the project with a compatible local image, use the same cartridge for the build and bridge. Keep the output private.

```sh
python3 -m plcgb build --out build/mbc1-l61 --profile profiles/l61-v20-live.json \
  --runtime --clocked --skip-idle --rom-aot --buffered --rom /path/to/cartridge.gb
```

After loading the matching project on a dedicated test controller, use the Go bridge in `-stream -mbc1 -buffered -clocked` mode. Send the 65,536 cartridge bytes once, then send each key mask from the sequence above as a decimal line. On a fresh project the initial response is update zero. When reconnecting, consume the existing snapshot first and send `-1` for a reset. Wait for and verify each response before sending the next key.

#### Paced emulated L61/B 20.12.79

The 76-input rows cover 84–159 and the 236-input rows cover 84–319. A long run subset and the corresponding long run refer to the same session. Tests used disposable instances restored from the validated downloads. The original baseline repeat above measured 3.40 updates/s.

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Baseline, heavy load | 76 | 33.5 | 355.85 | 457.01 | 383.67 | 36 | 2.603 | 2.466 |
| Optimized, heavy load | 76 | 28 | 261.69 | 361.88 | 294.80 | 32 | 3.331 | 3.156 |
| Optimized, long run subset | 76 | 28 | 247.29 | 375.45 | 271.51 | 31 | 3.463 | 3.281 |
| Optimized, long run | 236 | 25 | 189.98 | 376.69 | 218.19 | 28 | 4.753 | 3.464 |
| Optimized A | 76 | 28 | 176.84 | 252.97 | 203.86 | 28 | 4.695 | 4.448 |
| Flat table A | 76 | 28 | 202.94 | 346.52 | 227.90 | 29.5 | 3.979 | 3.770 |
| Flat table B | 76 | 28 | 184.74 | 322.14 | 207.21 | 27 | 4.373 | 4.143 |
| Optimized B | 76 | 28 | 234.19 | 410.43 | 265.15 | 30 | 3.517 | 3.331 |
| Baseline repeat | 76 | 33.5 | 333.57 | 545.24 | 363.37 | 34.5 | 2.601 | 2.464 |

The one-minute Mac load average fell from 53 to 23 during the first completed baseline and from 144 to 55 during the first optimized run. The longer optimized session started at 23 and ended at 19. For the four-run comparison of packed and flat tables the one-minute load was 11–14 at the endpoints, followed by 13–18 for the baseline repeat. Even under these conditions the two identical packed runs differed by over 1 update/s. A separate earlier baseline attempt reported a major fault after 95 completed updates, and one optimized instance asserted during startup. Both occurred under unusually heavy host load. The cause is uncertain. Neither incomplete attempt contributes timings. The completed measured sessions reported no controller faults.

The optimized project used 265,572 of 524,288 emulated user-memory DINTs, up from 259,909. A second experiment replaced the packed index and shared plans with a single descriptor per physical ROM address. This reduced acd_go's ST count from 3,972 to 3,964 and the model's executed statements from 15,210,712 to 14,673,900. It required 292,708 DINTs. The paired timings did not justify replacing the packed layout. The flat table gained about 3.6% in pooled throughput (4.17 vs 4.02 updates/s), less than the run-to-run variation, for 27,136 extra DINTs. Both variants completed identical guest work. The experiment stayed local.

#### Dedicated physical L61/B 20.12.79

The same optimized ACD ran on the lab controller with the 50% system time slice. Its online export matched the routines, layout, tables and cartridge. Both runs started from reset. The longer session includes the movement repeat. No physical baseline for this cartridge was measured.

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Movement | 76 | 28 | 744.14 | 1009.91 | 828.09 | 51 | 1.149 | 1.088 |
| Movement repeat | 76 | 28 | 740.58 | 1008.93 | 835.96 | 52 | 1.150 | 1.090 |
| Long run | 236 | 25 | 645.35 | 988.57 | 724.12 | 45.5 | 1.627 | 1.186 |

The Mac one-minute load average was 12–14 at the start, reset and finish. The two movement samples took 66.16 and 66.06 seconds over the bridge, with 3,973 and 4,039 requests. Each contained 72 changed screens. The controller reported 264,410 of 524,288 user-memory DINTs in use and 259,878 free. Both complete runs reported zero major or minor faults. Movement throughput is well short of 10 updates/s. The median controller interval alone is over seven times the 100 ms budget. Transport improvements alone cannot close that gap. The late part of the longer replay has many unchanged screens, including a static final stretch.

## Clocked ROM blocks

At `46b369b`, the [clocked compiler](design.md#clocked-rom-blocks) trained on reset and inputs 1–159 of the same private 64 KiB MBC1 replay. The 128-entry project uses ordinary Structured Text, including the fallback for ROM addresses outside the profile. All execution stays on the controller. The bridge sends one game command at a time and waits for a complete, verified display. The runtime contains no hard-coded game addresses, input predictions or cartridge patches.

### Reproducing the comparison

Supply your own compatible cartridge and keep the build directory private. For the comparison without trained blocks, omit both `--hot-blocks` and `--train` from the cost command. Omit `--hot-blocks` and `--buttons` from the build.

```sh
rom=/path/to/cartridge.gb
keys=$(python3 -c 'print(bytes(128 if 24 <= i < 28 else 17 if i >= 114 and i % 42 < 15 else 1 if i >= 84 else 0 for i in range(1, 320)).hex())')
python3 -m tools.idle_cost --profile profiles/l61-v20-live.json --rom "$rom" \
  --rom-aot --buttons "$keys" --hot-blocks 128 --train 159 --count-ir
python3 -m plcgb build --out build/mbc1-hot-l61 --profile profiles/l61-v20-live.json \
  --runtime --clocked --skip-idle --rom-aot --buffered --rom "$rom" \
  --hot-blocks 128 --buttons "$(printf '%.318s' "$keys")"
python3 -m tools.mooneye /path/to/mts.zip --acid2 /path/to/acid.gb \
  --clocked --skip-idle --hot-blocks 128 --strict
python3 -m tools.homebrew /path/to/cartridges --clocked --skip-idle --hot-blocks 128
```

The [bridge protocol and measurement method](#validation-and-timing-method) are unchanged. Each run starts from reset. The movement sample covers 84–159. The long sample covers 84–319, including the movement repeat and a late stationary stretch. Each rate divides by the sum of end-to-end bridge intervals, including polling and display reads. Only verified new command completions count as updates. Changes count only adjacent screens that differ, including the comparison to update 83. There were 72 changes in 76 movement updates and 172 in 236 long-run updates. The long-run average overstates sustained movement speed.

### Work and correctness

| Interval | Slots before → after | Scans before → after | Executed IR statements before → after |
|---|---:|---:|---:|
| Reset through 83 | 429,495 → 392,061 | 3,394 → 3,112 | 24,150,527 → 22,957,672 |
| Movement 84–159 | 282,757 → 212,078 | 2,253 → 1,696 | 15,210,712 → 12,321,151 |
| Unseen inputs 160–319 | 314,390 → 252,616 | 2,529 → 2,055 | 16,894,334 → 14,419,302 |

The comparison starts at `e61ea5e`. The original `aec8712` baseline took 2,657 scans for movement and 6,304 for the long sample. Trained blocks cut those by 36.2% and 40.5% respectively. Movement took the same 5,337,024 guest dots throughout. The offline counter charges each executed store, branch, selector and loop entry once, plus the statements in each executed body. This estimates interpreter work. It cannot measure CP12 cycles or predict the cost of individual Logix expressions.

The optimized model agreed with four-dot ROM-AOT at all 320 boundaries on guest time, CPU and device state, memory and raster. The existing 17 screen differences from the earlier PyBoy comparison remain outside this claim. Every live command checked the sequence and input, PC, block and scan counts, display bytes and 432 raster words. The generated L5X reproduced byte-for-byte. Studio 20.01 verified the project and the online export. acd_go reported 8,692 compiled ST instructions and zero dangling references. Its mint report still listed 15 unmeasured and 7 unresolved items.

The two ordinary clocked decoders and the trained build passed all 66 selected Mooneye cases and DMG Acid2 offline. Each homebrew used its own training sample and passed a 600-update replay after warm-up. The table compares total controller scans in the model with idle skipping enabled in both columns.

| Homebrew | Ordinary | Trained |
|---|---:|---:|
| gb-pong | 2,341 | 1,914 |
| DMG-Snake | 18,395 | 10,085 |
| gb-tictactoe | 1,984 | 1,836 |
| gameboy-helicopter | 3,970 | 3,189 |
| GB-BUGS | 6,757 | 5,017 |
| snake-game-gameboy | 4,800 | 4,326 |
| pocket-patrick | 2,249 | 1,923 |

Across these games the total fell from 40,496 to 28,290 scans. A separate 32 KiB replay trained through update 567 matched all 733 boundaries. Using Left at title offset 43 reproduced the original 999,722 slots and 8,008 scans. The trained version used 782,387 slots and 6,519 scans. Both executed 51,606,912 guest dots. The earlier notes incorrectly labeled that input Up.

### Paced emulator with trained blocks

Time, scan and CIP request columns are medians except for the indicated 95th percentile. The last two rows share the longer session.

| L61/B 20.12.79 | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Ordinary, `e61ea5e` | 76 | 28 | 101.67 | 138.02 | 118.20 | 24 | 8.084 | 7.659 |
| Early 256-entry trial | 76 | 23 | 77.83 | 105.83 | 95.24 | 22 | 10.299 | 9.757 |
| Early trial repeat | 76 | 23 | 82.05 | 109.53 | 98.69 | 22 | 10.013 | 9.486 |
| 128 entries | 76 | 22 | 73.81 | 101.18 | 87.80 | 22 | 10.636 | 10.076 |
| 128 entries, repeat | 76 | 22 | 74.42 | 100.63 | 87.92 | 22 | 10.532 | 9.978 |
| 128 entries, long | 236 | 18.5 | 63.55 | 98.50 | 82.24 | 21 | 14.695 | 10.710 |

The 128-entry movement runs took 7.145 and 7.216 seconds over CIP, using 1,697 and 1,698 requests. The emulator used 380,229 of 524,288 user-memory DINTs, up from 265,572 without training. The earlier 256-entry experiment occupied 455,226 DINTs and used a different selection algorithm. The smaller build also permits blocks during sprite search and accounts for conditional branch tails. These measurements cannot isolate the effect of changing the budget alone.

All five emulator sessions finished without controller faults. Mac one-minute load averages at the start and end were 50.22 → 27.51 for the ordinary control, 94.90 → 54.50 and 21.93 → 12.34 for the early trials, and 4.91 → 3.77 and 3.54 → 2.75 for the final runs. Host conditions varied substantially. The old 3.40 updates/s repeat at `aec8712` is historical. Compare deterministic work counts and the dedicated hardware below when judging the speedup.

### Physical L61 with trained blocks

The dedicated 1756-L61/B ran firmware 20.12.79 with a 50% system time slice. The same ACD passed the online comparison before the two runs. The original [untrained hardware test](#dedicated-physical-l61b-201279) used the same profile, replay and buffered CIP bridge.

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Movement | 76 | 22 | 579.57 | 785.33 | 655.74 | 43 | 1.475 | 1.398 |
| Movement repeat | 76 | 22 | 577.46 | 785.40 | 651.49 | 43 | 1.475 | 1.397 |
| Long run | 236 | 18.5 | 489.81 | 767.28 | 563.45 | 38 | 2.008 | 1.463 |

The two movement samples took 51.511 and 51.542 seconds over CIP, with 3,362 and 3,372 requests. The full 236-input interval took 117.542 seconds and 8,381 requests. Host one-minute load averages were 3.65 at the start, 2.99 at reset and 3.24 at the end. The controller used 379,067 of 524,288 user-memory DINTs, leaving 145,221 free. Both sessions completed with zero major or minor faults.

Movement throughput improved about 28% over the earlier 1.15 updates/s on hardware. The controller itself accounted for 45.340 and 45.361 seconds, about 88% of bridge time. With zero transport overhead that work would still cap throughput near 1.68 updates/s. Reaching 10 on this L61 would require at least a sixfold reduction in controller time. The emulator cleared 10 completed updates/s on both movement samples, with one sample just below 10 visible changes/s. The physical target remains open.

A separate offline trial executed complete stack transfers directly in ordinary work RAM and high RAM when no device event could intervene. It matched 320 boundaries but only reduced the movement count from 12,321,151 to 12,072,005 statements (2.0%). It has no measured controller gain and remains outside the build.

## Clocked instruction windows

The [128-entry build recipe](#reproducing-the-comparison) now lets the PLC run a mix of trained blocks and ordinary ROM instructions until it reaches the next observable event. A [window](design.md#clocked-rom-blocks) can cover up to 64 guest dots. It stops before an unsafe stack access, a bank change, an interrupt or a possible timer overflow. Only plain RAM writes can be followed immediately by another instruction. The input schedule, 50% system time slice, 128 dispatch slots per scan, buffer format and Go bridge stayed the same as at `46b369b`.

### Work per replay

Compare `--count-ir` on `c7e1f65` and `46b369b` using the same local cartridge. Reset counts as update zero and both projects trained through update 159. In the table, slots count dispatches in the scheduler and statements count visits to the shared intermediate representation (IR). Elapsed guest time agrees with the four-dot scheduler at all 320 boundaries, along with CPU and device state, memory and raster.

| Updates | Slots before → after | Scans before → after | IR statements before → after |
|---|---:|---:|---:|
| Startup 0–83 | 392,061 → 105,202 | 3,112 → 856 | 22,957,672 → 12,392,764 |
| Movement 84–159 | 212,078 → 107,079 | 1,696 → 871 | 12,321,151 → 9,291,754 |
| Held out 160–319 | 252,616 → 138,112 | 2,055 → 1,158 | 14,419,302 → 11,036,398 |

Movement still consumed 5,337,024 dots. Scans fell 48.6% from the last trained build and 67.2% from 2,657 at `aec8712`. Grouping takes more work per dispatch. Counting executed IR statements gives a 24.6% reduction from the last trained build. An intermediate version that stopped before all stack operations and every timer transition needed 1,251 scans and 11,159,705 statements. The full window kept the scan savings and removed more of the repeated work.

A diagnostic on the same movement segment counted 4,529,435 executed assignments, down from 5,439,968, and 517,461 divisions, down from 655,862. The counts cover the shared scheduler IR. Studio also generates code for display tracking and scan bookkeeping. The acd_go mint report increased from 8,692 to 11,888 static ST instructions. The reference check found zero dangling pointers, and mint retained 15 unmeasured and 7 unresolved items. These counts are not CP12 execution times.

### Validation beyond the training replay

All 66 selected Mooneye tests and DMG Acid2 passed. Seven homebrews ran 600 measured updates each, with their own first 160 updates including warm-up used for training. All seven passed the clocked comparisons, including elapsed dots and rendering state. The [32 KiB replay](#offline-scheduler-comparison) trained through update 567. It matched all 733 boundaries with the same 51,606,912 guest dots and reduced scans from 6,519 to 3,795.

All seven buffered projects also passed the offline acd_go round trip with zero dangling references. Add `--acd /path/to/acd` to the homebrew command to check generated projects. Static ST size varies by cartridge. The homebrew tests do not establish that each project fits or runs on an L61.

| Homebrew | Scans at `46b369b` | Scans with windows | Compiled ST instructions |
|---|---:|---:|---:|
| gb-pong | 1,914 | 1,800 | 9,535 |
| DMG-Snake | 10,085 | 8,899 | 10,225 |
| gb-tictactoe | 1,836 | 1,377 | 10,902 |
| gameboy-helicopter | 3,189 | 2,974 | 10,091 |
| GB-BUGS | 5,017 | 3,349 | 14,330 |
| snake-game-gameboy | 4,326 | 4,206 | 8,295 |
| pocket-patrick | 1,923 | 1,634 | 8,531 |
| **Total** | **28,290** | **24,239** | — |

A separate 64-entry variant passed the acd_go round trip with zero dangling references. It used 9,640 compiled ST instructions, 18.9% fewer than the 128-entry project. Offline movement required 9,395,144 IR statements, 1.1% more. To reproduce that comparison, use `--hot-blocks 64` in the measurement and build commands. The 64-entry version has no measured L61 timing or memory result.

### Paced emulator with instruction windows

The movement runs bracketed a control run of `46b369b` on temporary, paced 1756-L61/B 20.12.79 instances. The last two rows share one session. The [timing method](#validation-and-timing-method) counts every CIP poll and display read. Times, calls and scans are medians except for the marked percentile.

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Windows | 76 | 11 | 63.53 | 87.44 | 82.95 | 21 | 12.361 | 11.711 |
| Previous control | 76 | 22 | 111.19 | 155.99 | 135.55 | 23 | 7.066 | 6.694 |
| Windows repeat | 76 | 11 | 104.57 | 153.57 | 127.36 | 22 | 7.340 | 6.953 |
| Windows long | 236 | 10 | 83.50 | 147.31 | 103.97 | 21 | 10.095 | 7.357 |

The three movement samples used 1,598, 1,828 and 1,758 CIP requests respectively. Mac one-minute load averages changed from 3.57 to 3.63, 3.63 to 4.62 and 4.62 to 6.95. An unrelated build was running during the slower measurements. The emulator used 447,334 of 524,288 user-memory DINTs, up from 380,229. All runs had zero controller faults. The timing spread makes these runs unsuitable for estimating the physical speedup.

### Physical L61 with instruction windows

The 128-entry project ran on the dedicated 1756-L61/B with firmware 20.12.79. Studio 20.01 exported the ACD and the online routines, tags, tables and cartridge matched. A clean rebuild reproduced the tested L5X byte for byte. Both the 160-update and 320-update sessions started from reset. Every completion matched the expected command, input, PC, blocks, scans, display bytes and all 432 raster words.

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Movement | 76 | 11 | 438.42 | 584.99 | 525.10 | 36 | 1.861 | 1.763 |
| Movement repeat | 76 | 11 | 438.99 | 585.91 | 523.24 | 36 | 1.860 | 1.762 |
| Long run | 236 | 10 | 378.12 | 572.66 | 448.64 | 32 | 2.492 | 1.816 |

Startup through update 83 took 59.919 and 57.402 seconds over CIP and is excluded from the table. The movement samples took 40.845 and 40.870 seconds including 2,859 and 2,815 CIP requests. Each contained 72 changed screens. The longer run took 94.698 seconds and 7,292 requests. It includes the repeat, 172 changed screens and a stationary stretch. Mac one-minute load averages were 3.58 at the start, 5.81 at reset and 3.55 at the end. Both sessions reported zero major or minor controller faults.

The physical project used 446,172 of 524,288 user-memory DINTs, up 67,105 from `46b369b`, leaving 78,116 free. Check available memory before selecting a budget for another cartridge. A larger window also makes individual scans more expensive. The scan count alone overstates the improvement in runtime.

Movement throughput increased 26% from 1.475 updates/s. Controller time accounted for 34.611 and 34.600 seconds, about 85% of bridge time. Eliminating transport overhead alone would cap this workload near 2.20 updates/s. The hardware goal of 10 updates/s requires at least a 4.55× reduction in controller time, even before allowing time for CIP.

### Remaining dispatch cost

The acd_go lowering for classic CASE labels uses equality comparisons. A separate diagnostic recorded the position of the selected arm at each CASE. Sorting each set of labels by hits during updates 0–159 would reduce the sum of arm positions on unseen updates 160–319 from 2,408,474 to 1,173,719 on the four-bank sample. The same estimate fell 44–82% on the seven homebrews. This only estimates comparisons under a linear search. The [physical selector experiment](#ladder-branch-experiment) found a 4.318 microsecond difference between the first and last of 16 arms. With that slope, the estimated saving here would be roughly 0.36 seconds across 160 updates. The compiler keeps its existing order pending a measured benefit.

## Packed instruction dispatch and buffered raster reads

The scheduler keeps the opcode selector and duration in their packed bit positions inside each execution window. It restores the final instruction's decode latches once, specializes register-only CB instructions at trained addresses and uses shorter paths for plain RAM writes and high-RAM fetches. The clocked buffered client now shares the raster between the two existing map readers. It checks readiness, faults, ownership and completion with one Multiple Service Packet. Longer updates can wait up to 300 ms before the first poll.

Use the same [128-entry build and replay](#reproducing-the-comparison) on `bf9afd1` and `c7e1f65`. Rebuild the Go bridge for each checkout. Count only new completed guest commands, including the full CIP transfer in the elapsed time. The changes column counts only pictures that differ from the immediately preceding picture. The movement interval contains 72 changes in 76 commands. The longer interval contains 172 changes in 236 commands, including the movement interval. The quieter part of that interval increases throughput.

### Offline comparison

| Updates | Slots before → after | Scans before → after | IR statements before → after |
|---|---:|---:|---:|
| Startup 0–83 | 105,202 → 104,515 | 856 → 852 | 12,392,764 → 11,538,126 |
| Movement 84–159 | 107,079 → 105,504 | 871 → 859 | 9,291,754 → 8,904,525 |
| Held out 160–319 | 138,112 → 136,936 | 1,158 → 1,150 | 11,036,398 → 10,560,909 |
| Separate 32 KiB replay 0–732 | 443,199 → 441,137 | 3,795 → 3,769 | 32,361,034 → 30,781,326 |

The movement interval still took 5,337,024 guest dots. Diagnostic counts for the shared scheduler fell from 517,461 to 352,712 divisions and from 4,529,435 to 4,264,070 assignments. These measure executed model operations. The acd_go compiler separately reported 11,481 static ST instructions. A trial that shortened the final instruction stride at display events saved just 3,827 statements across the 76 movement updates while increasing divisions. It was left out.

Both cartridges matched the four-dot reference for guest time, CPU and device state, memory and raster at every boundary. The synthetic tests cover every CB operand, including stops before memory operands, and all 256 block selectors. All 66 selected Mooneye tests and DMG Acid2 passed. Seven homebrew replays matched at 600 measured boundaries each. All seven buffered homebrew projects passed the acd_go round trip with zero dangling references.

### Paced emulator with packed dispatch

Studio 20.01 opened and exported the generated project. Both runs used a fresh temporary 1756-L61 running firmware 20.12.79. PLC and bridge times are milliseconds, with medians for all columns except p95, rates and input counts.

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Movement | 76 | 11 | 66.58 | 83.10 | 74.85 | 14 | 13.124 | 12.433 |
| Movement repeat | 76 | 11 | 59.91 | 79.84 | 69.89 | 13 | 14.090 | 13.348 |
| Long run | 236 | 10 | 51.19 | 76.58 | 59.31 | 11 | 19.092 | 13.914 |

The samples used 1,105, 1,085 and 2,690 CIP requests in 5.791, 5.394 and 12.361 seconds. The earlier paced repeat at `aec8712` delivered 3.40 movement updates/s. Mac one-minute load averages fell from 38.99 to 23.93 and 23.93 to 16.02 following a separate build. The difference between runs is sensitive to host scheduling. The emulator used 448,968 of 524,288 user-memory DINTs and reported zero major or minor faults. All 480 commands, PCs, block counts, scans, display bytes and raster values matched the model.

### Physical L61 with packed dispatch

The dedicated 1756-L61/B running 20.12.79 used the same generated project as the emulator. A clean rebuild reproduced the L5X byte for byte. The online export matched the expected routines, cartridge, table data and tag layout. Both runs started from reset. Startup through update 83 took 53.868 and 51.804 seconds over CIP and is excluded below.

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Movement | 76 | 11 | 415.22 | 556.76 | 476.78 | 20 | 2.034 | 1.926 |
| Movement repeat | 76 | 11 | 416.82 | 555.85 | 471.50 | 20.5 | 2.054 | 1.946 |
| Long run | 236 | 10 | 360.43 | 543.31 | 409.26 | 18 | 2.836 | 2.067 |

The 76-command samples took 37.374 and 36.993 seconds including transport. Throughput increased 9.3% and 10.5% from `c7e1f65`. CIP request counts fell from 2,859 and 2,815 to 1,552 and 1,595. The long run took 83.222 seconds including 4,007 requests. The 160 commands after the training interval took 46.229 seconds, down from 53.828. Mac one-minute load averages were 22.65, 59.67 and 13.25 before, between and after the runs. The PLC ran the guest and the Mac hosted the client and independent comparison.

All 480 completions matched the model on command, PC, blocks, scans, display and raster. The command, PC and screen hashes also matched the previous build. Both memory checks showed 447,806 of 524,288 user-memory DINTs occupied, up 1,634, with zero major or minor faults.

Controller execution took 32.885 and 32.901 seconds for the movement segment, down from 34.611 and 34.600. With zero transport time this workload would still top out at 2.31 updates/s. Reaching 10 updates/s requires cutting average PLC time from about 433 ms to below 100 ms, allowing additional time for the bridge. The 20 updates/s stretch target leaves less than 50 ms per command.

## Wider instruction windows and VBlank DMA

Compare this revision with `bf9afd1` using the same [128-entry build and replay](#reproducing-the-comparison). The bridge binary was unchanged. The PLC can now group at most 128 guest dots, with earlier stops for timers, display events and bus activity. An explicit ST `EXIT` keeps stack and pending-store checks local to the instructions that need them. The high-RAM path executes complete taken countdown iterations during VBlank and transfers every DMA byte before resuming the ordinary scheduler.

### Offline work and scan size

| Updates | Slots before → after | Scans before → after | IR statements before → after |
|---|---:|---:|---:|
| Startup 0–83 | 104,515 → 85,454 | 852 → 705 | 11,538,126 → 10,977,248 |
| Movement 84–159 | 105,504 → 81,937 | 859 → 685 | 8,904,525 → 7,852,152 |
| Held out 160–319 | 136,936 → 102,667 | 1,150 → 890 | 10,560,909 → 8,977,857 |
| Separate 32 KiB replay 0–732 | 441,137 → 302,801 | 3,769 → 2,947 | 30,781,326 → 24,584,257 |

The 76 movement updates still covered 5,337,024 dots. Raising the limit alone took 8,261,842 statements. A trial grouping DMA only to the end of one instruction needed 8,242,857, a further 0.23% reduction. Grouping complete countdown trips instead took 7,806,039. Early exits and a separate timer guard increased the final statement count slightly but reduced dynamic tag references from 17,331,410 to 16,389,654. Compared with the previous build, executed divisions fell from 352,712 to 283,862 and assignments from 4,264,070 to 3,757,109. The acd_go round trip counted 11,681 static ST instructions, up from 11,481.

The default schedule allows 128 dispatch slots per scan. Across 320 updates the median modeled statements per scan rose from 11,164 to 12,348 and the largest scan rose from 28,126 to 51,132. These counts exclude the bridge and publication code. Check scan times and watchdog headroom before using a new workload. Lower `blocks_per_scan` in the target profile if needed.

Both cartridge replays agreed with the four-dot reference on elapsed guest time, CPU and device state, memory and raster. The synthetic tests cover every register countdown, mutable high RAM, counter wrap, half borrow, exact transfer ends, timer overflow, line boundaries, remapped sources and pending stores before rejected stack operations. Separate randomized comparisons covered 19,040 ROM windows and 7,000 DMA cases across both cartridge sizes. The selected 66 Mooneye cases and DMG Acid2 passed. All seven homebrews matched at 600 measured boundaries each and their buffered projects passed acd_go round trips with zero dangling references.

Add `--scan-ir` to `python -m tools.idle_cost` to include the per-scan counts as a `scan_ir` array and their sum as `ir_statements` on each output line. Concatenate the arrays across updates for the median and peak. The four-dot reference still runs separately and checks each request boundary.

### Paced L61 with wider windows

Studio 20.01 opened and exported the project. A clean build produced an identical L5X. Each run used a temporary paced 1756-L61 on firmware 20.12.79. The movement interval spans updates 84–159. The long run includes that interval and continues through update 319. Each sample counts complete commands, measures bridge time including CIP and counts visible changes against the immediately preceding picture. Scans, PLC time, bridge time and calls are medians except where indicated.

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Movement | 76 | 9 | 47.11 | 64.99 | 56.16 | 11 | 17.036 | 16.140 |
| Movement repeat | 76 | 9 | 45.56 | 64.26 | 53.68 | 11 | 17.542 | 16.619 |
| Long run | 236 | 8 | 39.60 | 62.46 | 47.59 | 9 | 23.077 | 16.819 |

The samples used 948, 915 and 2,398 CIP requests in 4.461, 4.333 and 10.227 seconds. There were 72, 72 and 172 visible changes. Mac one-minute load averages went from 3.99 to 4.08 and 3.88 to 3.22. The movement repeat at `aec8712` delivered 3.40 updates/s. Host scheduling and load vary between measurements. All 480 updates matched on command, PC, blocks, scans, display and raster. Each run used 453,490 of 524,288 user-memory DINTs with zero major and minor faults.

### Physical L61 with wider windows

The lab 1756-L61/B on 20.12.79 ran the same generated project. The exported online project matched the cartridge, tables, layout and routines. Startup through update 83 took 47.735 and 45.465 seconds over CIP and is excluded below.

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Movement | 76 | 9 | 348.23 | 475.44 | 414.44 | 18 | 2.389 | 2.263 |
| Movement repeat | 76 | 9 | 347.71 | 476.42 | 401.09 | 18 | 2.416 | 2.288 |
| Long run | 236 | 8 | 300.34 | 461.10 | 342.11 | 17 | 3.324 | 2.423 |

The movement runs used 1,387 and 1,444 CIP requests in 31.812 and 31.462 seconds. Throughput improved 17.5% and 17.6% over `bf9afd1`. The longer interval used 3,648 requests in 70.999 seconds. It includes some quieter scenes. The 160 held-out commands alone took 39.537 seconds, down from 46.229. Mac one-minute load averages were 31.68, 29.83 and 6.05 before, between and after runs. A separate compiler workload was active.

All 480 updates matched on command, PC, blocks, scans, display and raster. The command, PC and screen hashes also matched the previous build. Both sessions ended with zero major and minor faults and used 452,328 of 524,288 user-memory DINTs. The extra 4,522 DINTs left 71,960 free.

Controller execution consumed 27.608 and 27.636 seconds of the movement samples, compared with 32.885 and 32.901 seconds before. This averages 363–364 ms per command. Even with zero bridge time the current PLC workload would reach only 2.75 updates/s. Sustaining 10 updates/s requires a further reduction of more than 72% in PLC time, plus room for transport. The paced emulator rates do not predict physical throughput.

## Timed reads across LCD transitions

The [128-entry build and replay](#reproducing-the-comparison) use the same training inputs, scan budget and bridge binary as `ec16c12`. The controller can now execute through a [display transition](design.md#clocked-rom-blocks) when no interrupt or frame boundary can intervene. Each load still observes the hardware at its own guest dot.

### Offline comparisons

| Updates | Slots before → after | Scans before → after | IR statements before → after |
|---|---:|---:|---:|
| Startup 0–83 | 85,454 → 61,636 | 705 → 533 | 10,977,248 → 9,654,268 |
| Movement 84–159 | 81,937 → 35,074 | 685 → 314 | 7,852,152 → 5,105,151 |
| Held out 160–319 | 102,667 → 58,035 | 890 → 549 | 8,977,857 → 6,365,895 |
| Separate 32 KiB replay 0–732 | 302,801 → 226,892 | 2,947 → 1,937 | 24,584,257 → 20,764,243 |

All 5,337,024 movement dots ran. Crossing only same-line transitions cost 6,089,961 statements. Allowing quiet line changes reduced that to 5,277,140. A shorter LCD update brought the reduction to 35.0% for movement, 29.1% after training and 15.5% across the separate 32 KiB replay. The median modeled work per scan rose from 12,348 to 15,221.5 statements and peak work rose from 51,132 to 51,516. Use `--scan-ir` to check the distribution on other workloads. The acd_go build counted 14,176 static ST instructions, up from 11,681.

Both replays matched the four-dot reference on elapsed guest time, CPU and device state, memory and raster at every update. Synthetic tests cover VRAM locking at dot 80, drawing at dot 84, the HBlank status delay, OAM visibility, line changes, window Y, sprite search and interrupt guards. Separate randomized comparisons covered 24,000 LCD cases, 19,040 ROM windows and 7,000 DMA cases across both image sizes.

The 66 selected Mooneye cases and DMG Acid2 passed. Each of the seven homebrew replays matched for 600 boundaries. Across all seven, trained scans fell from 20,860 to 17,935. Five used fewer scans and two were unchanged. All seven generated projects passed acd_go round trips with no dangling references.

A separate profiling experiment allowed candidates across the same quiet LCD and timer transitions during training. That improved startup to 7,983,575 statements but raised movement work to 5,114,504 and held-out work to 6,408,852. The compiler retains the conservative training rule.

### Paced L61 with timed LCD reads

Studio 20.01 opened and exported the generated project. A clean build reproduced the L5X byte for byte. The two runs used separate temporary paced 1756-L61 instances on firmware 20.12.79. Both replayed movement inputs 84–159. The long run includes those inputs and continues through update 319. Rates include the complete CIP exchange for each completed command. Changes count only pictures that differ from the immediately preceding picture. Scans, PLC time, bridge time and requests are medians unless indicated.

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Movement | 76 | 4 | 28.81 | 39.50 | 37.73 | 7 | 26.071 | 24.698 |
| Movement repeat | 76 | 4 | 28.54 | 39.87 | 36.68 | 7 | 26.333 | 24.948 |
| Long run | 236 | 4 | 24.36 | 38.91 | 32.08 | 7 | 32.896 | 23.975 |

The samples used 646, 650 and 1,907 CIP requests in 2.915, 2.886 and 7.174 seconds. There were 72, 72 and 172 visible changes. Total controller time was 2.269, 2.264 and 5.242 seconds. The movement repeat at `aec8712` ran at 3.40 updates/s and the repeat at `ec16c12` ran at 17.542. Mac one-minute load averages were 3.35, 2.90 and 2.44 before, between and after runs.

All 480 commands matched the model on command, PC, blocks, scans, display and raster. Both memory checks showed 512,528 of 524,288 user-memory DINTs occupied with zero major and minor faults. The repeated logic for timed loads increases code size. Reusing a scratch tag for the display dot at each variable read increased static ST instructions to 14,383 and movement statements to 5,107,240. The tested build keeps the expressions inline.

### Physical L61 with timed LCD reads

The dedicated 1756-L61/B on 20.12.79 ran the same project. The online export matched the expected cartridge, tables, layout and routines. Startup through update 83 took 41.862 and 39.987 seconds over CIP and is excluded below.

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Movement | 76 | 4 | 224.50 | 304.05 | 272.03 | 14 | 3.667 | 3.474 |
| Movement repeat | 76 | 4 | 225.15 | 304.71 | 268.73 | 14 | 3.644 | 3.452 |
| Long run | 236 | 4 | 190.26 | 300.11 | 225.69 | 13 | 4.720 | 3.440 |

Movement took 20.728 and 20.859 seconds, including 1,166 and 1,181 CIP requests. Throughput improved 53.5% and 50.8% over `ec16c12`. The longer run took 50.000 seconds and 3,109 requests. The 160 commands outside training took 29.141 seconds, down from 39.537. Mac one-minute load averages were 3.97, 3.60 and 3.14 before, between and after runs.

All 480 completions matched the model on command, PC, blocks, scans, display and raster. Command, PC and screen hashes also matched the previous build. The hardware used 511,366 of 524,288 user-memory DINTs, up 59,038. Both checks reported zero major or minor faults. Only 12,922 DINTs remained free. Check project size on the target before increasing the block count or training on a different cartridge. The mix of loads affects compiled size even at the same budget.

The controller spent 17.485 and 17.493 seconds on movement, down from 27.608 and 27.636 seconds. This averages 230 ms per command, a ceiling of 4.35 updates/s with zero transport delay. The rest of the end-to-end time averaged 43–44 ms per command. Reaching 10 updates/s requires cutting PLC time by more than 56% even with free transport. At the measured overhead the remaining PLC budget would be about 56–57 ms. For 20 updates/s the entire command must finish within 50 ms.

## Shared clocked instruction dispatch

This comparison uses `28bbfc9` as the control, with the same [128-entry build, input sequence and measurement intervals](#reproducing-the-comparison). The [dispatcher](design.md#clocked-rom-blocks) combines ordinary and trained entries in two CASE levels. It shares decoding by instruction length and factors out a common timed read. The PLC indexes the appropriate ROM bank directly and compares proposed end times with a fixed deadline.

### Dispatch work

| Updates | Guest dots | Slots | Scans | IR statements before → after |
|---|---:|---:|---:|---:|
| Startup 0–83 | 6,009,280 | 61,636 | 533 | 9,654,268 → 8,026,671 |
| Movement 84–159 | 5,337,024 | 35,074 | 314 | 5,105,151 → 4,299,418 |
| Held out 160–319 | 11,235,840 | 58,035 | 549 | 6,365,895 → 5,518,348 |
| Separate 32 KiB replay 0–732 | 51,606,912 | 226,892 | 1,937 | 20,764,243 → 18,767,349 |

Both builds used the same dots, slots and scans. The movement interval executed 15.8% fewer statements and the held-out interval executed 13.3% fewer. The separate 32 KiB replay used 9.6% fewer. Across 320 updates the median modeled work per scan fell from 15,221.5 to 13,121 statements and the peak from 51,516 to 39,740. The acd_go round trip counted 12,720 static ST instructions, down from 14,176.

Of 118,674 dispatches during movement, 79,739 executed single untrained instructions. Sharing the HL read alone still left a separate path for trained blocks. Combining both paths removed the temporary selector assignment. A separate diagnostic counted 8,651,022 dynamic tag references and 2,289,986 assignments, down from 10,104,161 and 2,744,722. Divisions stayed at 165,721. The IR counter treats each CASE as a single operation regardless of the number of arms. Actual controller measurements include the cost of selecting an arm.

An intermediate build tested 128, 160, 192 and 256 trained entries. Movement work fell from 4,351,124 to 4,309,851, 4,260,831 and 4,176,673 statements respectively. Doubling the budget saved 4.0% in that experiment. The measured builds keep 128 entries to compare with the control and conserve memory.

Both cartridge replays matched the four-dot reference for elapsed guest time, CPU and device state, memory and raster. A synthetic test exercises all 238 ordinary slots in both ROM layouts. Separate randomized comparisons covered 19,040 ROM windows, 24,000 LCD cases and 7,000 DMA cases. The selected 66 Mooneye tests and DMG Acid2 passed. The seven homebrew replays matched at 600 boundaries each and produced the same scan counts as the control. Their buffered projects all passed acd_go round trips with zero dangling references.

### Paced L61 with shared dispatch

Studio 20.01 opened and exported the project. A clean build produced an identical L5X. Each run started a fresh temporary paced 1756-L61 on 20.12.79. The movement interval covers updates 84–159. The longer interval includes movement and ends at update 319. Scans, PLC time, bridge time and calls are medians unless indicated. Rates include transport and count each completed command once. Visible changes compare each picture with the preceding one.

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Movement | 76 | 4 | 28.53 | 38.19 | 37.28 | 7 | 26.522 | 25.126 |
| Movement repeat | 76 | 4 | 27.33 | 36.84 | 35.13 | 7 | 27.665 | 26.209 |
| Long run | 236 | 4 | 22.61 | 36.39 | 30.47 | 7 | 34.225 | 24.944 |

The samples used 640, 625 and 1,864 CIP requests in 2.866, 2.747 and 6.896 seconds. The PLC portion took 2.194, 2.101 and 4.919 seconds. There were 72, 72 and 172 visible changes. The repeat at `aec8712` reached 3.40 updates/s and the repeat at `28bbfc9` reached 26.333. Mac one-minute load averages went from 4.37 to 4.59 and 4.19 to 3.95.

All 480 completions matched the model on command, PC, blocks, scans, display and raster. Command, PC, blocks, scans and screen hashes also matched the control. Both sessions ended with zero major and minor faults and 482,980 of 524,288 user-memory DINTs used, down 29,548.

### Physical L61 with shared dispatch

The dedicated 1756-L61/B on 20.12.79 ran the same project. The online export matched the expected cartridge, tables, layout and routines. Startup through update 83 took 41.951 and 40.618 seconds over CIP, slightly longer than the control’s 41.862 and 39.987 seconds. The gameplay measurements below exclude startup.

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Movement | 76 | 4 | 207.62 | 282.43 | 258.42 | 14 | 3.834 | 3.632 |
| Movement repeat | 76 | 4 | 207.16 | 281.69 | 253.18 | 14 | 3.887 | 3.682 |
| Long run | 236 | 4 | 175.56 | 278.11 | 212.75 | 12 | 4.995 | 3.640 |

Movement took 19.823 and 19.552 seconds including 1,145 and 1,135 CIP requests. Throughput increased 4.6% and 6.7% over `28bbfc9`. The longer interval includes quieter scenes and took 47.248 seconds with 3,012 requests, a throughput increase of 5.8%. The 160 commands outside training took 27.696 seconds, down from 29.141. Mac one-minute load averages were 2.65, 3.51 and 2.28 before, between and after runs.

All 480 completions matched on command, PC, blocks, scans, display and raster. Both runs reported zero major and minor faults. The hardware used 481,818 of 524,288 user-memory DINTs, leaving 42,470 free compared with 12,922 before.

Movement used 16.177 seconds of PLC time in both runs, down from 17.485 and 17.493. This is about 213 ms per command, a ceiling of 4.70 updates/s with free transport. The remaining time averaged 48 and 44 ms per command. With that overhead, sustaining 10 updates/s would require 52–56 ms of PLC time per command. The 20 updates/s target allows 50 ms for the complete exchange.

## Timer periods and polling loops

This comparison uses `b2c5042` as the control and the same [128-entry build and replay](#reproducing-the-comparison). The PLC can now execute through a full timer period, up to 256 guest dots, with earlier stops for overflow and [display events](design.md#clocked-rom-blocks). DMA countdowns observe the same limits. The bridge binary is unchanged.

### Offline work and alternatives

| Updates | Slots before → after | Scans before → after | IR statements before → after |
|---|---:|---:|---:|
| Startup 0–83 | 61,636 → 57,493 | 533 → 484 | 8,026,671 → 7,922,774 |
| Movement 84–159 | 35,074 → 27,172 | 314 → 241 | 4,299,418 → 3,919,281 |
| Held out 160–319 | 58,035 → 50,190 | 549 → 498 | 5,518,348 → 5,151,844 |
| Separate 32 KiB replay 0–732 | 226,892 → 206,626 | 1,937 → 1,886 | 18,767,349 → 17,649,878 |

All 5,337,024 guest dots ran during movement. Modeled work fell 8.8% during movement, 6.6% after training and 5.95% on the 32 KiB replay. The acd_go round trip counted 12,752 static ST instructions, up from 12,720.

A separate movement diagnostic counted 7,798,088 dynamic tag references, 2,107,168 assignments and 134,793 divisions, down from 8,651,022, 2,289,986 and 165,721. The number of ROM dispatches barely changed, from 118,674 to 118,718. The dynamic statement count for scheduling and loop control fell from 2,877,249 to 2,495,675. The code inside the instruction handlers stayed close to 1.45 million statements. This diagnostic includes the generated dispatch code and uses a different counting method from the IR table above.

Three experiments informed the design.

* Grouping trained entries by opcode sequence let one block handle different immediate operands. Dispatches fell from 118,674 to 104,283, but the extra operand handling raised movement work to 4,311,710 statements. Preserving 48 specialized entries and grouping the remaining 80 saved only 1.8% against the control. The compiler keeps its existing selection method.
* Extending every window to 256 dots increased the largest modeled startup scan to 72,015 statements. Keeping the 128-dot limit during LCD-off work controlled that peak. Across the final 320 updates the median went from 13,121 to 13,083 and the largest scan from 39,740 to 40,252. The movement peak rose from 23,653 to 30,458. Check scan times and watchdog headroom for each new workload.
* The first timer-period build passed the state checks but repeatedly missed the late HBlank interval where the high-RAM poll can cross a whole row. The separate 32 KiB replay grew to 57,648,211 statements. The final scheduler gives the poll a chance to land in that interval. A new synthetic test checks both the 140-dot entry and the following 476-dot group against the reference.

Both cartridge replays matched the four-dot reference for elapsed time, CPU and device state, memory and raster. Synthetic tests cover all timer periods, an interval containing two edges with identical initial and final clock levels, a load on each side of a divider wrap, overflow, LCD restart limits, sprite search, high-RAM polls and VBlank DMA. Separate randomized comparisons covered 19,040 ROM windows, 24,000 LCD cases and 7,000 DMA cases. All 66 selected Mooneye tests and DMG Acid2 passed. All seven homebrews matched at 600 boundaries each. Total trained scans fell from 17,935 to 17,877, with five games unchanged. All seven generated projects passed acd_go round trips without dangling references.

### Paced L61 with timer periods

Studio 20.01 opened and exported the generated project. A clean build reproduced the L5X byte for byte. Each run used a fresh temporary paced 1756-L61 on 20.12.79. Movement covers commands 84–159. The longer interval includes movement and continues through command 319. Rates include transport and count each completed command once. Changes count only pictures differing from the immediately preceding picture. Scans, PLC time, bridge time and calls are medians except where indicated.

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Movement | 76 | 3 | 26.66 | 35.51 | 35.03 | 7 | 27.992 | 26.519 |
| Movement repeat | 76 | 3 | 29.21 | 38.31 | 38.30 | 8 | 25.716 | 24.362 |
| Long run | 236 | 3 | 24.39 | 37.30 | 33.71 | 7 | 32.057 | 23.363 |

The samples used 634, 650 and 1,909 CIP requests in 2.715, 2.955 and 7.362 seconds. The PLC portion took 2.045, 2.232 and 5.211 seconds. There were 72, 72 and 172 visible changes. The movement repeat at `aec8712` measured 3.40 updates/s. Relative to the previous 26.522 and 27.665, one movement run improved and the other slowed. Mac one-minute load averages went from 5.39 to 4.93 and 4.93 to 8.20.

A back-to-back comparison then replayed 320 inputs on each build. Load went from 5.59 to 5.67 on the control and 5.67 to 4.97 on the revised build.

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Control movement | 76 | 4 | 27.14 | 37.50 | 35.79 | 7 | 27.157 | 25.727 |
| Revised movement | 76 | 3 | 25.06 | 34.25 | 33.80 | 7 | 28.969 | 27.445 |
| Control long run | 236 | 4 | 22.67 | 36.16 | 30.21 | 7 | 33.937 | 24.734 |
| Revised long run | 236 | 3 | 21.09 | 33.10 | 29.44 | 7 | 35.348 | 25.762 |

In this pair movement improved 6.7% and the longer replay improved 4.2%. The four samples used 640, 629, 1,878 and 1,861 requests in 2.799, 2.623, 6.954 and 6.676 seconds. The controller portions took 2.118, 1.958, 4.961 and 4.631 seconds. Host load varied across measurements, so use the separate hardware results for the physical controller.

All four emulator runs matched their models on command, PC, blocks, scans, display and raster. Command, PC and screen hashes agreed across builds. The revised build used 485,567 of 524,288 user-memory DINTs, up 2,587. All runs reported zero major and minor faults.

### Physical L61 with timer periods

The dedicated 1756-L61/B on 20.12.79 ran the same build. The online export matched the expected project, layout, cartridge, tables and routines. Startup through command 83 took 43.338 and 40.985 seconds over CIP. The gameplay intervals below exclude startup.

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Movement | 76 | 3 | 187.57 | 257.12 | 235.89 | 13 | 4.099 | 3.884 |
| Movement repeat | 76 | 3 | 188.82 | 256.22 | 244.81 | 12 | 4.016 | 3.804 |
| Long run | 236 | 3 | 159.28 | 254.32 | 206.20 | 11 | 4.978 | 3.628 |

Movement took 18.540 and 18.925 seconds including 1,051 and 1,042 CIP requests. Relative to `b2c5042`, throughput increased 6.9% and 3.3%. Median scans per update fell from four to three. Startup took 1.387 and 0.367 seconds longer. Mac one-minute load averages were 3.94, 3.72 and 3.72 before, between and after runs.

The longer run took 47.412 seconds and 2,746 requests compared with 47.248 seconds and 3,012 requests for the control. Throughput fell 0.35%. The 160 commands outside training took 28.487 seconds, up from 27.696, even though their controller time fell from 20.984 to 19.537 seconds. Time outside the controller rose from 41.9 to 55.9 ms per command in that interval. The measurements include polling, transport and bridge overhead together and cannot isolate the cause.

All 480 completions matched the model on command, PC, blocks, scans, display and raster. The command, PC and screen hashes also matched the control. Both runs reported zero major and minor faults. The physical controller used 484,405 of 524,288 user-memory DINTs, up 2,587 with 39,883 free.

The controller spent 14.674 and 14.657 seconds on movement, down from 16.177 in each control run. The longer interval used 34.194 seconds of PLC time, down from 37.161. At 193.0 ms of PLC time per movement command, even zero transport overhead would cap throughput at 5.18 updates/s. The rest of the exchange averaged 50.9 and 56.2 ms. At that overhead, 10 updates/s would leave about 46 ms for PLC work. The stretch target of 20 updates/s allows only 50 ms for the entire exchange.

One possible transport improvement is to group adjacent scanlines with the same LCD, scroll and palette values. A group can also represent a hidden window or a window with fixed X and consecutive row numbers. In an offline check, each of the 320 rasters needed at most three groups. The 733-update replay and all seven homebrews needed at most two each. The bridge still reads all 432 raster words. Any compact format would need to preserve the command checks and handle scenes with more changes.

## Compact clocked raster transfer

This experiment uses the [same project options and replay](#reproducing-the-comparison) as `a8a987b`. Build the Go bridge from this revision with `(cd live && go build -o ../build/live .)`. Run it with `--clocked --buffered` through the Python live command. The bridge recognizes both versions of the buffered project. The CPU, timer, display and instruction dispatch code are unchanged.

The [new protocol](design.md#clocked-raster-transfer) reads up to eight groups of scanlines, WY and WX in the same Multiple Service Packet as the four guard tags. When the page fits, the bridge avoids four full raster reads. This guard also covers any preceding map and tile transfers. More complex scenes still have a complete raster available, with a second guard after those reads. The controller spends additional time grouping scanlines before it records the completion time.

### Packing and compatibility checks

A separate offline comparison ran the compiler’s packing code on 320 four-bank updates, 733 updates from a 32 KiB replay and 603 samples from each of the seven homebrew inputs. The Go decoder reproduced all 432 words in every case. The 64 KiB replay used one band on 105 updates, two on 203 and three on 12. No other cartridge needed more than two. A further 10,000 synthetic rasters varied the split points, scroll, palettes, window visibility, X and starting window row. All 8,000 cases with one to eight bands expanded exactly. All 2,000 cases with nine or ten bands requested a full transfer. Bridge tests include malformed ranges, invalid register values, missing or changed guard fields, a full transfer and a change of owner during fallback.

The 320-update and 733-update replays matched the four-dot reference on elapsed guest time, CPU and device state, memory and raster. The per-scan IR counts and guest timing matched the control exactly. The 66 selected Mooneye tests and DMG Acid2 passed. Each homebrew matched the four-dot model at 600 boundaries and passed an acd_go round trip with zero dangling references.

The acd_go round trip counted 12,783 static ST instructions, up 31, with zero dangling references. Studio 20.01 opened and exported the project. A second build produced a byte-identical L5X.

### Paced L61 with compact raster transfer

The [measurement method](#validation-and-timing-method) counts each completed command once. A fresh paced 1756-L61 on 20.12.79 ran each replay. The movement interval covers updates 84–159 with 72 changes. The long interval covers updates 84–319 with 172 changes. Scans, timings and calls are medians unless marked otherwise.

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Movement | 76 | 3 | 35.27 | 48.45 | 39.08 | 5 | 25.048 | 23.730 |
| Movement repeat | 76 | 3 | 32.61 | 55.84 | 35.94 | 4 | 25.426 | 24.088 |
| Long run | 236 | 3 | 24.92 | 47.45 | 29.30 | 3 | 34.649 | 25.253 |

The samples used 384, 377 and 998 requests in 3.034, 2.989 and 6.811 seconds. The PLC portions took 2.699, 2.606 and 5.871 seconds. Mac one-minute load averages went from 5.95 to 6.87 and 6.87 to 6.72. The original repeat at `aec8712` measured 3.40 updates/s.

A second comparison ran the same bridge against the previous and revised projects in succession, with 320 commands each.

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Previous movement | 76 | 3 | 27.85 | 39.74 | 37.83 | 7 | 24.858 | 23.550 |
| Revised movement | 76 | 3 | 33.77 | 51.82 | 38.58 | 4 | 24.292 | 23.014 |
| Previous long run | 236 | 3 | 22.22 | 36.15 | 32.07 | 7 | 31.872 | 23.228 |
| Revised long run | 236 | 3 | 26.90 | 67.45 | 30.91 | 4 | 27.060 | 19.722 |

The four samples used 653, 362, 1,898 and 1,069 requests in 3.057, 3.129, 7.405 and 8.721 seconds. PLC times were 2.177, 2.731, 5.104 and 7.167 seconds. The long run used 43.7% fewer requests, but its overall throughput fell 15.1%. The one-minute load average rose from 5.74 to 6.32 during the control and from 6.32 to 9.69 during the revised run. Offline validation ran concurrently. These runs show fewer requests and variable end-to-end performance.

All four emulator runs matched the model on command, PC, blocks, scans, display and raster. All reported zero major and minor faults. The revised build occupied 486,457 of 524,288 user-memory DINTs, up 890.

### Physical L61 with compact raster transfer

The dedicated 1756-L61/B on 20.12.79 ran the same project. Its online export matched the project, tables, cartridge and routines. Startup through update 83 took 40.301 and 38.152 seconds over CIP. Both intervals below exclude startup. Mac one-minute load averages were 3.85, 3.87 and 5.07 before, between and after the runs.

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Movement | 76 | 3 | 190.47 | 258.81 | 218.83 | 9 | 4.448 | 4.214 |
| Movement repeat | 76 | 3 | 190.69 | 258.90 | 220.80 | 9.5 | 4.460 | 4.225 |
| Long run | 236 | 3 | 160.62 | 255.03 | 184.67 | 8 | 5.758 | 4.196 |

Compared with the [previous physical runs](#physical-l61-with-timer-periods), movement throughput rose 8.5% and 11.1%. The 76 commands took 17.085 and 17.041 seconds, including 761 and 777 requests. The controller used 14.816 and 14.817 seconds, about 1.9 and 2.1 ms more per update than before. Mean time outside the controller fell from 50.9 and 56.2 ms to 29.9 and 29.3 ms.

Long-run throughput improved 15.7%. The 236 updates took 40.987 seconds including 34.653 seconds on the PLC. Requests fell from 2,746 to 1,952, down 28.9%. The last 160 commands, outside training, took 23.946 seconds, down from 28.487. These are successive runs under different host loads. Poll counts and time outside the PLC also depend on network conditions.

All 480 completions agreed with the model on command, PC, blocks, scans, display and raster. Screen hashes also matched the previous build. Both hardware runs had zero major and minor faults. User memory rose by 890 DINTs to 485,295 of 524,288, leaving 38,993 free.

At 195 ms of controller time per movement update, eliminating all transport overhead would only raise the ceiling to 5.13 updates/s. With 29.6 ms of overhead, a stable 10 updates/s would require about 70.4 ms on the PLC. The 20 updates/s stretch target would leave about 20.4 ms on the PLC.

## Counted loops and stack transfers

The [same 128-entry build and replay](#reproducing-the-comparison) now use a single elapsed-time accumulator for dispatch. The compiler recognizes [register loops](design.md#clocked-rom-blocks) from their instructions and branch targets, including in switchable banks. It also combines consecutive steps of the same register pair, updates the stack pointer once per guarded pair and embeds the plan for single-byte instructions. The bridge binary and input sequences match `119900f`.

### Offline comparison with 119900f

Run the [offline replay](#reproducing-the-comparison) with `--scan-ir` on both revisions. Each update used the same guest dots, scheduler slots and scans. The 64 KiB movement interval covered 5,337,024 guest dots in 27,172 slots and 241 scans.

| Replay | Previous IR statements | Revised IR statements | Reduction |
|---|---:|---:|---:|
| 64 KiB startup 0–83 | 7,922,774 | 7,522,962 | 5.05% |
| 64 KiB movement 84–159 | 3,919,281 | 3,609,702 | 7.90% |
| 64 KiB held out 160–319 | 5,151,844 | 4,856,250 | 5.74% |
| 64 KiB long run 84–319 | 9,071,125 | 8,465,952 | 6.67% |
| 32 KiB full replay 0–732 | 17,649,878 | 16,918,291 | 4.14% |
| 32 KiB gameplay 560–719 | 4,818,645 | 4,574,868 | 5.06% |

Changing the elapsed-time calculation alone brought movement to 3,787,825 statements. Adding counted loops and register-pair folding brought it to 3,647,818. The stack and plan changes gave the final result. Specializing high-page loads further would have saved only another 5,076 statements (0.14%), so that experiment was dropped. Across the 320 updates the median per scan fell from 13,083 to 12,569 statements and the peak from 40,252 to 37,820.

A separate diagnostic on the movement interval counted 112,561 ROM dispatches, down from 118,718. Tag references fell from 7,798,088 to 7,187,163, assignments from 2,107,168 to 1,872,661 and divisions from 134,793 to 130,348. These are dynamic model counts. The acd_go mint report counted 12,687 static ST instructions and 15,535 ST operand cross-references, down from 12,783 and 15,585. Neither count measures CP12 cycles. The round trip found zero dangling references. Studio 20.01 opened and exported the project and a second build produced a byte-identical L5X.

The 320- and 733-update replays matched the four-dot reference on CPU and device state, elapsed time, memory and raster. Separate randomized comparisons covered 12,800 counted loops, 19,040 instruction windows, 24,000 LCD cases and 7,000 DMA cases across banked and unbanked inputs. The 66 selected Mooneye tests and DMG Acid2 passed. Seven homebrews each matched 600 boundaries and passed an acd_go round trip with zero dangling references.

### Paced L61 with counted loops

The [same paced emulator and bridge protocol](#validation-and-timing-method) ran 160 and 320 commands from separate fresh restores. Each interval excludes startup. The two movement samples cover updates 84–159. The long sample includes the second movement sample and the later, partially stationary sequence through update 319.

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Movement | 76 | 3 | 25.40 | 34.94 | 27.99 | 3 | 34.583 | 32.763 |
| Movement repeat | 76 | 3 | 24.67 | 34.55 | 27.75 | 3 | 35.099 | 33.252 |
| Long run | 236 | 3 | 20.84 | 32.98 | 23.92 | 3 | 44.320 | 32.301 |

The three intervals took 2.198, 2.165 and 5.325 seconds, including 1.963, 1.929 and 4.611 seconds on the controller. They used 296, 298 and 863 CIP calls. Adjacent screens changed 72, 72 and 172 times. All 480 commands matched the model on PC, blocks, scans, display and raster. Command numbers, screen hashes and display transfer decisions also agreed with `119900f`. The emulator used 484,619 of 524,288 user-memory DINTs, down 1,838, with zero major or minor faults.

The baseline repeat at `aec8712` measured 3.40 updates/s. The previous repeat at `119900f` measured 25.43 updates/s. Mac one-minute load averages went from 5.90 to 5.13 and from 5.13 to 5.08 this time. Host scheduling varies between runs, so the difference cannot be attributed entirely to the code change.

### Physical L61 with counted loops

Studio’s online export from a dedicated 1756-L61/B on 20.12.79 matched the cartridge, tables, layout and routines. Only `ExecuteBlock` changed from the project tested at `119900f`. A separate startup check matched all 84 commands through the first playable screen. The bridge then attached to the running game and reset it before each timed replay. Startup took 37.397 and 37.671 seconds excluding attachment. The first control run included a fresh attachment, so compare the movement intervals below. Mac one-minute load averages were 3.59, 3.88 and 3.77 before, between and after the runs.

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Movement | 76 | 3 | 187.84 | 256.38 | 206.37 | 9 | 4.697 | 4.450 |
| Movement repeat | 76 | 3 | 188.13 | 256.39 | 208.05 | 9 | 4.632 | 4.389 |
| Long run | 236 | 3 | 158.88 | 252.54 | 176.67 | 8 | 5.925 | 4.318 |

Movement took 16.180 and 16.406 seconds, including 742 and 767 CIP calls. The PLC used 14.627 and 14.632 seconds. Each of the 152 movement updates took less PLC time than its [previous counterpart](#physical-l61-with-compact-raster-transfer). The total controller savings were only 1.27% and 1.25% despite the 7.90% reduction in modeled statements. Throughput rose 5.6% and 3.9%. Most of that gain came from lower mean time outside the controller, down from 29.9 and 29.3 ms to 20.4 and 23.3 ms. Host and network conditions can affect this portion.

The longer sample took 39.829 seconds, including 34.357 seconds on the PLC and 1,989 CIP calls. It improved throughput by 2.9% despite 37 additional requests. The 160 updates outside training took 23.422 seconds, down from 23.946. Only 172 of the 236 long-run updates changed the screen, compared with 72 of 76 in each movement interval.

All 480 completions matched the model on command, PC, blocks, scans, display bytes and raster. Screen hashes and full-transfer decisions matched the previous build. The only difference in the bridge’s changed-byte count was on the first reset, which replaced a running game’s display instead of starting from an empty cache. That reset was outside the measured intervals. Both runs reported zero major and minor faults. The project used 483,457 of 524,288 user-memory DINTs, down 1,838 with 40,831 free.

Mean PLC time of 192.5 ms limits movement to 5.19 updates/s even with instant transport. At the observed mean overhead of 21.9 ms, 10 updates/s requires about 78.1 ms of PLC time, a further 59% reduction. The 20 updates/s stretch target leaves 28.1 ms for the controller.

## Profiled CASE order

This experiment keeps the 128 trained entries and [replay inputs](#reproducing-the-comparison) from `e6bcf13`. Only the order of the two nested `GbCode` CASE statements’ branches changed. The compiler sorts rows by their combined training visits and each row’s labels by their individual counts. A comparison that sorted both builds’ CASE labels numerically recovered identical L5X data and statements. A clean rebuild reproduced the tested L5X byte for byte.

A diagnostic counted how many labels a linear search would visit, including the matching label at each level. It counted 1,415,744 instead of 1,657,299 during movement (14.6% fewer) and 1,536,982 instead of 1,905,832 on the held-out inputs (19.4% fewer). On the separate 32 KiB replay, updates 560–719 needed 1,640,977 instead of 1,868,928 (12.2% fewer). These estimates describe the order of the generated statements. They do not measure CP12 cycles. The acd_go report still counted 12,687 ST instructions with zero dangling references.

The runs below use [the same measurement method](#validation-and-timing-method). Movement covers commands at indices 84–159. The longer interval spans indices 84–319, including the movement repeat. Only completed commands count. Changes count adjacent screens that differ, including comparison with index 83. Timing and call columns show medians unless labeled p95.

### Paced L61 with profiled CASE order

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Movement | 76 | 3 | 24.12 | 33.01 | 27.10 | 3 | 35.462 | 33.596 |
| Movement repeat | 76 | 3 | 24.59 | 33.48 | 27.66 | 3 | 34.976 | 33.135 |
| Long run | 236 | 3 | 20.87 | 32.95 | 23.90 | 3 | 43.995 | 32.064 |

The three intervals used 286, 287 and 851 CIP requests over 2.143, 2.173 and 5.364 seconds, including 1.895, 1.921 and 4.602 seconds of controller time. There were 72, 72 and 172 screen changes. Both fresh emulators matched all commands, PC values, blocks, scans, display bytes and raster records. Both reported zero major or minor faults and used 484,513 of 524,288 user-memory DINTs. Mac one-minute load averages went from 5.55 to 4.75 and from 4.75 to 4.20.

The original movement repeat at `aec8712` measured 3.40 updates/s. Against the [immediately preceding emulator runs](#paced-l61-with-counted-loops), the first movement run was faster and the repeat and longer replay were slightly slower. There is no clear emulator speedup from reordering alone.

### Physical L61 with profiled CASE order

Studio 20.01 verified the project online on a 1756-L61/B running 20.12.79. The first replay started on the freshly loaded project and the second started with a reset. Startup through update 83 took 34.850 and 32.892 seconds over the bridge. The first includes attachment. The PLC portion fell from 32.024 and 32.053 seconds to 27.199 and 27.194. The Mac one-minute load averages before, between and after the runs were 3.07, 3.98 and 3.14.

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Movement | 76 | 3 | 178.85 | 244.09 | 206.45 | 9 | 4.734 | 4.485 |
| Movement repeat | 76 | 3 | 179.63 | 244.58 | 207.77 | 9 | 4.713 | 4.465 |
| Long run | 236 | 3 | 152.71 | 240.58 | 175.60 | 8 | 6.071 | 4.424 |

All 152 movement updates and 160 held-out updates used less PLC time than their [previous counterparts](#physical-l61-with-counted-loops). The movement intervals used 14.023 and 14.037 seconds on the controller, about 4.1% less. They took 16.053 and 16.127 seconds overall, including 772 and 775 CIP calls. Mean time outside the PLC increased from 20.4 and 23.3 ms to 26.7 and 27.5 ms per update. End-to-end rates improved by 0.8% and 1.7%.

The long run took 38.876 seconds overall, with 32.961 seconds on the PLC and 1,960 calls. Throughput improved by 2.5%. The 160 commands beyond training took 22.749 seconds, down from 23.422. As before, 72 of the 76 movement updates changed the screen, compared with 172 of 236 across the longer interval. The stationary portion makes the long run a poor estimate of sustained movement speed.

All 480 commands matched the model on PC, blocks, scans, display bytes and raster. The first command after a fresh download replaced four bytes in the bridge cache. The prior test started with a reset from an existing game and replaced 1,166. Both produced the same screen. All subsequent changed-byte counts matched. Both runs reported zero major and minor faults. The controller used 483,351 of 524,288 user-memory DINTs, down 106 with 40,937 free.

The two movement runs averaged 184.6 ms on the PLC and 27.1 ms outside it. Even instant transport would limit throughput to 5.42 updates/s. At this overhead, the 10 and 20 updates/s targets leave 72.9 and 22.9 ms respectively for controller work.

## High-page reads and guarded RAM writes

The Game Boy’s LDH instructions always access the last 256 bytes of memory. Once a read has selected an I/O register, the PLC can skip checks for ROM banks, video RAM and sprite memory. An LDH write always has a nonzero address. The PLC can also skip display tracking for stack and ordinary stores once it has checked that the destination is work RAM or high RAM. Writes to video memory still go through the full bus.

The comparison uses the [same replay](#reproducing-the-comparison) and 128 trained blocks as the [profiled CASE build](#profiled-case-order). A clean rebuild reproduced the L5X byte for byte. Only the ExecuteBlock routine changed. The acd_go compiler counted 12,556 ST instructions, down from 12,687, with zero dangling references. Studio 20.01 opened and exported the ACD unchanged.

An exhaustive test compared both LDH addressing modes with the general bus for reads and writes at all 256 offsets. Another 19,040 randomized windows matched the four-dot reference across 32 KiB and 64 KiB cartridges. The 320-update and 733-update cartridge replays preserved CPU and device state, elapsed guest time, display bytes and raster. The 64 KiB movement interval executed 3,599,814 model statements, down 0.27%. The 32 KiB comparison over updates 560–719 fell 0.15%. These counts exclude the display tracking code that the Logix backend adds to stores.

All 66 selected Mooneye tests and DMG Acid2 passed. Seven homebrew replays matched at 600 boundaries each with unchanged scan counts. All seven ACD round trips had zero dangling references.

The [timing method](#validation-and-timing-method) counts each completed command once, including CIP time. In each pair of replays, 72 of 76 movement commands changed the screen. The longer interval includes the movement repeat and had 172 changes in 236 updates. Its stationary stretches raise the update rate.

### Paced L61 with high-page and RAM changes

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Movement | 76 | 3 | 25.97 | 34.98 | 28.49 | 3 | 33.492 | 31.729 |
| Movement repeat | 76 | 3 | 26.55 | 36.59 | 29.94 | 3 | 32.581 | 30.867 |
| Long run | 236 | 3 | 21.92 | 34.27 | 25.37 | 3 | 42.331 | 30.852 |

The two fresh emulators used 481,264 of 524,288 user-memory DINTs, down 3,249. The movement intervals used 302 and 303 CIP requests over 2.269 and 2.333 seconds, including 2.018 and 2.053 seconds on the controller. The long interval used 877 requests over 5.575 seconds, with 4.775 seconds on the controller. One-minute host load averages went from 5.17 to 4.57 and from 4.57 to 4.35. Another offline test was running on the same host.

The initial replay was slower than the previous emulator runs. To check the effect of host load, I ran four more fresh instances in sequence. The previous build measured 34.00 and 33.47 updates/s on the first and last runs. The new build measured 34.15 and 34.60 on the middle two. Across both pairs, that works out to 1.9% higher throughput. Host load ranged from 3.76 to 4.14. Every replay matched the model and finished with zero major or minor faults.

### Physical L61 with high-page and RAM changes

The dedicated 1756-L61/B ran firmware 20.12.79. Startup through update 83 took 34.162 seconds after the download, including attachment, and 32.437 seconds after reset. The one-minute host load averages before, between and after the runs were 3.35, 5.17 and 2.67.

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Movement | 76 | 3 | 178.99 | 242.13 | 201.44 | 9 | 4.914 | 4.655 |
| Movement repeat | 76 | 3 | 178.47 | 242.05 | 199.58 | 9 | 4.856 | 4.600 |
| Long run | 236 | 3 | 152.21 | 240.00 | 169.63 | 8 | 6.193 | 4.514 |

The movement intervals took 15.466 and 15.651 seconds over CIP, including 741 and 742 requests. Controller time fell 0.56% and 0.64% to 13.945 and 13.948 seconds. Of the 152 movement commands, 136 finished in less PLC time than before. The longer interval took 38.105 seconds with 1,911 requests and 32.792 seconds of PLC time. The 160 inputs beyond training took 22.453 seconds, down from 22.749.

Both runs matched the model for all 480 commands, including the program counter, blocks, scans, display bytes and raster. The L61 used 480,102 of 524,288 user-memory DINTs, leaving 44,186 free. It reported zero major and minor faults.

End-to-end movement throughput rose 3.8% and 3.0%. Most of that came from time outside the controller, which varied between runs. The two runs averaged 183.5 ms of PLC time and 21.2 ms outside it per update. At that overhead, reaching 10 updates/s would require cutting PLC time to 78.8 ms. The 20 updates/s stretch target would allow 28.8 ms.

## Placing instructions across CASE rows

The [previous build](#high-page-reads-and-guarded-ram-writes) put the busiest instruction first in each row. This build also moves instructions between rows that have the same setup. The [dispatch layout](design.md#clocked-rom-blocks) uses the same 128 trained blocks and the same [replay inputs](#reproducing-the-comparison). The offline validation tools now use the same training counts as the L5X generator.

A comparison of the two generated projects followed the two CASE lookups at every one of the 65,536 ROM addresses. Of the 366 handlers, 220 changed slots. Every address kept its original operations, fallback, timing and guard bits. Outside the entry table and the dispatch code, the L5X files were identical. Studio 20.01 verified the ACD round trip. Both acd_go reports counted 12,556 compiled ST instructions and 15,354 translated operands, with zero dangling references.

The table estimates the number of labels tested in a linear search, including both matching labels. It counts the positions of instructions actually dispatched during the replay. The estimate does not measure CP12 cycles.

| Cartridge and interval | Previous | Repacked | Reduction |
|---|---:|---:|---:|
| 64 KiB startup, 0–83 | 1,996,337 | 1,628,649 | 18.4% |
| 64 KiB movement, 84–159 | 1,415,744 | 1,243,559 | 12.2% |
| 64 KiB beyond training, 160–319 | 1,536,982 | 1,371,031 | 10.8% |
| 32 KiB gameplay, 560–719 | 1,640,977 | 1,444,329 | 12.0% |

The 320-update and 733-update replays matched the four-dot reference on CPU and device state, memory, raster and elapsed dots. The scan, slot and executed statement counts were unchanged. All 66 selected Mooneye tests and DMG Acid2 passed. Seven homebrews each matched at 600 boundaries with unchanged scan counts. All seven ACD round trips had zero dangling references.

The [timing method](#validation-and-timing-method) counts each completed command once. Movement covers updates 84–159 and the longer interval covers 84–319, including the movement repeat. There were 72 screen changes in each 76-command movement sample and 172 in the 236-command interval. The latter includes stretches where the player stands still.

### Paced L61 with repacked CASE rows

Host load varied widely during the first two fresh emulator runs. The one-minute load averages went from 20.07 to 16.73 and from 16.73 to 14.88. Both runs matched the model, used 481,327 of 524,288 user-memory DINTs and reported zero major or minor faults. The movement samples used 616 and 346 CIP calls in 6.350 and 2.717 seconds. The long interval used 969 calls in 6.647 seconds.

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Movement | 76 | 3 | 66.53 | 102.75 | 81.67 | 7.5 | 11.969 | 11.339 |
| Movement repeat | 76 | 3 | 31.55 | 42.11 | 35.12 | 4 | 27.976 | 26.504 |
| Long run | 236 | 3 | 26.28 | 41.48 | 28.74 | 3 | 35.504 | 25.876 |

Four more fresh instances ran the movement replay as host load fell from 8.35 to 6.24. The earlier build measured 25.97 and 31.12 updates/s on the first and last runs. The new build measured 27.47 and 30.44 on the middle two. All four matched the model and reported zero faults. The middle pair averaged 2.0% more throughput over the same number of commands. Host load changed enough to make that difference inconclusive. The original baseline at `aec8712` measured 3.40 updates/s on the emulator repeat.

### Physical L61 with repacked CASE rows

The 1756-L61/B ran 20.12.79. Startup took 33.389 seconds including attachment after download, then 31.796 seconds after reset. The one-minute host load averages were 6.23 before the first run, 5.17 between runs and 7.52 afterward.

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Movement | 76 | 3 | 174.37 | 237.02 | 196.48 | 9 | 4.954 | 4.693 |
| Movement repeat | 76 | 3 | 175.54 | 238.33 | 191.37 | 9 | 4.958 | 4.697 |
| Long run | 236 | 3 | 149.39 | 234.10 | 166.69 | 7 | 6.255 | 4.559 |

All 152 movement updates used less controller time than their counterparts in the [preceding physical runs](#physical-l61-with-high-page-and-ram-changes). Controller time fell 1.93% and 1.80% to 13.676 and 13.697 seconds. The two runs took 15.341 and 15.330 seconds over CIP, with 732 and 708 requests. The longer interval took 37.731 seconds, including 32.278 seconds on the PLC and 1,800 requests. Of the 160 commands beyond training, 133 took less PLC time than before.

All 480 commands matched the model on program counter, block count, scans, graphics bytes and raster. Both runs reported zero major and minor faults. The new layout used 480,165 of 524,288 user-memory DINTs, up 63, leaving 44,123 free.

Across both movement runs, the controller averaged 180.1 ms per command with another 21.7 ms outside the PLC. Even instant transport would allow only 5.55 updates/s. At this overhead the 10 updates/s target leaves 78.3 ms for the controller, and the 20 updates/s target leaves 28.3 ms.

## Buffered sprite DMA copies

The clocked runtime can already run complete trips of a high-RAM wait loop during VBlank. The [previous build](#placing-instructions-across-case-rows) still transferred each sprite byte separately. Each complete trip charges 16 dots and transfers four bytes. The buffered project now uses Logix `COP` instructions with literal lengths of 32, 16, 8 and 4 DINTs to copy exactly that interval. Each DINT holds one guest byte. The controller still observes bank mapping, the remaining DMA length, scanline and timer boundaries. The unbuffered viewer and offline reference keep the individual writes.

A variable-length version produced two operand warnings in acd_go and stayed offline. The fixed-length version compiled without warnings or dangling references. The count increased from 12,556 to 12,573 ST instructions. Studio 20.01 opened and exported the ACD. Outside the VBlank byte loop, all generated statements and project data were identical.

An offline check evaluated the emitted copy ranges for 2,600,960 combinations of source page, mapping, countdown and elapsed dots. They matched the scalar source and destination indices. The 320-update and 733-update replays preserved CPU and device state, memory, elapsed dots, display and raster against the four-dot reference. Offline work counts stayed identical because the model still executes individual stores. All 66 selected Mooneye tests, DMG Acid2 and seven homebrew replays of 600 boundaries each passed. Each homebrew project also passed its ACD round trip with zero dangling references.

The [same movement replay](#reproducing-the-comparison) used 128 trained blocks. The 76 movement commands changed the screen 72 times. The longer interval includes the repeat and had 172 changes in 236 commands. [Timing](#validation-and-timing-method) includes the CIP round trip.

### Paced L61 with buffered sprite copies

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Movement | 76 | 3 | 25.40 | 36.05 | 28.00 | 3 | 34.178 | 32.380 |
| Movement repeat | 76 | 3 | 26.09 | 35.20 | 29.07 | 3 | 33.806 | 32.027 |
| Long run | 236 | 3 | 21.13 | 34.01 | 24.20 | 3 | 42.134 | 30.708 |

The three intervals used 297, 300 and 877 CIP calls in 2.224, 2.248 and 5.601 seconds. Emulated PLC time was 1.972, 1.994 and 4.798 seconds. One-minute host load averages moved from 4.73 to 6.01 and from 6.01 to 4.88. The emulator used 482,124 of 524,288 user-memory DINTs, up 797.

Another four runs alternated the order of the builds. The previous build reached 25.51 and 32.77 updates/s in the first and last runs. The new build reached 33.05 and 30.54 in the middle runs. One-minute host load ranged from 5.87 to 6.58. The slower build changed between pairs, so the emulator comparison is inconclusive. All six instances matched the reference and reported zero major and minor faults.

### Physical L61 with buffered sprite copies

The dedicated 1756-L61/B ran 20.12.79. Startup took 33.379 seconds including attachment after download, then 31.264 seconds on reset. One-minute host load averaged 5.68 before the first run, 4.74 between runs and 3.11 afterward.

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Movement | 76 | 3 | 172.46 | 234.99 | 191.05 | 8.5 | 5.046 | 4.780 |
| Movement repeat | 76 | 3 | 173.92 | 235.44 | 192.23 | 9 | 5.024 | 4.760 |
| Long run | 236 | 3 | 147.06 | 232.97 | 161.82 | 7.5 | 6.394 | 4.660 |

Across both movement samples, 151 of 152 commands took less PLC time than on the [previous build](#physical-l61-with-repacked-case-rows). The PLC used 13.508 and 13.517 seconds, reductions of 1.23% and 1.32%. The bridge took 15.062 and 15.127 seconds including 713 and 735 CIP requests. Throughput rose 1.85% and 1.34%.

The longer replay took 36.910 seconds with 31.759 seconds of PLC time and 1,922 requests. Controller time fell 1.82% across the 160 inputs beyond training. All 480 commands matched the program counter, blocks, scans, display bytes and raster. Both fault counts stayed at zero. The project used 480,962 of 524,288 user-memory DINTs, up 797 with 43,326 free.

Movement averaged 177.8 ms on the controller plus 20.8 ms outside it. At the same overhead, 10 updates/s would allow 79.2 ms on the controller and 20 updates/s would allow 29.2 ms.

## Grouping screen rows during HALT

In the [previous build](#buffered-sprite-dma-copies), 7,126 of the 27,172 scheduler steps in the movement replay handled one screen row each while the CPU slept. The [new scheduler](design.md#clocked-rom-blocks) can handle 16 rows together. It checks the timer and the display first and still writes every row of the raster. The decision uses live device state and works with both flat and banked cartridges.

The [same replay](#reproducing-the-comparison) used 128 trained blocks. On the 64 KiB cartridge, the first 76 movement commands took 21,382 steps and 206 scans, down from 27,172 steps and 241 scans. Guest time was exactly 5,337,024 dots each way. Across all 236 movement commands, scans fell from 739 to 581 and executed statements fell 5.78%. Both runs covered 16,572,864 dots. The last 160 commands, outside the training inputs, took 375 scans instead of 498.

The benefit varied by game. Six of seven homebrew replays took fewer scans over 600 updates each. For example, gb-pong went from 1,200 scans to 600 and gameboy-helicopter went from 1,510 to 928. The seventh replay was unchanged. All seven matched their previous states and pictures. The separate 32 KiB replay kept the same scan counts across 733 commands.

All 66 selected Mooneye tests and DMG Acid2 passed. A further 2,000 randomized HALT states across both cartridge layouts matched the four-dot reference, including 580 that took the full 16 rows. The compiler produced 12,595 ST instructions, up from 12,573, with no warnings or dangling references. Studio 20.01 opened and exported the project.

### Paced L61 with grouped rows

Each movement run completed 76 commands and changed the picture 72 times. The long run includes the repeat and changed the picture 172 times in 236 commands. [Updates/s](#validation-and-timing-method) counts completed commands over CIP. Changes/s counts only pictures that differed from the preceding picture.

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Movement | 76 | 3 | 53.10 | 95.33 | 62.51 | 6.5 | 13.767 | 13.042 |
| Movement repeat | 76 | 3 | 55.98 | 83.01 | 69.08 | 7 | 13.770 | 13.045 |
| Long run | 236 | 2 | 39.69 | 81.49 | 52.40 | 6 | 18.232 | 13.288 |

The three intervals used 587, 544 and 1,496 CIP requests in 5.520, 5.519 and 12.944 seconds. The emulated PLC accounted for 4.551, 4.346 and 9.785 seconds. User memory rose by 643 DINTs to 482,767 of 524,288. Both runs matched the reference and reported zero major and minor faults. One-minute host load fell from 34.45 to 24.48 in the first run and to 17.13 in the second. The host was much busier than in the previous test, so these runs establish correctness but cannot isolate the speed difference.

Four additional runs used the previous build first and last, with the new build in the middle. The previous build reached 25.93 and 30.33 updates/s. The new one reached 32.98 and 27.51. Host load ranged from 9.03 to 13.38. All four replays matched and ran without faults. The faster build changed between pairs, so the hardware runs below are the better guide to the gain.

### Physical L61 with grouped rows

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Movement | 76 | 3 | 161.87 | 228.89 | 181.70 | 8 | 5.221 | 4.946 |
| Movement repeat | 76 | 3 | 163.01 | 228.26 | 181.77 | 8 | 5.298 | 5.020 |
| Long run | 236 | 2 | 135.40 | 225.19 | 154.05 | 7 | 6.927 | 5.049 |

On the dedicated 1756-L61/B running 20.12.79, the PLC finished every movement command faster than the [previous build](#physical-l61-with-buffered-sprite-copies). PLC time fell 5.53% and 5.54% to 12.761 and 12.768 seconds. Including 696 and 682 CIP requests, the two runs took 14.558 and 14.344 seconds. Throughput rose 3.47% and 5.46%.

The long run took 34.068 seconds, including 29.083 on the PLC and 1,735 requests. Throughput rose 8.34%. The last 51 commands had a static picture. Cutting the replay at the last picture change gives **6.10 updates/s and 5.67 picture changes/s** over 185 commands, up from 5.74 and 5.34. For the 109 commands beyond training through that last change, the rate rose from 6.38 to 6.81 updates/s.

All 480 commands matched the expected program counter, blocks, scans, display bytes and raster. Both fault counts stayed at zero. User memory rose by 643 DINTs to 481,605 of 524,288, leaving 42,683 free. Startup took 32.970 seconds with attachment and 31.007 seconds after reset. One-minute host load averaged 10.22 before the first run, 11.83 between runs and 7.95 afterward.

Across the two short movement samples, each command averaged 168.0 ms on the PLC and 22.2 ms outside it. At that overhead the PLC would need to finish in 77.8 ms to sustain 10 updates/s or 27.8 ms to sustain 20.

## Counting ROM dispatches

The [movement replay](#reproducing-the-comparison) can tell us which instructions cost a trip through the PLC’s two CASE statements. Add `--dispatch` to the `tools.idle_cost` command. It works with `--scan-ir` and requires `--rom-aot` and a nonzero `--hot-blocks` budget.

Each update has a `dispatch` object. Add `ordinary`, `stack` and `trained` to get the number of times the PLC would enter the ROM dispatcher. The same total appears in `banks`, split by physical 16 KiB bank. For example, a jump to the same CPU address after switching from bank 1 to bank 2 counts against bank 2.

The counter observes the offline model just before it selects a handler. A trained block counts once even if it contains several instructions. A speculative fetch, a rejected stack transfer or an instruction executed by the four-dot scheduler adds nothing. These counts describe work inside an update. They do not measure elapsed time or controller scans. The generated project and CIP traffic stay unchanged.

With 128 trained blocks the movement sample dispatched 112,561 handlers. Of these, 58,814 were ordinary instructions, 32,816 were trained blocks and 20,931 were stack operations. Banks 0 through 3 accounted for 70,679, 0, 2,539 and 39,343 dispatches respectively. The full 236-command sample had 237,373 dispatches. An independent count in the generated model agreed on all three movement totals.

### Experiment with a single deadline check

A trial based on `ed1d926` tried to reduce the cost of those lookups. Normally the PLC checks that the next instruction can run in a group and that it fits before the next device event. The trial encoded a duration of 380 dots for instructions that must run separately. With a maximum window of 256 dots, the deadline alone stopped the loop. The ordinary scheduler still charged each instruction its actual duration.

The loop condition ran 125,299 times in the movement sample, including 11,302 stops. Each evaluation saved a comparison and a Boolean operation. The initial lookup gained a bit mask. The acd_go report stayed at 12,595 ST instructions and dropped from 15,441 to 15,440 translated operands. A check of all 65,536 entries preserved each handler, stack guard, fallback and effective timing. Studio exported the expected table bytes.

On the paced emulator the trial reached 38.46 and 33.31 updates/s and 44.60 over the long interval. The bridge took 1.976, 2.282 and 5.292 seconds, including 1.733, 2.009 and 4.508 seconds of PLC time and 291, 313 and 903 CIP requests. One-minute host load ranged from 2.94 to 3.57. In four more runs the original build went first and last at 27.23 and 35.95 updates/s. The trial reached 32.23 and 30.94 in between. Each build won one pair. Emulated user memory fell by 641 DINTs to 482,126 of 524,288.

On the physical L61, the same movement, repeat and long intervals used 206, 206 and 581 scans in every build. The three values in each cell follow that order. Bridge time includes PLC execution. Host load is the one-minute average before, between and after runs.

| Build | PLC seconds | Bridge seconds | CIP requests | Updates/s | Picture changes/s | Host load |
|---|---|---|---|---|---|---|
| Original | 12.761 / 12.768 / 29.083 | 14.558 / 14.344 / 34.068 | 696 / 682 / 1,735 | 5.22 / 5.30 / 6.93 | 4.95 / 5.02 / 5.05 | 10.22 / 11.83 / 7.95 |
| Single check | 12.787 / 12.788 / 29.137 | 14.477 / 14.826 / 34.956 | 677 / 742 / 1,863 | 5.25 / 5.13 / 6.75 | 4.97 / 4.86 / 4.92 | 4.89 / 3.80 / 3.33 |
| Original reloaded | 12.699 / 12.710 / 28.956 | 14.509 / 14.325 / 34.229 | 668 / 691 / 1,741 | 5.24 / 5.31 / 6.90 | 4.96 / 5.03 / 5.03 | 2.96 / 4.14 / 4.86 |

All replays matched the reference with zero major or minor faults. The trial saved 641 DINTs on hardware, using 480,964 of 524,288. It took slightly more PLC time than either original run across every interval. The project kept the original layout.

## Ordering CASE labels by executed handlers

The compiler used to count instruction starts while choosing which blocks to translate. That can give the wrong instruction priority. For example, if a translated block always executes a load and a comparison together, counting both makes the standalone comparison look busier than it is.

The compiler kept the selected blocks and replayed the training inputs once more in the offline model. This pass counted the [actual dispatches](#counting-rom-dispatches) and used them to order both levels of CASE. In one local timing, profiling took 3.18 seconds with the second pass and 2.37 seconds without it. It adds no code or counters on the PLC.

With the [128-block replay](#reproducing-the-comparison), the first pass counted 552,657 instruction starts through update 159. The second pass saw 399,128 handler selections. A check of every ROM position confirmed the same handler, fallback, timing and stack guard at all 65,536 addresses. Of 366 handlers, 225 changed slots. All other code and tables matched. Both projects compiled to 12,595 ST instructions and 15,441 translated operands with no warnings or dangling references. Studio 20.01 opened and exported the ACD.

The four-dot comparisons covered 320 commands on the 64 KiB cartridge and 733 on the 32 KiB cartridge. Guest time, CPU and device state, memory and raster agreed with the reference. Handler counts and work per scan matched the previous optimized build. All 66 selected Mooneye tests, DMG Acid2 and the seven 600-update homebrew replays matched the previous build.

The table estimates how many CASE labels the PLC would examine with a linear search. It adds the row and column positions, starting at one, for each handler that actually ran. Actual CP12 timing depends on the controller.

| Cartridge and update range | Original order | New order | Reduction |
|---|---:|---:|---:|
| 64 KiB movement, 84–159 | 1,243,559 | 1,107,433 | 10.95% |
| 64 KiB beyond training, 160–268 | 1,231,377 | 1,098,765 | 10.77% |
| 32 KiB gameplay, 560–719 | 1,444,329 | 1,330,859 | 7.86% |
| 32 KiB beyond training, 568–732 | 1,484,649 | 1,367,941 | 7.86% |

### Paced L61 with reordered handlers

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Movement | 76 | 3 | 30.35 | 47.88 | 34.99 | 4 | 27.747 | 26.287 |
| Movement repeat | 76 | 3 | 27.15 | 58.19 | 31.49 | 4 | 24.868 | 23.560 |
| Long run | 236 | 2 | 22.23 | 57.00 | 25.27 | 3 | 33.239 | 24.225 |

The short runs completed 76 commands with 72 changes of picture. The long run includes the repeat and had 172 changes in 236 commands. The three intervals took 2.739, 3.056 and 7.100 seconds including 355, 353 and 994 CIP requests. Emulated PLC time totaled 2.369, 2.455 and 5.640 seconds. One-minute host load moved from 6.20 to 6.18 and then 6.50. User memory fell by 19 DINTs to 482,748 of 524,288.

In four additional movement runs the previous project went first and last at 27.67 and 27.62 updates/s. The trial ran in the middle at 28.49 and 23.55. Host load ranged from 5.62 to 8.15 and the faster project changed between pairs. These timings are too variable to attribute the difference to the compiler. All six replays matched and reported zero major or minor faults.

### Physical L61 with reordered handlers

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Movement | 76 | 3 | 158.49 | 226.03 | 177.92 | 8 | 5.339 | 5.058 |
| Movement repeat | 76 | 3 | 159.88 | 226.72 | 177.70 | 8 | 5.341 | 5.060 |
| Long run | 236 | 2 | 132.98 | 221.22 | 150.11 | 7 | 6.976 | 5.084 |

Compared with the [freshly reloaded original](#experiment-with-a-single-deadline-check), 148 of 152 movement commands finished faster on the PLC. Controller time fell 1.15% and 1.25% to 12.553 and 12.552 seconds. Bridge time fell to 14.235 and 14.231 seconds, including 686 and 710 CIP requests. Movement throughput rose 1.92% and 0.67%. The gains were much smaller than the reduction in estimated CASE searches.

The long interval took 33.832 seconds with 28.644 seconds on the PLC and 1,821 CIP requests. Throughput rose 1.17%. With the last 51 static pictures excluded, the rate was **6.16 updates/s and 5.73 picture changes/s** through update 268. For the 109 commands beyond training through that last change, the rate rose from 6.745 to 6.895 updates/s. The two short intervals each used 206 scans. The long interval used 581.

All 480 commands matched the program counter, blocks, scans, display bytes and raster. Both fault counts stayed at zero. The physical L61 used 481,586 of 524,288 user-memory DINTs, down 19. One-minute host load moved from 7.42 to 6.53 and then 3.94. Startup took 32.665 seconds with attachment and 30.733 after reset. The PLC spent about 0.5% longer on startup even though it ran movement faster.

Across both short movement intervals, the controller averaged 165.2 ms per command and the rest of the round trip averaged 22.1 ms. At that overhead, 10 updates/s would allow 77.9 ms of PLC time and 20 would allow 27.9 ms. The controller remains the main bottleneck.


### How much does a larger block budget buy?

An offline sweep changed `--hot-blocks` in the same 320-update replay. Every budget matched the 128-block model on elapsed guest time and boundary state, including memory and raster. The table covers the 76 movement commands. The middle columns are offline measurements. The last column counts compiled instructions in the project for the sizes built with acd_go.

| Blocks | Dispatches | Estimated CASE labels | Executed statements | Scans | Compiled ST instructions |
|---:|---:|---:|---:|---:|---:|
| 128 | 112,561 | 1,107,433 | 3,459,732 | 206 | 12,595 |
| 144 | 111,306 | 1,110,744 | 3,443,222 | 206 | — |
| 160 | 109,284 | 1,109,856 | 3,419,312 | 207 | — |
| 176 | 107,949 | 1,107,496 | 3,395,198 | 203 | 13,922 |
| 192 | 106,263 | 1,108,351 | 3,374,661 | 203 | 14,495 |
| 224 | 103,652 | 1,143,531 | 3,342,981 | 203 | — |
| 256 | 100,938 | 1,148,276 | 3,293,205 | 200 | — |

The 192-block build added 1,900 ST instructions for three fewer scans. With 256 blocks the model reached the dispatcher less often, but searched more labels overall. The hardware tests kept the 128-block budget. Larger builds still need a controller memory check and a timing measurement.

## Checking the address once per timed load

Most indexed reads in the [movement replay](#reproducing-the-comparison) were from ordinary work RAM. The byte at the requested address was already correct, but the PLC checked which region it came from twice. The [clocked runtime](design.md#clocked-rom-blocks) now makes that decision in one place. The four-dot reference, writes, training inputs and the 128 selected blocks stayed the same.

Compared with `5012c43`, only the Structured Text in `ExecuteBlock` changed. The cartridge, entry table, plans and remaining routines matched. acd_go compiled 12,387 ST instructions and translated 15,181 operands, down by 208 and 260 respectively. It reported no warnings or dangling references. Studio opened and exported the project.

A test compared the result of a timed load with the ordinary bus at every address in two configurations. A separate comparison with the previous implementation exercised all 65,536 addresses in 14 combinations of cartridge mapping, RAM availability, timer wrap and display timing. All 917,504 loads agreed.

| Replay | Statements before | Statements after | Reduction |
|---|---:|---:|---:|
| 64 KiB movement, 84–159 | 3,459,732 | 3,413,828 | 1.33% |
| 64 KiB beyond training, 160–319 | 4,495,838 | 4,445,668 | 1.12% |
| 32 KiB gameplay, 560–719 | 4,568,067 | 4,539,567 | 0.62% |

These counts measure work in the generated model. The emulator and hardware tables use [elapsed time over CIP](#validation-and-timing-method). Movement had 72 picture changes in 76 commands. The long interval includes the repeat and had 172 changes in 236 commands. Each movement interval took 206 scans and 5,337,024 guest dots. The long interval took 581 scans and 16,572,864 dots.

### Paced L61 with a single address decoder

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Movement | 76 | 3 | 21.38 | 31.77 | 24.48 | 3 | 38.653 | 36.618 |
| Movement repeat | 76 | 3 | 21.95 | 31.57 | 24.36 | 3 | 38.519 | 36.492 |
| Long run | 236 | 2 | 17.91 | 30.81 | 21.43 | 3 | 48.639 | 35.449 |

The three intervals took 1.966, 1.973 and 4.852 seconds including 291, 283 and 857 CIP requests. Emulated PLC time totaled 1.716, 1.717 and 4.046 seconds. One-minute host load moved from 4.18 to 5.11 and then 5.09. User memory fell by 2,575 DINTs to 480,173 of 524,288.

In four more movement runs, the previous project went first and last at 38.99 and 38.26 updates/s. The new project ran in the middle at 38.20 and 37.78. Its combined throughput was 1.65% lower, and its combined PLC time was 0.37% higher. Host load ranged from 4.38 to 5.34. All six replays matched the model and had zero major and minor faults. These runs show a memory saving and no measured emulator speedup.

### Physical L61 with a single address decoder

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Movement | 76 | 3 | 158.72 | 223.89 | 178.55 | 8 | 5.429 | 5.143 |
| Movement repeat | 76 | 3 | 159.15 | 225.68 | 180.75 | 8 | 5.238 | 4.963 |
| Long run | 236 | 2 | 133.03 | 220.28 | 158.44 | 7 | 6.778 | 4.940 |

The 1756-L61/B running 20.12.79 used 479,011 of 524,288 DINTs. The smaller routine freed 2,575 DINTs (about 10 KiB). Both runs matched all 480 commands on program counter, blocks, scans, display bytes and raster. Major and minor fault counts stayed at zero. One-minute host load moved from 5.00 to 4.70 to 4.33. Startup took 32.685 seconds including attachment and 30.971 seconds after reset.

Compared with the [previous build](#physical-l61-with-reordered-handlers), the PLC finished 108 of 152 movement commands faster. It took 12.504 seconds on each pass, saving about 0.64 ms per command. The bridge took 13.999 and 14.508 seconds including 660 and 706 CIP requests. Across both runs, throughput was essentially flat at **5.33 updates/s and 5.05 picture changes/s**, previously 5.34 and 5.06.

The long interval took 34.817 seconds with 28.533 seconds on the controller and 1,831 requests. Controller time fell 0.39% while end-to-end throughput fell 2.83%. Excluding the final 51 static pictures gives 6.00 updates/s and 5.58 changes/s through update 268. The 109 inputs beyond training through that last change averaged 6.67 updates/s and 6.12 changes/s.

We kept this change for the memory savings and the repeatable reduction in controller time. Transport varied enough to outweigh that gain. Movement averaged 164.5 ms on the PLC and 23.0 ms elsewhere. At that overhead, 10 updates/s leaves 77 ms on the PLC and 20 leaves 27 ms.

The four-dot comparison passed all 320 banked and 733 flat cartridge updates, including elapsed guest time, CPU and device state, memory and raster. All 66 selected Mooneye tests, DMG Acid2 and seven 600-update homebrew replays passed.

### Other block sizes and stores

An offline experiment allowed a block to keep going after a store whose literal address proved it was writing ordinary work RAM or high RAM. That reduced model statements by 0.61% on the 32 KiB gameplay sample, but the larger blocks were harder to fit between device events. The 64 KiB movement sample grew from 206 to 210 scans and executed 0.28% more statements. The compiler still ends a block at a store.

A second experiment varied the block limit from 20 to 56 dots in steps of four, with the same seven-instruction limit and 128 blocks. Each version matched the CPU and device checks and guest time across 320 updates. Shorter blocks can fit more often but need more trips through the dispatcher. Here are three examples from the 76 movement inputs.

| Limit in dots | Dispatches | Model statements | Scans |
|---:|---:|---:|---:|
| 24 | 126,818 | 3,559,851 | 200 |
| 48 | 112,561 | 3,413,828 | 206 |
| 56 | 111,129 | 3,398,085 | 206 |

Raising the limit to 56 reduced model work by 0.46% during 64 KiB movement and 0.30% beyond training. In the 32 KiB gameplay replay it added 0.64% and one scan. Both experiments stayed offline. The default remains 48 dots.

## Running register bit operations between device events

The [128-block movement replay](#reproducing-the-comparison) on `85df4ca` took the slow path 1,444 times at the start of a CB-prefixed instruction. A CB prefix introduces a rotate, shift, swap or bit operation. Most of these operated entirely on registers. Sending the PLC back through the scheduler for each of them interrupted groups of instructions that still had time to run.

The compiler now emits one [shared register handler](design.md#clocked-rom-blocks) for all 224 register encodings, including sites outside training. The other 32 encodings access memory through HL. They keep the original bus timing. Tests check all 256 encodings in a switched bank, an HBlank deadline and an instruction split across banks.

Only `ExecuteBlock` and `GbEntry` changed in the exported project. All 65,536 fallback indices, trained flags and stack guards matched. The 163 newly eligible entries each reserved eight dots. Every other duration stayed the same. acd_go compiled 12,583 ST instructions and translated 15,447 operands, up 196 and 266 respectively. The number of bitwise expressions in the v20 compiler report rose from 2,276 to 2,322. These are static counts. The report does not measure CP12 execution time. It showed no warnings or dangling references. Studio 20.01 opened and exported the ACD.

| Replay | Scans before | Scans after | Model statements before | Model statements after |
|---|---:|---:|---:|---:|
| 64 KiB movement, 84–159 | 206 | 176 | 3,413,828 | 3,307,378 |
| 64 KiB beyond training, 160–319 | 375 | 352 | 4,445,668 | 4,334,412 |
| 32 KiB gameplay, 560–719 | 482 | 480 | 4,539,567 | 4,360,053 |

The model executed 113,798 grouped handlers during movement, up from 112,561. More instructions ran inside groups and fewer needed a separate trip through the scheduler. Movement still took 5,337,024 guest dots. The long interval took 16,572,864 dots and 528 scans, down from 581 scans. The [timing tables](#validation-and-timing-method) use 76 completed movement commands with 72 changes of picture. The long interval includes the repeat and had 172 changes in 236 commands.

### Paced L61 with shared register operations

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Movement | 76 | 2 | 21.06 | 40.40 | 23.54 | 3 | 33.502 | 31.739 |
| Movement repeat | 76 | 2 | 30.02 | 55.62 | 55.09 | 4 | 20.175 | 19.113 |
| Long run | 236 | 2 | 19.43 | 48.53 | 22.58 | 3 | 32.754 | 23.872 |

The three intervals took 2.269, 3.767 and 7.205 seconds, including 299, 340 and 930 CIP requests. Emulated PLC time totaled 1.854, 2.531 and 5.257 seconds. One-minute host load rose from 4.95 to 5.47 and then 16.51. The older `aec8712` repeat measured 3.40 updates/s on the paced emulator. The difference in host load between sessions makes this a historical reference only.

Four more movement runs alternated the order of the two projects. The previous project went first and last at 37.66 and 32.74 updates/s. The new one ran in the middle at 37.91 and 35.96. Pooled throughput rose 5.36%, although almost all of the difference came from the second pair. Host load fell from 14.51 to 7.00. The emulator used 483,989 of 524,288 DINTs. All six runs matched the model and reported zero major or minor faults.

### Physical L61 with shared register operations

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Movement | 76 | 2 | 153.41 | 213.37 | 179.08 | 8 | 5.468 | 5.180 |
| Movement repeat | 76 | 2 | 152.54 | 214.08 | 179.05 | 8 | 5.405 | 5.120 |
| Long run | 236 | 2 | 128.00 | 210.30 | 151.44 | 7 | 7.056 | 5.143 |

The 1756-L61/B running 20.12.79 finished all 152 movement commands faster on the controller than the [previous build](#physical-l61-with-a-single-address-decoder). PLC time fell 4.35% and 4.47% to 11.960 and 11.944 seconds. The two runs took 13.899 and 14.062 seconds over CIP with 710 and 717 requests. Pooled throughput rose from 5.33 to **5.44 updates/s**, with 5.15 changes of picture per second. The extra time outside the PLC absorbed about half of the controller saving.

The long interval took 33.445 seconds including 27.436 seconds on the PLC and 1,822 CIP requests. Throughput rose 4.10%. The last 51 inputs changed no pixels. Through the last change at update 268, the rate was **6.23 updates/s and 5.79 picture changes/s**. For the 109 inputs beyond training through that same change, the rates were 6.97 and 6.39 respectively.

All 480 commands matched the offline model on program counter, blocks, scans, display bytes and raster. Both runs reported zero major and minor faults. The controller used 482,827 of 524,288 DINTs, up 3,816 DINTs (14.9 KiB). One-minute host load moved from 6.08 to 14.52 and then 6.95. Startup took 32.933 seconds with attachment and 30.799 seconds after reset.

Movement averaged 157.3 ms on the controller and 26.7 ms elsewhere. At that overhead, 10 updates/s would leave 73.3 ms for the PLC and 20 would leave 23.3 ms. Even eliminating the entire transport delay would still leave the controller above the 100 ms budget for 10 updates/s.

### Checks across cartridges

The four-dot comparison agreed on elapsed guest time, CPU and device state, memory and raster at all 320 banked and 733 flat cartridge boundaries. All 66 selected Mooneye tests and DMG Acid2 passed. Seven homebrew cartridges completed 600 updates each and passed ACD round trips. GB-BUGS took 943 scans instead of 1,210 and Pocket Patrick took 856 instead of 858. The other five scan counts were unchanged.

In a separate offline experiment, immediate compares and register tests followed by conditional relative jumps shared a handler across ROM addresses. The model executed 0.84% fewer statements during 64 KiB movement and 0.67% fewer in the 32 KiB sample. Neither scan count improved. That experiment was left out of the measured projects.

## Choosing the next deadline by LCD mode

The [128-block comparison](#reproducing-the-comparison) uses `7b40999` as the control. The [new scheduler](design.md#clocked-rom-blocks) chooses a deadline using the current LCD mode. It also checks fewer interrupt sources at two known transitions and calculates the number of complete DMA wait loops in one step.

Only `ExecuteBlock` changed in the controller export. All 65,536 entry words, the plan table and the cartridge bytes matched. acd_go compiled 12,580 ST instructions and translated 15,416 operands, down three and 31 respectively. Its v20 bitwise expression count fell from 2,322 to 2,312. It reported no warnings or dangling references. Studio 20.01 opened and exported the project.

| Replay | Model statements before | LCD changes only | With DMA change | Reduction |
|---|---:|---:|---:|---:|
| 64 KiB startup, 0–83 | 7,297,710 | 6,996,947 | 6,990,691 | 4.21% |
| 64 KiB movement, 84–159 | 3,307,378 | 3,255,136 | 3,247,032 | 1.82% |
| 64 KiB beyond training, 160–319 | 4,334,412 | 4,274,559 | 4,257,838 | 1.77% |
| 32 KiB gameplay, 560–719 | 4,360,053 | 4,293,376 | 4,275,888 | 1.93% |

During movement, the largest modeled scan fell from 32,259 to 31,842 statements. Both versions ran 113,798 handlers and used 176 scans for the same 5,337,024 guest dots. The long interval used 528 scans for 16,572,864 dots. The [timing tables](#validation-and-timing-method) count 76 movement commands with 72 changes of picture. The 236-command long interval includes the repeat and had 172 changes of picture.

### Paced L61 with mode-specific deadlines

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Movement | 76 | 2 | 22.27 | 31.98 | 25.65 | 3 | 38.378 | 36.358 |
| Movement repeat | 76 | 2 | 27.77 | 52.25 | 38.12 | 4 | 24.016 | 22.752 |
| Long run | 236 | 2 | 22.14 | 42.66 | 25.73 | 3 | 39.763 | 28.980 |

The three intervals took 1.980, 3.165 and 5.935 seconds including 285, 320 and 888 CIP requests. Emulated PLC time totaled 1.715, 2.417 and 4.638 seconds. One-minute host load moved from 6.01 to 5.75 to 5.15. The emulator used 483,505 of 524,288 DINTs. The original paced repeat at `aec8712` was 3.40 updates/s.

Four additional movement runs put the previous project first and last at 35.29 and 31.63 updates/s. The new project ran in the middle at 38.82 and 38.49. Its pooled rate was 15.88% higher, but the large variation between runs makes that an unreliable estimate for the hardware. Host load ranged from 5.37 to 6.96. All six runs matched the model and reported zero major or minor faults.

### Physical L61 with mode-specific deadlines

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Movement | 76 | 2 | 150.24 | 211.51 | 173.59 | 8 | 5.614 | 5.318 |
| Movement repeat | 76 | 2 | 148.76 | 211.62 | 176.40 | 8 | 5.519 | 5.228 |
| Long run | 236 | 2 | 125.21 | 206.92 | 149.64 | 7 | 7.084 | 5.163 |

The physical 1756-L61/B running 20.12.79 completed all 152 movement commands faster on the PLC than the [previous build](#physical-l61-with-shared-register-operations). Controller time fell 1.96% and 1.80% to 11.726 and 11.728 seconds. The bridge took 13.538 and 13.771 seconds including 652 and 691 CIP requests. Pooled throughput rose 2.39% from 5.44 to **5.57 updates/s**, with 5.27 changes of picture per second.

The long interval took 33.316 seconds including 26.953 seconds of PLC time and 1,811 CIP requests. Throughput rose 0.39%. On the 160 inputs beyond training the PLC saved 1.73%, but the full round trip took 0.83% longer. The final 51 commands changed no pixels. Through the last change at update 268, the game ran at **6.30 updates/s and 5.86 picture changes/s**. For the 109 inputs beyond training through that change, the rates were 7.00 and 6.42 respectively.

All 480 commands matched the model on program counter, blocks, scans, display bytes and raster. Both runs reported zero major or minor faults. User memory fell by 484 DINTs to 482,343 of 524,288. One-minute host load went from 5.41 to 4.17 to 3.81. Startup took 31.927 seconds including attachment and 30.274 seconds after reset.

Movement averaged 154.3 ms on the PLC and another 25.4 ms over the link. At that overhead, 10 updates/s would allow 74.6 ms of controller time and 20 would allow 24.6 ms. The controller still needs to do the same guest work in less than half its current time to reach the first target.

### Checking the deadlines

An offline comparison with the previous runtime covered 365,200 combinations of LCD state, sprite penalty, line position, interrupt enables and timer settings. The VBlank shortcut matched at all 136,800 VBlank cases. Another 120,576 checks compared the previous wait loop with the direct calculation across all 256 register values, 4–160 remaining DMA bytes and three positions in the line. The register, transfer and memory results agreed.

The two builds matched the four-dot reference on elapsed guest time, CPU and device state, memory and raster across 320 banked and 733 flat cartridge updates. The dispatch counts by bank and handler type, scheduling slots and scans matched at every boundary. All 66 selected Mooneye tests, DMG Acid2 and the seven 600-update homebrew replays passed. All seven ACD round trips preserved the expected routines and data.

### Why the sprite cache still stops early

A separate offline trial extended instruction groups when the sprite coverage mask ruled out any more hits on the current line. Predicting the end of drawing required additional checks on timed video reads. The 32 KiB gameplay sample fell from 480 scans to 413 and used 1.79% fewer statements. On the 64 KiB movement replay, scans fell from 176 to 172 but statement count rose 0.60% and the largest scan grew to 32,561 statements. The measured projects kept the conservative deadline during sprite search.

### Sharing byte-identical sequences across ROM addresses

In the 64 KiB build, 126 of the 128 selected blocks contained at least two instructions. These represented 113 distinct sequences when the start address was ignored. An offline compiler trial selected distinct sequences first, then mapped identical runs of bytes to a common handler. It advanced the program counter relative to the calling address and rejected any match that would fetch across a bank boundary. It kept the original fallback plan at each address.

The 128 handlers covered 256 entry addresses. acd_go compiled 12,230 ST instructions and translated 15,033 operands. Compared with the mode-specific scheduler alone, movement used 111,694 dispatches instead of 113,798. Model statements fell 6.49% at startup, 0.38% during movement, 0.58% beyond training and 0.96% in the 32 KiB gameplay sample. Both replays passed the four-dot comparison. The number of scans stayed the same. The trial passed an ACD round trip. Hardware and paced emulator measurements above exclude this experiment.

## Sharing compiled blocks across banks

When a game has several copies of the same loop, [one compiled handler](design.md#clocked-rom-blocks) can run them all. The compiler now adds the training scores of all copies before choosing which blocks to compile. On this 64 KiB cartridge, 128 handlers covered 291 addresses. Raising the budget to 176 covered 344 addresses. One handler served 27 addresses.

To separate the effect of sharing from the larger budget, I ran both sizes with and without sharing. The numbers below count statements executed in the offline model. The two columns without sharing use `008c83e`.

| Replay | Separate, 128 | Shared, 128 | Separate, 176 | Shared, 176 |
|---|---:|---:|---:|---:|
| 64 KiB startup, 0–83 | 6,990,691 | 6,533,191 | 6,956,856 | 6,475,071 |
| 64 KiB movement, 84–159 | 3,247,032 | 3,228,645 | 3,192,489 | 3,171,024 |
| 64 KiB beyond training, 160–319 | 4,257,838 | 4,229,077 | 4,194,010 | 4,162,629 |
| 32 KiB gameplay, 560–719 | 4,275,888 | 4,242,452 | 4,132,899 | 4,106,016 |

At 176 blocks, sharing alone saved 6.93% at startup and 0.67% during movement. Most of the 2.34% movement saving over the previous 128-block build came from the larger budget. The 32 KiB gameplay sample used 3.97% fewer statements than its original 128-block build.

Only `GbEntry` and `ExecuteBlock` changed in the L5X. With sharing at 128 blocks, acd_go compiled 12,204 ST instructions and translated 15,003 operands, down from 12,580 and 15,416. At 176 shared blocks it compiled 13,658 instructions and translated 16,720 operands. Both builds passed the ACD round trip without warnings or dangling references. Studio 20.01 opened and exported the 176-block project.

The live comparisons below use **176 shared blocks** against the [previous 128-block project](#choosing-the-next-deadline-by-lcd-mode). To reproduce them, use the [same commands and inputs](#reproducing-the-comparison) and change every `--hot-blocks 128` to `--hot-blocks 176` for the new build. Keep `--train 159`. The last 160 updates never enter training.

### Paced L61 with shared blocks

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Movement | 76 | 2 | 22.31 | 32.80 | 25.91 | 3 | 37.354 | 35.388 |
| Movement repeat | 76 | 2 | 23.26 | 33.74 | 26.58 | 3 | 36.021 | 34.125 |
| Long run | 236 | 2 | 19.11 | 32.02 | 21.98 | 3 | 46.642 | 33.993 |

The bridge took 2.035, 2.110 and 5.060 seconds including 300, 300 and 885 CIP requests. Emulated PLC time totaled 1.760, 1.835 and 4.252 seconds. One-minute host load went from 3.56 to 3.32 to 3.33. The project used 505,035 of 524,288 user-memory DINTs. The original paced repeat at `aec8712` ran at 3.40 updates/s.

I also ran the previous project first and last, with two runs of the new project in between. Movement ran at 40.09, 41.67, 41.68 and 40.91 updates/s in that order. The pooled gain was 2.91%. Host load ranged from 2.85 to 3.20. The difference between sessions was larger than this gain. All six runs matched the model and reported zero major and minor faults.

### Physical L61 with shared blocks

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Movement | 76 | 2 | 147.88 | 208.69 | 175.23 | 8 | 5.570 | 5.277 |
| Movement repeat | 76 | 2 | 147.84 | 208.81 | 172.60 | 8 | 5.692 | 5.392 |
| Long run | 236 | 2 | 123.70 | 204.20 | 144.24 | 7 | 7.393 | 5.388 |

The physical 1756-L61/B on 20.12.79 ran 147 of the 152 movement commands faster on the PLC. Across both runs, controller time fell 1.23% and throughput over CIP rose 1.16% from 5.57 to **5.63 updates/s**, with **5.33 picture changes/s**. The controller averaged 152.4 ms per update and the bridge added 25.2 ms. At that overhead, the PLC would have 74.8 ms to reach 10 updates/s and 24.8 ms to reach 20.

Controller time was consistent at 11.578 and 11.589 seconds. The bridge took 13.644 and 13.353 seconds including 705 and 679 CIP requests. The first run was 0.78% slower end to end than the previous build, while the repeat was 3.13% faster. Startup took 30.580 seconds with attachment and 28.796 seconds after reset.

The long interval took 31.924 seconds including 26.622 seconds on the PLC and 1,736 CIP requests. Throughput rose 4.36%, with much of that gain outside the PLC. The last 51 commands produced no visible change. Through the last change at update 268, the rates were **6.54 updates/s and 6.08 picture changes/s**. For the 109 commands beyond training through that change, they were 7.29 and 6.69 respectively.

All 480 commands matched the model on program counter, blocks, scans, graphics bytes and raster. Both runs reported zero major or minor faults. One-minute host load went from 2.60 to 2.43 to 2.57. The larger build used 503,873 of 524,288 DINTs, an increase of 21,530. That leaves only 20,415 DINTs free on this controller. Check the size of each cartridge project before choosing the larger budget.

### Checking the shared handlers

All 65,536 entry words kept their original fallback plan and stack check. At every shared address the decoded operations, operands and durations matched the selected block. Another 15,768 comparisons started from randomized CPU and device states, 24 at each of 344 banked and 313 flat cartridge addresses. All matched the four-dot model. Regression tests cover overlapping matches, bank boundaries, relative branches and an absolute branch that forms a loop at only one address.

The banked and flat replays matched the four-dot reference for 320 and 733 updates respectively, including guest time, CPU, devices, memory and raster. Movement fell from 113,798 to 106,239 handler calls. The largest scan fell from 31,842 to 31,001 model statements. Scheduler slots rose from 19,132 to 19,199, with the same 176 scans and 5,337,024 dots. The long interval used 528 scans for 16,572,864 dots in both builds.

All 66 selected Mooneye tests and DMG Acid2 passed. Each of seven homebrew games passed a 600-update replay and an ACD round trip. None needed additional scans.

### Where the next gain could come from

An offline count split the 3,171,024 movement statements by the part of the runtime that executed them. The 106,239 trips through the ROM dispatcher spent 745,837 statements (23.5%) on the loop itself, including the bank lookup, stack and store checks and duration update. The trained handlers ran 541,897 statements, ordinary instructions ran 418,532 and stack transfers ran 260,922. The remaining 1,203,836 ran outside the dispatch loop. These counts give each statement equal weight. They exclude the cost of searching CASE labels on the L61.

The movement replay contained 95,577 transitions between handlers within the same execution window. The 16 most common pairs of physical ROM addresses accounted for 12,024 transitions. One option is to check which of those pairs can safely run together. That could save both the second lookup and the checks between them. A branch, a pending store or a device event can still require a return to the dispatcher.

### Measuring CASE searches

Use `--case-cost` with `tools.idle_cost` to see how far the PLC might search through the two CASE statements in the ROM dispatcher. It requires `--rom-aot` and `--hot-blocks`. To reproduce the control measurement, use the [same cartridge and input setup](#reproducing-the-comparison) and run this command.

```sh
python3 -m tools.idle_cost --profile profiles/l61-v20-live.json --rom "$rom" \
  --rom-aot --buttons "$keys" --hot-blocks 176 --train 159 \
  --scan-ir --dispatch --case-cost
```

Every update has a `case_labels` field with separate totals for `row` and `column`. For example, the third row and the second column add three and two respectively. The counters use the order of the emitted labels and start over on the next update. The estimate assumes a linear search. It excludes other CASE statements, adds nothing to the statement count and leaves the generated PLC program unchanged.

| Control interval | Row labels | Column labels | Total |
|---|---:|---:|---:|
| 64 KiB movement, 84–159 | 623,469 | 471,843 | 1,095,312 |
| 64 KiB beyond training, 160–319 | 682,653 | 530,894 | 1,213,547 |
| 32 KiB gameplay, 560–719 | 768,813 | 526,621 | 1,295,434 |

An independent count from the selected handlers agreed on all three totals. With the option on, all 320 banked and 733 flat updates produced the same results as before, including the statement count in every scan. The banked controller project was byte-for-byte identical.

## Experiment with separate stack rows

The [control project](#sharing-compiled-blocks-across-banks) tested the stack flag on every trip through the dispatcher, even for register loads and arithmetic. On the movement replay, just 20,931 of 106,239 handlers needed one. The experimental [dispatcher](design.md#clocked-rom-blocks) grouped the stack operations in two rows. Only those rows checked the stack pointer. The PLC still checked it before committing a pending write.

The control used the [comparison commands](#reproducing-the-comparison) with `--hot-blocks 176` throughout at `a24f324`. The trial moved `LD A,(HL+)` into the last free slot in the row that reads through HL. That freed enough room to group all stack transfers into two of the 16 ordinary rows. Both advanced the PC by one byte. A three-byte call advanced two more before saving its return address. Add `--scan-ir --dispatch` to the cost command. Both projects used the same training inputs and selected the same 176 blocks covering 344 physical addresses.

| Replay | Model statements before | After | Reduction | Scans in both |
|---|---:|---:|---:|---:|
| 64 KiB startup, 0–83 | 6,475,071 | 6,240,538 | 3.62% | 423 |
| 64 KiB movement, 84–159 | 3,171,024 | 3,070,160 | 3.18% | 176 |
| 64 KiB beyond training, 160–319 | 4,162,629 | 4,052,019 | 2.66% | 352 |
| 32 KiB gameplay, 560–719 | 4,106,016 | 4,003,700 | 2.49% | 480 |

The check for a pending write appeared in all 27 rows. Only one row ran per dispatch. In the controller export, only `ExecuteBlock` and `GbEntry` changed. Of the 65,536 table entries, 61,503 changed selector. All kept their original single-instruction plan, block flag, stack flag and duration. acd_go compiled 13,813 ST instructions and translated 16,878 operands, up 155 and 158. The ACD round trip had no warnings or dangling references. Studio 20.01 opened and exported the project.

### Paced L61 with separate stack rows

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Movement | 76 | 2 | 20.89 | 29.05 | 23.79 | 3 | 40.802 | 38.654 |
| Movement repeat | 76 | 2 | 20.59 | 29.67 | 23.71 | 3 | 41.511 | 39.326 |
| Long run | 236 | 2 | 16.69 | 28.33 | 19.73 | 3 | 53.729 | 39.158 |

The three intervals took 1.863, 1.831 and 4.392 seconds over CIP, including 292, 285 and 844 requests. Emulated PLC time totaled 1.623, 1.600 and 3.696 seconds. One-minute host load moved from 4.95 to 4.73 to 4.30. The project used 507,714 of 524,288 user-memory DINTs. The original paced repeat at `aec8712` ran at 3.40 updates/s.

In four more runs, the control went first and last at 40.47 and 33.29 updates/s. The candidate ran in between at 40.71 and 40.12. The second control overlapped another CPU-intensive replay. Its slowdown explains most of the apparent 10.61% pooled improvement. Host load ranged from 3.95 to 4.88. All six runs matched the model with zero major or minor faults.

### Physical L61 with separate stack rows

| Run | Inputs | Scans | PLC ms | p95 PLC ms | Bridge ms | Calls | Updates/s | Changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Movement | 76 | 2 | 149.28 | 209.48 | 168.13 | 8 | 5.741 | 5.439 |
| Movement repeat | 76 | 2 | 148.53 | 208.81 | 173.43 | 8 | 5.589 | 5.295 |
| Long run | 236 | 2 | 125.09 | 204.19 | 148.21 | 8 | 7.348 | 5.355 |

**The project kept the original dispatcher.** The L61/B running 20.12.79 needed 0.52% and 0.38% more controller time in the movement runs. Mean PLC time rose from 152.41 to 153.10 ms. The bridge added 23.45 ms on average. While pooled movement rose from 5.63 to 5.66 updates/s, the link varied more than that between runs. The long run was 0.60% slower overall and 0.38% slower on the PLC. User memory grew by 2,679 DINTs to 506,552 of 524,288.

The bridge took 13.238, 13.597 and 32.118 seconds including 685, 729 and 1,809 requests. PLC time totaled 11.638, 11.633 and 26.723 seconds. One-minute host load moved from 3.25 to 2.82 to 2.30. The long run ended with 51 unchanged pictures. Through the last change at update 268 the rates were 6.48 updates/s and 6.03 picture changes/s. For the 109 commands beyond training through that change they were 7.29 and 6.69. All 480 commands matched the model on program counter, blocks, scans, graphics bytes and raster with zero major and minor faults.

One cost the statement count missed was the search for CASE labels. On movement, the estimated comparisons for admitted handlers rose from 1,095,312 to 1,110,715. Another 1,436 attempts searched the outer CASE before a guard stopped execution, adding 8,737 more comparisons. These estimates assume a linear search. They do not isolate the cause of the hardware slowdown.

### Checking the new layout

The trial profiler recorded a visit after both the stack and pending write checks succeeded, while the program counter still pointed at the instruction. The banked and flat replays matched the previous project at every update on dispatch counts by bank and type, scheduling slots, scans and guest time. Movement still took 5,337,024 dots and the long sample took 16,572,864 dots.

A separate check ran all 239 ordinary opcodes after a store with ten stack pointer positions and four destination addresses on both cartridge sizes. The 19,120 cases matched the four-dot reference on CPU and device state, memory and raster. Rejected successors received no profiling credit. The tests also cover conditional call return addresses and an unsafe stack pointer following a pending store.

All 66 selected Mooneye tests and DMG Acid2 passed. Seven homebrew games matched their original 600-update replays, including the number of scans. Their ACD round trips passed. All 234 Python tests, Go race tests, Go vet and the viewer test passed.

### Other layouts tested offline

One trial compiled a final stack transfer into a preceding block if no earlier instruction in that block could change SP. It saved 0.16% of model statements during movement but increased scans from 176 to 183. A second trial kept some mixed rows and tested the stack flag only in those rows. It saved 2.74% during movement and 2.13% on the flat gameplay sample. Separate rows saved more work on both cartridges.


### Does a larger budget help?

I replayed the same inputs in the offline model with five budgets. Every run matched the four-dot reference on elapsed time and boundary state. The table counts movement on the banked cartridge and updates 560–719 on the flat one. CASE labels are the sum of the positions of both labels for each admitted handler, assuming a linear search.

| Blocks | Banked statements | Banked scans | Admitted CASE labels | Flat statements |
|---|---:|---:|---:|---:|
| 176 | 3,070,160 | 176 | 1,110,715 | 4,003,700 |
| 192 | 3,051,786 | 177 | 1,111,552 | 3,986,199 |
| 208 | 3,041,416 | 177 | 1,134,931 | 3,955,526 |
| 224 | 3,026,139 | 177 | 1,147,666 | 3,940,235 |
| 256 | 2,993,650 | 177 | 1,148,598 | 3,898,603 |

Increasing the budget from 176 to 256 saved 2.49% of movement statements but increased estimated label comparisons by 3.41%. Only the 176-block candidate was downloaded to the controller.

## Using unvisited CASE slots

I repeated the [176-block comparison](#sharing-compiled-blocks-across-banks) with one change to handler placement. A handler with no visits during training can give up its slot to a busier handler. The first few labels in a later row may be cheaper to reach than the last labels in an earlier row. The compiler keeps the row setup, the special HL row and the length of the final row intact.

On the 64 KiB replay, estimated label comparisons dropped from 1,095,312 to 1,074,859 during movement (1.87%) and from 1,213,547 to 1,188,009 over the following 160 commands (2.10%). The 32 KiB replay saw a 2.15% reduction on commands 560–719. Both builds matched the four-dot reference. All 1,053 records agreed on every field except the search counts. The movement run still needed 3,171,024 model statements, 176 scans and 5,337,024 guest dots.

I also tried giving later inputs more weight. That helped movement at the expense of startup on both cartridges, so the training counts still include every observed dispatch equally.

Studio 20.01 exported and downloaded the project to an emulated L61/B on 20.12.79. The instruction count stayed at 13,658. Memory use increased from 505,035 to 505,158 DINTs in the 524,288-DINT pool.

| Replay | Commands | Scans | PLC time | Bridge time | CIP requests | Updates/s | Pixel changes/s |
|---|---:|---:|---:|---:|---:|---:|---:|
| Movement | 76 | 176 | 1.777 s | 2.092 s | 312 | 36.33 | 34.42 |
| Movement repeat | 76 | 176 | 1.598 s | 1.850 s | 288 | 41.08 | 38.92 |
| Longer replay including the repeat | 236 | 528 | 3.772 s | 4.569 s | 856 | 51.65 | 37.65 |

In a separate comparison I ran the previous project first and last, with the new one twice in between. The four movement rates were 38.78, 41.72, 41.10 and 41.66 completed commands/s. Both versions executed 352 scans for 152 commands. The previous build used 3.261 s of PLC time and 3.784 s over the bridge with 589 requests. The new build used 3.169 s and 3.671 s with 569 requests. The two pooled rates were 40.17 and 41.41 updates/s. The individual runs overlap, so the repeatable benefit so far is fewer comparisons. One-minute host load ranged from 2.93 to 3.87.

All six runs matched the model on command, PC, blocks, scans, display and raster. No major or minor faults were reported. The 66 selected Mooneye tests, DMG Acid2 and seven 600-update clocked homebrew replays passed. The physical L61 was running a different cartridge, so the [previous hardware measurement](#physical-l61-with-shared-blocks) still stands. Emulator rates depend heavily on host load and do not establish the hardware target.

## Runtime divider regression

A private test cartridge sampled DIV repeatedly during a single update. Previously, all five samples returned the same byte even when thousands of instructions separated them. The opening sequence repeated one selection three times. Advancing DIV during execution lets the cartridge use its own selection logic. There is no random seed or cartridge-specific hook in the runtime.

Run `python3 -m unittest tests.test_runtime tests.test_aot` to exercise the original synthetic fixtures. One writes DIV, takes two close samples, executes 64 NOPs and samples again before the first yield. It expects 0, 0 and 1 with both one and sixteen blocks per scan. Other tests cross a divider edge inside one translated section, compare direct and indirect reads, check taken and untaken branches, and cover interrupt entry, a reset partway through a frame and the collapsed DMA wait.

The 384-section test build matched 13,824 randomized comparisons with the instruction dispatcher. A 725-update replay and a separate 1,600-update replay matched the model on the paced L61 emulator. Moving the final Start press by zero through nine updates in the offline model produced ten distinct opening triples on this input path. Individual pieces can still repeat.

## Runtime performance

A dedicated 1756-L61/B running 20.12.79 executed the same 725-update input replay on three builds of a private 32 KiB cartridge. RSLogix 20.01 exported each project and the online routines were checked after download. All runs matched the interpreter's program counter, block count, scan count, and display bytes at every update. The final 64 KiB memory images matched. Controller major, minor and guest faults were zero.

The table uses gameplay updates 560 through 719, indexed from zero. PLC time comes from the controller clock. Link time includes PLC execution, CIP calls and the local Go client through receipt of a complete response. Throughput is the reciprocal of mean link time. It excludes the reference model, browser rendering and pacing. The p95 uses nearest rank.

| Build | Compiled ST instructions | Median PLC | p95 PLC | Median link | Median CIP calls | Updates/s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Original runtime | 3,290 | 160.92 ms | 206.66 ms | 186.77 ms | 18 | 5.15 |
| Grouped opcodes, reduced bus checks and scan accounting | 3,358 | 56.61 ms | 81.23 ms | 77.87 ms | 9 | 12.26 |
| Grouped runtime plus translated sections | 7,122 | 36.43 ms | 57.72 ms | 58.87 ms | 6 | 16.12 |

The build used the first 620 updates to select 123 sections with a budget of 128. For the subsequent 100 updates outside that profile, median PLC time was 36.27 ms and link throughput was 16.77 updates/s. The translated build still spent 0.93–1.61 seconds on each of four transitions with full display refreshes. A separate 100-update live test in headless Chrome at the default 30 FPS target averaged 16.15 canvas draws per second. Its frames also matched the model. Both optimized builds passed separate 725- and 1,600-update runs on the paced emulator. These results describe one workload. The project files and cartridge stay private.

### Live CIP performance

With the same translated project, controller and firmware, four 725-update replays alternated the standard client and `--fast-cip`. Expected frames were computed before timing so the client could request successive updates immediately. All program counters, block and scan counts, display bytes and packet change counts matched. The 160-update gameplay sample uses the same indices as above. Overhead is the per-update difference between link time and PLC time.

| Client | Attach incl. ROM verification | Median overhead | Median CIP calls | Link updates/s |
| --- | ---: | ---: | ---: | ---: |
| Standard, first run | 4.24 s | 26.25 ms | 6 | 15.23 |
| Fast, first run | 1.47 s | 14.00 ms | 2 | 18.63 |
| Standard, second run | 4.08 s | 25.54 ms | 6 | 15.24 |
| Fast, second run | 1.32 s | 13.02 ms | 2 | 18.78 |

A separate headless Chrome test played the same next 100 inputs after each of the last three runs, targeting 30 FPS. Measured canvas draw rates were 19.58, 15.54 and 19.63 FPS respectively. Median link overhead in those browser runs was 10.71, 23.97 and 10.13 ms. Each test verified the full guest memory before play and matched all 100 displayed frames to the reference. This is a dedicated single-writer lab test. Other networks and controller workloads can change the benefit. See [fast CIP mode](design.md#fast-cip-mode) for the command sampling tradeoff and connection usage.

### Broader runtime translation

The next build kept the same L61, firmware, scan budget, input sequence and fast CIP client. It used `--runtime --hot-blocks 384`, including frequently executed single instructions. The selection used reset and 619 input masks. On the next 100 updates, the estimated share of guest steps in translated sections rose from 68.06% to 96.62% (114,218 of 118,212 steps). The other steps used the interpreter. To measure a new workload with [the offline coverage tool](../tools/runtime_cost.py), pass the full input sequence to `--buttons` and the number of training masks to `--train`. The automatic reset step is excluded from that count.

The table compares the two earlier fast CIP runs with a fresh download and a reset of the larger project. PLC and link metrics use updates 560–719. Browser metrics use 100 additional draws after each 725-update replay, holding Down at the 30 FPS setting. Draw p95 is the nearest-rank gap between successive canvas draws.

| Project and run | Median PLC | p95 PLC | Link updates/s | Browser FPS | Draw p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 123 sections, first | 35.09 ms | 57.80 ms | 18.63 | 19.58 | 68.5 ms |
| 123 sections, second | 35.20 ms | 57.61 ms | 18.78 | 19.63 | 72.4 ms |
| 384 sections, fresh | 21.93 ms | 34.25 ms | 25.38 | 26.33 | 47.5 ms |
| 384 sections, reset | 21.86 ms | 34.53 ms | 25.38 | 25.94 | 47.4 ms |

The median CIP call count stayed at two. The four full display refreshes outside the gameplay sample still took 0.51–1.12 seconds each over the link. The larger build increased compiled ST instructions from 7,122 to 13,116. Raw free counts in the second CIP memory pool fell from 277,905 to 172,841 out of 524,288. The first pool was unchanged.

The offline comparison checked each translated section with 36 randomized starting states. The generated project passed a Studio export comparison and 725- and 1,600-update emulator replays. Both hardware replays matched the reference PC, scan counts, block counts, display bytes and final 64 KiB memory image. All 200 browser frames matched the reference pixels and execution counts. No guest or controller faults were observed.

### Live controller profile

The optional [L61/B live profile](../profiles/l61-v20-live.json) changes only the system overhead time slice, from 20% to 50%, retaining unused time sharing. The ACD round trip, Studio export and online project all preserved both settings. The project used the same 384 sections, firmware, cartridge, 16-block scan limit and fast CIP client as above. It passed the 725- and 1,600-update emulator replays before download.

Hardware timing follows the same 160-update link sample and subsequent 100 Chrome draws at a 30 FPS target. Overhead is the median of link time minus PLC time in the 160-update sample. The updated viewer caches decoded tiles, indexes objects by scan line and reuses the loopback HTTP connection. Each input still has to match the displayed command.

| Profile and viewer | Median PLC | Median overhead | Link updates/s | Browser FPS | Draw p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 20%, original, first | 21.93 ms | 14.93 ms | 25.38 | 26.33 | 47.5 ms |
| 20%, original, reset | 21.86 ms | 14.83 ms | 25.38 | 25.94 | 47.4 ms |
| 50%, original | 22.52 ms | 13.21 ms | 25.29 | 23.94 | 59.8 ms |
| 50%, updated, first | 22.52 ms | 9.01 ms | 28.67 | 28.54 | 47.7 ms |
| 50%, updated, reset | 22.51 ms | 12.71 ms | 23.22 | 26.30 | 50.9 ms |

Host load varied substantially. The link sample runs without a browser, so changes in that column cannot be attributed to rendering. The 50% profile reduced median communication overhead in these runs and increased PLC execution time slightly. It did not sustain 30 FPS. The 20% default remains available without a profile. On each hardware run, the 725 updates matched the interpreter, the final 64 KiB snapshot matched the baseline and all 100 subsequent draws matched the original renderer. No guest or controller faults were reported.

Two additional 1,250-update replays swept the first video poll timing. On the 50% project, among gameplay updates with 141–149 blocks, the first read succeeded 92% of the time with a 5 ms lead and 62% with a 6 ms lead. Earlier polls often needed a retry. Alternating the original retry delay with a shorter delay in eight-command groups gave similar mean link overhead (9.79 and 9.81 ms after discarding the initial command). The 425 updates ended with identical memory. The viewer retains the original poll timing and command guard.

### Chaining translated sections

This comparison uses the divider-aware runtime at `a922a9d` as its baseline. The private cartridge, 619 training inputs, 384-section budget, 50% L61 profile and fast CIP client stayed fixed. The new build links frequent paths, combines repeated register-pair operations and shortens common memory accesses. The measurements cover all three changes together.

On updates 620–719, outside the training inputs, the previous build made 41,372 trips through the main dispatcher, including 3,970 interpreted steps. An initial chaining experiment cut those trips to 23,910 but increased interpreted steps to 8,876. It averaged 28.01 and 27.75 FPS in Chrome. Training with the scan budget reduced interpreted steps to 4,321 and total trips to 22,457. The 384 sections formed 206 entry points. Compiled ST increased from 14,259 to 14,670 instructions. Free counts in the second controller memory pool fell from 137,631 to 131,906 out of 524,288.

The hardware sample uses updates 560–719. Chrome then held Down for 100 more updates after the 725-update replay. The first three browser runs targeted 30 FPS. The last used the 60 FPS setting to measure headroom.

| Build | Median PLC | p95 PLC | Link updates/s | Browser FPS | Draw p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Previous build | 24.96 ms | 39.65 ms | 26.25 | 26.22 | 46.4 ms |
| Chained, fresh download | 22.42 ms | 35.98 ms | 28.37 | 28.88 | 46.1 ms |
| Chained, reset | 22.38 ms | 36.68 ms | 28.31 | 23.75 | 77.4 ms |
| Chained, 60 FPS setting | 22.48 ms | 36.41 ms | 28.34 | 29.75 | 42.2 ms |

Median PLC time fell by about 10% in all three runs. The median CIP call count stayed at two. On the 99 intervals between Chrome draws, the fresh and reset runs averaged 23.06 and 23.03 ms of PLC execution respectively. The rest of the interval averaged 11.56 and 19.08 ms, including the link, viewer and pacing. The browser did not sustain 30 FPS.

The offline checks compared all 384 sections and 206 chain entries against the interpreter with 36 randomized starting states each. The project passed Studio 20.01 export verification and 725- and 1,600-update replays on the paced emulator. The online routines matched after download. On the physical L61, every replay matched the reference PC, block count, scan count, display data and final 64 KiB snapshot. All 400 browser draws matched the expected pixels. No guest, major or minor controller faults were reported.

### Whole ROM translation

The experimental `--runtime --rom-aot` build uses the same private cartridge, 384 profiled sections, training sequence and L61 live profile as the chaining experiment. The compiler built 4,140 distinct plans and 295 ST bodies including the invalid instruction case. The two private tables occupy 82,096 bytes. Removing the separate 131,072-byte ROM array reduced array payload by 48,976 bytes. Compiled ST increased from 14,670 to 14,836 instructions. Actual controller memory usage remains unmeasured.

On updates 620–719, the model counted 111,291 guest steps in profiled sections, 4,121 table-driven ROM steps and 200 interrupt or DMA service steps. No ROM opcode fell back to the guest decoder. Each table-driven instruction still requires a lookup and a dispatch. Median gameplay time on the paced emulator was 4.44 ms versus 4.19 ms for the earlier build on updates 560–719. These are individual emulator runs. The physical L61 has not been tested with this option.

Checks used all 32,768 possible starting addresses with four randomized register and memory configurations each. Offline replays of 725 and 1,600 updates matched the interpreter with and without the profiled paths. The combined build passed the ACD round trip and Studio 20.01 export comparison, including every word of both tables and the initialized guest memory. Both replays matched on the paced L61 emulator. Separate 725-update runs from startup and after reset matched the full 65,536-byte guest image over CIP. No guest or controller faults were reported.

Run `python3 -m unittest tests.test_romcode` for the public fixtures. They cover all base and CB encodings, overlapping entry points, relative branches, a computed jump, invalid and truncated entries, interrupts, timing and the generated memory layout.

### ROM dispatch and scan boundaries

The revised ROM build fits sections to the remaining scan budget, links up to eight sections across guarded work RAM writes and uses a balanced comparison tree for shared ST bodies. All three builds used the same private input sequence, L61 live profile and 384-section limit. The default build reproduced the original L5X byte for byte.

Each build ran three times from a restored, paced emulated L61. The order rotated each round. The table shows the median of the three per-run statistics from controller `FrameUs` over updates 560–719. The last column restricts the timing to the 100 updates after training.

| Build | Gameplay median | Gameplay p95 | Held-out median |
| --- | ---: | ---: | ---: |
| Default hot blocks (`04c07d5`) | 4.131 ms | 7.561 ms | 4.087 ms |
| Original ROM tables (`b6cc36e`) | 4.342 ms | 8.375 ms | 4.245 ms |
| Revised ROM tables | 4.157 ms | 8.496 ms | 4.092 ms |

The revised build reduced median gameplay time by 4.3% against the original tables. The default build retained the lowest p95. Ranking updates by their median time across the three revised runs, the slowest eight updates accounted for 22.5% of all table lookups. They also needed more guest instructions, with a median of 2,043 versus 1,131 for the other 152 updates. These are emulator timings. Physical L61 performance remains unmeasured for both ROM builds.

On updates 620–719, the revised build executed the same 115,412 guest instructions with 16,756 dispatches instead of 22,257. Table lookups fell from 4,121 to 3,659. Interrupt and DMA services remained at 200. The tables stayed at 82,096 bytes and compiled ST grew from 14,836 to 15,347 instructions. The longer 1,600-update replay showed the tradeoff. Total ROM dispatches fell from 296,543 to 243,548, but table lookups rose from 59,041 to 60,336.

The revised project passed ACD round trip and Studio export checks. Both the 725- and 1,600-update replays matched the reference, with zero major or minor faults. Fresh startup and reset each matched all 65,536 guest bytes over CIP. Offline checks covered all ROM entry offsets in four randomized states and compared profiled execution and dispatch counts for Orbit, Orbit Tall and Frost at one and 16 blocks per scan. Run `python3 -m unittest tests.test_romperf tests.test_aot tests.test_romcode` for the public regression tests.

### Direct entry into chains

The ROM build now provides standalone copies of frequently revisited sections inside chains. It also delays assignments until a link fails when the successor would overwrite them, and skips the address test on the hot path when there is no pending write. The default build produced the same L5X byte for byte.

On the private cartridge with 384 selected sections, the compiler added 46 direct entries. The held-out 100 updates used them 629 times. Table lookups fell from 3,659 to 2,203 and total ROM dispatches from 16,756 to 15,631 for the same 115,412 guest instructions. On the full 1,600-update replay, lookups fell from 60,336 to 48,139. The tables still occupied 82,096 bytes. Compiled ST grew from 15,347 to 17,269 instructions. Controller memory usage needs a separate measurement.

With the same new entries and inputs, enabling deferred assignments saved 63,506 scalar writes in the offline model over those 100 updates. These included 24,154 writes each to the span and fault PC, 8,980 to the guest PC and 3,830 to carry and subtract/half-carry state. These counts describe the generated operations before Studio compilation.

Each build ran three times on a paced L61 emulator, rotating the order and restoring a fresh checkpoint each time. Values below are medians of per-run controller timing statistics. Gameplay covers updates 560–719 and the held-out set covers 620–719.

| Build | Gameplay median | Gameplay p95 | Held-out median |
| --- | ---: | ---: | ---: |
| Default hot blocks (`04c07d5`) | 4.273 ms | 7.947 ms | 4.189 ms |
| Previous ROM build (`cc0b78b`) | 4.170 ms | 7.993 ms | 4.108 ms |
| Direct entries and deferred assignments | 3.880 ms | 8.527 ms | 3.771 ms |

Against the previous ROM build the gameplay median fell 7.0% and the held-out median fell 8.2%. Comparing the median time at each individual gameplay update, 137 of 160 updates ran faster. The gameplay p95 rose 6.7%. The new run medians ranged from 3.814 to 4.146 ms, so the aggregate improvement should be treated as an emulator estimate. The ROM path remains opt-in. The [physical L61 comparison](#physical-l61-rom-profile) below measures a larger ROM build.

The ACD round trip and Studio 20.01 export passed. The 725- and 1,600-update replays matched without controller faults. Full guest memory matched over CIP after startup and reset. Offline testing compared all 211 entry points with and without deferred assignments in 128 states each. Orbit, Orbit Tall and Frost also matched at one and 16 blocks per scan. The public tests include a scan boundary inside a loop, every accumulator value across two comparisons and guards with live flag or memory dependencies.

### Larger ROM profiles

The 576-section build uses the same private cartridge, first 619 inputs and L61 live profile as the 384-section ROM build at `ed76e05`. Only the larger profile uses the wider, frequency-ordered CASE leaves. Both earlier 384-section L5X files regenerated byte for byte, with and without `--rom-aot`.

The eight slowest updates from the prior 384-section experiment were selected before testing this change. On those updates the offline model counted 827 table lookups instead of 1,649 and 3,380 ROM dispatches instead of 4,100. The other 152 gameplay updates needed 2,759 table lookups instead of 3,987. Across the 1,600-update replay the count fell from 48,139 to 37,668. Compiled ST grew from 17,269 to 21,840 instructions. Both builds used 82,096 bytes of ROM tables. The instruction count does not measure total PLC memory use.

Each project ran four 725-update replays from fresh checkpoints on a paced L61 v20.12.79 emulator, alternating the order between pairs. Two runs of each build also replayed a different 1,600-update sequence after reset. The table shows the median of each per-run statistic from controller `FrameUs`, with nearest-rank percentiles. Gameplay covers updates 560–719. The last 100 of those updates are outside training. The alternate replay covers updates 620–1349.

| Sample | 384 median | 576 median | 384 p95 | 576 p95 | 384 p99 | 576 p99 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Gameplay | 4.001 ms | 3.838 ms | 8.672 ms | 6.765 ms | 12.707 ms | 10.431 ms |
| Held-out gameplay | 3.908 ms | 3.768 ms | 6.037 ms | 5.238 ms | 7.386 ms | 6.355 ms |
| Alternate replay | 4.114 ms | 4.053 ms | 7.621 ms | 7.141 ms | 9.692 ms | 9.471 ms |

In this sample the larger build reduced gameplay p95 by 22.0%, median time by 4.1% and mean time by 8.0%. Comparing the median at each update across the four repeats, 134 of 160 were faster, including all eight previously selected slow updates. The p95 reduction was 13.2% on held-out gameplay and 6.3% on the alternate replay. These timings depend on the workload and host load. The larger budget requires explicit selection with `--runtime --rom-aot --hot-blocks 576`.

The project passed ACD round trip, reference checks and Studio 20.01 export verification. All emulated replays matched with zero major or minor faults. The full 65,536-byte CIP snapshot matched after startup and after reset. Offline checks covered all 327 dispatch entries in 128 states each and verified `tools.runtime_cost --per-update` against execution on all 100 held-out updates for both budgets.

### Physical L61 ROM profile

A dedicated 1756-L61/B running 20.12.79 first replayed the installed 384-section runtime build at `04c07d5` without `--rom-aot`. The replacement at `51bb4a6` used `--runtime --rom-aot --hot-blocks 576`. Both used the same private 32 KiB cartridge, 619 training inputs, 50% system overhead setting and fast CIP client. This comparison measures the combined compiler changes. The emulator comparison above isolates the larger profile and its dispatch layout more closely.

The PLC and link columns cover gameplay updates 560–719 of a 725-update replay. The PLC reports `FrameUs` over CIP. Link throughput includes the time spent waiting for the controller. Chrome then held Down for 100 more updates. Browser FPS and p95 draw intervals use the 99 gaps between those draws. Chrome targeted 30 FPS except in the last run.

| Build and run | Median PLC | p95 PLC | Link updates/s | Browser FPS | Draw p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 384, before download | 22.364 ms | 36.223 ms | 28.00 | 28.76 | 44.0 ms |
| 576, fresh download | 19.815 ms | 33.435 ms | 30.27 | 28.88 | 44.2 ms |
| 576, reset | 19.784 ms | 33.579 ms | 29.40 | 28.18 | 47.0 ms |
| 576, reset with 60 FPS target | 19.816 ms | 33.338 ms | 30.67 | 29.23 | 47.9 ms |

Taking the median of the three new runs for each statistic, PLC time fell **11.4% at the median** and **7.7% at p95**. The median time at each of the 160 updates beat the corresponding baseline time. Over the 100 updates outside training, p95 fell from 30.595 to 26.778 ms. Percentiles use nearest rank.

The median request count stayed at two per gameplay update. At the 60 FPS setting, the average draw interval included 20.45 ms of PLC execution and another 13.76 ms across communication, viewer work and pacing. These browser samples show little change in delivered FPS.

With the viewer disconnected, the controller reported 131,906 free DINTs before replacement and 15,318 afterward in the 524,288-DINT user memory pool. That leaves **59.84 KiB free** out of 2,048 KiB. Usage rose from 74.84% to 97.08%, an increase of 455.42 KiB. This includes the project and controller overhead. Check available memory before selecting this profile.

The four routines matched the Studio 20.01 export after download. The baseline replay, all three 725-update replays on the new build and a separate 1,600-update replay on that build matched the reference program counter, block and scan counts, display data and final 64 KiB memory snapshots. All 400 browser draws matched the expected pixels. No guest, major or minor controller faults were reported.

### Adaptive CIP polling

These measurements isolate the viewer change on the installed 576-section ROM project at `51bb4a6`. The client still writes one button command, then starts reading while the PLC executes. A faster network can deliver that read too early. The [adaptive lead](design.md#fast-cip-mode) backs off after retries on comparable frames, then tries earlier reads in smaller increments. The packet format, ownership checks and one-command limit are unchanged.

On the same dedicated physical L61/B, four 1,250-update runs alternated in the order adaptive, fixed, fixed, adaptive. The fixed client used a 5 ms lead. The table uses updates 560–1249 of each replay. Overhead is the elapsed time from sending input to receiving the display data, minus PLC `FrameUs`. Each combined video and command poll counts as one request.

| Client | CIP requests | Requests/update | Two-request updates | Median overhead | Link updates/s | Link p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Adaptive 1 | 1,685 | 2.44 | 75.8% | 6.07 ms | 36.26 | 38.53 ms |
| Fixed 1 | 2,142 | 3.10 | 15.9% | 7.35 ms | 35.21 | 38.18 ms |
| Fixed 2 | 2,172 | 3.15 | 11.7% | 7.34 ms | 35.19 | 38.10 ms |
| Adaptive 2 | 1,690 | 2.45 | 75.9% | 5.99 ms | 36.65 | 38.18 ms |

The adaptive client used **21.8% fewer requests** over the same 1,380 gameplay updates. Average link throughput rose 3.6%. The p95 link interval changed little. On the shorter title updates (1–499), average throughput rose from 72.61 to 80.72 updates/s. Network latency varied between sessions, so compare the two clients within this experiment.

A separate Chrome test ran fixed, adaptive, adaptive, fixed at the 60 FPS setting. Each run replayed 725 updates and then held Down for 100 more. The fixed client delivered 34.05 and 34.63 FPS. The adaptive client delivered 35.49 and 35.94 FPS, averaging **35.71 FPS** across runs. The 95th percentile between draws ranged from 34.8 to 36.7 ms across all four runs.

All four long replays and all four browser setup replays matched the reference PC, block count, scan count, display bytes and final 64 KiB guest memory. All 400 browser frames matched the reference pixels. The physical controller reported zero major and minor faults.

### Registered video table

`--data-table` uses gologix class `0xB2` to register the whole 105-DINT array and the command as two slots. Both this mode and `--fast-cip` already return all 96 change slots, telemetry and completion markers in a single poll. The difference is how the poll identifies those values. See the [wire layout and lifecycle](design.md#registered-video-table).

On a paused physical L61/B, 120 reads of each type alternated on the same 500-byte connection. Median time was 3.024 ms for a Multiple Service Packet (MSP) and 2.883 ms for the two-slot table. All 106 DINTs matched. A separate experiment with 106 individual table registrations returned the same data but took 3.068 ms at the median, close to its paired 3.070 ms MSP baseline.

The installed 576-section project at `51bb4a6` ran four 1,250-update replays in the order table, MSP, MSP, table. Both modes used adaptive polling. The rows below pool two runs per method, using updates 560–1249. Overhead is the bridge interval minus PLC `FrameUs`. Link rate is the number of updates divided by total bridge time.

| Method | Gameplay updates | Requests | Mean PLC | Mean overhead | Link p95 | Updates/s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| MSP | 1,380 | 3,395 | 20.991 ms | 6.668 ms | 38.495 ms | 36.15 |
| Registered table | 1,380 | 3,395 | 20.958 ms | 6.073 ms | 37.963 ms | 37.00 |

In this sample the table reduced mean overhead by 8.9% and increased gameplay throughput by 2.3%. During the shorter title-screen updates (1–499), throughput rose from 80.85 to 85.42 updates/s. `FrameUs` measures game execution. These results cannot isolate controller CPU usage for communication services. Network timing varied between runs.

A separate Chrome test targeted 60 FPS. After a 725-update replay, each run held Down for 100 draws. The two MSP runs came first and last (35.06 and 34.86 FPS). The table runs came in between (34.92 and 35.60 FPS). The table adds four requests on attachment to an existing frame, including the initial comparison. Select it explicitly with `--data-table`.

All eight replays matched the reference program counter, block and scan counts, video data and final 64 KiB memory snapshots. All 400 browser frames matched the reference pixels. The L61 reported no major or minor faults.

### Packed display transfer budget

Could multiple CIP readers deliver a complete display snapshot while the PLC executes the next update? The registered table above averaged 27.03 ms per gameplay update, including 20.96 ms on the PLC. To maintain 37 updates/s, even with perfect overlap, a reader pool needs to finish a snapshot every 27.03 ms.

The current display profile uses 8,192 bytes of video RAM, 160 bytes of sprite attributes and six LCD registers. Packing four bytes per DINT would take 8,360 bytes with padding. The paused L61/B still stored one byte per DINT. To isolate transfer time, the benchmark alternated between two equally sized regions of existing video memory. This excludes PLC packing, publication, input writes and contention with game execution.

Each 511-byte connection read its assigned tables in order, with one outstanding request per connection. Each page used 17 registered tables of up to 123 payload DINTs plus a completion marker. Every reply matched the expected slot IDs, length, marker and reference words. Each cell below covers 100 transfers across two runs. With two pages queued, a reader could start its next page as soon as it finished its own tables.

| CIP readers | One page in flight, transfers/s | Two pages in flight, transfers/s |
| ---: | ---: | ---: |
| 1 | 14.35 | 14.42 |
| 2 | 22.13 | 22.43 |
| 3 | 23.23 | 23.31 |
| 4 | 23.01 | 23.53 |

With four readers, queuing a second page reduced the mean interval between completions from 43.46 to 42.49 ms. Mean time from submission to delivery rose from 43.33 to 84.37 ms. Smaller tests with one page in flight took 25.04 ms for 4,920 bytes and 27.21 ms for 5,412 bytes. The controller returned to its original memory usage with no major or minor faults after table cleanup.

A smaller snapshot could reuse the 6,144 bytes of tile graphics on the viewer. The entire active background map (1,024 bytes), sprite attributes and LCD registers fit in 1,192 bytes with padding. An equivalent three-table read averaged 7.17 ms over 100 transfers with one page in flight.

In two offline replays of 1,250 and 1,600 updates, tile graphics stayed constant during the gameplay intervals. The viewer simulation skipped two of every three updates and refreshed the cache by comparing tile bytes on delivery. All 949 delivered frames matched the reference pixel for pixel. A live implementation would need a tile revision that survives missed updates, a refresh on revision changes and protection against mixing pages from different updates. The default live client still uses incremental updates.

### Buffered pages on the physical L61

The [buffered protocol](design.md#buffered-display-pages) sends the sprite attributes, LCD registers, three revisions and the first 96 bytes of **both** maps in a single poll. A changed map costs two parallel tail reads. In the reference gameplay replay, every update used sprite DMA and just two of 690 updates wrote to a map. The implementation preserves the inactive map as well as the visible one.

The table pools two 1,250-update runs per build on the same L61/B with a 50% time slice. The earlier incremental baseline used the registered table at `51bb4a6`. The new 576-section build also includes deferred register assignments. These measurements compare the two builds as a whole. Times exclude attachment, reset and the first command.

| Interval | Method | Updates | CIP requests | Mean PLC | Mean link | Link p95 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Transitions (500–559) | Incremental | 120 | 1,327 | 54.83 ms | 80.05 ms | 466.88 ms |
| Transitions (500–559) | Buffered | 120 | 901 | 55.77 ms | 69.18 ms | 218.77 ms |
| Gameplay (560–1249) | Incremental | 1,380 | 3,395 | 20.96 ms | 27.03 ms | 37.96 ms |
| Gameplay (560–1249) | Buffered | 1,380 | 3,486 | 20.74 ms | 27.06 ms | 38.21 ms |

Mean total link time over updates 1–1249 fell from 29.30 to 28.70 seconds. Two of the four large transitions avoided a full tile refresh. Transition time fell 13.6% and request count fell 32.1%. Steady gameplay stayed near 37 updates/s. The extra readers require periodic ownership checks. An exploratory run varying retry delay and predicting periodic slow updates averaged 37.06 updates/s. The client retains the original adaptive timing.

The Python viewer reused identical display images on 658 of 690 updates. Two offline passes per method produced identical pixels. Mean decode and render time per update fell from 0.274 to 0.014 ms. In Chrome, two 100-draw runs at a requested 60 FPS averaged 34.96 FPS with buffering and 35.26 FPS with the earlier registered table. All 200 buffered frames matched the reference. This sample shows no clear gameplay speedup.

The first hardware build returned correct display bytes but recorded 5,744 minor events (mask `0x10`). The replay contained exactly 5,744 high bytes equal to 128 in packed words. The original expression multiplied a sign-extended high byte by 16,777,216. The revised code masks the high byte to seven bits before multiplying, then sets bit 31 with OR. Both versions passed emulated replay, so the emulator alone would have missed the fault.

The corrected project passed ACD round trip, Studio 20.01 export, two emulated replays and all physical replays with zero major or minor faults. Complete physical snapshots after each replay matched all 65,536 reference bytes. Before attaching the viewer, the controller reported 13,637 DINTs free in its 524,288-DINT pool, down from 15,318 with the earlier project. The option requires a matching build and viewer.

### Rebuilding the buffered game with the current compiler

For this comparison I used the same 32 KiB cartridge, 619 training inputs and 1,250 replay commands as the [physical buffered test](#buffered-pages-on-the-physical-l61). Both builds used the live L61 profile with `--runtime --rom-aot --buffered --hot-blocks 576` and the same Go bridge. The comparison build came from commit `7529b7a`. It runs the frame-based runtime, which has different timing rules from the clocked tests above.

A fresh build from `0be8b88` passed the ACD round trip and Studio 20.01 export. Studio rejected the download with `RxCMP_E_OPERAND_INVALIDDIMSPEC`. The conditional DMA handler had indexed one memory read with another. Reading the high RAM offset into A first removed that error. The 480-section retry then failed with `RxCsE_ASA_OUT_OF_MEMORY_ERROR`.

Sharing port reads brought the 576-section project from 24,386 compiled ST instructions and 29,861 operands to 18,748 and 22,401. The old playable project had 21,873 and 25,527. Studio exported the new routines unchanged and downloaded the project to a temporary emulated 1756-L61/B running 20.12.79. Free space in the 524,288-DINT user pool increased from 13,637 to 79,603 DINTs (53.3 to 310.9 KiB).

I ran the old and rebuilt images in both orders on fresh emulator instances, first old/new/new/old and then new/old/old/new. All eight runs matched the original model across all 1,250 commands on PC, blocks, scans and the complete transferred display. All three offline models (old, before sharing, after sharing) also agreed on the rendered pixels. Controller major and minor fault counts stayed at zero.

Each gameplay interval covers commands 560–1,249, with 690 distinct completed commands and 6,503 scans. Only 30 commands changed pixels. The rates below count completed commands once each, including CIP and bridge time. A browser could display far fewer visual changes.

| Emulated L61/B | Four runs in updates/s | Pooled updates/s | Median PLC | Median bridge | CIP requests |
|---|---|---:|---:|---:|---:|
| Old | 204.43, 205.86, 189.66, 192.67 | 197.90 | 2.599 ms | 4.671 ms | 6,287 |
| Rebuilt | 204.81, 169.21, 199.58, 194.71 | 191.03 | 2.618 ms | 4.684 ms | 6,321 |

The median run was 0.7% slower after the rebuild. Keeping the slow run in the pooled result gave a 3.5% drop. One-minute host load at the replay boundaries ranged from 2.58 to 4.21. All seven non-clocked homebrew games met their existing replay thresholds and passed ACD round trips. The frame model still has [compatibility limits](design.md#guest-compatibility).

#### Physical L61/B with shared I/O reads

I ran two baseline replays, downloaded the rebuilt project, compared the online L5X to the Studio export and ran two more replays. Both projects used the same 1756-L61/B on firmware 20.12.79 with a 50% system time slice. I reset through the game command between runs. The timed interval excludes the reset and the initial cartridge check. With the viewer disconnected the controller reported 13,652 DINTs free before the download and 79,603 afterward, a gain of 257.6 KiB.

| Physical L61/B | Gameplay updates/s | Pooled updates/s | Mean PLC | Mean bridge | p95 bridge | CIP requests |
|---|---|---:|---:|---:|---:|---:|
| Old | 32.76, 32.52 | 32.64 | 20.69 ms | 30.64 ms | 44.19 ms | 3,174 |
| Rebuilt | 32.64, 32.49 | 32.56 | 21.01 ms | 30.71 ms | 44.08 ms | 3,161 |

Sharing the routine saved memory while adding about 0.32 ms of controller time per gameplay update. End-to-end throughput dropped 0.23%, within the variation between runs. Each pair executed 13,006 scans. Across commands 620–1,249, outside training, the rates were 33.47 and 33.36 updates/s. Including the earlier menus and transitions (1–1,249) gave 37.29 and 37.23 updates/s.

All 5,000 responses agreed with the model on command, PC, block and scan counts and display bytes. The final 65,536-byte memory image matched after every run. There were no guest faults or major or minor controller faults. One-minute host load ranged from 1.65 to 3.26. These are hardware measurements with the Go bridge. They do not measure browser drawing speed.

### Register and flag assignments at trace exits

The ROM optimizer can now move register computations to the path taken when two translated sections cannot run together. Instructions that only read a shared input can still execute before the guard. A write to that input, a use of the result or a memory read in the candidate computation prevents the move.

On the 100 held-out gameplay updates (620–719), the offline model counted 52,427 writes to `GbNZ`, `GbNH` and `GbCarry`, down from 59,783 at `51bb4a6` (12.3%). The number of ST instructions reported by `acd_go` stayed at 21,840. This changes which statements execute when a link succeeds.

Six paced L61 emulator runs per build used the same 576-section profile and 725-update replay, with each build going first in three pairs. The table shows medians of per-run statistics over updates 560–719. The p95 uses nearest rank.

| Build | Median PLC | Mean PLC | p95 PLC | Range of run medians |
| --- | ---: | ---: | ---: | ---: |
| Prior ROM build | 3.917 ms | 4.459 ms | 7.369 ms | 3.708–5.344 ms |
| Deferred register computations | 3.852 ms | 4.364 ms | 6.824 ms | 3.768–5.274 ms |

Run-to-run variation was larger than the difference in medians. These samples establish fewer flag assignments, with no clear timing gain. The physical CIP results above used the prior PLC build throughout.

All 327 entry points matched the unsimplified chains in 128 randomized states each. Orbit, Orbit Tall and Frost matched at one and 16 blocks per scan. The project passed ACD round trip and Studio 20.01 export checks. All 12 emulated replays and an alternate 1,600-update replay matched the reference without faults. The new build also matched all 65,536 guest memory bytes over CIP after fresh startup and after reset.

### Ladder branch experiment

On the paced L61 emulator, a synthetic 16-way selector tested the same conditional addition and copy in four forms. Each sample executed 256 selections. Each of three runs discarded one warm-up and measured 16 samples per case. Times below are the median of the three run medians in microseconds per selection, including loop overhead. Each result was checked against the expected accumulator.

| Implementation | First arm | Eighth arm | Last arm |
| --- | ---: | ---: | ---: |
| Inline ST CASE | 3.57 | 4.00 | 4.48 |
| ST CASE via JSR | 4.93 | 5.35 | 5.77 |
| 16 ladder rungs via JSR | 5.34 | 5.31 | 5.17 |
| One rung with 16 parallel branches via JSR | 4.98 | 5.19 | 5.06 |

Each ladder branch used an EQU comparison followed by ADD and MOV. The ACD round trip preserved the parallel branches as one rung. The physical L61/B ran the same experiment three times with the same sampling and accumulator checks. The following times are microseconds per selection on hardware.

| Implementation | First arm | Eighth arm | Last arm |
| --- | ---: | ---: | ---: |
| Inline ST CASE | 6.123 | 8.160 | 10.441 |
| ST CASE via JSR | 12.135 | 14.148 | 16.475 |
| 16 ladder rungs via JSR | 15.055 | 15.059 | 15.062 |
| One rung with 16 parallel branches via JSR | 14.641 | 14.648 | 14.625 |

The parallel rung had nearly constant cost across arms and beat the last arm of the ST subroutine. Inline ST was fastest in all three positions, so the runtime keeps its selector inline. These timings include the subroutine call where shown. They cannot tell us how many CP12 fetches a rung takes.

## Block optimization

Use the [playable Bricks build](#playable-bricks) for the measured workload. For a self-contained test run `python3 -m examples.chrono` and substitute `build/chrono.gb`. The block comparison checks every register, scratch value and memory byte at each frame boundary, including startup. It allows dispatch and scan counts to change.

```sh
keys=$(python3 -c 'print(("R"*32+"L"*32)*4)')
python3 -m tools.block_cost --rom build/bricks-play.gb --keys "$keys"
python3 -m tools.compare --rom build/bricks-play.gb --keys "$keys" --frames 256
python3 -m tools.roundtrip --acd acd --rom build/bricks-play.gb
python3 -m tools.live_trace --rom build/bricks-play.gb --keys "$keys" --full-every 64 > build/blocks.jsonl
```

Starting from `7a306cd`, the four builds used the same guest ROM and the default schedule. Each change builds on the previous row. The instruction count comes from acd_go v0.7.524's `st-instructions-compiled` counter. It measures statements in the project. An unchanged count can hide a large change in execution frequency, such as moving a JSR outside a loop.

Each project passed a Studio 20.01 export comparison and ran on an isolated paced L61 emulator with v20.12.79. We restored each project twice, first in table order and then in reverse order. Every restore used 256 regular updates and full checkpoints every 64. The CIP validator checked PC, block and scan counts and sampled bytes against the corresponding model. Every run matched with zero major or minor controller faults.

| Cumulative change | Compiled ST instructions | Median blocks | Median scans | Median controller time | p95 controller time |
| --- | ---: | ---: | ---: | ---: | ---: |
| Baseline | 1,613 | 69 | 5 | 895 µs | 1,100 µs |
| One dispatcher call per active scan | 1,613 | 69 | 5 | 800.5 µs | 1,030 µs |
| Group consecutive compare and return pairs | 1,533 | 49 | 4 | 678.5 µs | 951 µs |
| Propagate register values, simplify guards and skip stack video checks | 1,109 | 49 | 4 | 577 µs | 702 µs |

The table pools 512 updates per row, excluding startup. Controller time fell by 35.5% at the median and 36.2% at p95. The command-to-echo median over loopback CIP moved from 5.555 to 5.375 ms, about 3.2% lower. That interval includes polling and excludes display retrieval. The [physical L61 comparison](#physical-l61-comparison) uses a different baseline and measures the display path separately.

Over 256 updates, the optimized translator reduced dispatches from 17,607 to 12,491 and scans from 1,280 to 924. Six of 20 indirect memory checks resolved at compile time. The guard count describes generated sites, not the number of checks taken during a replay. The same input produced matching states with and without optimization on the original Bricks build, Lampbank, both Orbit variants and Chrono. Chrono kept all 48 blocks and reduced indirect fault paths from 83 to 68.

A separate live viewer check compared 260 display snapshots of the final Bricks build, including startup, reset and two post-reset inputs. All 8,358 display bytes, the PC and the block and scan counts matched on every snapshot. Regular updates used a median of four CIP requests. Offline ACD round trips and reference checks also passed for Chrono, Lampbank, tall Orbit and the two alternate Pulse target profiles.

### Physical L61 comparison

On a 1756-L61/B running 20.12, we measured the installed playable Bricks project (`16d6ece`) and then downloaded the optimized project (`0a30381`). The online export matched all four routines. Both builds used the same cartridge and Go client. Each ran twice from reset with 32 Right and 32 Left inputs repeated four times per run. Each row pools 512 regular updates, excluding resets and startup.

| PLC project | Median blocks | Median scans | PLC median | PLC p95 | Input to display data median | Input to display data p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Installed | 69 | 5 | 6.009 ms | 6.499 ms | 28.710 ms | 36.907 ms |
| Optimized | 49 | 4 | 3.343 ms | 3.532 ms | 21.680 ms | 31.191 ms |

Median PLC time (`GbFrameUs`) fell 44.4%. The median time from sending an input to the Go client through parsing its display response fell 24.5%. This includes CIP polling and display retrieval. It excludes pixel rendering and browser overhead. The installed build needed a fourth CIP request on 253 of 512 updates. The optimized build used three requests on every update. These sequential runs measure the full change since the installed build. They cannot isolate the dispatch changes from other translator changes or variation in network timing.

Every streamed update matched its model for all 8,358 display bytes, program counter, blocks and scans. A separate optimized trace passed startup and 256 updates with full checkpoints every 64 updates, comparing 110,552 guest bytes after startup. No guest, major or minor controller faults were reported. Replaying 32 released inputs after reset restored the original paused frame. A full 64 KiB guest memory read and the rendered pixels matched the pre-test snapshots byte for byte.

## Frost Relay

Use RGBDS 1.0.5, Python 3.12 and PyBoy 2.9.1. Each line in the [solution](../examples/frost/solution.txt) covers one room. Concatenate the lines to preserve the release frames between rooms. The last A press restarts the game.

```sh
python3 -m examples.frost.build
python3 -m unittest tests.test_frost
keys=$(tr -d '[:space:]' < examples/frost/solution.txt)
python3 -m tools.compat --keys "$keys" build/frost.gb
python3 -m tools.compare --rom build/frost.gb --keys "$keys" --frames "${#keys}"
python3 -m tools.roundtrip --acd acd --rom build/frost.gb
python3 -m tools.live_trace --rom build/frost.gb --keys "$keys" --full-every 64 > build/frost.jsonl
```

The cartridge reads room data through RST `$28` from the VBlank handler. Each cell takes four updates to cross. The move counter uses DAA and saturates at 99. Room changes draw one tile row per update while the courier is hidden. The tests check the six clear screens after 4, 6, 8, 10, 12 and 15 slides, along with a locked gate, mid-slide retry and return to the first room.

All 836 updates matched PyBoy, including pixels, sampled registers and memory. The replay entered all 76 blocks across 310 reachable sites. The acd_go round trip compiled 1,416 ST instructions and reported zero dangling references. Studio 20.01 exported the matching cartridge, tags, ladder and three ST routines.

On a paced emulated L61 running 20.12.79, the CIP trace checked 376,372 guest bytes after startup. Startup took 95 scans. Regular updates used 14–49 blocks over 1–4 scans. Median controller time was 262 µs and p95 was 718 µs. A separate stream matched all 8,358 display bytes, PC, blocks and scans on 855 snapshots including reset and retry. The largest regular packet held 26 of 96 possible display writes. No guest, major or minor faults were reported. Frost Relay has yet to run on the physical L61.

We also tested adding a 1 ms delay after writing the command and before polling the display on the same paced emulator. Four fresh restores ran the first 320 inputs in the order immediate, delayed, delayed, immediate. The delayed client needed three CIP requests on every update, compared with a mean of 3.81 for immediate polling. Median input-to-display-data time went from 10.520 to 10.596 ms and the mean from 9.820 to 10.622 ms. The client still polls immediately. Network and controller timing can change this tradeoff.

## Chrono

Use Python 3.12 with PyBoy 2.9.1. Chrono is a generated diagnostic. It exercises all 48 translated blocks with the sequence below. Its timer increments `$C003` four times per frame after the first VBlank. `$C004` is a packed decimal frame counter. The active bank stores its code identifier, direct read and indexed read at `$C005–$C007`. Each call uses the same logical entry at `$4000`.

```sh
python3 -m examples.chrono
python3 -m tools.compare --rom build/chrono.gb --frames 300 --keys RULD
python3 -m tools.compare_daa
python3 -m tools.roundtrip --acd acd --rom build/chrono.gb --compare-flags
```

Both the timer heartbeat and the bank-dependent bytes matched PyBoy over 300 updates, along with registers at HALT, stack, video memory and pixels. The DAA test covers all 2,048 combinations of A, N, H and C through AF stack operations. It also exercises arbitrary low flag bits. Separate tests compare all four flags on 720 accumulator and 1,024 CB cases.

The regular Chrono project passed Studio 20.01 export verification. On the paced emulated L61 v20.12.79, the live client verified all 65,536 ROM bytes before startup. It matched 128 updates with full checkpoints every 32, including the final update. Steady frames used 38 blocks over three scans. Median controller time was 2.215 ms and p95 was 4.733 ms. A separate 292-snapshot streaming run matched display bytes, PC, blocks and scans across reset and restart. The median was four CIP requests per regular update. No major or minor faults were reported. Physical L61 execution of Chrono remains untested.

## Comparing flag calculations

This section records the earlier flag experiment at `7a306cd`. Later block optimization changes the instruction counts.

`tools.roundtrip --compare-flags` mints both variants, converts them back, checks their source and cartridge bytes, runs `acd refcheck` and prints compiler counters. Both variants of both projects had zero dangling references, no mint warnings and no withheld content with acd_go v0.7.524.

| Image | Eager ST instructions | Default ST instructions | Eager bitwise expressions | Default bitwise expressions |
| --- | ---: | ---: | ---: | ---: |
| Playable Bricks | 1,824 | 1,613 | 178 | 103 |
| Chrono | 3,513 | 3,466 | 242 | 225 |

These are static compiler counts. The bitwise columns use the `st-expression-bitwise-short-family` counter. Chrono uses N and H, so the compiler must retain more flag calculations. For independent execution measurements, generate both builds from the same ROM and replay an identical trace against each freshly initialized controller.

```sh
python3 -m tools.flag_cost --rom build/bricks-play.gb --keys "$(python3 -c 'print(("R"*32+"L"*32)*4)')"
python3 -m plcgb build --rom build/bricks-play.gb --out build/default
python3 -m plcgb build --rom build/bricks-play.gb --eager-flags --out build/eager
python3 -m tools.live_trace --rom build/bricks-play.gb --keys "$(python3 -c 'print(("R"*32+"L"*32)*4)')" --full-every 64 > build/flags.jsonl
```

`tools.flag_cost` compares every observed N/H read, remaining state, memory, blocks and scans after each update. It counts writes in the model. Over those 256 inputs, playable Bricks went from 23,802 N/H writes to zero and Chrono went from 8,440 to 5,624. Startup is counted separately. These counts exclude operations inside the PLC runtime.

### Paced L61 emulator timing

Both Bricks projects passed Studio export verification. One initial cold boot entered the emulator assertion handler before validation. Restoring the same checkpoint again succeeded. The first two pairs under heavy host load gave inconsistent results. Median controller times were 2,438.5 µs eager and 1,926.5 µs default in the first pair, then 1,952 µs default and 1,449.5 µs eager in reverse order.

After host load subsided, four fresh emulator restores replayed the same trace in eager, default, default, eager order. The run medians were 984.5, 877, 883.5 and 969.5 µs. All commands matched including PC, blocks, scans and sampled bytes. The table pools the 512 regular updates per variant in that repeat, excluding startup.

| Bricks build | Median controller | p95 controller | Median CIP command to echo |
| --- | ---: | ---: | ---: |
| Eager | 975.5 µs | 1,110 µs | 5,468 µs |
| Default | 880 µs | 992 µs | 5,410.5 µs |

The repeat showed 9.8% lower median controller time for the default build. Both variants still used a median of five scans. The command-to-echo improvement was about 1%. This measures the cost of always computing the newly supported flags on an emulator. It cannot establish a speedup over the earlier translator or predict physical L61 timing.

## Orbit

Build both sprite sizes and run the same input sequence with PyBoy 2.9.1 installed. The comparator counts three VBlank entries during startup, removes the hook, then checks the parked PC, stack pointer, mutable memory including high RAM, and all pixels. The polling tests still align using the LCD wait loop.

```sh
python3 -m examples.orbit
python3 -m examples.orbit --tall
for rom in build/orbit.gb build/orbit-tall.gb
do
  python3 -m tools.compare --rom "$rom" --frames 1024 --buttons "01 05 04 06 02 0a 08 09 00 ff"
done
python3 -m tools.compat --emit build/orbit --keys RULD build/orbit.gb
```

Both variants matched all 1,024 updates. The regular Orbit image reached all 40 translated blocks with the four directions. The separate controller checks below used regular Orbit on an isolated, paced L61 emulator running v20.12.79. They have no physical controller timing data.

- The generated project passed an offline ACD round trip and Studio 20.01 export comparison. Startup took 25 blocks over two scans. A trace of 24 right, down, left and up inputs per direction repeated twice matched 192 updates, including full checkpoints every 40 updates and at the end. Each update used 14 blocks in one scan. Median controller time was 554 µs and p95 was 637 µs.
- A separate streaming session matched all 8,358 display bytes, PC, block and scan counts on 292 snapshots including startup, reset and two post-reset steps. Regular updates changed at most 15 display bytes and used a median of four CIP requests. Median local bridge round-trip time was 10.66 ms. The emulator reported zero major and minor faults.

## External test cartridge

Use the **bricks** stage from the [GB Assembly Tutorial](https://github.com/gbdev/gb-asm-tutorial/tree/702fe91e997a1a1defd5d1ab0333f4cb300add85/unbricked/bricks). The [tutorial license](https://github.com/gbdev/gb-asm-tutorial#license) places the tutorial code under CC0. No upstream game files are committed here. The later audio and title-screen stages have different requirements.

With [RGBDS 1.0.5](https://github.com/gbdev/rgbds/releases/tag/v1.0.5) on PATH, assemble the two inputs from that revision in a fresh directory. These commands use the GitHub CLI and Python.

```sh
mkdir -p build/source
rev=702fe91e997a1a1defd5d1ab0333f4cb300add85
for file in main.asm hardware.inc; do
  gh api "repos/gbdev/gb-asm-tutorial/contents/unbricked/bricks/$file?ref=$rev" \
    -H 'Accept: application/vnd.github.raw+json' > "build/source/$file"
done
(
  cd build/source &&
  rgbasm -o main.o main.asm &&
  rgblink -p 255 -n main.sym -o ../bricks.gb main.o &&
  rgbfix -f hg -p 255 ../bricks.gb
)
shasum -a 256 build/bricks.gb
python3 -m plcgb inspect --rom build/bricks.gb
python3 -m plcgb trace --rom build/bricks.gb --keys RRL
```

The checksum-only fix and padding leave the logo area empty. No boot ROM is needed. The tested 32,768-byte image has SHA-256 `bfe7dc4adbbc40a108b4d8e94a023df2cf3840415663f8651f0af0cfc83116bc`. The guest program and tile data are assembled without edits. This is a test image for the entry shim, not a hardware boot cartridge.

## Playable Bricks

The reference cartridge compares the tops of the two sprites before moving the paddle. The six-pixel ball can appear to pass through the three-pixel paddle before the game reacts. The playable variant uses a [guest assembly routine](../examples/bricks/paddle.asm) after the paddle moves. It bounces a descending ball at the paddle face, accepts one-pixel horizontal overlaps and serves again after a miss. The brick map and paddle position survive a miss.

After obtaining the two pinned source files above, use the same RGBDS tools. The builder checks the source hashes and assembles a temporary copy. It leaves the tutorial files and `build/bricks.gb` intact. The changes are confined to this cartridge. The translator and viewer use the same code paths for both ROMs.

```sh
python3 -m tools.build_bricks
python3 -m unittest -v tests.test_bricks
python3 -m plcgb build --rom build/bricks-play.gb --out build/bricks-play
python3 -m plcgb play --rom build/bricks-play.gb
```

The cartridge tests require the playable ROM and skip when it is absent. The playable SHA-256 with RGBDS 1.0.5 is `9b8bb5ad0db4b213da5f0df6ef7c1d5d1b5514edb73c7758b53dabf889d8bb52`. For live play, the controller must have the project built from that same image. The original trace instructions below still use the unmodified reference image.

To reproduce a centered catch, initialize the guest, hold Right for 48 updates, then release. At updates 109–111 the ball's screen Y should be 121, 122, 121. The paddle top is at 128. A stationary paddle after 53 Right updates catches the opposite edge. A 54-update hold misses by one pixel and triggers a new serve at update 120. For a last-moment catch, hold Right for 40 updates, release for 69, then press Right for update 110.

## Independent host comparison

Use Python 3.12 for the optional [PyBoy](https://github.com/Baekalfen/PyBoy) check. The reference test uses the same input bytes as the translator. It starts PyBoy in a temporary directory with a minimal entry shim, an explicit four-shade palette, no audio and no boot firmware.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install --only-binary=:all: pyboy==2.9.1
.venv/bin/python -m tools.compare --frames 300
.venv/bin/python -m tools.compare --rom build/bricks.gb --frames 800
```

By default each 150-update sequence holds Right for 60, Left for 60 and neither for 30. Override it with `--keys` or `--buttons`. The sequence repeats for the requested frame count.

The comparison tool observes the decoded VBlank exit loops during startup with PyBoy hooks. It counts each wait once, allows up to 120 ticks for three yields and checks their continuation addresses against the model. It removes the hooks before testing inputs. The current examples take five reference ticks to reach three yields. The tool compares VRAM, WRAM, OAM, LCDC, scroll offsets and the three palettes. Each completed LCD image shows the previous update. An extra reference tick checks the final 23,040 pixels. This procedure assumes one yield per display update after startup. It does not compare every CPU register or establish cycle accuracy.

The original measurements below predate the block optimizations.

| Measurement | Pulse | Bricks |
| --- | ---: | ---: |
| Reachable decoded sites | 63 | 231 |
| Basic blocks | 13 | 66 |
| Startup blocks | 7 | 1,199 |
| Startup model scans | 1 | 75 |
| Blocks per sampled update | 5–6 | 64–72 |
| Matched updates | 300 | 800 |

These counts exclude the 256 PLC memory initialization scans. Model scans are groups of up to 16 blocks. Only physical measurements can establish throughput on the real processor.

## Offline Logix checks

With the separately supplied `acd_go` CLI v0.7.524, run the following. Replace `acd` with the executable path if needed.

```sh
python3 -m tools.roundtrip --acd acd
python3 -m tools.roundtrip --acd acd --rom build/bricks.gb
```

Both experiments produced three compiled Structured Text routines, the two-rung ladder entry, no mint warnings and no withheld content. The verifier also checks the tag types, sizes, access, source lines and every ROM byte after conversion back to L5X. The mint reports 15 unmeasured and 7 unresolved accounting entries. These include controller metadata and ordering details. A successful file round trip cannot certify executable behavior or Studio acceptance.

The v20 first-scan contact lives in ladder because the initial Structured Text version produced an unresolved operand in the tested converter. An older local executable also dropped the 65,536-element dimension. Inspect warnings and counters even when a converter writes an ACD file successfully.

## Live CIP validation

Use a dedicated test controller without connected machinery. Independently verify the destination, project, memory, watchdog and mode before running a trace. The [Go client](../live) has no default address, deployment function or mode controls. Read-only status is the default. The trace flag `-execute` and the live viewer mode `-stream` enable writes to one tag, `GbCommand`. Ensure there is only one writer.

Use Go 1.22 or later. Generate a trace from the **same** ROM and profile as the running project. Omit `--rom` to test Pulse. Keep traces private because the header includes a copy of the cartridge. Set `PLC_ADDR` to the test controller's address or host:port.

```sh
mkdir -p build
(cd live && go test ./... && go build -o ../build/live .)
python3 -m tools.live_trace --rom build/bricks.gb \
  --keys "$(python3 -c 'print(("R"*60+"L"*60+"."*30)*2)')" \
  --full-every 50 > build/trace.jsonl
build/live -controller "$PLC_ADDR" -slot 0
```

Start with a newly initialized session, ready = 1, command = done = 0, and no faults. The client compares all 32 KiB in guest memory or the full 64 KiB banked cartridge via GbRom before sending command 256. Each successful result requires a matching command echo, block count, scan count, PC, memory samples and a stable second read. A failure stops the run. Check the exit status before summarizing. Replaying requires a fresh Run initialization.

```sh
build/live -controller "$PLC_ADDR" -slot 0 -execute < build/trace.jsonl > build/results.jsonl &&
  python3 -m tools.timing < build/results.jsonl
```

The default compares full checkpoints on every update. A full checkpoint covers 16,550 bytes across VRAM, WRAM, OAM, LCDC, scrolling and palette registers. A longer interval compares all 160 bytes of OAM and the first 16 bytes of WRAM between checkpoints. Startup and the last update always use full checkpoints. The client does not compare every register or render pixels.

`FrameUs` comes from the PLC clock. `RoundTripUs` runs from the start of the write until the client reads the echo, including polling delays. Both exclude snapshot reads. The validation loop makes many sequential reads and does not measure interactive frame rate.

## Controller results

The Bricks project used the default L61 target, 16 blocks per scan and Logix 20.01. The initial Pulse project opened and exported correctly but failed Studio download with `RxSTX_E_INVALID_FUNC`. Replacing the RAM initialization `FLL` with `COP` from a private zero-filled array resolved that failure. This finding applies to the tested toolchain. It does not establish a general firmware restriction on `FLL`.

Both revised projects passed Studio export checks and ran on a paced emulated L61. Pulse matched startup and three updates, each with a full checkpoint. The same Bricks ACD then ran on the dedicated physical L61/B in Remote Run. Its online export matched the routines, memory layout, permissions and cartridge. The physical test used no controller emulator data.

| Bricks metric | Paced emulated L61 | Physical L61/B |
| --- | ---: | ---: |
| Firmware | 20.12.79 | 20.12 |
| Startup after memory initialization | 26.817 ms | 182.932 ms |
| Startup blocks / scans | 1,199 / 75 | 1,199 / 75 |
| Matched updates after startup | 300 | 300 |
| Blocks / scans per update | 64–72 / 4–5 | 64–72 / 4–5 |
| PLC time, median | 0.813 ms | 5.096 ms |
| PLC time, p95 | 0.940 ms | 5.687 ms |
| PLC time, maximum | 1.362 ms | 6.157 ms |
| Command to echo, median | 5.771 ms | 19.979 ms |
| Command to echo, p95 | 10.548 ms | 35.951 ms |

The client verified the entire cartridge before writing. It compared seven full checkpoints including startup and 294 smaller samples. All matched the model. Guest faults and controller major and minor fault counts remained zero. Update statistics exclude startup and use nearest-rank p95. The emulated controller ran substantially faster than this L61, so use the hardware column for planning. Neither test measured delivered display FPS or individual task scan duration.

The cartridge SHA-256 was `bfe7dc4adbbc40a108b4d8e94a023df2cf3840415663f8651f0af0cfc83116bc`. After initialization and again after the trace, the physical controller reported identical raw CIP class `0x72` totals `[126464, 524288, 0, 0]` and free counts `[121750, 392832, 0, 0]`. These are pool counters for the loaded controller. No empty-project baseline was taken.

## Portability checks

```sh
python3 -m tools.roundtrip --acd acd --profile profiles/l61-v19.json
python3 -m tools.roundtrip --acd acd --profile profiles/l62-v20.json
.venv/bin/python -m tools.compare_alu
```

Both alternative Pulse projects preserved the processor and project revisions, tag shapes, source and ROM through offline conversion. The v19 report had 85 unmeasured and 7 unresolved entries. The L62 v20 report had 15 unmeasured and 7 unresolved. Neither alternate profile has a Studio or hardware run.

The independent PyBoy diagnostic checks 720 accumulator and packed flag results across 72 encodings, five operand pairs and two carry inputs. The diagnostic uses reference-only instrumentation to save flags. This is an offline instruction test. Hardware coverage is limited to paths taken by the Bricks trace.

## Live display results

After adding video output, the revised Bricks project passed the original 300-update trace on a paced emulated L61. On both the emulator and a physical L61/B running 20.12, all 304 reconstructed display snapshots matched the offline model byte for byte. The sequence comprised startup, two rounds of 60 Right, 60 Left and 30 released updates, a game reset, Right and Left. PC, block and scan counts also matched. No guest or controller faults were observed.

| Physical video test | Result |
| --- | ---: |
| Display writes per gameplay update, maximum | 5 |
| Connected reads and writes per gameplay update, median | 3 |
| Host exchange time, median / p95 | 31.24 / 41.93 ms |
| Local Chrome browser, continuous play | about 26 FPS |

The timing sample excludes startup and reset. Link time includes the local bridge, command check, write, packet polling and transfer of the reconstructed image to the renderer. The CIP call counter covers application reads and writes in that exchange. It excludes session setup, the initial ROM check on a fresh start and idle heartbeats. PLC time comes from `GbFrameUs`. The FPS readout counts presented browser updates. The earlier command-to-echo benchmark used a different project and excluded display transfer.

The browser test compared all 23,040 pixels after reset and each of three steps (Right, Left and released). Continuous play was measured over roughly 120 updates. These rates describe one lab network and cartridge. Frequent video overflows trigger full reads and can reduce throughput substantially.

## Lampbank

Use RGBDS 1.0.5 and the PyBoy environment above. The build generates the artwork from [original tile and font data](../examples/lampbank/build.py) and assembles the puzzle without pulling another cartridge.

```sh
python3 examples/lampbank/build.py
keys=$(cat examples/lampbank/solve.txt)
python3 -m tools.compat --emit build/replay --keys "$keys" build/lampbank.gb
python3 -m unittest tests.test_general
.venv/bin/python -m tools.compare --rom build/lampbank.gb --keys "$keys" --frames 330
.venv/bin/python -m tools.compare_cb
```

The 66-input solution visits all 67 blocks, solves each board and returns to the first. The default target uses 1,254 startup blocks in 79 scans and 7–57 blocks per sampled update in 1–4 scans. Five passes matched PyBoy including all rendered pixels. The separate CB diagnostic compares 1,024 result and flag combinations with PyBoy.

On a paced emulated L61 running 20.12.79, the generated project passed the full memory comparison at startup and after every solution input. A separate 136-frame CIP display test including reset matched the model with zero controller faults. The busiest gameplay update used 61 of 96 display entries. No physical Lampbank deployment was made. Both alternate controller profiles passed offline conversion. The v19 conversion reported 173 unmeasured and 7 unresolved entries. Both v20 conversions reported 15 unmeasured and 7 unresolved entries.

The Lampbank integration test skips when `build/lampbank.gb` is absent. The remaining translator and batch tests use generated local fixtures. The RGBDS 1.0.5 image had SHA-256 `27b9d05877918ab0f9269287a3e54ac745ce43f9a68e79dd58eb6359cdbd8c1e`.
