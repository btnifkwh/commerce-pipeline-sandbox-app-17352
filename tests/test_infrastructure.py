"""Infrastructure contract: modules, container, schema, sink.

These checks read the starting workspace plus the container
files, so they run unchanged against the baseline, the
reference solution and the alternative implementation.  They
pin the shape of the engineering surface: a real multi module
codebase with no orphan modules, a pinned image that installs
the locked drivers and carries no answer material, real
Postgres and Redis services on an internal network, a single
schema file, and a parameterized sink plan.
"""
import ast
import collections
import json
import os
import sqlite3
import sys
import tempfile
import unittest
import urllib.request

ROOT = os.path.join(os.path.dirname(__file__), "..")
ENV_DIR = os.path.join(ROOT, "environment")
APP_DIR = os.path.join(ENV_DIR, "app")
sys.path.insert(0, ENV_DIR)

from app import cache_store, pg_sink, pipeline
from app.pipeline import run_pipeline


def read(relpath):
    with open(os.path.join(ROOT, relpath), encoding="utf-8") as fh:
        return fh.read()


def app_modules():
    return sorted(name for name in os.listdir(APP_DIR)
                  if name.endswith(".py"))


class ModuleSurfaceTest(unittest.TestCase):
    def test_starting_codebase_has_real_module_surface(self):
        names = app_modules()
        self.assertGreaterEqual(len(names), 14)
        total = sum(os.path.getsize(os.path.join(APP_DIR, name))
                    for name in names)
        self.assertGreaterEqual(total, 55000)
        for expected in ("event_envelope.py", "schema_validator.py",
                         "idempotency_store.py", "watermark_window.py",
                         "order_ledger_agg.py", "refund_reconciler.py",
                         "dlq_replay.py", "backpressure_runner.py",
                         "metrics_exporter.py", "pg_sink.py",
                         "cache_store.py", "http_service.py",
                         "pipeline.py", "amount_codec.py",
                         "serialization.py", "pipeline_config.py"):
            self.assertIn(expected, names)

    def test_repeated_line_rate_is_bounded(self):
        lines = []
        for name in app_modules():
            with open(os.path.join(APP_DIR, name),
                      encoding="utf-8") as fh:
                for line in fh:
                    stripped = line.strip()
                    if stripped:
                        lines.append(stripped)
        counts = collections.Counter(lines)
        repeated = sum(value - 1 for value in counts.values()
                       if value > 1)
        self.assertLessEqual(repeated / len(lines), 0.20)

    def test_pipeline_imports_every_business_module(self):
        business = {name[:-3] for name in app_modules()
                    if not name.startswith("__")}

        def imports_of(module):
            path = os.path.join(APP_DIR, module + ".py")
            with open(path, encoding="utf-8") as fh:
                tree = ast.parse(fh.read())
            found = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        parts = alias.name.split(".")
                        if parts[0] == "app" and len(parts) > 1:
                            found.add(parts[1])
                elif isinstance(node, ast.ImportFrom):
                    if node.level:
                        if node.module:
                            found.add(node.module.split(".")[0])
                        else:
                            for alias in node.names:
                                found.add(alias.name.split(".")[0])
                    elif node.module:
                        parts = node.module.split(".")
                        if parts[0] == "app" and len(parts) > 1:
                            found.add(parts[1])
                        elif parts[0] == "app":
                            for alias in node.names:
                                found.add(alias.name.split(".")[0])
            return found & business

        reached, frontier = {"pipeline"}, ["pipeline"]
        while frontier:
            current = frontier.pop()
            for target in imports_of(current):
                if target not in reached:
                    reached.add(target)
                    frontier.append(target)
        self.assertEqual(business - reached, set())

    def test_stage_modules_import_without_side_effects(self):
        import app.amount_codec
        import app.backpressure_runner
        import app.cache_store
        import app.dlq_replay
        import app.event_envelope
        import app.http_service
        import app.idempotency_store
        import app.metrics_exporter
        import app.order_ledger_agg
        import app.pg_sink
        import app.pipeline
        import app.pipeline_config
        import app.refund_reconciler
        import app.schema_validator
        import app.serialization
        import app.watermark_window
        config = app.pipeline_config.DEFAULT_CONFIG
        self.assertEqual(config.watermark_lag_days, 2)
        self.assertEqual(config.supported_currency, "USD")


