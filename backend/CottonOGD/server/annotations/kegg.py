"""KEGG 注释与富集（纯数据/分析层，无 HTTP/绘图依赖）。

收敛 views/gene_Kegg.py。
"""
from __future__ import annotations

import logging
from collections import defaultdict
from datetime import datetime

from CottonOGD.models import (
    GeneMaster,
    KOTerm,
    PathwayEnzyme,
    MetabolicPathway,
    Category,
)
from CottonOGD.server.annotations.common import (
    overlap_count,
    parse_p_value_threshold,
    require_gene_input,
    run_enrichr,
)
from CottonOGD.server.annotations.gmt import (
    generate_go_gmt,
    generate_kegg_gmt,
    get_gmt_for_genome,
    gmt_to_gene_sets,
    gmt_to_gene_sets_ranked,
    process_gseapy_results,
)
from CottonOGD.server.genes.locations import gene_coords_by_db_ids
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
        coords = gene_coords_by_db_ids(db_ids)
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

        # Also incorporate GMT data for comprehensive coverage
        try:
            gmt_data = get_gmt_for_genome(genome_id or None)
            if gmt_data:
                # Merge KEGG pathway data from GMT
                for gmt_key, gmt_entries in [('kegg_pathway', gmt_data.get('kegg_pathway', [])),
                                              ('kegg_ko', gmt_data.get('kegg_ko', []))]:
                    for ko_id, ko_name, genes_str in gmt_entries:
                        if ko_id and genes_str:
                            # Check if this KO already has results
                            existing = [r for r in results if r.get('KEGG_ID') == str(ko_id)]
                            if not existing:
                                gene_symbols = [g.strip() for g in genes_str.split(',') if g.strip()]
                                gene_sym_str = ','.join(gene_symbols)
                                # Find coord info
                                coord_for_ko = coords.get('', {})
                                results.append({
                                    'Chr': coord_for_ko.get('seqid', ''),
                                    'Start': coord_for_ko.get('start', 0),
                                    'End': coord_for_ko.get('end', 0),
                                    'ID': '',
                                    'KEGG_ID': ko_id,
                                    'Description': ko_name or '',
                                    'Type': '',
                                    'Pathway': ko_id,  # Use KO ID as pathway label
                                    'Pathway_Full': ko_name or '',
                                    'Category_ID': '',
                                    'Category_Name': '',
                                })
                                chart_data_raw['Pathway'][ko_id] += 1
        except Exception as e:
            logger.warning('GMT merge failed in KEGG annotation: %s', str(e))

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
    """KEGG 富集（gseapy），背景集合按 genome_id 圈定。

    支持 ORA 和 GSEA，输出包含 NES/ES 等指标的结果。
    """
    gene_input, _ = require_gene_input(gene_input)
    genome_id = str(genome_id or '').strip()
    threshold = parse_p_value_threshold(p_value_threshold)
    logger.info('KEGG富集分析 - gene_input=%r genome_id=%r', gene_input,
                genome_id)

    db_ids = resolve_input_ids(gene_input, genome_id)
    logger.info('KEGG富集分析 - 解析到 %d 个 db_id', len(db_ids))

    # Get gene ID mapping
    geneid_map = dict(GeneMaster.objects.filter(id__in=db_ids)
                      .values_list('id', 'geneid'))

    # Get input KEGG annotations from MySQL
    gene_kegg_data = list(gene_kegg.objects
                          .filter(id_id__in=db_ids, kegg_id__isnull=False)
                          .values_list('id_id', 'kegg_id'))
    background_kegg_data = list(
        gene_kegg.objects
        .filter(id_id__genome__name=genome_id, kegg_id__isnull=False)
        .values_list('id_id', 'kegg_id'))

    involved_ids = ({gid for gid, _ in gene_kegg_data}
                    | {gid for gid, _ in background_kegg_data})
    geneid_map_full = dict(GeneMaster.objects.filter(id__in=involved_ids)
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

    # Build input genes set
    input_genes = set()
    for gene_db_id, kegg_id in gene_kegg_data:
        if gene_db_id in geneid_map_full and kegg_id:
            input_genes.add(geneid_map_full[gene_db_id])

    total_input_genes = len(input_genes)
    total_background_genes = len({row[0] for row in background_kegg_data
                                  if row[0] in geneid_map_full})
    base = {
        'input_gene_count': total_input_genes,
        'background_gene_count': total_background_genes,
        'method': 'Python_gseapy',
    }
    if total_input_genes == 0:
        return {'results': [], **base, 'input_gene_count': 0}

    # Build KO gene sets from background
    kegg_gene_sets = defaultdict(set)
    for gene_db_id, kegg_id in background_kegg_data:
        if kegg_id and gene_db_id in geneid_map_full:
            gene_symbol = geneid_map_full[gene_db_id]
            kegg_gene_sets[kegg_id].add(gene_symbol)

    background_genes_list = list({geneid_map_full[gid]
                                  for gid, _ in background_kegg_data
                                  if gid in geneid_map_full})

    # Also incorporate GMT data
    try:
        gmt_data = get_gmt_for_genome(genome_id or None)
        if gmt_data:
            # Merge KEGG KO terms from GMT
            for gmt_key in ['kegg_pathway', 'kegg_ko']:
                if gmt_key in gmt_data:
                    for ko_id, ko_name, genes_str in gmt_data[gmt_key]:
                        if ko_id and genes_str:
                            gene_list = [g.strip() for g in genes_str.split(',') if g.strip()]
                            for gene_symbol in gene_list:
                                if gene_symbol:
                                    kegg_gene_sets[ko_id].add(gene_symbol)
    except Exception as e:
        logger.warning('GMT merge failed in KEGG enrichment: %s', str(e))

    # Run GSEA via gseapy
    results_df = run_enrichr(input_genes, kegg_gene_sets,
                             background_genes_list)
    if results_df is None:
        logger.warning('KEGG富集分析 - 无有效基因集或 gseapy 无结果')
        return {'results': [], **base}

    # Process results using standardized function
    from CottonOGD.server.annotations.gmt import process_gseapy_results
    enrichment_results = process_gseapy_results(results_df, dict(kegg_gene_sets))

    # Enrich results with KEGG term details from database
    final_results = []
    for r in enrichment_results:
        kegg_id = r.get('pathway_id', '') or r.get('go_id', '') or ''
        kegg = kegg_info.get(kegg_id, {})

        enhanced = {
            'pathway_id': kegg_id,
            'description': {
                'name': kegg.get('name', kegg_id),
                'definition': kegg.get('full_name', ''),
            },
            'gene_ratio': r.get('gene_ratio', '0/0'),
            'bg_ratio': r.get('bg_ratio', ''),
            'rich_factor': r.get('rich_factor', 0),
            'fold_enrichment': r.get('fold_enrichment', 0),
            'p_value': r.get('p_value', 1),
            'corrected_p_value': r.get('corrected_p_value', r.get('p_value', 1)),
            'gene_count': r.get('gene_count', 0),
            'genes': r.get('genes', []),
            'category_id': kegg.get('category_id', ''),
            'category_name': kegg.get('category_name', ''),
        }

        # Add GSEA-specific metrics if available
        if 'nes' in r:
            enhanced['nes'] = r['nes']
        if 'es' in r:
            enhanced['es'] = r['es']
        if 'fdr' in r:
            enhanced['fdr'] = r['fdr']

        final_results.append(enhanced)

    final_results.sort(key=lambda x: x.get('p_value', 1.0))
    filtered = [r for r in final_results
                if r.get('p_value', 1.0) <= threshold]
    logger.info('gseapy KEGG富集分析结果: %d 条显著富集项', len(filtered))
    return {'results': filtered, **base}
