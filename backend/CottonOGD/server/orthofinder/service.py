"""OrthoFinder 直系同源（Ortholog）/ 直系同源组（OG）/ HOG 查询工具。

数据来源
--------
* OG 成员关系：MySQL ``orthofinder_og_gene`` / ``orthofinder_orthogroup``
  （由 ``build_orthofinder_index`` 从当前 258 物种 Orthogroups.tsv 构建）。
* 真实 Ortholog 关系：``Orthologs/<species>.tsv.gz``，通过每物种 OG 偏移索引
  + indexed_gzip 随机读取（``build_orthofinder_ortholog_index``）。
* HOG：``Phylogenetic_Hierarchical_Orthogroups/N*.tsv``，通过行偏移索引
  + 每物种 gene→最深 HOG 倒排读取（``build_orthofinder_hog_index``）。
* 基因树 / MSA / 序列 / 统计 / 物种树：直接读结果目录，按需缓存。

兼容性
------
``mode='all'`` 仍表示“所选物种全部出现”（交集），``mode='any'`` 仍表示并集。
"""
from __future__ import annotations

import os
import re

from django.conf import settings
from django.core.cache import cache
from django.db.models import BooleanField, Count, OuterRef, Subquery

from CottonOGD.common.errors import InvalidValueError, NotFoundError, ValidationError
from CottonOGD.models import (
    GeneMaster,
    OrthofinderDuplication,
    OrthofinderOgGene,
    OrthofinderOrthogroup,
    Species_info,
    TranscriptMaster,
)
from CottonOGD.server import orthofinder_files as ofs

# OrthoFinder transcript id 末尾 .\d 版本号（如 Gano_01G009710.1）
_VERSION_RE = re.compile(r'\.\d+$')

CACHE_TTL_SHORT = 600      # 10 分钟：统计/物种列表
CACHE_TTL_LONG = 3600      # 1 小时：物种集合等稳定数据

_MAX_LIMIT = 500
_MAX_TANDEM_LIMIT = 5000

_LIST_SPLIT_RE = re.compile(r'[,|]')


def _strip_version(gid: str) -> str:
    return _VERSION_RE.sub('', gid) if gid else gid


def _split_genes(cell: str) -> list[str]:
    return [g.strip() for g in cell.split(',') if g.strip()]


def _split_list(raw) -> list[str]:
    """物种名列表：支持 list / 重复 query 参数 / 逗号或竖线分隔字符串。

    注意不能按空白拆分——物种名形如 ``G. hirsutum`` 本身含空格。
    """
    if raw is None:
        return []
    if isinstance(raw, str):
        raw = _LIST_SPLIT_RE.split(raw)
    return [str(x).strip() for x in raw if str(x).strip()]


def int_param(value, name, default=None, minimum=None, maximum=None):
    if value in (None, ''):
        return default
    try:
        val = int(value)
    except (TypeError, ValueError):
        raise InvalidValueError(f'{name} 必须为整数')
    if minimum is not None:
        val = max(minimum, val)
    if maximum is not None:
        val = min(maximum, val)
    return val


def _page(rows, total, limit, offset):
    return {
        'total': total,
        'limit': limit,
        'offset': offset,
        'has_more': (offset + len(rows)) < total,
    }


def _resolve_genemaster_bulk(by_species: dict[str, list[str]]) -> dict[tuple[str, str], str | None]:
    """跨物种批量解析 genemaster（2 条 SQL，避免每物种一次查询）。"""
    all_genes = {g for genes in by_species.values() for g in genes}
    if not all_genes:
        return {}
    candidates = all_genes | {_strip_version(g) for g in all_genes}
    trs = list(
        TranscriptMaster.objects
        .filter(genome__name__in=list(by_species), transcriptid__in=candidates)
        .values('genome__name', 'transcriptid', 'id_id')
    )
    tr_map = {(r['genome__name'], r['transcriptid']): r['id_id'] for r in trs}
    gm_ids = {r['id_id'] for r in trs}
    gm_map = dict(GeneMaster.objects.filter(id__in=gm_ids).values_list('id', 'geneid'))
    out: dict[tuple[str, str], str | None] = {}
    for species, genes in by_species.items():
        for g in genes:
            pk = tr_map.get((species, g)) or tr_map.get((species, _strip_version(g)))
            out[(species, g)] = gm_map.get(pk) if pk else None
    return out


