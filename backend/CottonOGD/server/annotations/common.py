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


def run_enrichr(input_genes, gene_sets, background):
    """调用 gseapy 做富集；返回 DataFrame 或 None（无有效基因集）。

    Raises:
        ConfigurationError: gseapy 未安装。
    """
    try:
        import gseapy as gp
    except ImportError as exc:
        raise ConfigurationError('gseapy is not installed') from exc

    if not gene_sets or not input_genes:
        return None

    enr = gp.enrich(
        gene_list=sorted(input_genes),
        gene_sets={k: sorted(v) for k, v in gene_sets.items() if v},
        background=sorted(background),
        no_plot=True,
        outdir=None,
    )
    if enr is None or not hasattr(enr, 'results') or enr.results.empty:
        return None
    return enr.results


def overlap_count(overlap_str) -> int:
    """'3/20' -> 3。"""
    head = str(overlap_str or '0/0').split('/')[0]
    return int(head) if head.isdigit() else 0