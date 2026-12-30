"""Commerce transaction pipeline package.

Public entry points live in app.pipeline.  The remaining modules
are the pipeline stages and live adapters: amount codec, event
envelope, schema validator, idempotency store, watermark
window, order ledger, refund reconciler, dead letter queue,
daily metrics, backpressure runner, serialization,
configuration, the Postgres sink, the Redis cache and the HTTP
service.
"""

__all__ = ("pipeline",)
