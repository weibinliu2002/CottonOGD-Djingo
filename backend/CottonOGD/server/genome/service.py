"""基因组坐标相关查询服务（区域检索 / 基因分布）。

收敛 views/genome_api.py。基因坐标直接来自 genemaster 的坐标列
（server.genes.locations），不解析 GFF。
"""
from __future__ import annotations

import logging
import re

from CottonOGD.common.errors import InvalidValueError, NotFoundError, ValidationError
from CottonOGD.common.ids import split_ids
from CottonOGD.models import Species_info
from CottonOGD.server.genes.id_resolver import normalize_input_id
from CottonOGD.server.genes.locations import (
    genes_in_region,
    list_gene_rows,
)

logger = logging.getLogger(__name__)

_REGION_RE = re.compile(r'^([^:]+):(\d+)-(\d+)$')


def require_genome(name: str):
    genome = name.strip() if isinstance(name, str) else ''
    if not genome:
        raise ValidationError('genome is required')
    if not Species_info.objects.filter(name=genome).exists():
        raise NotFoundError(f'genome not found: {genome!r}')
    return genome


def search_by_location(genome: str, region: str) -> dict:
    """POST /v1/genome/location/ — 检索与区域重叠的基因。

    直接查 genemaster 坐标列（genome + chromosome + start 复合索引）。
    """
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

    rows = genes_in_region(genome, seqid, start, end)
    genes = [{
        'geneid_id': row['geneid'],
        'seqid': row['seqid'],
        'start': row['start'],
        'end': row['end'],
        'strand': row['strand'],
        'type': 'gene',
        'id_id': row['id'],
    } for row in rows]

    return {'region': region, 'genome': genome, 'genes': genes,
            'count': len(genes)}


def gene_distribution(genome: str, gene_ids=None) -> dict:
    """POST /v1/genome/distribution/ — 基因在染色体上的分布。

    基因坐标来自 genemaster 坐标列；gene_ids 为空时统计全基因组基因。
    """
    genome = require_genome(genome)
    raw_ids = split_ids(gene_ids)

    rows = list_gene_rows(genome)
    if raw_ids:
        wanted = {normalize_input_id(gid) for gid in raw_ids}
        rows = [row for row in rows
                if normalize_input_id(row.get('geneid') or '') in wanted]

    chr_distribution: dict[str, int] = {}
    gene_locations = []
    for row in rows:
        chr_name = row.get('seqid') or 'unknown'
        chr_distribution[chr_name] = chr_distribution.get(chr_name, 0) + 1
        gene_locations.append({
            'gene_id': row.get('geneid') or '',
            'chr': chr_name,
            'start': row.get('start', 0),
            'end': row.get('end', 0),
            'strand': row.get('strand') or '.',
        })

    return {
        'genome': genome,
        'chr_distribution': chr_distribution,
        'gene_locations': gene_locations,
        'total_genes': len(gene_locations),
    }