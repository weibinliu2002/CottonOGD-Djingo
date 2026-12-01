"""基因 ID 解析：输入清洗、Meilisearch 精确命中、MySQL 兜底。

统一收敛原三套实现：
  - views/gene_id_result.py 的 _split_ids/_geneid_matches/_db_fallback/resolve_input_ids
  - views/location_ID.py 的 clean_gene_id 与别名拼接
  - views/Meilisearch.py 的 normalize_gene_query（版本号归一）
"""
from __future__ import annotations

import json
import logging
import re

from django.db.models import Q

from CottonOGD.common.errors import ServiceError
from CottonOGD.common.ids import dedupe, split_ids
from CottonOGD.models import GeneMaster, TranscriptMaster
from CottonOGD.server.search.service import normalize_gene_query, search_genes

logger = logging.getLogger(__name__)

_SANITIZE_RE = re.compile(r'[()\[\]"\'\s]')
_DISALLOWED_RE = re.compile(r'[^a-zA-Z0-9_:.-]')
_SAFE_ID_RE = re.compile(r'^[a-zA-Z0-9_:.-]+$')
_VERSION_RE = re.compile(r'\.\d+$|\.t\d+$')


def split_input_ids(raw) -> list[str]:
    """拆分用户输入的基因 ID（逗号/分号/竖线/空白，或 JSON 数组）。"""
    return split_ids(raw)


def normalize_input_id(gene_id: str) -> str:
    """兼容旧 Id_map 的 ID 清洗：去括号引号空白、去版本号、非法字符兜底。"""
    text = _SANITIZE_RE.sub('', (gene_id or '').strip())
    text = _DISALLOWED_RE.sub('', text)
    text = _VERSION_RE.sub('', text)
    if text and not _SAFE_ID_RE.match(text):
        text = f'ID_{text}'
    return text


def geneid_matches(hit_geneid, input_id) -> bool:
    """命中的 geneid 是否与输入 ID 精确对应（大小写/版本后缀容忍）。"""
    if not hit_geneid or not input_id:
        return False
    hit = str(hit_geneid).strip().lower()
    raw = str(input_id).strip().lower()
    if not hit or not raw:
        return False
    if raw == hit:
        return True
    # 仅允许「输入更长且紧跟分隔符」，避免部分 ID 扩散成全 ID
    return (len(raw) > len(hit) and raw.startswith(hit)
            and raw[len(hit)] in '._-')


def exact_db_ids(hits, input_ids) -> list[int]:
    """从 Meilisearch 命中中只保留与输入 ID 精确对应的 db_id。

    Meilisearch 是模糊检索，直接采信全部 hit 会返回同基因组大量无关基因。
    转录本兜底命中（match_type='transcript'）直接采信。
    """
    matched = []
    for hit in hits:
        if hit.get('id') is None:
            continue
        if hit.get('match_type') == 'transcript':
            matched.append(hit['id'])
            continue
        if any(geneid_matches(hit.get('geneid'), gid) for gid in input_ids):
            matched.append(hit['id'])
    return list(dict.fromkeys(matched))


def db_fallback(input_ids: list[str], genome_id: str | None = None) -> list[int]:
    """Meilisearch 无精确命中时的 MySQL 兜底（索引未同步的基因组）。"""
    query = Q()
    for gid in input_ids:
        for candidate in {gid, normalize_gene_query(gid)} - {''}:
            query |= Q(geneid__iexact=candidate)
    if not query:
        return []
    qs = GeneMaster.objects.filter(query)
    if genome_id:
        qs = qs.filter(genome__name=genome_id)
    return list(dict.fromkeys(qs.values_list('id', flat=True)[:100]))


def resolve_input_ids(raw_gene_id, genome_id: str | None = None) -> list[int]:
    """公共解析入口：raw_gene_id 支持单 ID 或多 ID 分隔字符串。

    优先 Meilisearch（仅采信精确命中），无命中回退 MySQL。
    返回 db_id 列表（可能为空）。
    """
    genome_id = (genome_id or '').strip() or None
    input_ids = split_input_ids(raw_gene_id)
    if not input_ids:
        return []

    db_ids: list[int] = []
    for gid in input_ids:
        try:
            result = search_genes(gid, limit=100, offset=0,
                                  genome_id=genome_id)
            hits = result['results']
            error = None
        except ServiceError as exc:
            hits, error = [], exc.message

        matched = exact_db_ids(hits, [gid])
        if not matched:
            matched = db_fallback([gid], genome_id)
            logger.warning(
                'resolve_input_ids: Meilisearch 无精确命中，已回退 MySQL '
                'gene_id=%r genome_id=%r search_err=%r db_fallback_hits=%d',
                gid, genome_id, error, len(matched))
        db_ids.extend(matched)

    return list(dict.fromkeys(db_ids))


def resolve_db_ids(db_id=None, gene_id='', genome_id='') -> list:
    """解析 db_id；未提供时用 gene_id（+ 可选 genome_id）解析。

    db_id 支持标量、字符串、列表。
    """
    if db_id:
        if isinstance(db_id, (list, tuple)):
            return list(db_id)
        try:
            return [int(float(db_id))]
        except (ValueError, TypeError):
            return [db_id] if str(db_id).strip() else []
    return resolve_input_ids(gene_id, genome_id)


