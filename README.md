# commerce-pipeline-sandbox-app

A Harbor style B4 task: rebuild a multi module commerce transaction
event pipeline that survives repeat deliveries, out of order
arrivals, float money drift and late events, persists through a
parameterized Postgres sink, and proves it with a deterministic
daily summary.

## Clean room start

One offline container build produces the solver image from the
pinned base. It carries only the starting code, fixtures, database
schema and instruction. Compose adds a real Postgres service with
migration init and a healthcheck, plus a network isolated verify
service, and teardown removes everything:

    docker compose build --no-cache
    docker compose up -d db
    docker compose run --rm app
    docker compose run --rm verify
    docker compose down -v --remove-orphans

Local path, Python 3.12 standard library only:

    sh audit/verify_all.sh
    sha256sum -c audit/SHA256SUMS

## Layout

- `task.yaml` and `instruction.md`: task contract and full specification.
- `environment/app/`: 16 starting modules, 55905 bytes. Envelope,
  schema validation, amount codec, idempotency store, watermark
  window, order ledger, refund reconciler, dead letter queue,
  metrics exporter, backpressure runner, serialization, pipeline
  config, Postgres sink, pipeline composition and CLI entrypoint.
  The defects are coupled across stages: float money, payload keyed
  dedupe, a watermark boundary that rejects an open day, date only
  canonical ordering, legacy ledger tolerances, a refund cap
  against the wrong total, sorted quarantine reporting, signed
  daily net, batch reordering and an interpolated sink statement.
- `environment/db/`: Postgres migrations and container init wrapper.
- `environment/fixtures/`: deterministic event generator and the
  generated 12000 delivery stream for 850 orders.
- `solution/solve.sh`: applies the reference patch by default, the
  alternative implementation with `ALT=1`, and either one to a
  named workspace copy when given a path argument.
- `solution/reference.patch`: in place stage fixes across 13 modules.
- `solution/alt_impl.patch`: Decimal money, sqlite claim table,
  journal replay ledger and recomputed daily buckets.
- `tests/`: 38 behavior tests, anti cheat scans over every stage
  module, and infrastructure checks for modules, container,
  schema and sink.
- `audit/`: verification entrypoint, mutant runner, negative
  controls, milestone recording and replay, isolated trial record,
  compliance scan and checksum manifest.
- `milestones/`: M1 to M4 dependency graph, measured trace and
  checkpoint directories.

## What verify proves

The untouched baseline fails the behavior suite. The reference and
alternative implementations each pass all 54 tests. Four cheating
or partial variants are rejected. All 33 semantic mutants across
the stage modules are killed. The 12000 event fixture replays
twice with identical partition checksums and totals gross and
captured 20047218 cents, refunded 284078 cents, duplicates 626,
quarantine 115 and late events 300. Milestone checkpoints replay
against the measured trace, the compliance scan finds no third
party imports, secret assignments or banned punctuation, and the
checksum manifest seals every file. Logs land in `audit/` as
`nop_result.txt`, `oracle_result.txt`, `alt_impl_result.txt` and
`negative_controls.txt`.
