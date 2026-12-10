"""
构建 OrthoFinder 直系同源索引（数据源：<ORTHOFINDER_RESULTS_DIR>/Orthogroups/Orthogroups.tsv）。

把约 290 万条「基因↔直系同源组(OG)」成员关系导入 MySQL：
  - orthofinder_orthogroup  (OG 元数据)
  - orthofinder_og_gene     (核心成员表，含 species FK -> Species_info.name)

物种列已 100% 对齐 Species_info.name（前置校验，缺失即报错）。
基因 id 即 TranscriptMaster.transcriptid，查询时再按需 join 到 GeneMaster。

用法：
  python manage.py build_orthofinder_index            # 清空后全量重建
  python manage.py build_orthofinder_index --results-dir /path/to/Results_xxx
  python manage.py build_orthofinder_index --append   # 不清空，幂等 upsert（靠唯一约束跳过重复）

性能：分块 bulk_create，2.9M 行约 1~3 分钟。
"""
from __future__ import annotations

import os
import tempfile
import time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

LOAD_SQL = (
    "LOAD DATA LOCAL INFILE %s INTO TABLE orthofinder_og_gene "
    "CHARACTER SET utf8mb4 "
    "FIELDS TERMINATED BY '\\t' LINES TERMINATED BY '\\n' "
    "(@og_code, @species, @geneid) "
    "SET og_code=@og_code, species=@species, geneid=@geneid"
)

BATCH = 50_000  # 每批写入行数


