"""序列提取服务（纯数据层，无 HTTP 依赖）。

收敛 views/extract_seq.py 与 views/extract_seq_from_gff.py；
底层统一走 server/seq_fetch.py（pysam + faidx 句柄缓存）。
所有序列均来自 data/Genome 下的产物 fasta，不再依赖 gene_seq 表。
"""
from __future__ import annotations

import logging

from CottonOGD.common.errors import (
    InvalidValueError,
    NotFoundError,
    ValidationError,
)
from CottonOGD.models import TranscriptMaster
from CottonOGD.server.genes.id_resolver import resolve_db_ids
from CottonOGD.server.seq_fetch import fetch_by_id, fetch_region

logger = logging.getLogger(__name__)

# (gene_type, 响应字段名, 产物文件类型)
SEQ_TYPES = (
    ('genome', 'genome_seq', 'gene'),
    ('mrna', 'mrna_seq', 'mrna'),
    ('cdna', 'cdna_seq', 'cdna'),
    ('cds', 'cds_seq', 'cds'),
    ('pro', 'protein_seq', 'pro'),
    ('upstream', 'upstream_seq', 'upstream'),
    ('downstream', 'downstream_seq', 'downstream'),
)
SEQ_FIELDS = {gene_type: field for gene_type, field, _ in SEQ_TYPES}


def _resolve_ids(db_id=None, gene_id='', genome_id='') -> list[int]:
    """db_id 优先；否则要求 gene_id + genome_id；解析不到抛 404。"""
    if not db_id and not (gene_id and genome_id):
        raise ValidationError('db_id or (gene_id and genome_id) are required')
    ids = resolve_db_ids(db_id=db_id, gene_id=gene_id, genome_id=genome_id)
    if not ids:
        raise NotFoundError('gene not found')
    return ids


def _gene_targets(db_ids: list) -> list[tuple]:
    """db_id -> (id, geneid, genome_name)。"""
    from CottonOGD.models import GeneMaster

    return list(GeneMaster.objects.filter(id__in=db_ids)
                .values_list('id', 'geneid', 'genome__name'))


def _transcript_ids(db_id: int, genome_name: str) -> list[str]:
    """该基因的全部转录本 ID（与 FASTA 产物文件 ID 一致，带版本号）。"""
    return list(
        TranscriptMaster.objects
        .filter(id_id=db_id, genome__name=genome_name)
        .values_list('transcriptid', flat=True)
    )


def gene_sequences(db_id=None, gene_id='', genome_id='') -> dict:
    """按 db_id 或 gene_id+genome_id 返回多类型序列。

    产物序列（mrna/cds/protein/cdna）按转录本 ID 匹配 FASTA（FASTA 头为
    TranscriptMaster.transcriptid，如 Gano_01G007960.1）；上下游序列按
    基因级别匹配（FASTA 头为 geneid + 版本号，如 Gano_03G008950.1）。
    """
    db_ids = _resolve_ids(db_id, gene_id, genome_id)
    seq_data = {field: [] for field in SEQ_FIELDS.values()}
    for db_id, geneid, genome in _gene_targets(db_ids):
        if not (geneid and genome):
            continue
        transcript_ids = _transcript_ids(db_id, genome)
        for gene_type, field, file_type in SEQ_TYPES:
            # 上下游：按基因级别；产物：按转录本级别
            if gene_type in ('upstream', 'downstream'):
                candidates = [geneid + '.1', geneid]
            else:
                candidates = transcript_ids or [geneid + '.1', geneid]
            for tid in candidates:
                seq = fetch_by_id(genome, file_type, tid)
                if not seq:
                    continue
                seq_data[field].append({
                    'db_id': db_id,
                    'gene_type': gene_type,
                    'mrna_id': tid,
                    'seq': seq,
                })
    return {'seq': seq_data}


def region_sequence(genome_id, seqid, start, end, strand='+') -> str:
    """按基因组坐标提取序列（1-based inclusive）。"""
    if not all([genome_id, seqid, start, end]):
        raise ValidationError('genome_id, seqid, start and end are required')
    try:
        start, end = int(start), int(end)
    except (TypeError, ValueError):
        raise InvalidValueError('start and end must be integers')
    if start < 1 or end < start:
        raise InvalidValueError('invalid coordinates: require 1 <= start <= end')
    strand = (strand or '+').strip() or '+'
    if strand not in ('+', '-'):
        raise InvalidValueError("strand must be '+' or '-'")
    sequence = fetch_region(genome_id, seqid, start, end, strand)
    if sequence is None:
        raise NotFoundError(
            f'sequence not available for {genome_id}:{seqid}:{start}-{end}')
    return sequence
