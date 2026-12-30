"""Infrastructure contract: modules, container, schema, sink.

These checks read only the starting workspace plus the container
files, so they run unchanged against the baseline, the reference
solution and the alternative implementation.  They pin the shape
of the engineering surface: a real multi module codebase, a
pinned offline image that carries no tests or solution, a real
Postgres service with migrations, and a parameterized sink plan.
"""
import os
import sys
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..")
ENV_DIR = os.path.join(ROOT, "environment")
APP_DIR = os.path.join(ENV_DIR, "app")
sys.path.insert(0, ENV_DIR)

from app import pg_sink
from app.pipeline import run_pipeline


def read(relpath):
    with open(os.path.join(ROOT, relpath), encoding="utf-8") as fh:
        return fh.read()


class ModuleSurfaceTest(unittest.TestCase):
    def test_starting_codebase_has_real_module_surface(self):
        names = [name for name in os.listdir(APP_DIR)
                 if name.endswith(".py")]
        self.assertGreaterEqual(len(names), 10)
        total = sum(os.path.getsize(os.path.join(APP_DIR, name))
                    for name in names)
        self.assertGreaterEqual(total, 42000)
        for expected in ("event_envelope.py", "schema_validator.py",
                         "idempotency_store.py", "watermark_window.py",
                         "order_ledger_agg.py", "refund_reconciler.py",
                         "dlq_replay.py", "backpressure_runner.py",
                         "metrics_exporter.py", "pg_sink.py"):
            self.assertIn(expected, names)

    def test_stage_modules_import_without_side_effects(self):
        import app.amount_codec
        import app.backpressure_runner
        import app.dlq_replay
        import app.event_envelope
        import app.idempotency_store
        import app.metrics_exporter
        import app.order_ledger_agg
        import app.pipeline_config
        import app.refund_reconciler
        import app.schema_validator
        import app.serialization
        import app.watermark_window
        config = app.pipeline_config.DEFAULT_CONFIG
        self.assertEqual(config.watermark_lag_days, 2)
        self.assertEqual(config.supported_currency, "USD")


class ContainerTest(unittest.TestCase):
    def test_dockerfile_pinned_and_carries_only_starting_code(self):
        text = read("Dockerfile")
        self.assertIn("FROM python:3.12.7-slim-bookworm", text)
        copy_lines = [line for line in text.splitlines()
                      if line.startswith("COPY ")]
        self.assertTrue(copy_lines)
        for line in copy_lines:
            for banned in ("tests", "solution", "checkpoints",
                           "milestones", "audit"):
                self.assertNotIn(banned, line)
        self.assertIn("environment/app", text)
        self.assertIn("environment/fixtures", text)
        self.assertIn("instruction.md", text)

    def test_compose_has_real_postgres_with_init_and_health(self):
        text = read("docker-compose.yml")
        self.assertIn("postgres:16-alpine", text)
        self.assertIn("/docker-entrypoint-initdb.d", text)
        self.assertIn("environment/db/migrations", text)
        self.assertIn("pg_isready", text)
        self.assertIn("service_healthy", text)
        # No copyleft database or cache image is pulled in.
        for banned in ("redis", "mysql", "mariadb", "mongo"):
            self.assertNotIn(banned, text.lower())


class SchemaTest(unittest.TestCase):
    def test_migration_tables_and_money_checks(self):
        sql = read(os.path.join("environment", "db", "migrations",
                                "001_core_tables.sql"))
        for table in ("order_state", "event_ledger", "daily_summary",
                      "quarantine_row", "late_event",
                      "partition_checksum"):
            self.assertIn("CREATE TABLE IF NOT EXISTS " + table, sql)
        self.assertIn("captured_cents <= total_cents", sql)
        self.assertIn("refunded_cents <= captured_cents", sql)
        self.assertIn("net_cents = captured_cents - refunded_cents", sql)
        ddl = "\n".join(line for line in sql.splitlines()
                        if not line.strip().startswith("--"))
        self.assertNotIn("FLOAT", ddl.upper())
        self.assertNotIn("DOUBLE", ddl.upper())
        self.assertNotIn("REAL", ddl.upper())

    def test_init_wrapper_runs_migrations_in_order(self):
        sql = read(os.path.join("environment", "db", "init",
                                "01_schema.sql"))
        self.assertLess(sql.index("001_core_tables.sql"),
                        sql.index("002_indexes.sql"))


class PgSinkTest(unittest.TestCase):
    def _result(self):
        events = [
            {"event_id": "e1", "type": "order_created",
             "order_id": "ord'quoted", "occurred_at": "2026-01-05T09:00:00Z",
             "currency": "USD", "amount": "20.00"},
            {"event_id": "e2", "type": "payment_captured",
             "order_id": "ord'quoted", "occurred_at": "2026-01-05T10:00:00Z",
             "currency": "USD", "amount": "20.00"},
            {"event_id": "e3", "type": "refund_issued",
             "order_id": "ord'quoted", "occurred_at": "2026-01-05T11:00:00Z",
             "currency": "USD", "amount": "5.00"},
        ]
        return run_pipeline(events)

    def test_statement_plan_is_fully_parameterized(self):
        plan = pg_sink.build_statement_plan(self._result())
        self.assertTrue(plan)
        for sql, params in plan:
            self.assertNotIn("ord'quoted", sql)
            self.assertEqual(sql.count("%s"), len(params), sql)
        order_sql, order_params = plan[0]
        self.assertEqual(order_params[0], "ord'quoted")
        self.assertIn("ON CONFLICT (order_id) DO UPDATE", order_sql)
        self.assertIn("CASE WHEN", order_sql)

    def test_daily_summary_net_is_captured_minus_refunded(self):
        bucket = self._result()["daily_summary"][0]
        sql, params = pg_sink.daily_summary_statement(bucket)
        self.assertIn("EXCLUDED.captured_cents - EXCLUDED.refunded_cents",
                      sql)
        self.assertEqual(params[5], 1500)

    def test_sqlite_replay_matches_result_shape(self):
        counts = pg_sink.replay_into_sqlite(self._result())
        self.assertEqual(counts["order_state"], 1)
        self.assertEqual(counts["daily_summary"], 1)
        self.assertEqual(counts["quarantine_row"], 0)
        self.assertEqual(counts["late_event"], 0)

    def test_sink_config_never_describes_a_credential(self):
        described = pg_sink.SinkConfig.from_env({}).describe()
        self.assertEqual(described["host"], "db")
        self.assertNotIn("password", described)


if __name__ == "__main__":
    unittest.main()
