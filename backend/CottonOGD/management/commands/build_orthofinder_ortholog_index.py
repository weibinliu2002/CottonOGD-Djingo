"""构建 Orthologs 文件的随机访问索引（不落 MySQL）。

数据源：``<ORTHOFINDER_RESULTS_DIR>/Orthologs/<species>.tsv.gz``
输出（``<ORTHOFINDER_INDEX_DIR>/orthologs/``）：

* ``<species>.idx.json``  ``{"species":..., "ogs": {"OG0000000": [start, end]}}``
  偏移是**解压后**的字节位置；
* ``<species>.idx.gzi``   ``indexed_gzip`` 的压缩块索引，用于 seek。

这样单个基因的查询只需：MySQL 查 OG -> 打开该物种文件 seek 到 OG 行块 ->
解析该 OG 的少量行，避免每次扫描 450MB 文本。

用法：
  python manage.py build_orthofinder_ortholog_index
  python manage.py build_orthofinder_ortholog_index --workers 12 --force
  python manage.py build_orthofinder_ortholog_index --species "G.hirsutumAD1_HAU_v1"
"""
from __future__ import annotations

import json
import os
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


def _build_one(args) -> tuple[str, int, float]:
    """处理单个物种文件，返回 (species, og 数, 耗时)。"""
    species, src_str, out_dir_str = args
    import indexed_gzip

    src = Path(src_str)
    out_dir = Path(out_dir_str)
    out_dir.mkdir(parents=True, exist_ok=True)

    t0 = time.time()
    fh = indexed_gzip.IndexedGzipFile(filename=str(src))
    ogs: dict[str, list[int]] = {}
    try:
        header = fh.readline()  # 表头
        if not header.startswith(b'Orthogroup'):
            raise CommandError(f'{src.name} 表头异常：{header[:60]!r}')
        prev_og = None
        for line in fh:
            if not line.strip():
                continue
            tab = line.find(b'\t')
            if tab <= 0:
                continue
            og = line[:tab].decode('utf-8', 'replace')
            if og == prev_og:
                continue
            pos = fh.tell() - len(line)
            if prev_og is not None:
                ogs[prev_og][1] = pos
            if og in ogs:
                # OrthoFinder 的 Orthologues 文件按 OG 排序；若同一 OG 再次出现，
                # 单段偏移无法表达，直接报错而不是静默漏数据。
                raise CommandError(
                    f'{src.name} 中 OG {og} 的行不连续，无法用单段索引。')
            ogs[og] = [pos, None]
            prev_og = og
        if prev_og is not None:
            ogs[prev_og][1] = fh.tell()
        # 建完整 gzip 索引并导出
        fh.build_full_index()
        fh.export_index(str(out_dir / f'{species}.idx.gzi'))
    finally:
        fh.close()

    tmp = out_dir / f'{species}.idx.json.tmp'
    with open(tmp, 'w', encoding='utf-8') as out:
        json.dump({'species': species, 'source': src.name, 'ogs': ogs}, out)
    os.replace(tmp, out_dir / f'{species}.idx.json')
    return species, len(ogs), time.time() - t0


class Command(BaseCommand):
    help = '构建 Orthologs 每物种 OG 偏移索引（供 gene -> ortholog 查询）。'

    def add_arguments(self, parser):
        parser.add_argument('--results-dir', default=None)
        parser.add_argument('--index-dir', default=None)
        parser.add_argument('--species', nargs='*', default=None,
                            help='只处理指定物种（默认全部）。')
        parser.add_argument('--workers', type=int, default=8)
        parser.add_argument('--force', action='store_true',
                            help='覆盖已存在的索引。')

    def handle(self, *args, **options):
        results_dir = Path(options['results_dir'] or settings.ORTHOFINDER_RESULTS_DIR)
        index_dir = Path(options['index_dir'] or getattr(
            settings, 'ORTHOFINDER_INDEX_DIR',
            Path(settings.BASE_DIR) / 'data' / 'Orthofinder_index'))
        ortho_dir = results_dir / 'Orthologs'
        if not ortho_dir.is_dir():
            raise CommandError(f'找不到 Orthologs 目录：{ortho_dir}')

        out_dir = index_dir / 'orthologs'
        files = sorted(ortho_dir.glob('*.tsv.gz'))
        if options['species']:
            wanted = set(options['species'])
            files = [p for p in files if p.name[:-7] in wanted]
        if not files:
            raise CommandError('没有匹配的 Orthologs 文件。')

        tasks = []
        skipped = 0
        for src in files:
            species = src.name[:-7]
            if not options['force'] and (out_dir / f'{species}.idx.json').is_file():
                skipped += 1
                continue
            tasks.append((species, str(src), str(out_dir)))
        self.stdout.write(
            f'待处理 {len(tasks)} 个物种，跳过 {skipped} 个已存在索引；'
            f'workers={options["workers"]}')
        if not tasks:
            return

        t0 = time.time()
        done = 0
        with ProcessPoolExecutor(max_workers=max(1, options['workers'])) as pool:
            futures = [pool.submit(_build_one, t) for t in tasks]
            for fut in as_completed(futures):
                species, n_og, elapsed = fut.result()
                done += 1
                self.stdout.write(
                    f'[{done}/{len(tasks)}] {species}: {n_og} OGs, '
                    f'{elapsed:.1f}s')
        from CottonOGD.server.orthofinder_files import invalidate_caches
        invalidate_caches()
        self.stdout.write(self.style.SUCCESS(
            f'完成 {done} 个物种，用时 {time.time() - t0:.0f}s。'))
