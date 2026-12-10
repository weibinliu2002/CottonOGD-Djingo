"""基因/转录本坐标查询（genemaster / transcriptmaster）。

坐标已由迁移 0067 写入两张主表（当时的回填脚本 backfill_gene_coords.py 已完成
使命并删除），因此区间检索、基因分布、ID 转换、引物模板等场景不再解析 GFF，直接走
`(genome, chromosome, start)` 复合索引查询即可。

说明：基因详情/摘要里的 ``gene_info_result`` / ``gff_data`` 仍由
``server.files.gff_tabix`` 从 GFF 读取完整特征（gene/mRNA/CDS/exon）。

同时负责把 ``genemaster.genome_id``（species.id，数字）在 server 层
解析回物种名，对外响应保持 ``genome_id = <species.name>`` 不变。

坐标约定：genemaster/transcriptmaster 存的是 GFF 原始值，
**1-based inclusive**，与对外接口一致。
"""
from __future__ import annotations

from CottonOGD.models import GeneMaster

# 区间检索/分布统计需要的列
_REGION_FIELDS = ('id', 'geneid', 'alias', 'chromosome', 'start', 'end',
                  'strand')


def _clean_ids(db_ids) -> list[int]:
    """去重后的整数 db_id 列表；非法值忽略。"""
    out: list[int] = []
    for item in db_ids or []:
        try:
            out.append(int(item))
        except (TypeError, ValueError):
            continue
    return list(dict.fromkeys(out))


def _strand(value) -> str:
    return value or '.'


def _has_coords(row: dict) -> bool:
    return (bool(row.get('chromosome'))
            and row.get('start') is not None
            and row.get('end') is not None)


# ---------------------------------------------------------------------------
# 单基因坐标
# ---------------------------------------------------------------------------
def fetch_gene_coords(genome: str, geneid: str):
    """genome + geneid -> (seqid, start, end, strand)；找不到返回 None。

    先精确匹配；未命中时再去掉版本后缀重试（兼容外部带 ``.1`` 的 ID）。
    """
    geneid = str(geneid or '').strip()
    if not genome or not geneid:
        return None
    candidates = [geneid]
    cleaned = geneid.rsplit('.', 1)[0] if '.' in geneid else None
    if cleaned and cleaned != geneid:
        candidates.append(cleaned)
    for candidate in candidates:
        row = (GeneMaster.objects
               .filter(genome__name=genome, geneid=candidate)
               .values('chromosome', 'start', 'end', 'strand')
               .first())
        if row is None:
            continue
        if not _has_coords(row):
            return None
        return (row['chromosome'], row['start'], row['end'],
                _strand(row['strand']))
    return None


def gene_coords_by_db_ids(db_ids) -> dict:
    """db_id 批量取基因坐标。

    Returns:
        {db_id: {'seqid', 'start', 'end', 'strand', 'geneid', 'genome'}}
        ``genome`` 为物种名（不是 species.id）。无坐标的基因不出现在结果里。
    """
    ids = _clean_ids(db_ids)
    if not ids:
        return {}
    rows = GeneMaster.objects.filter(id__in=ids).values(
        'id', 'geneid', 'chromosome', 'start', 'end', 'strand',
        'genome__name')
    coords: dict[int, dict] = {}
    for row in rows:
        if not _has_coords(row):
            continue
        coords[row['id']] = {
            'seqid': row['chromosome'],
            'start': row['start'],
            'end': row['end'],
            'strand': _strand(row['strand']),
            'geneid': row['geneid'],
            'genome': row['genome__name'],
        }
    return coords


# ---------------------------------------------------------------------------
# 区间检索 / 基因分布
# ---------------------------------------------------------------------------
def genes_in_region(genome: str, seqid: str, start: int,
                    end: int) -> list[dict]:
    """单基因组内与 [start, end]（1-based inclusive）重叠的基因。

    走 ``genemaster_region_idx (genome, chromosome, start)``，返回按起点
    排序的列表；``seqid/start/end/strand`` 已换成坐标列。
    """
    rows = (GeneMaster.objects
            .filter(genome__name=genome, chromosome=seqid,
                    start__lte=end, end__gte=start)
            .order_by('start', 'end', 'id')
            .values(*_REGION_FIELDS))
    return [_region_row(row) for row in rows]


def genes_in_region_all(seqid: str, start: int, end: int,
                        genome: str | None = None) -> list[dict]:
    """跨基因组区间检索（genome 为空时查全部物种）。

    无 genome 条件时走 ``genemaster_chrom_start_idx (chromosome, start)``；
    返回行额外带 ``genome_name``（species.name），供调用方直接对外输出。
    """
    qs = (GeneMaster.objects
          .filter(chromosome=seqid, start__lte=end, end__gte=start))
    if genome:
        qs = qs.filter(genome__name=genome)
    rows = qs.order_by('genome_id', 'start', 'end', 'id').values(
        *_REGION_FIELDS, 'genome__name')
    return [_region_row(row) for row in rows]


def list_gene_rows(genome: str) -> list[dict]:
    """该基因组全部有坐标的基因（基因分布统计用）。"""
    rows = (GeneMaster.objects
            .filter(genome__name=genome, chromosome__isnull=False)
            .order_by('chromosome', 'start', 'id')
            .values(*_REGION_FIELDS))
    return [_region_row(row) for row in rows]


def _region_row(row: dict) -> dict:
    return {
        'id': row['id'],
        'geneid': row['geneid'],
        'alias': row.get('alias') or '',
        'seqid': row['chromosome'],
        'start': row['start'],
        'end': row['end'],
        'strand': _strand(row['strand']),
        'genome_name': row.get('genome__name') or '',
    }
