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


def record(configuration, repetition, processing_ms, drivers=2, pilot=False, enforced_cpu=None, scale=1):
    limits = {"cpu": 2 * scale, "memory_mib": 1024 * scale}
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
             "requested": limits, "enforced": {**limits, "cpu": enforced_cpu or limits["cpu"]},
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
        # 3 cases for each of the 3 sizes of a single driver, and 12 each with 2 and 4 drivers, for
        # 2 sizes of data, a pilot and 3 repetitions.
        self.assertEqual(len(runs), (3 * 3 + 12 + 12) * 2 * 4)
        deployments = [r.deployment for r in runs]
        changes = sum(a != b for a, b in zip(deployments, deployments[1:]))
        self.assertEqual(changes, 4)
        self.assertEqual({r.repetition for r in runs[:6]}, {0})
        fedavg = next(r for r in runs if r.key == "F-fedavg/kmeans/1gb/4d")
        options = fedavg.options
        self.assertEqual(options[options.index("--max-iter") + 1], "4")
        words = next(r for r in runs if r.key == "B2/wordcount/1gb/4d")
        self.assertNotIn("--sync", words.options)
        on_spark = [r for r in runs if "spark" in r.options]
        self.assertEqual({r.key.split("/")[0] for r in on_spark}, {"B3"})
        self.assertEqual({r.key.split("/")[1] for r in on_spark}, {"kmeans", "logreg", "wordcount"})

    def test_large_single_drivers_have_the_resources_of_several(self):
        runs = run.expand(matrix("m3-scaling"))
        of = {r.key.split("/")[0] + r.key[-2:]: r.deployment for r in runs}
        for drivers in (2, 4):
            one, several = of[f"B1-total{drivers}1d"], of[f"F-allreduce{drivers}d"]
            for limit in ("cpus", "memory_mib", "heap_mib"):
                self.assertEqual(getattr(one, limit), drivers * getattr(several, limit))

    def test_predicted_limits_replace_the_static_ones(self):
        smoke = matrix("m4-smoke")
        self.assertEqual({r.deployment.cpus for r in run.expand(smoke)}, {2})
        answer = {"mode": "predicted", "source": "prediction", "reason": None, "prediction": {},
                  "cpu": 2.4, "memory_mib": 2752, "heap_mib": 2240}
        runs = run.expand(smoke, {
            "F-predicted/kmeans/small/2d": answer,
            "F-predicted/logreg/small/2d": {**answer, "source": "fallback", "reason": "no model"},
            "F-predicted/wordcount/small/2d": None,  # does not fit
        })
        of = {r.key.rsplit("/", 2)[0]: r for r in runs}
        self.assertNotIn("F-predicted/wordcount", of)
        predicted, fallback = of["F-predicted/kmeans"], of["F-predicted/logreg"]
        environment = predicted.deployment.environment()
        self.assertEqual((environment["DRIVER_CPUS"], environment["DRIVER_CORES"]), ("2.4", "2"))
        self.assertEqual(environment["DRIVER_HEAP_MIB"], "2240")
        self.assertEqual(fallback.deployment, of["F-static/logreg"].deployment)
        for r in (predicted, fallback):
            self.assertIn(f"/data/results/{r.allocation_file}", r.arguments())
        self.assertNotIn("--allocation", of["F-static/kmeans"].arguments())

    def test_a_sample_is_stable_and_covers_the_grid(self):
        training = matrix("m4-training")
        runs = run.expand(training)
        self.assertEqual([r.key for r in runs], [r.key for r in run.expand(training)])
        self.assertEqual(len(runs), 60 + 60 + 27)
        kmeans = [dict(zip(r.options[::2], r.options[1::2])) for r in runs if "/kmeans_" in r.key]
        for option, values in (("--k", {"4", "16"}), ("--max-iter", {"10", "30"}),
                               ("--sync", {"allreduce", "fedavg"})):
            self.assertEqual({o[option] for o in kmeans}, values)
        self.assertEqual(len({o["--input"] for o in kmeans}), 9)
        self.assertEqual({r.deployment.cores for r in runs}, {1, 2, 4})
        for r in runs:
            self.assertGreater(r.deployment.cpus, r.deployment.cores)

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

    def test_speedup_against_a_single_driver_with_equal_resources(self):
        runs = [record("B1", 1, 4000.0, drivers=1), record("B1-total2", 1, 3000.0, 1, scale=2),
                record("F", 1, 2000.0), record("F-large", 1, 1000.0, drivers=4)]
        rows = {r["configuration"]: r for r in summary.summarise(runs, min_hosts=2)[0]}
        self.assertEqual((rows["F"]["cpus"], rows["F"]["memory_mib"]), (4, 2048))
        self.assertEqual((rows["F"]["speedup"], rows["F"]["speedup_equal_total"]), (2.0, 1.5))
        self.assertIsNone(rows["F-large"]["speedup_equal_total"])

    def test_speedup_over_spark_with_containers_of_the_same_size(self):
        spark = {**record("B3", 1, 3000.0), "engine": "spark", "iterations": []}
        runs = [spark, record("F", 1, 2000.0), record("F-large", 1, 1000.0, drivers=4),
                record("B1-total2", 1, 1000.0, 1, scale=2)]
        rows = {r["configuration"]: r for r in summary.summarise(runs)[0]}
        self.assertEqual({name: r["speedup_over_spark"] for name, r in rows.items()},
                         {"B3": 1, "F": 1.5, "F-large": None, "B1-total2": None})
        self.assertIsNone(rows["B3"]["sync_share"])

    def test_cached_data_on_disk_is_reported_for_the_worst_driver(self):
        old, new = record("B1", 1, 1000.0), record("F", 1, 1000.0)
        for driver, mib in zip(new["drivers"], (0, 700.5)):
            driver["cache_on_disk_mib"] = mib
        rows = summary.summarise([old, new])[0]
        self.assertEqual([r["cache_on_disk_mib"] for r in rows], [None, 700.5])

    def test_runs_on_too_few_hosts_are_left_out(self):
        one_host = record("F", 1, 1000.0)
        for driver in one_host["drivers"]:
            driver["host"] = "laptop"
        self.assertEqual(summary.summarise([one_host], min_hosts=2)[0], [])
        self.assertEqual(len(summary.summarise([one_host], min_hosts=1)[0]), 1)


if __name__ == "__main__":
    unittest.main()
