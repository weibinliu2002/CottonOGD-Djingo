#!/usr/bin/env bash
# iTAK 转录因子 / 激酶鉴定。
# 用法: run_itak.sh <proteins> <outdir> <prefix> <threads> <python> <itak> [skip_itak]
#   skip_itak=1 时跳过 iTAK 计算，仅用已有分类表切分序列（legacy 复用路径）。
# 产出: tf_classification.txt / shiu_classification.txt /
#       tf_sequence.fasta / tr_sequence.fasta / kinase_sequence.fasta
# 说明: iTAK 不保证产出 tf_tr_kinase_with_uniprot.txt（合并表），因此不要求该文件。
set -euo pipefail

PROTEINS="$1"
OUTDIR="$2"
PREFIX="$3"
THREADS="$4"
PYTHON_BIN="${5:-python3}"
ITAK="${6:-iTAK.py}"
SKIP_ITAK="${7:-0}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SPLIT="$SCRIPT_DIR/split_itak_sequences.py"

mkdir -p "$OUTDIR"

if [ "$SKIP_ITAK" != "1" ]; then
    STAGE="$OUTDIR/${PREFIX}.pro.fa"
    ln -sfn "$PROTEINS" "$STAGE"

    RAW="$OUTDIR/raw"
    rm -rf "$RAW"
    mkdir -p "$RAW"
    "$PYTHON_BIN" "$ITAK" "$STAGE" -o "$RAW" -p "$THREADS"

    copied=0
    for name in tf_classification.txt shiu_classification.txt; do
        src="$(find "$RAW" -type f -name "$name" -print -quit)"
        if [ -z "$src" ]; then
            echo "[ERROR] iTAK 未产出 $name" >&2
            exit 3
        fi
        # 分类表与 raw/ 下的是同一份文件，用软链代替复制（相对路径）。
        ln -sfn "$(realpath --relative-to="$OUTDIR" "$src")" "$OUTDIR/$name"
        copied=$((copied + 1))
    done
    # 合并表可有可无：iTAK 未必产出，产出则顺手软链。
    combined="$(find "$RAW" -type f -name tf_tr_kinase_with_uniprot.txt -print -quit)"
    if [ -n "$combined" ]; then
        ln -sfn "$(realpath --relative-to="$OUTDIR" "$combined")" \
            "$OUTDIR/tf_tr_kinase_with_uniprot.txt"
    fi
    echo "[OK] iTAK finished ($copied files)"
fi

# 从分类表切出 MEME 需要的 TF / TR / 激酶 FASTA。
"$PYTHON_BIN" "$SPLIT" --proteins "$PROTEINS" \
    --tf-classification "$OUTDIR/tf_classification.txt" \
    --shiu-classification "$OUTDIR/shiu_classification.txt" \
    --outdir "$OUTDIR"
