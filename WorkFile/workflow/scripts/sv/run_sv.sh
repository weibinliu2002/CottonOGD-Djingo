#!/usr/bin/env bash
# Usage: run_sv.sh <ref.fa> <query.fa> <outdir> <mm2plus> <syri> \
#                  <threads> <syri_nc> <mm2plus_opts> <ref_ploidy> <qry_ploidy> \
#                  <python> <chromosome_map.py> [--keep-paf]
#
# 白名单提染色体：awk 单遍扫 FASTA header（seqid/描述/长度）→ chromosome_map.py
# 认染色体。INSDC accession（CM…/NC_…）的染色体号只在描述里（如
# ">CM025180.1 … chromosome 1, …"），所以描述必须一并带给白名单。
# 恰好 13（二倍体）/26（四倍体）条染色体才继续，否则退出码 3 跳过本 pair
# ——两边各恰好一整套染色体，数目必然相等，SyRI 的前置条件就满足了。
# seqid 保留原名不改：SyRI 在数目相等时按相似度自动配对（mapids.txt），
# JBrowse/导入直接用原始 seqid。
# ref.chrom.fa/query.chrom.fa 退出时清理（trap），失败也不留几 GB 垃圾。
set -euo pipefail

ref=$1; qry=$2; out=$3; mm2plus=$4; syri=$5
threads=$6; nc=$7; opts=$8; ref_pl=$9; qry_pl=${10}
py=${11}; cmap=${12}; keep=${13:-}

mkdir -p "$out"

trap 'rm -f "$out/ref.chrom.fa" "$out/query.chrom.fa"' EXIT

# 单遍扫 FASTA：seqid<TAB>描述<TAB>长度（长度供白名单撞车时保留最长——
# 真染色体总比它的 scaffold 长）。
scan() {
    awk '
        /^>/ {
            if (id != "") print id "\t" desc "\t" len
            id = $1; sub(/^>/, "", id)
            desc = $0; sub(/^[^ \t]+[ \t]*/, "", desc)
            len = 0
            next
        }
        { len += length($0) }
        END { if (id != "") print id "\t" desc "\t" len }
    ' "$1"
}

# 白名单：染色体数目不对（认不全）→ 退出码 3，本 pair 不跑
whitelist() {  # $1=fasta $2=ploidy $3=ids 输出
    local name
    name=$(basename "$1" .fa)
    scan "$1" | "$py" "$cmap" --ploidy "$2" > "$3" || {
        echo "[SKIP] $name 染色体认不全（ploidy=$2），跳过本 pair"
        exit 3
    }
}

# 按白名单里的原始 seqid 抽染色体序列（header 只留 seqid）
extract() {  # $1=fasta $2=ids $3=输出
    awk -v ids="$2" '
        BEGIN { while ((getline line < ids) > 0) { split(line, a, "\t"); keep[a[2]] = 1 } }
        /^>/ {
            id = $1; sub(/^>/, "", id)
            cur = (id in keep)
            if (cur) print ">" id
            next
        }
        cur { print }
    ' "$1" > "$3"
}

whitelist "$ref" "$ref_pl" "$out/ref.ids.tsv"
whitelist "$qry" "$qry_pl" "$out/query.ids.tsv"

extract "$ref" "$out/ref.ids.tsv" "$out/ref.chrom.fa"
extract "$qry" "$out/query.ids.tsv" "$out/query.chrom.fa"

"$mm2plus" -t "$threads" $opts "$out/ref.chrom.fa" "$out/query.chrom.fa" > "$out/alignment.paf"
"$syri" -c "$out/alignment.paf" -r "$out/ref.chrom.fa" -q "$out/query.chrom.fa" \
    -F P --cigar --nc "$nc" --dir "$out"

# SyRI 对个别染色体失败时 sys.exit() 不带参数——退出码是 0 但 syri.out
# 没生成，必须自己检查，否则 snakemake 会报"missing output"而不是真实原因。
if [[ ! -s "$out/syri.out" ]]; then
    echo "[FAIL] syri.out 未生成，详见 $out/syri.log（常见原因：某条染色体在两个"
    echo "       组装里整体反向，SyRI 拒绝处理，需要 revcomp 或跳过该 pair）"
    exit 4
fi

if [[ "$keep" == "--keep-paf" ]]; then
    gzip -f "$out/alignment.paf"
else
    rm -f "$out/alignment.paf"
fi
