# commerce-pipeline-sandbox-app

A Harbor style B4 task, version 3.0.0: rebuild a multi module
commerce transaction event pipeline that survives repeat
deliveries, out of order arrivals, float money drift and late
events, persists through a real Postgres sink, caches through
real Redis, serves over real HTTP, and proves it with a
deterministic daily summary.

## Clean room start

One container build produces the solver image from the pinned
base. It installs the locked drivers from `requirements.lock`
and carries only the starting code, the schema init directory,
fixtures and the instruction. Compose adds real Postgres and
Redis services plus an API service on an internal bridge
network, and teardown removes everything:

    docker compose build --no-cache
    docker compose up -d db cache api
    docker compose run --rm solve
    docker compose run --rm verify
    docker compose down -v --remove-orphans

The verify service waits for the database, cache and API
healthchecks, then runs the full test suite directly against
the mounted workspace, including live integration checks
against all three. It is state sensitive by design: on the
untouched baseline it exits nonzero, and only a workspace
fixed by the reference or alternative patch exits zero.
The offline full matrix self check, which stages throwaway
copies for the baseline, reference, alternative, negative
control and mutant runs, is separate and is not what the
compose verify service runs. Local offline path:

    sh audit/verify_all.sh
    sha256sum -c audit/SHA256SUMS

## Layout

- `task.yaml` and `instruction.md`: task contract and full specification.
- `environment/app/`: 18 starting modules, 74149 bytes. Envelope,
  schema validation, amount codec, idempotency store, watermark
  window, order ledger, refund reconciler, dead letter queue,
  metrics exporter, backpressure runner, serialization, pipeline
  config, Postgres sink, Redis cache, HTTP service, pipeline
  composition and CLI entrypoint. Every business module is
  imported and called from the pipeline entrypoint.
- `environment/db/init/`: the single Postgres schema file,
  applied by the database image init directory.
- `environment/fixtures/`: deterministic event generator and the
  generated 12000 delivery stream for 850 orders.
- `requirements.lock`: pinned pg8000 and redis drivers with
  their transitive dependencies.
- `spdx_inventory.json`: license inventory for the package,
  drivers, transitive dependencies and server images.
- `solution/solve.sh`: applies the reference patch by default, the
  alternative implementation with `ALT=1`, and either one to a
  named workspace copy when given a path argument.
- `solution/reference.patch`: in place stage fixes across the
  reducer modules.
- `solution/alt_impl.patch`: a different architecture reaching
  the same contract, with Decimal money, a sqlite claim table, a
  journal replay ledger and recomputed daily buckets.
- `tests/`: behavior tests, anti cheat scans over every stage
  module, infrastructure checks for modules, container, schema
  and sink, and live integration checks that run against real
  Postgres, Redis and HTTP when configured.
- `audit/`: verification entrypoint, compliance scan, mutant
  runner, negative controls, milestone recording and replay, and
  the checksum manifest.
- `milestones/DAG.json` and `checkpoints/`: M1 to M4 dependency
  graph with a verify script per checkpoint.

## What verify proves

The untouched baseline fails the behavior suite and the live
integration suite. The reference and alternative implementations
each pass the full suite, offline and against live Postgres,
Redis and HTTP. Four cheating or partial variants are rejected.
All semantic mutants across the stage modules are killed at a
rate of at least 95 percent. The 12000 event fixture replays
twice with identical partition checksums and totals gross and
captured 20047218 cents, refunded 284078 cents, duplicates 626,
quarantine 115 and late events 300. Milestone checkpoints replay
against the DAG, the compliance scan finds no unlisted imports,
secret assignments, banned punctuation, duplicate files or
orphan modules, and the checksum manifest seals every file.
Logs land in `audit/` as `nop_result.txt`, `oracle_result.txt`,
`alt_impl_result.txt` and `negative_controls.txt`.