class RuntimeSurfaceTest(unittest.TestCase):
    EVENTS = [
        {"event_id": "r1", "type": "order_created",
         "order_id": "ord-runtime",
         "occurred_at": "2026-01-05T09:00:00Z",
         "currency": "USD", "amount": "20.00"},
        {"event_id": "r2", "type": "payment_captured",
         "order_id": "ord-runtime",
         "occurred_at": "2026-01-05T10:00:00Z",
         "currency": "USD", "amount": "20.00"},
    ]

    def test_entrypoints_call_every_stage_offline(self):
        result = run_pipeline(self.EVENTS)
        self.assertIn("ord-runtime", result["orders"])
        self.assertIsNone(pipeline.persist_result(result, env={}))
        self.assertIsNone(pipeline.fetch_order("ord-runtime", env={}))
        self.assertIsNone(pipeline.fetch_daily_summary(env={}))
        health = pipeline.health_report(env={})
        self.assertEqual(health["status"], "ok")
        cached = pipeline.cache_result(result, env={})
        self.assertFalse(cached["live"])
        self.assertTrue(cached["summary_roundtrip"])
        self.assertTrue(pipeline.result_digest(result))
        with tempfile.TemporaryDirectory() as tmp:
            input_path = os.path.join(tmp, "events.jsonl")
            with open(input_path, "w", encoding="utf-8") as fh:
                for event in self.EVENTS:
                    fh.write(json.dumps(event) + "\n")
            filed = pipeline.process_file(
                input_path, os.path.join(tmp, "out"))
            self.assertIn("ord-runtime", filed["orders"])
            for name in ("daily_summary.json", "order_states.json",
                         "quarantine.json", "late_report.json",
                         "partition_checksums.json"):
                self.assertTrue(os.path.exists(
                    os.path.join(tmp, "out", name)))

    def test_http_server_endpoints_over_tcp(self):
        from app import http_service
        server = pipeline.make_http_server("127.0.0.1", 0, env={})
        thread = http_service.run_in_thread(server)
        base = "http://127.0.0.1:%d" % server.server_address[1]
        try:
            with urllib.request.urlopen(base + "/health",
                                        timeout=5) as response:
                health = json.loads(response.read())
            self.assertEqual(health["status"], "ok")
            body = json.dumps({"events": self.EVENTS}).encode("utf-8")
            request = urllib.request.Request(
                base + "/pipeline", data=body, method="POST",
                headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(request, timeout=5) as response:
                payload = json.loads(response.read())
            self.assertIn("ord-runtime", payload["result"]["orders"])
            with urllib.request.urlopen(base + "/summary",
                                        timeout=5) as response:
                summary = json.loads(response.read())
            self.assertTrue(summary["daily_summary"])
            with urllib.request.urlopen(base + "/orders/ord-runtime",
                                        timeout=5) as response:
                order = json.loads(response.read())
            self.assertEqual(order["order"]["order_id"], "ord-runtime")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_cli_summary_and_usage(self):
        from app import __main__ as cli
        result = run_pipeline(self.EVENTS)
        summary = cli.summarize(result)
        self.assertEqual(summary["orders"], 1)
        self.assertEqual(cli.main([]), 2)


class ContainerTest(unittest.TestCase):
    def test_dockerfile_pinned_locked_and_clean(self):
        text = read("Dockerfile")
        self.assertIn("FROM python:3.12.7-slim-bookworm", text)
        self.assertIn("PYTHONDONTWRITEBYTECODE=1", text)
        self.assertIn("PYTHONUNBUFFERED=1", text)
        self.assertIn(
            "pip install --no-cache-dir -r requirements.lock", text)
        copy_lines = [line for line in text.splitlines()
                      if line.startswith("COPY ")]
        self.assertTrue(copy_lines)
        for line in copy_lines:
            for banned in ("tests", "solution", "checkpoints",
                           "milestones", "audit", "verification"):
                self.assertNotIn(banned, line)
        for expected in ("requirements.lock", "environment/app",
                         "environment/db/init", "environment/fixtures",
                         "instruction.md"):
            self.assertIn(expected, text)

    def test_requirements_lock_pins_real_drivers(self):
        lines = [line.strip() for line in
                 read("requirements.lock").splitlines() if line.strip()]
        self.assertIn("pg8000==1.31.2", lines)
        self.assertIn("redis==5.2.1", lines)
        for line in lines:
            self.assertIn("==", line)

    def test_compose_live_services_on_internal_network(self):
        text = read("docker-compose.yml")
        for expected in ("postgres:16.4-alpine", "redis:7.2.4-alpine",
                         "pg_isready", "redis-cli", "ping",
                         "/docker-entrypoint-initdb.d",
                         "service_healthy", "driver: bridge",
                         "internal: true", "PGHOST: db",
                         "REDIS_HOST: cache",
                         "API_BASE_URL: http://api:8080",
                         "REQUIRE_LIVE_INFRA", "/health"):
            self.assertIn(expected, text)
        self.assertNotIn("network_mode: none", text)
        self.assertNotIn("network_mode: \"none\"", text)
        api = text.split("  api:", 1)[1].split("  solve:", 1)[0]
        self.assertIn(
            "./environment/app:/workspace/environment/app:ro", api)
        solve = text.split("  solve:", 1)[1].split("  verify:", 1)[0]
        for banned in ("tests", "solution", "audit", "checkpoints"):
            self.assertNotIn(banned, solve)
        verify = text.split("  verify:", 1)[1]
        self.assertIn("db:", verify)
        self.assertIn("cache:", verify)
        self.assertIn("api:", verify)
        self.assertIn(
            'command: ["python3", "-B", "-m", "unittest", '
            '"discover", "-s", "tests", "-v"]', verify)
        self.assertNotIn("verify_all", verify)


class SchemaTest(unittest.TestCase):
    def test_single_init_schema_file(self):
        init_dir = os.path.join(ENV_DIR, "db", "init")
        sql_files = []
        for dirpath, _dirnames, filenames in os.walk(
                os.path.join(ENV_DIR, "db")):
            for name in filenames:
                if name.endswith(".sql"):
                    sql_files.append(os.path.relpath(
                        os.path.join(dirpath, name), ROOT))
        self.assertEqual(sql_files,
                         [os.path.join("environment", "db", "init",
                                       "01_schema.sql")])
        self.assertFalse(os.path.exists(
            os.path.join(ENV_DIR, "db", "migrations")))
        self.assertTrue(os.path.isdir(init_dir))

    def test_schema_tables_checks_and_indexes(self):
        sql = read(os.path.join("environment", "db", "init",
                                "01_schema.sql"))
        for table in ("order_state", "event_ledger", "daily_summary",
                      "quarantine_row", "late_event",
                      "partition_checksum"):
            self.assertIn("CREATE TABLE IF NOT EXISTS " + table, sql)
        self.assertIn("captured_cents <= total_cents", sql)
        self.assertIn("refunded_cents <= captured_cents", sql)
        self.assertIn("net_cents = captured_cents - refunded_cents", sql)
        self.assertIn("CREATE INDEX IF NOT EXISTS", sql)
        ddl = "\n".join(line for line in sql.splitlines()
                        if not line.strip().startswith("--"))
        for banned in ("FLOAT", "DOUBLE", "REAL"):
            self.assertNotIn(banned, ddl.upper())


class LicenseTest(unittest.TestCase):
    def test_spdx_inventory_covers_drivers(self):
        inventory = json.loads(read("spdx_inventory.json"))
        packages = {row["name"]: row for row in inventory["packages"]}
        self.assertEqual(packages["pg8000"]["versionInfo"], "1.31.2")
        self.assertEqual(packages["pg8000"]["licenseConcluded"],
                         "BSD-3-Clause")
        self.assertEqual(packages["redis"]["versionInfo"], "5.2.1")
        self.assertEqual(packages["redis"]["licenseConcluded"], "MIT")
        for name in ("scramp", "asn1crypto", "python-dateutil", "six"):
            self.assertIn(name, packages)
        for row in inventory["packages"]:
            for copyleft in ("GPL", "AGPL", "LGPL", "MPL", "SSPL", "RSAL"):
                self.assertNotIn(copyleft, row["licenseConcluded"])
        lock = read("requirements.lock")
        for name in ("pg8000", "redis", "scramp", "asn1crypto",
                     "python-dateutil", "six"):
            self.assertIn(name + "==", lock)
        provenance = read("LICENSE_AND_PROVENANCE.md")
        self.assertIn("pg8000", provenance)
        self.assertIn("redis", provenance)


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

    def _events(self, captured, refunded):
        events = [
            {"event_id": "e1", "type": "order_created",
             "order_id": "ord-replay",
             "occurred_at": "2026-01-05T09:00:00Z",
             "currency": "USD", "amount": captured},
            {"event_id": "e2", "type": "payment_captured",
             "order_id": "ord-replay",
             "occurred_at": "2026-01-05T10:00:00Z",
             "currency": "USD", "amount": captured},
        ]
        if refunded is not None:
            events.append(
                {"event_id": "e3", "type": "refund_issued",
                 "order_id": "ord-replay",
                 "occurred_at": "2026-01-05T11:00:00Z",
                 "currency": "USD", "amount": refunded})
        return run_pipeline(events)

    def test_replay_is_monotonic_and_net_is_captured_minus_refunded(self):
        newer = self._events("20.00", "5.00")
        older = self._events("10.00", "5.00")
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "replay.db")
            pg_sink.replay_into_sqlite(newer, path)
            pg_sink.replay_into_sqlite(older, path)
            connection = sqlite3.connect(path)
            try:
                captured = connection.execute(
                    "SELECT captured_cents FROM order_state "
                    "WHERE order_id = ?", ("ord-replay",)).fetchone()[0]
                row = connection.execute(
                    "SELECT captured_cents, refunded_cents, net_cents "
                    "FROM daily_summary").fetchone()
            finally:
                connection.close()
        self.assertEqual(captured, 2000)
        self.assertEqual(row[2], row[0] - row[1])

    def test_sqlite_replay_matches_result_shape(self):
        counts = pg_sink.replay_into_sqlite(self._result())
        self.assertEqual(counts["order_state"], 1)
        self.assertEqual(counts["daily_summary"], 1)
        self.assertEqual(counts["quarantine_row"], 0)
        self.assertEqual(counts["late_event"], 0)
        self.assertEqual(counts["partition_checksum"], 1)

    def test_sink_config_never_describes_a_credential(self):
        described = pg_sink.SinkConfig.from_env({}).describe()
        self.assertEqual(described["host"], "db")
        self.assertNotIn("password", described)


