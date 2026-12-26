# Homebrew compatibility replays

The seven replays run offline with sound disabled. Supply your own local copies. The [manifest](../tools/homebrew.json) pins the ROM bytes, records upstream Git tree IDs and sets the regression thresholds. The repository contains no third-party game files. Each PyBoy run uses a temporary directory and starts without a save.

| Upstream | Path under the cartridge directory | Source |
|---|---|---|
| [gb-pong](https://github.com/mdsteele/gb-pong) | `gb-pong/pong.gb` | Assemble as below |
| [DMG-Snake](https://github.com/Dwscdv3/DMG-Snake/releases/tag/v0.1.1) | `DMG-Snake/snake.gb` | Release v0.1.1 |
| [gb-tictactoe](https://github.com/colortelevision/gb-tictactoe) | `gb-tictactoe/tic.gb` | Assemble as below |
| [Helicopter](https://github.com/hylyh/gameboy-helicopter) | `gameboy-helicopter/helicopter.gb` | Repository binary |
| [GB Bugs](https://github.com/49646a6974/GB-BUGS) | `GB-BUGS/main.gb` | Repository binary |
| [Snake](https://github.com/raulpy271/snake-game-gameboy) | `snake-game-gameboy/build/main.gb` | Repository binary |
| [Pocket Patrick](https://github.com/tobiasvl/pocket-patrick/releases/tag/v1.1) | `patrick.gb` | Release v1.1 |

For the two assembly builds, run these commands with RGBDS 0.5.2 from the parent of the two source directories. The Pong link order affects its addresses.

```sh
(
  cd gb-pong || exit
  for unit in bgdata header interrupt main memory objdata
  do
    rgbasm -o "$unit.o" "src/$unit.asm" || exit
  done
  rgblink -o pong.gb bgdata.o header.o interrupt.o main.o memory.o objdata.o &&
    rgbfix -v -p 0 pong.gb
)
(
  cd gb-tictactoe || exit
  rgbasm -h -o tic.o src/main.asm &&
    rgblink -t -w -o tic.gb tic.o &&
    rgbfix -v -p 0 -t TICTACTOE -c tic.gb
)
```

## Play locally

From the project root, start the offline ROM-AOT viewer with the cartridge directory above. PyBoy is only needed for the reference comparisons.

```sh
python3 -m tools.homebrew /path/to/cartridges --play
python3 -m tools.homebrew /path/to/cartridges --play --game gb-pong --game gb-tictactoe
```

Choose one command and visit [the local viewer](http://127.0.0.1:8861/). Only explicitly selected cartridges are required when using `--game`. Each tab in the picker starts that game from reset. The browser receives rendered pixels and counters. The ROMs stay on the host. A hidden viewer pauses automatically. The picker uses the offline model and has no controller connection.

Use the arrows to move, Z for A, X for B, Enter for Start, Shift for Select and Space to pause. Step advances one request. Reset starts over. DMG-Snake waits for a direction. GB Bugs starts automatically and may need Reset after a collision. Pocket Patrick has a long introduction. Use the 60 FPS setting to advance it faster if the host can keep up.

Expand **Game support matrix** below the controls for the recorded comparison counts. See the [feature matrix](support.md) for hardware-specific diagnostics.

## Run the replays

Run from this project's root in the environment used for the other reference checks.

```sh
python3 -m pip install --only-binary=:all: pyboy==2.9.1
python3 -m tools.homebrew /path/to/cartridges
python3 -m tools.homebrew /path/to/cartridges --game gb-pong
python3 -m tools.homebrew /path/to/cartridges --acd acd
```

The optional last command also mints and exports each buffered L61 v20 ROM-AOT project, checks tags, routines and cartridge tables, and checks for dangling references. It uses 64 profiled sections except for GB Bugs. The latter busy-polls Start before its first HALT, so its test holds Start on reset, skips neutral-input profiling and raises the scan limit to 1,280. Startup used 1,066 scans. The game picker supplies these settings automatically. The single-ROM viewer uses a neutral reset.

## Clocked replay

Use `python3 -m tools.homebrew /path/to/cartridges --clocked` to compare the runtime and ROM-AOT decoders at each clocked request. Add `--acd acd` to round-trip each buffered project or use `--clocked --play` for the picker. The picker holds Start for the first 28 GB Bugs requests so it reaches the title after LCD-off initialization.

After three warmup requests, all seven games completed 600 updates each. Both decoders agreed on memory, scan and block counts, the checked CPU and device state, and all 432 scanline words. The last two columns count distinct observations across the 600 updates. They measure progress within the model. The independent PyBoy comparisons below apply to the default runtime.

| Cartridge | ACD round trip | Distinct screens | Distinct gameplay states |
|---|---|---:|---:|
| Pong | Pass | 541 | 537 |
| GB Bugs | Pass | 90 | 14 |
| DMG-Snake | Pass | 21 | 29 |
| Helicopter | Pass | 568 | 88 |
| Tic-Tac-Toe | Pass | 45 | 12 |
| Snake | Pass | 267 | 598 |
| Pocket Patrick | Pass | 53 | 39 |

The seven clocked projects compiled and exported with zero dangling references. Physical testing used a separate private cartridge.

### Idle skipping

Run `python3 -m tools.homebrew /path/to/cartridges --clocked --skip-idle`. Both optimized decoders also run against the four-dot reference. The check compares guest memory, CPU and device state and the raster at every update. It ignores temporary values discarded after OAM search. Scan totals below exclude three warmup requests per game. They measure work in the model.

| Cartridge | Reference scans | Row skipping only | Before sprite batching | Current scans | Reduction vs reference |
|---|---:|---:|---:|---:|---:|
| Pong | 82,800 | 6,600 | 2,400 | 2,341 | 97.2% |
| GB Bugs | 82,849 | 15,057 | 7,421 | 6,757 | 91.8% |
| DMG-Snake | 82,800 | 81,789 | 19,586 | 18,395 | 77.8% |
| Helicopter | 82,800 | 8,864 | 4,153 | 3,970 | 95.2% |
| Tic-Tac-Toe | 82,845 | 7,155 | 1,991 | 1,984 | 97.6% |
| Snake | 82,800 | 82,800 | 17,401 | 4,800 | 94.2% |
| Pocket Patrick | 82,826 | 8,286 | 2,375 | 2,249 | 97.3% |

Add `--hot-blocks 128` to train a separate ROM-AOT build for each cartridge and check it against the same replay. The test checks guest dots as well as state at every boundary. See the [scan counts with training](validation.md#validation-beyond-the-training-replay).

## Measured agreement

Each row shows matches out of 600 consecutive samples. The two PLC execution models agreed on memory, guest registers, interrupt state, clock state, block counts and scans throughout all seven runs. The table compares the model with independent PyBoy execution.

| Game | Pixels | Gameplay | Sampled memory | Registers | Gameplay field |
|---|---:|---:|---:|---:|---|
| gb-pong | 600 | 600 | 600 | 600 | All sprite records |
| DMG-Snake | 8 | 581 | 0 | 7 | Direction, previous direction, head, tail, length |
| Tic-Tac-Toe | 574 | 600 | 37 | 589 | Cursor, board and move count |
| Helicopter | 70 | 75 | 68 | 68 | Helicopter coordinates |
| GB Bugs | 600 | 600 | 0 | 514 | Player sprite |
| Snake | 524 | 600 | 523 | 599 | Snake sprite |
| Pocket Patrick | 568 | 593 | 557 | 375 | Marker, player, level, remaining tiles and steps |

The [runner](../tools/homebrew.py) aligns once at startup using a cartridge-specific number of model waits and the reference HALT address. It excludes three warmup samples. Each subsequent input advances PyBoy by one display tick and the model by one request. It never searches for matching pixels or realigns after a mismatch. The LCD shows the previous snapshot. A pixel match requires equality at all 23,040 positions. Memory covers VRAM, WRAM, OAM, selected LCD registers, HRAM and IE. Register checks include PC, SP, A–E, HL and Z/C. Gameplay compares the named fields independently, including when the rest of memory differs.

* Pong matched every check. GB Bugs matched every image and player record, but its startup counter in WRAM differed from the start of sampling.
* Tic-Tac-Toe plays both sides through a five-move win and checks the winner in both runs. Loading the board and updating window text can span multiple reference ticks.
* DMG-Snake now leaves the seed wait. Different DIV samples put food on different tiles. The reference can still be drawing while the model is parked. Snake's player sprite tracked exactly even when the generated fruit differed.
* Helicopter diverged when the first building was regenerated. DIV changed its height and a redraw spanned several PyBoy ticks. This is the weakest movement match.
* Pocket Patrick initialized its cartridge RAM and progressed from 28 to 19 remaining tiles. Cartridge RAM is session-local. Reset clears it even for the battery-backed header.

A passing replay means the pinned screen sequence is unchanged and agreement has stayed at or above the recorded thresholds. Review changes to those baselines against PyBoy before updating them. The synthetic tests in `tests/test_homebrew.py` run in ordinary CI without cartridges. These offline results do not establish PLC fit, scan time or physical playability.
