#!/usr/bin/env python3
"""Checks run records: the C3 schema, and the rules for valid runs in the specification (§6.2).

Clock sync is not checked here, but by `docker/swarm/stack.sh check`.
"""
import argparse
import sys
from pathlib import Path

import records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("records", type=Path)
    parser.add_argument("--drivers", type=int, help="expected drivers in every run")
    parser.add_argument("--succeeded", type=int, help="expected successful runs")
    parser.add_argument("--min-hosts", type=int, default=1, help="for runs with that many drivers")
    parser.add_argument("--datasets", type=Path, help="folder to compare checksums with")
    args = parser.parse_args()

    found, succeeded = [], 0
    for number, run in enumerate(records.read(args.records), 1):
        errors = records.problems(run, args.drivers, args.datasets, args.min_hosts)
        found += [f"line {number}: {error}" for error in errors]
        if run.get("outcome") == "succeeded":
            succeeded += 1
            if not errors:
                timing = run["timing"]
                print(
                    f"{run['workload']['name']}: {run['result']['iterations']} iterations, "
                    f"{timing['processing_ms'] / 1000:.2f} s processing, "
                    f"{timing['startup_ms'] / 1000:.2f} s startup"
                )
    if args.succeeded is not None and succeeded != args.succeeded:
        found.append(f"{succeeded} runs succeeded, expected {args.succeeded}")
    if found:
        sys.exit("\n".join(found))
    print(f"{succeeded} valid run records")


if __name__ == "__main__":
    main()
