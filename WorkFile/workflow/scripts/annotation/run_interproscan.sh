#!/usr/bin/env bash
# InterProScan 6 run via the nf-core-style nextflow pipeline
# (/data/wbliu/soft/interproscan6/main.nf). Per-genome, like ITAK.
#
# usage: run_interproscan.sh <proteins.fa> <outdir> <prefix> <threads> [datadir]
# Produces <outdir>/<prefix>.tsv and <outdir>/<prefix>.gff3 (the GFF3 is kept
# for the JBrowse InterProScan track), matching the old InterProScan 5
# `-b <outdir>/<prefix>` layout consumed by parse_interproscan.py.
set -euo pipefail

PROTEINS="$1"
OUTDIR="$2"
PREFIX="$3"
THREADS="$4"
DATADIR="${5:-/data/wbliu/soft/interproscan6/data}"
MAIN_NF="${MAIN_NF:-/data/wbliu/soft/interproscan6/main.nf}"

mkdir -p "$OUTDIR"
cd "$OUTDIR"

# nextflow's `params { outdir: Path }` block resolves the (relative) --outdir
# at parse time and aborts when the directory does not exist yet.

nextflow run "$MAIN_NF" \
    -profile docker \
    --datadir "$DATADIR" \
    --input "$PROTEINS" \
    --formats xml,gff3,tsv \
    --no-matches-api \
    --outdir $OUTDIR \
    --outprefix "$PREFIX" \
    --skip-interpro-version-check \
    -resume \
    --maxWorkers 20 \
    --cpus "$THREADS" \
    --goterms --pathways



if [ ! -f "${PREFIX}.tsv" ]; then
    echo "[WARN] InterProScan produced no TSV (no hits); creating empty file" >&2
    : > "${PREFIX}.tsv"
fi

# 无命中时 InterProScan 不产出 GFF3，补一个空文件，保证下游轨道规则可运行。
if [ ! -f "${PREFIX}.gff3" ]; then
    printf '##gff-version 3\n' > "${PREFIX}.gff3"
fi
rm -rf work
echo "[OK] InterProScan finished"
