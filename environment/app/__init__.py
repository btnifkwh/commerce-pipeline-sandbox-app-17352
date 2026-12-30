"""Commerce transaction pipeline package.

Public entry points live in app.pipeline.  The remaining modules
are the pipeline stages: amount codec, event envelope, schema
validator, idempotency store, watermark window, order ledger,
refund reconciler, dead letter queue, daily metrics, backpressure
runner, serialization, configuration and the Postgres sink
adapter.  Standard library only, no network, no wall clock.
"""

__all__ = ("pipeline",)
