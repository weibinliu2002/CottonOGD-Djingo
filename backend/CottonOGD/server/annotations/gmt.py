"""GO / KEGG 富集 GMT 检索层（只读）。

本模块**不生成数据**：GMT 由 ``scripts/build_enrichment_gmt.py`` 预先构建，
写入 ``data/annotation_db/enrichment/``。server 层只负责读取这些本地文件，
把基因集与术语元数据交给 gseapy 做 ORA / GSEA，并规整输出。

目录约定::

    data/annotation_db/enrichment/
        go/<genome>.gmt         一个基因组一个 GO GMT（BP+MF+CC）
        go/go_terms.json        GO 术语 name / namespace
        kegg/<genome>.gmt       一个基因组一个 KEGG GMT（全部 KO 通路）
        kegg/kegg_terms.json    通路 name / full_name / category
        manifest.json           每基因组构建统计
        version.json            版本信息
"""
from __future__ import annotations

import gzip
import json
import logging
import os
from functools import lru_cache

from django.conf import settings

logger = logging.getLogger(__name__)

# GoTerm.namespace -> 前端短码
NAMESPACE_TO_SHORT = {
    'biological_process': 'BP',
    'molecular_function': 'MF',
    'cellular_component': 'CC',
}
SHORT_TO_NAMESPACE = {v: k for k, v in NAMESPACE_TO_SHORT.items()}

ENRICH_DIR = os.path.join(settings.BASE_DIR, 'data', 'annotation_db',
                          'enrichment')
GO_DIR = os.path.join(ENRICH_DIR, 'go')
KEGG_DIR = os.path.join(ENRICH_DIR, 'kegg')
MANIFEST_FILE = os.path.join(ENRICH_DIR, 'manifest.json')
VERSION_FILE = os.path.join(ENRICH_DIR, 'version.json')


def _safe_name(name: str) -> str:
    return (name or '').strip().replace(os.sep, '_').replace('/', '_') or 'unknown'


def _load_json(path, default=None):
    try:
        with open(path, encoding='utf-8') as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError):
        return default


@lru_cache(maxsize=1)
def gmt_version() -> dict:
    return _load_json(VERSION_FILE, {}) or {}


@lru_cache(maxsize=1)
def manifest() -> dict:
    return _load_json(MANIFEST_FILE, {}) or {}


@lru_cache(maxsize=1)
def go_term_meta() -> dict:
    """{go_id: {name, namespace}}"""
    return _load_json(os.path.join(GO_DIR, 'go_terms.json'), {}) or {}


@lru_cache(maxsize=1)
def kegg_term_meta() -> dict:
    """{ko_id: {name, full_name, pathway_id, category_id, category_name}}"""
    return _load_json(os.path.join(KEGG_DIR, 'kegg_terms.json'), {}) or {}


def _resolve_path(folder: str, genome: str) -> str:
    """优先返回 gzip 版本，其次未压缩版本。"""
    base = os.path.join(folder, f'{_safe_name(genome)}.gmt')
    for candidate in (f'{base}.gz', base):
        if os.path.exists(candidate):
            return candidate
    return base


def go_gmt_path(genome: str) -> str:
    return _resolve_path(GO_DIR, genome)


def kegg_gmt_path(genome: str) -> str:
    return _resolve_path(KEGG_DIR, genome)


def genome_available(genome: str) -> dict:
    """该基因组 GMT 是否就绪（供接口/排查使用）。"""
    return {
        'genome': genome,
        'go': os.path.exists(go_gmt_path(genome)),
        'kegg': os.path.exists(kegg_gmt_path(genome)),
        'version': gmt_version().get('version', ''),
    }


def read_gmt(path: str) -> dict:
    """读取标准 GMT：``Term\\tDescription\\tgene1\\tgene2...``。

    Returns:
        {term: {'name': description, 'genes': [gene, ...]}}
    """
    gene_sets: dict = {}
    opener = gzip.open if path.endswith('.gz') else open
    try:
        with opener(path, 'rt', encoding='utf-8') as fh:
            for line in fh:
                line = line.rstrip('\n')
                if not line or line.startswith('#'):
                    continue
                parts = line.split('\t')
                if len(parts) < 2:
                    continue
                term, name = parts[0].strip(), parts[1].strip()
                if not term:
                    continue
                genes = [g.strip() for g in parts[2:] if g.strip()]
                if not genes:
                    continue
                gene_sets[term] = {'name': name, 'genes': genes}
    except OSError as exc:
        logger.warning('读取 GMT 失败 %s: %s', path, exc)
        return {}
    return gene_sets


def _parse_namespaces(raw) -> set:
    """把 'BP,MF' / ['bp'] 等归一为 {'BP','MF','CC'} 子集；空表示全部。"""
    if not raw:
        return set()
    if isinstance(raw, str):
        items = raw.replace(';', ',').split(',')
    else:
        items = raw
    out = set()
    for item in items:
        key = str(item).strip().upper()
        if key in SHORT_TO_NAMESPACE:
            out.add(key)
        elif str(item).strip().lower() in NAMESPACE_TO_SHORT:
            out.add(NAMESPACE_TO_SHORT[str(item).strip().lower()])
    return out


