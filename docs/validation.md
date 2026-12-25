# Reproducing the first experiment

Run from the repository root. The default workflow tests the original Pulse diagnostic. Additional local checks use a separate reference emulator and an optional Logix file converter. Nothing here downloads a project to hardware.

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

## Independent host comparison

Use Python 3.12 for the optional [PyBoy](https://github.com/Baekalfen/PyBoy) check. The reference test uses the same input bytes as the translator. It starts PyBoy in a temporary directory with a minimal entry shim, an explicit four-shade palette, no audio and no boot firmware.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install --only-binary=:all: pyboy==2.9.1
.venv/bin/python -m tools.compare --frames 300
.venv/bin/python -m tools.compare --rom build/bricks.gb --frames 800
```

Each 150-update input sequence holds Right for 60, Left for 60 and neither for 30. The reference advances five ticks to align with initialization and the model advances three yields, including startup. At each sample, compare all 8 KiB of VRAM, all 8 KiB of WRAM, 160 bytes of OAM, LCDC, BGP and OBP0. PyBoy's completed screen shows the previous update. Compare those 23,040 pixels against the prior model snapshot. The alignment is fixed for these two programs, with no searching for a matching frame. This check does not compare every instruction, CPU register or interrupt.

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
