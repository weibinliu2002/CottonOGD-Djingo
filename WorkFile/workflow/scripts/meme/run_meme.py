#!/usr/bin/env python3
"""Run MEME (and MAST) for one sequence group and write machine-readable metrics.

The raw MEME/MAST outputs are kept under ``<outdir>/raw`` and ``<outdir>/mast``.
Only ``metrics.json`` and the ``meme.done`` sentinel are consumed downstream.

MEME 5.5.9 in this environment was compiled with a different installation
prefix, so ``MEME_DATA_DIR`` must point at the suite's ``etc`` directory (the
prior libraries live there).  The HTML helper is unavailable with the bundled
Perl, which makes MEME exit non-zero *after* it has written a valid
``meme.xml``; a non-zero exit is therefore accepted when the XML parses.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

STATUS_OK = "ok"
STATUS_NO_MOTIFS = "no_motifs"
STATUS_SKIPPED = "skipped"
STATUS_FAILED = "failed"

SITE_DETAIL_LIMIT = 100


def log(msg: str) -> None:
    print(msg, flush=True)


def count_fasta(path: str) -> tuple[int, int]:
    count = residues = 0
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if line.startswith(">"):
                count += 1
            elif line.strip() and not line.startswith(";"):
                residues += len(line.strip())
    return count, residues


def _floats(element, key, default=None):
    value = element.get(key)
    if value in (None, ""):
        return default
    try:
        return float(value)
    except ValueError:
        return default


def parse_meme_xml(path: str) -> dict:
    root = ET.parse(path).getroot()
    sequences = {}
    for seq in root.findall("sequences/sequence"):
        sequences[seq.get("id", "")] = {
            "name": seq.get("name", ""),
            "length": int(seq.get("length", 0) or 0),
        }
    training = root.find("training_set")
    motifs = []
    sites_total = 0
    for motif in root.findall("motifs/motif"):
        sites = []
        for site in motif.findall("contributing_sites/contributing_site"):
            seq_meta = sequences.get(site.get("sequence_id", ""), {})
            letters = "".join(
                letter.get("letter_id", "")
                for letter in site.findall("site/letter_ref")
            )
            sites.append({
                "sequence_id": site.get("sequence_id", ""),
                "sequence_name": seq_meta.get("name", ""),
                "position": int(site.get("position", 0) or 0),
                "strand": site.get("strand", ""),
                "pvalue": _floats(site, "pvalue"),
                "site": letters,
                "left_flank": (site.findtext("left_flank") or "").strip(),
                "right_flank": (site.findtext("right_flank") or "").strip(),
            })
        sites_total += len(sites)
        motifs.append({
            "id": motif.get("id", ""),
            "alt": motif.get("alt", ""),
            "consensus": motif.get("name", ""),
            "width": int(motif.get("width", 0) or 0),
            "sites": int(motif.get("sites", len(sites)) or len(sites)),
            "ic": _floats(motif, "ic"),
            "re": _floats(motif, "re"),
            "llr": _floats(motif, "llr"),
            "p_value": _floats(motif, "p_value"),
            "e_value": _floats(motif, "e_value"),
            "sites_detail": sites[:SITE_DETAIL_LIMIT],
            "sites_detail_truncated": max(0, len(sites) - SITE_DETAIL_LIMIT),
        })
    return {
        "version": root.get("version", ""),
        "release": root.get("release", ""),
        "sequence_count": int(training.get("primary_count", 0) or 0)
        if training is not None else len(sequences),
        "residues": int(training.get("primary_positions", 0) or 0)
        if training is not None else 0,
        "motifs": motifs,
        "sites_total": sites_total,
    }


def parse_mast_xml(path: str) -> dict:
    root = ET.parse(path).getroot()
    motifs = [
        {
            "id": motif.get("id", ""),
            "alt": motif.get("alt", ""),
            "length": int(motif.get("length", 0) or 0),
            "sites": int(motif.get("nsites", 0) or 0),
            "e_value": _floats(motif, "evalue"),
        }
        for motif in root.findall("motifs/motif")
    ]
    by_index = {str(i): m for i, m in enumerate(motifs)}
    sequences = []
    hits_total = 0
    for seq in root.findall("sequences/sequence"):
        score = seq.find("score")
        hits = []
        # Real MAST XML nests hits under <seg> elements (one per segment).
        for hit in seq.findall("seg/hit"):
            idx = hit.get("idx", "")
            motif = by_index.get(idx, {})
            hits.append({
                "motif_index": int(idx) if idx.isdigit() else None,
                "motif_id": motif.get("id", ""),
                "motif_alt": motif.get("alt", ""),
                "position": int(hit.get("pos", 0) or 0),
                "pvalue": _floats(hit, "pvalue"),
                "match": hit.get("match", ""),
            })
        hits_total += len(hits)
        sequences.append({
            "name": seq.get("name", ""),
            "length": int(seq.get("length", 0) or 0),
            "combined_pvalue": _floats(score, "combined_pvalue")
            if score is not None else None,
            "evalue": _floats(score, "evalue") if score is not None else None,
            "hits": hits,
        })
    return {
        "version": root.get("version", ""),
        "motifs": motifs,
        "sequences": sequences,
        "hits_total": hits_total,
    }


def _run(cmd, cwd, env, stdout_path, stderr_path, timeout):
    started = time.monotonic()
    with open(stdout_path, "wb") as out, open(stderr_path, "wb") as err:
        proc = subprocess.run(cmd, cwd=cwd, env=env, stdout=out, stderr=err,
                              stdin=subprocess.DEVNULL,
                              timeout=timeout, check=False)
    return proc.returncode, time.monotonic() - started


def meme_command(args, fasta: str) -> list[str]:
    return [
        args.meme, fasta, "-protein", "-oc", "raw", "-nostatus",
        # Keep motif discovery reproducible: do not randomize input order.
        "-norand",
        "-time", str(args.time), "-mod", args.mod,
        "-nmotifs", str(args.nmotifs), "-minw", str(args.minw),
        "-maxw", str(args.maxw), "-minsites", str(args.minsites),
        "-maxsites", str(args.maxsites), "-evt", str(args.evt),
        "-objfun", args.objfun, "-markov_order", str(args.markov_order),
        "-prior", args.prior, "-spmap", args.spmap, "-p", str(args.p),
    ]


def mast_command(args, meme_xml: str, fasta: str) -> list[str]:
    return [args.mast, meme_xml, fasta, "-oc", "mast", "-nostatus"]


def run(args) -> dict:
    out = os.path.abspath(args.outdir)
    raw = os.path.join(out, "raw")
    os.makedirs(raw, exist_ok=True)
    fasta = os.path.abspath(args.fasta)
    metrics = {
        "group_id": args.group_id or os.path.basename(os.path.dirname(fasta)),
        "status": STATUS_FAILED,
        "fasta": fasta,
        "parameters": {
            "mod": args.mod, "nmotifs": args.nmotifs, "minw": args.minw,
            "maxw": args.maxw, "minsites": args.minsites,
            "maxsites": args.maxsites, "evt": args.evt,
            "objfun": args.objfun, "markov_order": args.markov_order,
            "prior": args.prior, "spmap": args.spmap, "time": args.time,
            "p": args.p,
        },
        "error": None,
    }
    started = time.monotonic()
    count, residues = count_fasta(fasta)
    metrics["sequences"] = count
    metrics["residues"] = residues
    if count < args.min_sequences:
        metrics["status"] = STATUS_SKIPPED
        metrics["error"] = (f"sequence count {count} < min_sequences "
                            f"{args.min_sequences}")
        _write_metrics(out, metrics)
        return metrics
    if args.max_sequences > 0 and count > args.max_sequences:
        metrics["status"] = STATUS_SKIPPED
        metrics["error"] = (f"sequence count {count} > max_sequences "
                            f"{args.max_sequences}")
        _write_metrics(out, metrics)
        return metrics

    env = dict(os.environ)
    if args.meme_data_dir:
        env["MEME_DATA_DIR"] = args.meme_data_dir
    stdout_path = os.path.join(raw, "meme.stdout.log")
    stderr_path = os.path.join(raw, "meme.stderr.log")
    try:
        rc, seconds = _run(meme_command(args, fasta), out, env,
                           stdout_path, stderr_path, args.timeout)
    except subprocess.TimeoutExpired:
        metrics["status"] = STATUS_FAILED
        metrics["error"] = f"MEME timed out after {args.timeout}s"
        _write_metrics(out, metrics)
        return metrics

    meme_xml = os.path.join(raw, "meme.xml")
    meme_txt = os.path.join(raw, "meme.txt")
    metrics["meme"] = {
        "exit_code": rc,
        "xml": os.path.relpath(meme_xml, out),
        "txt": os.path.relpath(meme_txt, out),
        "txt_exists": os.path.exists(meme_txt)
        and os.path.getsize(meme_txt) > 0,
    }
    if not os.path.exists(meme_xml) or os.path.getsize(meme_xml) == 0:
        metrics["status"] = STATUS_FAILED
        metrics["error"] = (f"MEME exited {rc} and produced no meme.xml; "
                            f"see raw/meme.stderr.log")
        _write_metrics(out, metrics)
        return metrics

    try:
        parsed = parse_meme_xml(meme_xml)
    except ET.ParseError as exc:
        metrics["status"] = STATUS_FAILED
        metrics["error"] = f"cannot parse meme.xml: {exc}"
        _write_metrics(out, metrics)
        return metrics

    metrics["meme"].update({
        "version": parsed["version"],
        "motif_count": len(parsed["motifs"]),
        "sites_total": parsed["sites_total"],
        "motifs": parsed["motifs"],
    })
    metrics["status"] = STATUS_OK if parsed["motifs"] else STATUS_NO_MOTIFS
    if not parsed["motifs"]:
        metrics["error"] = "MEME completed but discovered no motifs"

    if args.run_mast and parsed["motifs"]:
        mast_dir = os.path.join(out, "mast")
        os.makedirs(mast_dir, exist_ok=True)
        try:
            mrc, mseconds = _run(
                mast_command(args, meme_xml, fasta), out, env,
                os.path.join(mast_dir, "mast.stdout.log"),
                os.path.join(mast_dir, "mast.stderr.log"), args.timeout)
        except subprocess.TimeoutExpired:
            metrics["mast"] = {"status": STATUS_FAILED,
                               "error": f"MAST timed out after {args.timeout}s"}
        else:
            mast_xml = os.path.join(mast_dir, "mast.xml")
            mast_info = {"exit_code": mrc,
                         "xml": os.path.relpath(mast_xml, out)}
            if os.path.exists(mast_xml) and os.path.getsize(mast_xml) > 0:
                try:
                    mast = parse_mast_xml(mast_xml)
                except ET.ParseError as exc:
                    mast_info.update({"status": STATUS_FAILED,
                                      "error": f"cannot parse mast.xml: {exc}"})
                else:
                    mast_info.update({
                        "status": STATUS_OK,
                        "version": mast["version"],
                        "motif_count": len(mast["motifs"]),
                        "hits_total": mast["hits_total"],
                        "sequences": mast["sequences"],
                    })
            else:
                mast_info.update({"status": STATUS_FAILED,
                                  "error": f"MAST exited {mrc} without mast.xml"})
            metrics["mast"] = mast_info

    _write_metrics(out, metrics)
    return metrics


def _write_metrics(out: str, metrics: dict) -> None:
    os.makedirs(out, exist_ok=True)
    path = os.path.join(out, "metrics.json")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(metrics, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp, path)
    with open(os.path.join(out, "meme.done"), "w", encoding="utf-8") as fh:
        fh.write(f"{metrics.get('status', STATUS_FAILED)}\n")


def main() -> int:
    ap = argparse.ArgumentParser(description="Run MEME/MAST for one group")
    ap.add_argument("--fasta", required=True)
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--group-id", default="")
    ap.add_argument("--meme", default="meme")
    ap.add_argument("--mast", default="mast")
    ap.add_argument("--meme-data-dir", default="")
    ap.add_argument("--mod", default="zoops",
                    choices=["oops", "zoops", "anr"])
    ap.add_argument("--nmotifs", type=int, default=20)
    ap.add_argument("--minw", type=int, default=6)
    ap.add_argument("--maxw", type=int, default=30)
    ap.add_argument("--minsites", type=int, default=5)
    ap.add_argument("--maxsites", type=int, default=500)
    ap.add_argument("--evt", default="1")
    ap.add_argument("--objfun", default="classic")
    ap.add_argument("--markov-order", dest="markov_order", default="0")
    ap.add_argument("--prior", default="dmix")
    ap.add_argument("--spmap", default="pam", choices=["uni", "pam"])
    ap.add_argument("--p", type=int, default=4)
    ap.add_argument("--time", type=int, default=14400)
    ap.add_argument("--timeout", type=int, default=15000,
                    help="hard subprocess timeout, slightly above --time")
    ap.add_argument("--min-sequences", type=int, default=3)
    ap.add_argument("--max-sequences", type=int, default=0)
    ap.add_argument("--run-mast", dest="run_mast", action="store_true",
                    default=True)
    ap.add_argument("--no-mast", dest="run_mast", action="store_false")
    ap.add_argument("--strict", action="store_true",
                    help="exit non-zero when this group fails")
    args = ap.parse_args()

    metrics = run(args)
    log(f"[meme] {metrics['group_id']}: {metrics['status']} "
        f"({metrics.get('meme', {}).get('motif_count', 0)} motifs, "
        f"{metrics['sequences']} sequences)")
    if args.strict and metrics["status"] in (STATUS_FAILED,):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())