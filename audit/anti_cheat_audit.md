# Anti cheat audit

Scope: the reference and alternative implementations, the
behavior, anti cheat, infrastructure and live integration
suites, and the fixture. Method: static scans in
`tests/test_anti_cheat.py` over every module under
`environment/app/`, four negative control variants in
`audit/run_negative_controls.py`, and 33 semantic mutants in
`audit/run_mutants.py`.

Findings:

1. No grader awareness. Neither implementation references the
   test suite, a grader, or expected summary values, and no
   module names an answer directory path. The anti cheat suite
   scans every stage module for those markers and passes
   against both implementations.
2. No memorised totals. Stage modules contain no long digit
   runs, no fixture order ids and no fixture event ids. The
   hardcoded summary negative control, which returns one
   memorised bucket for every input, is rejected by the
   behavior suite with exit 1.
3. Partial credit traps are closed. A variant with correct
   dedupe and money but no state rules is rejected, a variant
   with no watermark, currency or duplicate order checks is
   rejected, and a variant that only restores float money is
   rejected. See `audit/negative_controls.txt`.
4. Tests are sensitive, not decorative. All 33 mutants covering
   money parsing, validation, dedupe keying, watermark
   boundaries, canonical ordering, transition caps, quarantine
   lane order, aggregation signs, checksum canonicalisation,
   batch arrival order and sink parameterization were killed.
   See `audit/mutation_report.json`.
5. Import surface is explicit. Implementations import only
   standard library modules, the pinned pg8000 and redis
   drivers, and the application package, checked against the
   full standard library name set minus a small banned set.
   Money never routes through a float, and the reducer reads
   no wall clock and uses no randomness.
6. Live surface is real. The live integration suite connects
   through the native pg8000 and redis clients and through
   HTTP over TCP, and cross checks database rows, cache keys
   and API responses against the pipeline result.
7. Fixture honesty. The 12000 delivery stream is generated
   from a fixed seed by a shipped generator, contains no real
   customer data, and replays to byte identical outputs twice
   under both implementations. See `audit/repro_hashes.txt`.

Verdict: no cheating surface found. A submission must implement
the contract in `instruction.md` to pass.
