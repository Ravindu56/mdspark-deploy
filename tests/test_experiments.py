"""python -m unittest discover tests"""
import importlib.util
import sys
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin"))


def load(path):
    spec = importlib.util.spec_from_file_location(path.stem.replace("-", "_"), path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


run = load(ROOT / "experiments" / "run.py")
summary = load(ROOT / "bin" / "summarize-records.py")


def matrix(name):
    return yaml.safe_load((ROOT / "experiments" / "matrices" / f"{name}.yaml").read_text())


def record(configuration, repetition, processing_ms, drivers=2, pilot=False, enforced_cpu=2):
    limits = {"cpu": 2, "memory_mib": 1024}
    return {
        "schema_version": 1, "run_id": f"{configuration}-{repetition}",
        "written_at": "2026-12-28T12:00:00Z", "outcome": "succeeded", "error": None,
        "versions": {"framework": "0.1.0", "framework_commit": "a", "predictor": "b", "deploy": "c",
                     "spark": "4.2.0", "java": "25", "mpi": "Open MPI v5.0.7"},
        "experiment": {"id": f"e/{configuration}/kmeans/small/{drivers}d",
                       "repetition": repetition, "pilot": pilot},
        "workload": {"name": "kmeans", "params": {}},
        "dataset": {"uri": "file:///data/input/small/blobs.csv", "bytes": 1000000, "md5": "0" * 32,
                    "rows": 10, "rows_used": 10, "features": 2},
        "sync": {"strategy": "allreduce", "topology": "star"},
        "allocation": {"mode": "static", "source": "static", "reason": None, "prediction": None},
        "timing": {"startup_ms": 1.0, "load_ms": 1.0, "processing_ms": processing_ms,
                   "total_ms": processing_ms + 2},
        "result": {"converged": True, "iterations": 1, "objective": 1.0},
        "drivers": [
            {"rank": r + 1, "host": f"node-{r}", "rows": 5, "cores": 2, "heap_mib": 512,
             "requested": limits, "enforced": {**limits, "cpu": enforced_cpu},
             "usage": {"samples": 1, "cpu_cores_mean": 1.0, "cpu_cores_p95": 1.0,
                       "memory_mib_p95": 512.0, "memory_mib_peak": 512.0, "oom_kills": 0}}
            for r in range(drivers)
        ],
        "iterations": [
            {"rank": r + 1, "iteration": 1, "compute_ms": 75.0, "sync_ms": 15.0,
             "barrier_wait_ms": 10.0, "total_ms": 100.0, "change": 0.0, "objective": 1.0}
            for r in range(drivers)
        ],
    }


class RunnerTest(unittest.TestCase):
    def test_every_matrix_expands_without_duplicates(self):
        for path in (ROOT / "experiments" / "matrices").glob("*.yaml"):
            runs = run.expand(yaml.safe_load(path.read_text()))
            self.assertEqual(path.stem, runs[0].experiment)
            self.assertEqual(len({r.output for r in runs}), len(runs))

    def test_order_and_options_of_the_scaling_grid(self):
        runs = run.expand(matrix("m3-scaling"))
        # 3 cases with one driver and 9 each with 2 and 4, for 2 sizes, a pilot and 3 repetitions.
        self.assertEqual(len(runs), (3 + 9 + 9) * 2 * 4)
        deployments = [r.deployment for r in runs]
        changes = sum(a != b for a, b in zip(deployments, deployments[1:]))
        self.assertEqual(changes, 2)
        self.assertEqual({r.repetition for r in runs[:6]}, {0})
        fedavg = next(r for r in runs if r.key == "F-fedavg/kmeans/1gb/4d")
        options = fedavg.options
        self.assertEqual(options[options.index("--max-iter") + 1], "4")
        words = next(r for r in runs if r.key == "B2/wordcount/1gb/4d")
        self.assertNotIn("--sync", words.options)

    def test_finished_runs_are_skipped_and_failed_ones_on_request(self):
        runs = run.expand(matrix("m3-smoke"))
        attempts = [{"key": r.key, "repetition": r.repetition, "exit_code": code}
                    for r, code in zip(runs, (0, 1))]
        self.assertEqual(run.pending(runs, attempts), runs[2:])
        self.assertEqual(run.pending(runs, attempts, retry_failed=True), runs[1:])

    def test_a_misspelt_field_is_refused(self):
        with self.assertRaisesRegex(ValueError, "repeats"):
            run.expand({**matrix("m3-smoke"), "repeats": 3})


class SummaryTest(unittest.TestCase):
    def test_medians_speedup_and_what_is_left_out(self):
        runs = [record("B1", 1, 4000.0, drivers=1)]
        runs += [record("F", i, ms) for i, ms in enumerate((1000.0, 2000.0, 9000.0), 1)]
        runs += [record("F", 0, 1.0, pilot=True), record("F", 4, 1.0, enforced_cpu=1)]
        rows, rejected = summary.summarise(runs, min_hosts=2)
        self.assertEqual([r["configuration"] for r in rows], ["B1", "F"])
        f = rows[1]
        self.assertEqual((f["runs"], f["processing_s"], f["speedup"]), (3, 2.0, 2.0))
        self.assertEqual((f["processing_s_min"], f["processing_s_max"]), (1.0, 9.0))
        self.assertAlmostEqual(f["sync_share"], 0.25)
        self.assertEqual(f["cpu_used_share"], 0.5)
        self.assertEqual(len(rejected), 1)

    def test_runs_on_too_few_hosts_are_left_out(self):
        one_host = record("F", 1, 1000.0)
        for driver in one_host["drivers"]:
            driver["host"] = "laptop"
        self.assertEqual(summary.summarise([one_host], min_hosts=2)[0], [])
        self.assertEqual(len(summary.summarise([one_host], min_hosts=1)[0]), 1)


if __name__ == "__main__":
    unittest.main()
