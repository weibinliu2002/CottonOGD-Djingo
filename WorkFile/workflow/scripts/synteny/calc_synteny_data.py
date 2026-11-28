#!/usr/bin/env python3
"""Compute gene-level MCscan collinearity with jcvi and emit a single JSON.

This is the compute side of the "genome synteny" feature. It runs once per
id_map genome pair (driven by Snakemake) and persists everything the API needs
so HTTP requests stay read-only and fast:

  - ``sankey``        : ECharts Sankey data -- chromosome-level collinearity flow
                        (source chr -> target chr, value = gene count). Frontend
                        paints nodes/links with the dataviz categorical palette.
  - ``blocks``        : per-block gene lists (source/target, ordered, strand).
  - ``figures``       : base64 PNG of several jcvi plots, each keyed by name:
                          karyotype  -> whole-genome two-track collinearity
                          dotplot    -> anchor dot plot (source vs target)
                          depth      -> syntenic depth histogram (PDF->PNG)
  - ``gene_index``    : gene_id -> {genome, chr, start, end, strand, block_id,
                        order} for O(1) lookup by the microsynteny API.

jcvi 1.6.9 lives in the backend venv; we shell out to its modules
(``jcvi.compara.catalog ortholog --dbtype prot`` then ``jcvi.compara.synteny
screen`` then ``jcvi.graphics.dotplot`` / ``jcvi.compara.synteny depth`` /
``jcvi.graphics.karyotype``). All computation is local (no network).

Input convention (jcvi): in ``pep_dir`` there must be
  ``{source_id}.pep`` + ``{source_id}.bed``  (jcvi bed: name/start/end/strand)
  ``{target_id}.pep`` + ``{target_id}.bed``
jcvi appends the suffix itself, so we call ``catalog ortholog <source> <target>``
(which looks for ``source.pep/.bed`` and ``target.pep/.bed``).
"""
import argparse
import base64
import csv
import json
import os
import re
import shutil
import subprocess
import sys

JCVI_PY = os.environ.get(
    "JCVI_PYTHON",
    "/data/web/CottonOGD/OGD/backend/venv/bin/python",
)


# --------------------------------------------------------------------------- #
# jcvi invocations
# --------------------------------------------------------------------------- #
def _run(cmd, cwd=None):
    print(f"[run] (cwd={cwd}) {' '.join(cmd)}", flush=True)
    # 每个 pair 用独立工作目录，jcvi 的中间文件不会互相覆盖。
    subprocess.run(cmd, check=True, cwd=cwd)


def _jcvi(module, *args, cwd=None):
    _run([JCVI_PY, "-m", f"jcvi.{module}", *args], cwd=cwd)


def safe(name):
    """jcvi 用 '.' 切文件名，含点的基因组 id 要映射成无点别名。"""
    return name.replace(".", "_")


def _alias_links(pep_dir, work_dir, source_id, target_id):
    """在 pair 专属工作目录里建无点别名软连接，指向共享的只读 pep/bed。"""
    s, t = safe(source_id), safe(target_id)
    os.makedirs(work_dir, exist_ok=True)
    for real, sname in ((source_id, s), (target_id, t)):
        for ext in ("pep", "bed"):
            real_p = os.path.join(pep_dir, f"{real}.{ext}")
            link_p = os.path.join(work_dir, f"{sname}.{ext}")
            if os.path.lexists(link_p):
                os.remove(link_p)
            os.symlink(os.path.abspath(real_p), link_p)
    return s, t


def run_catalog_ortholog(pep_dir, work_dir, source_id, target_id, cpus=8):
    """在 work_dir 里跑 LAST 比对，生成 {s}.{t}.anchors。"""
    s, t = _alias_links(pep_dir, work_dir, source_id, target_id)
    _jcvi(
        "compara.catalog", "ortholog", "--dbtype", "prot",
        "--no_strip_names", "--cpus", str(cpus), s, t, cwd=work_dir,
    )


def run_screen(work_dir, source_id, target_id, minspan=30):
    """过滤 anchors 成共线 block，产物都留在 work_dir。"""
    s, t = safe(source_id), safe(target_id)
    anchors = f"{s}.{t}.anchors"
    new_anchors = f"{s}.{t}.anchors.new"
    _jcvi(
        "compara.synteny", "screen", anchors, new_anchors,
        "--minspan", str(minspan), "--simple",
        f"--qbed={s}.bed", f"--sbed={t}.bed", cwd=work_dir,
    )
    return new_anchors