class Command(BaseCommand):
    help = '构建 OrthoFinder 直系同源索引（OG 元数据 + 基因成员表）。'

    def add_arguments(self, parser):
        parser.add_argument(
            '--results-dir', default=None,
            help='OrthoFinder 结果目录（含 Orthogroups/ 子目录）。'
                 '默认取 settings.ORTHOFINDER_RESULTS_DIR。')
        parser.add_argument(
            '--append', action='store_true',
            help='不清空旧数据，依赖唯一约束跳过重复行（用于增量）。')
        parser.add_argument(
            '--batch-size', type=int, default=BATCH,
            help='每批 bulk_create 行数（默认 50000）。')
        parser.add_argument(
            '--import-method', choices=('auto', 'load', 'orm'), default='auto',
            help='auto（默认）：MySQL 用 LOAD DATA LOCAL INFILE，其他用 ORM；'
                 'load 强制 LOAD DATA；orm 强制 bulk_create。')
        parser.add_argument(
            '--tmp-dir', default=None,
            help='LOAD DATA 临时文件目录（默认系统临时目录，需有数百 MB 空间）。')
        parser.add_argument(
            '--load-part-rows', type=int, default=2_000_000,
            help='每个临时文件行数（默认 200 万，便于观察进度）。')

    def handle(self, *args, **options):
        from CottonOGD.models import (
            Species_info, OrthofinderOrthogroup, OrthofinderOgGene,
        )

        results_dir = options['results_dir'] or getattr(
            settings, 'ORTHOFINDER_RESULTS_DIR', None)
        if not results_dir:
            raise CommandError('未配置 ORTHOFINDER_RESULTS_DIR，请用 --results-dir 指定。')
        results_dir = os.path.abspath(results_dir)

        tsv_path = os.path.join(results_dir, 'Orthogroups', 'Orthogroups.tsv')
        if not os.path.isfile(tsv_path):
            alt = os.path.join(results_dir, 'Orthogroups', 'Orthogroups.txt')
            if os.path.isfile(alt):
                tsv_path = alt
            else:
                raise CommandError(f'找不到 Orthogroups.tsv：{tsv_path}')

        batch_size = max(1, options['batch_size'])
        self.stdout.write(f'数据源：{tsv_path}')

        # ---- 1) 读表头，校验物种列 ----
        with open(tsv_path, 'r', encoding='utf-8') as fh:
            header = fh.readline().rstrip('\n').split('\t')
        if not header or header[0] != 'Orthogroup':
            raise CommandError('表头首列应为 Orthogroup。')
        species_cols = header[1:]
        self.stdout.write(f'检测到 {len(species_cols)} 个物种列。')

        existing = set(Species_info.objects.values_list('name', flat=True))
        missing = [s for s in species_cols if s not in existing]
        if missing:
            raise CommandError(
                f'{len(missing)} 个物种列不在 Species_info 表中（前 10 个）：'
                f'{missing[:10]}')
        n_species = len(species_cols)

        # ---- 2) 清空旧数据（除非 --append）----
        # 用 TRUNCATE 而不是 ORM delete：旧表数百万行，DELETE 会逐行加锁并
        # 触发连接 read_timeout（本机 60s）。TRUNCATE 是一次性重置，毫秒级。
        if not options['append']:
            self.stdout.write('清空旧索引 orthofinder_og_gene / orthofinder_orthogroup ...')
            from django.db import connection
            with connection.cursor() as cur:
                cur.execute('TRUNCATE TABLE orthofinder_og_gene')
                cur.execute('TRUNCATE TABLE orthofinder_orthogroup')

        # ---- 3) 逐行解析；MySQL 用 LOAD DATA，其他库用 bulk_create ----
        use_load = options['import_method'] in ('auto', 'load')
        if use_load:
            from django.db import connection
            use_load = connection.vendor == 'mysql'
            if options['import_method'] == 'load' and not use_load:
                raise CommandError('--import-method load 仅适用于 MySQL')
        if use_load:
            tmp_dir = options['tmp_dir'] or tempfile.gettempdir()
            os.makedirs(tmp_dir, exist_ok=True)
            part_rows = max(1, options['load_part_rows'])
            staging_parts: list[str] = []
            out = None

            def open_part():
                fd, path = tempfile.mkstemp(
                    prefix='orthofinder_og_', suffix='.tsv', dir=tmp_dir)
                nonlocal out
                out = os.fdopen(fd, 'w', encoding='utf-8', newline='')
                return path, 0

            part_path, rows_in_part = open_part()
        else:
            og_gene_rows: list[OrthofinderOgGene] = []

        og_stats: dict[str, list] = {}  # og_code -> [gene_count, species_count]
        n_genes = 0
        n_ogs = 0
        t0 = time.time()

        with open(tsv_path, 'r', encoding='utf-8') as fh:
            fh.readline()  # 跳过表头
            for line in fh:
                line = line.rstrip('\n')
                if not line:
                    continue
                parts = line.split('\t')
                og_code = parts[0].strip()
                if not og_code:
                    continue
                n_ogs += 1
                gcount = 0
                scount = 0
                for idx, col in enumerate(parts[1:], start=1):
                    if not col.strip():
                        continue
                    species = species_cols[idx - 1]
                    scount += 1
                    for gid in col.split(','):
                        gid = gid.strip()
                        if not gid:
                            continue
                        gcount += 1
                        n_genes += 1
                        if use_load:
                            out.write(f'{og_code}\t{species}\t{gid}\n')
                            rows_in_part += 1
                            if rows_in_part >= part_rows:
                                out.close()
                                staging_parts.append(part_path)
                                part_path, rows_in_part = open_part()
                        else:
                            og_gene_rows.append(OrthofinderOgGene(
                                og_code=og_code, species_id=species, geneid=gid))
                            if len(og_gene_rows) >= batch_size:
                                self._flush(OrthofinderOgGene, og_gene_rows)
                                og_gene_rows = []
                stats = og_stats.get(og_code)
                if stats is None:
                    og_stats[og_code] = [gcount, scount]
                else:
                    stats[0] += gcount
                    stats[1] += scount

                if n_ogs % 5000 == 0:
                    self._progress(n_ogs, n_genes, t0)

        if use_load:
            out.close()
            if rows_in_part:
                staging_parts.append(part_path)
            elif os.path.exists(part_path):
                os.remove(part_path)
            self.stdout.write(
                f'解析完成：{n_genes:,} 行，分 {len(staging_parts)} 个临时文件；'
                f'开始 LOAD DATA LOCAL INFILE ...')
            self._load_parts(staging_parts)
            for path in staging_parts:
                try:
                    os.remove(path)
                except OSError:
                    pass
        elif og_gene_rows:
            self._flush(OrthofinderOgGene, og_gene_rows)
            og_gene_rows = []

        # ---- 4) 写入 OG 元数据 ----
        self.stdout.write(f'写入 OG 元数据（{len(og_stats):,} 个）...')
        og_objs = [
            OrthofinderOrthogroup(
                og_code=og, gene_count=s[0], species_count=s[1],
                # 严格单拷贝：所有物种都出现，且每个物种恰好 1 个基因。
                # 旧实现只判断 species_count == n_species，会把“全物种出现但存在
                # 多拷贝”的 OG 误标为单拷贝（当前 258 物种数据应为 0 个）。
                is_single_copy=(s[1] == n_species and s[0] == n_species),
            )
            for og, s in og_stats.items()
        ]
        for i in range(0, len(og_objs), batch_size):
            OrthofinderOrthogroup.objects.bulk_create(
                og_objs[i:i + batch_size], ignore_conflicts=True)

        from CottonOGD.server.orthofinder_files import invalidate_caches
        invalidate_caches()

        elapsed = time.time() - t0
        self.stdout.write(self.style.SUCCESS(
            f'完成：OG={n_ogs:,}  基因关系={n_genes:,}  '
            f'用时 {elapsed:,.0f}s'))

    # ---------- helpers ----------
    def _load_parts(self, paths):
        """用独立连接执行 LOAD DATA（长超时，避免 60s read_timeout 中断）。"""
        import pymysql
        cfg = settings.DATABASES['default']
        conn = pymysql.connect(
            host=cfg['HOST'], user=cfg['USER'], password=cfg['PASSWORD'],
            database=cfg['NAME'], port=int(cfg['PORT']),
            charset='utf8mb4', local_infile=True, autocommit=True,
            connect_timeout=15, read_timeout=7200, write_timeout=7200,
        )
        try:
            with conn.cursor() as cur:
                for i, path in enumerate(paths, 1):
                    t0 = time.time()
                    cur.execute(LOAD_SQL, [path])
                    self.stdout.write(
                        f'  LOAD DATA [{i}/{len(paths)}] '
                        f'{cur.rowcount:,} 行，{time.time() - t0:.1f}s')
        finally:
            conn.close()

    @staticmethod
    def _flush(model, rows):
        model.objects.bulk_create(rows, ignore_conflicts=True)

    def _progress(self, n_ogs, n_genes, t0):
        elapsed = time.time() - t0
        rate = n_genes / elapsed if elapsed else 0
        self.stdout.write(
            f'    进度 OG={n_ogs:,}  基因关系={n_genes:,}  '
            f'用时 {elapsed:,.0f}s 速率 {rate:,.0f} 行/s')
