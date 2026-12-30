"""Live integration checks against real Postgres, Redis and HTTP.

This suite runs when REQUIRE_LIVE_INFRA=1 or PGHOST is present,
which is how the compose verify service invokes it.  It talks
to the database through the native pg8000 driver, to the cache
through the native redis client, and to the HTTP service
through urllib.request over real TCP, then cross checks that
all three agree with the pipeline result.  Offline runs skip
it; a required live run with missing configuration fails.
"""
import hashlib
import json
import os
import sys
import unittest
import urllib.parse
import urllib.request

ROOT = os.path.join(os.path.dirname(__file__), "..")
ENV_DIR = os.path.join(ROOT, "environment")
sys.path.insert(0, ENV_DIR)

LIVE_REQUIRED = os.environ.get("REQUIRE_LIVE_INFRA") == "1"
LIVE_CONFIGURED = "PGHOST" in os.environ

ORDER_ID = "live-ord-'quoted"
DAY = "2027-03-04"
EVENTS = [
    {"event_id": "live-1", "type": "order_created",
     "order_id": ORDER_ID, "occurred_at": DAY + "T09:00:00Z",
     "currency": "USD", "amount": "100.00"},
    {"event_id": "live-2", "type": "inventory_reserved",
     "order_id": ORDER_ID, "occurred_at": DAY + "T09:05:00Z",
     "currency": "USD", "quantity": 3},
    {"event_id": "live-3", "type": "payment_captured",
     "order_id": ORDER_ID, "occurred_at": DAY + "T10:00:00Z",
     "currency": "USD", "amount": "60.00"},
    {"event_id": "live-4", "type": "payment_captured",
     "order_id": ORDER_ID, "occurred_at": DAY + "T10:05:00Z",
     "currency": "USD", "amount": "40.00"},
    {"event_id": "live-5", "type": "shipment_dispatched",
     "order_id": ORDER_ID, "occurred_at": DAY + "T11:00:00Z",
     "currency": "USD"},
    {"event_id": "live-6", "type": "refund_issued",
     "order_id": ORDER_ID, "occurred_at": DAY + "T12:00:00Z",
     "currency": "USD", "amount": "25.00"},
    {"event_id": "live-3", "type": "payment_captured",
     "order_id": ORDER_ID, "occurred_at": DAY + "T10:00:00Z",
     "currency": "USD", "amount": "999.99"},
    {"event_id": "live-invalid-1", "type": "payment_captured",
     "order_id": ORDER_ID, "occurred_at": DAY + "T13:00:00Z",
     "currency": "EUR", "amount": "9.99"},
]
EXPECTED_ORDER = {"status": "shipped", "total_cents": 10000,
                  "captured_cents": 10000, "refunded_cents": 2500,
                  "reserved_units": 3, "shipped": True}
EXPECTED_BUCKET = {"date": DAY, "orders": 1, "gross_cents": 10000,
                   "captured_cents": 10000, "refunded_cents": 2500,
                   "net_cents": 7500, "reserved_units": 3,
                   "shipments": 1}


def http_json(method, url, payload=None):
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, method=method,
                                     headers=headers)
    with urllib.request.urlopen(request, timeout=10) as response:
        return response.status, json.loads(response.read())


@unittest.skipUnless(LIVE_REQUIRED or LIVE_CONFIGURED,
                     "live infrastructure not configured")
class LiveIntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if LIVE_REQUIRED:
            for name in ("PGHOST", "REDIS_HOST", "API_BASE_URL"):
                if name not in os.environ:
                    raise AssertionError(
                        "REQUIRE_LIVE_INFRA=1 but %s is missing" % name)
        import pg8000.dbapi
        import redis
        cls.pg8000 = pg8000
        cls.redis_module = redis

    def pg_connection(self):
        return self.pg8000.dbapi.connect(
            host=os.environ["PGHOST"],
            port=int(os.environ.get("PGPORT", "5432")),
            database=os.environ.get("PGDATABASE", "commerce"),
            user=os.environ.get("PGUSER", "commerce"),
            password=os.environ.get("PGPASSWORD") or None,
            timeout=5)

    def redis_client(self):
        return self.redis_module.Redis(
            host=os.environ["REDIS_HOST"],
            port=int(os.environ.get("REDIS_PORT", "6379")),
            decode_responses=True,
            socket_connect_timeout=5, socket_timeout=5)

    def test_live_postgres_redis_http_end_to_end(self):
        from app import http_service, pipeline

        api_base = os.environ["API_BASE_URL"].rstrip("/")
        status, health = http_json("GET", api_base + "/health")
        self.assertEqual(status, 200)
        self.assertEqual(health["status"], "ok")
        self.assertTrue(health["postgres"])
        self.assertTrue(health["redis"])

        probe_events = [
            {"event_id": "live-api-1", "type": "order_created",
             "order_id": "live-api-ord",
             "occurred_at": "2027-03-05T09:00:00Z",
             "currency": "USD", "amount": "10.00"},
        ]
        status, payload = http_json(
            "POST", api_base + "/pipeline", {"events": probe_events})
        self.assertEqual(status, 200)
        self.assertIn("result", payload)
        self.assertIn("live-api-ord", payload["result"]["orders"])

        client = self.redis_client()
        try:
            self.assertTrue(client.ping())
            commands_before = client.info("stats")[
                "total_commands_processed"]
        finally:
            client.close()

        server = pipeline.make_http_server("127.0.0.1", 0,
                                           env=os.environ)
        thread = http_service.run_in_thread(server)
        base = "http://127.0.0.1:%d" % server.server_address[1]
        try:
            status, health = http_json("GET", base + "/health")
            self.assertEqual(status, 200)
            self.assertTrue(health["postgres"])
            self.assertTrue(health["redis"])
            result = None
            for _attempt in range(2):
                status, payload = http_json(
                    "POST", base + "/pipeline", {"events": EVENTS})
                self.assertEqual(status, 200)
                result = payload["result"]
                self.assertEqual(result["orders"][ORDER_ID],
                                 EXPECTED_ORDER)
                self.assertEqual(result["daily_summary"],
                                 [EXPECTED_BUCKET])
                self.assertEqual(result["duplicates"], 1)
                self.assertIn(
                    {"event_id": "live-invalid-1",
                     "reason": "unsupported_currency"},
                    result["quarantine"])
                self.assertIsNotNone(payload["persisted"])
                self.assertTrue(payload["cached"]["live"])
                self.assertTrue(payload["cached"]["summary_roundtrip"])
            status, summary = http_json("GET", base + "/summary")
            self.assertEqual(status, 200)
            self.assertIn(EXPECTED_BUCKET, summary["daily_summary"])
            quoted = urllib.parse.quote(ORDER_ID, safe="")
            status, order = http_json("GET", base + "/orders/" + quoted)
            self.assertEqual(status, 200)
            self.assertEqual(order["order"]["total_cents"], 10000)
            self.assertEqual(order["order"]["status"], "shipped")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

        connection = self.pg_connection()
        try:
            cursor = connection.cursor()
            try:
                cursor.execute("SELECT 1")
                self.assertEqual(cursor.fetchone()[0], 1)
                cursor.execute(
                    "SELECT status, total_cents, captured_cents, "
                    "refunded_cents, reserved_units, shipped "
                    "FROM order_state WHERE order_id = %s",
                    (ORDER_ID,))
                row = cursor.fetchone()
                self.assertIsNotNone(row)
                self.assertEqual(
                    tuple(row), ("shipped", 10000, 10000, 2500, 3, True))
                cursor.execute(
                    "SELECT COUNT(*) FROM order_state "
                    "WHERE order_id = %s", (ORDER_ID,))
                self.assertEqual(cursor.fetchone()[0], 1)
                cursor.execute(
                    "SELECT orders, gross_cents, captured_cents, "
                    "refunded_cents, net_cents, reserved_units, "
                    "shipments FROM daily_summary WHERE day = %s",
                    (DAY,))
                self.assertEqual(tuple(cursor.fetchone()),
                                 (1, 10000, 10000, 2500, 7500, 3, 1))
                canonical = json.dumps(
                    EXPECTED_BUCKET, sort_keys=True,
                    separators=(",", ":")).encode("utf-8")
                digest = hashlib.sha256(canonical).hexdigest()
                self.assertEqual(result["partition_checksums"][DAY],
                                 digest)
                cursor.execute(
                    "SELECT sha256 FROM partition_checksum "
                    "WHERE day = %s", (DAY,))
                self.assertEqual(cursor.fetchone()[0], digest)
                cursor.execute(
                    "SELECT reason FROM quarantine_row "
                    "WHERE event_id = %s", ("live-invalid-1",))
                self.assertEqual(cursor.fetchone()[0],
                                 "unsupported_currency")
                cursor.execute(
                    "SELECT column_name, data_type FROM "
                    "information_schema.columns WHERE "
                    "table_name = 'order_state'")
                columns = dict(cursor.fetchall())
                self.assertEqual(columns["total_cents"], "bigint")
                self.assertEqual(columns["shipped"], "boolean")
                cursor.execute(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = 'public'")
                tables = {row[0] for row in cursor.fetchall()}
                for table in ("order_state", "event_ledger",
                              "daily_summary", "quarantine_row",
                              "late_event", "partition_checksum"):
                    self.assertIn(table, tables)
            finally:
                cursor.close()
        finally:
            connection.close()

        client = self.redis_client()
        try:
            self.assertTrue(client.ping())
            summary_text = client.get("commerce:pipeline:daily_summary")
            self.assertIsNotNone(summary_text)
            self.assertEqual(json.loads(summary_text),
                             [EXPECTED_BUCKET])
            ttl = client.ttl("commerce:pipeline:daily_summary")
            self.assertGreater(ttl, 0)
            self.assertLessEqual(ttl, 3600)
            self.assertIn(ORDER_ID,
                          client.smembers("commerce:pipeline:order_ids"))
            self.assertGreater(
                client.ttl("commerce:pipeline:order_ids"), 0)
            self.assertTrue(client.setex("commerce:probe", 60, "x"))
            self.assertEqual(client.get("commerce:probe"), "x")
            self.assertEqual(client.delete("commerce:probe"), 1)
            commands_after = client.info("stats")[
                "total_commands_processed"]
            self.assertGreater(commands_after, commands_before)
        finally:
            client.close()


if __name__ == "__main__":
    unittest.main()
