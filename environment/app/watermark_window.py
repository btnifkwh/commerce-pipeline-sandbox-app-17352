"""Late event watermark over the arrival stream.

The pipeline scans valid, deduplicated deliveries in arrival
order and tracks the newest event date seen so far.  The watermark
is that date minus the configured lag.  Events that arrive with a
date behind the watermark belong to a closed day: they are
reported as late and excluded from reduction, and they never move
the watermark themselves.
"""

from datetime import timedelta

DEFAULT_LAG_DAYS = 2


class WatermarkTracker:
    """Running high water mark with a fixed day lag."""

    def __init__(self, lag_days=DEFAULT_LAG_DAYS):
        if lag_days < 0:
            raise ValueError("lag_days must not be negative")
        self.lag_days = lag_days
        self.newest_date = None
        self.accepted = 0
        self.late = 0
        self.late_ids = []

    @property
    def watermark(self):
        if self.newest_date is None:
            return None
        return self.newest_date - timedelta(days=self.lag_days)

    def is_late(self, envelope):
        """Decide whether an envelope falls behind the watermark.

        Legacy boundary: an event dated exactly on the watermark
        is treated as late, even though that day is still open for
        recomputation under the contract.
        """
        mark = self.watermark
        if mark is None:
            return False
        return envelope.date <= mark

    def observe(self, envelope):
        """Feed one envelope in arrival order; True when accepted."""
        if self.is_late(envelope):
            self.late += 1
            self.late_ids.append(envelope.event_id)
            return False
        if self.newest_date is None or envelope.date > self.newest_date:
            self.newest_date = envelope.date
        self.accepted += 1
        return True

    def lag_of(self, envelope):
        if self.newest_date is None:
            return 0
        return (self.newest_date - envelope.date).days

    def is_closed(self, day):
        mark = self.watermark
        return mark is not None and day < mark

    def snapshot(self):
        return {
            "lag_days": self.lag_days,
            "newest_date": (self.newest_date.isoformat()
                            if self.newest_date else None),
            "watermark": (self.watermark.isoformat()
                          if self.watermark else None),
            "accepted": self.accepted,
            "late": self.late,
        }


def partition_late(envelopes, lag_days=DEFAULT_LAG_DAYS):
    """Split arrival ordered envelopes into (accepted, late ids)."""
    tracker = WatermarkTracker(lag_days=lag_days)
    accepted = []
    for envelope in envelopes:
        if tracker.observe(envelope):
            accepted.append(envelope)
    return accepted, list(tracker.late_ids), tracker


def window_bounds(day, lag_days=DEFAULT_LAG_DAYS):
    """Inclusive recompute window that a given newest day opens."""
    return (day - timedelta(days=lag_days), day)
