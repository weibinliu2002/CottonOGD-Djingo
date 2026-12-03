"""InterProScan TSV/JSONL/XML 解析与字段标准化。

TSV 为标准 15 列、无表头：protein, md5, len, analysis, sig_acc, sig_desc,
start, stop, score, status, date, ipr_acc, ipr_desc, go, pathways。
缺失值 '-' / 空串 -> None。GO/Pathway/坐标/Score/E-value 解析后丢弃（不存储）。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable, Iterator

TSV_COLUMNS = (
    'protein_accession', 'md5', 'sequence_length', 'analysis',
    'signature_accession', 'signature_description', 'start', 'stop',
    'score', 'status', 'date', 'interpro_accession', 'interpro_description',
    'go_annotations', 'pathway_annotations',
)

# 仅保留功能注释所需字段（spec 第五节）
KEEP_FIELDS = (
    'protein_accession', 'analysis', 'signature_accession',
    'signature_description', 'interpro_accession', 'interpro_description',
)


def normalize_value(value) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if text == '' or text == '-':
        return None
    return text


def _clean_record(raw: dict) -> dict | None:
    analysis = normalize_value(raw.get('analysis'))
    sig_acc = normalize_value(raw.get('signature_accession'))
    protein = normalize_value(raw.get('protein_accession'))
    if not analysis or not sig_acc or not protein:
        # 无效记录：缺少定位所需的 analysis/signature/protein 不入库
        return None
    rec = {k: normalize_value(raw.get(k)) for k in KEEP_FIELDS}
    # 规范化 accession 大小写/空白不改动原值，只 strip
    rec['analysis'] = analysis
    rec['signature_accession'] = sig_acc
    rec['protein_accession'] = protein
    return rec


def parse_tsv(content: str) -> list[dict]:
    return list(iter_tsv(content.splitlines()))


def parse_tsv_file(path: str | Path) -> list[dict]:
    with open(path, 'r', encoding='utf-8', errors='replace') as fh:
        return list(iter_tsv(fh))


def iter_tsv(lines: Iterable[str]) -> Iterator[dict]:
    for line in lines:
        if not line:
            continue
        stripped = line.rstrip('\n\r')
        if not stripped or stripped.lstrip().startswith('#'):
            continue
        parts = stripped.split('\t')
        if len(parts) < 15:
            # 容忍末尾缺列的短行：按位置尽量取，缺失为 None
            parts = parts + [''] * (15 - len(parts))
        raw = {col: parts[i] for i, col in enumerate(TSV_COLUMNS)}
        rec = _clean_record(raw)
        if rec is not None:
            yield rec


def parse_jsonl(content: str) -> list[dict]:
    """预留 JSONL 适配：每行一个对象，字段名映射到统一内部结构。"""
    out = []
    for line in content.splitlines():
        line = line.strip()
        if not line:
            continue
        obj = json.loads(line)
        if not isinstance(obj, dict):
            continue
        raw = {k: obj.get(k) for k in TSV_COLUMNS}
        # 兼容常见别名
        aliases = {
            'protein_accession': ('protein', 'proteinAccession', 'seq_id'),
            'analysis': ('database', 'analysis_name', 'library'),
            'signature_accession': ('signature', 'signatureAccession', 'accession'),
            'signature_description': ('signatureDescription', 'name'),
            'interpro_accession': ('interpro', 'ipr', 'ipr_id', 'interproAccession'),
            'interpro_description': ('interproDescription', 'ipr_desc'),
        }
        for dst, keys in aliases.items():
            if raw.get(dst) is None:
                for k in keys:
                    if obj.get(k) is not None:
                        raw[dst] = obj.get(k)
                        break
        rec = _clean_record(raw)
        if rec is not None:
            out.append(rec)
    return out


def parse_xml(content: str) -> list[dict]:
    """预留 XML 适配：提取 protein-xref/matches/signature/entry 最小字段。"""
    import xml.etree.ElementTree as ET
    root = ET.fromstring(content)
    out = []
    # InterProScan XML: <protein><xref id="..."/><matches><...><signature ac="..." desc="..." name="..."><entry ac="..." desc="..."/></signature></...></matches></protein>
    for protein in root.iter('protein'):
        xref = protein.find('xref')
        protein_acc = normalize_value(xref.get('id') if xref is not None else None)
        if not protein_acc:
            continue
        for match in protein.iter():
            sig = match.find('signature')
            if sig is None:
                continue
            entry = sig.find('entry')
            raw = {
                'protein_accession': protein_acc,
                'analysis': sig.get('signatureLibraryRelease') or match.tag,
                'signature_accession': sig.get('ac') or sig.get('accession'),
                'signature_description': sig.get('desc') or sig.get('name'),
                'interpro_accession': entry.get('ac') if entry is not None else None,
                'interpro_description': entry.get('desc') if entry is not None else None,
            }
            rec = _clean_record(raw)
            if rec is not None:
                out.append(rec)
    return out