def _build_species_members(og_code: str, species_filter=None) -> tuple[list[dict], int]:
    """返回某 OG 跨物种成员（含 genemaster 解析）与物种数。"""
    qs = OrthofinderOgGene.objects.filter(og_code=og_code)
    if species_filter:
        qs = qs.filter(species__in=species_filter)
    rows = list(qs.values('species', 'geneid'))
    by_species: dict[str, list[str]] = {}
    for r in rows:
        by_species.setdefault(r['species'], []).append(r['geneid'])

    members: list[dict] = []
    sp_names = set(by_species.keys())
    disp = dict(Species_info.objects.filter(name__in=sp_names)
                .values_list('name', 'alias'))
    gm_all = _resolve_genemaster_bulk(by_species)
    for species in sorted(by_species, key=lambda s: -len(by_species[s])):
        geneids = by_species[species]
        members.append({
            'species': species,
            'display_name': disp.get(species) or species,
            'n': len(geneids),
            'genes': [
                {'ortho_gene': g, 'genemaster_geneid': gm_all.get((species, g))}
                for g in geneids
            ],
        })
    return members, len(by_species)


def _relation_type(members: list[dict]) -> str:
    """依据物种成员数粗略判定主关系类型（仅用于 OG 概览）。"""
    present = [m['n'] for m in members]
    if not present:
        return 'none'
    if all(n == 1 for n in present):
        return 'one_to_one'
    if len(present) == 2:
        a, b = present
        if a == 1 and b > 1:
            return 'many_to_one'
        if a > 1 and b == 1:
            return 'one_to_many'
        return 'many_to_many'
    return 'many_to_many' if any(n > 1 for n in present) else 'one_to_one'


def _species_set() -> set[str]:
    """已导入 OG 索引的物种集合（缓存，避免每次 DISTINCT 扫描 1700 万行）。"""
    key = 'orthofinder:species_set:v1'
    val = cache.get(key)
    if val is not None:
        return set(val)
    val = list(OrthofinderOgGene.objects.values_list('species', flat=True).distinct())
    cache.set(key, val, CACHE_TTL_LONG)
    return set(val)


# ---------------------------------------------------------------------------
# 基因 -> OG
# ---------------------------------------------------------------------------
def gene_orthogroup_summary(geneid):
    """基因所属 OG 的轻量概览（不展开跨物种成员）。

    大 OG 可有数万成员（如 OG0000000 达 66,532），完整展开
    （genemaster 批量解析 + 每物种计数）耗时超分钟级，不适合嵌入
    基因详情等高频接口；这里只查成员关系与 OG 元数据，毫秒级返回。
    需要完整成员时走 ``gene_orthogroups`` / ``orthogroup_detail``。
    """
    geneid = (geneid or '').strip()
    if not geneid:
        return []

    candidates = {geneid, _strip_version(geneid)}
    rows = list(
        OrthofinderOgGene.objects.filter(geneid__in=candidates)
        .values('og_code', 'geneid').order_by('og_code')
    )
    if not rows:
        return []

    og_codes = {row['og_code'] for row in rows}
    metas = {
        og.og_code: og
        for og in OrthofinderOrthogroup.objects.filter(og_code__in=og_codes)
    }
    return [{
        'og_code': row['og_code'],
        'gene_count': metas[row['og_code']].gene_count
        if row['og_code'] in metas else None,
        'species_count': metas[row['og_code']].species_count
        if row['og_code'] in metas else None,
        'is_single_copy': metas[row['og_code']].is_single_copy
        if row['og_code'] in metas else None,
        'ortho_gene': row['geneid'],
    } for row in rows]


