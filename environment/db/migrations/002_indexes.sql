-- Lookup indexes for operator queries and replay audits.

CREATE INDEX IF NOT EXISTS event_ledger_order_idx
    ON event_ledger (order_id, occurred_at);
CREATE INDEX IF NOT EXISTS event_ledger_kind_idx
    ON event_ledger (kind, occurred_at);
CREATE INDEX IF NOT EXISTS order_state_status_idx
    ON order_state (status);
CREATE INDEX IF NOT EXISTS quarantine_reason_idx
    ON quarantine_row (reason);
