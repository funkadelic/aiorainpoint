#!/usr/bin/env bash
# Pre-commit Vale hook: fail on any alert, since vale itself exits 0 on warnings and suggestions.
set -uo pipefail

# The Slop package is synced, not committed.
[[ -d .vale/Slop ]] || vale sync >/dev/null || exit 1

out=$(vale --output=line "$@") || { printf '%s\n' "$out"; exit 1; }
[[ -z "$out" ]] || { printf '%s\n' "$out"; exit 1; }
