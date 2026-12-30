#!/usr/bin/env python3
"""Isolated model trial record.

Copies only instruction.md, Dockerfile and environment/ into a
throwaway directory (tests, solution and checkpoints are absent),
matching the solver image contents, runs the untouched
starting workspace against the fixture as the trial attempt, then scores
that attempt by copying the behavior suite in afterwards. The log is
deterministic: commands, exit codes and counts, no wall clock.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Child test runs must not leave bytecode that a same size mutant
# edit could be mistaken for.
os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")


def main():
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        trial = os.path.join(tmp, "trial")
        os.makedirs(trial)
        shutil.copy(os.path.join(ROOT, "instruction.md"), trial)
        shutil.copy(os.path.join(ROOT, "Dockerfile"), trial)
        shutil.copytree(os.path.join(ROOT, "environment"),
                        os.path.join(trial, "environment"))
        rows.append({"step": "isolate",
                     "mounted": ["instruction.md", "Dockerfile",
                                 "environment"],
                     "unmounted": ["tests", "solution", "milestones",
                                   "audit"],
                     "network": "none"})
        attempt = subprocess.run(
            [sys.executable, "-c",
             "import sys; sys.path.insert(0, 'environment');"
             "from app.pipeline import process_file;"
             "r = process_file('environment/fixtures/events.jsonl', 'out');"
             "print(len(r['daily_summary']), r['duplicates'],"
             " len(r['quarantine']), len(r['late_events']))"],
            cwd=trial, capture_output=True, text=True)
        rows.append({"step": "attempt_run", "exit_code": attempt.returncode,
                     "stdout": attempt.stdout.strip()})
        shutil.copytree(os.path.join(ROOT, "tests"), os.path.join(trial, "tests"))
        score = subprocess.run(
            [sys.executable, "-m", "unittest", "tests.test_outputs"],
            cwd=trial, capture_output=True, text=True)
        tail = [line for line in score.stderr.splitlines() if line.strip()]
        rows.append({"step": "score_after_attempt", "exit_code": score.returncode,
                     "result": tail[-1] if tail else "",
                     "ran": [line.split(" in ")[0] for line in tail
                             if line.startswith("Ran ")]})
    out = os.path.join(ROOT, "audit", "model_trial_log.jsonl")
    with open(out, "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    print("model trial recorded: attempt exit %d, score exit %d" % (
        rows[1]["exit_code"], rows[2]["exit_code"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
