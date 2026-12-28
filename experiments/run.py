#!/usr/bin/env python3
"""Runs an experiment matrix on the Swarm stack, unattended.

    experiments/run.py experiments/matrices/m3-smoke.yaml --plan     # only print the runs
    experiments/run.py experiments/matrices/m3-smoke.yaml

Results go to experiments/results/<id>/: runs.jsonl with the run records, progress.jsonl with every
attempt, and logs/. Start the same command again to continue after an interruption; finished runs are
skipped. --retry-failed also repeats failed runs.

Order: runs that need the same drivers are grouped, because changing the drivers means a new
deployment. In a group, all pilots come first. Then each repetition goes through all configurations,
so that a slow change in the lab affects all of them. If a pilot fails, its configuration is skipped.
"""
import argparse
import dataclasses
import json
import os
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
STACK = ROOT / "docker" / "swarm" / "stack.sh"
FIELDS = {"id", "repeat", "pilot", "timeout_s", "cooldown_s", "driver", "coordinator", "drivers",
          "sizes", "workloads", "configurations"}
BATCH = {"wordcount"}  # these have no synchronisation options
MAX_FAILURES = 3


@dataclasses.dataclass(frozen=True)
class Deployment:
    drivers: int
    cpus: int
    memory_mib: int
    heap_mib: int
    coordinator_heap_mib: int

    def environment(self):
        return {
            "DRIVERS": str(self.drivers),
            "DRIVER_CPUS": str(self.cpus),
            "DRIVER_MEMORY_MIB": str(self.memory_mib),
            "DRIVER_HEAP_MIB": str(self.heap_mib),
            "COORDINATOR_HEAP_MIB": str(self.coordinator_heap_mib),
        }


@dataclasses.dataclass(frozen=True)
class Run:
    experiment: str
    key: str  # configuration/workload/size/drivers
    repetition: int  # 0 is the pilot
    deployment: Deployment
    options: tuple

    @property
    def pilot(self):
        return self.repetition == 0

    @property
    def output(self):
        return f"{self.experiment}/{self.key}/r{self.repetition}"

    def arguments(self):
        return [
            *self.options,
            "--output", f"/data/results/{self.output}",
            "--experiment", f"{self.experiment}/{self.key}",
            "--repetition", str(self.repetition),
            "--pilot", str(self.pilot).lower(),
        ]


def expand(matrix):
    """All runs of a matrix, in the order in which they are carried out."""
    unknown = matrix.keys() - FIELDS
    if unknown:
        raise ValueError(f"unknown fields in the matrix: {', '.join(sorted(unknown))}")
    cases = []
    for name, configuration in matrix["configurations"].items():
        extra = configuration.keys() - {"drivers", "driver", "workloads", "args"}
        if extra:
            raise ValueError(f"unknown fields in {name}: {', '.join(sorted(extra))}")
        for part in (name, matrix["id"]):
            if "/" in part:
                raise ValueError(f"'{part}' must not contain a slash")
        limits = {**matrix["driver"], **configuration.get("driver", {})}
        for drivers in configuration.get("drivers", matrix["drivers"]):
            deployment = Deployment(
                drivers, **limits, coordinator_heap_mib=matrix["coordinator"]["heap_mib"]
            )
            for workload in configuration.get("workloads", matrix["workloads"]):
                settings = matrix["workloads"][workload]
                own = {} if workload in BATCH else configuration.get("args", {})
                options = {**settings.get("args", {}), **own}
                for size in matrix["sizes"]:
                    arguments = ["--workload", workload]
                    arguments += ["--input", f"/data/input/{size}/{settings['file']}"]
                    for option, value in options.items():
                        text = str(value).lower() if isinstance(value, bool) else str(value)
                        arguments += [f"--{option}", text]
                    key = f"{name}/{workload}/{size}/{drivers}d"
                    cases.append((key, deployment, tuple(arguments)))

    first = 0 if matrix.get("pilot", True) else 1
    return [
        Run(matrix["id"], key, repetition, deployment, options)
        for group in dict.fromkeys(deployment for _, deployment, _ in cases)
        for repetition in range(first, matrix.get("repeat", 3) + 1)
        for key, deployment, options in cases
        if deployment == group
    ]


def pending(runs, attempts, retry_failed=False):
    """The runs that are still to do, given earlier attempts."""
    last = {(a["key"], a["repetition"]): a["exit_code"] for a in attempts}
    def wanted(run):
        code = last.get((run.key, run.repetition))
        if code is None:
            return True
        return code != 0 and retry_failed
    return [run for run in runs if wanted(run)]


