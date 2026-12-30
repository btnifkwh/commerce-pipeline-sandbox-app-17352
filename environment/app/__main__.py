"""Command line entrypoint for the commerce pipeline.

Usage: python3 -m app INPUT_JSONL OUTPUT_DIR

Reads one JSON Lines export, reduces it through the same public
process_file path the tests exercise, and prints a one line JSON
summary of counts and cent totals.  Exit code is zero when the
reduction completes; quarantined and late rows are reported in
the summary and in the output files, not treated as a crash.
"""

import json
import sys

from .pipeline import process_file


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
    if len(argv) != 2:
        print("usage: python3 -m app INPUT_JSONL OUTPUT_DIR",
              file=sys.stderr)
        return 2
    result = process_file(argv[0], argv[1])
    print(json.dumps(summarize(result), sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
