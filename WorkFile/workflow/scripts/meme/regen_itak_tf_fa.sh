#!/usr/bin/env bash
# Regenerate iTAK tf.fa per species (iTAK's own output naming) from the
# workflow protein FASTA, using seqkit. The original files were removed; the
# classification tables (tf_classification.txt) were kept.
#
# Output: <iTAK_result>/<species>.pro/tf.fa  (plain gene_id headers, same as
# the surviving sample G.hirsutumAD1_TM-1_HAU_v1.1.pro/tf.fa)
#
# Protein source priority (matches prepare_meme_groups coverage):
#   1. results/genome/<sp>/sequences/pro.fa          (all transcripts)
#   2. results/genome/<sp>/longest/pro_longest.fasta  (fallback)
set -uo pipefail

LEGACY=/data/wbliu/data/CottonOGD/iTAK/iTAK_result
RG=/data/web/CottonOGD/OGD/WorkFile/results/genome
SEQKIT=/home/web/bin/seqkit
WORK=$(mktemp -d /tmp/meme_tf_fa.XXXXXX)
trap 'rm -rf "$WORK"' EXIT

ok=0; partial=0; no_input=0; no_ids=0
declare -a partial_list missing_list

for d in "$LEGACY"/*.pro; do
    sp=$(basename "$d" .pro)
    cls="$d/tf_classification.txt"
    [ -s "$cls" ] || { no_ids=$((no_ids+1)); continue; }

    prot="$RG/$sp/sequences/pro.fa"
    [ -s "$prot" ] || prot="$RG/$sp/longest/pro_longest.fasta"
    if [ ! -s "$prot" ]; then
        no_input=$((no_input+1)); missing_list+=("$sp (no protein fasta)")
        continue
    fi

    cut -f1 "$cls" | sed '/^$/d' | awk '!seen[$0]++' > "$WORK/ids.txt"
    n_ids=$(wc -l < "$WORK/ids.txt" | tr -d '[:space:]')
    out="$d/tf.fa"
    tmp_out="$WORK/tf.fa.tmp"

    "$SEQKIT" grep -f "$WORK/ids.txt" "$prot" \
        -o "$tmp_out" >/dev/null 2>"$WORK/seqkit.err"
    n_got=$( (grep -c '^>' "$tmp_out" 2>/dev/null || true) | tr -d '[:space:]' )
    n_got=${n_got:-0}

    if [ "$n_got" -eq 0 ]; then
        no_input=$((no_input+1)); missing_list+=("$sp (0/$n_ids extracted)")
        rm -f "$tmp_out"
        continue
    fi
    if ! mv "$tmp_out" "$out"; then
        no_input=$((no_input+1)); missing_list+=("$sp (mv failed, $n_got/$n_ids)")
        rm -f "$tmp_out"
        continue
    fi
    if [ "$n_got" -eq "$n_ids" ]; then
        ok=$((ok+1))
    else
        partial=$((partial+1))
        partial_list+=("$sp ($n_got/$n_ids)")
    fi
done

echo "tf.fa regenerated: full=$ok partial=$partial no_extract=$no_input no_classification=$no_ids"
if [ ${#partial_list[@]} -gt 0 ]; then
    echo "--- partial (extracted/expected):"
    printf '  %s\n' "${partial_list[@]}"
fi
if [ ${#missing_list[@]} -gt 0 ]; then
    echo "--- not generated:"
    printf '  %s\n' "${missing_list[@]}"
fi
