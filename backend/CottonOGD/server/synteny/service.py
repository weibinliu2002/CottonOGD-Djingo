"""共线性（jcvi 预计算）服务。

收敛 views/synteny_api.py 的查询逻辑：pair JSON 读取/缓存、反向 pair 视角
交换、基因 ID 归一化、microsynteny 图与 block 命中。
"""
from __future__ import annotations

import json
import logging
import os
import re
from functools import lru_cache

from django.conf import settings

from CottonOGD.common.errors import NotFoundError, ServiceError, ValidationError
from CottonOGD.common.ids import split_ids
from CottonOGD.common.paths import safe_filename
from CottonOGD.common.subprocess import run_cmd

logger = logging.getLogger(__name__)

# 预计算共线性结果的根目录：<BASE_DIR>/data/synteny/<source>_to_<target>/
SYNTENY_ROOT = os.path.join(str(settings.BASE_DIR), 'data', 'synteny')
_INPUT_DIR = os.path.join(SYNTENY_ROOT, 'input')

_GENE_ID_PREFIXES = ('gene-', 'rna-', 'evm.TU.', 'evm.model.', 'transcript:', 'mRNA:')
# 常见装饰后缀：-mRNA-1、.gene/.mrna、-JGI_xxx、版本号等
_GENE_ID_SUFFIXES = (
    re.compile(r'-mRNA-\d+$', re.I),
    re.compile(r'\.(?:gene|mrna|transcript)$', re.I),
    re.compile(r'-JGI[_-].*$', re.I),
    re.compile(r'[._-]v\d+(?:\.\d+)*$', re.I),
    re.compile(r'\.v?\d{1,4}$', re.I),
    re.compile(r'v\d+$', re.I),
)


def _normalize_gene_id(gid) -> str:
    """反复剥离已知前后缀，得到可直接比对的“干净”基因 ID。"""
    s = str(gid or '').strip()
    changed = True
    while changed and s:
        changed = False
        for prefix in _GENE_ID_PREFIXES:
            if s.startswith(prefix):
                s = s[len(prefix):]
                changed = True
        for pattern in _GENE_ID_SUFFIXES:
            stripped = pattern.sub('', s)
            if stripped != s:
                s = stripped
                changed = True
    return s


def _build_alias_index(gene_index) -> dict:
    """归一化 ID -> 原始基因 ID 列表，用于宽松查询。"""
    alias = {}
    for gid in gene_index:
        alias.setdefault(_normalize_gene_id(gid), []).append(gid)
    return alias


def _resolve_genes(index, alias, gid) -> list[str]:
    """把用户输入的基因 ID 解析成 gene_index 中的真实 ID 列表。"""
    gid = str(gid or '').strip()
    if not gid:
        return []
    if gid in index:
        return [gid]
    if alias:
        return list(alias.get(_normalize_gene_id(gid), ()))
    return []


def _pair_json_path(source_id, target_id) -> str:
    return os.path.join(SYNTENY_ROOT, f'{source_id}_to_{target_id}', 'synteny.json')


def pair_root(source_id, target_id) -> str:
    """``<SYNTENY_ROOT>/<source>_to_<target>``（无需存在）。"""
    return os.path.join(SYNTENY_ROOT, f'{source_id}_to_{target_id}')


def pair_work_dir(source_id, target_id) -> str:
    """``<pair_root>/work``：JCVI 产出的中间文件目录。"""
    return os.path.join(pair_root(source_id, target_id), 'work')


def _pair_work_dir(source_id, target_id) -> str:
    return pair_work_dir(source_id, target_id)


@lru_cache(maxsize=8)
def _bed_strands(path, mtime_ns, size) -> dict:
    """读取 BED 第 4/6 列，得到 基因ID -> 链方向。"""
    table = {}
    with open(path, 'r', encoding='utf-8', errors='replace') as fh:
        for line in fh:
            parts = line.rstrip('\n').split('\t')
            if len(parts) >= 6 and parts[5] in ('+', '-'):
                table[parts[3]] = parts[5]
    return table


