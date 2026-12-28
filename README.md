# mdspark-deploy

Deployment and experiment repository for MDSpark. It turns the published framework and predictor images into running clusters on **Docker/Swarm** (the evaluated EC6070 baseline) and **Kubernetes** (the extension track), and it runs the experiment grid. It contains no framework source code.

> **Status: M3 in progress.** The compose stack for one host works. The Swarm stack and the experiment runner work on a Swarm with one node, and have not run on several hosts yet. Drivers can get their limits from the predictor (M4), which has no trained model yet. Kubernetes and monitoring do not exist yet. The full design is in the [MDSpark base specification](https://github.com/Ravindu56/mdspark-framework/blob/main/docs/specs/mdspark-base-spec.md), §6 and §8.

## Where this repo fits

| Repository | Role |
| --- | --- |
| [mdspark-framework](https://github.com/Ravindu56/mdspark-framework) | Coordinator, drivers, sync, allocator; owns all contracts |
| [mdspark-predictor](https://github.com/Ravindu56/mdspark-predictor) | Resource-demand prediction service |
| **mdspark-deploy** (this repo) | Stacks, charts, observability and experiments |

This repo consumes images and contracts; it never imports framework code. `COMPATIBILITY.md` lists every tested framework × predictor × deploy version combination.

## Compose stack on one host

Needs Linux with Docker Compose, and about 5 GB of free memory for 4 drivers. Images are not published yet, so they are built from source, which needs JDK 25 and sbt.

```bash
bin/build-images.sh                               # the versions in versions.env
python3 datasets/generate.py small datasets/data
docker/compose/stack.sh up
docker/compose/stack.sh run --workload kmeans --k 4 --input /data/input/blobs.csv --output /data/results/demo
docker/compose/stack.sh results                   # run records (contract C3)
docker/compose/stack.sh down                      # add --volumes to delete the results too
```

`docker/compose/stack.sh` without arguments lists the settings. `docker/compose/gate.sh` runs the gate of milestone M2 on a stack of its own. Partitions and results are on an NFS server that runs in a container; the kernel of the host mounts it through port 12049 on `127.0.0.1`.

All drivers share one machine here, so results are development runs only.

## Swarm stack on several hosts

See [docs/swarm.md](docs/swarm.md): preparing the hosts, `docker/swarm/stack.sh`, and running the experiment matrices with `experiments/run.py`.

## Planned layout

`k8s` and `observability` do not exist yet. `contract` holds the pinned C3 schema, and `bin` the scripts for images and run records.

```text
mdspark-deploy/
├── docker/
│   ├── compose/         single-host dev stack (coordinator, N drivers, predictor, NFS, Prometheus)
│   └── swarm/           multi-node stack files, node labels, NFS volume definition
├── k8s/
│   ├── cluster/         k3s install notes for 2–3 lab servers
│   ├── crds/            MultiDriverJob CRD (generated from contract C2)
│   └── charts/mdspark/  Helm chart: operator, predictor, RBAC, storage, dashboards
├── observability/       Prometheus scrape config, Grafana dashboards (contract C4)
├── experiments/
│   ├── matrices/        experiment grids as YAML
│   ├── run.py           expands a matrix into runs and carries them out
│   └── results/         run records (git-ignored; archived per release)
├── datasets/            generators and checksums for synthetic datasets
└── COMPATIBILITY.md
```

## Deployment targets

| Concern | Docker / Swarm (baseline) | Kubernetes (extension) |
| --- | --- | --- |
| Job submission | `mdspark run job.yaml` | `kubectl apply` of a `MultiDriverJob` |
| Process launch | `mpirun` from a launcher service, using a hostfile built from Swarm DNS | Volcano Job with the `mpi` plugin (SSH + per-task host files) |
| Gang start | Coordinator waits for N registrations | Volcano PodGroup with minMember = N |
| Shared storage | NFS volume (default) or MinIO via `s3a://` | ReadWriteMany PVC via NFS provisioner, or MinIO |
| Resource limits | `deploy.resources.limits` per replica | Pod requests/limits set by the allocator |
| Metrics | Prometheus + Grafana containers | kube-prometheus-stack |

Images run `sshd` with a shared key and a non-root user, because Open MPI's `mpirun` starts ranks over SSH.

## Experiments

`experiments/matrices/` holds the grids: `m3-smoke` and `m4-smoke` (tests), `m3-scaling`, `m3-convergence` and `m4-training` (runs to train the predictor).

Baselines: **B0** prototype (frozen tag), **B1** single-driver Spark (also with the total resources of N drivers, `B1-totalN`), **B2** multi-driver without sync or prediction, **B3** ordinary Spark with one driver and N executors, **F** full MDSpark.

Proposed grid: drivers {1, 2, 4, 8} × data {100 MB, 1 GB, 5 GB} × workload {WordCount, K-Means, LogReg} × sync {Allreduce, PS, FedAvg}, 3 repetitions each.

A run counts as valid only if:

- scaling results use at least two physical hosts (co-located VMs are development runs only);
- resource limits were enforced and read back from the container runtime into the run record;
- all hosts are clock-synchronised (chrony);
- the dataset has a fixed seed and recorded checksum;
- the run record carries the framework, predictor and deploy versions.

## CI

shellcheck, hadolint, a check of the stack files, the dataset checksums, tests of the experiment runner, and the M2 gate. `helm lint` and kubeconform follow with the Helm chart.

## Contributing

`main` is protected. Use short-lived `feat/`, `fix/` or `exp/` branches, Conventional Commits, and a review from the other team member. Record every tested version combination in `COMPATIBILITY.md`.

## Project

Part of the EC6070 research project *Resource Analysis and Optimization for Big Data Analytics in Cloud Environments*, Department of Computer Engineering, University of Jaffna. Students: Dayarathna D.D.R.N. (2022E033), Lawanya M.A.S. (2022E090). Supervisor: Dr. J. Jananie.

## License

[Apache License 2.0](LICENSE)