def gene_orthogroups(geneid):
    """基因 -> 所属 OG -> 跨物种成员。"""
    geneid = (geneid or '').strip()
    if not geneid:
        raise ValidationError('geneid is required')

    candidates = {geneid, _strip_version(geneid)}
    og_rows = list(
        OrthofinderOgGene.objects.filter(geneid__in=candidates)
        .values_list('og_code', flat=True).distinct()
    )
    if not og_rows:
        return {'query_gene': geneid, 'found': False, 'orthogroups': []}

    orthogroups = []
    for og_code in og_rows:
        members, n_sp = _build_species_members(og_code)
        og_meta = OrthofinderOrthogroup.objects.filter(og_code=og_code).first()
        orthogroups.append({
            'og_code': og_code,
            'species_count': n_sp,
            'gene_count': og_meta.gene_count if og_meta else sum(m['n'] for m in members),
            'is_single_copy': og_meta.is_single_copy if og_meta else False,
            'relation_type': _relation_type(members),
            'species_members': members,
        })

    return {'query_gene': geneid, 'found': True, 'orthogroups': orthogroups}


# ---------------------------------------------------------------------------
# OG 详情
# ---------------------------------------------------------------------------
def orthogroup_detail(og_code, *, species=None, include_genes=True):
    """OG -> 全部跨物种成员。"""
    og_code = (og_code or '').strip()
    if not og_code:
        raise ValidationError('og_code is required')

    og_meta = OrthofinderOrthogroup.objects.filter(og_code=og_code).first()
    if og_meta is None:
        return {'found': False, 'og_code': og_code}

    species_filter = _split_list(species) or None
    members, n_sp = _build_species_members(og_code, species_filter)
    if not include_genes:
        for m in members:
            m.pop('genes', None)
    return {
        'found': True,
        'og_code': og_code,
        'species_count': og_meta.species_count if not species_filter else n_sp,
        'selected_species_count': n_sp if species_filter else None,
        'gene_count': og_meta.gene_count,
        'is_single_copy': og_meta.is_single_copy,
        'relation_type': _relation_type(members),
        'species_members': members,
    }


