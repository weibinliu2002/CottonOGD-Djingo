"""基因 ID 转换 —— 三源证据（liftOver / JCVI 共线性 / OrthoFinder 直系同源）。

为什么要三源合成
----------------
单独一种方法都有盲区：

* **liftOver / CrossMap**：只做坐标映射，再按区间重叠反查目标基因。
  区间落在基因密集区时会带回多个候选，不知道哪一个是真正的同源基因。
* **JCVI 共线性**：给出成对的 anchor 基因（source, target），
  但只覆盖共线性块内的基因，块外基因没有结果。
* **OrthoFinder**：给出经过全基因组聚类与物种树推断的直系同源关系，
  覆盖全部物种，但对“具体是哪一对、坐标是否对应”不敏感，
  且只存在于 OrthoFinder 跑过的物种集合内。

三者互相独立又互补：同一对基因被三种方法同时命中时，可信度最高。
本模块因此不重写任何转换算法，只做**证据聚合**：

* 坐标映射直接复用 ``server.conversion.service`` 的 CrossMap / liftOver 实现；
* 共线性直接读 ``server.synteny.service`` 的预计算 ``synteny.json``；
* 直系同源直接读 ``server.orthofinder_files`` 的 Orthologues 偏移索引。

置信度规则
----------
对每个目标基因统计“有多少个**可用**方法支持它”：

=====================  ============================================
支持方法数 / 可用方法数  置信度
=====================  ============================================
3 / 3                  high（三源同时命中）
2 / 2                  high（可用方法全部一致）
2 / 3                  medium
1 / 任意               low（只有单一来源）
0                       none（未映射）
=====================  ============================================
"""
from __future__ import annotations

import os
import re
from functools import lru_cache

from django.core.cache import cache

from CottonOGD.common.errors import ConfigurationError, InvalidValueError, NotFoundError, ValidationError
from CottonOGD.common.ids import clean_gene_id, dedupe, split_ids
from CottonOGD.models import GeneMaster, OrthofinderOgGene, TranscriptMaster
from CottonOGD.server.genes.locations import gene_coords_by_db_ids
from CottonOGD.server import orthofinder_files as ofs
from CottonOGD.server.conversion import service as conversion
from CottonOGD.server.synteny import service as syn

MAX_BATCH = 500
METHODS = ('liftover', 'jcvi', 'orthofinder')

_VERSION_RE = re.compile(r'\.\d+$')
_MAX_ISOFORMS = 9


def _orthofinder_available(genome: str) -> tuple[bool, str]:
    """OrthoFinder 可用 = 该物种有 Orthologues 数据 + 偏移索引已构建。"""
    key = f'idconv:of_available:{genome}'
    cached = cache.get(key)
    if cached is not None:
        return cached
    has_index = ofs.has_ortholog_index(genome)
    has_db = OrthofinderOgGene.objects.filter(species=genome).exists()
    if has_index and has_db:
        result = (True, '')
    elif not has_db:
        result = (False, '该基因组不在 OrthoFinder 结果中')
    else:
        result = (False, 'Orthologs 偏移索引未构建')
    cache.set(key, result, 3600)
    return result


def _jcvi_available(source: str, target: str) -> tuple[bool, str]:
    if os.path.isfile(syn._pair_json_path(source, target)) or os.path.isfile(
            syn._pair_json_path(target, source)):
        return (True, '')
    return (False, '该基因组对没有 jcvi 共线性结果')


def _sources(source: str, target: str, methods: tuple[str, ...]) -> dict:
    """逐个检查所选来源在该基因组对上的可用性与不可用原因。"""
    out = {}
    for method in methods:
        if method == 'liftover':
            chain = conversion.resolve_chain(source, target)
            out[method] = {
                'available': chain is not None,
                'reason': '' if chain else '该基因组对没有 chain 文件',
                'chain': os.path.basename(chain) if chain else None,
            }
        elif method == 'jcvi':
            ok, reason = _jcvi_available(source, target)
            out[method] = {'available': ok, 'reason': reason}
        elif method == 'orthofinder':
            ok, reason = _orthofinder_available(source)
            if ok:
                ok_target, reason_target = _orthofinder_available(target)
                if not ok_target:
                    ok, reason = False, reason_target
            out[method] = {'available': ok, 'reason': reason}
    return out


