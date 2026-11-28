#!/usr/bin/env python3
"""Build the public file tree for the ``/synteny/`` URL contract.

The front end and the deployed JBrowse ``SyntenyTrack`` load pairwise
collinearity files from::

    /synteny/<source_id_to_target_id>/work/<filename>

The precomputed jcvi results live under ``backend/data/synteny/<pair>/``
(typically a symlink to ``WorkFile/results/synteny``), and the directory
also contains large intermediate files (``*.last`` ~120 MB, ``.last.filtered``,
``.pdf``) that must NOT be published.  This script materialises a small,
stable tree of symlinks containing only the files the contract needs::

    backend/static/synteny/<pair>/work/<file>  ->  results/synteny/<pair>/work/<file>
    backend/static/synteny/<pair>/work/synteny.json
                                               ->  results/synteny/<pair>/synteny.json

Serving options
---------------
1. Nginx (preferred, see ``nginx_synteny_location.snippet``)::

       location ^~ /synteny/ {
           alias /data/web/CottonOGD/OGD/backend/static/synteny/;
           ...
       }

2. No-root interim bridge: symlink ``frontend/dist/synteny`` to
   ``backend/static/synteny`` so the SPA ``try_files`` fallback serves the
   files directly.  This is recreated by ``--link-dist`` and is wiped by the
   next ``npm run build``; the nginx location is the durable fix.

File names use the jcvi ``safe()`` convention (``.`` replaced by ``_``), while
the pair directory keeps the original genome ids (dots intact) -- do not
unify the two rules.

Usage::

    backend/venv/bin/python backend/scripts/build_synteny_public.py
    backend/venv/bin/python backend/scripts/build_synteny_public.py --link-dist
"""
import argparse
import os
import shutil

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BACKEND_DIR = os.path.join(REPO_ROOT, "backend")
SYNTENY_ROOT = os.path.join(BACKEND_DIR, "data", "synteny")
PUBLIC_ROOT = os.path.join(BACKEND_DIR, "static", "synteny")
DIST_LINK = os.path.join(REPO_ROOT, "frontend", "dist", "synteny")

# Same allow-list as CottonOGD/api/files/static_views.py::_SYNTENY_SERVE_EXTENSIONS.
ALLOWED_EXTENSIONS = (
    ".anchors", ".anchors.new", ".anchors.simple",
    ".bed", ".bed.gz", ".gff", ".gff.gz",
    ".json",
)


def _iter_pairs():
    if not os.path.isdir(SYNTENY_ROOT):
        return
    for name in sorted(os.listdir(SYNTENY_ROOT)):
        pair_dir = os.path.join(SYNTENY_ROOT, name)
        if "_to_" in name and os.path.isdir(pair_dir) and \
                os.path.isdir(os.path.join(pair_dir, "work")):
            yield name, pair_dir


def _link(src, dst):
    """Create/replace a symlink dst -> src (absolute target)."""
    if os.path.islink(dst) or os.path.isfile(dst):
        os.unlink(dst)
    os.symlink(os.path.abspath(src), dst)


def build(cleanup=True):
    if cleanup and os.path.isdir(PUBLIC_ROOT):
        shutil.rmtree(PUBLIC_ROOT)
    os.makedirs(PUBLIC_ROOT, exist_ok=True)

    pairs = files = 0
    for name, pair_dir in _iter_pairs():
        work_src = os.path.join(pair_dir, "work")
        work_dst = os.path.join(PUBLIC_ROOT, name, "work")
        os.makedirs(work_dst, exist_ok=True)

        for fname in sorted(os.listdir(work_src)):
            if not fname.endswith(ALLOWED_EXTENSIONS):
                continue
            src = os.path.join(work_src, fname)
            if os.path.isfile(src) or os.path.islink(src):
                _link(src, os.path.join(work_dst, fname))
                files += 1

        # The contract also exposes the precomputed result as work/synteny.json
        # (the pipeline writes it at the pair root).
        pair_json = os.path.join(pair_dir, "synteny.json")
        if os.path.isfile(pair_json):
            _link(pair_json, os.path.join(work_dst, "synteny.json"))
            files += 1

        pairs += 1

    print(f"public tree: {PUBLIC_ROOT}")
    print(f"pairs: {pairs}, files: {files}")
    return pairs, files


def link_dist():
    if os.path.islink(DIST_LINK):
        if os.path.realpath(DIST_LINK) == os.path.realpath(PUBLIC_ROOT):
            print(f"dist bridge already in place: {DIST_LINK}")
            return
        os.unlink(DIST_LINK)
    elif os.path.exists(DIST_LINK):
        raise SystemExit(f"{DIST_LINK} exists and is not a symlink; refusing to replace")
    os.symlink(PUBLIC_ROOT, DIST_LINK)
    print(f"dist bridge: {DIST_LINK} -> {PUBLIC_ROOT}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--no-clean", action="store_true",
                    help="incremental update instead of rebuilding the tree")
    ap.add_argument("--link-dist", action="store_true",
                    help="also bridge frontend/dist/synteny -> public tree "
                         "(interim fix until nginx has the /synteny/ location)")
    args = ap.parse_args()
    build(cleanup=not args.no_clean)
    if args.link_dist:
        link_dist()


if __name__ == "__main__":
    main()
