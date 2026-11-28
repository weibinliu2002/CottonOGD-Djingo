"""基因组坐标相关查询服务（区域检索 / 基因分布）。

收敛 views/genome_api.py，修正旧实现对已删除 ORM 字段 geneid_id 的引用：
基因 ID 统一经 GeneMaster 映射到 db_id（gene_info.id_id）。
"""
from __future__ import annotations

import logging
import re

from CottonOGD.common.errors import InvalidValueError, NotFoundError, ValidationError
from CottonOGD.common.ids import split_ids
from CottonOGD.models import GeneMaster, Species_info, gene_info
from CottonOGD.server.genes.id_resolver import normalize_input_id

logger = logging.getLogger(__name__)

_REGION_RE = re.compile(r'^([^:]+):(\d+)-(\d+)$')


def require_genome(name: str):
    genome = name.strip() if isinstance(name, str) else ''
    if not genome:
        raise ValidationError('genome is required')
    if not Species_info.objects.filter(name=genome).exists():
        raise NotFoundError(f'genome not found: {genome!r}')
    return genome


def _geneid_map(db_ids: list[int]) -> dict[int, str]:
    if not db_ids:
        return {}
    rows = GeneMaster.objects.filter(id__in=db_ids).values_list('id', 'geneid')
    return dict(rows)


def search_by_location(genome: str, region: str) -> dict:
    """POST /v1/genome/location/ — 检索与区域重叠的基因（type='gene'）。"""
    genome = require_genome(genome)
    region = (region or '').strip()
    if not region:
        raise ValidationError('region is required')

    match = _REGION_RE.match(region)
    if not match:
        raise InvalidValueError(
            "invalid region format; expected 'chr:start-end'")
    seqid = match.group(1)
    start, end = int(match.group(2)), int(match.group(3))
    if start < 1 or end < start:
        raise InvalidValueError('invalid region: require 1 <= start <= end')

    rows = list(gene_info.objects.filter(
        genome__name=genome,
        seqid=seqid,
        start__lte=end,
        end__gte=start,
        type='gene',
    ).values('id_id', 'seqid', 'start', 'end', 'strand', 'type')
        .order_by('start'))

    geneids = _geneid_map([row['id_id'] for row in rows])
    genes = [{
        'geneid_id': geneids.get(row['id_id'], ''),
        'seqid': row['seqid'],
        'start': row['start'],
        'end': row['end'],
        'strand': row['strand'],
        'type': row['type'],
        'id_id': row['id_id'],
    } for row in rows]

    return {'region': region, 'genome': genome, 'genes': genes,
            'count': len(genes)}


def gene_distribution(genome: str, gene_ids=None) -> dict:
    """POST /v1/genome/distribution/ — 基因在染色体上的分布。

    gene_ids 为空时统计全基因组基因。
    """
    genome = require_genome(genome)
    raw_ids = split_ids(gene_ids)

    if raw_ids:
        normalized = list(dict.fromkeys(
            normalize_input_id(gid) for gid in raw_ids))
        db_ids = list(GeneMaster.objects.filter(
            geneid__in=normalized, genome__name=genome,
        ).values_list('id', flat=True))
        rows = list(gene_info.objects.filter(
            id_id__in=db_ids, type='gene',
        ).values('id_id', 'seqid', 'start', 'end', 'strand'))
        geneids = _geneid_map(db_ids)
    else:
        rows = list(gene_info.objects.filter(
            genome__name=genome, type='gene',
        ).values('id_id', 'seqid', 'start', 'end', 'strand'))
        geneids = dict(GeneMaster.objects.filter(
            genome__name=genome).values_list('id', 'geneid'))

    chr_distribution: dict[str, int] = {}
    gene_locations = []
    for row in rows:
        chr_name = row['seqid'] or 'unknown'
        chr_distribution[chr_name] = chr_distribution.get(chr_name, 0) + 1
        gene_locations.append({
            'gene_id': geneids.get(row['id_id'], ''),
            'chr': chr_name,
            'start': row['start'],
            'end': row['end'],
            'strand': row['strand'],
        })

    return {
        'genome': genome,
        'chr_distribution': chr_distribution,
        'gene_locations': gene_locations,
        'total_genes': len(gene_locations),
    }