"""Schema validation for raw commerce deliveries.

Validation is the first gate in the pipeline.  A delivery that
fails here never reaches deduplication accounting for its payload,
the watermark, or the ledger; it lands in the dead letter queue
with one of the contract reason codes.  The checks run in contract
order so a row with several problems always reports the same first
reason: missing field, unknown type, bad timestamp, unsupported
currency, then the money and quantity checks.
"""

from .amount_codec import parse_amount_cents
from .event_envelope import KNOWN_TYPES, MONEY_TYPES, build_envelope
from .event_envelope import parse_timestamp

REQUIRED_FIELDS = ("event_id", "type", "order_id", "occurred_at",
                   "currency")
SUPPORTED_CURRENCY = "USD"

REASONS = (
    "missing_field",
    "unknown_type",
    "bad_timestamp",
    "unsupported_currency",
    "bad_amount",
    "non_positive_amount",
    "bad_quantity",
)


def _is_missing(value):
    return value is None or (isinstance(value, str)
                             and not value.strip())


def required_fields_for(kind):
    fields = list(REQUIRED_FIELDS)
    if kind in MONEY_TYPES:
        fields.append("amount")
    return fields


def validate_event(event, arrival_index=0):
    """Return (reason, envelope); reason is None for a usable row."""
    if not isinstance(event, dict):
        return "missing_field", None
    for name in REQUIRED_FIELDS:
        if _is_missing(event.get(name)):
            return "missing_field", None
    kind = event["type"]
    if kind not in KNOWN_TYPES:
        return "unknown_type", None
    try:
        parse_timestamp(event["occurred_at"])
    except (ValueError, TypeError):
        return "bad_timestamp", None
    # Legacy import accepted any casing of the currency code, so a
    # lowercase code slips through here even though the contract
    # names exactly one supported spelling.
    if str(event["currency"]).strip().upper() != SUPPORTED_CURRENCY:
        return "unsupported_currency", None
    cents = 0
    quantity = 0
    if kind in MONEY_TYPES:
        if event.get("amount") is None:
            return "missing_field", None
        try:
            cents = parse_amount_cents(event["amount"])
        except ValueError:
            return "bad_amount", None
        if cents <= 0:
            return "non_positive_amount", None
    if kind == "inventory_reserved":
        quantity = event.get("quantity", 1)
        # bool is an int subclass, so True currently reads as one
        # reserved unit instead of a malformed quantity.
        if not isinstance(quantity, int) or quantity <= 0:
            return "bad_quantity", None
    envelope = build_envelope(event, cents=cents, quantity=quantity,
                              arrival_index=arrival_index)
    return None, envelope


def validate_many(events):
    """Validate a batch, returning (envelopes, quarantine rows)."""
    envelopes = []
    quarantine = []
    for index, event in enumerate(events):
        reason, envelope = validate_event(event, arrival_index=index)
        if reason is not None:
            event_id = event.get("event_id") if isinstance(event, dict) else None
            quarantine.append({"event_id": event_id, "reason": reason})
        else:
            envelopes.append(envelope)
    return envelopes, quarantine


def reason_histogram(quarantine):
    """Count quarantine rows per reason, in contract order."""
    counts = {reason: 0 for reason in REASONS}
    for row in quarantine:
        counts[row["reason"]] = counts.get(row["reason"], 0) + 1
    return counts


def describe_contract():
    """Machine readable summary of the validation contract."""
    return {
        "required_fields": list(REQUIRED_FIELDS),
        "known_types": list(KNOWN_TYPES),
        "money_types": sorted(MONEY_TYPES),
        "supported_currency": SUPPORTED_CURRENCY,
        "reasons": list(REASONS),
    }
