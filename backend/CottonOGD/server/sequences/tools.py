"""LLM 工具：基因 / 区域序列提取（序列体量大，只返回长度与预览）。"""
from __future__ import annotations

from typing import Annotated

from CottonOGD.common.tooling import tool
from CottonOGD.server.ai.utils import clip_text
from CottonOGD.server.sequences import service


@tool(domain='sequences', name='extract_gene_sequences', max_result_chars=12000)
def extract_gene_sequences(
    gene_id: Annotated[str, '基因 ID'],
    genome_id: Annotated[str, '基因组名，多基因组重名时必填'] = '',
    seq_type: Annotated[str, "序列类型：protein/cds/cdna/mrna/genome，默认 protein"] = 'protein',
) -> dict:
    """按基因 ID 提取序列（默认蛋白序列），返回长度与截断预览。"""
    data = service.gene_sequences(gene_id=str(gene_id or ''),
                                  genome_id=genome_id)
    field = {
        'protein': 'protein_seq', 'pro': 'protein_seq',
        'cds': 'cds_seq', 'cdna': 'cdna_seq', 'mrna': 'mrna_seq',
        'genome': 'genome_seq',
    }.get(str(seq_type or 'protein').lower(), 'protein_seq')
    rows = data.get('seq', {}).get(field, [])
    return {
        'gene_id': gene_id,
        'seq_type': seq_type,
        'count': len(rows),
        'sequences': [{
            'mrna_id': row.get('mrna_id'),
            'db_id': row.get('db_id'),
            'length': len(row.get('seq') or ''),
            'preview': clip_text(row.get('seq'), 1000),
        } for row in rows[:5]],
    }


@tool(domain='sequences', name='extract_region_sequence', max_result_chars=12000)
def extract_region_sequence(
    genome_id: Annotated[str, '基因组名'],
    seqid: Annotated[str, '染色体/序列名，如 A01'],
    start: Annotated[int, '起点（1-based，含）'],
    end: Annotated[int, '终点（1-based，含）'],
    strand: Annotated[str, "'+' 或 '-'，默认 '+'"] = '+',
) -> dict:
    """按基因组坐标提取序列（大区间只返回长度与预览）。"""
    sequence = service.region_sequence(genome_id, seqid, start, end, strand)
    return {
        'genome_id': genome_id, 'seqid': seqid,
        'start': int(start), 'end': int(end), 'strand': strand,
        'length': len(sequence),
        'sequence': clip_text(sequence, 8000),
    }
