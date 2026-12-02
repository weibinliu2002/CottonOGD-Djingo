"""GO 注释与富集（纯数据/分析层，无 HTTP/绘图依赖）。

- 注释：直接读 MySQL ``gene_go``（不重新解析注释原始文件）。
- 富集：读取脚本预生成的本地 GMT（``data/annotation_db/enrichment/go``），
  用 gseapy 做 ORA / GSEA；支持按 BP/MF/CC 分别富集，不指定则三类一起。
"""
from __future__ import annotations

import logging

from CottonOGD.models import GeneMaster, gene_go
from CottonOGD.server.annotations.common import (
    parse_background,
    parse_p_value_threshold,
    parse_rank_scores,
    require_gene_input,
    resolve_genome,
    run_gsea,
    run_ora,
)
from CottonOGD.server.annotations.gmt import (
    NAMESPACE_TO_SHORT,
    background_genes,
    genome_available,
    gmt_version,
    load_go_gene_sets,
    process_gseapy_results,
)
from CottonOGD.server.annotations.ontology import go_meta
from CottonOGD.server.genes.locations import gene_coords_by_db_ids
from CottonOGD.server.genes.id_resolver import resolve_input_ids

logger = logging.getLogger(__name__)

# 兼容旧引用
GO_NAMESPACE_TO_SHORT = NAMESPACE_TO_SHORT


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
        go_definitions = go_meta()

        go_rows = (gene_go.objects
                   .filter(id_id__in=db_ids, go_id__isnull=False)
                   .values('id_id', 'go_id'))
        logger.info('GO annotation - 查询到 %d 条 GO 数据', len(go_rows))

        for row in go_rows:
            go_id = row['go_id']
            info = go_definitions.get(go_id) or {}
            namespace = info.get('namespace', '')
            go_name = info.get('name', '')
            go_type_short = info.get('go_type', 'Unknown')
            coord = coords.get(row['id_id'], {})

            results.append({
                'Chr': coord.get('seqid', ''),
                'Start': coord.get('start', 0),
                'End': coord.get('end', 0),
                'ID': geneid_map.get(row['id_id'], ''),
                'GO_ID': go_id,
                'Description': go_name,
                'Gene_Ontology': namespace or 'Unknown',
                'go_type': go_type_short,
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
        'chart_data': {'data': data, 'categories': categories},
    }


def _go_definitions(go_ids) -> dict:
    """GO 定义：从本体字典（go.sqlite）取（结果术语通常几十~几百个）。"""
    meta = go_meta()
    return {g: meta[g]['definition'] for g in go_ids if g in meta}


def enrichment(gene_input: str, genome_id: str = '',
               p_value_threshold=0.05, namespaces=None, background=None,
               method='ora', rank_scores=None) -> dict:
    """GO 富集（本地 GMT + gseapy），支持 ORA / GSEA。

    Args:
        namespaces: 'BP'/'MF'/'CC' 或其组合；空表示三类一起。
        background: 自定义背景基因（逗号分隔/列表）；空则用基因组全部注释基因。
        method: 'ora' 或 'gsea'。
        rank_scores: GSEA 排序分值（dict 或 "gene:score,..." 字符串）。

    Returns:
        {results, input_gene_count, background_gene_count, method, genome,
         category, gmt_version}
    """
    gene_input, _ = require_gene_input(gene_input)
    genome_id = str(genome_id or '').strip()
    threshold = parse_p_value_threshold(p_value_threshold)
    method = str(method or 'ora').strip().lower()
    if method not in ('ora', 'gsea'):
        method = 'ora'

    db_ids = resolve_input_ids(gene_input, genome_id)
    genome = resolve_genome(genome_id, db_ids)
    logger.info('GO富集 - genome=%r db_ids=%d method=%s', genome, len(db_ids),
                method)

    base = {
        'genome': genome,
        'method': 'gseapy_gsea' if method == 'gsea' else 'gseapy_ora',
        'category': ','.join(sorted(_ns_list(namespaces))) or 'ALL',
        'gmt_version': gmt_version().get('version', ''),
        'input_gene_count': 0,
        'background_gene_count': 0,
    }
    if not genome:
        logger.warning('GO富集 - 无法确定基因组（请输入 genome 参数）')
        return {'results': [], **base}

    gene_sets, meta = load_go_gene_sets(genome, namespaces)
    base['gmt_ready'] = bool(gene_sets)
    if not gene_sets:
        return {'results': [], **base}

    # db_ids 可能来自 Meilisearch（字符串），统一转为 int 再映射
    id_set = {int(i) for i in db_ids if str(i).strip().isdigit()}
    geneid_map = dict(GeneMaster.objects.filter(id__in=id_set)
                      .values_list('id', 'geneid'))
    input_genes = {geneid_map[i] for i in id_set if i in geneid_map}

    custom_bg = parse_background(background)
    bg_genes = set(custom_bg) if custom_bg else background_genes(gene_sets)
    bg_genes = bg_genes & background_genes(gene_sets) if custom_bg else bg_genes

    base['input_gene_count'] = len(input_genes)
    base['background_gene_count'] = len(bg_genes)
    if not input_genes:
        logger.warning('GO富集 - 没有解析到输入基因')
        return {'results': [], **base}

    if method == 'gsea':
        scores = parse_rank_scores(rank_scores)
        if not scores:
            logger.warning('GO富集 - GSEA 需要 rank_scores')
            return {'results': [], **base}
        results_df = run_gsea(scores, gene_sets, background=bg_genes)
    else:
        results_df = run_ora(input_genes, gene_sets, bg_genes)

    if results_df is None:
        logger.warning('GO富集 - gseapy 无结果')
        return {'results': [], **base}

    parsed = process_gseapy_results(results_df, gene_sets)
    definitions = _go_definitions(
        [r['term'] for r in parsed if r['term'] in meta])

    final_results = []
    for r in parsed:
        go_id = r['term']
        info = meta.get(go_id)
        if not info:
            continue
        item = {
            'go_id': go_id,
            'name': info['name'],
            'description': {
                'name': info['name'],
                'definition': definitions.get(go_id, ''),
            },
            'go_type': info['go_type'],
            'gene_ratio': r['gene_ratio'],
            'p_value': r['p_value'],
            'corrected_p_value': r['adjusted_p_value'],
            'adjusted_p_value': r['adjusted_p_value'],
            'gene_count': r['gene_count'],
            'genes': r['genes'],
        }
        for key in ('es', 'nes', 'fdr'):
            if key in r:
                item[key] = r[key]
        final_results.append(item)

    p_key = 'fdr' if method == 'gsea' else 'p_value'
    final_results.sort(key=lambda x: x.get(p_key, 1.0))
    filtered = [r for r in final_results if r.get(p_key, 1.0) <= threshold]
    logger.info('GO富集 - 显著项 %d / 全部 %d', len(filtered),
                len(final_results))
    return {'results': filtered, **base}


def _ns_list(namespaces) -> set:
    from CottonOGD.server.annotations.gmt import _parse_namespaces
    return _parse_namespaces(namespaces)
