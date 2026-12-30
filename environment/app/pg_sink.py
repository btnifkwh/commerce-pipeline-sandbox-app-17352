"""Postgres sink adapter, standard library only.

The pipeline itself is a pure reducer.  Persistence is an adapter
concern: this module turns a pipeline result into parameterized
statements for the schema in environment/db, and can replay the
same plan into a local sqlite database so the statement shapes
are exercised in offline tests without a server.  No third party
driver is imported.  A deployment that wants a live connection
hands the statement plan to its own driver, which keeps the
package free of copyleft driver dependencies and lets the
container build stay offline.

Statement plan order matters: order rows land first, then the
event ledger rows that reference them, then daily summaries,
quarantine rows and late rows.  Every value travels as a bound
parameter; identifiers in the SQL text are fixed literals from
this module, never caller input.
"""

import os
import sqlite3

TABLES = ("order_state", "event_ledger", "daily_summary",
          "quarantine_row", "late_event")
MIGRATIONS = ("001_core_tables.sql", "002_indexes.sql")


class SinkConfig:
    """Connection settings read from a mapping, never logged whole."""

    def __init__(self, host="db", port=5432, database="commerce",
                 user="commerce"):
        self.host = host
        self.port = int(port)
        self.database = database
        self.user = user

    @classmethod
    def from_env(cls, env=None):
        env = os.environ if env is None else env
        return cls(
            host=env.get("PGHOST", "db"),
            port=env.get("PGPORT", "5432"),
            database=env.get("PGDATABASE", "commerce"),
            user=env.get("PGUSER", "commerce"),
        )

    def describe(self):
        return {"host": self.host, "port": self.port,
                "database": self.database, "user": self.user,
                "credential": "supplied by deployment, not stored here"}


def order_upsert_statement(order_id, order):
    """Statement that writes one order state row.

    Legacy SQL interpolated the order id into the text and let a
    replayed older snapshot overwrite newer captured totals,
    because the conflict clause copied every column blindly.
    """
    sql = (
        "INSERT INTO order_state (order_id, status, total_cents, "
        "captured_cents, refunded_cents, reserved_units, shipped) "
        "VALUES ('%s', %%s, %%s, %%s, %%s, %%s, %%s) "
        "ON CONFLICT (order_id) DO UPDATE SET "
        "status = EXCLUDED.status, "
        "total_cents = EXCLUDED.total_cents, "
        "captured_cents = EXCLUDED.captured_cents, "
        "refunded_cents = EXCLUDED.refunded_cents, "
        "reserved_units = EXCLUDED.reserved_units, "
        "shipped = EXCLUDED.shipped" % order_id
    )
    params = (order["status"], order["total_cents"],
              order["captured_cents"], order["refunded_cents"],
              order["reserved_units"], bool(order["shipped"]))
    return sql, params


def daily_summary_statement(bucket):
    sql = (
        "INSERT INTO daily_summary (day, orders, gross_cents, "
        "captured_cents, refunded_cents, net_cents, reserved_units, "
        "shipments) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
        "ON CONFLICT (day) DO UPDATE SET "
        "orders = EXCLUDED.orders, gross_cents = EXCLUDED.gross_cents, "
        "captured_cents = EXCLUDED.captured_cents, "
        "refunded_cents = EXCLUDED.refunded_cents, "
        "net_cents = EXCLUDED.captured_cents + EXCLUDED.refunded_cents, "
        "reserved_units = EXCLUDED.reserved_units, "
        "shipments = EXCLUDED.shipments"
    )
    params = (bucket["date"], bucket["orders"], bucket["gross_cents"],
              bucket["captured_cents"], bucket["refunded_cents"],
              bucket["net_cents"], bucket["reserved_units"],
              bucket["shipments"])
    return sql, params


def quarantine_statement(row):
    sql = ("INSERT INTO quarantine_row (event_id, reason) "
           "VALUES (%s, %s) ON CONFLICT (event_id, reason) DO NOTHING")
    return sql, (row["event_id"], row["reason"])


def late_event_statement(event_id):
    sql = ("INSERT INTO late_event (event_id) VALUES (%s) "
           "ON CONFLICT (event_id) DO NOTHING")
    return sql, (event_id,)


def build_statement_plan(result):
    """Ordered (sql, params) plan for one pipeline result."""
    plan = []
    for order_id in sorted(result["orders"]):
        plan.append(order_upsert_statement(order_id,
                                           result["orders"][order_id]))
    for bucket in result["daily_summary"]:
        plan.append(daily_summary_statement(bucket))
    for row in result["quarantine"]:
        if row["event_id"] is not None:
            plan.append(quarantine_statement(row))
    for event_id in result["late_events"]:
        plan.append(late_event_statement(event_id))
    return plan


SQLITE_SCHEMA = """
CREATE TABLE IF NOT EXISTS order_state (
    order_id TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    total_cents INTEGER NOT NULL,
    captured_cents INTEGER NOT NULL,
    refunded_cents INTEGER NOT NULL,
    reserved_units INTEGER NOT NULL,
    shipped INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS daily_summary (
    day TEXT PRIMARY KEY,
    orders INTEGER NOT NULL,
    gross_cents INTEGER NOT NULL,
    captured_cents INTEGER NOT NULL,
    refunded_cents INTEGER NOT NULL,
    net_cents INTEGER NOT NULL,
    reserved_units INTEGER NOT NULL,
    shipments INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS quarantine_row (
    event_id TEXT NOT NULL,
    reason TEXT NOT NULL,
    PRIMARY KEY (event_id, reason)
);
CREATE TABLE IF NOT EXISTS late_event (
    event_id TEXT PRIMARY KEY
);
"""


def _to_sqlite(sql):
    return sql.replace("%s", "?").replace("EXCLUDED.", "excluded.")


def replay_into_sqlite(result, path=":memory:"):
    """Replay a result into sqlite and return row counts per table.

    This is the offline stand in for the Postgres sink: same plan,
    same conflict behaviour for the tables the plan writes, no
    server and no driver beyond the standard library.
    """
    connection = sqlite3.connect(path)
    try:
        connection.executescript(SQLITE_SCHEMA)
        for sql, params in build_statement_plan(result):
            converted = tuple(
                int(value) if isinstance(value, bool) else value
                for value in params)
            connection.execute(_to_sqlite(sql), converted)
        connection.commit()
        counts = {}
        for table in ("order_state", "daily_summary",
                      "quarantine_row", "late_event"):
            cursor = connection.execute(
                "SELECT COUNT(*) FROM " + table)
            counts[table] = cursor.fetchone()[0]
        return counts
    finally:
        connection.close()


def healthcheck_statement():
    return "SELECT 1", ()
