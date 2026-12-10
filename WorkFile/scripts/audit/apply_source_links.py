#!/usr/bin/env python3
"""第三步（执行）：把 data/species/<id> 的 genome.fasta / genes.gff3
软链接改指向最原始的实体文件。

用法
----
    python3 WorkFile/scripts/audit/apply_source_links.py --dry-run
    python3 WorkFile/scripts/audit/apply_source_links.py

会先把改动前的目标写入 species_source_files.before.tsv，便于回滚。
"""
import argparse
import csv
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))
AUD = os.path.join(ROOT, "WorkFile", "data", "audit")
PLAN = os.path.join(AUD, "species_source_files.tsv")
SPECIES_ROOT = os.path.join(ROOT, "WorkFile", "data", "species")
BACKUP = os.path.join(AUD, "species_source_files.before.tsv")


def rel(target, link_dir):
    return os.path.relpath(target, link_dir)


def repoint(link, target, dry):
    if not os.path.exists(target):
        print(f"  ! target missing: {target}")
        return False
    d = os.path.dirname(link)
    new = rel(target, d)
    old = os.readlink(link) if os.path.islink(link) else None
    if old == new:
        return False
    print(f"  {os.path.relpath(link, ROOT)}: {old} -> {new}")
    if not dry:
        tmp = link + ".tmp"
        if os.path.lexists(tmp):
            os.unlink(tmp)
        os.symlink(new, tmp)
        os.replace(tmp, link)
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    rows = list(csv.DictReader(open(PLAN), delimiter="\t"))
    if not args.dry_run and not os.path.exists(BACKUP):
        with open(BACKUP, "w", newline="") as fh:
            w = csv.writer(fh, delimiter="\t")
            w.writerow(["id", "genome_link", "genome_target",
                        "gff_link", "gff_target"])
            for r in rows:
                sid = r["id"]
                gl = os.path.join(SPECIES_ROOT, sid, "genome.fasta")
                fl = os.path.join(SPECIES_ROOT, sid, "genes.gff3")
                w.writerow([
                    sid, os.path.relpath(gl, ROOT),
                    os.readlink(gl) if os.path.islink(gl) else "",
                    os.path.relpath(fl, ROOT),
                    os.readlink(fl) if os.path.islink(fl) else "",
                ])

    changed = 0
    for r in rows:
        sid = r["id"]
        sdir = os.path.join(SPECIES_ROOT, sid)
        acts = r["action"].split(";")
        if r["action"] == "ok":
            continue
        print(sid)
        if "genome_update" in acts:
            tgt = os.path.join(ROOT, r["original_genome"])
            changed += repoint(os.path.join(sdir, "genome.fasta"), tgt,
                               args.dry_run)
        if "gff_update" in acts:
            tgt = os.path.join(ROOT, r["original_gff"])
            changed += repoint(os.path.join(sdir, "genes.gff3"), tgt,
                               args.dry_run)
    print(f"[apply] {'would change' if args.dry_run else 'changed'} "
          f"{changed} links")


if __name__ == "__main__":
    main()
