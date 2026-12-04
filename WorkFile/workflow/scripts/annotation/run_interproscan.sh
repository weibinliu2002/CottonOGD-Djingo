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

# Sanitise the protein FASTA. Translation of CDS with internal stop codons
# leaves '.' (and possibly '*'/'-') in the sequences, which InterProScan's
# VALIDATE_FASTA rejects (allowed: 20 AAs + B, Z, X, J, U, O). Replace them
# with 'X' (unknown residue). The cleaned file lives in the outdir so all
# other consumers (orthofinder, blast, ...) can reuse the same sanitised
# input instead of each redoing the substitution.
SANITISED="${PREFIX}.sanitized.fasta"
if [ ! -s "$SANITISED" ]; then
    tr '.*-' 'XXX' < "$PROTEINS" > "$SANITISED.tmp"
    mv -f "$SANITISED.tmp" "$SANITISED"
fi

# nextflow's `params { outdir: Path }` block resolves the (relative) --outdir
# at parse time and aborts when the directory does not exist yet.
mkdir -p results

nextflow run "$MAIN_NF" \
    -profile docker \
    --datadir "$DATADIR" \
    --input "$SANITISED" \
    --formats xml,gff3,tsv,jsonl \
    --no-matches-api \
    --outdir results \
    --outprefix "$PREFIX" \
    --skip-interpro-version-check \
    -resume \
    --maxWorkers 20 \
    --cpus "$THREADS" \
    --goterms --pathways

# Normalise the output location: results/<prefix>.tsv -> <outdir>/<prefix>.tsv
if [ -f "results/${PREFIX}.tsv" ]; then
    mv -f "results/${PREFIX}.tsv" "${PREFIX}.tsv"
elif [ -f "results/${PREFIX}.results/${PREFIX}.tsv" ]; then
    mv -f "results/${PREFIX}.results/${PREFIX}.tsv" "${PREFIX}.tsv"
fi

if [ ! -f "${PREFIX}.tsv" ]; then
    echo "[WARN] InterProScan produced no TSV (no hits); creating empty file" >&2
    : > "${PREFIX}.tsv"
fi

# The GFF3 output is kept for the JBrowse InterProScan track.
if [ -f "results/${PREFIX}.gff3" ]; then
    mv -f "results/${PREFIX}.gff3" "${PREFIX}.gff3"
elif [ -f "results/${PREFIX}.results/${PREFIX}.gff3" ]; then
    mv -f "results/${PREFIX}.results/${PREFIX}.gff3" "${PREFIX}.gff3"
fi

# 无命中时 InterProScan 不产出 GFF3，补一个空文件，保证下游轨道规则可运行。
if [ ! -f "${PREFIX}.gff3" ]; then
    printf '##gff-version 3\n' > "${PREFIX}.gff3"
fi

echo "[OK] InterProScan finished"
