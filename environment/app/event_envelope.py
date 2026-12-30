"""Event envelope: the normalized record every stage passes along.

Raw deliveries are plain dicts.  Validation wraps a usable delivery
in an Envelope so later stages never re-parse timestamps, re-derive
the event date, or guess at type priority.  The envelope also owns
the canonical ordering key and the payload fingerprint that the
idempotency store uses when deciding whether a delivery repeats.
"""

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone

KNOWN_TYPES = (
    "order_created",
    "inventory_reserved",
    "payment_captured",
    "shipment_dispatched",
    "refund_issued",
)
MONEY_TYPES = frozenset(("order_created", "payment_captured",
                         "refund_issued"))
TYPE_PRIORITY = {
    "order_created": 0,
    "inventory_reserved": 1,
    "payment_captured": 2,
    "shipment_dispatched": 3,
    "refund_issued": 4,
}


def parse_timestamp(value):
    """Parse an ISO 8601 timestamp into an aware UTC datetime."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("timestamp must be a non empty string")
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    moment = datetime.fromisoformat(text)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def payload_fingerprint(event):
    """Stable hash of a raw delivery payload."""
    canonical = json.dumps(event, sort_keys=True, separators=(",", ":"),
                           default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass
class Envelope:
    """One validated delivery, normalized for the reducer."""

    event_id: str
    kind: str
    order_id: str
    moment: datetime
    currency: str
    cents: int = 0
    quantity: int = 0
    arrival_index: int = 0
    fingerprint: str = ""
    raw: dict = field(default_factory=dict)

    @property
    def date(self):
        return self.moment.date()

    @property
    def date_key(self):
        return self.date.isoformat()

    @property
    def priority(self):
        return TYPE_PRIORITY[self.kind]

    @property
    def is_money(self):
        return self.kind in MONEY_TYPES

    def canonical_key(self):
        """Ordering key for reduction.

        Legacy key: the calendar date leads, then type priority,
        then event id.  Two events on the same day therefore reduce
        in priority order even when their clock times say the
        payment landed hours after the shipment attempt.
        """
        return (self.date, self.priority, self.event_id)

    def partition_key(self):
        return self.date_key

    def age_days_against(self, reference_date):
        return (reference_date - self.date).days

    def summary(self):
        return {
            "event_id": self.event_id,
            "type": self.kind,
            "order_id": self.order_id,
            "date": self.date_key,
            "cents": self.cents,
            "quantity": self.quantity,
            "arrival_index": self.arrival_index,
        }


def build_envelope(event, cents=0, quantity=0, arrival_index=0):
    """Build an envelope from a delivery that passed validation."""
    return Envelope(
        event_id=event["event_id"],
        kind=event["type"],
        order_id=event["order_id"],
        moment=parse_timestamp(event["occurred_at"]),
        currency=event["currency"],
        cents=cents,
        quantity=quantity,
        arrival_index=arrival_index,
        fingerprint=payload_fingerprint(event),
        raw=dict(event),
    )


def sort_canonical(envelopes):
    """Return envelopes in reduction order."""
    return sorted(envelopes, key=lambda env: env.canonical_key())


def group_by_order(envelopes):
    """Group envelopes by order id, preserving reduction order."""
    grouped = {}
    for envelope in sort_canonical(envelopes):
        grouped.setdefault(envelope.order_id, []).append(envelope)
    return grouped


def group_by_date(envelopes):
    """Group envelopes by event date, preserving reduction order."""
    grouped = {}
    for envelope in sort_canonical(envelopes):
        grouped.setdefault(envelope.date_key, []).append(envelope)
    return grouped
