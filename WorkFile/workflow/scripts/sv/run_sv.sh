#!/usr/bin/env bash
# Usage: run_sv.sh <ref.fa> <query.fa> <outdir> <mm2plus> <syri> \
#                  <threads> <syri_nc> <mm2plus_opts> <exclude_pattern> [--keep-paf]
set -euo pipefail

ref=$1; qry=$2; out=$3; mm2plus=$4; syri=$5
threads=$6; nc=$7; opts=$8; exclude=$9; keep=${10:-}

mkdir -p "$out"

# 染色体级 FASTA：单遍 awk 剔除 scaffold/contig 与细胞器，header 只留 ID。
# 保留在 out/ 供 mm2plus/SyRI 使用，job 结束后删除。
extract() {
    awk -v pat="$exclude" '
        /^>/ {
            keep = (tolower($0) !~ pat)
            if (keep) {
                id = $0
                sub(/^>/, "", id)
                sub(/[ \t\r].*$/, "", id)
                print ">" id
            }
            next
        }
        keep { print }
    ' "$1"
}

extract "$ref" > "$out/ref.chrom.fa"
extract "$qry" > "$out/query.chrom.fa"

"$mm2plus" -t "$threads" $opts "$out/ref.chrom.fa" "$out/query.chrom.fa" > "$out/alignment.paf"
"$syri" -c "$out/alignment.paf" -r "$out/ref.chrom.fa" -q "$out/query.chrom.fa" \
    -F P --cigar --nc "$nc" --dir "$out"

if [[ "$keep" == "--keep-paf" ]]; then
    gzip -f "$out/alignment.paf"
else
    rm -f "$out/alignment.paf"
fi

rm -f "$out/ref.chrom.fa" "$out/query.chrom.fa"
