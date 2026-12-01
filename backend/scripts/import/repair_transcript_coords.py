#!/usr/bin/env python
"""补全 transcriptmaster 中缺失的转录本坐标。

背景
----
`backfill_gene_coords.py` 用 gene_assembly 的 mRNA 行回填转录本坐标，
但实测有 9 个物种仍有缺失，原因分三类：

1. **ID 提取错误**：attributes 里除 `ID=` 还有 `original_ID=` 等键，
   旧 SQL 用 SUBSTRING_INDEX(..., 'ID=', -1) 取到了最后一个，导致
   G.turneriD10_NCF_v1.2 等物种整组转录本没匹配上；
2. **GFF 没有 mRNA 行**：G.arboreumA2_DC001_HAU_v1 等只有 gene/exon/CDS，
   需要由 exon 聚合出 min(start)..max(end)；
3. **gene_assembly 导入不全**：G.kirkii_ISU_ISU_v3.0 只导入了 gene 行，
   只能回退读取 data/Genome/gff/{genome}.gff.gz 的 mRNA 行。

本脚本按上述顺序逐级回退，只更新 `chromosome IS NULL` 的行，幂等可重跑。

用法（backend 目录下）
--------------------
    ./venv/bin/python scripts/import/repair_transcript_coords.py \
        --genome G.turneriD10_NCF_v1.2 --genome G.arboreumA2_DC001_HAU_v1

    # 自动扫描所有物种（逐物种 COUNT，较慢）
    ./venv/bin/python scripts/import/repair_transcript_coords.py --detect
"""
from __future__ import annotations

import argparse
import gzip
import os
import sys
import time
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND_DIR))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'mysite.settings')

import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402
from django.db import connection  # noqa: E402

from CottonOGD.models import Species_info  # noqa: E402

connection.ensure_connection()
connection.connection._read_timeout = None

MRNA_SQL = """
UPDATE transcriptmaster t
JOIN gene_assembly ga
  ON ga.id_id = t.id_id
 AND ga.type = 'mRNA'
 AND ga.attributes LIKE 'ID=%%'
 AND t.transcriptid = SUBSTRING_INDEX(
       SUBSTRING(ga.attributes, LOCATE('ID=', ga.attributes) + 3), ';', 1)
SET t.chromosome = ga.seqid,
    t.start = ga.start,
    t.end = ga.end,
    t.strand = ga.strand
WHERE t.genome_id = %s AND t.chromosome IS NULL
"""

EXON_SQL = """
UPDATE transcriptmaster t
JOIN (
  SELECT ga.id_id,
         SUBSTRING_INDEX(
             SUBSTRING(ga.attributes,
                       LOCATE('ID=', ga.attributes) + 3), ';', 1) AS raw_id,
         MIN(ga.start) AS st,
         MAX(ga.end) AS en,
         ANY_VALUE(ga.seqid) AS seqid,
         ANY_VALUE(ga.strand) AS strand
    FROM gene_assembly ga
   WHERE ga.genome_id = %s
     AND ga.type = 'exon'
     AND ga.attributes LIKE 'ID=%%'
   GROUP BY ga.id_id, raw_id
) x
  ON x.id_id = t.id_id
 AND t.transcriptid = SUBSTRING_INDEX(x.raw_id, '_exon_', 1)
SET t.chromosome = x.seqid,
    t.start = x.st,
    t.end = x.en,
    t.strand = x.strand
WHERE t.genome_id = %s AND t.chromosome IS NULL
"""


def _missing(species_id: int) -> int:
    with connection.cursor() as cur:
        cur.execute(
            'SELECT COUNT(*) FROM transcriptmaster '
            'WHERE genome_id = %s AND chromosome IS NULL', [species_id])
        return int(cur.fetchone()[0])


def _run(sql, params) -> int:
    with connection.cursor() as cur:
        cur.execute(sql, params)
        return max(cur.rowcount, 0)


