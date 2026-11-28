"""LLM 工具：基因检索（关键词 + 基因组区间）。"""
from __future__ import annotations

from typing import Annotated

from CottonOGD.common.tooling import tool
from CottonOGD.server.ai.utils import resolve_genome
from CottonOGD.server.search import service


@tool(domain='search', name='search_gene', max_result_chars=8000)
def search_gene(
    query: Annotated[str, '基因关键词或基因 ID；区间检索时留空'] = '',
    genome: Annotated[str, '限定基因组（物种名，可部分匹配，留空查全部）'] = '',
    chrom: Annotated[str, '染色体/序列名，如 A01；区间检索时必填'] = '',
    start: Annotated[int | None, '区间起点（1-based，含）'] = None,
    end: Annotated[int | None, '区间终点（1-based，含）'] = None,
    limit: Annotated[int, '返回数量，默认 10，最大 50'] = 10,
) -> dict:
    """按关键词或基因组区间（chrom+start+end）搜索基因，返回 gene_id/genome/db_id。"""
    limit = max(1, min(int(limit or 10), 50))
    genome_id = resolve_genome(genome)

    if chrom and start is not None and end is not None:
        result = service.search_genes_by_region(
            chrom=chrom, start=start, end=end, genome_id=genome_id,
            limit=limit, offset=0)
    else:
        query = str(query or '').strip()
        if not query:
            raise ValueError('query 或 chrom+start+end 至少提供一种')
        result = service.search_genes(query, limit=limit, offset=0,
                                      genome_id=genome_id)

    return {
        'total': result.get('total', 0),
        'match_type': 'region' if result.get('region') else 'gene',
        'region': result.get('region'),
        'results': [{
            'gene_id': hit.get('geneid', ''),
            'genome': hit.get('genome_id', ''),
            'db_id': hit.get('id', ''),
            'alias': hit.get('alias', ''),
            'chr': hit.get('chr'),
            'start': hit.get('start'),
            'end': hit.get('end'),
            'strand': hit.get('strand'),
        } for hit in result.get('results', [])],
    }
