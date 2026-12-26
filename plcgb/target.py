"""Controller project metadata and scheduler limits, separate from the SM83."""

import json
import re
from dataclasses import dataclass, fields
from pathlib import Path


@dataclass(frozen=True)
class Schedule:
    blocks_per_scan: int = 16
    max_scans: int = 1024
    init_words: int = 256

    def __post_init__(self):
        for field in fields(self):
            if type(getattr(self, field.name)) is not int:
                raise ValueError(f"{field.name} must be an integer")
        if not 1 <= self.blocks_per_scan <= 64 or not 1 <= self.max_scans <= 65536:
            raise ValueError("expected 1–64 blocks per scan and 1–65536 scans per request")
        if not 1 <= self.init_words <= 1024 or 32768 % self.init_words:
            raise ValueError("init_words must divide 32768 and be between 1 and 1024")


@dataclass(frozen=True)
class Target:
    processor: str
    software_revision: str
    minor_revision: int
    schedule: Schedule = Schedule()
    time_slice: int = 20

    def __post_init__(self):
        if not isinstance(self.processor, str) or not re.fullmatch(
            r"[0-9]{4}-[A-Z][A-Z0-9]{1,14}", self.processor
        ):
            raise ValueError("invalid Logix processor catalog number")
        if not isinstance(self.software_revision, str) or not re.fullmatch(
            r"[1-9][0-9]\.\d{2}", self.software_revision
        ):
            raise ValueError("expected software_revision like 20.01")
        if type(self.minor_revision) is not int or not 0 <= self.minor_revision <= 255:
            raise ValueError("invalid project minor revision")
        if type(self.time_slice) is not int or not 1 <= self.time_slice <= 99:
            raise ValueError("time_slice must be a whole percentage from 1 to 99")
        if not isinstance(self.schedule, Schedule):
            raise TypeError("invalid execution schedule")

    @property
    def major_revision(self):
        return self.software_revision.split(".")[0]


DEFAULT = Target("1756-L61", "20.01", 11)


def load(path: Path | None) -> Target:
    if path is None:
        return DEFAULT
    raw = json.loads(path.read_text(encoding="utf-8"))
    try:
        if not isinstance(raw, dict):
            raise TypeError("expected a JSON profile object")
        schedule = Schedule(**raw.pop("schedule", {}))
        return Target(**raw, schedule=schedule)
    except TypeError as error:
        raise ValueError(f"invalid controller profile: {error}") from error
