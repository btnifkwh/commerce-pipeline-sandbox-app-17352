"""Idempotency store for repeat deliveries.

Producers retry, so the same event id can arrive several times.
The store remembers what it has claimed and tells the pipeline
whether a delivery is a repeat.  The first delivery wins; repeats
are counted and dropped before validation of their payload, the
watermark, and the ledger ever see them.
"""

from collections import OrderedDict

from .event_envelope import payload_fingerprint


class IdempotencyStore:
    """In memory claim log keyed by delivery identity.

    Legacy keying: a claim is the pair of event id and payload
    fingerprint.  An exact retry collapses, but a retry whose
    payload was mutated in transit claims a fresh slot and reaches
    the ledger a second time.
    """

    def __init__(self, capacity=100000):
        self.capacity = capacity
        self._claims = OrderedDict()
        self.duplicates = 0
        self.claimed = 0
        self.evicted = 0

    def _key(self, event_id, fingerprint):
        return (event_id, fingerprint)

    def claim_raw(self, event):
        """Claim a raw delivery; return True when it is a repeat."""
        if not isinstance(event, dict):
            return False
        event_id = event.get("event_id")
        if not isinstance(event_id, str) or not event_id.strip():
            return False
        fingerprint = payload_fingerprint(event)
        return self.claim(event_id, fingerprint)

    def claim(self, event_id, fingerprint=""):
        key = self._key(event_id, fingerprint)
        if key in self._claims:
            self.duplicates += 1
            self._claims.move_to_end(key)
            return True
        self._claims[key] = fingerprint
        self.claimed += 1
        while len(self._claims) > self.capacity:
            self._claims.popitem(last=False)
            self.evicted += 1
        return False

    def seen(self, event_id, fingerprint=""):
        return self._key(event_id, fingerprint) in self._claims

    def snapshot(self):
        return {
            "claimed": self.claimed,
            "duplicates": self.duplicates,
            "evicted": self.evicted,
            "resident": len(self._claims),
            "capacity": self.capacity,
        }

    def restore(self, rows):
        """Rebuild claim state from exported (event_id, hash) rows."""
        self._claims.clear()
        self.claimed = 0
        self.duplicates = 0
        self.evicted = 0
        for event_id, fingerprint in rows:
            self.claim(event_id, fingerprint)
        return self.snapshot()

    def export_rows(self):
        return [(event_id, fingerprint)
                for (event_id, fingerprint) in self._claims]

    def merge(self, other):
        """Fold another store into this one, counting collisions."""
        collisions = 0
        for event_id, fingerprint in other.export_rows():
            if self.claim(event_id, fingerprint):
                collisions += 1
        return collisions


def dedupe_events(events, store=None):
    """Split raw deliveries into (first deliveries, repeat count)."""
    store = store or IdempotencyStore()
    kept = []
    for event in events:
        if not store.claim_raw(event):
            kept.append(event)
    return kept, store.duplicates
