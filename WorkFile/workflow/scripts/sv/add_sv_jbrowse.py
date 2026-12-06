#!/usr/bin/env python3
"""把 SV 模块的 PAF 挂到 JBrowse。

mm2plus 生成的 PAF 里 query=目标基因组、target=源基因组（SyRI 以源基因组为
参考）。JBrowse 的 PAFAdapter 约定 PAF 第 1 列是 query、第 6 列是 target，
因此这里交换两列，让源基因组落在 query 一侧，与项目里 MCScan synteny 轨道
的 assemblyNames [source, target] 顺序保持一致。

两种模式（分开是为了避免多个 pair 并发写同一个 config.json）：

  --mode paf     每个 pair 一个 job：交换列后的 PAF 写进 JBrowse 数据目录
  --mode config  每个基因组一个 job：把该基因组参与的 pair 注册成 synteny
                 轨道，并把它对照基因组的 assembly 加进来（两层 synteny
                 视图需要对照基因组能被加载）

脚本可重复执行（幂等）。
"""
import argparse
import gzip
import json
import os
import sys


def swap_paf(src, dst):
    """交换 PAF 的 query/target 两列（1↔6、2↔7、3↔8、4↔9）。

    PAF 共 12 个必需列：1 qname 2 qlen 3 qstart 4 qend 5 strand 6 tname
    7 tlen 8 tstart 9 tend 10 nmatch 11 blocklen 12 mapq。第 5 列是
    “query 相对 target 的方向”，两序列互换后方向不变（正反是对称的），
    所以只交换 1-4 与 6-9。
    """
    n = 0
    with gzip.open(src, "rt") as fin, gzip.open(dst, "wt") as fout:
        for line in fin:
            if line.startswith("#") or not line.strip():
                fout.write(line)
                continue
            f = line.rstrip("\n").split("\t")
            if len(f) < 12:
                fout.write(line)
                continue
            f[0], f[5] = f[5], f[0]
            f[1], f[6] = f[6], f[1]
            f[2], f[7] = f[7], f[2]
            f[3], f[8] = f[8], f[3]
            fout.write("\t".join(f) + "\n")
            n += 1
    return n


def assembly_entry(name):
    """JBrowse 里对照基因组的 assembly（供两层 synteny 视图加载）。"""
    return {
        "name": name,
        "sequence": {
            "type": "ReferenceSequenceTrack",
            "trackId": f"{name}-ReferenceSequenceTrack",
            "adapter": {
                "type": "BgzipFastaAdapter",
                "fastaLocation": {
                    "uri": f"/jbrowse/large/{name}/{name}.genome.fa.gz",
                    "locationType": "UriLocation",
                },
                "faiLocation": {
                    "uri": f"/jbrowse/large/{name}/{name}.genome.fa.gz.fai",
                    "locationType": "UriLocation",
                },
                "gziLocation": {
                    "uri": f"/jbrowse/large/{name}/{name}.genome.fa.gz.gzi",
                    "locationType": "UriLocation",
                },
            },
        },
    }


def sv_track(source, target, uri):
    return {
        "type": "SyntenyTrack",
        "trackId": f"sv_{source}_vs_{target}",
        "name": f"SV {source} vs {target}",
        "assemblyNames": [source, target],
        "adapter": {
            "type": "PAFAdapter",
            "pafLocation": {"uri": uri, "locationType": "UriLocation"},
            "queryAssembly": source,
            "targetAssembly": target,
        },
        "displays": [
            {
                "type": "LinearSyntenyDisplay",
                "configuration": {
                    "type": "LinearSyntenyDisplay",
                    "trackIds": [],
                    "middle": True,
                },
            }
        ],
    }


def write_json(path, config):
    """原子写：先写临时文件再 replace，避免与其它进程并发写坏 JSON。"""
    tmp = f"{path}.tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(config, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def mode_paf(args):
    if not os.path.exists(args.paf):
        print(f"[ERROR] PAF not found: {args.paf}", file=sys.stderr)
        return 3
    name = f"{args.source}_vs_{args.target}.paf.gz"
    src_dir = os.path.join(args.jbrowse_dir, args.source)
    os.makedirs(src_dir, exist_ok=True)
    out = args.out or os.path.join(src_dir, name)
    n = swap_paf(args.paf, out)
    print(f"[OK] {n} alignments -> {out}")
    return 0


def mode_config(args):
    path = os.path.join(args.jbrowse_dir, args.genome, "config.json")
    if not os.path.exists(path):
        print(f"[WARN] no jbrowse config, skipped: {path}")
        return 0
    with open(path, encoding="utf-8") as fh:
        config = json.load(fh)

    tracks = config.setdefault("tracks", [])
    by_id = {t.get("trackId"): t for t in tracks if t.get("trackId")}
    assemblies = config.setdefault("assemblies", [])
    names = {a.get("name") for a in assemblies}

    for item in args.pairs:
        source, _, target = item.partition(",")
        if not (source and target):
            continue
        uri = f"/jbrowse/large/{source}/{source}_vs_{target}.paf.gz"
        track_id = f"sv_{source}_vs_{target}"
        track = sv_track(source, target, uri)
        if track_id in by_id:
            by_id[track_id].clear()
            by_id[track_id].update(track)
        else:
            tracks.append(track)
        other = target if source == args.genome else source
        if other not in names:
            assemblies.append(assembly_entry(other))
            names.add(other)

    write_json(path, config)
    print(f"[OK] {args.genome}: {len(args.pairs)} SV tracks -> {path}")
    return 0


def main():
    ap = argparse.ArgumentParser(description="mount SV PAF onto JBrowse")
    ap.add_argument("--mode", choices=["paf", "config"], default="paf")
    ap.add_argument("--jbrowse-dir", required=True, help="static/jbrowse/data")
    # --mode paf
    ap.add_argument("--paf", help="mm2plus 产生的 alignment.paf.gz")
    ap.add_argument("--source")
    ap.add_argument("--target")
    ap.add_argument("--out")
    # --mode config
    ap.add_argument("--genome")
    ap.add_argument("--pairs", nargs="*", default=[],
                    help="source,target 对（该基因组参与的 pair）")
    args = ap.parse_args()

    if args.mode == "paf":
        if not (args.paf and args.source and args.target):
            print("[ERROR] --paf/--source/--target required", file=sys.stderr)
            return 2
        return mode_paf(args)

    if not args.genome:
        print("[ERROR] --genome required", file=sys.stderr)
        return 2
    pairs = []
    for item in args.pairs:
        source, _, target = item.partition(",")
        if source and target:
            pairs.append((source, target))
    return mode_config(args)


if __name__ == "__main__":
    sys.exit(main())
