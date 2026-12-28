# Tested combinations

`versions.env` holds the current combination. CI builds it and runs the M2 gate
(`docker/compose/gate.sh`) for every pull request. No combination has run on several hosts yet.

| Date | Framework | Predictor | Target | Tested |
| --- | --- | --- | --- | --- |
| 2026-12-29 | `c93c1ffe7bc5` | `bbfcbde27af0` (no model) | Swarm, one node, Docker 29.10 | `m3-smoke` with B3; Allreduce and B3 on 1 GB with 2 drivers |
| 2026-12-28 | `181cc4842e8f` | `bbfcbde27af0` (no model) | Swarm, one node, Docker 29.10 | `m4-smoke` with the fallback, and with a fake predictor |
| 2026-12-28 | `a2905c420493` | `bbfcbde27af0` (no model) | Compose, one host | K-Means and logistic regression on 1 GB, with 1 and 2 drivers |
| 2026-12-28 | `d7668fbc7105` | `bbfcbde27af0` (no model) | Compose, one host | K-Means and WordCount on 100 MB, with one driver of 2 and 8 CPUs, and with 4 drivers |
| 2026-12-28 | `3c23140b95f9` | `bbfcbde27af0` (no model) | Compose, one host | The M2 gate in CI |
| 2026-12-28 | `3c23140b95f9` | `bbfcbde27af0` (no model) | Swarm, one node, Docker 29.10 | `m3-smoke`; a killed driver, a memory limit and a timeout |
| 2026-12-28 | `e8f8606be11c` | `bbfcbde27af0` (no model) | Compose, one host | K-Means, logistic regression and WordCount with 4 drivers |