def _fix_strands(data, gene_index, path) -> None:
    """gene_index 缺链方向时，从同目录 work/<genome>.bed 补齐。"""
    # 真实产物里 gene_index 值应为 dict；非 dict 条目直接跳过，避免整页失败。
    if not any(isinstance(v, dict) and v.get('strand') in ('+', '-')
               for v in gene_index.values()):
        return
    work_dir = os.path.join(os.path.dirname(path), 'work')
    for genome_key, genome_id in (('source', data.get('source_id')), ('target', data.get('target_id'))):
        if not genome_id:
            continue
        bed = os.path.join(work_dir, f'{genome_id.replace(".", "_")}.bed')
        try:
            st = os.stat(bed)
        except OSError:
            continue
        table = _bed_strands(bed, st.st_mtime_ns, st.st_size)
        for gid, info in gene_index.items():
            if not isinstance(info, dict) or info.get('genome') != genome_key:
                continue
            if info.get('strand') in ('+', '-'):
                continue
            strand = table.get(gid)
            if not strand:
                continue
            info['strand'] = strand


@lru_cache(maxsize=8)
def _read_pair_json(path, mtime_ns, size):
    """读取并缓存单个方向对的 synteny.json（附带别名索引、链补齐）。"""
    try:
        with open(path, 'r', encoding='utf-8') as fh:
            data = json.load(fh)
    except (ValueError, OSError) as exc:
        logger.error('synteny: failed to read %s: %s', path, exc)
        return None
    if not isinstance(data, dict):
        # 预计算产物损坏时返回 None，让上层按“无该方向对”处理，而不是抛 500。
        logger.error('synteny: unexpected json structure in %s', path)
        return None
    gene_index = data.get('gene_index')
    if not isinstance(gene_index, dict):
        gene_index = {}
    data['gene_index'] = gene_index
    data['_alias_index'] = _build_alias_index(gene_index)
    _fix_strands(data, gene_index, path)
    return data


def _load_pair(source_id, target_id):
    path = _pair_json_path(source_id, target_id)
    try:
        st = os.stat(path)
    except OSError:
        return None
    return _read_pair_json(path, st.st_mtime_ns, st.st_size)


def _swap_pair_data(data):
    """把 A->B 的结果整体翻转为 B->A 视角。"""
    out = dict(data)
    out['source_id'], out['target_id'] = data.get('target_id'), data.get('source_id')
    swap = {'target': 'source', 'source': 'target'}

    gene_index = {}
    for gid, info in (data.get('gene_index') or {}).items():
        info = dict(info)
        info['genome'] = swap.get(info.get('genome'), info.get('genome'))
        gene_index[gid] = info
    out['gene_index'] = gene_index
    out['_alias_index'] = data.get('_alias_index') or _build_alias_index(gene_index)

    out['blocks'] = [
        {**blk,
         'source_genes': list(blk.get('target_genes') or []),
         'target_genes': list(blk.get('source_genes') or [])}
        for blk in (data.get('blocks') or [])
    ]

    sankey = data.get('sankey') or {}
    links = []
    for link in (sankey.get('links') or []):
        block_id = link.get('block_id') or ''
        if '->' in block_id:
            left, right = block_id.split('->', 1)
            block_id = f'{right}->{left}'
        links.append({
            'source': link.get('target'),
            'target': link.get('source'),
            'value': link.get('value'),
            'block_id': block_id,
        })
    out['sankey'] = {
        'nodes': [{**node, 'genome': swap.get(node.get('genome'), node.get('genome'))}
                  for node in (sankey.get('nodes') or [])],
        'links': links,
    }
    return out


@lru_cache(maxsize=8)
def _swapped_pair(path, mtime_ns, size):
    data = _read_pair_json(path, mtime_ns, size)
    return _swap_pair_data(data) if data else None


