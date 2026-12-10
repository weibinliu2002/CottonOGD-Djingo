"""GO/KEGG 注释与富集的公共件。"""
from __future__ import annotations

import logging

from CottonOGD.common.errors import (
    ConfigurationError,
    InvalidValueError,
    ValidationError,
)

logger = logging.getLogger(__name__)


def require_gene_input(gene_input: str) -> tuple[str, list[str]]:
    """校验 gene_id 输入，返回 (原始输入, 拆分后基因列表)。"""
    gene_input = str(gene_input or '').strip()
    if not gene_input:
        raise ValidationError('gene_id is required')
    gene_list = [gene.strip() for gene in gene_input.replace(',', '\n').split()
                 if gene.strip()]
    if not gene_list:
        raise ValidationError('gene_id list is empty')
    return gene_input, gene_list


def parse_p_value_threshold(raw, default: float = 0.05) -> float:
    if raw in (None, ''):
        return default
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise InvalidValueError('p_value_threshold must be a number') from None
    if not 0 < value <= 1:
        raise InvalidValueError('p_value_threshold must be in (0, 1]')
    return value


def _import_gseapy():
    try:
        import gseapy as gp
    except ImportError as exc:  # pragma: no cover - 依赖缺失时
        raise ConfigurationError('gseapy is not installed') from exc
    return gp


def run_ora(input_genes, gene_sets, background):
    """ORA（超几何/Enrichr 风格）富集，返回 DataFrame 或 None。

    Args:
        input_genes: 输入基因（可迭代）。
        gene_sets: {term: 基因集合}（本地 GMT 读取）。
        background: 背景基因列表（自定义或基因组全部注释基因）。
    """
    gp = _import_gseapy()
    if not gene_sets or not input_genes:
        return None
    enr = gp.enrich(
        gene_list=sorted(input_genes),
        gene_sets={k: sorted(v) for k, v in gene_sets.items() if v},
        background=sorted(background) if background else None,
        no_plot=True,
        outdir=None,
    )
    if enr is None:
        return None
    # gseapy 1.x：res2d = 本次查询结果（DataFrame）；results = 全部查询，
    # 无命中时 enrich_local 返回 None，results 保持为空 list（无 .empty 属性）
    results = getattr(enr, 'res2d', None)
    if results is None:
        results = getattr(enr, 'results', None)
    if results is None:
        return None
    if isinstance(results, list):
        if not results:
            return None
        try:
            import pandas as pd
            results = pd.DataFrame(results)
        except Exception:
            return None
    if getattr(results, 'empty', False):
        return None
    return results


def run_gsea(rank_scores, gene_sets, background=None, permutation_num=1000):
    """GSEA（预排序）富集，返回 DataFrame 或 None。

    Args:
        rank_scores: {gene: 排序分值}（如 log2FC），用于构造 rnk。
        gene_sets: {term: 基因集合}。
        background: 可选背景基因（交集过滤）。
    """
    gp = _import_gseapy()
    if not rank_scores or not gene_sets:
        return None
    import pandas as pd

    genes = list(rank_scores.keys())
    if background:
        bg = set(background)
        genes = [g for g in genes if g in bg]
    if len(genes) < 2:
        return None
    rnk = pd.DataFrame({
        'gene': genes,
        'score': [float(rank_scores[g]) for g in genes],
    }).sort_values('score', ascending=False)
    pre = gp.prerank(
        rnk=rnk,
        gene_sets={k: sorted(v) for k, v in gene_sets.items() if v},
        min_size=5,
        max_size=1000,
        permutation_num=permutation_num,
        outdir=None,
        seed=42,
        verbose=False,
    )
    if pre is None:
        return None
    df = getattr(pre, 'res2d', None)
    if df is None or df.empty:
        return None
    return df


def run_enrichr(input_genes, gene_sets, background):
    """兼容旧调用：等价于 run_ora。"""
    return run_ora(input_genes, gene_sets, background)


def overlap_count(overlap_str) -> int:
    """'3/20' -> 3。"""
    head = str(overlap_str or '0/0').split('/')[0]
    return int(head) if head.isdigit() else 0


def parse_background(raw) -> list[str] | None:
    """解析自定义背景基因列表（逗号/空白分隔或 list）。空返回 None=用默认。"""
    if not raw:
        return None
    if isinstance(raw, (list, tuple, set)):
        items = raw
    else:
        items = str(raw).replace(',', ' ').replace(';', ' ').split()
    genes = [str(g).strip() for g in items if str(g).strip()]
    return list(dict.fromkeys(genes)) or None


def parse_rank_scores(raw) -> dict:
    """解析 GSEA 排序分值。

    支持 dict ``{"gene": 1.2}`` 或字符串 ``"gene:1.2,gene2:-0.5"`` /
    空白分隔 ``"gene 1.2"``。
    """
    if not raw:
        return {}
    if isinstance(raw, dict):
        out = {}
        for gene, score in raw.items():
            try:
                out[str(gene).strip()] = float(score)
            except (TypeError, ValueError):
                continue
        return out
    text = str(raw).replace(',', ' ').replace(';', ' ')
    tokens = text.split()
    scores = {}
    for token in tokens:
        if ':' in token:
            gene, score = token.rsplit(':', 1)
        else:
            continue
        try:
            scores[gene.strip()] = float(score)
        except ValueError:
            continue
    return scores


def resolve_genome(genome_id: str, db_ids: list) -> str:
    """确定富集所用基因组名：优先入参，否则由 db_id 反查（需唯一）。

    GMT 按基因组组织，富集必须落到单一基因组。
    """
    genome_id = str(genome_id or '').strip()
    if genome_id:
        return genome_id
    if not db_ids:
        return ''
    from CottonOGD.models import GeneMaster
    names = list(GeneMaster.objects.filter(id__in=db_ids)
                 .values_list('genome__name', flat=True).distinct())
    names = [n for n in dict.fromkeys(names) if n]
    return names[0] if len(names) == 1 else ''