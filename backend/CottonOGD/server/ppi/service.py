"""PPI（STRING）服务：参数校验、基因映射、互作获取与网络构建。"""
from __future__ import annotations

import logging

import requests

from CottonOGD.common.errors import (
    InvalidValueError,
    NotFoundError,
    UpstreamError,
    UpstreamTimeoutError,
    ValidationError,
)
from CottonOGD.server import string_service

logger = logging.getLogger(__name__)

MAX_GENE_IDS = 300
MIN_SCORE = 150
MAX_SCORE = 1000


def _clean_gene_ids(gene_ids) -> list[str]:
    if not isinstance(gene_ids, (list, tuple)):
        raise ValidationError('gene_ids must be an array of strings')
    cleaned, seen = [], set()
    for index, gene in enumerate(gene_ids):
        if not isinstance(gene, str):
            raise ValidationError(
                f'gene_ids[{index}] must be a string, got '
                f'{type(gene).__name__}')
        gene = gene.strip()
        if not gene:
            raise ValidationError(f'gene_ids[{index}] must not be empty')
        if gene not in seen:
            seen.add(gene)
            cleaned.append(gene)
    if not cleaned:
        raise ValidationError('gene_ids must not be empty')
    if len(cleaned) > MAX_GENE_IDS:
        raise InvalidValueError(
            f'too many gene_ids ({len(cleaned)} > {MAX_GENE_IDS})')
    return cleaned


def _score_threshold(value) -> int:
    try:
        score = int(value)
    except (TypeError, ValueError):
        raise InvalidValueError('score_threshold must be an integer') from None
    if not (MIN_SCORE <= score <= MAX_SCORE):
        raise InvalidValueError(
            f'score_threshold must be between {MIN_SCORE} and {MAX_SCORE}')
    return score


def string_network(*, gene_ids, genome_id, score_threshold=400) -> dict:
    """POST /v1/ppi/string/ 的服务实现。"""
    if not isinstance(genome_id, str) or not genome_id.strip():
        raise ValidationError('genome_id must be a non-empty string')
    genome_id = genome_id.strip()
    gene_ids = _clean_gene_ids(gene_ids)
    score = _score_threshold(score_threshold)

    logger.info('PPI: genome=%s genes=%d score=%d',
                genome_id, len(gene_ids), score)

    try:
        taxid = string_service.resolve_taxon(genome_id)
    except Exception as exc:  # noqa: BLE001
        logger.error('PPI: resolve_taxon failed: %s', exc)
        raise UpstreamError(
            f'failed to resolve STRING species for genome {genome_id}'
        ) from exc
    if not taxid:
        raise InvalidValueError(
            f'genome {genome_id} has no STRING species mapping')

    try:
        mapping, unmapped = string_service.map_genes_to_string(
            gene_ids, genome_id)
    except RuntimeError as exc:
        raise InvalidValueError(str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        logger.error('PPI: gene mapping failed: %s', exc)
        raise UpstreamError(f'gene mapping failed: {exc}') from exc

    if not mapping:
        raise NotFoundError(
            'no gene id could be mapped to STRING',
            details={'unmapped': unmapped[:10]})

    string_ids = [info['string_id'] for info in mapping.values()]
    try:
        edges = string_service.fetch_interactions(string_ids, taxid, score)
    except requests.Timeout as exc:
        raise UpstreamTimeoutError(
            'STRING API timed out; retry later or reduce gene count') from exc
    except requests.ConnectionError as exc:
        raise UpstreamError('STRING API is unavailable') from exc
    except requests.RequestException as exc:
        logger.error('PPI: STRING API failed: %s', exc)
        raise UpstreamError(f'STRING API call failed: {exc}') from exc

    elements = string_service.build_cytoscape_network(gene_ids, mapping, edges)
    if not elements['nodes']:
        raise NotFoundError('no nodes available to build a PPI network')

    note = ''
    if unmapped:
        note = (f'{len(unmapped)}/{len(gene_ids)} gene ids were not mapped to '
                f'STRING: {unmapped[:10]}')

    return {
        'elements': elements,
        'note': note,
        'stats': {
            'total_genes': len(gene_ids),
            'mapped_genes': len(mapping),
            'unmapped_genes': len(unmapped),
            'edges': len(elements['edges']),
        },
    }