def _geneid_candidates(gene_id: str) -> set[str]:
    """基因级 ID 与转录本 ID 的候选集合（都用索引列精确匹配）。"""
    base = gene_id.strip()
    if not base:
        return set()
    stripped = _VERSION_RE.sub('', base)
    cands = {base}
    if stripped and stripped != base:
        cands.add(stripped)
    for root in ({base, stripped} if stripped else {base}):
        if not root:
            continue
        cands.update(f'{root}.{i}' for i in range(1, _MAX_ISOFORMS + 1))
    return cands


def _resolve_inputs(source_genome: str, gene_ids: list[str]) -> dict:
    """把用户输入的 ID 解析到 GeneMaster 级别，并取坐标。

    返回 ``{input_gid: {geneid, gene_master_id, transcripts, coords}}``。
    """
    # 默认 geneid 为 None：只有真正匹配到基因或转录本后才会回填
    out = {
        gid: {'input': gid, 'geneid': None, 'gene_master_id': None, 'transcripts': [], 'coords': None}
        for gid in gene_ids
    }
    # 先按基因 ID 精确/清洗后匹配
    norm = {gid: clean_gene_id(gid) for gid in gene_ids}
    lookup_values = set(gene_ids) | {n for n in norm.values() if n}
    by_value = {}
    for row in GeneMaster.objects.filter(
            genome__name=source_genome, geneid__in=lookup_values,
    ).values('id', 'geneid'):
        by_value.setdefault(row['geneid'], row)
    for gid in gene_ids:
        row = by_value.get(gid) or by_value.get(norm.get(gid) or '')
        if not row:
            continue
        out[gid]['geneid'] = row['geneid']
        out[gid]['gene_master_id'] = row['id']

    # 基因级 ID 匹配不到时，按转录本 ID 反查所属基因
    unresolved = [g for g in gene_ids if out[g]['gene_master_id'] is None]
    if unresolved:
        cands = set()
        for gid in unresolved:
            cands |= _geneid_candidates(gid)
        tr_rows = list(TranscriptMaster.objects.filter(
            genome__name=source_genome, transcriptid__in=cands,
        ).values('transcriptid', 'id_id'))
        if tr_rows:
            id2gene = dict(GeneMaster.objects.filter(
                id__in={r['id_id'] for r in tr_rows},
            ).values_list('id', 'geneid'))
            tr_map = {}
            for r in tr_rows:
                geneid = id2gene.get(r['id_id'])
                if not geneid:
                    continue
                tr_map.setdefault(r['transcriptid'], geneid)
            for gid in unresolved:
                for cand in _geneid_candidates(gid):
                    geneid = tr_map.get(cand)
                    if not geneid:
                        continue
                    out[gid]['geneid'] = geneid
                    break
        # 转录本解析出的基因再补一次 GeneMaster 记录
        resolved_genes = {
            r['geneid'] for r in out.values()
            if r['geneid'] and r['gene_master_id'] is None
        }
        if resolved_genes:
            for row in GeneMaster.objects.filter(
                    genome__name=source_genome, geneid__in=resolved_genes,
            ).values('id', 'geneid'):
                by_value.setdefault(row['geneid'], row)
        for gid in unresolved:
            geneid = out[gid]['geneid']
            if not geneid:
                continue
            if out[gid]['gene_master_id'] is not None:
                continue
            gm = by_value.get(geneid)
            if not gm:
                continue
            out[gid]['gene_master_id'] = gm['id']

    # 基因坐标直接查 genemaster（迁移 0067 已回填，无需读 GFF）
    ids = {r['gene_master_id'] for r in out.values() if r['gene_master_id'] is not None}
    id2coords = {}
    if ids:
        for db_id, coord in gene_coords_by_db_ids(ids).items():
            id2coords[db_id] = (
                coord['seqid'], coord['start'], coord['end'], coord['strand'],
            )
    for rec in out.values():
        if rec['gene_master_id'] is None:
            continue
        rec['coords'] = id2coords.get(rec['gene_master_id'])

    for gid, rec in out.items():
        rec['transcripts'] = sorted(_geneid_candidates(gid)) if rec['geneid'] else []
    return out


