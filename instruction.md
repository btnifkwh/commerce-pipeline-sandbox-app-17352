# Commerce transaction pipeline rebuild

Rebuild the event pipeline under `environment/app/` so that a messy
commerce event stream reduces to one deterministic, auditable result.
Order, payment, refund, inventory and shipment events arrive out of order,
some deliveries repeat, some amounts would drift if handled as floats, and
some events arrive too late to rewrite a closed day.

The starting codebase is a real multi module package whose stages
have to satisfy the contract together rather than one file at a time:

- `amount_codec.py` parses and formats money.
- `event_envelope.py` normalizes deliveries and owns canonical order.
- `schema_validator.py` applies the validation contract below.
- `idempotency_store.py` claims deliveries so the first one wins.
- `watermark_window.py` tracks the late event watermark.
- `order_ledger_agg.py` applies order state transitions.
- `refund_reconciler.py` posts refunds against captured money.
- `dlq_replay.py` collects quarantine rows in their two lanes.
- `metrics_exporter.py` folds applied events into daily buckets.
- `backpressure_runner.py` feeds file intake in bounded batches.
- `serialization.py` writes deterministic outputs and checksums.
- `pipeline_config.py` holds the contract defaults.
- `pg_sink.py` turns a result into parameterized Postgres statements
  for the schema in `environment/db/init/` and executes them through
  the pg8000 driver when `PGHOST` is configured.
- `cache_store.py` caches a result in Redis through the redis-py
  client when `REDIS_HOST` is configured.
- `http_service.py` exposes the pipeline over TCP through a
  `ThreadingHTTPServer` with injected callbacks.
- `pipeline.py` composes the stages and adapters behind the public API.

Fix the stages so the whole contract holds at once. A fix in one
module that another module quietly undoes does not count.

## Public API

Keep these entry points:

- `parse_amount_cents(value) -> int`
- `run_pipeline(events) -> dict`
- `process_file(input_path, output_dir) -> dict`
- `persist_result(result)`, `cache_result(result)` and
  `health_report()` for the live adapters
- `make_http_server(host, port)` and `serve_http(host, port)`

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
- `unsupported_currency`: currency is not exactly `USD`.
- `bad_amount`: a money amount cannot be parsed as exact cents.
- `non_positive_amount`: a money amount is zero or negative.
- `bad_quantity`: quantity is not a positive integer (booleans count
  as malformed, not as one unit).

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
The reducer itself reads no wall clock and uses no randomness; the
live adapters below are the only parts that touch the network.

## Intake order

`process_file` may read in bounded batches, but batching must never
reorder deliveries. Deduplication and the watermark read arrival
order across the whole file, including across batch boundaries.

## Persistence, cache and HTTP adapters

`environment/db/init/01_schema.sql` is the single schema file. It
defines the Postgres schema: order state, event ledger, daily
summary, quarantine rows, late events and partition checksums, with
integer cent columns and checks that captures never exceed the
total, refunds never exceed captures, and daily net equals captured
minus refunded. `docker-compose.yml` runs a real
`postgres:16.4-alpine` service whose init directory applies that
file, a real `redis:7.2.4-alpine` cache service, and an `api` service
running the HTTP server, all on one internal bridge network with
healthchecks the other services wait on. The solver image carries
only `requirements.lock`, the starting code, the schema init
directory, fixtures and this instruction, and installs the locked
drivers at build time.

`app.pg_sink.build_statement_plan(result)` returns ordered
parameterized statements for a pipeline result. Every value travels
as a bound parameter, never interpolated into SQL text. The order
upsert is monotonic, so replaying an older snapshot cannot move
captured or refunded totals backwards or unship an order, and the
daily summary upsert stores net as captured minus refunded. When
`PGHOST` is present, `persist_result` connects through
`pg8000.dbapi` and executes the plan in one transaction, closing
the cursor and connection on every path. `replay_into_sqlite`
exercises the same plan offline against the sqlite module.

When `REDIS_HOST` is present, `cache_result` connects through
`redis.Redis` and stores the daily summary and full result with
`setex`, the order ids with `sadd`, after deleting stale keys, and
reads the summary back with `get`. The client is closed on every
path. Without a configured cache host the same contract runs
against an in process store for local unit work.

The HTTP service is a `ThreadingHTTPServer` listening on TCP. It
receives the pipeline entry point and the persistence, cache and
health callbacks by injection from `app.pipeline`, so every request
reduces through the same `run_pipeline` as the library path:

- `GET /health` returns dependency health. Postgres health is a
  real `SELECT 1` through pg8000 and Redis health is a real `PING`
  through redis-py, each when its host variable is configured.
- `POST /pipeline` accepts `{"events": [...]}` or a bare event
  list, reduces it, persists and caches the result when configured,
  and returns `{"result": ..., "persisted": ..., "cached": ...}`.
- `GET /summary` returns the latest daily summary rows.
- `GET /orders/<order_id>` returns one order state row.

`python3 -m app serve` starts the service on `API_HOST` and
`API_PORT`. The file form, `python3 -m app INPUT OUTPUT_DIR`,
persists and caches after writing outputs when `PGHOST` or
`REDIS_HOST` is configured. Driver versions are pinned in
`requirements.lock`: `pg8000==1.31.2` and `redis==5.2.1`, with
their transitive dependencies locked alongside.
