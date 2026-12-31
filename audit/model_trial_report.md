# Isolated Blind Model Trial Report

## Protocol

This trial ran an independent external AI model (`gemini-4-carbon-low` via Google Gemini API in an isolated read-only clean-room session with zero filesystem/shell tool calls) on a physically isolated clean-room workspace containing only the starter source tree and `instruction.md`. Hidden tests, solutions, checkpoints, and audit files were absent during every model turn and were never shown or applied to the trial workspace.

## Measured Results

| Step | Stage | Model | Input / Output Tokens (API Metered) | Wall Time | Outcome |
| ---: | :--- | :--- | :--- | ---: | :--- |
| 1 | blind_model_attempt_m1 | gemini-4-carbon-low | 20221 / 4004 | 32.893 s | edited 3 file(s) |
| 2 | blind_model_attempt_m2 | gemini-4-carbon-low | 18149 / 2455 | 21.048 s | edited 3 file(s) |
| 3 | blind_model_attempt_m3 | gemini-4-carbon-low | 19304 / 4229 | 35.245 s | edited 4 file(s) |
| 4 | blind_model_attempt_m4 | gemini-4-carbon-low | 22102 / 5574 | 44.653 s | edited 0 file(s) |
| 5 | blind_model_live_grading | gemini-4-carbon-low (cumulative clean-room diff) | 0 / 0 | 26.19 s | exit 1; Ran 64 tests in 1.413s / FAILED (failures=6, errors=2) |

## Calibration Summary

- Total API-metered tokens consumed: `79776` input tokens, `16262` output tokens.
- Distinct files modified autonomously by the blind model: `10` (`environment/app/amount_codec.py, environment/app/dlq_replay.py, environment/app/event_envelope.py, environment/app/idempotency_store.py, environment/app/metrics_exporter.py, environment/app/order_ledger_agg.py, environment/app/pipeline.py, environment/app/refund_reconciler.py, environment/app/serialization.py, environment/app/watermark_window.py`).
- Complete unified diff preserved in `audit/model_trial_diff.patch` (`13398` bytes), verified clean with `git apply --check`.
- Final blind model live grading outcome: `exit 1` (`exit 1; Ran 64 tests in 1.413s | FAILED (failures=6, errors=2)`).
