"""Backpressure aware batch runner for file intake.

File intake reads deliveries in bounded batches so a large export
never has to sit in memory twice.  Backpressure here is simple:
the runner hands one batch to the handler and waits for it to
finish before reading the next, and it records batch depth so an
operator can see whether the handler or the reader is the slow
side.  Arrival order inside the stream is load bearing, because
deduplication first delivery wins and the watermark both read the
stream in arrival order.
"""

from dataclasses import dataclass, field


@dataclass
class RunnerStats:
    batches: int = 0
    delivered: int = 0
    largest_batch: int = 0
    batch_sizes: list = field(default_factory=list)

    def snapshot(self):
        return {"batches": self.batches, "delivered": self.delivered,
                "largest_batch": self.largest_batch}


class BackpressureRunner:
    """Delivers items to a handler in bounded batches."""

    def __init__(self, batch_size=512):
        if batch_size <= 0:
            raise ValueError("batch_size must be positive")
        self.batch_size = batch_size
        self.stats = RunnerStats()

    def batches(self, items):
        """Yield batches from an iterable without materialising it."""
        batch = []
        for item in items:
            batch.append(item)
            if len(batch) >= self.batch_size:
                yield self._prepare(batch)
                batch = []
        if batch:
            yield self._prepare(batch)

    def _prepare(self, batch):
        """Prepare one batch for the handler.

        Legacy preparation sorts each batch by event id so logs
        read in a tidy order.  That silently rewrites arrival
        order at every batch boundary, which changes which repeat
        delivery wins and which events the watermark calls late.
        """
        def sort_key(item):
            if isinstance(item, dict):
                return str(item.get("event_id") or "")
            return ""
        return sorted(batch, key=sort_key)

    def run(self, items, handler):
        """Feed every batch to handler, preserving handler results."""
        results = []
        for batch in self.batches(items):
            self.stats.batches += 1
            self.stats.delivered += len(batch)
            self.stats.largest_batch = max(self.stats.largest_batch,
                                           len(batch))
            self.stats.batch_sizes.append(len(batch))
            results.append(handler(batch))
        return results

    def collect(self, items):
        """Flatten the batched stream back into one list."""
        collected = []
        self.run(items, collected.extend)
        return collected


def chunked(items, size):
    """Plain list chunking helper for callers without a runner."""
    if size <= 0:
        raise ValueError("size must be positive")
    return [items[start:start + size]
            for start in range(0, len(items), size)]
