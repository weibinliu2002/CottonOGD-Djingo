"""KEGG 注释与富集（纯数据/分析层，无 HTTP/绘图依赖）。

收敛 views/gene_Kegg.py。
"""
from __future__ import annotations

import logging
from collections import defaultdict

from CottonOGD.models import (
    GeneMaster,
    KOTerm,
    PathwayEnzyme,
    gene_info,
    gene_kegg,
)
from CottonOGD.server.annotations.common import (
    overlap_count,
    parse_p_value_threshold,
    require_gene_input,
    run_enrichr,
)
from CottonOGD.server.genes.id_resolver import resolve_input_ids

logger = logging.getLogger(__name__)


def _ko_pathway_map() -> dict:
    """KO -> 通路信息列表（与旧 SQL 的 pathway_enzyme 联结语义一致）。"""
    rows = (PathwayEnzyme.objects
            .select_related('pathway', 'pathway__category')
            .values('enzyme_id', 'pathway__name', 'pathway__full_name',
                    'pathway__category_id', 'pathway__category__name'))
    mapping = defaultdict(list)
    for row in rows:
        mapping[row['enzyme_id']].append(row)
    return mapping


def annotation(gene_input: str, genome_id: str = '') -> dict:
    """KEGG 注释：基因 -> KO + 通路信息 + 分布计数（不绘图）。"""
    gene_input, gene_list = require_gene_input(gene_input)
    genome_id = str(genome_id or '').strip()
    logger.info('KEGG注释 - gene_input=%r genome_id=%r', gene_input, genome_id)

    db_ids = resolve_input_ids(gene_input, genome_id)
    logger.info('KEGG注释 - 解析到 %d 个 db_id', len(db_ids))

    results = []
    chart_data = {}
    categories = []
    chart_data_raw = defaultdict(lambda: defaultdict(int))

    if db_ids:
        geneid_map = dict(GeneMaster.objects.filter(id__in=db_ids)
                          .values_list('id', 'geneid'))
        coords = {row['id_id']: row for row in gene_info.objects
                  .filter(id_id__in=db_ids, type='gene')
                  .values('id_id', 'seqid', 'start', 'end')}
        ko_pathway = _ko_pathway_map()

        gk_rows = (gene_kegg.objects
                   .filter(id_id__in=db_ids)
                   .values('id_id', 'kegg_id', 'kegg_id__name',
                           'kegg_id__full_name'))
        logger.info('KEGG annotation - 查询到 %d 条数据', len(gk_rows))

        for row in gk_rows:
            gene_db_id = row['id_id']
            coord = coords.get(gene_db_id, {})
            pathways = ko_pathway.get(row['kegg_id']) or [{}]
            for pw in pathways:
                kegg_id = row['kegg_id']
                if not kegg_id:
                    continue
                pathway_name = pw.get('pathway__name') or ''
                results.append({
                    'Chr': coord.get('seqid', ''),
                    'Start': coord.get('start', 0),
                    'End': coord.get('end', 0),
                    'ID': geneid_map.get(gene_db_id, ''),
                    'KEGG_ID': kegg_id,
                    'Description': row['kegg_id__name'] or '',
                    'Type': '',
                    'Pathway': pathway_name,
                    'Pathway_Full': pw.get('pathway__full_name') or '',
                    'Category_ID': pw.get('pathway__category_id') or '',
                    'Category_Name': pw.get('pathway__category__name') or '',
                })
                chart_data_raw['Pathway'][pathway_name] += 1

        categories = sorted({r['Description'] for r in results
                             if r['Description']})
        chart_data = {
            kegg_type: {'labels': list(counts.keys()),
                        'values': list(counts.values())}
            for kegg_type, counts in chart_data_raw.items()
        }

    return {
        'results': results,
        'gene_list': gene_list,
        'searched_ids': gene_input,
        # 绘图由前端完成；后端只提供可直接渲染的计数矩阵。
        'chart_data': {'categories': categories, 'data': chart_data},
    }


