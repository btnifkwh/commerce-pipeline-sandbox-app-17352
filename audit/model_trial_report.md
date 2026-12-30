# Isolated model trial report

Setup: a throwaway directory containing only `instruction.md`,
`Dockerfile` and `environment/`, matching the solver image
contents. The tests, solution, milestones and audit directories
were not present, and no network was used. The trial attempt ran
the untouched starting workspace against the 12000 delivery
fixture, then the behavior suite was copied in afterwards to
score the attempt. Reproduce with
`python3 audit/run_model_trial.py`; the machine readable record
is `audit/model_trial_log.jsonl`.

Result:

1. Attempt run exit code 0. The baseline produced 16 daily
   buckets, 626 duplicates detected, 229 quarantined events and
   523 late events. Exact repeat deliveries collapse, but the
   watermark boundary, ledger tolerances and daily signing are
   visibly wrong against the contract totals.
2. Scoring exit code 1: 38 behavior tests ran with 22 failures.
   The starting workspace does not pass, as required for an
   empty submission.
3. Calibration: the same suite passes in full against both the
   reference patch and the independent alternative
   implementation, all 54 tests pass under each, and all 33
   semantic mutants are killed, so the gap measured here is task
   difficulty rather than a broken grader.

Interpretation: the hard parts for a fresh attempt are exactly
the interlocking rules the task targets. Exact cent parsing,
first delivery dedupe, the strict two day watermark boundary,
canonical reduction order with type priority, transition
quarantine, batch arrival order and the parameterized sink must
all hold at once; fixing any subset still fails, which the
negative controls in `audit/negative_controls.txt` confirm.