# ---------------------------------------------------------------------------
# 按物种筛选 OG
# ---------------------------------------------------------------------------
def orthogroups_by_species(*, species=None, mode='all', og_code='',
                           og_code_like='', min_genes=None, max_genes=None,
                           min_species=None, max_species=None,
                           min_selected_species=None, max_selected_species=None,
                           sort=None, limit=50, offset=0):
    """从物种筛选 OG（交集 / 并集 + 元数据筛选 + 分页）。"""
    limit = int_param(limit, 'limit', 50, 1, _MAX_LIMIT)
    offset = int_param(offset, 'offset', 0, 0)
    min_genes = int_param(min_genes, 'min_genes')
    max_genes = int_param(max_genes, 'max_genes')
    min_species = int_param(min_species, 'min_species')
    max_species = int_param(max_species, 'max_species')
    min_sel = int_param(min_selected_species, 'min_selected_species')
    max_sel = int_param(max_selected_species, 'max_selected_species')

    species = _split_list(species)
    mode = (mode or 'all').strip().lower()
    if mode not in ('all', 'any'):
        raise InvalidValueError("mode must be 'all' or 'any'")

    og_code = (og_code or '').strip()
    og_like = (og_code_like or '').strip()
    sort = (sort or ('selected_species' if species else 'og_code')).strip()

    meta_qs = OrthofinderOrthogroup.objects.all()
    if og_code:
        meta_qs = meta_qs.filter(og_code=og_code)
    if og_like:
        meta_qs = meta_qs.filter(og_code__icontains=og_like)
    if min_genes is not None:
        meta_qs = meta_qs.filter(gene_count__gte=min_genes)
    if max_genes is not None:
        meta_qs = meta_qs.filter(gene_count__lte=max_genes)
    if min_species is not None:
        meta_qs = meta_qs.filter(species_count__gte=min_species)
    if max_species is not None:
        meta_qs = meta_qs.filter(species_count__lte=max_species)

    known = set()
    if species:
        known = set(Species_info.objects.filter(name__in=species)
                    .values_list('name', flat=True)) & _species_set()
        if not known:
            return {
                'found': False, 'mode': mode, 'species': species,
                'total': 0, 'limit': limit, 'offset': offset,
                'orthogroups': [],
            }

        # 单条 SQL 完成：成员聚合 + 元数据子查询 + HAVING 筛选 + 排序 + 分页。
        meta_sub = OrthofinderOrthogroup.objects.filter(og_code=OuterRef('og_code'))
        member_qs = (
            OrthofinderOgGene.objects
            .filter(species__in=known,
                    og_code__in=meta_qs.values('og_code'))
            .values('og_code')
            .annotate(
                n_sp=Count('species', distinct=True),
                gene_count=Subquery(meta_sub.values('gene_count')[:1]),
                species_count=Subquery(meta_sub.values('species_count')[:1]),
                is_single_copy=Subquery(meta_sub.values('is_single_copy')[:1],
                                        output_field=BooleanField()),
            )
        )
        if mode == 'all':
            member_qs = member_qs.filter(n_sp=len(known))
        if min_sel is not None:
            member_qs = member_qs.filter(n_sp__gte=min_sel)
        if max_sel is not None:
            member_qs = member_qs.filter(n_sp__lte=max_sel)

        total = member_qs.count()
        order = {
            'gene_count': '-gene_count',
            'species_count': '-species_count',
            'selected_species': '-n_sp',
            'og_code': 'og_code',
        }.get(sort, '-n_sp')
        page = list(member_qs.order_by(order, 'og_code')[offset:offset + limit])
        rows = [{
            'og_code': r['og_code'],
            'species_count': r['species_count'],
            'selected_species_count': r['n_sp'],
            'gene_count': r['gene_count'],
            'is_single_copy': bool(r['is_single_copy']),
        } for r in page]
    else:
        rows = list(meta_qs.values('og_code', 'gene_count', 'species_count',
                                   'is_single_copy'))
        for r in rows:
            r['selected_species_count'] = None
        if sort in ('gene_count', 'species_count'):
            rows.sort(key=lambda r: (-(r.get(sort) or 0), r['og_code']))
        else:
            rows.sort(key=lambda r: r['og_code'])
        total = len(rows)
        page = rows[offset:offset + limit]

    return {
        'found': True,
        'mode': mode,
        'species': sorted(known),
        'filters': {
            'og_code': og_code or None,
            'og_code_like': og_like or None,
            'min_genes': min_genes,
            'max_genes': max_genes,
            'min_species': min_species,
            'max_species': max_species,
            'min_selected_species': min_sel,
            'max_selected_species': max_sel,
            'sort': sort,
        },
        'total': total,
        'limit': limit,
        'offset': offset,
        'has_more': (offset + len(page)) < total,
        'orthogroups': page,
    }


# ---------------------------------------------------------------------------
# 物种列表
# ---------------------------------------------------------------------------
def species_list():
    """物种列表（来自 Species_info，复用显示名/类别），供前端下拉筛选。"""
    key = 'orthofinder:meta:v1'
    cached = cache.get(key)
    if cached is not None:
        return {'species': cached}
    names = _species_set()
    rows = list(
        Species_info.objects.filter(name__in=names)
        .values('name', 'alias', 'Cotton_Species', 'Genome_type', 'Category')
        .order_by('name')
    )
    cache.set(key, rows, CACHE_TTL_LONG)
    return {'species': rows}


