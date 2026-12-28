#!/usr/bin/env python3
"""Writes the synthetic datasets of a size into a folder:

    datasets/generate.py small datasets/data
    datasets/generate.py 1gb datasets/data/1gb
    datasets/generate.py 1gb-f20 datasets/data/1gb-f20    # 20 features, and no words

Uses a fixed seed and only the standard library. The files are compared with datasets/checksums.md5,
so every machine works with the same data. `--record` adds the checksums of a new size to that file.
"""
import functools
import hashlib
import itertools
import math
import random
import re
import sys
from pathlib import Path

SEED = 42
ROWS = {"small": 20_000, "medium": 1_000_000}
BYTES = {  # reached by whole rows
    "50mb": 50_000_000, "100mb": 100_000_000, "200mb": 200_000_000,
    "1gb": 1_000_000_000, "5gb": 5_000_000_000,
}
CHECKSUMS = Path(__file__).parent / "checksums.md5"


def rows_of(size):
    return range(ROWS[size]) if size in ROWS else itertools.count()


def blobs(rng, rows, features=8):
    """Points around 4 centres."""
    centres = [[rng.uniform(-10, 10) for _ in range(features)] for _ in range(4)]
    for _ in rows:
        yield ",".join(f"{rng.gauss(c, 1.0):.4f}" for c in rng.choice(centres))


def classes(rng, rows, features=10):
    """Features, and a label of 0 or 1 in the last column."""
    weights = [rng.uniform(-2, 2) for _ in range(features)]
    for _ in rows:
        x = [rng.gauss(0, 1) for _ in weights]
        p = 1 / (1 + math.exp(-sum(w * v for w, v in zip(weights, x))))
        yield ",".join(f"{v:.4f}" for v in x) + f",{int(rng.random() < p)}"


def words(rng, rows):
    """10 words per line; low numbers are more frequent."""
    for _ in rows:
        yield " ".join(f"word{int(rng.paretovariate(1.1))}" for _ in range(10))


def main():
    arguments = [a for a in sys.argv[1:] if a != "--record"]
    parts = re.fullmatch(r"([a-z0-9]+)(?:-f([1-9][0-9]*))?", arguments[0]) if arguments else None
    if len(arguments) != 2 or not parts or parts[1] not in {**ROWS, **BYTES}:
        sys.exit(f"usage: generate.py [--record] {'|'.join({**ROWS, **BYTES})}[-fFEATURES] FOLDER")
    name_of_size, folder = arguments[0], Path(arguments[1])
    size = parts[1]
    files = {"blobs.csv": blobs, "classes.csv": classes, "words.txt": words}
    if parts[2]:
        features = int(parts[2])
        files = {
            "blobs.csv": functools.partial(blobs, features=features),
            "classes.csv": functools.partial(classes, features=features),
        }
    folder.mkdir(parents=True, exist_ok=True)
    limit = BYTES.get(size, math.inf)
    known = dict(reversed(line.split()) for line in CHECKSUMS.read_text().splitlines())
    for name, lines in files.items():
        digest = hashlib.md5(usedforsecurity=False)
        written = 0
        with (folder / name).open("wb") as out:
            for line in lines(random.Random(f"{SEED}-{name}"), rows_of(size)):
                data = (line + "\n").encode()
                digest.update(data)
                written += out.write(data)
                if written >= limit:
                    break
        key, actual = f"{name_of_size}/{name}", digest.hexdigest()
        print(f"{actual} {key}")
        if key not in known and "--record" in sys.argv:
            with CHECKSUMS.open("a") as file:
                file.write(f"{actual}  {key}\n")
        elif key not in known:
            sys.exit(f"{key} has no checksum yet; use --record once, and commit checksums.md5")
        elif actual != known[key]:
            sys.exit(f"the checksum of {key} should be {known[key]}")


if __name__ == "__main__":
    main()
