"""Commerce transaction pipeline: intake, reduction, reporting.

The core contract is three functions.  parse_amount_cents turns
a wire amount into integer cents, run_pipeline reduces a list of
raw deliveries into the contract result dict, and process_file
does the same for a JSON Lines file and writes the five output
files.  Around that core sit the live adapters this module also
wires up: persist_result writes a result to Postgres through
the pg8000 sink, cache_result stores it in Redis, health_report
probes both services, and make_http_server exposes the pipeline
over TCP with these same functions injected as callbacks.
Everything else in this package is a stage the pipeline
composes:

intake claims each delivery in the idempotency store, validates
it through the schema validator, and feeds survivors to the
watermark tracker in arrival order.  Accepted envelopes are then
sorted into canonical reduction order and applied to the order
ledger, which delegates refunds to the reconciler.  Applied
envelopes fold into daily metrics, and every rejection lands in
the dead letter queue with its contract reason code.

The stages compose into one contract: money handling, repeat
delivery claims, the watermark, canonical ordering, transition
guards and daily aggregation all have to agree at once, and
instruction.md is the contract that decides each of them.
"""

import os

from . import http_service, pg_sink
from .amount_codec import format_cents
from .amount_codec import parse_amount_cents as _parse_amount_cents
from .backpressure_runner import BackpressureRunner
from .cache_store import ResultCache
from .dlq_replay import DeadLetterQueue
from .event_envelope import sort_canonical
from .idempotency_store import IdempotencyStore
from .metrics_exporter import DailyMetrics
from .order_ledger_agg import OrderLedger
from .pipeline_config import DEFAULT_CONFIG
from .refund_reconciler import RefundReconciler
from .schema_validator import validate_event
from .serialization import checksum_payload, read_jsonl, write_outputs
from .watermark_window import WatermarkTracker

__all__ = ("parse_amount_cents", "run_pipeline", "process_file",
           "persist_result", "cache_result", "health_report",
           "fetch_order", "fetch_daily_summary", "make_http_server",
           "serve_http")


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
    reconciler = RefundReconciler()
    ledger = OrderLedger(refund_reconciler=reconciler)
    metrics = DailyMetrics()
    for envelope in sort_canonical(accepted):
        reason = ledger.apply(envelope)
        if reason is not None:
            dead_letters.add_transition(envelope.event_id, reason)
        else:
            metrics.record(envelope)
    reconciler.reconcile(ledger.state())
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


def _env_or_default(env):
    return os.environ if env is None else env


def persist_result(result, env=None):
    """Write a result to Postgres when PGHOST is configured.

    Returns the sink row counts, or None when no database host
    is configured in the environment.
    """
    env = _env_or_default(env)
    if "PGHOST" not in env:
        return None
    return pg_sink.persist_result(result, env=env)


def cache_result(result, env=None):
    """Cache a result in Redis, or in process when unconfigured.

    The cache client is closed in a finally block on every
    path so a live connection never leaks between calls, and
    each call writes the summary keys exactly once.
    """
    env = _env_or_default(env)
    cache = ResultCache.from_env(env)
    try:
        return cache.cache_result(result)
    finally:
        cache.close()


def health_report(env=None):
    """Probe configured Postgres and Redis dependencies.

    Postgres health is a real SELECT 1 through pg8000 and Redis
    health is a real PING through redis-py, each only when its
    host variable is present.  Unconfigured dependencies report
    None and do not affect the overall status.
    """
    env = _env_or_default(env)
    report = {"status": "ok", "postgres": None, "redis": None}
    if "PGHOST" in env:
        try:
            report["postgres"] = pg_sink.ping(env=env)
        except Exception:
            report["postgres"] = False
    if "REDIS_HOST" in env:
        cache = ResultCache.from_env(env)
        try:
            report["redis"] = cache.ping()
        except Exception:
            report["redis"] = False
        finally:
            cache.close()
    if report["postgres"] is False or report["redis"] is False:
        report["status"] = "degraded"
    return report


def fetch_order(order_id, env=None):
    """Read one order row from Postgres when configured."""
    env = _env_or_default(env)
    if "PGHOST" not in env:
        return None
    return pg_sink.fetch_order(order_id, env=env)


def fetch_daily_summary(env=None):
    """Read daily summary rows from Postgres when configured."""
    env = _env_or_default(env)
    if "PGHOST" not in env:
        return None
    return pg_sink.fetch_daily_summary(env=env)


def result_digest(result):
    """Checksum of a full result, for operator log lines."""
    return checksum_payload({
        "orders": len(result["orders"]),
        "gross": format_cents(sum(
            row["gross_cents"] for row in result["daily_summary"])),
        "duplicates": result["duplicates"],
    })


def make_http_server(host="0.0.0.0", port=8080, env=None):
    """Build the HTTP server with this module injected as callbacks.

    The pipeline callback is a delayed call into run_pipeline,
    so the HTTP surface always reduces through the same entry
    point as the library and file paths.
    """
    env = _env_or_default(env)
    return http_service.make_server(
        host, port,
        run_pipeline_fn=lambda events: run_pipeline(events),
        persist_fn=lambda result: persist_result(result, env=env),
        cache_fn=lambda result: cache_result(result, env=env),
        health_fn=lambda: health_report(env),
        fetch_order_fn=lambda order_id: fetch_order(order_id, env=env),
        fetch_summary_fn=lambda: fetch_daily_summary(env=env),
    )


def serve_http(host="0.0.0.0", port=8080, env=None):
    """Serve the pipeline over HTTP until interrupted."""
    server = make_http_server(host=host, port=port, env=env)
    http_service.serve_forever(server)
