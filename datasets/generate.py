#!/usr/bin/env python3
"""Writes the synthetic datasets of a size into a folder:

    datasets/generate.py small datasets/data

Uses a fixed seed and only the standard library. The files are compared with datasets/checksums.md5,
so every machine works with the same data.
"""
import hashlib
import math
import random
import sys
from pathlib import Path

SEED = 42
ROWS = {"small": 20_000, "medium": 1_000_000}


def blobs(rng, rows):
    """8 features around 4 centres."""
    centres = [[rng.uniform(-10, 10) for _ in range(8)] for _ in range(4)]
    for _ in range(rows):
        yield ",".join(f"{rng.gauss(c, 1.0):.4f}" for c in rng.choice(centres))


def classes(rng, rows):
    """10 features, and a label of 0 or 1 in the last column."""
    weights = [rng.uniform(-2, 2) for _ in range(10)]
    for _ in range(rows):
        x = [rng.gauss(0, 1) for _ in weights]
        p = 1 / (1 + math.exp(-sum(w * v for w, v in zip(weights, x))))
        yield ",".join(f"{v:.4f}" for v in x) + f",{int(rng.random() < p)}"


def words(rng, rows):
    """10 words per line; low numbers are more frequent."""
    for _ in range(rows):
        yield " ".join(f"word{int(rng.paretovariate(1.1))}" for _ in range(10))


def main():
    if len(sys.argv) != 3 or sys.argv[1] not in ROWS:
        sys.exit(f"usage: generate.py {'|'.join(ROWS)} FOLDER")
    size, folder = sys.argv[1], Path(sys.argv[2])
    folder.mkdir(parents=True, exist_ok=True)
    known = dict(
        reversed(line.split())
        for line in (Path(__file__).parent / "checksums.md5").read_text().splitlines()
    )
    for name, lines in (("blobs.csv", blobs), ("classes.csv", classes), ("words.txt", words)):
        digest = hashlib.md5(usedforsecurity=False)
        with (folder / name).open("wb") as out:
            for line in lines(random.Random(f"{SEED}-{name}"), ROWS[size]):
                data = (line + "\n").encode()
                digest.update(data)
                out.write(data)
        actual, expected = digest.hexdigest(), known.get(f"{size}/{name}")
        print(f"{actual} {size}/{name}")
        if actual != expected:
            sys.exit(f"the checksum of {size}/{name} should be {expected}")


if __name__ == "__main__":
    main()
