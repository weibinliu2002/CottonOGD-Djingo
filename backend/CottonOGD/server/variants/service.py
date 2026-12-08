"""变异数据服务：SyRI 结构变异、群体位点、密度与逐样本基因型。

收敛 views/variant_api.py。位点/结构变异查询走 ORM；逐样本 GT 走 tabix
（common.subprocess），不进 MySQL。
"""
from __future__ import annotations

import logging
import os
import re

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist
from django.db.models import Count

from CottonOGD.common.errors import (
    InvalidValueError,
    NotFoundError,
    ServiceError,
    UpstreamError,
    ValidationError,
)
from CottonOGD.common.subprocess import run_cmd
from CottonOGD.models import (
    Syri,
    Variant,
    VariationFile,
    VariationSet,
)

logger = logging.getLogger(__name__)

MAX_SYRI_ROWS = 2000
MAX_VARIANT_ROWS = 5000
MAX_REGION_SPAN = 1_000_000

_CHROM_RE = re.compile(r'^([ADad])(\d{2})$')


def _int_or_none(value):
    try:
        return int(value) if value not in (None, '', 'null') else None
    except (ValueError, TypeError):
        return None


def _clamp(value, default: int, maximum: int) -> int:
    number = _int_or_none(value)
    if number is None:
        number = default
    return max(1, min(number, maximum))


def _region_filter(qs, chrom=None, start=None, end=None, pos_field='pos'):
    if chrom:
        qs = qs.filter(chrom=chrom)
    if start is not None:
        qs = qs.filter(**{f'{pos_field}__gte': start})
    if end is not None:
        qs = qs.filter(**{f'{pos_field}__lte': end})
    return qs


# ---------------------------------------------------------------------------
# SyRI 结构变异
# ---------------------------------------------------------------------------
# SR（结构重排）与 SEQ（序列级注释）同表，按 son_type 集合区分。
SR_SON_TYPES = ('SYN', 'INV', 'TRANS', 'INVTR', 'DUP', 'INVDP')
SEQ_SON_TYPES = ('HDR', 'TDM', 'CPG', 'CPL')


def syri_pairs() -> dict:
    """已入库的成对比较组合（从 syri 表去重得出，无批次表）。"""
    rows = (Syri.objects
            .values('ref_genome_id', 'query_genome_id')
            .annotate(count=Count('id'))
            .order_by('ref_genome_id', 'query_genome_id'))
    return {'pairs': list(rows)}


def _resolve_pair(ref_genome_id=None, query_genome_id=None):
    ref_id = _int_or_none(ref_genome_id)
    query_id = _int_or_none(query_genome_id)
    if ref_id and query_id:
        return ref_id, query_id
    raise ValidationError(
        'ref_genome_id and query_genome_id are required')


def _syri_query(son_types, ref_genome_id=None, query_genome_id=None,
                chrom=None, start=None, end=None,
                son_type=None, limit=None) -> dict:
    ref_id, query_id = _resolve_pair(ref_genome_id, query_genome_id)
    chrom = (chrom or '').strip() or None
    # son_type 支持逗号分隔的多值（如 "SYN,INV"）
    wanted = [t.strip() for t in (son_type or '').split(',') if t.strip()]
    start, end = _int_or_none(start), _int_or_none(end)
    limit = _clamp(limit, 500, MAX_SYRI_ROWS)

    qs = Syri.objects.filter(ref_genome_id=ref_id,
                             query_genome_id=query_id,
                             son_type__in=son_types)
    if chrom:
        qs = qs.filter(ref_genome_chr=chrom)
    if wanted:
        qs = qs.filter(son_type__in=wanted)
    qs = _region_filter(qs, None, start, end, pos_field='ref_start')
    rows = list(qs.order_by('ref_genome_chr', 'ref_start')[:limit].values())

    stat_qs = Syri.objects.filter(ref_genome_id=ref_id,
                                  query_genome_id=query_id,
                                  son_type__in=son_types)
    type_stat = list(stat_qs.values('son_type')
                     .annotate(count=Count('id')).order_by('son_type'))
    return {'ref_genome_id': ref_id, 'query_genome_id': query_id,
            'count': len(rows), 'type_stat': type_stat, 'rows': rows}


