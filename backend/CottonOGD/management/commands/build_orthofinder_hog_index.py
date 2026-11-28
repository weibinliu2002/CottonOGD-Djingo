"""构建 PHOG（HOG）文件的随机访问索引（不落 MySQL）。

数据源：``<ORTHOFINDER_RESULTS_DIR>/Phylogenetic_Hierarchical_Orthogroups/N*.tsv``
（256 个节点文件，18GB，约 5437 万 HOG 行）

输出（``<ORTHOFINDER_INDEX_DIR>/hog/``）：

* ``offsets/<node>.npy``  按 HOG 序号排列的行首字节偏移（uint64）；
  用于 ``N12.HOG0000123`` -> 直接 seek 读取该行；
* ``genes/<species>.json``  ``{"geneid": "N12.HOG0000123"}``，
  只记录该物种**最具体（最深）**的 HOG（物种叶节点的父节点文件）。

说明：HOG 与 OG 不一一对应；HOG 成员通过 Gene ID 与
``orthofinder_og_gene`` 关联，不需要额外的 HOG/OG 映射表。

用法：
  python manage.py build_orthofinder_hog_index
  python manage.py build_orthofinder_hog_index --workers 12 --force
  python manage.py build_orthofinder_hog_index --skip-genes   # 只建行偏移
"""
from __future__ import annotations

import json
import os
import re
import time
from array import array
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

# 文件以二进制方式读取，正则必须是 bytes 模式
HOG_RE = re.compile(rb'^(N\d+)\.HOG(\d+)\t')


def _node_files(results_dir: Path) -> dict[str, Path]:
    root = results_dir / 'Phylogenetic_Hierarchical_Orthogroups'
    if not root.is_dir():
        raise CommandError(f'找不到 PHOG 目录：{root}')
    files = {}
    for p in root.glob('N*.tsv'):
        m = re.fullmatch(r'(N\d+)\.tsv', p.name)
        if m:
            files[m.group(1)] = p
    if not files:
        raise CommandError('PHOG 目录下没有 N*.tsv 文件。')
    return files


def _build_offsets(args) -> tuple[str, int, float]:
    node, src_str, out_str = args
    src, out = Path(src_str), Path(out_str)
    out.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    offsets = array('Q')
    with open(src, 'rb') as fh:
        fh.readline()  # header
        offset = fh.tell()
        for line in fh:
            m = HOG_RE.match(line)
            if m:
                ordinal = int(m.group(2))
                if ordinal != len(offsets):
                    raise CommandError(
                        f'{src.name} HOG 序号不连续：期望 {len(offsets)}，'
                        f'实际 {ordinal}')
                offsets.append(offset)
            offset += len(line)
    tmp = out.with_suffix('.npy.tmp')
    with open(tmp, 'wb') as fh:
        offsets.tofile(fh)
    os.replace(tmp, out)
    return node, len(offsets), time.time() - t0


def _strip_version(gid: str) -> str:
    return re.sub(r'\.\d+$', '', gid) if gid else gid


def _build_genes(args) -> tuple[str, int, int, float]:
    """处理一个「叶节点父节点」文件，写出其直接子叶物种的 gene->HOG。"""
    node, src_str, species_list, out_dir_str = args
    src, out_dir = Path(src_str), Path(out_dir_str)
    out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    per_species: dict[str, dict[str, str]] = {sp: {} for sp in species_list}
    with open(src, 'r', encoding='utf-8') as fh:
        header = fh.readline().rstrip('\n').split('\t')
        cols = {}
        for idx, name in enumerate(header[3:], start=3):
            if name in per_species:
                cols[name] = idx
        for line in fh:
            if not line or line[0] == '\n':
                continue
            parts = line.rstrip('\n').split('\t')
            hog_id = parts[0]
            for sp, col in cols.items():
                cell = parts[col] if col < len(parts) else ''
                if not cell:
                    continue
                target = per_species[sp]
                for gene in cell.split(','):
                    gene = gene.strip()
                    if not gene:
                        continue
                    target[gene] = hog_id
                    base = _strip_version(gene)
                    if base != gene:
                        target.setdefault(base, hog_id)
    total = 0
    for sp, mapping in per_species.items():
        tmp = out_dir / f'{sp}.json.tmp'
        with open(tmp, 'w', encoding='utf-8') as out:
            json.dump(mapping, out)
        os.replace(tmp, out_dir / f'{sp}.json')
        total += len(mapping)
    return node, len(per_species), total, time.time() - t0


