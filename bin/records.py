"""Reads and checks run records (contract C3). Used by the scripts in this folder and experiments/."""
import functools
import hashlib
import json
import sys
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlparse

from jsonschema import Draft202012Validator, FormatChecker

SCHEMA = Path(__file__).resolve().parent.parent / "contract" / "run-record.schema.json"
INPUT = PurePosixPath("/data/input")


@functools.lru_cache
def validator():
    formats = FormatChecker()
    if "date-time" not in formats.checkers:
        sys.exit("rfc3339-validator is missing, so times would not be checked")
    return Draft202012Validator(json.loads(SCHEMA.read_text()), format_checker=formats)


@functools.lru_cache
def checksum(path):
    with open(path, "rb") as file:
        return hashlib.file_digest(file, lambda: hashlib.md5(usedforsecurity=False)).hexdigest()


def read(path):
    return [json.loads(line) for line in Path(path).read_text().splitlines()]


def problems(run, drivers=None, datasets=None, min_hosts=1):
    """Why a run is not valid by the schema and the rules of the specification (§6.2).

    Failed runs only have to match the schema. Clock sync is checked by `stack.sh check`.
    `min_hosts` applies to runs with that many drivers or more.
    """
    errors = [f"{e.json_path}: {e.message}" for e in validator().iter_errors(run)]
    if errors or run["outcome"] != "succeeded":
        return errors
    found = []
    if drivers is not None and len(run["drivers"]) != drivers:
        found.append(f"has {len(run['drivers'])} drivers, expected {drivers}")
    hosts = {driver["host"] for driver in run["drivers"]}
    if len(hosts) < min_hosts <= len(run["drivers"]):
        found.append(f"used {len(hosts)} hosts, expected at least {min_hosts}")
    for driver in run["drivers"]:
        name = f"driver {driver['rank']}"
        if driver["enforced"] != driver["requested"] or None in driver["enforced"].values():
            found.append(f"{name}: requested {driver['requested']}, enforced {driver['enforced']}")
        if not driver["usage"]:
            found.append(f"{name}: usage was not measured")
        elif driver["usage"]["oom_kills"]:
            found.append(f"{name}: the kernel stopped a process for lack of memory")
    for part in ("framework_commit", "predictor", "deploy"):
        if run["versions"][part] in (None, "unknown"):
            found.append(f"the {part} version is missing")
        elif run["versions"][part].endswith("-dirty"):
            found.append(f"the {part} version has uncommitted changes")
    if datasets:
        name = PurePosixPath(unquote(urlparse(run["dataset"]["uri"]).path)).relative_to(INPUT)
        if checksum(Path(datasets) / name) != run["dataset"]["md5"]:
            found.append("the checksum of the dataset differs")
    return found
