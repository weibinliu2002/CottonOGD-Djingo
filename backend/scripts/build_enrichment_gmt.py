#!/usr/bin/env python3
"""构建 GO / KEGG 富集分析用的 GMT 缓存（每基因组各一个 GMT 文件）。

数据来源（全部为已有数据，不重新解析注释原始文件）：
  - MySQL ``gene_go``   : 基因 -> GO 关系
  - MySQL ``gene_kegg`` : 基因 -> KO / 通路关系
  - MySQL ``go_term`` / ``ko_term`` / ``metabolic_pathway`` /
    ``pathway_enzyme`` / ``category`` : 术语、通路、分类元数据
  - ``data/go_ontology/go-basic.obo`` : GO is_a / part_of 层级（go_relationship 表当前为空）

输出目录：
  data/annotation_db/enrichment/
      go/<genome>.gmt          一个基因组一个 GO GMT（BP+MF+CC 全部条目）
      go/go_terms.json         GO 术语元数据（name / namespace，共享）
      kegg/<genome>.gmt        一个基因组一个 KEGG GMT（全部 KO 通路）
      kegg/kegg_terms.json     通路元数据（name / full_name / category，共享）
      manifest.json            每基因组构建统计（直接注释 / 层级扩展 / 派生关系）
      version.json             版本信息（obo 校验和、构建时间）

设计要点：
  - GMT 基因集为「层级扩展」集合：GO 端把基因注释向上传播到 is_a / part_of
    的祖先术语；KEGG 端对每个通路取「基因->通路直接关系」并上「基因->KO->
    通路派生关系」的并集，自动去重。原始注释表**只读不改**。
  - manifest 同时记录 direct / extended 计数，便于区分原始与扩展。
  - 本脚本只负责「生成」；server 层只负责从这些文件检索，不做生成。

用法：
  python scripts/build_enrichment_gmt.py --genome G.hirsutumAD1_YM11_XJAAS_v1
  python scripts/build_enrichment_gmt.py --all
  python scripts/build_enrichment_gmt.py --all --no-propagate
  python scripts/build_enrichment_gmt.py --all --force
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import sys
import time
from collections import defaultdict

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'mysite.settings')

import django  # noqa: E402

django.setup()

from django.db import connection  # noqa: E402

from CottonOGD.models import Species_info  # noqa: E402

ENRICH_DIR = os.path.join(BASE_DIR, 'data', 'annotation_db', 'enrichment')
GO_DIR = os.path.join(ENRICH_DIR, 'go')
KEGG_DIR = os.path.join(ENRICH_DIR, 'kegg')
MANIFEST = os.path.join(ENRICH_DIR, 'manifest.json')
VERSION_FILE = os.path.join(ENRICH_DIR, 'version.json')
OBO_PATH = os.path.join(BASE_DIR, 'data', 'go_ontology', 'go-basic.obo')


def log(msg: str) -> None:
    print(f'[{time.strftime("%H:%M:%S")}] {msg}', flush=True)


def _safe_name(name: str) -> str:
    return (name or '').strip().replace(os.sep, '_').replace('/', '_') or 'unknown'


def _write_atomic(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f'{path}.tmp'
    with open(tmp, 'w', encoding='utf-8') as fh:
        fh.write(text)
    os.replace(tmp, path)


def _write_json(path: str, data) -> None:
    _write_atomic(path, json.dumps(data, ensure_ascii=False, indent=1))


def _write_gmt(path: str, lines: list, compress: bool) -> str:
    """写 GMT（可选 gzip）。返回实际文件路径。"""
    if compress:
        path = f'{path}.gz'
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f'{path}.tmp'
    text = '\n'.join(lines) + ('\n' if lines else '')
    if compress:
        import gzip
        with gzip.open(tmp, 'wt', encoding='utf-8') as fh:
            fh.write(text)
    else:
        with open(tmp, 'w', encoding='utf-8') as fh:
            fh.write(text)
    os.replace(tmp, path)
    return path


# ---------------------------------------------------------------------------
# GO 层级：从 go-basic.obo 解析 is_a / part_of（子 -> 父）
# ---------------------------------------------------------------------------
def parse_obo_parents(obo_path: str = OBO_PATH) -> dict:
    parents: dict[str, set] = defaultdict(set)
    in_term = False
    current: str | None = None
    with open(obo_path, encoding='utf-8', errors='ignore') as fh:
        for raw in fh:
            line = raw.rstrip('\n')
            if line.startswith('['):
                in_term = line.strip() == '[Term]'
                current = None
                continue
            if not in_term:
                continue
            if line.startswith('id: '):
                current = line[4:].strip()
            elif current and line.startswith('is_a: '):
                parent = line[6:].split('!')[0].strip()
                if parent:
                    parents[current].add(parent)
            elif current and line.startswith('relationship: part_of '):
                parent = line[len('relationship: part_of '):].split('!')[0].strip()
                if parent:
                    parents[current].add(parent)
    return parents


def obo_sha1(obo_path: str = OBO_PATH) -> str:
    h = hashlib.sha1()
    with open(obo_path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# 元数据（SQLite 本体字典，由 build_ontology_dictionaries.py 预生成；
# 原 go_term/ko_term/metabolic_pathway/pathway_enzyme/category 表已删除）
# ---------------------------------------------------------------------------
def load_go_meta() -> dict:
    """go.sqlite -> {GO ID: (name, namespace)}"""
    from CottonOGD.server.annotations.ontology import go_meta
    rows = {}
    for go_id, info in go_meta().items():
        # alt_id 别名条目 metadata 含 alt_of，跳过（正式术语才有 namespace）
        if 'namespace' not in info:
            continue
        rows[go_id] = (info['name'], info['namespace'])
    return rows


def load_kegg_meta() -> dict:
    """pathway.sqlite -> {pathway_id: name/full_name/ko_id/category_id/category_name}"""
    from CottonOGD.server.annotations.ontology import pathway_meta
    return pathway_meta()


def load_pathway_kos() -> dict:
    """pathway.sqlite -> {pathway_id: set(KO)}（原 pathway_enzyme）。"""
    from CottonOGD.server.annotations.ontology import pathway_meta
    mapping: dict[str, set] = defaultdict(set)
    for pid, info in pathway_meta().items():
        for ko in info['kos']:
            mapping[pid].add(ko)
    return mapping


# ---------------------------------------------------------------------------
# 行迭代（server-side cursor，避免一次性拉全部行）
# ---------------------------------------------------------------------------
def iter_go_rows(genome_id: int):
    sql = (
        'SELECT gm.geneid, gg.go_id '
        'FROM gene_go gg JOIN genemaster gm ON gg.id_id = gm.id '
        'WHERE gm.genome_id = %s AND gg.go_id IS NOT NULL')
    with connection.chunked_cursor() as cur:
        cur.execute(sql, [genome_id])
        for geneid, go_id in cur:
            if geneid and go_id:
                yield str(geneid), str(go_id)


def iter_kegg_rows(genome_id: int):
    sql = (
        'SELECT gm.geneid, gk.kegg_id, gk.pathway_id '
        'FROM gene_kegg gk JOIN genemaster gm ON gk.id_id = gm.id '
        'WHERE gm.genome_id = %s')
    with connection.chunked_cursor() as cur:
        cur.execute(sql, [genome_id])
        for geneid, kegg_id, pathway_id in cur:
            if geneid:
                yield str(geneid), (str(kegg_id) if kegg_id else ''), (
                    str(pathway_id) if pathway_id else '')


# ---------------------------------------------------------------------------
# GO GMT
# ---------------------------------------------------------------------------
def build_go_gmt(genome_id: int, genome_name: str, go_meta: dict,
                 parents: dict, propagate: bool, compress: bool = True) -> dict:
    gene_terms: dict[str, set] = defaultdict(set)
    for geneid, go_id in iter_go_rows(genome_id):
        gene_terms[geneid].add(go_id)

    direct_count: dict[str, int] = defaultdict(int)
    for terms in gene_terms.values():
        for term in terms:
            direct_count[term] += 1

    term_genes: dict[str, set] = defaultdict(set)
    if propagate:
        for geneid, terms in gene_terms.items():
            seen: set[str] = set()
            stack = list(terms)
            while stack:
                term = stack.pop()
                if term in seen:
                    continue
                seen.add(term)
                term_genes[term].add(geneid)
                stack.extend(parents.get(term, ()))
    else:
        for geneid, terms in gene_terms.items():
            for term in terms:
                term_genes[term].add(geneid)

    lines = []
    for term in sorted(term_genes):
        meta = go_meta.get(term)
        if not meta:
            continue  # 未知术语（理论上不存在）
        name = meta[0]
        genes = sorted(term_genes[term])
        lines.append(f'{term}\t{name}\t' + '\t'.join(genes))

    path = _write_gmt(os.path.join(GO_DIR, f'{_safe_name(genome_name)}.gmt'),
                      lines, compress)

    return {
        'go_terms': len(lines),
        'go_genes': len(gene_terms),
        'go_direct_pairs': sum(direct_count.values()),
        'go_extended_pairs': sum(len(v) for v in term_genes.values()),
        'go_path': path,
    }


# ---------------------------------------------------------------------------
# KEGG GMT
# ---------------------------------------------------------------------------
def build_kegg_gmt(genome_id: int, genome_name: str, kegg_meta: dict,
                   pathway_kos: dict, compress: bool = True) -> dict:
    gene_kos: dict[str, set] = defaultdict(set)
    gene_direct_pathways: dict[str, set] = defaultdict(set)
    for geneid, kegg_id, pathway_id in iter_kegg_rows(genome_id):
        if kegg_id:
            gene_kos[geneid].add(kegg_id)
        if pathway_id:
            gene_direct_pathways[geneid].add(pathway_id)

    # KO -> 通路（由 pathway_enzyme 反转）
    ko_to_pathways: dict[str, set] = defaultdict(set)
    for pid, kos in pathway_kos.items():
        for ko in kos:
            ko_to_pathways[ko].add(pid)

    pathway_genes: dict[str, set] = defaultdict(set)
    direct_pairs = 0
    for geneid, pathways in gene_direct_pathways.items():
        for pid in pathways:
            pathway_genes[pid].add(geneid)
            direct_pairs += 1

    derived_pairs = 0  # 仅记录「由 KO 派生且此前不在该通路」的基因数
    for geneid, kos in gene_kos.items():
        derived_paths: set[str] = set()
        for ko in kos:
            derived_paths.update(ko_to_pathways.get(ko, ()))
        for pid in derived_paths:
            if geneid not in pathway_genes[pid]:
                pathway_genes[pid].add(geneid)
                derived_pairs += 1

    lines = []
    for pid in sorted(pathway_genes):
        meta = kegg_meta.get(pid)
        if not meta:
            continue
        term_id = meta['ko_id']
        genes = sorted(pathway_genes[pid])
        lines.append(f"{term_id}\t{meta['name']}\t" + '\t'.join(genes))

    path = _write_gmt(os.path.join(KEGG_DIR, f'{_safe_name(genome_name)}.gmt'),
                      lines, compress)

    return {
        'kegg_pathways': len(lines),
        'kegg_genes': len(set(gene_kos) | set(gene_direct_pathways)),
        'kegg_direct_pairs': direct_pairs,
        'kegg_derived_pairs': derived_pairs,
        'kegg_total_pairs': sum(len(v) for v in pathway_genes.values()),
        'kegg_path': path,
    }


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def load_manifest(path: str = MANIFEST) -> dict:
    if os.path.exists(path):
        try:
            with open(path, encoding='utf-8') as fh:
                return json.load(fh)
        except (json.JSONDecodeError, OSError):
            pass
    return {'genomes': {}}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--genome', action='append', default=[],
                        help='物种名（可重复）；不指定且无 --all 时报错')
    parser.add_argument('--all', action='store_true', help='构建全部物种')
    parser.add_argument('--force', action='store_true',
                        help='已存在也重新构建（默认同样重建）')
    parser.add_argument('--skip-existing', action='store_true',
                        help='已有 GMT 文件的物种跳过（便于批量任务断点续跑）')
    parser.add_argument('--no-compress', action='store_true',
                        help='不压缩（默认写 .gmt.gz，节省磁盘）')
    parser.add_argument('--worker-index', type=int, default=0,
                        help='分片序号（1..worker-count），用于多进程并行')
    parser.add_argument('--worker-count', type=int, default=1,
                        help='分片总数（>1 时按序号取模分片，manifest 写独立分片文件）')
    parser.add_argument('--no-propagate', action='store_true',
                        help='不做 GO 层级（is_a/part_of）向上传播')
    parser.add_argument('--skip-go', action='store_true')
    parser.add_argument('--skip-kegg', action='store_true')
    parser.add_argument('--merge-manifest', action='store_true',
                        help='合并各分片 manifest.json.w* 为 manifest.json 并写 version.json')
    args = parser.parse_args(argv)

    if args.merge_manifest:
        merged = {'genomes': {}}
        for path in glob.glob(f'{MANIFEST}*'):
            if path.endswith('.tmp'):
                continue
            try:
                with open(path, encoding='utf-8') as fh:
                    data = json.load(fh) or {}
            except (json.JSONDecodeError, OSError):
                continue
            merged['genomes'].update(data.get('genomes', {}))
        _write_json(MANIFEST, merged)
        version = {
            'version': '1.0.0',
            'obo_sha1': obo_sha1() if not args.skip_go else '',
            'built_at': time.strftime('%Y-%m-%d %H:%M:%S'),
            'genome_count': len(merged['genomes']),
            'propagate': not args.no_propagate,
        }
        _write_json(VERSION_FILE, version)
        log(f'已合并 manifest: {len(merged["genomes"])} 个基因组；版本 {version}')
        return 0

    if not args.all and not args.genome:
        parser.error('需要 --genome <name> 或 --all')

    os.makedirs(GO_DIR, exist_ok=True)
    os.makedirs(KEGG_DIR, exist_ok=True)

    species = list(Species_info.objects.values('id', 'name', 'alias'))
    by_name = {}
    for row in species:
        if row['name']:
            by_name[row['name']] = row
        if row['alias']:
            by_name.setdefault(row['alias'], row)

    if args.all:
        targets = [row for row in species if row['name']]
    else:
        targets = []
        for name in args.genome:
            row = by_name.get(name)
            if not row:
                log(f'!! 未找到物种: {name}')
                continue
            targets.append(row)

    if not targets:
        log('没有可构建的物种')
        return 1

    worker_count = max(1, int(args.worker_count or 1))
    worker_index = int(args.worker_index or 0)
    if worker_count > 1:
        if not 1 <= worker_index <= worker_count:
            parser.error('--worker-index 必须在 1..--worker-count 之间')
        targets = [t for i, t in enumerate(targets)
                   if i % worker_count == worker_index - 1]
        log(f'分片 {worker_index}/{worker_count}: {len(targets)} 个物种')

    log(f'目标物种数: {len(targets)}')

    go_meta = load_go_meta() if not args.skip_go else {}
    kegg_meta = load_kegg_meta() if not args.skip_kegg else {}
    pathway_kos = load_pathway_kos() if not args.skip_kegg else {}

    propagate = not args.no_propagate
    compress = not args.no_compress
    parents = parse_obo_parents() if (propagate and not args.skip_go) else {}
    if not args.skip_go:
        log(f'GO 术语: {len(go_meta)}，is_a/part_of 关系: {len(parents)}，'
            f'传播: {propagate}')
        _write_json(os.path.join(GO_DIR, 'go_terms.json'), {
            go_id: {'name': name, 'namespace': ns}
            for go_id, (name, ns) in go_meta.items()
        })

    if not args.skip_kegg:
        _write_json(os.path.join(KEGG_DIR, 'kegg_terms.json'), {
            meta['ko_id']: {
                'name': meta['name'],
                'full_name': meta['full_name'],
                'pathway_id': pid,
                'category_id': meta['category_id'],
                'category_name': meta['category_name'],
            }
            for pid, meta in kegg_meta.items()
        })

    manifest_file = (MANIFEST if worker_count == 1
                     else f'{MANIFEST}.w{worker_index}')
    manifest = load_manifest(manifest_file)
    manifest.setdefault('genomes', {})
    built = 0
    t0 = time.time()

    for idx, row in enumerate(targets, 1):
        gid, gname = row['id'], row['name']
        if args.skip_existing:
            def _exists(folder):
                base = os.path.join(folder, f'{_safe_name(gname)}.gmt')
                return os.path.exists(base) or os.path.exists(f'{base}.gz')
            go_ok = args.skip_go or _exists(GO_DIR)
            kegg_ok = args.skip_kegg or _exists(KEGG_DIR)
            if go_ok and kegg_ok:
                log(f'({idx}/{len(targets)}) {gname} 已存在，跳过')
                manifest.setdefault('genomes', {}).setdefault(gname, {})
                continue
        log(f'({idx}/{len(targets)}) {gname} (species.id={gid}) ...')
        stats = {'built_at': time.strftime('%Y-%m-%d %H:%M:%S')}
        try:
            if not args.skip_go:
                stats.update(build_go_gmt(gid, gname, go_meta, parents,
                                          propagate, compress))
            if not args.skip_kegg:
                stats.update(build_kegg_gmt(gid, gname, kegg_meta, pathway_kos,
                                            compress))
        except Exception as exc:  # noqa: BLE001
            log(f'   !! 失败: {type(exc).__name__}: {exc}')
            stats['error'] = f'{type(exc).__name__}: {exc}'
            manifest['genomes'][gname] = stats
            continue
        manifest['genomes'][gname] = stats
        built += 1
        log('   ' + ', '.join(
            f'{k}={v}' for k, v in stats.items()
            if isinstance(v, int)))
        # 每完成一个物种落盘，便于中断后保留进度
        _write_json(manifest_file, manifest)

    if worker_count == 1:
        version = {
            'version': '1.0.0',
            'obo_sha1': obo_sha1() if not args.skip_go else '',
            'built_at': time.strftime('%Y-%m-%d %H:%M:%S'),
            'genome_count': len(manifest['genomes']),
            'propagate': propagate,
        }
        _write_json(VERSION_FILE, version)
        log(f'版本: {version}')
    log(f'完成: 本次成功 {built}/{len(targets)}，耗时 {time.time() - t0:.1f}s')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