def _evidence_liftover(source, target, inputs, chain_path, tool, min_match, min_map_ratio):
    """返回 {input_gid: {"genes": [...], "intervals": [...]}}。"""
    out = {}
    indexed = [(gid, rec) for gid, rec in inputs.items() if rec['coords'] is not None]
    if not indexed:
        return {gid: {'intervals': [], 'genes': []} for gid in inputs}
    if tool == 'crossmap' and conversion.crossmap_lib_available():
        conversion.load_chain(chain_path)
    if tool == 'liftover':
        # 批量走 liftOver 子进程，用临时 ID g<idx> 回填结果
        bed_rows = []
        for idx, (gid, rec) in enumerate(indexed):
            chrom, start, end, _strand = rec['coords']
            bed_rows.append((chrom, start - 1, end, f'g{idx}'))
        mapped = conversion.run_liftover(chain_path, bed_rows, min_match)
        for idx, (gid, _rec) in enumerate(indexed):
            out[gid] = {'intervals': conversion.dedupe_intervals(mapped.get(f'g{idx}', []))}
    else:
        for gid, rec in indexed:
            chrom, start, end, strand = rec['coords']
            intervals, _ratio = conversion.map_query(
                tool, chain_path, chrom, start, end, strand,
                min_match=min_match, min_map_ratio=min_map_ratio,
            )
            out[gid] = {'intervals': intervals}

    # 映射区间 -> 区间内基因
    for gid, rec in out.items():
        genes, seen = [], set()
        for iv in rec['intervals']:
            for gene in conversion.genes_in_region(target, iv['chr'], iv['start'], iv['end']):
                if gene['gene_id'] in seen:
                    continue
                seen.add(gene['gene_id'])
                genes.append(gene)
        rec['genes'] = genes
    return out


@lru_cache(maxsize=6)
def _jcvi_anchor_map(path, mtime_ns, size, reverse):
    """{source_anchor_gene: [(target_gene, block_id), ...]} + gene_index。"""
    data = syn._swapped_pair(path, mtime_ns, size) if reverse else syn._read_pair_json(path, mtime_ns, size)
    if not data:
        return None
    anchors = {}
    for block in (data.get('blocks') or []):
        block_id = block.get('block_id') or ''
        for src_gene, tgt_gene in zip(
                block.get('source_genes') or [], block.get('target_genes') or []):
            anchors.setdefault(src_gene, []).append((tgt_gene, block_id))
    return {
        'anchors': anchors,
        'gene_index': data.get('gene_index') or {},
        'alias': data.get('_alias_index') or {},
        'reversed': reverse,
    }


def _jcvi_pair(source, target):
    """正向优先；没有正向结果时用反向结果并交换两侧。"""
    forward = syn._pair_json_path(source, target)
    try:
        st = os.stat(forward)
        return _jcvi_anchor_map(forward, st.st_mtime_ns, st.st_size, False)
    except OSError:
        pass
    reverse = syn._pair_json_path(target, source)
    try:
        st = os.stat(reverse)
        return _jcvi_anchor_map(reverse, st.st_mtime_ns, st.st_size, True)
    except OSError:
        return None


def _evidence_jcvi(source, target, inputs, pair):
    out = {}
    if not pair:
        return out
    anchors = pair['anchors']
    index = pair['gene_index']
    alias = pair['alias']
    for gid in inputs:
        hits, seen = [], set()
        for raw in syn._resolve_genes(index, alias, gid):
            for tgt_gene, block_id in anchors.get(raw, ()):
                key = (tgt_gene, block_id)
                if key in seen:
                    continue
                seen.add(key)
                info = index.get(tgt_gene) or {}
                hits.append({
                    'gene_id': tgt_gene,
                    'block_id': block_id,
                    'chr': info.get('chr'),
                    'start': info.get('start'),
                    'end': info.get('end'),
                    'strand': info.get('strand'),
                })
        out[gid] = {'candidates': hits}
    return out


