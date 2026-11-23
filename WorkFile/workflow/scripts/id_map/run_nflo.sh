#!/usr/bin/env bash
# Run nf-LO to generate a Chain file for one source->target pair.
#
# Usage:
#   run_nflo.sh <nflo_dir> <source.fa> <target.fa> <work_dir> <out_chain> <out_net> <out_log>
#
# nf-LO sampled outputs are copied into `work_dir`. On success this script
# copies `chainnet/liftover.chain` to `out_chain` and `chainnet/netfile.net`
# to `out_net`. An empty/missing chain causes failure.
#
# Environment variables:
#   NEXTFLOW_BIN    - path to nextflow launcher (default: nextflow)
#   NFLO_ALIGNER    - aligner to use (default: gsalign)
#   NFLO_DISTANCE   - alignment distance preset (default: near)
#   NFLO_MAX_CPUS   - max CPUs per nf-LO task (default: 16)
#   NFLO_MAX_MEM    - max memory per nf-LO task (default: 64.GB)
#   NFLO_MAX_FORKS  - max concurrent nextflow tasks (default: 16). Caps
#                     simultaneous alignment jobs to avoid memory exhaustion.
#   NFLO_CHAIN_NAME - chain file name (default: liftover)
#   NFLO_CWD        - CWD for nextflow (must contain work/conda/ with cached envs)
set -euo pipefail

NFLO_DIR="$1"
SOURCE="$2"
TARGET="$3"
WORK_DIR="$4"
OUT_CHAIN="$5"
OUT_NET="$6"
OUT_LOG="$7"

# Snakemake passes paths relative to the WorkFile root. This script later cd's
# into the nextflow launch dir, so everything must be absolute before that.
abspath() {
    case "$1" in
        /*) printf '%s\n' "$1" ;;
        *)  printf '%s\n' "$PWD/$1" ;;
    esac
}
NFLO_DIR=$(abspath "$NFLO_DIR")
SOURCE=$(abspath "$SOURCE")
TARGET=$(abspath "$TARGET")
WORK_DIR=$(abspath "$WORK_DIR")
OUT_CHAIN=$(abspath "$OUT_CHAIN")
OUT_NET=$(abspath "$OUT_NET")
OUT_LOG=$(abspath "$OUT_LOG")

# Parameters are selected per genome pair by the Snakemake rule.
DISTANCE="${NFLO_DISTANCE:-near}"
ALIGNER="${NFLO_ALIGNER:-gsalign}"
MAX_CPUS="${NFLO_MAX_CPUS:-16}"
MAX_MEM="${NFLO_MAX_MEM:-64.GB}"
MAX_FORKS="${NFLO_MAX_FORKS:-16}"
CHAIN_NAME="${NFLO_CHAIN_NAME:-liftover}"

MKDIR=$(command -v mkdir)
CP=$(command -v cp)
NEXTFLOW="${NEXTFLOW_BIN:-nextflow}"

# nf-LO always writes into its own OUTPUTS dir; we give it an outdir under work_dir
RUN_OUTDIR="$WORK_DIR/nflo_out"

# Conda env cache lives under the project root (WorkFile/work/conda); it must
# not be rebuilt per pair.
NFLO_CWD=$(abspath "${NFLO_CWD:-$PWD}")
NXF_CONDA_CACHE="$NFLO_CWD/work/conda"

# Every pair runs nextflow from its own launch dir. Sharing one launch dir made
# concurrent runs collide on .nextflow/cache/<session>/db/LOCK ("Unable to
# acquire lock on session"). The task cache (-w) stays shared so tasks already
# computed for another pair are still reused.
NXF_LAUNCH_DIR="$WORK_DIR/nxf"
NXF_WORK_DIR="${NFLO_WORK_DIR:-$NFLO_CWD/work}"

mkdir -p "$WORK_DIR" "$NXF_LAUNCH_DIR"
# Point conda at the shared env cache; without this the profile would resolve
# work/conda relative to the new launch dir and re-create every environment.
if [ ! -f "$NXF_LAUNCH_DIR/nextflow.config" ]; then
    printf 'conda.cacheDir = "%s"\n' "$NXF_CONDA_CACHE" > "$NXF_LAUNCH_DIR/nextflow.config"
fi
# Do NOT wipe RUN_OUTDIR: a resumed run needs the already-published singlechains
# and the nextflow work cache. A clean rerun can set NFLO_FRESH=1.
if [ "${NFLO_FRESH:-0}" = "1" ]; then
    rm -rf "$RUN_OUTDIR"
fi

{
    echo "=== nf-LO run ==="
    echo "cmd: nextflow run $NFLO_DIR/main.nf -profile conda \\"
    echo "      --source $SOURCE --target $TARGET \\"
    echo "      --aligner $ALIGNER --distance $DISTANCE \\"
    echo "      --chain_name $CHAIN_NAME --outdir $RUN_OUTDIR \\"
    echo "      --max_cpus $MAX_CPUS --max_memory $MAX_MEM"
    echo "source : $(realpath "$SOURCE")"
    echo "target : $(realpath "$TARGET")"
    echo "start  : $(date -Is)"
} >> "$OUT_LOG"

# -resume lets an interrupted run continue from the nextflow task cache
# (work/ + .nextflow/cache) instead of redoing finished LASTZ chunks.
# -w keeps the content-addressed task cache shared across pairs; -c points
# conda at the shared env cache (see above).
# The offline flags must be exported: `VAR=x cd dir && cmd` would apply the
# assignment to `cd` only, and the launcher's update check (curl to
# nextflow.io, no timeout) would then hang at start-up.
export NXF_OFFLINE=true
export NXF_DISABLE_CHECK_LATEST=true
cd "$NXF_LAUNCH_DIR" || exit 1
"$NEXTFLOW" run "$NFLO_DIR/main.nf" \
    -resume \
    -w "$NXF_WORK_DIR" \
    -c "$NXF_LAUNCH_DIR/nextflow.config" \
    -profile conda \
    --source "$SOURCE" \
    --target "$TARGET" \
    --aligner "$ALIGNER" \
    --distance "$DISTANCE" \
    --chain_name "$CHAIN_NAME" \
    --outdir "$RUN_OUTDIR" \
    --max_cpus "$MAX_CPUS" \
    --max_memory "$MAX_MEM" \
    -process.maxForks "$MAX_FORKS" \
    >> "$OUT_LOG" 2>&1

echo "end    : $(date -Is)" >> "$OUT_LOG"

# Locate chain/net outputs
CHAIN_SRC="$RUN_OUTDIR/chainnet/${CHAIN_NAME}.chain"
CHAIN_NET="$RUN_OUTDIR/chainnet/netfile.net"

if [ ! -s "$CHAIN_SRC" ]; then
    echo "ERROR: expected chain file not found: $CHAIN_SRC" >> "$OUT_LOG"
    exit 1
fi
if [ ! -s "$CHAIN_NET" ]; then
    echo "ERROR: expected net file not found: $CHAIN_NET" >> "$OUT_LOG"
    exit 1
fi

"$CP" "$CHAIN_SRC" "$OUT_CHAIN"
"$CP" "$CHAIN_NET" "$OUT_NET"

# Symlink whole run outdir for traceability
if [ ! -d "$WORK_DIR/nflo_outputs" ]; then
    ln -s "$RUN_OUTDIR" "$WORK_DIR/nflo_outputs"
fi

echo "Chain OK: $(wc -l < "$OUT_CHAIN") blocks -> $OUT_CHAIN"