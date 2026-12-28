#!/usr/bin/env python3
"""Summarises the valid, measured runs of an experiment, one row per configuration.

    bin/summarize-records.py experiments/results/m3-scaling/runs.jsonl > summary.csv

Every value is the median over the repetitions. Times also have their smallest and largest value.
Pilots and failed runs are left out; invalid runs are left out and named on stderr. The metrics are
those of the specification (§8). `speedup` compares the processing time with configuration B1 of the
same workload and size, and `speedup_equal_total` with the single driver (B1 or B1-...) that has as
many CPUs and as much memory as all drivers of the row together. `speedup_over_spark` compares with
ordinary Spark (`engine: spark`), with as many executors of the same size as the row has drivers.

`cache_on_disk_mib` is the cached data that one driver had to keep on disk, for the driver with the
most. Rows above 0 are named on stderr: these runs were short of memory, so a speed-up from them or
against them is partly the effect of memory.
"""
import argparse
import csv
import statistics
import sys
from collections import defaultdict
from pathlib import Path

import records


def median(values):
    values = [v for v in values if v is not None]
    return statistics.median(values) if values else None


def metrics(run):
    timing, drivers, iterations = run["timing"], run["drivers"], run["iterations"]
    spent = sum(i["total_ms"] for i in iterations)
    waited = sum(i["sync_ms"] + i["barrier_wait_ms"] for i in iterations)
    usage = [d["usage"] for d in drivers]
    limits = [d["enforced"] for d in drivers]
    return {
        "total_s": timing["total_ms"] / 1000,
        "processing_s": timing["processing_ms"] / 1000,
        "startup_s": timing["startup_ms"] / 1000,
        "load_s": None if timing["load_ms"] is None else timing["load_ms"] / 1000,
        "iterations": run["result"]["iterations"],
        "objective": run["result"]["objective"],
        "sync_share": waited / spent if spent else None,
        "throughput_mb_s": run["dataset"]["bytes"] / 1e6 / (timing["processing_ms"] / 1000),
        "cpu_used_share": statistics.mean(
            u["cpu_cores_mean"] / limit["cpu"] for u, limit in zip(usage, limits)
        ),
        "memory_peak_share": max(
            u["memory_mib_peak"] / limit["memory_mib"] for u, limit in zip(usage, limits)
        ),
        "cache_on_disk_mib": max(
            (d["cache_on_disk_mib"] for d in drivers if d.get("cache_on_disk_mib") is not None),
            default=None,
        ),
        "throttled_s": sum(u.get("cpu_throttled_ms") or 0 for u in usage) / 1000,
    }


def summarise(runs, min_hosts=1, datasets=None):
    """Rows, and the reasons for which runs were left out."""
    groups, rejected = defaultdict(list), []
    for number, run in enumerate(runs, 1):
        experiment = run.get("experiment")
        if run.get("outcome") != "succeeded" or not experiment or experiment["pilot"]:
            continue
        errors = records.problems(run, datasets=datasets, min_hosts=min_hosts)
        if errors:
            rejected.append(f"line {number} ({experiment['id']}): {'; '.join(errors)}")
        else:
            groups[experiment["id"]].append(run)

    rows = []
    for name, group in groups.items():
        # Written by experiments/run.py: experiment/configuration/workload/size/drivers
        _, configuration, workload, size, _ = name.split("/")
        values = [metrics(run) for run in group]
        row = {
            "configuration": configuration,
            "engine": group[0].get("engine", "mdspark"),
            "workload": workload,
            "size": size,
            "drivers": len(group[0]["drivers"]),
            "hosts": max(len({d["host"] for d in run["drivers"]}) for run in group),
            "runs": len(group),
            "limits_from": " ".join(sorted({run["allocation"]["source"] for run in group})),
            "cpus": sum(d["requested"]["cpu"] for d in group[0]["drivers"]),
            "memory_mib": sum(d["requested"]["memory_mib"] for d in group[0]["drivers"]),
        }
        for metric in values[0]:
            row[metric] = median(v[metric] for v in values)
            if metric in ("total_s", "processing_s"):
                row[f"{metric}_min"] = min(v[metric] for v in values)
                row[f"{metric}_max"] = max(v[metric] for v in values)
        versions = {(r["versions"]["framework_commit"], r["versions"]["deploy"]) for r in group}
        row["versions"] = " ".join(sorted("+".join(v) for v in versions))
        rows.append(row)

    single = {
        (r["workload"], r["size"]): r["processing_s"] for r in rows if r["configuration"] == "B1"
    }
    resources = ("workload", "size", "cpus", "memory_mib")
    equal = {
        tuple(r[k] for k in resources): r["processing_s"]
        for r in rows if r["configuration"].split("-")[0] == "B1"
    }
    cluster = {
        tuple(r[k] for k in ("drivers", *resources)): r["processing_s"]
        for r in rows if r["engine"] == "spark"
    }
    for row in rows:
        base = single.get((row["workload"], row["size"]))
        row["speedup"] = base / row["processing_s"] if base else None
        base = equal.get(tuple(row[k] for k in resources))
        row["speedup_equal_total"] = base / row["processing_s"] if base else None
        base = cluster.get(tuple(row[k] for k in ("drivers", *resources)))
        row["speedup_over_spark"] = base / row["processing_s"] if base else None
    order = ("workload", "size", "configuration", "drivers")
    return sorted(rows, key=lambda r: tuple(r[k] for k in order)), rejected


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("records", type=Path)
    parser.add_argument("--min-hosts", type=int, default=2, help="use 1 for development runs")
    parser.add_argument("--datasets", type=Path, help="folder to compare checksums with")
    args = parser.parse_args()
    rows, rejected = summarise(records.read(args.records), args.min_hosts, args.datasets)
    for reason in rejected:
        print(f"left out: {reason}", file=sys.stderr)
    for row in rows:
        if row["cache_on_disk_mib"]:
            print(
                f"short of memory: {row['configuration']}/{row['workload']}/{row['size']}/"
                f"{row['drivers']}d kept {row['cache_on_disk_mib']:.0f} MiB of its cache on disk",
                file=sys.stderr,
            )
    if not rows:
        sys.exit("no valid measured runs")
    writer = csv.DictWriter(sys.stdout, fieldnames=rows[0].keys())
    writer.writeheader()
    for row in rows:
        writer.writerow({k: round(v, 6) if isinstance(v, float) else v for k, v in row.items()})


if __name__ == "__main__":
    main()
