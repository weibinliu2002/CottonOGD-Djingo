#!/usr/bin/env python3
"""Aggregate per-group MEME metrics into a batch summary.

Reads every ``<results>/out/*/metrics.json`` produced by run_meme.py and writes
``members.tsv`` + ``summary.json``.  Groups that failed are reported, never
silently dropped, so a batch can be checked without opening raw MEME output.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

HEADER = [
    "group_id", "status", "sequences", "residues", "motif_count",
    "min_width", "max_width", "best_e_value", "sites_total", "mast_status",
    "mast_hits", "elapsed_seconds", "error",
]


def main() -> int:
    ap = argparse.ArgumentParser(description="Summarise MEME batch results")
    ap.add_argument("--results", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    results = os.path.abspath(args.results)
    out = os.path.abspath(args.out)
    os.makedirs(os.path.dirname(out), exist_ok=True)

    rows = []
    for name in sorted(os.listdir(results)):
        metrics_path = os.path.join(results, name, "metrics.json")
        if not os.path.isfile(metrics_path):
            continue
        try:
            with open(metrics_path, "r", encoding="utf-8") as fh:
                m = json.load(fh)
        except (OSError, json.JSONDecodeError) as exc:
            rows.append({
                "group_id": name, "status": "unreadable",
                "error": f"cannot read metrics.json: {exc}",
            })
            continue
        meme = m.get("meme", {}) or {}
        motifs = meme.get("motifs", []) or []
        widths = [int(x.get("width", 0)) for x in motifs
                  if x.get("width") is not None]
        evals = [x.get("e_value") for x in motifs
                 if x.get("e_value") is not None]
        mast = m.get("mast", {}) or {}
        rows.append({
            "group_id": m.get("group_id") or name,
            "status": m.get("status", ""),
            "sequences": m.get("sequences", 0),
            "residues": m.get("residues", 0),
            "motif_count": meme.get("motif_count", len(motifs)),
            "min_width": min(widths) if widths else 0,
            "max_width": max(widths) if widths else 0,
            "best_e_value": min(evals) if evals else None,
            "sites_total": meme.get("sites_total", 0),
            "mast_status": mast.get("status", "") or "not_run",
            "mast_hits": mast.get("hits_total", 0),
            "elapsed_seconds": m.get("elapsed_seconds", 0),
            "error": m.get("error") or "",
        })

    tsv = os.path.join(out, "members.tsv")
    with open(tsv + ".tmp", "w", encoding="utf-8") as fh:
        fh.write("\t".join(HEADER) + "\n")
        for row in rows:
            fh.write("\t".join(
                "" if row.get(k) is None else str(row.get(k, ""))
                for k in HEADER) + "\n")
    os.replace(tsv + ".tmp", tsv)

    counts: dict[str, int] = {}
    for row in rows:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    summary = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "results_dir": results,
        "groups": len(rows),
        "status_counts": counts,
        "checks": {
            "meme_xml_present": sum(
                1 for name in os.listdir(results)
                if os.path.isfile(os.path.join(results, name, "raw", "meme.xml"))),
            "mast_xml_present": sum(
                1 for name in os.listdir(results)
                if os.path.isfile(os.path.join(results, name, "mast", "mast.xml"))),
            "with_motifs": sum(1 for r in rows if (r.get("motif_count") or 0) > 0),
            "failed": counts.get("failed", 0),
            "no_motifs": counts.get("no_motifs", 0),
            "skipped": counts.get("skipped", 0),
        },
        "members": rows,
    }
    path = os.path.join(out, "summary.json")
    with open(path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(summary, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(path + ".tmp", path)
    print(f"[meme] summary: {len(rows)} groups {counts} -> {out}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())