class Runner:
    def __init__(self, matrix, results):
        self.timeout = matrix.get("timeout_s", 3600)
        self.cooldown = matrix.get("cooldown_s", 15)
        self.results = results
        self.deployment = None

    def stack(self, *arguments, **options):
        environment = {**os.environ, **self.deployment.environment()}
        return subprocess.run([STACK, *arguments], env=environment, check=True, **options)

    def deploy(self, deployment):
        """Starts new drivers, so that nothing is left over from earlier runs."""
        self.deployment = deployment
        self.stack("down")
        self.stack("up")
        self.stack("check")

    def execute(self, run):
        """Returns the exit code, or 124 after a timeout."""
        log = self.results / "logs" / f"{run.key.replace('/', '_')}_r{run.repetition}.log"
        environment = {**os.environ, **run.deployment.environment()}
        with log.open("ab") as output:
            process = subprocess.Popen(
                [STACK, "run", *run.arguments()],
                env=environment, stdout=output, stderr=subprocess.STDOUT, start_new_session=True,
            )
            try:
                return process.wait(self.timeout)
            except BaseException as error:
                # The next deployment removes whatever is left of the job.
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(30)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
                if isinstance(error, subprocess.TimeoutExpired):
                    return 124
                raise

    def collect(self, run, known):
        """Copies the new record of a run. Returns whether there was one."""
        try:
            text = self.stack("cat", f"{run.output}/runs.jsonl", stdout=subprocess.PIPE).stdout
        except subprocess.CalledProcessError:
            return False
        new = [line for line in text.decode().splitlines() if json.loads(line)["run_id"] not in known]
        with (self.results / "runs.jsonl").open("a") as file:
            for line in new:
                known.add(json.loads(line)["run_id"])
                file.write(line + "\n")
        return bool(new)


def read_lines(path):
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("matrix", type=Path)
    parser.add_argument("--plan", action="store_true", help="print the runs and stop")
    parser.add_argument("--retry-failed", action="store_true")
    parser.add_argument("--allow-dirty", action="store_true", help="permit uncommitted changes")
    args = parser.parse_args()
    matrix = yaml.safe_load(args.matrix.read_text())
    runs = expand(matrix)
    results = ROOT / "experiments" / "results" / matrix["id"]
    attempts = read_lines(results / "progress.jsonl")
    todo = pending(runs, attempts, args.retry_failed)

    if args.plan:
        for run in todo:
            print(f"{run.key} r{run.repetition}: {' '.join(run.options)}")
        groups = len({run.deployment for run in todo})
        print(f"{len(todo)} of {len(runs)} runs to do, in {groups} deployments")
        return
    changes = subprocess.run(
        ["git", "-C", ROOT, "status", "--porcelain"], check=True, stdout=subprocess.PIPE
    ).stdout
    if changes and not args.allow_dirty:
        sys.exit("the tree has uncommitted changes, so the records would not name a version")

    (results / "logs").mkdir(parents=True, exist_ok=True)
    # The matrix must not change between the parts of an experiment.
    copy = results / "matrix.yaml"
    if copy.exists() and copy.read_text() != args.matrix.read_text():
        sys.exit(f"{args.matrix} differs from {copy}; give the new matrix another id")
    copy.write_text(args.matrix.read_text())

    known = {record["run_id"] for record in read_lines(results / "runs.jsonl")}
    # A retry clears a failed pilot, so only its last attempt counts.
    pilots = {a["key"]: a["exit_code"] for a in attempts if a["repetition"] == 0}
    runner, failures = Runner(matrix, results), 0
    for number, run in enumerate(todo, 1):
        if not run.pilot and pilots.get(run.key, 0) != 0:
            print(f"[{number}/{len(todo)}] {run.key} r{run.repetition}: skipped, its pilot failed")
            continue
        if runner.deployment != run.deployment:
            runner.deploy(run.deployment)
        started, clock = datetime.now(timezone.utc), time.monotonic()
        code = runner.execute(run)
        wall = time.monotonic() - clock
        if not runner.collect(run, known) and code == 0:
            code = 125  # a success without a record is of no use
        attempt = {
            "key": run.key, "repetition": run.repetition, "exit_code": code,
            "wall_s": round(wall, 1), "started_at": started.isoformat(timespec="seconds"),
        }
        with (results / "progress.jsonl").open("a") as file:
            file.write(json.dumps(attempt) + "\n")
        print(f"[{number}/{len(todo)}] {run.key} r{run.repetition}: exit {code}, {wall:.0f} s",
              flush=True)
        if run.pilot:
            pilots[run.key] = code
        failures = failures + 1 if code else 0
        if failures == MAX_FAILURES:
            sys.exit(f"{MAX_FAILURES} runs failed in a row; see {results / 'logs'}")
        if code:
            runner.deployment = None  # start with new drivers after a failure
        time.sleep(runner.cooldown)
    print(f"done; next: bin/summarize-records.py {results / 'runs.jsonl'}")


if __name__ == "__main__":
    main()