def _gff_mrna_map(genome: str) -> dict[str, tuple]:
    """读取 gff.gz 的 mRNA 行 -> {transcriptid: (seqid,start,end,strand)}。"""
    path = Path(settings.BASE_DIR) / 'data' / 'Genome' / 'gff' / f'{genome}.gff.gz'
    result: dict[str, tuple] = {}
    if not path.is_file():
        return result
    with gzip.open(path, 'rt', encoding='utf-8', errors='replace') as fh:
        for line in fh:
            if line.startswith('#') or not line.strip():
                continue
            fields = line.rstrip('\n').split('\t')
            if len(fields) < 9 or fields[2] != 'mRNA':
                continue
            attrs = fields[8]
            if not attrs.startswith('ID='):
                continue
            tr_id = attrs[3:].split(';', 1)[0].strip()
            if not tr_id:
                continue
            try:
                start, end = int(fields[3]), int(fields[4])
            except ValueError:
                continue
            result[tr_id] = (fields[0], start, end, fields[6] or '.')
    return result


def _fill_from_gff(genome: str, species_id: int) -> int:
    """用 gff.gz 的 mRNA 行回填。先灌临时表再一次 JOIN UPDATE，避免逐条往返。"""
    mapping = _gff_mrna_map(genome)
    if not mapping:
        return 0
    with connection.cursor() as cur:
        cur.execute(
            'CREATE TEMPORARY TABLE tmp_tr_coords ('
            ' genome_id INT NOT NULL, transcriptid VARCHAR(200) NOT NULL,'
            ' chromosome VARCHAR(100), start INT, end INT, strand VARCHAR(10),'
            ' KEY tr_coord_idx (genome_id, transcriptid))')
        batch = []
        for tr_id, (seqid, start, end, strand) in mapping.items():
            batch.append((species_id, tr_id, seqid, start, end, strand))
            if len(batch) >= 5000:
                cur.executemany(
                    'INSERT INTO tmp_tr_coords VALUES (%s,%s,%s,%s,%s,%s)',
                    batch)
                batch = []
        if batch:
            cur.executemany(
                'INSERT INTO tmp_tr_coords VALUES (%s,%s,%s,%s,%s,%s)', batch)
        cur.execute(
            'UPDATE transcriptmaster t '
            'JOIN tmp_tr_coords x ON x.genome_id = t.genome_id '
            ' AND x.transcriptid = t.transcriptid '
            'SET t.chromosome = x.chromosome, t.start = x.start, '
            '    t.end = x.end, t.strand = x.strand '
            'WHERE t.genome_id = %s AND t.chromosome IS NULL', [species_id])
        updated = max(cur.rowcount, 0)
        cur.execute('DROP TEMPORARY TABLE tmp_tr_coords')
    return updated


def repair(genome: str) -> None:
    species = Species_info.objects.filter(name=genome).first()
    if species is None:
        print(f'[{genome}] 物种不存在，跳过')
        return
    species_id = species.id
    before = _missing(species_id)
    if not before:
        print(f'[{genome}] 无缺失，跳过')
        return
    started = time.time()
    print(f'[{genome}] 缺失 {before} 条，开始修复', flush=True)

    n = _run(MRNA_SQL, [species_id])
    print(f'  mRNA 行回填 {n} 条，剩余 {_missing(species_id)}', flush=True)

    if _missing(species_id):
        n = _run(EXON_SQL, [species_id, species_id])
        print(f'  exon 聚合回填 {n} 条，剩余 {_missing(species_id)}', flush=True)

    if _missing(species_id):
        n = _fill_from_gff(genome, species_id)
        print(f'  GFF mRNA 回填 {n} 条，剩余 {_missing(species_id)}', flush=True)

    print(f'[{genome}] 完成，耗时 {time.time() - started:.0f}s', flush=True)


def detect_genomes() -> list[str]:
    """逐物种统计缺失行（用 genome 索引，避免全表扫描）。"""
    bad = []
    for species in Species_info.objects.only('id', 'name').order_by('id'):
        if _missing(species.id):
            bad.append(species.name)
    return bad


def main() -> int:
    parser = argparse.ArgumentParser(description='补全转录本坐标')
    parser.add_argument('--genome', action='append', default=[],
                        help='要修复的物种名，可重复')
    parser.add_argument('--detect', action='store_true',
                        help='先逐物种扫描存在缺失坐标的物种')
    args = parser.parse_args()

    genomes = list(args.genome)
    if args.detect:
        genomes = detect_genomes()
        print(f'检测到 {len(genomes)} 个物种存在缺失：{genomes}', flush=True)
    if not genomes:
        parser.error('请提供 --genome 或 --detect')
    for genome in genomes:
        repair(genome)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