def _evidence_orthofinder(source, target, inputs):
    """读取 Orthologues 文件，返回每个输入基因在目标基因组的直系同源。"""
    out = {gid: {'candidates': [], 'og_codes': []} for gid in inputs}
    all_cands = set()
    for rec in inputs.values():
        all_cands.update(rec['transcripts'])
    if not all_cands:
        return out
    rows = list(OrthofinderOgGene.objects.filter(
        species=source, geneid__in=all_cands,
    ).values('geneid', 'og_code'))
    gene2ogs = {}
    for r in rows:
        gene2ogs.setdefault(r['geneid'], set()).add(r['og_code'])

    for gid, rec in inputs.items():
        og_codes = set()
        query_genes = []
        for cand in rec['transcripts']:
            codes = gene2ogs.get(cand)
            if not codes:
                continue
            og_codes |= codes
            query_genes.append(cand)
        if not og_codes:
            continue
        query_genes = query_genes[:1]
        seen = set()
        for og in sorted(og_codes):
            try:
                groups = ofs.orthologs_for_gene(source, query_genes[0], [og], partner_species=target)
            except ofs.OrthoFinderDataError:
                continue
            for group in groups:
                for partner in group.get('partners') or []:
                    for gene in partner.get('genes') or []:
                        if gene in seen:
                            continue
                        seen.add(gene)
                        out[gid]['candidates'].append({
                            'gene_id': gene,
                            'og_code': og,
                            'relation_type': partner.get('relation_type'),
                            'query_gene_count': partner.get('query_gene_count'),
                            'partner_gene_count': partner.get('partner_gene_count'),
                        })
        out[gid]['og_codes'] = sorted(og_codes)
    return out


def _canonicalize_targets(target_genome, raw_ids):
    """把三种来源的目标 ID 统一到网站基因级 ID。"""
    raw_ids = {str(i) for i in raw_ids if i}
    canonical = {}
    if not raw_ids:
        return canonical
    # 1) 精确命中
    rows = list(GeneMaster.objects.filter(
        genome__name=target_genome, geneid__in=raw_ids,
    ).values('geneid'))
    exact = {r['geneid'] for r in rows}
    for i in raw_ids:
        if i in exact:
            canonical[i] = i
    # 2) 归一化后命中
    norm = {i: syn._normalize_gene_id(i) for i in raw_ids if i not in canonical}
    norm_values = {v for v in norm.values() if v}
    if norm_values:
        gm = {
            r['geneid'] for r in GeneMaster.objects.filter(
                genome__name=target_genome, geneid__in=norm_values,
            ).values('geneid')
        }
        for raw, value in norm.items():
            if value in gm:
                canonical[raw] = value
    # 3) 视为转录本 ID，反查所属基因
    remaining = [i for i in raw_ids if i not in canonical]
    if remaining:
        tr_rows = list(TranscriptMaster.objects.filter(
            genome__name=target_genome, transcriptid__in=remaining,
        ).values('transcriptid', 'id_id'))
        if tr_rows:
            id2gene = dict(GeneMaster.objects.filter(
                id__in={r['id_id'] for r in tr_rows},
            ).values_list('id', 'geneid'))
            for r in tr_rows:
                geneid = id2gene.get(r['id_id'])
                if not geneid:
                    continue
                canonical[r['transcriptid']] = geneid
    # 4) 兜底：归一化结果或原始 ID
    for raw in raw_ids:
        canonical.setdefault(raw, syn._normalize_gene_id(raw) or raw)
    return canonical


def _confidence(support_count, available_count):
    if support_count <= 0:
        return 'none'
    if support_count >= 3:
        return 'high'
    if support_count == 2:
        return 'high' if available_count <= 2 else 'medium'
    return 'low'


