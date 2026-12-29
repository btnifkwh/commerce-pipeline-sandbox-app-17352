#!/usr/bin/env python3
"""Replay milestone checkpoints against the DAG and trace.

Checks the graph is acyclic, hour boxes sum to the estimate, every
checkpoint metrics file matches its trace rows, and each checkpoint
snapshot hash matches the files it lists. Writes
audit/milestones_report.json deterministically.
"""
import hashlib
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_json(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return json.load(fh)


def main():
    dag = load_json("milestones/DAG.json")
    milestones = dag["milestones"]
    ids = [row["id"] for row in milestones]
    problems = []

    # Acyclicity via Kahn topological sort.
    indegree = {mid: 0 for mid in ids}
    outgoing = {mid: [] for mid in ids}
    for src, dst in dag["edges"]:
        outgoing[src].append(dst)
        indegree[dst] += 1
    queue = [mid for mid in ids if indegree[mid] == 0]
    visited = 0
    while queue:
        node = queue.pop()
        visited += 1
        for nxt in outgoing[node]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                queue.append(nxt)
    if visited != len(ids):
        problems.append("dag has a cycle")

    total = sum(row["hours"][1] - row["hours"][0] for row in milestones)
    if total != dag["total_hours"]:
        problems.append("hour boxes sum to %d, expected %d" % (total, dag["total_hours"]))
    for row in milestones:
        for dep in row["depends_on"]:
            if ids.index(dep) >= ids.index(row["id"]):
                problems.append("%s depends on later milestone %s" % (row["id"], dep))

    trace = []
    with open(os.path.join(ROOT, "milestones", "trace.jsonl"), encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                trace.append(json.loads(line))
    for row in trace:
        for field in ("timestamp", "wait_ms", "input_tokens", "output_tokens",
                      "milestone_id"):
            if field not in row:
                problems.append("trace row missing %s" % field)

    checkpoint_rows = []
    for row in milestones:
        metrics = load_json(os.path.join(row["checkpoint"], "metrics.json"))
        trace_rows = [t for t in trace if t["milestone_id"] == row["id"]]
        if metrics["milestone_id"] != row["id"]:
            problems.append("%s metrics id mismatch" % row["id"])
        if metrics["trace_rows"] != len(trace_rows):
            problems.append("%s trace row count mismatch" % row["id"])
        if metrics["wait_ms_total"] != sum(t["wait_ms"] for t in trace_rows):
            problems.append("%s wait_ms total mismatch" % row["id"])
        snapshot_path = os.path.join(ROOT, row["checkpoint"], "snapshot.md")
        with open(snapshot_path, "rb") as fh:
            digest = hashlib.sha256(fh.read()).hexdigest()
        if metrics["snapshot_sha256"] != digest:
            problems.append("%s snapshot hash mismatch" % row["id"])
        checkpoint_rows.append({
            "milestone_id": row["id"],
            "checkpoint": row["checkpoint"],
            "trace_rows": len(trace_rows),
            "snapshot_sha256": digest,
            "status": metrics["status"],
        })

    report = {
        "milestones": ids,
        "edges": dag["edges"],
        "total_hours": total,
        "acyclic": visited == len(ids),
        "checkpoints": checkpoint_rows,
        "problems": problems,
        "status": "PASS" if not problems else "FAIL",
    }
    out = os.path.join(ROOT, "audit", "milestones_report.json")
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2, sort_keys=True)
        fh.write("\n")
    print("milestones: %s (%d checkpoints replayed)" % (
        report["status"], len(checkpoint_rows)))
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
