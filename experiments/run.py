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

Configurations with `allocation: predicted` get their limits from the predictor before the first run.
The answers are kept in allocations.json, so that all runs of an experiment use the same limits.

Configurations with `engine: spark` run on ordinary Spark: one Spark driver next to the coordinator,
and an executor in each driver's container.
"""
import argparse
import dataclasses
import itertools
import json
import os
import random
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
          "sizes", "workloads", "configurations", "sample"}
CONFIGURATION_FIELDS = {"drivers", "driver", "workloads", "args", "allocation", "engine"}
BATCH = {"wordcount"}  # these have no synchronisation options
MAX_FAILURES = 3
DOES_NOT_FIT = 3  # exit code of `stack.sh allocate`


@dataclasses.dataclass(frozen=True)
class Deployment:
    drivers: int
    cores: int
    cpus: float
    memory_mib: int
    heap_mib: int
    coordinator_heap_mib: int

    def environment(self):
        return {
            "DRIVERS": str(self.drivers),
            "DRIVER_CORES": str(self.cores),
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
    allocation: str | None = None  # output of `stack.sh allocate`

    @property
    def pilot(self):
        return self.repetition == 0

    @property
    def output(self):
        return f"{self.experiment}/{self.key}/r{self.repetition}"

    @property
    def allocation_file(self):
        return f"{self.experiment}/{self.key}/allocation.json"

    def arguments(self):
        return [
            *self.options,
            *(["--allocation", f"/data/results/{self.allocation_file}"] if self.allocation else []),
            "--output", f"/data/results/{self.output}",
            "--experiment", f"{self.experiment}/{self.key}",
            "--repetition", str(self.repetition),
            "--pilot", str(self.pilot).lower(),
        ]


@dataclasses.dataclass(frozen=True)
class Case:
    """A configuration with one workload, size and number of drivers, before its limits are known."""
    key: str
    workload: str
    deployment: Deployment  # with the static limits
    options: tuple
    predicted: bool


def variants(name, arguments):
    """Every combination of the arguments that have a list of values, with a name for each."""
    lists = {option: v for option, v in arguments.items() if isinstance(v, list)}
    for values in itertools.product(*lists.values()):
        chosen = dict(zip(lists, values))
        yield "_".join([name, *(f"{o}-{v}" for o, v in chosen.items())]), {**arguments, **chosen}


def cases_of(matrix):
    """All cases, or with `sample: N` the same N random ones for each workload every time."""
    cases = all_cases(matrix)
    if "sample" not in matrix:
        return cases
    chosen = set()
    for workload in matrix["workloads"]:
        keys = [case.key for case in cases if case.workload == workload]
        rng = random.Random(f"{matrix['id']}-{workload}")
        chosen.update(rng.sample(keys, min(matrix["sample"], len(keys))))
    return [case for case in cases if case.key in chosen]


def all_cases(matrix):
    unknown = matrix.keys() - FIELDS
    if unknown:
        raise ValueError(f"unknown fields in the matrix: {', '.join(sorted(unknown))}")
    cases = []
    for name, configuration in matrix["configurations"].items():
        extra = configuration.keys() - CONFIGURATION_FIELDS
        if extra:
            raise ValueError(f"unknown fields in {name}: {', '.join(sorted(extra))}")
        for part in (name, matrix["id"]):
            if "/" in part:
                raise ValueError(f"'{part}' must not contain a slash")
        allocation = configuration.get("allocation", "static")
        if allocation not in ("static", "predicted"):
            raise ValueError(f"unknown allocation in {name}: {allocation}")
        engine = configuration.get("engine", "mdspark")
        if engine not in ("mdspark", "spark"):
            raise ValueError(f"unknown engine in {name}: {engine}")
        limits = {**matrix["driver"], **configuration.get("driver", {})}
        cores = limits.pop("cores", int(limits["cpus"]))
        for drivers in configuration.get("drivers", matrix["drivers"]):
            deployment = Deployment(
                drivers, cores=cores, **limits, coordinator_heap_mib=matrix["coordinator"]["heap_mib"]
            )
            for workload in configuration.get("workloads", matrix["workloads"]):
                settings = matrix["workloads"][workload]
                own = {} if workload in BATCH else configuration.get("args", {})
                options = {**settings.get("args", {}), **own}
                for size, (variant, chosen) in itertools.product(
                    settings.get("sizes", matrix["sizes"]), variants(workload, options)
                ):
                    arguments = ["--workload", workload]
                    arguments += ["--input", f"/data/input/{size}/{settings['file']}"]
                    if engine != "mdspark":
                        arguments += ["--engine", engine]
                    for option, value in chosen.items():
                        text = str(value).lower() if isinstance(value, bool) else str(value)
                        arguments += [f"--{option}", text]
                    key = f"{name}/{variant}/{size}/{drivers}d"
                    cases.append(Case(
                        key, workload, deployment, tuple(arguments), allocation == "predicted"
                    ))
    return cases


def apply_allocation(deployment, allocation):
    """The limits to use. A fallback keeps the static ones, and so also the heap of the matrix."""
    if allocation["source"] != "prediction":
        return deployment
    return dataclasses.replace(
        deployment, cpus=allocation["cpu"], memory_mib=allocation["memory_mib"],
        heap_mib=allocation["heap_mib"],
    )


def expand(matrix, allocations=None):
    """All runs of a matrix, in the order in which they are carried out.

    `allocations` holds the predictor's limits by key. A key whose value is None did not fit on the
    nodes and has no runs. Without an entry, a run has the static limits.
    """
    allocations = allocations or {}
    cases = []
    for case in cases_of(matrix):
        allocation = allocations.get(case.key) if case.predicted else None
        if case.predicted and case.key in allocations and allocation is None:
            continue
        deployment = apply_allocation(case.deployment, allocation) if allocation else case.deployment
        text = json.dumps(allocation) if allocation else None
        cases.append((case.key, deployment, case.options, text))

    first = 0 if matrix.get("pilot", True) else 1
    return [
        Run(matrix["id"], key, repetition, deployment, options, allocation)
        for group in dict.fromkeys(deployment for _, deployment, _, _ in cases)
        for repetition in range(first, matrix.get("repeat", 3) + 1)
        for key, deployment, options, allocation in cases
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


def allocate(cases, file):
    """Asks for the limits that are not in `file` yet, and returns all."""
    known = json.loads(file.read_text()) if file.exists() else {}
    for case in cases:
        if not case.predicted or case.key in known:
            continue
        done = subprocess.run(
            [STACK, "allocate", *case.options], stdout=subprocess.PIPE,
            env={**os.environ, **case.deployment.environment()},
        )
        if done.returncode not in (0, DOES_NOT_FIT):
            sys.exit(f"no limits for {case.key}: stack.sh allocate ended with {done.returncode}")
        known[case.key] = json.loads(done.stdout) if done.returncode == 0 else None
        file.write_text(json.dumps(known, indent=2) + "\n")
    return known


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
        if run.allocation:
            self.stack("put", run.allocation_file, input=run.allocation.encode())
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
    results = ROOT / "experiments" / "results" / matrix["id"]
    limits_file = results / "allocations.json"
    allocations = json.loads(limits_file.read_text()) if limits_file.exists() else {}
    runs = expand(matrix, allocations)
    attempts = read_lines(results / "progress.jsonl")
    todo = pending(runs, attempts, args.retry_failed)

    if args.plan:
        for run in todo:
            print(f"{run.key} r{run.repetition}: {' '.join(run.options)}")
        groups = len({run.deployment for run in todo})
        print(f"{len(todo)} of {len(runs)} runs to do, in {groups} deployments")
        open_ = sum(case.predicted and case.key not in allocations for case in cases_of(matrix))
        if open_:
            print(f"{open_} configurations get their limits from the predictor when the runs start")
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

    allocations = allocate(cases_of(matrix), limits_file)
    for key in (key for key, allocation in allocations.items() if allocation is None):
        print(f"{key}: skipped, its drivers do not fit on the nodes")
    todo = pending(expand(matrix, allocations), attempts, args.retry_failed)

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
