# The stack on several hosts

A Docker Swarm of 2 or 3 machines. The drivers run as a Swarm service on the nodes that you choose. The manager also runs the NFS server and the coordinator of each job.

> **Tested on one node only.** The smoke test and failure drills passed on a Swarm with a single machine. The network and NFS between hosts are untested, so start with [the smoke test](#first-run).

## Prepare the hosts

On every host, once:

1. Install Docker Engine 29 or later (older versions cannot limit the swap of a driver), and `nfs-common` (Debian, Ubuntu). The kernel of each host mounts the NFS volumes.
2. Install `chrony`, so that the clocks agree.
3. Open these ports between the hosts, and to nobody else: 2377/tcp, 7946/tcp and udp, 4789/udp (Swarm) and 2049/tcp to the manager (NFS).

The NFS server trusts the addresses in `NFS_CLIENTS`, and traffic is not encrypted. Use it only in a network that you trust.

Then create the Swarm. On the manager:

```bash
docker swarm init --advertise-addr <address of the manager>
docker swarm join-token worker          # prints the command for the other hosts
docker node ls
docker node update --label-add mdspark.driver=true <node>    # for each node that runs drivers
```

Do not give the manager this label if it should run only the coordinator. This keeps the NFS server and the coordinator away from the measured drivers, but it needs one more host.

## Start the stack

On the manager:

```bash
cp docker/swarm/swarm.env.example docker/swarm/swarm.env     # then adapt the addresses
pip install -r requirements.txt                              # in a virtual environment
bin/build-images.sh
docker/swarm/distribute.sh                                   # copies the driver image to the nodes
python3 datasets/generate.py small datasets/data/small
docker/swarm/stack.sh up
docker/swarm/stack.sh check                                  # swap limit, clock and SSH of every driver
```

`docker/swarm/stack.sh` without arguments lists all commands and settings.

## First run

```bash
docker/swarm/stack.sh run --workload kmeans --k 4 \
  --input /data/input/small/blobs.csv --output /data/results/demo
experiments/run.py experiments/matrices/m3-smoke.yaml        # each configuration once
```

One machine is enough to try this: a Swarm can have a single node. Such runs are development runs.

## Experiments

```bash
python3 datasets/generate.py 100mb datasets/data/100mb
python3 datasets/generate.py 1gb datasets/data/1gb
experiments/run.py experiments/matrices/m3-scaling.yaml --plan
experiments/run.py experiments/matrices/m3-scaling.yaml
bin/summarize-records.py experiments/results/m3-scaling/runs.jsonl > summary.csv
```

`B3` runs the same jobs on ordinary Spark, in the containers of the drivers. The column `speedup_over_spark` compares each configuration with it, at the same number and size of containers. It uses the processing time. Do not compare `startup_s` or `total_s` with `B3`: its startup includes starting the Spark cluster itself, which a permanent cluster would not need.

The scaling grid also runs one driver with the resources of 2 and of 4 drivers (`B1-total2`, `B1-total4`). `B1-total4` needs one node with 8 free CPUs and 12 GiB of free memory. These runs come last, so if no node has that much room, the runner stops only after all others are done.

The runner continues where it stopped if you start it again. It refuses to run with uncommitted changes, because the records would not name a version. Keep the manager awake during a long experiment, for example with `systemd-inhibit`.

`summarize-records.py` leaves out runs that are not valid by §6.2 of the specification and says why. For runs on one machine, add `--min-hosts 1`.

### Predicted limits

A configuration with `allocation: predicted` gets the limits of its drivers from the predictor. The matrix's `driver` is then the fallback. `m4-smoke.yaml` tests this way.

- The runner asks once for each configuration, workload, size and number of drivers, before the first run. It keeps the answers in `experiments/results/<id>/allocations.json`, and an experiment that continues uses the same limits.
- Without a usable prediction, the drivers get the static limits. The column `limits_from` of the summary says `prediction`, `fallback` or `static`. Check it: a predictor that was down makes the predicted configuration equal to the static one.
- If the drivers do not fit on the smallest node, the runner skips the configuration and says so. The check counts all CPUs and memory of a node, as Swarm does, and leaves no room for the operating system.

`docker/swarm/stack.sh allocate --workload ... --input ...` prints the limits for one job.

### Training runs for the predictor

`m4-training.yaml` measures what drivers use when their limits do not hold them back. It has 147 runs and takes about 1.5 hours (an estimate from a pilot) on one machine with 22 CPUs and 15 GB of memory, which should do nothing else in that time.

```bash
for size in 50mb 200mb 1gb; do
  python3 datasets/generate.py $size datasets/data/$size
  for features in 5 20 60; do
    python3 datasets/generate.py $size-f$features datasets/data/$size-f$features
  done
done
experiments/run.py experiments/matrices/m4-training.yaml
```

## Where to look when something fails

| Symptom | Look at |
| --- | --- |
| `only N of M drivers are running` | The table above the message. "no suitable node" means too little free CPU or memory for the reservation, or a missing label |
| A driver is rejected with a mount error | `nfs-common` on that node, port 2049, and `NFS_CLIENTS` |
| `driver '...' did not answer` | Port 4789/udp between the hosts; `docker service logs mdspark_driver` |
| `the driver may swap` | The Docker version of that node. A driver that swaps becomes slow instead of failing, so its memory limit means nothing |
| The job starts but hangs in the first exchange | Open MPI uses a wrong interface: compare `SWARM_SUBNET` with `docker network inspect mdspark` |
| `No such image` | `docker/swarm/distribute.sh` |
| The log of one run | `experiments/results/<id>/logs/` |