def enrichment(gene_input: str, genome_id: str = '',
               p_value_threshold=0.05) -> dict:
    """KEGG 富集（gseapy），背景集合按 genome_id 圈定。"""
    gene_input, _ = require_gene_input(gene_input)
    genome_id = str(genome_id or '').strip()
    threshold = parse_p_value_threshold(p_value_threshold)
    logger.info('KEGG富集分析 - gene_input=%r genome_id=%r', gene_input,
                genome_id)

    db_ids = resolve_input_ids(gene_input, genome_id)
    logger.info('KEGG富集分析 - 解析到 %d 个 db_id', len(db_ids))

    gene_kegg_data = list(gene_kegg.objects
                          .filter(id_id__in=db_ids, kegg_id__isnull=False)
                          .values_list('id_id', 'kegg_id'))
    background_kegg_data = list(
        gene_kegg.objects
        .filter(id_id__genome__name=genome_id, kegg_id__isnull=False)
        .values_list('id_id', 'kegg_id'))

    involved_ids = ({gid for gid, _ in gene_kegg_data}
                    | {gid for gid, _ in background_kegg_data})
    geneid_map = dict(GeneMaster.objects.filter(id__in=involved_ids)
                      .values_list('id', 'geneid'))

    ko_pathway = _ko_pathway_map()
    kegg_info = {}
    for row in KOTerm.objects.values('ko_id', 'name', 'full_name'):
        pw = (ko_pathway.get(row['ko_id']) or [{}])[0]
        kegg_info[row['ko_id']] = {
            'name': row['name'] or '',
            'full_name': row['full_name'] or '',
            'pathway_name': pw.get('pathway__name') or '',
            'pathway_full_name': pw.get('pathway__full_name') or '',
            'category_id': pw.get('pathway__category_id') or '',
            'category_name': pw.get('pathway__category__name') or '',
        }

    input_genes = set()
    for gene_db_id, kegg_id in gene_kegg_data:
        input_genes.add(geneid_map.get(gene_db_id, str(gene_db_id)))

    total_input_genes = len(input_genes)
    total_background_genes = len({row[0] for row in background_kegg_data})
    base = {
        'input_gene_count': total_input_genes,
        'background_gene_count': total_background_genes,
        'method': 'Python_gseapy',
    }
    if total_input_genes == 0:
        return {'results': [], **base, 'input_gene_count': 0}

    kegg_gene_sets = defaultdict(set)
    for gene_db_id, kegg_id in background_kegg_data:
        if kegg_id and gene_db_id in geneid_map:
            kegg_gene_sets[kegg_id].add(geneid_map[gene_db_id])
    background_genes_list = list({geneid_map[gid]
                                  for gid, _ in background_kegg_data
                                  if gid in geneid_map})

    results_df = run_enrichr(input_genes, kegg_gene_sets,
                             background_genes_list)
    if results_df is None:
        logger.warning('KEGG富集分析 - 无有效基因集或 gseapy 无结果')
        return {'results': [], **base}

    enrichment_results = []
    for _, row in results_df.iterrows():
        kegg_id = row.get('Term', '')
        kegg = kegg_info.get(kegg_id, {})
        overlap_str = str(row.get('Overlap', '0/0'))
        enrichment_results.append({
            'pathway_id': kegg_id,
            'description': {
                'name': kegg.get('name', kegg_id),
                'definition': kegg.get('full_name', ''),
            },
            'gene_ratio': overlap_str,
            'bg_ratio': '',
            'rich_factor': row.get('Odds Ratio', 0),
            'fold_enrichment': row.get('Odds Ratio', 0),
            'p_value': row.get('P-value', 1),
            'corrected_p_value': row.get('Adjusted P-value',
                                         row.get('P-value', 1)),
            'gene_count': overlap_count(overlap_str),
            'genes': str(row.get('Genes', '')).split(';')
                     if row.get('Genes', '') else [],
            'category_id': kegg.get('category_id', ''),
            'category_name': kegg.get('category_name', ''),
        })

    enrichment_results.sort(key=lambda x: x['p_value'])
    filtered = [r for r in enrichment_results
                if r.get('p_value', 1.0) <= threshold]
    logger.info('gseapy KEGG富集分析结果: %d 条显著富集项', len(filtered))
    return {'results': filtered, **base}
