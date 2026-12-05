#!/usr/bin/env bash
# Usage: run_sv.sh <ref.fa> <query.fa> <outdir> <mm2plus> <syri> \
#                  <threads> <syri_nc> <mm2plus_opts> [--keep-paf]
set -euo pipefail

ref=$1; qry=$2; out=$3; mm2plus=$4; syri=$5
threads=$6; nc=$7; opts=$8; keep=${9:-}

mkdir -p "$out"
"$mm2plus" -t "$threads" $opts "$ref" "$qry" > "$out/alignment.paf"
"$syri" -c "$out/alignment.paf" -r "$ref" -q "$qry" -F P --nc "$nc" --dir "$out"

if [[ "$keep" == "--keep-paf" ]]; then
    gzip -f "$out/alignment.paf"
else
    rm -f "$out/alignment.paf"
fi
