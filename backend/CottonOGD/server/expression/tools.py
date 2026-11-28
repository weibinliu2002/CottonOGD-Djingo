"""LLM 工具：基因表达摘要。"""
from __future__ import annotations

from typing import Annotated

from CottonOGD.common.tooling import tool
from CottonOGD.models import gene_expression
from CottonOGD.server.genes import id_resolver


@tool(domain='expression', name='gene_expression_summary', max_result_chars=8000)
def gene_expression_summary(
    gene_id: Annotated[str, '基因 ID'],
    genome_id: Annotated[str, '基因组名（可选）'] = '',
    max_tissues: Annotated[int, '最多返回组织数，默认 20'] = 20,
) -> dict:
    """汇总基因在各组织的表达量（均值/最大值），用于快速回答表达模式问题。"""
    db_ids = id_resolver.resolve_input_ids(str(gene_id or ''), genome_id or None)
    if not db_ids:
        return {'gene_id': gene_id, 'results': [], 'hint': '基因未找到'}
    rows = list(gene_expression.objects.filter(id_id__in=db_ids).values(
        'geneid', 'tissue', 'stage', 'value'))
    by_gene: dict[str, dict] = {}
    for row in rows:
        gene = by_gene.setdefault(row['geneid'], {})
        key = row['tissue'] or 'Unknown'
        gene.setdefault(key, []).append(float(row['value'] or 0))
    results = []
    for geneid, tissues in by_gene.items():
        summarised = [
            {'tissue': tissue,
             'mean': round(sum(values) / len(values), 4),
             'max': round(max(values), 4)}
            for tissue, values in tissues.items()
        ]
        summarised.sort(key=lambda item: item['max'], reverse=True)
        results.append({'gene_id': geneid,
                        'tissues': summarised[:max_tissues]})
    return {'gene_id': gene_id, 'count': len(results), 'results': results}