def syri_structural(**kwargs) -> dict:
    return _syri_query(SR_SON_TYPES, **kwargs)


def syri_sequence(**kwargs) -> dict:
    return _syri_query(SEQ_SON_TYPES, **kwargs)


# ---------------------------------------------------------------------------
# 群体位点
# ---------------------------------------------------------------------------
def variant_sets() -> dict:
    rows = VariationSet.objects.values(
        'id', 'name', 'reference_genome', 'caller', 'sample_count')
    return {'sets': list(rows)}


def variant_region(*, set_id=None, chrom=None, start=None, end=None,
                   svtype=None, limit=None) -> dict:
    set_id = _int_or_none(set_id)
    if not set_id:
        raise ValidationError('set_id is required')
    chrom = (chrom or '').strip() or None
    svtype = (svtype or '').strip() or None
    start, end = _int_or_none(start), _int_or_none(end)
    limit = _clamp(limit, 1000, MAX_VARIANT_ROWS)

    qs = _region_filter(Variant.objects.filter(set_id=set_id),
                        chrom, start, end, pos_field='pos')
    if svtype:
        qs = qs.filter(svtype=svtype)
    rows = list(qs.order_by('chrom', 'pos')[:limit].values(
        'id', 'chrom', 'pos', 'end_pos', 'svtype', 'ref', 'alt', 'filter'))
    type_stat = list(Variant.objects.filter(set_id=set_id)
                     .values('svtype').annotate(count=Count('id'))
                     .order_by('svtype'))
    return {'set_id': set_id, 'count': len(rows), 'type_stat': type_stat,
            'rows': rows}


def variant_detail(variant_id=None) -> dict:
    variant_id = _int_or_none(variant_id)
    if not variant_id:
        raise ValidationError('id is required')
    try:
        v = Variant.objects.get(id=variant_id)
    except ObjectDoesNotExist:
        raise NotFoundError(f'variant not found: {variant_id}') from None
    return {
        'id': v.id, 'set_id': v.set_id, 'chrom': v.chrom, 'pos': v.pos,
        'end_pos': v.end_pos, 'svtype': v.svtype, 'ref': v.ref, 'alt': v.alt,
        'qual': v.qual, 'filter': v.filter, 'info_json': v.info_json,
    }


def variant_density(*, set_id=None, chrom=None, start=None, end=None,
                    bins=None) -> dict:
    set_id = _int_or_none(set_id)
    if not set_id:
        raise ValidationError('set_id is required')
    chrom = (chrom or '').strip()
    start, end = _int_or_none(start), _int_or_none(end)
    if not chrom or start is None or end is None:
        raise ValidationError('chrom, start and end are required')
    if end <= start:
        raise InvalidValueError('end must be greater than start')
    bins = _clamp(bins, 100, 1000)

    bin_size = (end - start + 1) / bins
    histogram = []
    total = 0
    for index in range(bins):
        b_start = start + int(index * bin_size)
        b_end = end if index == bins - 1 else start + int(
            (index + 1) * bin_size) - 1
        count = Variant.objects.filter(
            set_id=set_id, chrom=chrom, pos__gte=b_start, pos__lte=b_end,
        ).count()
        total += count
        histogram.append({'bin': index, 'start': b_start, 'end': b_end,
                          'count': count})
    return {
        'set_id': set_id, 'chrom': chrom, 'start': start, 'end': end,
        'bins': bins, 'bin_size': round(bin_size, 2), 'total': total,
        'histogram': histogram,
    }


# ---------------------------------------------------------------------------
# 逐样本基因型（tabix）
# ---------------------------------------------------------------------------
def display_to_vcf_contig(chrom: str, set_id: int) -> str:
    """A01/D13 -> 数据集内部 contig（GHIR_A01 或裸编号 1..26）。"""
    match = _CHROM_RE.match((chrom or '').strip())
    if not match:
        raise InvalidValueError(
            f"unsupported chromosome: {chrom!r}; expected A01..A13/D01..D13")
    sub, num = match.group(1).upper(), int(match.group(2))
    if set_id == 2:
        return f'GHIR_{sub}{num:02d}'
    return str(num + (0 if sub == 'A' else 13))