# ---------------------------------------------------------------------------
# OG 成员平铺分页
# ---------------------------------------------------------------------------
def og_members(og_code, *, species=None, limit=50, offset=0):
    """OG 成员平铺分页，适合大 OG（最大 5,000+ 基因）。"""
    og_code = (og_code or '').strip()
    if not og_code:
        raise ValidationError('og_code is required')
    limit = int_param(limit, 'limit', 50, 1, _MAX_LIMIT)
    offset = int_param(offset, 'offset', 0, 0)

    qs = OrthofinderOgGene.objects.filter(og_code=og_code)
    species = _split_list(species)
    if species:
        qs = qs.filter(species__in=species)
    total = qs.count()
    rows = list(qs.order_by('species', 'geneid')
                .values('species', 'geneid')[offset:offset + limit])
    disp = dict(Species_info.objects.filter(
        name__in={r['species'] for r in rows}).values_list('name', 'alias'))
    by_species: dict[str, list[str]] = {}
    for r in rows:
        by_species.setdefault(r['species'], []).append(r['geneid'])
    gm_all = _resolve_genemaster_bulk(by_species)
    members = [{
        'species': r['species'],
        'display_name': disp.get(r['species']) or r['species'],
        'ortho_gene': r['geneid'],
        'genemaster_geneid': gm_all.get((r['species'], r['geneid'])),
    } for r in rows]
    return {
        'found': bool(total),
        'og_code': og_code,
        'members': members,
        **_page(members, total, limit, offset),
    }


# ---------------------------------------------------------------------------
# 真实 Ortholog 查询
# ---------------------------------------------------------------------------
def _resolve_gene_species(geneid: str) -> list[dict]:
    candidates = {geneid, _strip_version(geneid)}
    return list(
        OrthofinderOgGene.objects.filter(geneid__in=candidates)
        .values('species', 'og_code').distinct()
    )


def gene_orthologs(geneid, *, species='', partner_species='', og_code=''):
    """基因 -> 真实直系同源（来自 Orthologs/<species>.tsv.gz）。"""
    geneid = (geneid or '').strip()
    if not geneid:
        raise ValidationError('geneid is required')
    species = (species or '').strip()
    partner = (partner_species or '').strip()
    og_code = (og_code or '').strip()

    key = f'orthofinder:gene_orthologs:v1:{geneid}:{species}:{partner}:{og_code}'
    cached = cache.get(key)
    if cached is not None:
        return cached

    pairs = _resolve_gene_species(geneid)
    if species:
        pairs = [p for p in pairs if p['species'] == species]
    if og_code:
        pairs = [p for p in pairs if p['og_code'] == og_code]
    if not pairs:
        data = {'query_gene': geneid, 'found': False, 'results': []}
        cache.set(key, data, CACHE_TTL_SHORT)
        return data

    # 只查询该基因在 MySQL 中实际所属的 OG（不要遍历该物种全部 3 万多个 OG）
    by_species: dict[str, set[str]] = {}
    for p in pairs:
        by_species.setdefault(p['species'], set()).add(p['og_code'])

    results = []
    for sp, codes in by_species.items():
        try:
            og_list = ofs.orthologs_for_gene(
                sp, geneid, og_codes=sorted(codes),
                partner_species=partner or None)
        except ofs.OrthoFinderDataError as exc:
            results.append({'species': sp, 'error': str(exc)})
            continue
        if og_list:
            results.append({'species': sp, 'orthogroups': og_list})

    data = {
        'query_gene': geneid,
        'found': bool(results),
        'partner_species': partner or None,
        'results': results,
        'note': '数据来自 OrthoFinder Orthologues 输出；relation_type 依据该行两侧'
                '基因集合大小判定，不是“同 OG 即同源”的推断。',
    }
    cache.set(key, data, CACHE_TTL_SHORT)
    return data


