# Tested combinations

`versions.env` holds the current combination. CI builds it and runs the M2 gate
(`docker/compose/gate.sh`) for every pull request.

| Date | Framework | Predictor | Target | Tested |
| --- | --- | --- | --- | --- |
| 2026-12-28 | `e8f8606be11c` | `bbfcbde27af0` (no model) | Compose, one host | K-Means, logistic regression and WordCount with 4 drivers |
