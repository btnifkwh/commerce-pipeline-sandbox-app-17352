#!/bin/sh
# Apply the reference solution to the task workspace.
# Runs from the repository root, or from any directory: paths are
# resolved relative to this script. No network, no extra tooling.
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$ROOT"
python3 solution/apply_patch.py solution/reference.patch "$ROOT"
echo "solve: reference patch applied"