# ---------------------------------------------------------------------------
# 两个 Genome 的共享 OG / 基因
# ---------------------------------------------------------------------------
def genome_pair(genome_a, genome_b, *, limit=50, offset=0, og_code=''):
    """两个 Genome 的共享 OG 及各自基因。

    返回的是“同一 OG 内的成员”，**不**声称这些基因互为 Ortholog。
    """
    genome_a = (genome_a or '').strip()
    genome_b = (genome_b or '').strip()
    if not genome_a or not genome_b:
        raise ValidationError('genome_a and genome_b are required')
    limit = int_param(limit, 'limit', 50, 1, _MAX_LIMIT)
    offset = int_param(offset, 'offset', 0, 0)
    og_code = (og_code or '').strip()

    known = {genome_a, genome_b} & _species_set()
    if len(known) < 2:
        return {'found': False, 'genome_a': genome_a, 'genome_b': genome_b,
                'total': 0, 'orthogroups': []}

    # 共享 OG = “A 的 OG 集合 ∩ B 的 OG 集合”。
    # 不要写成 GROUP BY og_code HAVING COUNT(DISTINCT species)=2：
    # MySQL 会选 uk_og_species_gene 做 index-for-group-by 全索引扫描，
    # 实测 17M 行耗时 54s；下面的 IN + DISTINCT 走 (species, og_code)
    # 索引，同一数据 0.12s。分页也必须在 SQL 层完成。
    a_codes = OrthofinderOgGene.objects.filter(species=genome_a).values('og_code')
    qs = (OrthofinderOgGene.objects
          .filter(species=genome_b, og_code__in=a_codes)
          .values('og_code').distinct())
    if og_code:
        qs = qs.filter(og_code=og_code)
    total = qs.count()
    page_codes = [r['og_code']
                  for r in qs.order_by('og_code')[offset:offset + limit]]

    rows = OrthofinderOgGene.objects.filter(
        og_code__in=page_codes, species__in=[genome_a, genome_b]
    ).values('og_code', 'species', 'geneid')
    grouped: dict[str, dict] = {}
    for r in rows:
        g = grouped.setdefault(r['og_code'], {genome_a: [], genome_b: []})
        g[r['species']].append(r['geneid'])
    meta = {o.og_code: o for o in OrthofinderOrthogroup.objects.filter(
        og_code__in=page_codes)}
    orthogroups = []
    for code in page_codes:
        genes = grouped.get(code, {genome_a: [], genome_b: []})
        orthogroups.append({
            'og_code': code,
            'gene_count': meta[code].gene_count if code in meta else None,
            'species_count': meta[code].species_count if code in meta else None,
            'genes_a': sorted(genes[genome_a]),
            'genes_b': sorted(genes[genome_b]),
        })
    return {
        'found': True,
        'genome_a': genome_a,
        'genome_b': genome_b,
        'relationship': 'shared_orthogroup_members',
        'note': '同一 OG 的成员不自动互为 Ortholog；真实 Ortholog 请查询 '
                '/v1/orthofinder/genes/orthologs/。',
        'orthogroups': orthogroups,
        **_page(orthogroups, total, limit, offset),
    }


# ---------------------------------------------------------------------------
# Gene -> HOG / HOG 详情
# ---------------------------------------------------------------------------
def gene_hog(geneid, *, species=''):
    """基因 -> 最具体（最深）HOG。"""
    geneid = (geneid or '').strip()
    if not geneid:
        raise ValidationError('geneid is required')
    species = (species or '').strip()

    key = f'orthofinder:gene_hog:v1:{geneid}:{species}'
    cached = cache.get(key)
    if cached is not None:
        return cached

    pairs = _resolve_gene_species(geneid)
    if species:
        pairs = [p for p in pairs if p['species'] == species]
    if not pairs:
        data = {'query_gene': geneid, 'found': False, 'hogs': []}
        cache.set(key, data, CACHE_TTL_SHORT)
        return data

    hogs = []
    seen_hog = set()
    for p in pairs:
        sp = p['species']
        try:
            hog_id = ofs.deepest_hog_for_gene(sp, geneid)
        except ofs.OrthoFinderDataError as exc:
            hogs.append({'species': sp, 'error': str(exc)})
            continue
        if not hog_id or hog_id in seen_hog:
            continue
        seen_hog.add(hog_id)
        try:
            row = ofs.read_hog_row(hog_id)
        except ofs.OrthoFinderDataError as exc:
            hogs.append({'species': sp, 'hog_id': hog_id, 'error': str(exc)})
            continue
        hogs.append({
            'species': sp,
            'hog_id': hog_id,
            'node': row['node'],
            'og_code': row['og_code'],
            'parent_clade': row['parent_clade'],
            'species_count': row['species_count'],
            'gene_count': row['gene_count'],
        })
    data = {'query_gene': geneid, 'found': bool(hogs), 'hogs': hogs}
    cache.set(key, data, CACHE_TTL_SHORT)
    return data


