-- Commerce pipeline schema, applied once by the Postgres image
-- init directory in name order on a fresh data volume.  This is
-- the single schema file for the task: core tables first, then
-- lookup indexes.  Money is integer cents everywhere.

CREATE TABLE IF NOT EXISTS order_state (
    order_id        TEXT PRIMARY KEY,
    status          TEXT NOT NULL CHECK (status IN (
                        'created', 'partially_paid', 'paid',
                        'partially_refunded', 'refunded', 'shipped')),
    total_cents     BIGINT NOT NULL CHECK (total_cents > 0),
    captured_cents  BIGINT NOT NULL DEFAULT 0
                        CHECK (captured_cents >= 0),
    refunded_cents  BIGINT NOT NULL DEFAULT 0
                        CHECK (refunded_cents >= 0),
    reserved_units  BIGINT NOT NULL DEFAULT 0
                        CHECK (reserved_units >= 0),
    shipped         BOOLEAN NOT NULL DEFAULT FALSE,
    CHECK (captured_cents <= total_cents),
    CHECK (refunded_cents <= captured_cents)
);

CREATE TABLE IF NOT EXISTS event_ledger (
    event_id    TEXT PRIMARY KEY,
    order_id    TEXT NOT NULL REFERENCES order_state (order_id),
    kind        TEXT NOT NULL CHECK (kind IN (
                    'order_created', 'inventory_reserved',
                    'payment_captured', 'shipment_dispatched',
                    'refund_issued')),
    occurred_at TIMESTAMPTZ NOT NULL,
    cents       BIGINT NOT NULL DEFAULT 0,
    quantity    BIGINT NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS daily_summary (
    day             DATE PRIMARY KEY,
    orders          BIGINT NOT NULL DEFAULT 0,
    gross_cents     BIGINT NOT NULL DEFAULT 0,
    captured_cents  BIGINT NOT NULL DEFAULT 0,
    refunded_cents  BIGINT NOT NULL DEFAULT 0,
    net_cents       BIGINT NOT NULL DEFAULT 0,
    reserved_units  BIGINT NOT NULL DEFAULT 0,
    shipments       BIGINT NOT NULL DEFAULT 0,
    CHECK (net_cents = captured_cents - refunded_cents)
);

CREATE TABLE IF NOT EXISTS quarantine_row (
    event_id TEXT NOT NULL,
    reason   TEXT NOT NULL,
    PRIMARY KEY (event_id, reason)
);

CREATE TABLE IF NOT EXISTS late_event (
    event_id TEXT PRIMARY KEY
);

CREATE TABLE IF NOT EXISTS partition_checksum (
    day     DATE PRIMARY KEY REFERENCES daily_summary (day),
    sha256  TEXT NOT NULL CHECK (char_length(sha256) = 64)
);
-- Lookup indexes for operator queries and replay audits.
CREATE INDEX IF NOT EXISTS event_ledger_order_idx
    ON event_ledger (order_id, occurred_at);
CREATE INDEX IF NOT EXISTS event_ledger_kind_idx
    ON event_ledger (kind, occurred_at);
CREATE INDEX IF NOT EXISTS order_state_status_idx
    ON order_state (status);
CREATE INDEX IF NOT EXISTS quarantine_reason_idx
    ON quarantine_row (reason);