def _pan_file_for_chrom(files, chrom: str):
    target = f'1913g.{chrom.upper()}.final.vcf.gz'
    for vf in files:
        if os.path.basename(vf.path) == target:
            return vf
    return None


def _vcf_path(vf) -> str:
    return vf.path if os.path.isabs(vf.path) else os.path.join(
        settings.BASE_DIR, vf.path)


def variant_genotype(*, set_id=None, chrom=None, start=None, end=None,
                     pos=None, samples=None, fmt=None) -> dict:
    set_id = _int_or_none(set_id)
    if not set_id:
        raise ValidationError('set_id is required')
    chrom = (chrom or '').strip()
    if not chrom:
        raise ValidationError('chrom is required')
    start, end = _int_or_none(start), _int_or_none(end)
    pos = _int_or_none(pos)
    if pos is None:
        if start is None or end is None:
            raise ValidationError('pos or (start and end) is required')
        if end - start > MAX_REGION_SPAN:
            raise InvalidValueError('region exceeds 1 Mb; request smaller chunks')
    fmt = (fmt or 'GT').strip() or 'GT'

    vcf_chrom = display_to_vcf_contig(chrom, set_id)
    files = list(VariationFile.objects.filter(set_id=set_id, tabix_ready=True))
    vf = (_pan_file_for_chrom(files, chrom) if set_id == 1
          else (files[0] if files else None))
    if not vf:
        raise NotFoundError(
            f'no tabix-indexed VCF for set_id={set_id}, chrom={chrom}')
    vcf_path = _vcf_path(vf)
    if not os.path.exists(vcf_path):
        raise NotFoundError(f'VCF file not found: {vcf_path}')
    if not os.path.exists(vcf_path + '.tbi'):
        raise InvalidValueError(f'VCF is not tabix-indexed: {vcf_path}')

    region = f'{vcf_chrom}:{pos}-{pos}' if pos is not None \
        else f'{vcf_chrom}:{start}-{end}'

    sample_filter = None
    if samples:
        if isinstance(samples, str):
            sample_filter = [s.strip() for s in samples.split(',') if s.strip()]
        elif isinstance(samples, (list, tuple)):
            sample_filter = [str(s).strip() for s in samples if str(s).strip()]

    header_samples: list[str] = []
    try:
        header = run_cmd(['tabix', '-H', vcf_path, region], timeout=120,
                         tool_name='tabix')
    except ServiceError:
        header = ''
    for line in header.split('\n'):
        if line.startswith('#CHROM'):
            header_samples = line.split('\t')[9:]
            break

    try:
        output = run_cmd(['tabix', '-f', vcf_path, region], timeout=120,
                         tool_name='tabix')
    except ServiceError as exc:
        raise UpstreamError(f'tabix query failed: {exc.message}',
                            details=exc.details) from exc

    records = []
    for line in output.strip().split('\n'):
        if not line:
            continue
        cols = line.split('\t')
        if cols[0].startswith('#CHROM'):
            header_samples = cols[9:]
            continue
        if cols[0].startswith('#'):
            continue
        if len(cols) < 9:
            continue
        fields = cols[8].split(':')
        try:
            gt_index = fields.index(fmt)
        except ValueError:
            gt_index = 0 if 'GT' in fields else None
        genotypes = {}
        for index, sample in enumerate(header_samples):
            if sample_filter and sample not in sample_filter:
                continue
            cell = cols[9 + index] if 9 + index < len(cols) else ''
            if gt_index is None:
                genotypes[sample] = cell
            else:
                parts = cell.split(':')
                genotypes[sample] = (parts[gt_index]
                                     if gt_index < len(parts) else cell)
        records.append({
            'chrom': chrom, 'pos': int(cols[1]), 'id': cols[2],
            'ref': cols[3], 'alt': cols[4], 'genotypes': genotypes,
        })

    return {
        'set_id': set_id, 'chrom': chrom,
        'start': pos if pos is not None else start,
        'end': pos if pos is not None else end,
        'samples': sample_filter if sample_filter else header_samples,
        'records': records,
    }