# --------------------------------------------------------------------------- #
# parsing
# --------------------------------------------------------------------------- #
def read_bed(path):
    """jcvi bed -> {gene_id: (chr, start, end, strand)}."""
    out = {}
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            parts = line.rstrip("\n").split("\t")
            if len(parts) < 4:
                continue
            chrom, start, end, gid = parts[0], parts[1], parts[2], parts[3]
            strand = parts[4] if len(parts) > 4 else "+"
            out[gid] = (chrom, int(start), int(end), strand)
    return out


def parse_blocks(work_dir, source_id, target_id):
    """Parse jcvi block output into a list of block dicts.

    ``jcvi.compara.synteny screen`` writes ``{source}.{target}.anchors.new``:
    a ``###`` line starts a block, then ``geneA<TAB>geneB<TAB>score`` rows.
    """
    blocks_path = os.path.join(
        work_dir, f"{source_id}.{target_id}.anchors.new"
    )
    blocks = []
    if not os.path.exists(blocks_path):
        return blocks
    cur = None
    with open(blocks_path, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.rstrip("\n")
            if line.startswith("##"):
                cur = {
                    "block_id": f"blk{len(blocks)+1}",
                    "score": None,
                    "source_genes": [],
                    "target_genes": [],
                }
                blocks.append(cur)
            elif cur is not None and line and not line.startswith("#"):
                cols = line.split("\t") if "\t" in line else line.split()
                if len(cols) >= 2:
                    cur["source_genes"].append(cols[0])
                    cur["target_genes"].append(cols[1])
    return blocks


# --------------------------------------------------------------------------- #
# ECharts data
# --------------------------------------------------------------------------- #
def build_sankey(blocks, source_bed, target_bed):
    """Chromosome-level Sankey. One link per block, source chr -> target chr."""
    nodes = {}  # name -> {genome, chr}
    links = {}
    for blk in blocks:
        s_genes = [g for g in blk["source_genes"] if g in source_bed]
        t_genes = [g for g in blk["target_genes"] if g in target_bed]
        if not s_genes or not t_genes:
            continue
        s_chr = source_bed[s_genes[0]][0]
        t_chr = target_bed[t_genes[0]][0]
        nodes[s_chr] = {"genome": "source", "chr": s_chr}
        nodes[t_chr] = {"genome": "target", "chr": t_chr}
        key = (s_chr, t_chr)
        links[key] = links.get(key, 0) + min(len(s_genes), len(t_genes))
    node_list = [
        {"name": n, "genome": v["genome"], "chr": v["chr"]}
        for n, v in nodes.items()
    ]
    link_list = [
        {"source": s, "target": t, "value": v, "block_id": f"{s}->{t}"}
        for (s, t), v in links.items()
    ]
    return {"nodes": node_list, "links": link_list}


def build_gene_index(blocks, source_bed, target_bed):
    """gene_id -> location + block membership, for the microsynteny API."""
    idx = {}
    for blk in blocks:
        for order, gid in enumerate(blk["source_genes"]):
            if gid in source_bed and gid not in idx:
                c, s, e, st = source_bed[gid]
                idx[gid] = {
                    "genome": "source", "chr": c, "start": s, "end": e,
                    "strand": st, "block_id": blk["block_id"], "order": order,
                }
        for order, gid in enumerate(blk["target_genes"]):
            if gid in target_bed and gid not in idx:
                c, s, e, st = target_bed[gid]
                idx[gid] = {
                    "genome": "target", "chr": c, "start": s, "end": e,
                    "strand": st, "block_id": blk["block_id"], "order": order,
                }
    return idx


# --------------------------------------------------------------------------- #
# figure
# --------------------------------------------------------------------------- #
def _png_to_base64(path):
    if not path or not os.path.exists(path):
        return ""
    with open(path, "rb") as fh:
        return f"data:image/png;base64,{base64.b64encode(fh.read()).decode('ascii')}"


def _natural_key(name):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", name)]


def _major_seqids(bed_path, min_genes=100):
    """Chromosome-level seqids (drop small scaffolds) in natural order."""
    counts = {}
    with open(bed_path, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            seqid = line.split("\t", 1)[0]
            counts[seqid] = counts.get(seqid, 0) + 1
    keep = [s for s, n in counts.items() if n >= min_genes]
    return sorted(keep, key=_natural_key)


def render_figures(work_dir, source_id, target_id, out_dir):
    """生成三张图，所有 jcvi 命令都以 work_dir 为工作目录。"""
    os.makedirs(out_dir, exist_ok=True)
    figures = {}

    # dotplot: anchors.new -> PNG
    dot_png = os.path.join(out_dir, "dotplot.png")
    try:
        _jcvi(
            "graphics.dotplot", f"{source_id}.{target_id}.anchors.new",
            "--qbed", f"{source_id}.bed", "--sbed", f"{target_id}.bed",
            "--format", "png", "--figsize", "12x12", "--dpi", "150",
            "--outfile", dot_png, cwd=work_dir,
        )
        figures["dotplot"] = _png_to_base64(dot_png)
    except subprocess.CalledProcessError as exc:
        print(f"[warn] dotplot failed: {exc}", file=sys.stderr)

    # depth: jcvi 把 PDF 写在 anchorfile 旁边（即 work_dir），再转 PNG 复制到 figures/
    depth_pdf = os.path.join(work_dir, f"{source_id}.{target_id}.depth.pdf")
    try:
        _jcvi(
            "compara.synteny", "depth", "--histogram",
            "--qbed", f"{source_id}.bed",
            "--sbed", f"{target_id}.bed",
            f"{source_id}.{target_id}.anchors", cwd=work_dir,
        )
        depth_png = _pdf_to_png(depth_pdf)
        if depth_png:
            dest = os.path.join(out_dir, "depth.png")
            try:
                shutil.copyfile(depth_png, dest)
            except OSError as exc:
                print(f"[warn] could not copy depth.png: {exc}", file=sys.stderr)
        figures["depth"] = _png_to_base64(depth_png)
    except subprocess.CalledProcessError as exc:
        print(f"[warn] depth failed: {exc}", file=sys.stderr)

    # karyotype: whole-genome macrosynteny
    kp = render_karyotype(work_dir, source_id, target_id,
                          os.path.join(out_dir, "karyotype.png"))
    figures["karyotype"] = _png_to_base64(kp)

    return figures


def _pdf_to_png(pdf_path):
    """Convert a single-page jcvi PDF (e.g. depth histogram) to PNG.

    Prefer mutool, fall back to ghostscript (gs), then ImageMagick (convert).
    Returns the PNG path (created next to the PDF) or '' on failure.
    """
    if not pdf_path or not os.path.exists(pdf_path):
        return ""
    png_path = os.path.splitext(pdf_path)[0] + ".png"
    for cmd in (
        ["mutool", "draw", "-o", png_path, pdf_path],
        ["gs", "-sDEVICE=png16m", "-r150", "-o", png_path, pdf_path],
        ["convert", "-density", "150", pdf_path, png_path],
    ):
        try:
            subprocess.run(cmd, check=True, capture_output=True)
            if os.path.exists(png_path):
                return png_path
        except (subprocess.CalledProcessError, FileNotFoundError):
            continue
    print(f"[warn] no PDF->PNG converter available for {pdf_path}",
          file=sys.stderr)
    return ""


def render_karyotype(work_dir, source_id, target_id, image_out):
    """Whole-genome macrosynteny figure -> PNG.

    Uses ``jcvi.graphics.karyotype`` (the classic two-track whole-genome
    collinearity plot). ``graphics.synteny`` only supports a single chromosome
    pair, so it is not used here.

    ``seqids`` has one line per track (chromosome ids); ``layout`` configures
    the two tracks plus the ``e`` edge line pointing at the block file.
    """
    # karyotype edges need the 6-column block file from `screen --simple`
    blocks = f"{source_id}.{target_id}.anchors.simple"
    s_bed, t_bed = f"{source_id}.bed", f"{target_id}.bed"

    # jcvi expects each track's seqids COMMA-separated (space makes it one id)
    seqids = os.path.join(work_dir, "seqids_karyotype.txt")
    with open(seqids, "w", encoding="utf-8") as fh:
        fh.write(",".join(_major_seqids(os.path.join(work_dir, s_bed))) + "\n")
        fh.write(",".join(_major_seqids(os.path.join(work_dir, t_bed))) + "\n")

    layout = os.path.join(work_dir, "layout_karyotype.txt")
    with open(layout, "w", encoding="utf-8") as fh:
        fh.write("# y, xstart, xend, rotation, color, label, va, bed, label_va\n")
        # xstart .16 leaves room for the (long) genome-id labels on the left
        fh.write(f".70, .16, .98, 0, #2a78d6, {source_id}, top, {s_bed}, center\n")
        fh.write(f".30, .16, .98, 0, #eb6834, {target_id}, bottom, {t_bed}, center\n")
        fh.write("# edges\n")
        fh.write(f"e, 0, 1, {blocks}\n")

    try:
        _jcvi(
            "graphics.karyotype", os.path.basename(seqids), os.path.basename(layout),
            "--format", "png", "--figsize", "20x14", "--dpi", "150",
            "--outfile", image_out, cwd=work_dir,
        )
    except subprocess.CalledProcessError as exc:
        print(f"[warn] jcvi karyotype failed: {exc}; emitting empty image",
              file=sys.stderr)
        return ""
    if not os.path.exists(image_out):
        return ""
    return image_out


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def main():
    ap = argparse.ArgumentParser(description="jcvi collinearity -> JSON")
    ap.add_argument("--source-id", required=True)
    ap.add_argument("--target-id", required=True)
    ap.add_argument("--pep-dir", required=True,
                    help="dir containing {source}.pep/.bed and {target}.pep/.bed")
    ap.add_argument("--out-json", required=True)
    ap.add_argument("--image-dir", required=True,
                    help="dir for the jcvi figures (karyotype/dotplot/depth PNGs)")
    ap.add_argument("--cpus", type=int, default=8)
    ap.add_argument("--skip-compute", action="store_true",
                    help="assume anchors/blocks already exist (resume)")
    args = ap.parse_args()

    pep_dir = os.path.abspath(args.pep_dir)
    # Resolve outputs BEFORE any chdir (jcvi steps used to os.chdir).
    out_json = os.path.abspath(args.out_json)
    image_dir = os.path.abspath(args.image_dir)
    # 每对任务独立的临时工作目录：LAST 索引、anchors、karyotype 配置都写这里，
    # 并发运行时互不覆盖。用 pair 名命名，便于失败后检查中间文件。
    work_dir = os.path.join(os.path.dirname(out_json), "work")
    os.makedirs(work_dir, exist_ok=True)
    # jcvi needs dot-free genome ids (it splits filenames on '.'); use safe aliases
    # for every jcvi step, but keep the real ids in the output JSON.
    s_safe, t_safe = safe(args.source_id), safe(args.target_id)
    anchors = os.path.join(work_dir, f"{s_safe}.{t_safe}.anchors")
    blocks_file = os.path.join(work_dir, f"{s_safe}.{t_safe}.anchors.new")
    simple_file = os.path.join(work_dir, f"{s_safe}.{t_safe}.anchors.simple")

    if not args.skip_compute:
        if not os.path.exists(anchors):
            run_catalog_ortholog(pep_dir, work_dir, args.source_id, args.target_id, args.cpus)
        if not os.path.exists(blocks_file) or not os.path.exists(simple_file):
            run_screen(work_dir, args.source_id, args.target_id)

    # read_bed/parse_blocks take the REAL bed (genes keep real ids) + safe anchors
    source_bed = read_bed(os.path.join(pep_dir, f"{args.source_id}.bed"))
    target_bed = read_bed(os.path.join(pep_dir, f"{args.target_id}.bed"))
    blocks = parse_blocks(work_dir, s_safe, t_safe)
    sankey = build_sankey(blocks, source_bed, target_bed)
    gene_index = build_gene_index(blocks, source_bed, target_bed)
    figures = render_figures(work_dir, s_safe, t_safe, image_dir)

    result = {
        "source_id": args.source_id,
        "target_id": args.target_id,
        "block_count": len(blocks),
        "gene_count": len(gene_index),
        "sankey": sankey,
        "blocks": [
            {
                "block_id": b["block_id"],
                "score": b.get("score"),
                "source_genes": b["source_genes"],
                "target_genes": b["target_genes"],
            }
            for b in blocks
        ],
        "figures": figures,
        "gene_index": gene_index,
    }
    os.makedirs(os.path.dirname(out_json), exist_ok=True)
    with open(out_json, "w", encoding="utf-8") as fh:
        json.dump(result, fh)
    print(f"[OK] wrote {out_json}: {len(blocks)} blocks, "
          f"{len(gene_index)} genes, figures={list(figures)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
