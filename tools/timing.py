"""Summarize the JSON lines produced by the live validator."""

import json
import math
import statistics
import sys


def summarize(rows):
    startup, *updates = rows
    for i, row in enumerate((startup, *updates), start=1):
        if row["Command"] >> 8 != i:
            raise ValueError("missing or out-of-order command")
    yield f"Startup took {startup['FrameUs']} us over {startup['Scans']} scans"
    yield f"{len(updates)} updates, {sum(row['Bytes'] for row in updates)} guest bytes compared after startup"
    if not updates:
        return
    for field in ("Blocks", "Scans", "FrameUs", "RoundTripUs"):
        values = sorted(row[field] for row in updates)
        median = statistics.median(values)
        p95 = values[math.ceil(len(values) * 0.95) - 1]
        yield f"{field} min {values[0]}, median {median:g}, p95 {p95}, max {values[-1]}"


if __name__ == "__main__":
    for line in summarize(json.loads(row) for row in sys.stdin):
        print(line)
