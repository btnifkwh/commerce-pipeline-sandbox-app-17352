"""Command line entrypoint for the commerce pipeline.

Usage:
  python3 -m app INPUT_JSONL OUTPUT_DIR
  python3 -m app serve

The file form reads one JSON Lines export, reduces it through
the same public process_file path the library exposes, writes
the contract outputs, persists and caches the result when
PGHOST or REDIS_HOST is configured, and prints a one line JSON
summary of counts and cent totals.  The serve form starts the
HTTP service on API_HOST and API_PORT, defaulting to all
interfaces on port 8080.
"""

import json
import os
import sys

from .pipeline import cache_result, persist_result, process_file
from .pipeline import serve_http


def summarize(result):
    return {
        "days": len(result["daily_summary"]),
        "orders": len(result["orders"]),
        "gross_cents": sum(row["gross_cents"]
                           for row in result["daily_summary"]),
        "captured_cents": sum(row["captured_cents"]
                              for row in result["daily_summary"]),
        "refunded_cents": sum(row["refunded_cents"]
                              for row in result["daily_summary"]),
        "net_cents": sum(row["net_cents"]
                         for row in result["daily_summary"]),
        "duplicates": result["duplicates"],
        "quarantine": len(result["quarantine"]),
        "late_events": len(result["late_events"]),
    }


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv == ["serve"]:
        host = os.environ.get("API_HOST", "0.0.0.0")
        port = int(os.environ.get("API_PORT", "8080"))
        serve_http(host=host, port=port)
        return 0
    if len(argv) != 2:
        print("usage: python3 -m app INPUT_JSONL OUTPUT_DIR",
              file=sys.stderr)
        print("       python3 -m app serve", file=sys.stderr)
        return 2
    result = process_file(argv[0], argv[1])
    if "PGHOST" in os.environ:
        persist_result(result)
    if "REDIS_HOST" in os.environ:
        cache_result(result)
    print(json.dumps(summarize(result), sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