# ---------------------------------------------------------------------------
# 统一 ID 检索：输入可以是 db_id / geneid / 版本号 ID / alias / 转录本 ID
# ---------------------------------------------------------------------------
_GENE_FIELDS = ('id', 'geneid', 'alias', 'genome__name')


def _by_genome(qs, genome_ids: list[str]):
    """按基因组过滤：单个用等值，多个用 __in，空则不限制。"""
    if len(genome_ids) == 1:
        return qs.filter(genome__name=genome_ids[0])
    if genome_ids:
        return qs.filter(genome__name__in=genome_ids)
    return qs


def _gene_rows(qs, limit: int = 20) -> list[dict]:
    return list(qs.values(*_GENE_FIELDS)[:limit])


def _apply_match(entry: dict, rows: list[dict], match_type: str) -> dict:
    entry['matches'] = [{
        'db_id': row['id'],
        'geneid': row['geneid'],
        'genome_id': row['genome__name'],
        'alias': row['alias'],
    } for row in rows]
    entry.update(entry['matches'][0])
    entry['found'] = True
    entry['match_type'] = match_type
    return entry


def _lookup_one(raw: str, genome_ids: list[str]) -> dict:
    """解析单个输入 ID，返回统一结构（含全部候选 matches）。"""
    entry = {
        'input': raw, 'found': False, 'db_id': None, 'geneid': None,
        'genome_id': None, 'alias': None, 'match_type': None, 'matches': [],
    }

    # 1) 纯数字 -> db_id
    try:
        db_id = int(float(raw))
    except (TypeError, ValueError):
        db_id = None
    if db_id is not None:
        rows = _gene_rows(_by_genome(
            GeneMaster.objects.filter(id=db_id), genome_ids), 1)
        if rows:
            return _apply_match(entry, rows, 'db_id')

    # 2) 精确 alias（Genome::geneid / Genome_geneid / 旧检索名），容忍版本号
    alias_candidates = {raw, _VERSION_RE.sub('', raw)} - {''}
    alias_q = Q()
    for candidate in alias_candidates:
        alias_q |= Q(alias__iexact=candidate)
    rows = _gene_rows(_by_genome(
        GeneMaster.objects.filter(alias_q), genome_ids))
    if rows:
        return _apply_match(entry, rows, 'alias')

    # 3) 精确 geneid（含去版本号后的形式；也支持 Genome::geneid 的后半段）
    candidates = {raw, normalize_gene_query(raw)} - {''}
    if '::' in raw:
        candidates.add(raw.split('::', 1)[1])
    geneid_q = Q()
    for candidate in candidates:
        geneid_q |= Q(geneid__iexact=candidate)
    rows = _gene_rows(_by_genome(
        GeneMaster.objects.filter(geneid_q), genome_ids))
    if rows:
        return _apply_match(entry, rows, 'geneid')

    # 4) 转录本 ID -> 所属基因（Meilisearch 不可用时的兜底）
    tr_q = Q()
    for candidate in candidates:
        tr_q |= Q(transcriptid__iexact=candidate)
    tr_ids = [
        row['id_id'] for row in
        _by_genome(TranscriptMaster.objects.filter(tr_q), genome_ids)
        .values('id_id')[:20]
    ]
    if tr_ids:
        rows = _gene_rows(GeneMaster.objects.filter(id__in=tr_ids))
        if rows:
            return _apply_match(entry, rows, 'transcript')

    # 5) Meilisearch 精确命中 + MySQL 兜底
    genome = genome_ids[0] if len(genome_ids) == 1 else None
    resolved_ids = resolve_input_ids(raw, genome)
    if resolved_ids:
        rows = _gene_rows(GeneMaster.objects.filter(id__in=resolved_ids))
        if rows:
            return _apply_match(entry, rows, 'search')
    return entry


def _input_list(raw_ids) -> list[str]:
    """统一拆分输入：支持 JSON 数组字符串（query string 常见）。"""
    if isinstance(raw_ids, str):
        text = raw_ids.strip()
        if text.startswith('[') and text.endswith(']'):
            try:
                parsed = json.loads(text)
            except (TypeError, ValueError):
                parsed = None
            if isinstance(parsed, list):
                return split_input_ids(parsed)
    return split_input_ids(raw_ids)


def lookup_inputs(raw_ids, genome_id=None) -> tuple[list[dict], list[str]]:
    """统一 ID 检索：把任意形式的输入解析为内部基因记录。

    Args:
        raw_ids: 单个 ID、分隔字符串、list 或 JSON 数组字符串。
        genome_id: 可选基因组名（支持逗号分隔多个），用于消歧。

    Returns:
        (results, unresolved)：每个输入对应一条解析结果；未命中的原始输入
        列表单独返回，便于前端逐条提示。
    """
    genome_ids = split_input_ids(genome_id)
    inputs = dedupe(_input_list(raw_ids))
    results = [_lookup_one(raw, genome_ids) for raw in inputs]
    unresolved = [item['input'] for item in results if not item['found']]
    return results, unresolved