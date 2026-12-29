# commerce-pipeline-sandbox-app

A Harbor style B4 task: rebuild a commerce transaction event pipeline
that survives repeat deliveries, out of order arrivals, float money
drift and late events, and proves it with a deterministic daily summary.

## Clean room start

One offline container command builds the pinned image, the verify
service runs with no network, and teardown removes everything:

    docker compose build --no-cache
    docker compose run --rm verify
    docker compose down -v --remove-orphans

Local path, Python 3.12 standard library only:

    sh audit/verify_all.sh
    sha256sum -c audit/SHA256SUMS

## Layout

- `task.yaml` and `instruction.md`: task contract and full specification.
- `environment/app/pipeline.py`: the incomplete baseline to rebuild.
- `environment/fixtures/`: deterministic synthetic event generator and
  the generated 12000 delivery stream for 850 orders.
- `solution/solve.sh`, `solution/reference.patch`,
  `solution/alt_impl.patch`: reference solution and an independent second
  implementation, both applied with the bundled patch applier.
- `tests/`: behavior tests plus anti cheat checks.
- `audit/`: verification entrypoint, mutant runner, negative controls,
  milestone replay, trial and audit records, checksum manifest.
- `milestones/`: M1 to M4 dependency graph, trace and checkpoints.

## What verify proves

The untouched baseline fails the behavior suite, the reference and the
alternative implementation both pass it, three partial or cheating
variants are rejected, at least 24 semantic mutants are killed, the
12000 event fixture replays twice with identical partition checksums,
milestone checkpoints replay against the trace, and the checksum
manifest seals every file. Logs land in `audit/` as `nop_result.txt`,
`oracle_result.txt`, `alt_impl_result.txt` and `negative_controls.txt`.
