# Commerce transaction pipeline rebuild

Rebuild the event pipeline in `environment/app/pipeline.py` so that a messy
commerce event stream reduces to one deterministic, auditable result.
Order, payment, refund, inventory and shipment events arrive out of order,
some deliveries repeat, some amounts would drift if handled as floats, and
some events arrive too late to rewrite a closed day.

## Public API

Keep these two entry points:

- `parse_amount_cents(value) -> int`
- `run_pipeline(events) -> dict`
- `process_file(input_path, output_dir) -> dict`

`process_file` reads JSON Lines and writes `daily_summary.json`,
`order_states.json`, `quarantine.json`, `late_report.json` and
`partition_checksums.json` into the output directory, each with sorted keys
and a trailing newline.

## Event shape

Each event is a dict with `event_id`, `type`, `order_id`, `occurred_at`
(ISO 8601 UTC, for example `2026-01-05T10:30:00Z`) and `currency`.
Money events (`order_created`, `payment_captured`, `refund_issued`) also
carry `amount` as a decimal string such as `"129.99"`.
`inventory_reserved` may carry an integer `quantity` (default 1).
`shipment_dispatched` carries no amount.

## Money

Amounts are decimal strings. Convert them to integer cents exactly.
Reject floats, booleans, non numeric strings, and strings with more than
two decimal places by raising `ValueError` from `parse_amount_cents`.
`"7"` is 700 cents, `"7.5"` is 750 cents, `"0.01"` is 1 cent.

## Validation and quarantine

Invalid events never reach the reducer. They are reported in `quarantine`
as `{"event_id": ..., "reason": ...}` in arrival order, using the event id
when present and `None` otherwise. Reasons:

- `missing_field`: a required field is absent or empty, or the event is
  not a dict.
- `unknown_type`: the type is not one of the five known types.
- `bad_timestamp`: `occurred_at` cannot be parsed.
- `unsupported_currency`: currency is not `USD`.
- `bad_amount`: a money amount cannot be parsed as exact cents.
- `non_positive_amount`: a money amount is zero or negative.
- `bad_quantity`: quantity is not a positive integer.

## Deduplication

The first delivery of an `event_id` wins. Later deliveries with the same
id are dropped and counted in `duplicates`, whatever their payload says.
Events without an id cannot be deduplicated and fail validation instead.

## Late events and the watermark

Scan valid, deduplicated events in arrival order. Track the newest event
date seen so far. The watermark is that date minus two days. An event
whose date is strictly before the watermark is late: it is excluded from
the reducer, its id is appended to `late_events` in arrival order, and it
does not move the watermark. An event exactly on the watermark date is
still accepted and its day is recomputed.

## Reduction order and state rules

Accepted events are reduced in a canonical order: by `occurred_at`, then
by type priority (`order_created`, `inventory_reserved`,
`payment_captured`, `shipment_dispatched`, `refund_issued`), then by
`event_id`. Arrival order must not change the result for accepted events.

Order state tracks `status`, `total_cents`, `captured_cents`,
`refunded_cents`, `reserved_units` and `shipped`. Status is one of
`created`, `partially_paid`, `paid`, `partially_refunded`, `refunded`,
`shipped`. A shipped order keeps status `shipped` even if a refund lands
afterwards, while its money fields still update.

Impossible transitions are quarantined (after validation failures, in
reduction order) and change nothing:

- `unknown_order`: a non creation event names an order that does not exist.
- `duplicate_order`: a second `order_created` for an existing order.
- `overpayment`: cumulative captures would exceed the order total.
- `refund_exceeds_captured`: cumulative refunds would exceed captures.
- `shipment_before_paid`: shipment before the order is captured in full.
- `duplicate_shipment`: a second shipment for the same order.
- `inventory_after_shipment`: a reservation after shipment.

## Outputs

`run_pipeline` returns a dict with:

- `daily_summary`: one bucket per UTC date that has at least one applied
  event, sorted by date. Each bucket has `date`, `orders`, `gross_cents`
  (order totals), `captured_cents`, `refunded_cents`, `net_cents`
  (captured minus refunded), `reserved_units` and `shipments`, all
  attributed to the applied event date.
- `orders`: order id to state dict, as described above.
- `quarantine`: validation failures in arrival order, then transition
  failures in reduction order.
- `late_events`: late event ids in arrival order.
- `duplicates`: count of dropped repeat deliveries.
- `partition_checksums`: date to the SHA-256 hex digest of the canonical
  JSON encoding of that date bucket (sorted keys, compact separators).

Two runs over the same input must produce byte identical output files.
No network, no wall clock, no randomness, standard library only.
