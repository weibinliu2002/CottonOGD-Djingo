"""GO 注释与富集（纯数据/分析层，无 HTTP/绘图依赖）。

收敛 views/gene_Go.py。
"""
from __future__ import annotations

import logging
from collections import defaultdict

from CottonOGD.models import GeneMaster, GoTerm, gene_go, gene_info
from CottonOGD.server.annotations.common import (
    overlap_count,
    parse_p_value_threshold,
    require_gene_input,
    run_enrichr,
)
from CottonOGD.server.genes.id_resolver import resolve_input_ids

logger = logging.getLogger(__name__)

# GoTerm.namespace -> 前端短码（前端按 BP/MF/CC 过滤）
GO_NAMESPACE_TO_SHORT = {
    'biological_process': 'BP',
    'molecular_function': 'MF',
    'cellular_component': 'CC',
}


def load_go_terms(go_ids) -> dict:
    """批量取 GO 术语信息，返回 {go_id: {name, definition, namespace}}。"""
    terms = {}
    for term in GoTerm.objects.filter(id__in=list(go_ids)).values(
            'id', 'name', 'definition', 'namespace'):
        terms[term['id']] = term
    return terms


def annotation(gene_input: str, genome_id: str = '') -> dict:
    """GO 注释：基因 -> GO 条目 + 三分类计数矩阵（不绘图）。

    Returns:
        {results, gene_list, searched_ids, chart_data:{data,categories}}
    """
    gene_input, gene_list = require_gene_input(gene_input)
    genome_id = str(genome_id or '').strip()

    db_ids = resolve_input_ids(gene_input, genome_id)
    logger.info('GO annotation - 解析到 %d 个 db_id', len(db_ids))

    results = []
    chart_data = {'BP': {}, 'MF': {}, 'CC': {}}
    categories = []
    data = {'BP': [], 'MF': [], 'CC': []}

    if db_ids:
        geneid_map = dict(GeneMaster.objects.filter(id__in=db_ids)
                          .values_list('id', 'geneid'))
        coords = {row['id_id']: row for row in gene_info.objects
                  .filter(id_id__in=db_ids, type='gene')
                  .values('id_id', 'seqid', 'start', 'end')}

        go_rows = (gene_go.objects
                   .filter(id_id__in=db_ids, go_id__isnull=False)
                   .values('id_id', 'go_id_id', 'go_id__name',
                           'go_id__namespace'))
        logger.info('GO annotation - 查询到 %d 条GO数据', len(go_rows))

        for row in go_rows:
            gene_db_id = row['id_id']
            coord = coords.get(gene_db_id, {})
            go_name = row['go_id__name']
            namespace = row['go_id__namespace'] or ''
            go_type_short = GO_NAMESPACE_TO_SHORT.get(namespace, 'Unknown')

            results.append({
                'Chr': coord.get('seqid', ''),
                'Start': coord.get('start', 0),
                'End': coord.get('end', 0),
                'ID': geneid_map.get(gene_db_id, ''),
                'GO_ID': row['go_id_id'],
                'Description': go_name or '',
                'Gene_Ontology': namespace or 'Unknown',
                'dddd': namespace or 'Unknown',
            })
            if go_type_short in chart_data and go_name:
                chart_data[go_type_short][go_name] = \
                    chart_data[go_type_short].get(go_name, 0) + 1

        categories = sorted({r['Description'] for r in results
                             if r['Description']})
        data = {group: [chart_data[group].get(cat, 0) for cat in categories]
                for group in ('BP', 'MF', 'CC')}

    return {
        'results': results,
        'gene_list': gene_list,
        'searched_ids': gene_input,
        # 绘图由前端完成；后端只提供可直接渲染的计数矩阵。
        'chart_data': {'data': data, 'categories': categories},
    }


def enrichment(gene_input: str, genome_id: str = '',
               p_value_threshold=0.05) -> dict:
    """GO 富集（gseapy），背景集合按 genome_id 圈定。"""
    gene_input, _ = require_gene_input(gene_input)
    genome_id = str(genome_id or '').strip()
    threshold = parse_p_value_threshold(p_value_threshold)

    db_ids = resolve_input_ids(gene_input, genome_id)
    logger.info('GO富集分析 - 解析到 %d 个 db_id', len(db_ids))

    enrichment_rows = list(gene_go.objects
                           .filter(id_id__in=db_ids, go_id__isnull=False)
                           .values_list('id_id__geneid', 'go_id_id'))
    total_background_genes = (gene_go.objects
                              .filter(id_id__genome__name=genome_id,
                                      go_id__isnull=False)
                              .values('id_id').distinct().count())
    background_rows = list(gene_go.objects
                           .filter(id_id__genome__name=genome_id,
                                   go_id__isnull=False)
                           .values_list('id_id__geneid', 'go_id_id'))
    logger.info('GO富集分析 - 输入 %d 条 / 背景 %d 条 / 背景基因 %d',
                len(enrichment_rows), len(background_rows),
                total_background_genes)

    input_go_terms = defaultdict(list)
    input_genes = set()
    for gene, go_id in enrichment_rows:
        if go_id:
            go_id = str(go_id).strip()
            if go_id and go_id != '-':
                input_genes.add(gene)
                input_go_terms[go_id].append({'gene': gene})

    total_input_genes = len(input_genes)
    base = {
        'input_gene_count': total_input_genes,
        'background_gene_count': total_background_genes,
        'method': 'Python_gseapy',
    }
    if total_input_genes == 0:
        logger.warning('GO富集分析 - 没有找到输入基因的富集数据')
        return {'results': [], **base, 'input_gene_count': 0}

    go_gene_sets = defaultdict(set)
    for gene, go_id in background_rows:
        if go_id:
            go_id = str(go_id).strip()
            if go_id and go_id != '-':
                go_gene_sets[go_id].add(gene)
    background_genes_list = list({gene for gene, go_id in background_rows
                                  if go_id})

    results_df = run_enrichr(input_genes, go_gene_sets,
                             background_genes_list)
    if results_df is None:
        logger.warning('GO富集分析 - 无有效基因集或 gseapy 无结果')
        return {'results': [], **base}

    go_terms = load_go_terms(row.get('Term', '') for _, row
                             in results_df.iterrows())
    enrichment_results = []
    for _, row in results_df.iterrows():
        go_id = row.get('Term', '')
        term = go_terms.get(go_id) or {}
        overlap_str = str(row.get('Overlap', '0/0'))
        enrichment_results.append({
            'go_id': go_id,
            'description': {
                'name': term.get('name') or go_id,
                'definition': term.get('definition') or '',
            },
            'gene_ratio': overlap_str,
            'bg_ratio': '',
            'rich_factor': row.get('Odds Ratio', 0),
            'fold_enrichment': row.get('Odds Ratio', 0),
            'z_score': 0,
            'p_value': row.get('P-value', 1),
            'corrected_p_value': row.get('Adjusted P-value',
                                         row.get('P-value', 1)),
            'gene_count': overlap_count(overlap_str),
            'genes': str(row.get('Genes', '')).split(';')
                     if row.get('Genes', '') else [],
            'go_type': GO_NAMESPACE_TO_SHORT.get(term.get('namespace'),
                                                 'Unknown'),
        })

    enrichment_results.sort(key=lambda x: x['p_value'])
    filtered = [r for r in enrichment_results
                if r.get('p_value', 1.0) <= threshold]
    logger.info('gseapy GO富集分析结果: %d 条显著富集项', len(filtered))
    return {'results': filtered, **base}