"""GO 注释与富集（纯数据/分析层，无 HTTP/绘图依赖）。

收敛 views/gene_Go.py。
"""
from __future__ import annotations

import logging
from collections import defaultdict
from datetime import datetime

from CottonOGD.models import GeneMaster, GoTerm, gene_go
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

# GoTerm.namespace -> 前端短码（前端按 BP/MF/CC 过滤）
GO_NAMESPACE_TO_SHORT = {
    'biological_process': 'BP',
    'molecular_function': 'MF',
    'cellular_component': 'CC',
}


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
        coords = gene_coords_by_db_ids(db_ids)

        # Get GO term info from database
        go_rows = (gene_go.objects
                   .filter(id_id__in=db_ids, go_id__isnull=False)
                   .values('id_id', 'go_id_id', 'go_id__name',
                           'go_id__namespace'))
        logger.info('GO annotation - 查询到 %d 条GO数据', len(go_rows))

        # Build go_id -> namespace mapping for charting
        go_namespace_map = {}
        for row in go_rows:
            go_id = row['go_id_id']
            namespace = row['go_id__namespace'] or ''
            go_name = row['go_id__name'] or ''
            go_type_short = GO_NAMESPACE_TO_SHORT.get(namespace, 'Unknown')

            results.append({
                'Chr': coord.get('seqid', ''),
                'Start': coord.get('start', 0),
                'End': coord.get('end', 0),
                'ID': geneid_map.get(row['id_id'], ''),
                'GO_ID': go_id,
                'Description': go_name or '',
                'Gene_Ontology': namespace or 'Unknown',
                'dddd': namespace or 'Unknown',
            })
            if go_type_short in chart_data and go_name:
                chart_data[go_type_short][go_name] = \
                    chart_data[go_type_short].get(go_name, 0) + 1

        # Also enrich with GMT data for better coverage
        try:
            gmt_data = get_gmt_for_genome(genome_id or None)
            if gmt_data:
                # Merge GMT data to ensure comprehensive coverage
                for namespace_short in ['BP', 'MF', 'CC']:
                    gmt_terms = gmt_data.get(f'go_{namespace_short}', [])
                    for go_id, go_name, genes_str in gmt_terms:
                        # Check if this GO term already exists in results
                        existing = [r for r in results if r.get('GO_ID') == str(go_id)]
                        if not existing and go_name:
                            # Add from GMT data
                            # Find coord info from original query
                            coord_for_go = coords.get('', {})
                            results.append({
                                'Chr': coord_for_go.get('seqid', ''),
                                'Start': coord_for_go.get('start', 0),
                                'End': coord_for_go.get('end', 0),
                                'ID': '',
                                'GO_ID': go_id,
                                'Description': go_name,
                                'Gene_Ontology': namespace_short,
                                'dddd': namespace_short,
                            })
                            if go_name:
                                chart_data[namespace_short][go_name] = \
                                    chart_data[namespace_short].get(go_name, 0) + 1
        except Exception as e:
            logger.warning('GMT enrichment failed: %s', str(e))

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
    """GO 富集（gseapy），背景集合按 genome_id 圈定。

    支持 ORA 和 GSEA，输出包含 NES/ES 等指标的结果。
    """
    gene_input, _ = require_gene_input(gene_input)
    genome_id = str(genome_id or '').strip()
    threshold = parse_p_value_threshold(p_value_threshold)

    db_ids = resolve_input_ids(gene_input, genome_id)
    logger.info('GO富集分析 - 解析到 %d 个 db_id', len(db_ids))

    # Get gene ID mapping
    geneid_map = dict(GeneMaster.objects.filter(id__in=db_ids)
                      .values_list('id', 'geneid'))

    # Get input GO annotations from MySQL
    enrichment_rows = list(gene_go.objects
                           .filter(id_id__in=db_ids, go_id__isnull=False)
                           .values_list('id_id', 'go_id_id'))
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

    # Build input gene set and GO term mapping
    input_genes = set()
    input_go_terms = defaultdict(set)  # go_id -> set of input genes
    for gene_db_id, go_id in enrichment_rows:
        if go_id:
            go_str = str(go_id).strip()
            if go_str and go_str != '-':
                gene_symbol = geneid_map.get(gene_db_id, str(gene_db_id))
                input_genes.add(gene_symbol)
                input_go_terms[go_str].add(gene_symbol)

    total_input_genes = len(input_genes)
    base = {
        'input_gene_count': total_input_genes,
        'background_gene_count': total_background_genes,
        'method': 'Python_gseapy',
    }
    if total_input_genes == 0:
        logger.warning('GO富集分析 - 没有找到输入基因的富集数据')
        return {'results': [], **base, 'input_gene_count': 0}

    # Build background gene set from MySQL
    go_gene_sets = defaultdict(set)  # go_id -> set of background genes
    background_genes_list = set()
    for gene_db_id, go_id in background_rows:
        if go_id:
            go_str = str(go_id).strip()
            if go_str and go_str != '-':
                gene_symbol = geneid_map.get(gene_db_id, str(gene_db_id))
                if gene_symbol:
                    go_gene_sets[go_str].add(gene_symbol)
                    background_genes_list.add(gene_symbol)

    # Also incorporate cached GMT data for comprehensive coverage
    try:
        gmt_data = get_gmt_for_genome(genome_id or None)
        if gmt_data:
            # Merge GMT GO terms into the background
            for namespace in ['BP', 'MF', 'CC']:
                gmt_key = f'go_{namespace}'
                if gmt_key in gmt_data:
                    for go_id, go_name, genes_str in gmt_data[gmt_key]:
                        if go_id and genes_str:
                            gene_list = [g.strip() for g in genes_str.split(',') if g.strip()]
                            for gene_symbol in gene_list:
                                if gene_symbol:
                                    # Get the GO ID namespace
                                    go_ns = go_id.split(':')[0] if ':' in go_id else go_id
                                    go_gene_sets[go_ns].add(gene_symbol)
    except Exception as e:
        logger.warning('GMT merge failed in GO enrichment: %s', str(e))

    # Run GSEA via gseapy
    results_df = run_enrichr(input_genes, dict(go_gene_sets),
                             list(background_genes_list))
    if results_df is None:
        logger.warning('GO富集分析 - 无有效基因集或 gseapy 无结果')
        return {'results': [], **base}

    # Process results using standardized function
    from CottonOGD.server.annotations.gmt import process_gseapy_results
    enrichment_results = process_gseapy_results(results_df, dict(go_gene_sets))

    # Add GO term details from database
    go_terms = {}
    try:
        all_go_ids = set()
        for r in enrichment_results:
            go_id = r.get('go_id', '') or r.get('pathway_id', '')
            if go_id and go_id.startswith('GO:'):
                all_go_ids.add(go_id)
        if all_go_ids:
            from CottonOGD.models import GoTerm
            db_go_terms = GoTerm.objects.filter(id__in=all_go_ids).values(
                'id', 'name', 'definition', 'namespace')
            for term in db_go_terms:
                go_terms[term['id']] = {
                    'name': term['name'],
                    'definition': term['definition'] or '',
                    'namespace': term['namespace'] or '',
                }
    except Exception as e:
        logger.warning('Failed to load GO term details: %s', str(e))

    # Enrich results with term details
    final_results = []
    for r in enrichment_results:
        go_id = r.get('go_id', '') or r.get('pathway_id', '')
        term_info = go_terms.get(go_id, {})

        enhanced = {
            'go_id': go_id,
            'description': {
                'name': term_info.get('name', go_id),
                'definition': term_info.get('definition', ''),
            },
            'gene_ratio': r.get('gene_ratio', '0/0'),
            'bg_ratio': r.get('bg_ratio', ''),
            'rich_factor': r.get('rich_factor', 0),
            'fold_enrichment': r.get('fold_enrichment', 0),
            'p_value': r.get('p_value', 1),
            'corrected_p_value': r.get('corrected_p_value', r.get('p_value', 1)),
            'gene_count': r.get('gene_count', 0),
            'genes': r.get('genes', []),
        }

        # Add GSEA-specific metrics if available
        if 'nes' in r:
            enhanced['nes'] = r['nes']
        if 'es' in r:
            enhanced['es'] = r['es']
        if 'fdr' in r:
            enhanced['fdr'] = r['fdr']

        # Add GO type
        namespace = term_info.get('namespace', '')
        enhanced['go_type'] = GO_NAMESPACE_TO_SHORT.get(namespace, 'Unknown')

        final_results.append(enhanced)

    final_results.sort(key=lambda x: x.get('p_value', 1.0))
    filtered = [r for r in final_results
                if r.get('p_value', 1.0) <= threshold]
    logger.info('gseapy GO富集分析结果: %d 条显著富集项', len(filtered))
    return {'results': filtered, **base}