class CacheStoreTest(unittest.TestCase):
    def test_memory_fallback_roundtrip(self):
        result = run_pipeline(RuntimeSurfaceTest.EVENTS)
        cache = cache_store.ResultCache.from_env({})
        try:
            self.assertFalse(cache.live)
            self.assertTrue(cache.ping())
            info = cache.cache_result(result)
            self.assertTrue(info["summary_roundtrip"])
            self.assertEqual(cache.get_summary(),
                             result["daily_summary"])
            self.assertEqual(cache.order_ids(), ["ord-runtime"])
            self.assertGreater(cache.clear(), 0)
            self.assertIsNone(cache.get_summary())
        finally:
            cache.close()


class DocsTest(unittest.TestCase):
    def test_docs_describe_live_stack_consistently(self):
        instruction = read("instruction.md")
        for expected in ("pg8000", "redis", "ThreadingHTTPServer",
                         "postgres:16.4-alpine", "redis:7.2.4-alpine",
                         "requirements.lock", "/health", "/pipeline"):
            self.assertIn(expected, instruction)
        for banned in ("standard library only",
                       "No third party driver",
                       "environment/db/migrations"):
            self.assertNotIn(banned, instruction)
        for name in ("instruction.md", "README.md", "task.yaml"):
            text = read(name)
            for char in ("\u2014", "\u2013", "\u2022", "\u2192"):
                self.assertNotIn(char, text, name)
            self.assertNotIn("- **", text, name)
        self.assertIn("3.0.0", read("task.yaml"))


if __name__ == "__main__":
    unittest.main()