def hog_detail(hog_id):
    """HOG -> 成员基因（按物种分组）。"""
    hog_id = (hog_id or '').strip()
    if not hog_id:
        raise ValidationError('hog_id is required')
    key = f'orthofinder:hog_detail:v1:{hog_id}'
    cached = cache.get(key)
    if cached is not None:
        return cached
    try:
        row = ofs.read_hog_row(hog_id)
    except ofs.OrthoFinderDataError as exc:
        raise NotFoundError(str(exc), details={'hog_id': hog_id})
    data = {'found': True, **row}
    cache.set(key, data, CACHE_TTL_SHORT)
    return data


# ---------------------------------------------------------------------------
# 文件（序列 / 基因树 / MSA）
# ---------------------------------------------------------------------------
_KIND_SUBDIRS = {
    'sequences': ('Orthogroup_Sequences', '.fa'),
    'msa': ('MultipleSequenceAlignments', '.fa'),
}


def og_file(og_code, kind):
    """按 OG id 定位单个文件；返回 {'path': str}，不存在抛 NotFoundError。"""
    og_code = (og_code or '').strip()
    if not og_code:
        raise ValidationError('og_code is required')
    if kind not in _KIND_SUBDIRS:
        raise InvalidValueError('kind 必须是 sequences / msa / tree')
    results_dir = getattr(settings, 'ORTHOFINDER_RESULTS_DIR', None)
    if not results_dir:
        raise NotFoundError('OrthoFinder 结果目录未配置')
    subdir, ext = _KIND_SUBDIRS[kind]
    path = os.path.join(os.path.abspath(results_dir), subdir, f'{og_code}{ext}')
    if not os.path.isfile(path):
        raise NotFoundError(f'{og_code} 没有 {kind} 文件', details={'og_code': og_code})
    return {'path': path, 'filename': f'{og_code}{ext}'}


def gene_tree(og_code):
    """基因树：优先旧版单文件，其次合并文件偏移索引。

    返回 {'path': ...} 或 {'text': newick}；都没有时抛 NotFoundError。
    注意：og_code 会拼进文件名，故做路径校验。
    """
    og_code = (og_code or '').strip()
    if not og_code:
        raise ValidationError('og_code is required')
    if os.path.basename(og_code) != og_code or os.sep in og_code:
        raise InvalidValueError('og_code 非法')

    results_dir = getattr(settings, 'ORTHOFINDER_RESULTS_DIR', None)
    if results_dir:
        single = os.path.join(os.path.abspath(results_dir), 'Resolved_Gene_Trees',
                              f'{og_code}.treefile')
        if os.path.isfile(single):
            return {'path': single, 'filename': f'{og_code}.treefile'}

    try:
        newick = ofs.read_gene_tree(og_code)
    except ofs.OrthoFinderDataError:
        newick = None
    if newick:
        return {'text': newick, 'filename': f'{og_code}.treefile'}
    raise NotFoundError('该 OG 没有解析基因树（Resolved_Gene_Trees 未包含）',
                        details={'og_code': og_code})