def _load_pair_oriented(source_id, target_id):
    """优先读正向 pair，不存在时读反向并交换视角。返回 (data, reversed)。"""
    data = _load_pair(source_id, target_id)
    if data is not None:
        return data, False
    path = _pair_json_path(target_id, source_id)
    try:
        st = os.stat(path)
    except OSError:
        return None, False
    data = _swapped_pair(path, st.st_mtime_ns, st.st_size)
    if data is not None:
        return data, True
    return None, False


def list_available_pairs() -> dict:
    """列出所有已预计算的方向对。"""
    pairs = []
    if os.path.isdir(SYNTENY_ROOT):
        for name in os.listdir(SYNTENY_ROOT):
            if not os.path.exists(os.path.join(SYNTENY_ROOT, name, 'synteny.json')):
                continue
            if '_to_' not in name:
                continue
            source, target = name.rsplit('_to_', 1)
            pairs.append({'source': source, 'target': target})
    return {'pairs': pairs}


@lru_cache(maxsize=8)
def _bed_gene_set(path, mtime_ns, size) -> set:
    ids = set()
    with open(path, 'r', encoding='utf-8', errors='replace') as fh:
        for line in fh:
            parts = line.rstrip('\n').split('\t')
            if len(parts) >= 4:
                ids.add(_normalize_gene_id(parts[3]))
    return ids


@lru_cache(maxsize=4096)
def _genome_of_gene(gid) -> str:
    """在 input/*.bed 中反查基因所属基因组（先用 grep 缩小候选文件）。"""
    norm = _normalize_gene_id(gid)
    if not norm or not os.path.isdir(_INPUT_DIR):
        return ''
    beds = sorted(os.path.join(_INPUT_DIR, name) for name in os.listdir(_INPUT_DIR) if name.endswith('.bed'))
    candidates = beds
    try:
        stdout = run_cmd(['grep', '-l', '-F', '-m1', '--', norm, *beds], timeout=30, tool_name='grep')
        candidates = [p for p in stdout.splitlines() if p] or beds
    except ServiceError:
        candidates = beds
    for path in candidates:
        try:
            st = os.stat(path)
        except OSError:
            continue
        if norm in _bed_gene_set(path, st.st_mtime_ns, st.st_size):
            return os.path.basename(path)[:-len('.bed')]
    return ''


def _bed_has_gene(genome, gid) -> bool:
    if not genome:
        return False
    path = os.path.join(_INPUT_DIR, f'{genome}.bed')
    try:
        st = os.stat(path)
    except OSError:
        return False
    return _normalize_gene_id(gid) in _bed_gene_set(path, st.st_mtime_ns, st.st_size)


def _classify_unresolved(data, unresolved):
    """把未解析 ID 分为“在注释中但不在该块内”和“完全未知”两类。"""
    genomes = [data.get('source_id'), data.get('target_id')]
    in_annotation, unknown = [], []
    for gid in unresolved:
        if any(_bed_has_gene(genome, gid) for genome in genomes if genome):
            in_annotation.append(gid)
        else:
            unknown.append(gid)
    return in_annotation, unknown


def _candidate_pairs_for_genes(gene_ids):
    """根据前几个基因推断可能相关的 pair 列表。"""
    genomes = set()
    for gid in list(gene_ids)[:5]:
        genome = _genome_of_gene(gid)
        if not genome:
            continue
        genomes.add(genome)
    if not genomes:
        return []
    return [p for p in list_available_pairs()['pairs']
            if p['source'] in genomes or p['target'] in genomes]


def _validate_genome_id(value, name: str) -> str:
    value = str(value or '').strip()
    if value:
        safe_filename(value)
    return value


