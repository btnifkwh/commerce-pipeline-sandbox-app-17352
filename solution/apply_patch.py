#!/usr/bin/env python3
"""Minimal unified diff applier, standard library only.

Usage: python3 solution/apply_patch.py <patch> [root]
Applies each file section of the patch under root (default: the
repository root, two levels above this script is not assumed; the
current directory is used when root is omitted). Context and deleted
lines must match exactly or the applier exits 1 without writing.
"""
import os
import re
import sys


def parse_patch(text):
    files = []
    current = None
    hunk = None
    for line in text.splitlines():
        if line.startswith("diff --git ") or line.startswith("--- "):
            # File header for the next section.  Without this the
            # --- line would be read as a deletion in the previous
            # file hunk, which only multi file patches expose.
            hunk = None
            continue
        if line.startswith("+++ "):
            path = line[4:].strip().split("\t")[0]
            if path.startswith("b/"):
                path = path[2:]
            current = {"path": path, "hunks": []}
            files.append(current)
            hunk = None
        elif line.startswith("@@ ") and current is not None:
            match = re.match(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", line)
            if not match:
                raise ValueError("bad hunk header: %s" % line)
            hunk = {"old_start": int(match.group(1)), "lines": []}
            current["hunks"].append(hunk)
        elif hunk is not None and line[:1] in (" ", "+", "-", "\\"):
            hunk["lines"].append(line)
    return files


def apply_to_text(original, hunks):
    source = original.splitlines()
    output = []
    cursor = 0
    for hunk in hunks:
        start = hunk["old_start"] - 1 if hunk["old_start"] > 0 else 0
        if start < cursor:
            raise ValueError("overlapping hunks")
        output.extend(source[cursor:start])
        cursor = start
        for line in hunk["lines"]:
            tag, body = line[:1], line[1:]
            if tag == " ":
                if cursor >= len(source) or source[cursor] != body:
                    raise ValueError("context mismatch at line %d" % (cursor + 1))
                output.append(body)
                cursor += 1
            elif tag == "-":
                if cursor >= len(source) or source[cursor] != body:
                    raise ValueError("deletion mismatch at line %d" % (cursor + 1))
                cursor += 1
            elif tag == "+":
                output.append(body)
    output.extend(source[cursor:])
    return "\n".join(output) + "\n"


def main(argv):
    if len(argv) < 2:
        print("usage: apply_patch.py <patch> [root]", file=sys.stderr)
        return 2
    patch_path = argv[1]
    root = argv[2] if len(argv) > 2 else "."
    with open(patch_path, encoding="utf-8") as fh:
        files = parse_patch(fh.read())
    if not files:
        print("no file sections in patch", file=sys.stderr)
        return 1
    staged = []
    for entry in files:
        target = os.path.join(root, entry["path"])
        with open(target, encoding="utf-8") as fh:
            original = fh.read()
        staged.append((target, apply_to_text(original, entry["hunks"])))
    for target, content in staged:
        with open(target, "w", encoding="utf-8") as fh:
            fh.write(content)
        print("patched %s" % target)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
