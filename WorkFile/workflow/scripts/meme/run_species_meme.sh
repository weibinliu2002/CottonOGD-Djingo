#!/usr/bin/env bash
set -euo pipefail

SPECIES="$1"; RESULTS="$2"; OUT="$3"; PYTHON="$4"; PREPARE="$5"; RUN_MEME="$6"
MEME_BIN="$7"; MAST_BIN="$8"; DATA_DIR="$9"; MIN_SEQ="${10}"; TIMEOUT="${11}"; GROUP_MIN="${12}"
BASE_DIR="${13}"; SAMPLES="${14}"; CATEGORIES="${15}"

SPECIES_OUT="$OUT/$SPECIES/meme"
GROUPS="$SPECIES_OUT/groups"
mkdir -p "$SPECIES_OUT"
"$PYTHON" "$PREPARE" --base-dir "$BASE_DIR" --samples "$SAMPLES" \
  --species "$SPECIES" --results-genome "$RESULTS" --out "$SPECIES_OUT" \
  --itak-legacy-dir "" --itak-min-sequences "$GROUP_MIN" \
  --itak-categories "$CATEGORIES" --itak-family --itak-subfamily

manifest="$SPECIES_OUT/groups.tsv"
[ -s "$manifest" ] || { : > "$SPECIES_OUT/meme.done"; exit 0; }
# Extract group_id and fasta columns to temp file to avoid subshell issues
groups_list=$(mktemp)
awk -F'\t' 'NR>1 && $10!="" {print $1"\t"$10}' "$manifest" > "$groups_list"
failed=0
while IFS=$'\t' read -r group_id fasta; do
  [ -n "$fasta" ] || continue
  group_out="$SPECIES_OUT/results/$group_id"
  if ! "$PYTHON" "$RUN_MEME" --fasta "$SPECIES_OUT/$fasta" --outdir "$group_out" \
    --group-id "$group_id" --meme "$MEME_BIN" --mast "$MAST_BIN" \
    --meme-data-dir "$DATA_DIR" --min-sequences "$MIN_SEQ" \
    --timeout "$TIMEOUT"; then
    failed=$((failed + 1))
  fi
done < "$groups_list"
rm -f "$groups_list"
echo "[meme] completed with $failed failed group(s)"
printf 'done\n' > "$SPECIES_OUT/meme.done"
