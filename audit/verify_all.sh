#!/bin/sh
# Offline verification entrypoint. Works from a clean checkout and
# inside the pinned container image; standard library only.
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$ROOT"
exec python3 audit/verify_all.py