def load_go_gene_sets(genome: str, namespaces=None):
    """读取某基因组的 GO GMT。

    Args:
        genome: 物种名。
        namespaces: 'BP'/'MF'/'CC' 或它们的组合；空/None 表示三类一起。

    Returns:
        (gene_sets, meta)
        gene_sets: {go_id: set(genes)}
        meta:      {go_id: {name, namespace, go_type}}
    """
    path = go_gmt_path(genome)
    if not os.path.exists(path):
        logger.warning('GO GMT 不存在: %s（请先运行 build_enrichment_gmt.py）',
                       path)
        return {}, {}

    wanted = _parse_namespaces(namespaces)
    term_meta_all = go_term_meta()
    raw = read_gmt(path)

    gene_sets: dict = {}
    meta: dict = {}
    for go_id, item in raw.items():
        info = term_meta_all.get(go_id, {})
        namespace = info.get('namespace', '') or ''
        short = NAMESPACE_TO_SHORT.get(namespace, '')
        if wanted and short not in wanted:
            continue
        gene_sets[go_id] = set(item['genes'])
        meta[go_id] = {
            'name': info.get('name') or item['name'] or go_id,
            'namespace': namespace,
            'go_type': short or 'Unknown',
        }
    return gene_sets, meta


def load_kegg_gene_sets(genome: str):
    """读取某基因组的 KEGG 通路 GMT。

    Returns:
        (gene_sets, meta)；gene_sets: {ko_id: set(genes)}，
        meta: {ko_id: {name, full_name, pathway_id, category_id, category_name}}
    """
    path = kegg_gmt_path(genome)
    if not os.path.exists(path):
        logger.warning('KEGG GMT 不存在: %s（请先运行 build_enrichment_gmt.py）',
                       path)
        return {}, {}

    term_meta_all = kegg_term_meta()
    raw = read_gmt(path)
    gene_sets: dict = {}
    meta: dict = {}
    for ko_id, item in raw.items():
        info = term_meta_all.get(ko_id, {})
        gene_sets[ko_id] = set(item['genes'])
        meta[ko_id] = {
            'name': info.get('name') or item['name'] or ko_id,
            'full_name': info.get('full_name', ''),
            'pathway_id': info.get('pathway_id', ''),
            'category_id': info.get('category_id', ''),
            'category_name': info.get('category_name', ''),
        }
    return gene_sets, meta


def background_genes(gene_sets: dict) -> set:
    """GMT 全部基因的并集（默认背景）。"""
    genes: set = set()
    for values in gene_sets.values():
        genes.update(values)
    return genes


def process_gseapy_results(results_df, gene_sets=None) -> list:
    """把 gseapy 结果 DataFrame 规整为统一字段。

    兼容 ORA（``enrich``）与 GSEA（``prerank``）两种结果列。

    Args:
        results_df: gseapy 结果 DataFrame。
        gene_sets: 可选 {term: 基因集合}，用于给 GSEA 补全 gene_ratio 的
            分母（GSEA 无 Overlap 列）。

    Returns:
        [{term, p_value, adjusted_p_value, gene_ratio, gene_count,
          genes, es, nes, fdr}, ...]（es/nes/fdr 仅 GSEA 存在）
    """
    if results_df is None or getattr(results_df, 'empty', True):
        return []

    results = []
    for _, row in results_df.iterrows():
        # ORA 用 Term；prerank 用 Term 或 Name
        term = str(row.get('Term', '') or row.get('Name', '')).strip()
        if not term:
            continue

        p_value = row.get('P-value', row.get('NOM p-val', 1.0))
        adj = row.get('Adjusted P-value', row.get('FDR q-val', p_value))

        overlap = str(row.get('Overlap', '') or '')
        genes_col = str(row.get('Genes', '') or row.get('Lead_genes', '') or '')
        genes = [g.strip() for g in genes_col.replace(',', ';').split(';')
                 if g.strip()]

        if overlap:
            gene_ratio = overlap
            try:
                gene_count = int(overlap.split('/')[0])
            except (ValueError, IndexError):
                gene_count = len(genes)
        else:
            gene_count = len(genes)
            denom = len(gene_sets.get(term, ())) if gene_sets else 0
            gene_ratio = f'{gene_count}/{denom}'

        item = {
            'term': term,
            'p_value': _to_float(p_value, 1.0),
            'adjusted_p_value': _to_float(adj, 1.0),
            'gene_ratio': gene_ratio,
            'gene_count': gene_count,
            'genes': genes,
        }
        if 'ES' in row and not _is_na(row.get('ES')):
            item['es'] = _to_float(row.get('ES'), 0.0)
        if 'NES' in row and not _is_na(row.get('NES')):
            item['nes'] = _to_float(row.get('NES'), 0.0)
        fdr = row.get('FDR q-val', row.get('FDR'))
        if fdr is not None and not _is_na(fdr):
            item['fdr'] = _to_float(fdr, 1.0)
        results.append(item)
    return results


def _is_na(value) -> bool:
    try:
        return value != value  # NaN
    except Exception:  # noqa: BLE001
        return False


def _to_float(value, default: float) -> float:
    try:
        if value is None or value == '':
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


__all__ = [
    'NAMESPACE_TO_SHORT',
    'go_gmt_path',
    'kegg_gmt_path',
    'genome_available',
    'gmt_version',
    'manifest',
    'read_gmt',
    'load_go_gene_sets',
    'load_kegg_gene_sets',
    'background_genes',
    'process_gseapy_results',
]