def genome_synteny(source: str, target: str, *, chromosome: str = '', include_blocks: bool = False) -> dict:
    """GET|POST /v1/synteny/genome/ 的服务实现。"""
    source = _validate_genome_id(source, 'source')
    target = _validate_genome_id(target, 'target')
    if not (source and target):
        raise ValidationError('source and target genome ids are required')

    data, reversed_pair = _load_pair_oriented(source, target)
    if data is None:
        raise NotFoundError(
            f'no precomputed jcvi synteny for {source} -> {target}',
            details={'pairs': list_available_pairs()['pairs']},
        )
    gene_index = data.get('gene_index') or {}
    # blocks/sankey 可能为 null（不同版本产物），统一归一为可迭代结构。
    blocks = data.get('blocks') or []
    sankey = data.get('sankey') or {'nodes': [], 'links': []}

    if chromosome:
        # 按 source 首基因的染色体过滤块，并保留两端涉及该染色体的节点
        blocks = [
            b for b in blocks
            if b.get('source_genes')
            and gene_index.get(b['source_genes'][0], {}).get('chr') == chromosome
        ]
        keep = {chromosome} | {gene_index.get(g, {}).get('chr')
                               for b in blocks for g in b.get('target_genes', [])}
        keep.discard(None)
        sankey = {
            'nodes': [n for n in sankey.get('nodes', []) if n['name'] in keep],
            'links': [x for x in sankey.get('links', [])
                      if x['source'] in keep and x['target'] in keep],
        }

    payload = {
        # source_id / target_id 缺失时回退到请求参数，避免旧产物 KeyError。
        'source_id': data.get('source_id') or source,
        'target_id': data.get('target_id') or target,
        'chromosome': chromosome,
        'reversed': reversed_pair,
        'block_count': len(blocks),
        'gene_count': data.get('gene_count', len(gene_index)),
        'sankey': sankey,
        'figures': data.get('figures', {}),
    }
    if include_blocks or chromosome:
        payload['blocks'] = blocks
    return payload


def _resolve_pair_or_404(source, target):
    data, reversed_pair = _load_pair_oriented(source, target)
    if data is None:
        raise NotFoundError(f'no precomputed synteny for {source} -> {target}')
    return data, reversed_pair


def _block_for_hint(blocks, gene_index, alias, hint_ids) -> str | None:
    """由 ribbon_block 四端点（s1,s2,t1,t2）反查所在的块。

    同一基因常同时属于嵌套块（覆盖整臂的大块与点击的小块），gene_index 只记
    首次归属（往往是大块）；前端从桑葚图点进时会带上被点块的四个端点基因，
    端点同时出现在 source 侧和 target 侧的块即用户所指的块。
    """
    resolved = set()
    for gid in (hint_ids or []):
        resolved.update(_resolve_genes(gene_index, alias, gid))
    if not resolved:
        return None
    for block in blocks:
        if resolved & set(block.get('source_genes') or []):
            if resolved & set(block.get('target_genes') or []):
                return block['block_id']
    # 端点不全时退化为命中数最多的块
    best, best_hits = None, 0
    for block in blocks:
        hits = len(resolved & (set(block.get('source_genes') or [])
                               | set(block.get('target_genes') or [])))
        if hits > best_hits:
            best, best_hits = block['block_id'], hits
    return best


