"""Postgres sink adapter backed by the pg8000 driver.

The pipeline itself is a pure reducer.  Persistence is an adapter
concern: this module turns a pipeline result into parameterized
statements for the schema in environment/db/init, and when
PGHOST is present in the environment it connects to that
Postgres server through pg8000.dbapi and executes the plan in
one transaction.  The same plan can also be replayed into a
local sqlite database so statement shapes stay exercised in
offline unit work.

Statement plan order matters: order rows land first, then daily
summaries and their partition checksums, then quarantine rows
and late rows.  Identifiers in the SQL text are fixed literals
from this module, never caller input.
"""

import os
import sqlite3

try:
    import pg8000.dbapi
except ImportError:
    pg8000 = None

TABLES = ("order_state", "event_ledger", "daily_summary",
          "quarantine_row", "late_event", "partition_checksum")
SCHEMA_FILES = ("01_schema.sql",)


class SinkConfig:
    """Connection settings read from a mapping, never logged whole."""

    def __init__(self, host="db", port=5432, database="commerce",
                 user="commerce", password=None):
        self.host = host
        self.port = int(port)
        self.database = database
        self.user = user
        self.password = password

    @classmethod
    def from_env(cls, env=None):
        env = os.environ if env is None else env
        return cls(
            host=env.get("PGHOST", "db"),
            port=env.get("PGPORT", "5432"),
            database=env.get("PGDATABASE", "commerce"),
            user=env.get("PGUSER", "commerce"),
            password=env.get("PGPASSWORD") or None,
        )

    def describe(self):
        return {"host": self.host, "port": self.port,
                "database": self.database, "user": self.user,
                "credential": "supplied by deployment, not stored here"}


def order_upsert_statement(order_id, order):
    """Statement that writes one order state row."""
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


def partition_checksum_statement(day, digest):
    sql = ("INSERT INTO partition_checksum (day, sha256) "
           "VALUES (%s, %s) ON CONFLICT (day) DO UPDATE SET "
           "sha256 = EXCLUDED.sha256")
    return sql, (day, digest)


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
    for day in sorted(result["partition_checksums"]):
        plan.append(partition_checksum_statement(
            day, result["partition_checksums"][day]))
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
CREATE TABLE IF NOT EXISTS partition_checksum (
    day TEXT PRIMARY KEY,
    sha256 TEXT NOT NULL
);
"""


def _to_sqlite(sql):
    return sql.replace("%s", "?").replace("EXCLUDED.", "excluded.")


def replay_into_sqlite(result, path=":memory:"):
    """Replay a result into sqlite and return row counts per table."""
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
                      "quarantine_row", "late_event",
                      "partition_checksum"):
            cursor = connection.execute(
                "SELECT COUNT(*) FROM " + table)
            counts[table] = cursor.fetchone()[0]
        return counts
    finally:
        connection.close()


def healthcheck_statement():
    return "SELECT 1", ()


def connect(config=None, env=None):
    """Open a live Postgres connection through pg8000.dbapi."""
    if pg8000 is None:
        raise RuntimeError(
            "pg8000 driver is not installed; "
            "install requirements.lock")
    config = config or SinkConfig.from_env(env)
    kwargs = {"host": config.host, "port": config.port,
              "database": config.database, "user": config.user,
              "timeout": 5}
    if config.password:
        kwargs["password"] = config.password
    return pg8000.dbapi.connect(**kwargs)


def ping(env=None):
    """Run SELECT 1 against the configured server."""
    connection = connect(env=env)
    try:
        cursor = connection.cursor()
        try:
            cursor.execute("SELECT 1")
            row = cursor.fetchone()
            return bool(row) and row[0] == 1
        finally:
            cursor.close()
    finally:
        connection.close()


def persist_result(result, env=None):
    """Write one pipeline result to Postgres in one transaction.

    Every statement in the plan executes with its bound
    parameters, then row counts are read back from the same
    connection before commit.  The cursor and the connection
    are closed in finally blocks on every path, and a failure
    rolls the transaction back before propagating.
    """
    connection = connect(env=env)
    try:
        cursor = connection.cursor()
        try:
            plan = build_statement_plan(result)
            for sql, params in plan:
                cursor.execute(sql, params)
            counts = {}
            for table in ("order_state", "daily_summary",
                          "quarantine_row", "late_event",
                          "partition_checksum"):
                cursor.execute("SELECT COUNT(*) FROM " + table)
                counts[table] = cursor.fetchone()[0]
            connection.commit()
            return {"statements": len(plan), "counts": counts}
        except Exception:
            connection.rollback()
            raise
        finally:
            cursor.close()
    finally:
        connection.close()


def fetch_order(order_id, env=None):
    """Read one order state row from Postgres, or None."""
    connection = connect(env=env)
    try:
        cursor = connection.cursor()
        try:
            cursor.execute(
                "SELECT order_id, status, total_cents, "
                "captured_cents, refunded_cents, reserved_units, "
                "shipped FROM order_state WHERE order_id = %s",
                (order_id,))
            row = cursor.fetchone()
            if row is None:
                return None
            keys = ("order_id", "status", "total_cents",
                    "captured_cents", "refunded_cents",
                    "reserved_units", "shipped")
            return dict(zip(keys, row))
        finally:
            cursor.close()
    finally:
        connection.close()


def fetch_daily_summary(env=None):
    """Read every daily summary row from Postgres, by day."""
    connection = connect(env=env)
    try:
        cursor = connection.cursor()
        try:
            cursor.execute(
                "SELECT day, orders, gross_cents, captured_cents, "
                "refunded_cents, net_cents, reserved_units, "
                "shipments FROM daily_summary ORDER BY day")
            keys = ("date", "orders", "gross_cents",
                    "captured_cents", "refunded_cents", "net_cents",
                    "reserved_units", "shipments")
            rows = []
            for row in cursor.fetchall():
                record = dict(zip(keys, row))
                record["date"] = str(record["date"])
                rows.append(record)
            return rows
        finally:
            cursor.close()
    finally:
        connection.close()
