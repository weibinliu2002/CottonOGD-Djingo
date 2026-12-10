#!/usr/bin/env python
"""
导入 SyRI 成对结构变异到 CottonOGD 的 syri 单表。

数据来源：WorkFile/results/sv/<ref>_vs_<query>/syri.out（12 列，1-based）
路由规则（设计稿 §1.2 / §4.1）：
  - SR 结构重排  : SYN INV TRANS INVTR DUP INVDP
  - SEQ 序列注释 : HDR TDM CPG CPL
  - 短变异 SNP/INS/DEL（col4/col5 为具体碱基）与对齐注释（SYNAL/INVAL/.../NOTAL）
    不入库（短变异走文件层 C 域，对齐注释无变异语义）

SR 与 SEQ 同表，按 son_type 区分；查询维度即 (ref_genome_id, query_genome_id)。

幂等：DELETE 该 (ref_id, query_id) 的旧行后重导。重跑不影响其他组合。

用法：
  python scripts/import/import_syri.py --syri-out <path> --ref-id 67 \
      --query-id 84 [--ref-name TM-1 --query-name Jin668] [--dry-run]
"""
import argparse
import os
import sys
import django

# 与 manage.py 同目录的 settings
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "mysite.settings")
django.setup()

from CottonOGD.models import Syri  # noqa: E402

SR_TYPES = {"SYN", "INV", "TRANS", "INVTR", "DUP", "INVDP"}
SEQ_TYPES = {"HDR", "TDM", "CPG", "CPL"}


def load_syri_out(path, ref_genome_id, query_genome_id):
    """解析 syri.out，返回可入库的行列表与跳过行数。"""
    rows = []
    skipped = 0
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for ln, line in enumerate(fh, 1):
            if not line.strip():
                continue
            cols = line.rstrip("\n").split("\t")
            if len(cols) < 12:
                skipped += 1
                continue
            (ref_chr, r_s, r_e, ref_seq, alt_seq, qry_chr, q_s, q_e,
             event_id, parent, son_type, copygain) = cols[:12]
            if son_type not in (SR_TYPES | SEQ_TYPES):
                skipped += 1
                continue
            try:
                r_start, r_end = int(r_s), int(r_e)
                q_start, q_end = int(q_s), int(q_e)
            except ValueError:
                skipped += 1
                continue
            rows.append(dict(
                ref_genome_id=ref_genome_id,
                query_genome_id=query_genome_id,
                ref_genome_chr=ref_chr,
                ref_start=r_start,
                ref_end=r_end,
                ref_seq=ref_seq if ref_seq != "-" else None,
                alt_seq=alt_seq if alt_seq != "-" else None,
                query_genome_chr=qry_chr,
                query_start=q_start,
                query_end=q_end,
                event_id=event_id if event_id != "-" else None,
                parent_event=parent if parent != "-" else None,
                son_type=son_type,
                copygain=copygain if copygain not in ("-", "") else None,
                sv_length=r_end - r_start + 1,
            ))
    return rows, skipped


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--syri-out", required=True)
    ap.add_argument("--ref-id", type=int, required=True)
    ap.add_argument("--query-id", type=int, required=True)
    ap.add_argument("--ref-name", default="")
    ap.add_argument("--query-name", default="")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    if not os.path.exists(args.syri_out):
        print(f"ERROR: syri.out not found: {args.syri_out}", file=sys.stderr)
        sys.exit(1)

    rows, skipped = load_syri_out(args.syri_out, args.ref_id, args.query_id)
    n_sr = sum(1 for r in rows if r["son_type"] in SR_TYPES)
    n_seq = len(rows) - n_sr
    print(f"[syri] rows={len(rows)} (SR={n_sr} SEQ={n_seq}) skipped={skipped}")

    if args.dry_run:
        print("[syri] dry-run: skipping DB write")
        return

    # 幂等：删该 (ref, query) 组合的旧行
    deleted = Syri.objects.filter(ref_genome_id=args.ref_id,
                                  query_genome_id=args.query_id).delete()[0]
    print(f"[syri] deleted old rows={deleted}")

    Syri.objects.bulk_create([Syri(**r) for r in rows], batch_size=2000)
    print(f"[syri] imported {len(rows)} rows "
          f"({args.ref_id}x{args.query_id}) OK")


if __name__ == "__main__":
    main()