def microsynteny(gene_ids, *, source: str = '', target: str = '', block_hint: str = '') -> dict:
    """GET|POST /v1/synteny/micro/ 的服务实现。

    block_hint：逗号分隔的块端点基因（对应前端 ribbon_block 参数），
    用于在嵌套块中定位用户实际点击的块，而不是 gene_index 记录的大块。
    """
    gene_ids = split_ids(gene_ids)
    if not gene_ids:
        raise ValidationError('gene_ids is required')
    source = _validate_genome_id(source, 'source')
    target = _validate_genome_id(target, 'target')
    hint_ids = [g for g in split_ids(block_hint) if g]

    if not (source and target):
        for pair in _candidate_pairs_for_genes(gene_ids):
            data = _load_pair(pair['source'], pair['target'])
            if not data:
                continue
            index = data.get('gene_index') or {}
            alias = data.get('_alias_index') or {}
            if any(_resolve_genes(index, alias, g) for g in gene_ids):
                source, target = pair['source'], pair['target']
                break
    if not (source and target):
        raise NotFoundError(
            'could not resolve a precomputed pair for the given genes; '
            'pass source and target explicitly'
        )

    data, reversed_pair = _resolve_pair_or_404(source, target)
    gene_index = data.get('gene_index') or {}
    alias = data.get('_alias_index') or {}
    # 跳过缺 block_id 的坏块（旧产物/手工合并数据），保证后续索引可迭代。
    raw_blocks = [b for b in (data.get('blocks') or [])
                  if isinstance(b, dict) and b.get('block_id')]
    blocks = {b['block_id']: b for b in raw_blocks}

    hint_block_id = (_block_for_hint(raw_blocks, gene_index, alias, hint_ids)
                     if hint_ids else None)

    nodes, links, tracks = [], [], {}
    seen_genes = set()
    unresolved = []

    # 基因 -> 它所属的全部块（同一基因可出现在嵌套的多个块里）
    gene_blocks = {}
    for _blk in blocks.values():
        _bid = _blk['block_id']
        for _g in (_blk.get('source_genes') or []):
            gene_blocks.setdefault(_g, set()).add(_bid)
        for _g in (_blk.get('target_genes') or []):
            gene_blocks.setdefault(_g, set()).add(_bid)

    for gid in gene_ids:
        resolved = _resolve_genes(gene_index, alias, gid)
        if not resolved:
            unresolved.append(gid)
            continue
        for canonical in resolved:
            info = gene_index.get(canonical)
            if not info or canonical in seen_genes:
                continue
            seen_genes.add(canonical)

            anchor_block_id = hint_block_id or info['block_id']
            anchor_order = info['order']
            if hint_block_id:
                # 使用 hint 块内的真实位置，而非 gene_index 记录的大块位置
                hint_block = blocks.get(hint_block_id)
                for key in ('source_genes', 'target_genes'):
                    seq = hint_block.get(key) or []
                    if canonical in seq:
                        anchor_order = seq.index(canonical)
                        break
            nodes.append({
                'id': canonical,
                'display_id': _normalize_gene_id(canonical),
                'genome': info['genome'],
                'chr': info['chr'],
                'start': info['start'],
                'end': info['end'],
                'strand': info['strand'],
                'block_id': anchor_block_id,
                'order': anchor_order,
            })

            block_ids = gene_blocks.get(canonical, {anchor_block_id})
            for _bid in block_ids:
                _block = blocks.get(_bid)
                if not _block:
                    continue
                for side, key in (('source', 'source_genes'), ('target', 'target_genes')):
                    bucket = tracks.setdefault(side, [])
                    seen_in_block = set()
                    for pos, gene in enumerate(_block.get(key) or []):
                        if gene in seen_in_block:
                            continue
                        info2 = gene_index.get(gene)
                        if not info2:
                            continue
                        bucket.append({
                            'id': gene,
                            'display_id': _normalize_gene_id(gene),
                            'chr': info2['chr'],
                            'start': info2['start'],
                            'end': info2['end'],
                            'strand': info2['strand'],
                            'block_id': _block['block_id'],
                            'order': pos,
                            'query': gene in seen_genes,
                        })
                        seen_in_block.add(gene)

    # 只保留与查询基因相关的相邻基因连线
    for side, key in (('source', 'source_genes'), ('target', 'target_genes')):
        for block in blocks.values():
            seq = block.get(key) or []
            for a, b in zip(seq, seq[1:]):
                if a in seen_genes or b in seen_genes:
                    links.append({
                        'source': a,
                        'target': b,
                        'block_id': block['block_id'],
                    })

    for side in tracks:
        tracks[side].sort(key=lambda x: (x['chr'], x['start']))

    not_in_block, unknown = _classify_unresolved(data, unresolved)
    return {
        'source_id': source,
        'target_id': target,
        'reversed': reversed_pair,
        'query_genes': list(seen_genes),
        'display_genes': [_normalize_gene_id(g) for g in seen_genes],
        'not_in_block_genes': not_in_block,
        'unknown_genes': unknown,
        'graph': {'nodes': nodes, 'links': links},
        'tracks': tracks,
    }