def _combine(gid, evidence, canonical, available):
    """单基因的三源证据合成（liftover 必选 + 交集优先）。

    liftover 可用时，候选必须被 liftover 坐标映射命中，否则直接丢弃；
    在此基础上，被 >=2 个来源共同命中的候选再取交集。
    """
    available_count = len(available)
    support = {}
    for method in METHODS:
        for item in (evidence.get(method) or []):
            raw = item['gene_id']
            key = canonical.get(raw, raw)
            rec = support.setdefault(key, {'methods': set(), 'raw': {}, 'meta': {}})
            rec['methods'].add(method)
            rec['raw'].setdefault(method, set()).add(raw)
            rec['meta'].setdefault(method, []).append(item)

    # 硬性门槛：liftover 可用时，没有坐标映射支持的候选一律排除
    if 'liftover' in available:
        support = {key: support[key] for key in support
                   if 'liftover' in support[key]['methods']}

    # 交集：被 >=2 个来源共同命中的候选（来源间互相印证；单个来源
    # 命中多个时取其并集与其它来源求交，只剩唯一共同候选即收敛为 1:1）
    if available_count >= 2:
        common = [key for key, rec in support.items()
                  if len(rec['methods']) >= 2]
        if common:
            support = {key: support[key] for key in common}

    candidates = []
    for gene_id, rec in support.items():
        count = len(rec['methods'])
        candidates.append({
            'gene_id': gene_id,
            'supporting_methods': sorted(rec['methods']),
            'support_count': count,
            'confidence': _confidence(count, available_count),
            'aliases': {m: sorted(v) for m, v in rec['raw'].items()},
            'block_ids': sorted({
                m.get('block_id') for m in rec['meta'].get('jcvi', []) if m.get('block_id')
            }),
            'og_codes': sorted({
                m.get('og_code') for m in rec['meta'].get('orthofinder', []) if m.get('og_code')
            }),
        })
    candidates.sort(key=lambda c: (-c['support_count'], c['gene_id']))
    best = candidates[0]['confidence'] if candidates else 'none'
    return {
        'gene_id': gid,
        'status': 'mapped' if candidates else 'unmapped',
        'confidence': best if candidates else 'none',
        'candidates': candidates,
    }


def parse_methods(value):
    """返回 (选中的来源, 未知来源集合)。"""
    if not value:
        return METHODS, set()
    items = split_ids(value) if isinstance(value, str) else [
        str(m).strip() for m in value if str(m).strip()
    ]
    names = [m.strip().lower() for m in items if m and m.strip()]
    unknown = {m for m in names if m not in METHODS}
    chosen = tuple(m for m in names if m in METHODS)
    return (chosen or METHODS), unknown


