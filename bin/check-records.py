#!/usr/bin/env python3
"""Checks run records: the C3 schema, and the rules for valid runs in the specification (§6.2).

Clock sync and the number of physical hosts are not checked here.
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

SCHEMA = Path(__file__).resolve().parent.parent / "contract" / "run-record.schema.json"


def problems(run, drivers, datasets):
    """What is wrong with a successful run."""
    if len(run["drivers"]) != drivers:
        yield f"has {len(run['drivers'])} drivers, expected {drivers}"
    for driver in run["drivers"]:
        name = f"driver {driver['rank']}"
        if driver["enforced"] != driver["requested"] or None in driver["enforced"].values():
            yield f"{name}: requested {driver['requested']}, enforced {driver['enforced']}"
        if not driver["usage"]:
            yield f"{name}: usage was not measured"
        elif driver["usage"]["oom_kills"]:
            yield f"{name}: the kernel stopped a process for lack of memory"
    for part in ("framework_commit", "predictor", "deploy"):
        if run["versions"][part] in (None, "unknown"):
            yield f"the {part} version is missing"
    if datasets:
        file = datasets / Path(run["dataset"]["uri"]).name
        if hashlib.md5(file.read_bytes(), usedforsecurity=False).hexdigest() != run["dataset"]["md5"]:
            yield "the checksum of the dataset differs"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("records", type=Path)
    parser.add_argument("--drivers", type=int, required=True)
    parser.add_argument("--succeeded", type=int, required=True, help="expected successful runs")
    parser.add_argument("--datasets", type=Path, help="folder to compare checksums with")
    args = parser.parse_args()

    formats = FormatChecker()
    if "date-time" not in formats.checkers:
        sys.exit("rfc3339-validator is missing, so times would not be checked")
    validator = Draft202012Validator(json.loads(SCHEMA.read_text()), format_checker=formats)
    found, succeeded = [], 0
    for number, line in enumerate(args.records.read_text().splitlines(), 1):
        run = json.loads(line)
        errors = [f"{e.json_path}: {e.message}" for e in validator.iter_errors(run)]
        if not errors and run["outcome"] == "succeeded":
            succeeded += 1
            errors = list(problems(run, args.drivers, args.datasets))
            timing = run["timing"]
            print(
                f"{run['workload']['name']}: {run['result']['iterations']} iterations, "
                f"{timing['processing_ms'] / 1000:.2f} s processing, "
                f"{timing['startup_ms'] / 1000:.2f} s startup"
            )
        found += [f"line {number}: {error}" for error in errors]
    if succeeded != args.succeeded:
        found.append(f"{succeeded} runs succeeded, expected {args.succeeded}")
    if found:
        sys.exit("\n".join(found))
    print(f"{succeeded} valid run records")


if __name__ == "__main__":
    main()
