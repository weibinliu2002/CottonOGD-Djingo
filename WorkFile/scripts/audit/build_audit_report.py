#!/usr/bin/env python3
"""汇总前三步结果，生成每个基因组一行的总表 + Markdown 报告。

输入（均在 WorkFile/data/audit/）
* genome_inventory.tsv       第一步：原始文件盘点
* genome_gff_consistency.tsv 第二步：GFF/基因组一致性
* species_source_files.tsv   第三步：最原始文件选择与链接计划
* function_inventory.tsv     function/ 注释清单

输出
* genome_audit_summary.tsv   每基因组一行
* README.md                  报告
"""
import csv
import os
from collections import Counter, defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))
AUD = os.path.join(ROOT, "WorkFile", "data", "audit")
OUT_TSV = os.path.join(AUD, "genome_audit_summary.tsv")
OUT_MD = os.path.join(AUD, "README.md")


def read(name, key):
    path = os.path.join(AUD, name)
    if not os.path.exists(path):
        return {}
    return {r[key]: r for r in csv.DictReader(open(path), delimiter="\t")}


def main():
    inv = read("genome_inventory.tsv", "genome_dir")
    cons = read("genome_gff_consistency.tsv", "genome_dir")
    plan = read("species_source_files.tsv", "id")

    # function/ 按 cottongen genome key 汇总
    fn = defaultdict(lambda: Counter())
    for r in csv.DictReader(open(os.path.join(AUD, "function_inventory.tsv")),
                            delimiter="\t"):
        k = r["cottongen_genome_key"]
        if k:
            fn[k][r["type"]] += 1

    species_root = os.path.join(ROOT, "WorkFile", "data", "species")
    rows = []
    for sid, r in sorted(inv.items()):
        c = cons.get(sid, {})
        p = plan.get(sid, {})
        key = r["cotton_genome_key"]
        f = fn.get(key, {})
        # 当前 genes.gff3 是否已指向计划中的原始 GFF
        action = p.get("action", "not_in_workflow")
        if p and action != "ok":
            cur = os.path.join(species_root, sid, "genes.gff3")
            want = os.path.join(ROOT, p["original_gff"]) if p.get(
                "original_gff") else ""
            if want and os.path.exists(cur) and \
                    os.path.realpath(cur) == os.path.realpath(want):
                action = "applied"
        rows.append({
            "genome_dir": sid,
            "cottongen_key": key,
            "genome_file": p.get("original_genome") or r["genome"] or
                           r["genome_via_symlink"],
            "gff_file": p.get("original_gff") or r["gff"],
            "cds": r["cds"],
            "protein": r["protein"],
            "mrna": r["mrna"],
            "consistency": c.get("status", ""),
            "gff_coverage": c.get("gff_coverage", ""),
            "n_fasta_seq": c.get("n_fasta_seq", ""),
            "n_gff_seq": c.get("n_gff_seq", ""),
            "GO": f.get("GO", 0),
            "IPR": f.get("IPR", 0),
            "KEGG_ortholog": f.get("KEGG-ortholog", 0),
            "KEGG_pathway": f.get("KEGG-pathway", 0),
            "blastp": sum(v for k, v in f.items() if k.startswith("blastp")),
            "plan_action": action,
        })

    cols = list(rows[0])
    with open(OUT_TSV, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, delimiter="\t")
        w.writeheader()
        w.writerows(rows)

    status = Counter(r["consistency"] for r in rows)
    actions = Counter(r["plan_action"] for r in rows)
    with_go = sum(1 for r in rows if r["GO"])
    with_ipr = sum(1 for r in rows if r["IPR"])
    with_kegg = sum(1 for r in rows if r["KEGG_ortholog"] or r["KEGG_pathway"])
    add_rows = list(csv.DictReader(
        open(os.path.join(AUD, "add_inventory.tsv")), delimiter="\t"))

    md = []
    md.append("# 基因组原始文件盘点与一致性核对\n")
    md.append(f"- 工作流物种目录：{len(plan)} 个；盘点目录：{len(inv)} 个"
              "（多出的 Ghirsutum_genome_HAU_v1.0 未启用）。")
    md.append(f"- 第二步一致性：ok {status.get('ok',0)}，"
              f"partial {status.get('partial',0)}，"
              f"bad {status.get('bad',0)}。")
    md.append(f"- 第三步链接计划：{dict(actions)}。")
    md.append(f"- `function/` 注释覆盖（按 cotton genome key）：GO {with_go}，"
              f"IPR {with_ipr}，KEGG {with_kegg}。\n")

    md.append("## 明细表\n")
    md.append("每个基因组一行：`genome_audit_summary.tsv`。"
              "原始文件与下载链接：`genome_inventory.tsv`、"
              "`genome_source_links.tsv`。\n")

    md.append("## 第二步：GFF 与基因组是否同一套组装\n")
    md.append("- `ok`：GFF 序列名与 FASTA 完全对应，坐标无越界。")
    md.append("- `partial`：染色体级别完全对应；GFF 额外包含未挂载 scaffold，"
              "或 FASTA 为染色体级而 GFF 含 scaffold。属正常情况。")
    md.append("- `bad`：序列名体系不同，无法自动对应，见下表。\n")
    md.append("| 物种 | 基因组 | GFF | 说明 |")
    md.append("|---|---|---|---|")
    for r in rows:
        if r["consistency"] == "bad":
            d = cons[r["genome_dir"]]["detail"]
            md.append(f"| {r['genome_dir']} | {r['genome_file']} | "
                      f"{r['gff_file']} | {d} |")
    md.append("")
    md.append("这三个是 CottonGen `CRI_G.*` 条目：GFF 用 `scaffold_N`，"
              "而官方 assembly 是 NCBI 的 `JAHRB*/JAHRH*` contig 名。"
              "二者来源同一项目但命名体系不同，需要按长度/顺序建立 seqid 映射，"
              "或改用与 GFF 配套的 CRI 染色体级组装。\n")

    md.append("## 第三步：最原始文件替换\n")
    md.append("工作流通过 `WorkFile/data/species/<id>/{genome.fasta,genes.gff3}` "
              "软链接取数。`genome.fasta` 已指向原始组装；`genes.gff3` 原先指向 "
              "`backend/data/Genome/gff/<id>.gff`（排序副本），现已全部改为各目录内"
              "最原始的 gene model GFF（258 个，0 个断链）。"
              "计划/执行记录：`species_source_files.tsv`；"
              "改动前目标：`species_source_files.before.tsv`。\n")
    md.append("回滚或重跑：\n")
    md.append("```bash\n"
              "python3 WorkFile/scripts/audit/apply_source_links.py --dry-run\n"
              "python3 WorkFile/scripts/audit/apply_source_links.py\n"
              "```\n")

    md.append("## add/ 计划新增基因组\n")
    md.append("| genome_id | 文件数 | 缺失 |")
    md.append("|---|---|---|")
    for r in add_rows:
        md.append(f"| {r['genome_id']} | {r['n_files']} | "
                  f"{r['missing'] or '-'} |")
    md.append("")
    md.append("缺失文件的下载候选：`add_missing_downloads.tsv`"
              "（`dir_verified=no` 需先确认目录名）。\n")

    # 其它新增批次：28Cotton + Yuc/XLZ61
    nb_path = os.path.join(AUD, "new_batches_inventory.tsv")
    if os.path.exists(nb_path):
        nb = list(csv.DictReader(open(nb_path), delimiter="\t"))
        md.append("### 其它新增批次（仅组装，无注释）\n")
        md.append(f"- 28Cotton（COT1–COT28）：{sum(1 for r in nb if r['batch']=='28Cotton')} 个，"
                  "GWH accession，仅有 genome fasta + md5。")
        md.append(f"- Yuc、XLZ61：{sum(1 for r in nb if r['batch']=='yuc_xlz61')} 个，"
                  "仅有 `*.rmsca.fa`。")
        md.append("- 合计新增 39 个：`add_inventory_all.tsv`"
                  "（9 Phytozome + 28 COT + 2 Yuc/XLZ61）。")
        md.append("- 这些批次都没有 GFF/GO/KEGG，导入注释前需先补注释或自行预测。\n")

    md.append("## 注释导入规划\n")
    md.append("见 `annotation_import_plan.md`。\n")

    with open(OUT_MD, "w") as fh:
        fh.write("\n".join(md))
    print("[report]", OUT_TSV)
    print("[report]", OUT_MD)


if __name__ == "__main__":
    main()
