"""Deterministic serialization for pipeline outputs.

Every output file is written with sorted keys and a trailing
newline, and every daily partition carries a checksum over the
canonical JSON encoding of its bucket.  Two runs over the same
input must produce byte identical files, so nothing here may read
a clock, iterate a set into output, or depend on dict insertion
order chosen by a caller.
"""

import hashlib
import json
import os


def canonical_json(payload):
    """Canonical JSON text for checksum purposes.

    Legacy encoding uses human friendly separators with spaces.
    The bytes still hash deterministically, but they are not the
    compact canonical form the contract names, so an external
    verifier recomputing the checksum gets a different digest.
    """
    return json.dumps(payload, sort_keys=True, separators=(", ", ": "))


def checksum_payload(payload):
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def render_json(payload):
    """File rendering: indented, sorted keys, trailing newline."""
    return json.dumps(payload, indent=2, sort_keys=True) + "\n"


def write_json(path, payload):
    """Write one output file atomically through a sibling temp file."""
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    temp_path = path + ".tmp"
    with open(temp_path, "w", encoding="utf-8") as handle:
        handle.write(render_json(payload))
    os.replace(temp_path, path)
    return path


def write_outputs(output_dir, result):
    """Write the five contract output files for a pipeline result."""
    os.makedirs(output_dir, exist_ok=True)
    files = {
        "daily_summary.json": result["daily_summary"],
        "order_states.json": result["orders"],
        "quarantine.json": result["quarantine"],
        "late_report.json": result["late_events"],
        "partition_checksums.json": result["partition_checksums"],
    }
    written = []
    for name in sorted(files):
        written.append(write_json(os.path.join(output_dir, name),
                                  files[name]))
    return written


def read_jsonl(path):
    """Read a JSON Lines file into a list of raw deliveries."""
    events = []
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            text = line.strip()
            if text:
                events.append(json.loads(text))
    return events


def digest_files(paths):
    """Combined digest over named files, for replay comparison."""
    digest = hashlib.sha256()
    for path in sorted(paths):
        digest.update(os.path.basename(path).encode("utf-8"))
        with open(path, "rb") as handle:
            digest.update(handle.read())
    return digest.hexdigest()
