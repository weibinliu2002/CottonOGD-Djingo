#!/usr/bin/env bash
# Run only per-genome TF/TR/Kinase trees with the iTAK tree runner.
# Works directly on the workflow's own iTAK outputs; no external iTAK result
# directory is copied or scanned.
#
# Env:
#   THREADS   threads per MAFFT/IQ-TREE task   (default 8)
#   JOBS      concurrent family tasks          (default 4)
#   SENTINEL  file written on success          (optional)
#   EXTRA_ARGS forwarded to itak_tree.py       (e.g. --genome X.pro --force)
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
WORKFLOW_DIR="$(cd "$SCRIPT_DIR/../../.." && pwd)"
RESULTS_GENOME="$WORKFLOW_DIR/results/genome"
PYTHON_BIN="${PYTHON_BIN:-python3}"
THREADS="${THREADS:-8}"
JOBS="${JOBS:-4}"

if [ "$(ls -A "$RESULTS_GENOME" 2>/dev/null)" = "" ]; then
    echo "[ERROR] no species results under $RESULTS_GENOME" >&2
    exit 1
fi

"$PYTHON_BIN" "$SCRIPT_DIR/itak_tree.py" \
    --config "$SCRIPT_DIR/itak_tree_config.json" \
    --genome-trees \
    --threads "$THREADS" \
    --jobs "$JOBS" \
    "$@"

if [ -n "${SENTINEL:-}" ]; then
    mkdir -p "$(dirname "$SENTINEL")"
    date -u +%FT%TZ > "$SENTINEL"
fi
