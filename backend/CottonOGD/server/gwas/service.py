"""GWAS 服务：性状 / 材料 / 表型 / 标记 / 关联结果查询。"""
from __future__ import annotations

from django.db.models import Q

from CottonOGD.common.errors import InvalidValueError, NotFoundError, ValidationError
from CottonOGD.models import (
    GwasAccession,
    GwasAssociation,
    GwasPhenotype,
    GwasTrait,
    Variant,
)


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


def traits() -> dict:
    rows = GwasTrait.objects.values('id', 'code', 'name', 'unit',
                                    'description')
    return {'traits': list(rows)}


def accessions(species=None) -> dict:
    qs = GwasAccession.objects.all()
    species = (species or '').strip() if isinstance(species, str) else species
    if species:
        qs = qs.filter(species=species)
    return {'accessions': list(qs.values('id', 'name', 'species',
                                         'population'))}


def phenotype(*, trait_code=None, accession=None) -> dict:
    trait_code = (trait_code or '').strip()
    accession = (accession or '').strip()

    joins = Q()
    if trait_code:
        trait = GwasTrait.objects.filter(code=trait_code).first()
        if not trait:
            raise NotFoundError(f'trait not found: {trait_code!r}')
        joins &= Q(trait_id=trait.id)
    if accession:
        acc = GwasAccession.objects.filter(name=accession).first()
        if not acc:
            raise NotFoundError(f'accession not found: {accession!r}')
        joins &= Q(accession_id=acc.id)

    rows = list(GwasPhenotype.objects.filter(joins).values(
        'accession_id', 'trait_id', 'value'))
    acc_map = dict(GwasAccession.objects.values_list('id', 'name'))
    trait_map = dict(GwasTrait.objects.values_list('id', 'code'))
    out = [{'accession': acc_map.get(row['accession_id']),
            'trait': trait_map.get(row['trait_id']),
            'value': row['value']} for row in rows]
    return {'count': len(out), 'rows': out}


def markers(*, set_id=None, chrom=None, start=None, end=None,
            limit=None) -> dict:
    set_id = _int_or_none(set_id)
    if not set_id:
        raise ValidationError('set_id is required')
    chrom = (chrom or '').strip() or None
    start, end = _int_or_none(start), _int_or_none(end)
    limit = _clamp(limit, 1000, 5000)

    qs = Variant.objects.filter(set_id=set_id)
    if chrom:
        qs = qs.filter(chrom=chrom)
    if start is not None:
        qs = qs.filter(pos__gte=start)
    if end is not None:
        qs = qs.filter(pos__lte=end)
    rows = list(qs.order_by('chrom', 'pos')[:limit].values(
        'id', 'chrom', 'pos', 'svtype', 'ref', 'alt'))
    return {'set_id': set_id, 'count': len(rows), 'rows': rows}


def associations(*, trait_code=None, chrom=None, start=None, end=None,
                 threshold=None, top_n=None) -> dict:
    trait_code = (trait_code or '').strip()
    chrom = (chrom or '').strip() or None
    start, end = _int_or_none(start), _int_or_none(end)
    top_n = _clamp(top_n, 100, 1000)

    qs = GwasAssociation.objects.all()
    if trait_code:
        trait = GwasTrait.objects.filter(code=trait_code).first()
        if trait:
            qs = qs.filter(trait_id=trait.id)
    if chrom:
        qs = qs.filter(chrom=chrom)
    if start is not None:
        qs = qs.filter(pos__gte=start)
    if end is not None:
        qs = qs.filter(pos__lte=end)
    if threshold not in (None, ''):
        try:
            qs = qs.filter(pvalue__lte=float(threshold))
        except (TypeError, ValueError):
            raise InvalidValueError('threshold must be a number') from None
    rows = list(qs.order_by('pvalue')[:top_n].values())
    return {'count': len(rows), 'rows': rows}