def synteny_block(source_genes, target_genes, *, source: str = '', target: str = '') -> dict:
    """GET|POST /v1/synteny/block/ 的服务实现。"""
    source_genes = split_ids(source_genes)
    target_genes = split_ids(target_genes)
    if not source_genes and not target_genes:
        raise ValidationError('source_genes and/or target_genes are required')
    source = _validate_genome_id(source, 'source')
    target = _validate_genome_id(target, 'target')

    if not (source and target):
        for pair in _candidate_pairs_for_genes(source_genes + target_genes):
            data = _load_pair(pair['source'], pair['target'])
            if not data:
                continue
            index = data.get('gene_index') or {}
            alias = data.get('_alias_index') or {}

            def _hits(genes, side):
                for gene in genes:
                    for canonical in _resolve_genes(index, alias, gene):
                        info = index.get(canonical) or {}
                        if info.get('genome') == side:
                            return True
                return False

            if source_genes and target_genes:
                # source 端点须命中 source 侧、target 端点须命中 target 侧
                ok = _hits(source_genes, 'source') and _hits(target_genes, 'target')
            elif source_genes:
                ok = _hits(source_genes, 'source') or _hits(source_genes, 'target')
            else:
                ok = _hits(target_genes, 'source') or _hits(target_genes, 'target')
            if not ok:
                continue
            source, target = pair['source'], pair['target']
            break

    if not (source and target):
        raise NotFoundError(
            'could not resolve a precomputed pair for the given genes; '
            'pass source and target explicitly'
        )

    data, reversed_pair = _resolve_pair_or_404(source, target)
    gene_index = data.get('gene_index') or {}
    alias = data.get('_alias_index') or {}
    blocks = {b['block_id']: b for b in (data.get('blocks') or [])
              if isinstance(b, dict) and b.get('block_id')}

    matched_source, missing_source = [], []
    for gene in source_genes:
        ids = _resolve_genes(gene_index, alias, gene)
        matched_source.extend(ids)
        if ids:
            continue
        missing_source.append(gene)

    matched_target, missing_target = [], []
    for gene in target_genes:
        ids = _resolve_genes(gene_index, alias, gene)
        matched_target.extend(ids)
        if ids:
            continue
        missing_target.append(gene)

    s_set, t_set = set(), set()
    for gid in matched_source + matched_target:
        role = (gene_index.get(gid) or {}).get('genome')
        (s_set if role == 'source' else t_set).add(gid)

    hits = []
    for bid, block in blocks.items():
        s_in = [g for g in (block.get('source_genes') or []) if g in s_set]
        t_in = [g for g in (block.get('target_genes') or []) if g in t_set]
        # 某一侧未提供端点时，该侧不做约束
        s_ok = not s_set or s_in
        t_ok = not t_set or t_in
        if not s_ok:
            continue
        if not t_ok:
            continue
        hits.append({
            'block_id': bid,
            'score': block.get('score'),
            'source_genes': block.get('source_genes') or [],
            'target_genes': block.get('target_genes') or [],
            'matched_source_genes': s_in,
            'matched_target_genes': t_in,
        })

    not_in_block, unknown = _classify_unresolved(data, missing_source + missing_target)
    return {
        'source_id': source,
        'target_id': target,
        'reversed': reversed_pair,
        'source_genes': source_genes,
        'target_genes': target_genes,
        'resolved_source': matched_source,
        'resolved_target': matched_target,
        'resolved_source_display': [_normalize_gene_id(g) for g in matched_source],
        'resolved_target_display': [_normalize_gene_id(g) for g in matched_target],
        'missing_source': missing_source,
        'missing_target': missing_target,
        'not_in_block_genes': not_in_block,
        'unknown_genes': unknown,
        'block_count': len(hits),
        'blocks': hits,
    }
