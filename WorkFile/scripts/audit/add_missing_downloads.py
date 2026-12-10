#!/usr/bin/env python3
"""为 add/ 下缺失的 Phytozome 文件生成下载清单。

规则
----
* 优先沿用 add/link 里同基因组已给出的 URL 目录；
* 没有现成 URL 的基因组，按文件名前缀推断 bundle 目录，标注 verify；
* 缺失的 fa 取 v1.0（与已有注释 v1.1/v2.1 配套的基因组组装）。

输出 add_missing_downloads.tsv，并打印 wget 命令。
"""
import csv
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))
ADD = os.path.join(ROOT, "backend", "data", "genome", "add")
INV = os.path.join(ROOT, "WorkFile", "data", "audit", "add_inventory.tsv")
OUT = os.path.join(ROOT, "WorkFile", "data", "audit",
                   "add_missing_downloads.tsv")
BASE = "https://portal.nersc.gov/cfs/plant/phytozome_bundle"

# link 文件里出现过的目录
DIR_HINT = {
    "Garboreumvar_Shixiya_1_1061": "GarboreumvarShixiya-1",
    "Ghirsutumvar_U1HAP1_798": "GhirsutumvarU1HAP1",
    "Ghirsutumvar_U1HAP2_799": "GhirsutumvarU1HAP2",
}
# 其余按前缀推断（需人工确认）
DIR_GUESS = {
    "GhirsutumCSX8308_570": "GhirsutumCSX8308",
    "GhirsutumUA48_569": "GhirsutumUA48",
    "GhirsutumUGA230_568": "GhirsutumUGA230",
    "Ghirsutum_458": "Ghirsutum_458",
    "Ghirsutum_527": "Ghirsutum_527",
    "Ghirsutum_578": "Ghirsutum_578",
}

KIND_SUFFIX = {
    "fa": "fa.gz",
    "gene_exons.gff3": "gene_exons.gff3.gz",
    "cds.fa": "cds.fa.gz",
    "protein.fa": "protein.fa.gz",
    "transcript.fa": "transcript.fa.gz",
    "P14.annotation_info.txt": "P14.annotation_info.txt.gz",
    "readme.txt": "readme.txt",
}


def main():
    rows = list(csv.DictReader(open(INV), delimiter="\t"))
    out = []
    for r in rows:
        gid = r["genome_id"]
        missing = [m for m in r["missing"].split(";") if m]
        if not missing:
            continue
        # 版本：fa 用 v1.0，其余沿用已有文件版本
        vers = [v for v in r["versions"].split(";") if v]
        ann_ver = next((v for v in vers if v != "v1.0"), vers[0] if vers else "")
        d = DIR_HINT.get(gid) or DIR_GUESS.get(gid, gid)
        verified = gid in DIR_HINT
        for kind in missing:
            ver = "v1.0" if kind == "fa" else ann_ver
            fname = f"{gid}_{ver}.{KIND_SUFFIX[kind]}"
            url = f"{BASE}/{d}/{fname}"
            out.append({"genome_id": gid, "missing_kind": kind,
                        "candidate_file": fname, "url": url,
                        "dir_verified": "yes" if verified else "no"})
    cols = ["genome_id", "missing_kind", "candidate_file", "url",
            "dir_verified"]
    with open(OUT, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, delimiter="\t")
        w.writeheader()
        w.writerows(out)
    print(f"[add] {len(out)} missing files -> {OUT}")
    print("\n# wget 清单（dir_verified=no 的请先确认目录/文件名）")
    for r in out:
        print(f"# {r['genome_id']} {r['missing_kind']} "
              f"(dir_verified={r['dir_verified']})")
        print(f"wget -c -P {os.path.relpath(ADD, ROOT)} '{r['url']}'")


if __name__ == "__main__":
    main()
