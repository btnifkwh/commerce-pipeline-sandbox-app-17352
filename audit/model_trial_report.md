# Isolated Blind Model Trial Report

## Protocol

This trial ran an independent external AI model (`gpt-6.3-astra` via OpenAI Codex CLI `--json`) inside a physically isolated clean-room workspace containing only the starter source tree and task environment. Hidden tests, solutions, checkpoints, and audit files were absent during every model turn and were never shown or applied to the trial workspace.

## Measured Results

| Step | Stage | Model | Input / Output Tokens (API Metered) | Wall Time | Outcome |
| ---: | :--- | :--- | :--- | ---: | :--- |
| 1 | blind_model_attempt_m1 | gpt-6.3-astra | 19056 / 1510 | 34.738 s | edited 2 file(s) |
| 2 | blind_model_attempt_m2 | gpt-6.3-astra | 17489 / 2400 | 52.384 s | edited 3 file(s) |
| 3 | blind_model_attempt_m3 | gpt-6.3-astra | 18634 / 3920 | 82.655 s | edited 4 file(s) |
| 4 | blind_model_attempt_m4 | gpt-6.3-astra | 20625 / 4478 | 94.154 s | edited 3 file(s) |
| 5 | blind_model_live_grading | gpt-6.3-astra (cumulative clean-room diff) | 0 / 0 | 32.2 s | exit 0; Ran 65 tests in 1.996s / OK |

## Calibration Summary

- Total API-metered tokens consumed: `75804` input tokens, `12308` output tokens.
- Distinct files modified autonomously by the blind model: `12` (`environment/app/amount_codec.py, environment/app/backpressure_runner.py, environment/app/dlq_replay.py, environment/app/event_envelope.py, environment/app/idempotency_store.py, environment/app/metrics_exporter.py, environment/app/order_ledger_agg.py, environment/app/pg_sink.py, environment/app/refund_reconciler.py, environment/app/schema_validator.py, environment/app/serialization.py, environment/app/watermark_window.py`).
- Complete unified diff preserved in `audit/model_trial_diff.patch` (`26167` bytes), verified clean with `git apply --check`.
- Final blind model live grading outcome: `exit 0` (`exit 0; Ran 65 tests in 1.996s | OK`).
