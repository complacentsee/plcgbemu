"""Assemble a separate playable variant of the pinned Bricks tutorial."""

import hashlib
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

SOURCE = Path("build/source")
OUTPUT = Path("build/bricks-play.gb")
PADDLE = Path(__file__).resolve().parents[1] / "examples/bricks/paddle.asm"


def assemble(source=SOURCE):
    original = (source / "main.asm").read_text()
    hardware = (source / "hardware.inc").read_bytes()
    if (
        hashlib.sha256(original.encode()).hexdigest()
        != "b8eabcebea9e7a1ec3435cbeb7178c7c74d7545fff941837ac985cb083fc227a"
        or hashlib.sha256(hardware).hexdigest()
        != "1af9ce706d9dbdf296f3812820796370890b8548422af8dc2df937b0bf26f57c"
    ):
        raise ValueError("expected the pinned Bricks sources in docs/validation.md")
    # Keep the original input and boundary logic. Send all its exits to the
    # collision check, after both sprites have moved for this update.
    start = original.index("BounceDone:\n") + len("BounceDone:\n")
    move = original.index("call Input", start)
    end = original.index("; Convert a pixel position", move)
    movement = (
        original[move:end].replace(", Main", ", CheckPaddle").replace("jp Main", "jp CheckPaddle")
    )
    patched = original[:start] + "\t" + movement + PADDLE.read_text() + "\n" + original[end:]
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "main.asm").write_text(patched)
        (work / "hardware.inc").write_bytes(hardware)
        for command in (
            ["rgbasm", "-o", "main.o", "main.asm"],
            ["rgblink", "-p", "255", "-o", "play.gb", "main.o"],
            ["rgbfix", "-f", "hg", "-p", "255", "play.gb"],
        ):
            subprocess.run(command, cwd=work, check=True)
        return (work / "play.gb").read_bytes()


if __name__ == "__main__":
    OUTPUT.write_bytes(assemble())
    print(f"Wrote {OUTPUT}")
