"""Pipeline configuration with explicit, testable defaults.

Configuration is where cross module decisions become visible:
the watermark lag, the supported currency, the intake batch size
and the idempotency capacity all meet here.  Defaults must match
the contract in instruction.md; environment overrides are parsed
strictly so a typo fails loudly instead of silently changing
money or late event semantics.
"""

from dataclasses import dataclass

ENV_PREFIX = "COMMERCE_PIPELINE_"


@dataclass(frozen=True)
class PipelineConfig:
    watermark_lag_days: int = 2
    supported_currency: str = "USD"
    batch_size: int = 512
    idempotency_capacity: int = 100000
    output_indent: int = 2

    def validate(self):
        if self.watermark_lag_days < 0:
            raise ValueError("watermark_lag_days must not be negative")
        if self.supported_currency != "USD":
            raise ValueError("only USD is supported by the contract")
        if self.batch_size <= 0:
            raise ValueError("batch_size must be positive")
        if self.idempotency_capacity <= 0:
            raise ValueError("idempotency_capacity must be positive")
        return self

    def describe(self):
        return {
            "watermark_lag_days": self.watermark_lag_days,
            "supported_currency": self.supported_currency,
            "batch_size": self.batch_size,
            "idempotency_capacity": self.idempotency_capacity,
            "output_indent": self.output_indent,
        }


def _parse_int(raw, name):
    try:
        return int(raw)
    except (TypeError, ValueError):
        raise ValueError("%s must be an integer" % name)


def config_from_env(env):
    """Build a config from a mapping, ignoring unrelated keys."""
    values = {}
    lag = env.get(ENV_PREFIX + "WATERMARK_LAG_DAYS")
    if lag is not None:
        values["watermark_lag_days"] = _parse_int(lag, "watermark lag")
    batch = env.get(ENV_PREFIX + "BATCH_SIZE")
    if batch is not None:
        values["batch_size"] = _parse_int(batch, "batch size")
    capacity = env.get(ENV_PREFIX + "IDEMPOTENCY_CAPACITY")
    if capacity is not None:
        values["idempotency_capacity"] = _parse_int(capacity, "capacity")
    currency = env.get(ENV_PREFIX + "CURRENCY")
    if currency is not None:
        values["supported_currency"] = currency
    return PipelineConfig(**values).validate()


DEFAULT_CONFIG = PipelineConfig().validate()