class Command(BaseCommand):
    help = '构建 PHOG 行偏移索引与 gene->最深 HOG 索引。'

    def add_arguments(self, parser):
        parser.add_argument('--results-dir', default=None)
        parser.add_argument('--index-dir', default=None)
        parser.add_argument('--workers', type=int, default=8)
        parser.add_argument('--force', action='store_true')
        parser.add_argument('--skip-offsets', action='store_true')
        parser.add_argument('--skip-genes', action='store_true')

    def handle(self, *args, **options):
        results_dir = Path(options['results_dir'] or settings.ORTHOFINDER_RESULTS_DIR)
        index_dir = Path(options['index_dir'] or getattr(
            settings, 'ORTHOFINDER_INDEX_DIR',
            Path(settings.BASE_DIR) / 'data' / 'Orthofinder_index'))
        files = _node_files(results_dir)
        off_dir = index_dir / 'hog' / 'offsets'
        gene_dir = index_dir / 'hog' / 'genes'
        workers = max(1, options['workers'])

        # ---- 1) 行偏移 ----
        if not options['skip_offsets']:
            tasks = []
            for node, src in sorted(files.items()):
                out = off_dir / f'{node}.npy'
                if out.is_file() and not options['force']:
                    continue
                tasks.append((node, str(src), str(out)))
            self.stdout.write(f'[1/2] 行偏移：{len(tasks)} 个节点文件，'
                              f'workers={workers}')
            if tasks:
                t0 = time.time()
                with ProcessPoolExecutor(max_workers=workers) as pool:
                    for fut in as_completed([pool.submit(_build_offsets, t)
                                             for t in tasks]):
                        node, n, elapsed = fut.result()
                        self.stdout.write(f'  {node}: {n} 行, {elapsed:.1f}s')
                self.stdout.write(self.style.SUCCESS(
                    f'[1/2] 完成，用时 {time.time() - t0:.0f}s'))

        # ---- 2) gene -> 最深 HOG ----
        if not options['skip_genes']:
            from CottonOGD.server.orthofinder_files import species_tree_structure
            leaf_parent = species_tree_structure()['leaf_parent']
            by_node: dict[str, list[str]] = {}
            for species, parent in leaf_parent.items():
                by_node.setdefault(parent, []).append(species)
            tasks = []
            for node, species_list in sorted(by_node.items()):
                src = files.get(node)
                if src is None:
                    self.stdout.write(self.style.WARNING(
                        f'  跳过 {node}：没有对应 PHOG 文件（物种 {species_list[:3]}...）'))
                    continue
                if not options['force'] and all(
                        (gene_dir / f'{sp}.json').is_file() for sp in species_list):
                    continue
                tasks.append((node, str(src), species_list, str(gene_dir)))
            self.stdout.write(f'[2/2] gene->HOG：{len(tasks)} 个父节点文件，'
                              f'覆盖 {sum(len(t[2]) for t in tasks)} 个物种')
            if tasks:
                t0 = time.time()
                with ProcessPoolExecutor(max_workers=workers) as pool:
                    futures = [pool.submit(_build_genes, t) for t in tasks]
                    for fut in as_completed(futures):
                        node, n_sp, n_gene, elapsed = fut.result()
                        self.stdout.write(
                            f'  {node}: {n_sp} 物种, {n_gene} 条 gene->HOG, '
                            f'{elapsed:.1f}s')
                self.stdout.write(self.style.SUCCESS(
                    f'[2/2] 完成，用时 {time.time() - t0:.0f}s'))

        from CottonOGD.server.orthofinder_files import invalidate_caches
        invalidate_caches()
