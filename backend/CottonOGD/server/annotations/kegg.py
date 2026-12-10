"""KEGG 注释与富集（纯数据/分析层，无 HTTP/绘图依赖）。

- 注释：直接读 MySQL ``gene_kegg``（基因->KO、基因->通路）。
- 富集：读取脚本预生成的本地 KEGG GMT（``data/annotation_db/enrichment/kegg``），
  用 gseapy 做 ORA / GSEA。通路基因集 = 基因->通路直接关系 ∪ 基因->KO->通路派生
  关系（脚本构建时已去重）。
"""
from __future__ import annotations

import logging
from collections import defaultdict
from functools import lru_cache

from CottonOGD.models import GeneMaster, gene_kegg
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
    background_genes,
    gmt_version,
    load_kegg_gene_sets,
    process_gseapy_results,
)
from CottonOGD.server.annotations.ontology import (
    ko_meta,
    ko_pathway_map,
    pathway_meta,
)
from CottonOGD.server.genes.locations import gene_coords_by_db_ids
from CottonOGD.server.genes.id_resolver import resolve_input_ids

logger = logging.getLogger(__name__)


def _pathway_meta() -> dict:
    """pathway_id -> {name, full_name, ko_id, category_id, category_name}"""
    return pathway_meta()


def _ko_pathway_map() -> dict:
    """KO -> [通路元数据]，本体字典（原 pathway_enzyme 反转）。"""
    return ko_pathway_map()


def annotation(gene_input: str, genome_id: str = '') -> dict:
    """KEGG 注释：基因 -> KO + 通路信息 + 分布计数（不绘图）。"""
    gene_input, gene_list = require_gene_input(gene_input)
    genome_id = str(genome_id or '').strip()
    logger.info('KEGG注释 - gene_input=%r genome_id=%r', gene_input, genome_id)

    db_ids = resolve_input_ids(gene_input, genome_id)
    logger.info('KEGG注释 - 解析到 %d 个 db_id', len(db_ids))

    results = []
    chart_counts: dict[str, int] = defaultdict(int)
    categories = []

    if db_ids:
        geneid_map = dict(GeneMaster.objects.filter(id__in=db_ids)
                          .values_list('id', 'geneid'))
        coords = gene_coords_by_db_ids(db_ids)
        pathway_meta = _pathway_meta()
        ko_pathway = _ko_pathway_map()
        ko_definitions = ko_meta()

        gk_rows = (gene_kegg.objects
                   .filter(id_id__in=db_ids)
                   .values('id_id', 'kegg_id', 'pathway_id'))
        logger.info('KEGG annotation - 查询到 %d 条数据', len(gk_rows))

        for row in gk_rows:
            gene_db_id = row['id_id']
            kegg_id = row['kegg_id']
            if not kegg_id:
                continue
            coord = coords.get(gene_db_id, {})
            gene_symbol = geneid_map.get(gene_db_id, '')
            ko_info = ko_definitions.get(kegg_id) or {}
            ko_name = ko_info.get('name', '')

            # 优先使用 gene_kegg 的通路直接关系；否则由 KO 派生
            if row['pathway_id']:
                pathways = [pathway_meta.get(row['pathway_id'], {})]
            else:
                pathways = ko_pathway.get(kegg_id) or [{}]

            for pw in pathways:
                pathway_name = pw.get('name') or ''
                results.append({
                    'Chr': coord.get('seqid', ''),
                    'Start': coord.get('start', 0),
                    'End': coord.get('end', 0),
                    'ID': gene_symbol,
                    'KEGG_ID': kegg_id,
                    'Description': ko_name,
                    'Type': '',
                    'Pathway': pathway_name,
                    'Pathway_ID': pw.get('ko_id') or '',
                    'Pathway_Full': pw.get('full_name') or '',
                    'Category_ID': pw.get('category_id') or '',
                    'Category_Name': pw.get('category_name') or '',
                })
                if pathway_name:
                    chart_counts[pathway_name] += 1

        categories = sorted(chart_counts)

    chart_data = {
        'Pathway': {'labels': list(chart_counts.keys()),
                    'values': list(chart_counts.values())}
    }
    return {
        'results': results,
        'gene_list': gene_list,
        'searched_ids': gene_input,
        'chart_data': {'categories': categories, 'data': chart_data},
    }


def enrichment(gene_input: str, genome_id: str = '',
               p_value_threshold=0.05, background=None, method='ora',
               rank_scores=None) -> dict:
    """KEGG 通路富集（本地 GMT + gseapy），支持 ORA / GSEA。

    Returns:
        {results, input_gene_count, background_gene_count, method, genome,
         gmt_version}
    """
    gene_input, _ = require_gene_input(gene_input)
    genome_id = str(genome_id or '').strip()
    threshold = parse_p_value_threshold(p_value_threshold)
    method = str(method or 'ora').strip().lower()
    if method not in ('ora', 'gsea'):
        method = 'ora'
    logger.info('KEGG富集 - gene_input=%r genome_id=%r method=%s', gene_input,
                genome_id, method)

    db_ids = resolve_input_ids(gene_input, genome_id)
    genome = resolve_genome(genome_id, db_ids)
    logger.info('KEGG富集 - genome=%r db_ids=%d', genome, len(db_ids))

    base = {
        'genome': genome,
        'method': 'gseapy_gsea' if method == 'gsea' else 'gseapy_ora',
        'gmt_version': gmt_version().get('version', ''),
        'input_gene_count': 0,
        'background_gene_count': 0,
    }
    if not genome:
        logger.warning('KEGG富集 - 无法确定基因组（请输入 genome 参数）')
        return {'results': [], **base}

    gene_sets, meta = load_kegg_gene_sets(genome)
    base['gmt_ready'] = bool(gene_sets)
    if not gene_sets:
        return {'results': [], **base}

    # db_ids 可能来自 Meilisearch（字符串），统一转为 int 再映射
    id_set = {int(i) for i in db_ids if str(i).strip().isdigit()}
    geneid_map = dict(GeneMaster.objects.filter(id__in=id_set)
                      .values_list('id', 'geneid'))
    input_genes = {geneid_map[i] for i in id_set if i in geneid_map}

    all_bg = background_genes(gene_sets)
    custom_bg = parse_background(background)
    bg_genes = (set(custom_bg) & all_bg) if custom_bg else all_bg

    base['input_gene_count'] = len(input_genes)
    base['background_gene_count'] = len(bg_genes)
    if not input_genes:
        logger.warning('KEGG富集 - 没有解析到输入基因')
        return {'results': [], **base}

    if method == 'gsea':
        scores = parse_rank_scores(rank_scores)
        if not scores:
            logger.warning('KEGG富集 - GSEA 需要 rank_scores')
            return {'results': [], **base}
        results_df = run_gsea(scores, gene_sets, background=bg_genes)
    else:
        results_df = run_ora(input_genes, gene_sets, bg_genes)

    if results_df is None:
        logger.warning('KEGG富集 - gseapy 无结果')
        return {'results': [], **base}

    parsed = process_gseapy_results(results_df, gene_sets)

    final_results = []
    for r in parsed:
        ko_id = r['term']
        info = meta.get(ko_id)
        if not info:
            continue
        item = {
            'pathway_id': ko_id,
            'name': info['name'],
            'description': {
                'name': info['name'],
                'definition': info['full_name'],
            },
            'pathway_id_raw': info['pathway_id'],
            'category_id': info['category_id'],
            'category_name': info['category_name'],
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
    logger.info('KEGG富集 - 显著项 %d / 全部 %d', len(filtered),
                len(final_results))
    return {'results': filtered, **base}