def gene_id_evidence(source_genome, target_genome, gene_ids, *,
                     methods=None, tool=None, min_match=None, min_map_ratio=None):
    """基因 ID 转换：三源证据合并 + 置信度。"""
    if not (source_genome and target_genome):
        raise ValidationError('source_genome 和 target_genome 必填')
    if source_genome == target_genome:
        raise InvalidValueError('source_genome 与 target_genome 不能相同')

    gene_ids = dedupe(split_ids(gene_ids))
    if not gene_ids:
        raise ValidationError('gene_ids 不能为空')
    if len(gene_ids) > MAX_BATCH:
        raise InvalidValueError(f'一次最多 {MAX_BATCH} 个基因 ID')

    methods, unknown = parse_methods(methods)
    if unknown:
        raise InvalidValueError(
            f"未知的 methods: {', '.join(sorted(unknown))}",
            details={'allowed': list(METHODS)},
        )
    tool, min_match, min_map_ratio = conversion.parse_tool_params(tool, min_match, min_map_ratio)

    sources = _sources(source_genome, target_genome, methods)
    available = tuple(m for m in methods if sources[m]['available'])
    if not available:
        raise NotFoundError(
            f'{source_genome} -> {target_genome} 没有任何可用证据来源',
            details={'sources': sources},
        )

    inputs = _resolve_inputs(source_genome, gene_ids)
    found = [g for g, rec in inputs.items() if rec['geneid']]
    if not found:
        return {
            'source_genome': source_genome,
            'target_genome': target_genome,
            'sources': sources,
            'results': [
                {'gene_id': g, 'status': 'not_found', 'confidence': 'none', 'candidates': []}
                for g in gene_ids
            ],
            'summary': {
                'total': len(gene_ids),
                'mapped': 0,
                'high': 0,
                'medium': 0,
                'low': 0,
                'none': len(gene_ids),
            },
        }

    evidence = {}
    # 单个来源失败只降级该来源，不影响其他来源
    if 'liftover' in available:
        try:
            evidence['liftover'] = _evidence_liftover(
                source_genome, target_genome, inputs,
                conversion.resolve_chain(source_genome, target_genome),
                tool, min_match, min_map_ratio,
            )
        except Exception as exc:
            sources['liftover']['available'] = False
            sources['liftover']['reason'] = f'坐标转换失败: {exc}'
            available = tuple(m for m in available if m != 'liftover')
    if 'jcvi' in available:
        try:
            evidence['jcvi'] = _evidence_jcvi(
                source_genome, target_genome, inputs,
                _jcvi_pair(source_genome, target_genome),
            )
        except Exception as exc:
            sources['jcvi']['available'] = False
            sources['jcvi']['reason'] = f'共线性读取失败: {exc}'
            available = tuple(m for m in available if m != 'jcvi')
    if 'orthofinder' in available:
        try:
            evidence['orthofinder'] = _evidence_orthofinder(source_genome, target_genome, inputs)
        except Exception as exc:
            sources['orthofinder']['available'] = False
            sources['orthofinder']['reason'] = f'直系同源读取失败: {exc}'
            available = tuple(m for m in available if m != 'orthofinder')
    if not available:
        raise ConfigurationError(
            '所有证据来源在该基因组对上均不可用',
            details={'sources': sources},
        )

    all_target_ids = set()
    for method, per_gene in evidence.items():
        key = 'genes' if method == 'liftover' else 'candidates'
        for rec in per_gene.values():
            for item in (rec.get(key) or []):
                all_target_ids.add(item['gene_id'])
    canonical = _canonicalize_targets(target_genome, all_target_ids)

    results, summary = [], {
        'total': len(gene_ids),
        'mapped': 0,
        'high': 0,
        'medium': 0,
        'low': 0,
        'none': 0,
    }
    for gid in gene_ids:
        rec = inputs[gid]
        if not rec['geneid']:
            result = {'gene_id': gid, 'status': 'not_found', 'confidence': 'none', 'candidates': []}
        else:
            merged = {
                'liftover': (evidence.get('liftover', {}).get(gid) or {}).get('genes', []),
                'jcvi': (evidence.get('jcvi', {}).get(gid) or {}).get('candidates', []),
                'orthofinder': (evidence.get('orthofinder', {}).get(gid) or {}).get('candidates', []),
            }
            result = _combine(gid, merged, canonical, available)
            result['source_gene'] = {
                'geneid': rec['geneid'],
                'transcripts_used': rec['transcripts'][:3],
                'coords': {
                    'chr': rec['coords'][0],
                    'start': rec['coords'][1],
                    'end': rec['coords'][2],
                    'strand': rec['coords'][3],
                } if rec['coords'] else None,
            }
            result['methods'] = {
                'liftover': {
                    'available': sources['liftover']['available'],
                    'hit': bool(merged['liftover']),
                    'target_genes': [g['gene_id'] for g in merged['liftover']],
                },
                'jcvi': {
                    'available': sources['jcvi']['available'],
                    'hit': bool(merged['jcvi']),
                    'candidates': merged['jcvi'],
                },
                'orthofinder': {
                    'available': sources['orthofinder']['available'],
                    'hit': bool(merged['orthofinder']),
                    'og_codes': (evidence.get('orthofinder', {}).get(gid) or {}).get('og_codes', []),
                    'candidates': merged['orthofinder'],
                },
            }
        results.append(result)
        summary['mapped'] += 1 if result['status'] == 'mapped' else 0
        summary[result['confidence']] += 1

    return {
        'source_genome': source_genome,
        'target_genome': target_genome,
        'tool': tool,
        'methods': list(available),
        'sources': sources,
        'confidence_rule': {
            'high': '3/3 来源命中，或可用来源（2 个）全部命中',
            'medium': '3 个可用来源中 2 个命中同一目标基因',
            'low': '仅 1 个来源命中',
            'none': '无命中',
        },
        'results': results,
        'summary': summary,
    }
