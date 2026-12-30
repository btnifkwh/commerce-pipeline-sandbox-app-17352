"""HTTP service exposing the commerce pipeline over TCP.

The server is a real ThreadingHTTPServer listening on a TCP
port.  It owns no business rules of its own: the pipeline entry
point and the persistence, cache and health callbacks are
injected by app.pipeline when the server is built, and each
request calls back through those injected functions.  That
keeps the HTTP surface identical no matter which pipeline
implementation sits behind it.

Endpoints:
  GET  /health        dependency health as JSON
  GET  /summary       latest daily summary rows
  GET  /orders/<id>   one order state row
  POST /pipeline      reduce an event list and return the result
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlparse

MAX_BODY_BYTES = 16 * 1024 * 1024


class CommerceHTTPServer(ThreadingHTTPServer):
    """Threading HTTP server carrying the injected callbacks."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, handler_class, run_pipeline_fn,
                 persist_fn=None, cache_fn=None, health_fn=None,
                 fetch_order_fn=None, fetch_summary_fn=None):
        super().__init__(address, handler_class)
        self.run_pipeline_fn = run_pipeline_fn
        self.persist_fn = persist_fn
        self.cache_fn = cache_fn
        self.health_fn = health_fn
        self.fetch_order_fn = fetch_order_fn
        self.fetch_summary_fn = fetch_summary_fn
        self.last_result = None
        self.lock = threading.Lock()

    def remember(self, result):
        with self.lock:
            self.last_result = result

    def remembered(self):
        with self.lock:
            return self.last_result


class PipelineRequestHandler(BaseHTTPRequestHandler):
    """JSON request handler for the pipeline endpoints."""

    server_version = "CommercePipeline/3.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):
        pass

    def _send_json(self, status, payload):
        body = json.dumps(payload, sort_keys=True).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_BODY_BYTES:
            raise ValueError("request body size is not acceptable")
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def do_GET(self):
        path = urlparse(self.path).path
        try:
            if path == "/health":
                self._handle_health()
            elif path == "/summary":
                self._handle_summary()
            elif path.startswith("/orders/"):
                self._handle_order(unquote(path[len("/orders/"):]))
            else:
                self._send_json(404, {"error": "unknown path"})
        except Exception as exc:
            self._send_json(500, {"error": str(exc)})

    def do_POST(self):
        path = urlparse(self.path).path
        try:
            if path == "/pipeline":
                self._handle_pipeline()
            else:
                self._send_json(404, {"error": "unknown path"})
        except ValueError as exc:
            self._send_json(400, {"error": str(exc)})
        except Exception as exc:
            self._send_json(500, {"error": str(exc)})

    def _handle_health(self):
        if self.server.health_fn is not None:
            report = self.server.health_fn()
        else:
            report = {"status": "ok", "postgres": None, "redis": None}
        status = 200 if report.get("status") == "ok" else 503
        self._send_json(status, report)

    def _handle_summary(self):
        rows = None
        if self.server.fetch_summary_fn is not None:
            rows = self.server.fetch_summary_fn()
        if rows is None:
            last = self.server.remembered()
            rows = last["daily_summary"] if last else []
        self._send_json(200, {"daily_summary": rows})

    def _handle_order(self, order_id):
        row = None
        if self.server.fetch_order_fn is not None:
            row = self.server.fetch_order_fn(order_id)
        if row is None:
            last = self.server.remembered()
            if last and order_id in last["orders"]:
                row = dict(last["orders"][order_id])
                row["order_id"] = order_id
        if row is None:
            self._send_json(404, {"error": "unknown order"})
            return
        self._send_json(200, {"order": row})

    def _handle_pipeline(self):
        payload = self._read_json_body()
        if isinstance(payload, dict):
            events = payload.get("events")
        else:
            events = payload
        if not isinstance(events, list):
            raise ValueError("body must carry an events list")
        result = self.server.run_pipeline_fn(events)
        self.server.remember(result)
        persisted = None
        if self.server.persist_fn is not None:
            persisted = self.server.persist_fn(result)
        cached = None
        if self.server.cache_fn is not None:
            cached = self.server.cache_fn(result)
        self._send_json(200, {"result": result,
                              "persisted": persisted,
                              "cached": cached})


def make_server(host, port, run_pipeline_fn, persist_fn=None,
                cache_fn=None, health_fn=None, fetch_order_fn=None,
                fetch_summary_fn=None):
    """Build a server bound to host and port, ready to serve."""
    return CommerceHTTPServer(
        (host, int(port)), PipelineRequestHandler, run_pipeline_fn,
        persist_fn=persist_fn, cache_fn=cache_fn, health_fn=health_fn,
        fetch_order_fn=fetch_order_fn,
        fetch_summary_fn=fetch_summary_fn)


def serve_forever(server):
    """Serve until interrupted, always closing the listening socket."""
    try:
        server.serve_forever()
    finally:
        server.server_close()


def run_in_thread(server):
    """Start serving on a daemon thread and return that thread."""
    thread = threading.Thread(target=server.serve_forever,
                              name="commerce-http", daemon=True)
    thread.start()
    return thread
