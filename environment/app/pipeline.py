"""Commerce transaction pipeline: intake, reduction, reporting.

The public contract is three functions.  parse_amount_cents turns
a wire amount into integer cents, run_pipeline reduces a list of
raw deliveries into the contract result dict, and process_file
does the same for a JSON Lines file and writes the five output
files.  Everything else in this package is a stage the pipeline
composes:

intake claims each delivery in the idempotency store, validates
it through the schema validator, and feeds survivors to the
watermark tracker in arrival order.  Accepted envelopes are then
sorted into canonical reduction order and applied to the order
ledger, which delegates refunds to the reconciler.  Applied
envelopes fold into daily metrics, and every rejection lands in
the dead letter queue with its contract reason code.

The stages are individually plausible and jointly wrong in a few
places, which is the rebuild task: money still routes through
floats, a mutated repeat delivery claims a fresh idempotency
slot, the watermark boundary rejects an open day, canonical
ordering ignores clock time within a day, several ledger guards
use legacy tolerances, and the daily export signs refunds the
wrong way.  instruction.md is the contract that decides.
"""

from .amount_codec import parse_amount_cents as _parse_amount_cents
from .backpressure_runner import BackpressureRunner
from .dlq_replay import DeadLetterQueue
from .event_envelope import sort_canonical
from .idempotency_store import IdempotencyStore
from .metrics_exporter import DailyMetrics
from .order_ledger_agg import OrderLedger
from .pipeline_config import DEFAULT_CONFIG
from .schema_validator import validate_event
from .serialization import read_jsonl, write_outputs
from .watermark_window import WatermarkTracker

__all__ = ("parse_amount_cents", "run_pipeline", "process_file")


def parse_amount_cents(value):
    """Convert a decimal string amount to integer cents."""
    return _parse_amount_cents(value)


def _intake(events, config):
    """Claim, validate and watermark raw deliveries in arrival order.

    Returns (accepted envelopes, dead letter queue, late ids,
    duplicate count, stage snapshots).
    """
    store = IdempotencyStore(capacity=config.idempotency_capacity)
    tracker = WatermarkTracker(lag_days=config.watermark_lag_days)
    dead_letters = DeadLetterQueue()
    accepted = []
    for index, event in enumerate(events):
        if store.claim_raw(event):
            continue
        reason, envelope = validate_event(event, arrival_index=index)
        if reason is not None:
            event_id = event.get("event_id") if isinstance(event, dict) else None
            dead_letters.add_validation(event_id, reason)
            continue
        if tracker.observe(envelope):
            accepted.append(envelope)
    snapshots = {
        "idempotency": store.snapshot(),
        "watermark": tracker.snapshot(),
    }
    return accepted, dead_letters, list(tracker.late_ids), \
        store.duplicates, snapshots


def _reduce(accepted, dead_letters):
    """Apply accepted envelopes to the ledger in canonical order."""
    ledger = OrderLedger()
    metrics = DailyMetrics()
    for envelope in sort_canonical(accepted):
        reason = ledger.apply(envelope)
        if reason is not None:
            dead_letters.add_transition(envelope.event_id, reason)
        else:
            metrics.record(envelope)
    return ledger, metrics


def run_pipeline(events, config=None):
    """Reduce raw deliveries into the contract result dict."""
    config = (config or DEFAULT_CONFIG).validate()
    events = list(events)
    accepted, dead_letters, late_ids, duplicates, _snap = _intake(
        events, config)
    ledger, metrics = _reduce(accepted, dead_letters)
    return {
        "daily_summary": metrics.summary(),
        "orders": ledger.state(),
        "quarantine": dead_letters.entries(),
        "late_events": late_ids,
        "duplicates": duplicates,
        "partition_checksums": metrics.checksums(),
    }


def process_file(input_path, output_dir, config=None):
    """Read a JSON Lines export, reduce it, write contract outputs."""
    config = (config or DEFAULT_CONFIG).validate()
    runner = BackpressureRunner(batch_size=config.batch_size)
    events = runner.collect(read_jsonl(input_path))
    result = run_pipeline(events, config=config)
    write_outputs(output_dir, result)
    return result
