# PLCGBemu

What happens if you ask a ControlLogix PLC to play a Game Boy game?

PLCGBemu turns a compatible monochrome Game Boy ROM into a Logix project. The PLC runs the game in Structured Text, called from a ladder routine. Your browser sends button presses and draws the screen from graphics data read back over CIP.

You can try it on a laptop first. The offline model and the L5X generator need **Python 3.12 or newer**. Live play also needs **Go 1.22 or newer**, a compatible Logix programming environment and a dedicated lab controller. The example below uses a 1756-L61/B in slot 0 with Logix v20.

## Try it without a PLC

Run these commands in a terminal. The examples use a macOS or Linux shell.

```sh
git clone https://github.com/complacentsee/plcgbemu.git
cd plcgbemu
python3 -m examples.orbit
python3 -m plcgb play --rom build/orbit.gb
```

Open [the offline viewer](http://127.0.0.1:8861/) and use the arrow keys to move the ship. **Orbit** is a small demo built from [Python source](examples/orbit.py) in this repository. Press **Ctrl+C** in the terminal to stop the server.

## Convert a ROM to L5X

Run the rest of the commands from the `plcgbemu` directory. Keep the same terminal open so you can reuse the `ROM` variable.

```sh
ROM="build/orbit.gb"
```

To try your own cartridge, set `ROM` to its path instead, for example `ROM="$HOME/roms/game.gb"`. Check the [compatibility matrix](docs/support.md) first. The clocked runtime supports selected 32 KiB cartridges and 64 KiB MBC1 cartridges without external RAM. A successful build alone doesn't tell you whether every part of a game will work.

```sh
python3 -m plcgb build --rom "$ROM" --out build/l61 \
  --profile profiles/l61-v20-live.json \
  --runtime --clocked --skip-idle --rom-aot --buffered \
  --hot-blocks 128 --keys "....T...RRRRA..."
```

You’ll find the complete controller project in **`build/l61/PlcGbEmu.L5X`**. This step runs offline. To switch games, build and download a new project.

The build plays a short input sequence in the model to find frequently used instructions. Here `.` releases all buttons, `T` presses Start, `R` moves right and `A` presses A. For your own game, choose inputs that reach gameplay. You can play freely once the project is running. If memory is tight, try fewer than 128 blocks and rebuild.

**Keep your ROM, generated L5X and ACD files, and validation traces private.** The generated project includes the cartridge data. No third-party ROM, boot ROM, controller firmware or PLC emulator is included here.

## Load the project on a lab PLC

Use a dedicated controller disconnected from machinery. Downloading a project replaces the program on the controller. Save the existing project first.

1. In RSLogix 5000 v20, open `build/l61/PlcGbEmu.L5X` as a controller project and save it as an ACD.
2. Verify the processor, firmware revision, available memory and communication path for your chassis. The [live L61 profile](profiles/l61-v20-live.json) sets the system overhead time slice to 50%.
3. Verify the project, download it to the lab controller and put the controller in **Run**. The web viewer doesn't perform the download or change controller mode.

## Connect the browser over CIP

Build the Go bridge once. Repeat this after updating the bridge source.

```sh
mkdir -p build
(cd live && go build -o ../build/live .)
```

Replace the example address with the IP of your chassis Ethernet module. Set `SLOT` to the slot containing the CPU. Use the **same ROM** you used to build the L5X.

```sh
PLC_ADDR="192.0.2.10"
SLOT=0
python3 -m plcgb live --controller "$PLC_ADDR" --slot "$SLOT" \
  --rom "$ROM" --bridge build/live --clocked --buffered --port 8862
```

That one command starts both the Python web server and the Go CIP client. The client checks the cartridge on the PLC before accepting input. Wait for the terminal to print the URL, then open [the live viewer](http://127.0.0.1:8862/). Look for **LIVE CIP** and press **Space** to start playing. The live viewer starts paused.

| Key | Action |
| --- | --- |
| Arrow keys | Move |
| Z / X | A / B |
| Enter / Left Shift | Start / Select |
| Space | Play or pause |

**Step** runs one update. **Reset** restarts the game on the PLC. Switching tabs pauses play. Stop the server with **Ctrl+C** to close the CIP connections.

The web server listens on your computer's loopback address. Only the Go client talks to the PLC. It writes `GbCommand` and reads the completed update, graphics and timing. Use one live session at a time.

### If the viewer won't connect

- **No URL yet?** Check the terminal, Ethernet address, CPU slot, controller mode and fault status.
- **Cartridge or display mismatch?** Use the exact ROM and match `--clocked` and `--buffered` on both commands. Rebuild the bridge after updating the project.
- **Data tables unavailable?** The buffered mode needs CIP class `0xB2`. Remove `--buffered` from both commands, rebuild the L5X and download it again.

## How fast is it?

It depends on the game. [Bricks](docs/validation.md#physical-l61-comparison) took about 3.3 ms of PLC time per update. A [64 KiB game on the same physical L61](docs/validation.md#physical-l61-with-profiled-case-order) managed about **4.7 gameplay updates per second** including the CIP transfers. The viewer's target FPS sets a ceiling. It can't make the PLC finish an update sooner.

For more, see the [examples and build options](docs/usage.md), [seven homebrew games](docs/homebrew.md), [runtime design](docs/design.md) and [test results](docs/validation.md). Audio and persistent saves are unsupported.
