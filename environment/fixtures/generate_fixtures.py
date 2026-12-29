"""Deterministic synthetic commerce event fixture generator.

Fixed seed, virtual calendar, no real customer data. Produces exactly
12000 deliveries for 850 orders, including repeat deliveries, out of
order arrivals, late refunds and a small share of invalid rows.
"""
import json
import random
import sys


def money(cents):
    return "%d.%02d" % (cents // 100, cents % 100)


def build_events():
    rng = random.Random(17352)
    events = []
    seq = 0

    def emit(kind, order_id, day, hour, **extra):
        nonlocal seq
        seq += 1
        event = {
            "event_id": "evt-%06d" % seq,
            "type": kind,
            "order_id": order_id,
            "occurred_at": "2026-01-%02dT%02d:%02d:00Z" % (day, hour, rng.randrange(60)),
            "currency": "USD",
        }
        event.update(extra)
        events.append(event)
        return event

    for index in range(850):
        order_id = "ord-%04d" % (index + 1)
        day = 1 + (index % 14)
        total = rng.randrange(500, 45000)
        emit("order_created", order_id, day, 8, amount=money(total))
        for _line in range(5):
            emit("inventory_reserved", order_id, day, 9,
                 quantity=rng.randrange(1, 5))
        # Six installment captures that sum to the order total exactly.
        remaining = total
        for part in range(6):
            if part == 5:
                share = remaining
            else:
                share = max(1, remaining // (6 - part) + rng.randrange(-50, 51))
                share = min(share, remaining - (5 - part))
            remaining -= share
            emit("payment_captured", order_id, day, 10 + part,
                 amount=money(share))
        if index % 4 != 3:
            emit("shipment_dispatched", order_id, min(day + 1, 28), 12)
        if index % 7 == 6:
            emit("refund_issued", order_id, min(day + 2, 28), 13,
                 amount=money(max(1, total // 10)))
        if index % 17 == 16:
            # Impossible on purpose: refund far beyond captures.
            emit("refund_issued", order_id, min(day + 2, 28), 14,
                 amount=money(total * 3))
        if index % 23 == 22:
            emit("payment_captured", order_id, day, 15, amount="12.345")
        if index % 29 == 28:
            bad = emit("payment_captured", order_id, day, 16, amount="9.99")
            bad["currency"] = "EUR"

    # Shuffle arrival order in blocks so reduction order, not arrival
    # order, decides the result. Keep block size modest so the watermark
    # only rejects the deliberately late tail below.
    # Arrival roughly follows event time, shuffled within each day, so
    # the watermark only rejects the deliberately late tail below.
    events.sort(key=lambda e: e["occurred_at"][:10])
    shuffled = []
    start = 0
    while start < len(events):
        day = events[start]["occurred_at"][:10]
        end = start
        while end < len(events) and events[end]["occurred_at"][:10] == day:
            end += 1
        chunk = events[start:end]
        rng.shuffle(chunk)
        shuffled.extend(chunk)
        start = end
    events = shuffled

    # Deliberately late refunds: January 2 events arriving after the
    # stream has advanced well past January 5.
    for index in range(300):
        order_id = "ord-%04d" % (index + 1)
        seq += 1
        events.append({
            "event_id": "evt-%06d" % seq,
            "type": "refund_issued",
            "order_id": order_id,
            "occurred_at": "2026-01-02T09:00:00Z",
            "currency": "USD",
            "amount": "1.00",
        })

    # Pad with repeat deliveries (same event_id) to exactly 12000 rows.
    source = list(events)
    cursor = 0
    while len(events) < 12000:
        events.append(dict(source[cursor % len(source)]))
        cursor += 1
    return events[:12000]


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else "events.jsonl"
    events = build_events()
    with open(path, "w", encoding="utf-8") as fh:
        for event in events:
            fh.write(json.dumps(event, sort_keys=True) + "\n")
    print("wrote %d events to %s" % (len(events), path))


if __name__ == "__main__":
    main()
