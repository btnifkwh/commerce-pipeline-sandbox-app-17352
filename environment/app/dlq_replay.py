"""Dead letter queue for quarantined deliveries.

Two kinds of rows land here.  Validation failures arrive in
delivery order during intake.  Transition failures arrive later,
in reduction order, after the watermark and canonical sort.  The
contract report lists every validation failure first, in arrival
order, then every transition failure in reduction order, so the
queue keeps the two lanes apart until reporting time.  The replay
plan exists for operators who fix a producer bug and want to know
which rows could be redriven and in what order.
"""

from dataclasses import dataclass, field

LANE_VALIDATION = "validation"
LANE_TRANSITION = "transition"

REDRIVABLE_REASONS = frozenset((
    "unknown_order",
    "shipment_before_paid",
    "inventory_after_shipment",
))


@dataclass
class DeadLetter:
    event_id: object
    reason: str
    lane: str
    sequence: int

    def as_row(self):
        return {"event_id": self.event_id, "reason": self.reason}


@dataclass
class DeadLetterQueue:
    """Collects quarantine rows in two ordered lanes."""

    validation: list = field(default_factory=list)
    transition: list = field(default_factory=list)
    _sequence: int = 0

    def _next_sequence(self):
        self._sequence += 1
        return self._sequence

    def add_validation(self, event_id, reason):
        self.validation.append(DeadLetter(
            event_id=event_id, reason=reason, lane=LANE_VALIDATION,
            sequence=self._next_sequence()))

    def add_transition(self, event_id, reason):
        self.transition.append(DeadLetter(
            event_id=event_id, reason=reason, lane=LANE_TRANSITION,
            sequence=self._next_sequence()))

    def entries(self):
        """Contract report rows.

        Legacy reporting merges both lanes and sorts by event id
        so the report looks tidy in a spreadsheet.  That destroys
        both the arrival order of validation failures and the
        reduction order of transition failures.
        """
        merged = self.validation + self.transition
        merged.sort(key=lambda row: (str(row.event_id), row.reason))
        return [row.as_row() for row in merged]

    def replay_plan(self):
        """Rows an operator may redrive, in a safe order."""
        plan = []
        for row in self.transition:
            if row.reason in REDRIVABLE_REASONS:
                plan.append({"event_id": row.event_id,
                             "reason": row.reason,
                             "action": "redrive_after_state_change"})
        for row in self.validation:
            plan.append({"event_id": row.event_id,
                         "reason": row.reason,
                         "action": "fix_producer_then_redrive"})
        return plan

    def reason_histogram(self):
        histogram = {}
        for row in self.validation + self.transition:
            histogram[row.reason] = histogram.get(row.reason, 0) + 1
        return histogram

    def snapshot(self):
        return {
            "validation": len(self.validation),
            "transition": len(self.transition),
            "total": len(self.validation) + len(self.transition),
            "reasons": self.reason_histogram(),
        }