# ---------------------------------------------------------------------------
# 基因复制事件（tandem / WGD）
# ---------------------------------------------------------------------------
def tandem(og_code, *, limit=2000, offset=0, include_events=True):
    """串联重复 / 基因复制汇总（基于 MySQL 索引表 orthofinder_duplication）。"""
    og_code = (og_code or '').strip()
    if not og_code:
        raise ValidationError('og_code is required')
    limit = int_param(limit, 'limit', 2000, 1, _MAX_TANDEM_LIMIT)
    offset = int_param(offset, 'offset', 0, 0)

    leaf_key = 'orthofinder:leaf_species:v1'
    leaf_species = cache.get(leaf_key)
    if leaf_species is None:
        leaf_species = set(Species_info.objects.values_list('name', flat=True))
        cache.set(leaf_key, list(leaf_species), CACHE_TTL_LONG)
    else:
        leaf_species = set(leaf_species)

    qs = OrthofinderDuplication.objects.filter(og_code=og_code)
    total = qs.count()
    if not total:
        return {}

    # 汇总按 iterator 流式统计，避免把极端 OG（近万条复制事件、186MB JSON）
    # 一次性物化；events 明细在 SQL 层分页返回。
    by_type: dict[str, int] = {}
    species_genes: dict[str, dict[str, int]] = {}
    for ev in qs.values('species_node', 'dup_type', 'genes1', 'genes2') \
            .iterator(chunk_size=2000):
        sp = ev['species_node']
        dtype = ev['dup_type']
        by_type[dtype] = by_type.get(dtype, 0) + 1
        if sp in leaf_species:
            sg = species_genes.setdefault(sp, {})
            for g in _split_genes(ev['genes1']) + _split_genes(ev['genes2']):
                sg[g] = sg.get(g, 0) + 1

    event_list = []
    if include_events:
        for ev in qs.order_by('id').values(
                'species_node', 'gene_tree_node', 'support', 'dup_type',
                'genes1', 'genes2')[offset:offset + limit]:
            event_list.append({
                'species': ev['species_node'],
                'type': ev['dup_type'],
                'support': ev['support'],
                'gene_tree_node': ev['gene_tree_node'],
                'genes1': _split_genes(ev['genes1']),
                'genes2': _split_genes(ev['genes2']),
            })

    species_out = {
        sp: [{'geneid': gid, 'n': cnt} for gid, cnt in sorted(g.items())]
        for sp, g in species_genes.items()
    }
    return {
        'og_code': og_code,
        'by_type': by_type,
        'species': species_out,
        'total_events': total,
        'limit': limit,
        'offset': offset,
        'has_more': include_events and (offset + len(event_list)) < total,
        'events': event_list,
    }


# ---------------------------------------------------------------------------
# 物种树 / 统计
# ---------------------------------------------------------------------------
def species_tree_newick():
    try:
        return ofs.species_tree_newick()
    except ofs.OrthoFinderDataError as exc:
        raise NotFoundError(str(exc))


def species_tree(*, include_nodes=True):
    """物种树结构 JSON（newick、节点、叶、父子关系）。"""
    try:
        data = ofs.species_tree_structure()
    except ofs.OrthoFinderDataError as exc:
        raise NotFoundError(str(exc))
    return {
        'newick': data['newick'],
        'root': data['root'],
        'leaf_count': len(data['leaves']),
        'leaves': data['leaves'],
        'leaf_parent': data['leaf_parent'],
        'nodes': data['nodes'] if include_nodes else None,
    }


def statistics(*, stype='overall', kind='totals', species_a=None,
               species_b=None, scope='orthogroup', og_code=None):
    """读取 Comparative_Genomics_Statistics 下的统计文件。"""
    stype = (stype or 'overall').lower()
    try:
        if stype == 'overall':
            return {'type': stype, **ofs.statistics_overall()}
        if stype == 'per_species':
            return {'type': stype, **ofs.statistics_per_species()}
        if stype == 'orthologs':
            kind = (kind or 'totals').lower()
            data = ofs.ortholog_stats(kind)
            if species_a and species_b:
                # 给定配对时只返回单值，避免把 258×258 的大矩阵重复传给前端
                value = data['matrix'].get(species_a, {}).get(species_b)
                return {'type': stype, 'kind': kind,
                        'species_a': species_a,
                        'species_b': species_b, 'value': value}
            return {'type': stype, **data}
        if stype == 'duplications':
            scope = (scope or 'orthogroup').lower()
            if scope == 'species_node':
                return {'type': stype, 'scope': scope,
                        'rows': ofs.duplications_per_species_tree_node()}
            data = ofs.duplications_per_orthogroup()
            if og_code:
                return {'type': stype, 'scope': scope, 'og_code': og_code,
                        'value': data.get(og_code)}
            return {'type': stype, 'scope': scope, 'rows': data}
        if stype == 'species_overlaps':
            return {
                'type': stype, 'available': False,
                'error': 'Orthogroups_SpeciesOverlaps.tsv 未由本次 OrthoFinder 运行生成',
            }
    except ofs.OrthoFinderDataError as exc:
        raise NotFoundError(str(exc))
    raise InvalidValueError(f'未知统计类型：{stype}')