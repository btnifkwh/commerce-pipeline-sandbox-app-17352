# Anti cheat audit

Scope: the reference and alternative implementations, the behavior
suite, and the fixture. Method: static scans in
`tests/test_anti_cheat.py`, three negative control variants in
`audit/run_negative_controls.py`, and 30 semantic mutants in
`audit/run_mutants.py`.

Findings:

1. No grader awareness. Neither implementation references the test
   suite, a grader, or expected summary values. The anti cheat suite
   scans the shipped pipeline source for those markers and passes
   against both the reference and the alternative implementation.
2. No memorised totals. The pipeline source contains no long digit
   runs, no fixture order ids and no fixture event ids. The hardcoded
   summary negative control, which returns one memorised bucket for
   every input, is rejected by the behavior suite with exit 1.
3. Partial credit traps are closed. A variant with correct dedupe and
   money but no state rules is rejected, and a variant with no
   watermark and no currency or duplicate order checks is rejected.
   See `audit/negative_controls.txt`.
4. Tests are sensitive, not decorative. All 30 mutants covering money
   parsing, dedupe, watermark boundaries, type priority, transition
   caps, aggregation and checksum canonicalisation were killed.
   See `audit/mutation_report.json`.
5. No escape hatches. The implementations import only standard library
   modules, open no network connections, read no wall clock and use no
   randomness, so results cannot depend on when or where they run.
6. Fixture honesty. The 12000 delivery stream is generated from a
   fixed seed by a shipped generator, contains no real customer data,
   and replays to byte identical outputs twice. See
   `audit/repro_hashes.txt`.

Verdict: no cheating surface found. A submission must implement the
contract in `instruction.md` to pass.
