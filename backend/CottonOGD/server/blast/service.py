"""BLAST 搜索服务（纯数据层，无 HTTP 依赖）。

收敛 views/blast.py：序列清洗、类型校验、数据库路径解析、子进程执行与
XML 结果解析。返回 Python 对象（不再 json.dumps 成字符串）。
"""
from __future__ import annotations

import logging
import os
import platform
from io import StringIO

from django.conf import settings

from Bio.Blast import NCBIXML

from CottonOGD.common.errors import (
    ConfigurationError,
    InvalidValueError,
    NotFoundError,
    UpstreamError,
    ValidationError,
)
from CottonOGD.common.paths import safe_filename
from CottonOGD.common.subprocess import run_cmd

logger = logging.getLogger(__name__)

BLAST_TYPES = ('blastn', 'blastp', 'blastx', 'tblastn', 'tblastx')
DATA_TYPES = ('genome', 'cds', 'mrna', 'protein')
MIN_SEQUENCE_LENGTH = 10
MAX_HITS_LIMIT = 500
DEFAULT_TIMEOUT = 300


def clean_sequence(sequence) -> str:
    """FASTA / 纯序列 -> 规范化 FASTA 文本（多条序列保留）。

    与旧实现一致：FASTA 中长度 < 10 或非字母的序列被跳过；
    纯序列不足 10 或含非字母字符直接报错。
    """
    raw = (sequence or '').strip()
    if not raw:
        raise ValidationError('sequence is required')

    fasta_lines: list[str] = []
    if raw.startswith('>'):
        header, chunks = None, []
        for line in (ln.strip() for ln in raw.splitlines()):
            if not line:
                continue
            if line.startswith('>'):
                if header and chunks:
                    seq = ''.join(chunks)
                    if len(seq) >= MIN_SEQUENCE_LENGTH and seq.isalpha():
                        fasta_lines.extend([f'>{header}', seq.upper()])
                header, chunks = line[1:].strip(), []
            else:
                chunks.append(line)
        if header and chunks:
            seq = ''.join(chunks)
            if len(seq) >= MIN_SEQUENCE_LENGTH and seq.isalpha():
                fasta_lines.extend([f'>{header}', seq.upper()])
        if not fasta_lines:
            raise InvalidValueError(
                f'no valid sequence found (each must be at least '
                f'{MIN_SEQUENCE_LENGTH} letters)')
        return '\n'.join(fasta_lines)

    seq = ''.join(raw.split())
    if len(seq) < MIN_SEQUENCE_LENGTH:
        raise InvalidValueError(
            f'sequence too short (min {MIN_SEQUENCE_LENGTH} residues)')
    if not seq.isalpha():
        raise InvalidValueError('sequence contains non-letter characters')
    return '\n'.join(['>Query', seq.upper()])


def validate_type(blast_type: str) -> str:
    if blast_type not in BLAST_TYPES:
        raise InvalidValueError(
            f'unsupported blast type: {blast_type!r}; '
            f'expected one of {", ".join(BLAST_TYPES)}')
    return blast_type


def _blast_bin_dir() -> str:
    system = platform.system().lower()
    if system == 'windows':
        return os.path.join(settings.BASE_DIR, 'soft', 'windows', 'blast+',
                            'bin')
    return os.path.join(settings.BASE_DIR, 'soft', 'UNIX', 'blast+', 'bin')


def _db_path(genome_id: str, data_type: str) -> str:
    system = platform.system().lower()
    if system == 'windows':
        return os.path.join(settings.BASE_DIR, 'data', 'blast_db', genome_id,
                            f'{genome_id}_{data_type}')
    return os.path.join(settings.BASE_DIR, 'data', 'blast_db', 'CottonOGD',
                        genome_id, data_type, genome_id)


def _parse_xml(stdout: str):
    """NCBI XML -> dict（单结果）或 list（多查询）。解析失败抛 UpstreamError。"""
    try:
        records = list(NCBIXML.parse(StringIO(stdout)))
    except Exception as exc:  # noqa: BLE001
        logger.exception('failed to parse BLAST XML output')
        raise UpstreamError('failed to parse BLAST output',
                            details={'error': str(exc)}) from exc

    results = []
    for record in records:
        blast_dict = {
            'query_id': record.query.replace(' cdna', ''),
            'query_def': record.query,
            'query_length': record.query_length,
            'program': record.application,
            'version': record.version,
            'reference': record.reference,
            'db': record.database,
            'parameters': {
                'matrix': getattr(record, 'matrix', 'BLOSUM62'),
                'expect': getattr(record, 'expect', 1e-5),
                'gap_open': getattr(record, 'gap_open', 11),
                'gap_extend': getattr(record, 'gap_extend', 1),
                'filter': getattr(record, 'filter', None),
                'sc_match': getattr(record, 'sc_match', 2),
                'sc_mismatch': getattr(record, 'sc_mismatch', -3),
                'word_size': getattr(record, 'word_size', 3),
            },
            'hits': [],
        }
        for alignment in record.alignments:
            for hsp in alignment.hsps:
                align_length = hsp.align_length or 0
                identities = hsp.identities or 0
                gaps = hsp.gaps or 0
                blast_dict['hits'].append({
                    'protein_id': alignment.hit_id,
                    'description': alignment.hit_def,
                    'length': align_length,
                    'identity': (identities / align_length * 100)
                    if align_length else 0.0,
                    'alignment_length': alignment.length,
                    'mismatches': align_length - identities - gaps,
                    'gaps': gaps,
                    'gap_openings': _count_gap_openings(hsp.query)
                    + _count_gap_openings(hsp.sbjct),
                    'query_start': hsp.query_start,
                    'query_end': hsp.query_end,
                    'subject_start': hsp.sbjct_start,
                    'subject_end': hsp.sbjct_end,
                    'evalue': hsp.expect,
                    'bit_score': int(hsp.bits),
                    'score': hsp.score,
                    'query_sequence': hsp.query,
                    'subject_sequence': hsp.sbjct,
                    'match_sequence': hsp.match,
                })
        results.append(blast_dict)

    if not results:
        return {'hits': []}
    return results[0] if len(results) == 1 else results


def _count_gap_openings(alignment_text: str) -> int:
    count, in_gap = 0, False
    for char in alignment_text or '':
        if char == '-':
            if not in_gap:
                count += 1
                in_gap = True
        else:
            in_gap = False
    return count


def run_blast(sequence, blast_type: str, genome_id: str,
              data_type: str = 'genome', evalue='1e-5', max_hits='10',
              *, timeout: int = DEFAULT_TIMEOUT):
    """对单个基因组库执行 BLAST，返回解析后的 dict/list。"""
    blast_type = validate_type(blast_type)
    if data_type not in DATA_TYPES:
        raise InvalidValueError(
            f'unsupported data_type: {data_type!r}; '
            f'expected one of {", ".join(DATA_TYPES)}')
    genome_id = safe_filename(str(genome_id))

    try:
        evalue_value = float(evalue)
    except (TypeError, ValueError):
        raise InvalidValueError('evalue must be a number') from None
    if evalue_value <= 0:
        raise InvalidValueError('evalue must be greater than 0')

    try:
        max_hits_value = int(max_hits)
    except (TypeError, ValueError):
        raise InvalidValueError('max_hits must be an integer') from None
    max_hits_value = max(1, min(max_hits_value, MAX_HITS_LIMIT))

    cleaned = clean_sequence(sequence)

    exe_name = blast_type + ('.exe' if platform.system().lower() == 'windows'
                             else '')
    blast_exe = os.path.join(_blast_bin_dir(), exe_name)
    if not os.path.exists(blast_exe):
        raise ConfigurationError(f'BLAST executable not found: {blast_exe}')

    db_path = _db_path(genome_id, data_type)
    if not any(os.path.exists(db_path + suffix)
               for suffix in ('.pin', '.nin', '.pal', '.nal',
                              '.psq', '.phr', '.nhr', '.nsq')):
        raise NotFoundError(
            f'BLAST database not found for genome={genome_id!r} '
            f'data_type={data_type!r}')

    cmd = [
        blast_exe,
        '-query', '-',
        '-db', db_path,
        '-outfmt', '5',
        '-evalue', str(evalue_value),
        '-max_target_seqs', str(max_hits_value),
        '-num_threads', '2',
    ]
    logger.info('running BLAST type=%s genome=%s data_type=%s',
                blast_type, genome_id, data_type)
    stdout = run_cmd(cmd, timeout=timeout, input_bytes=cleaned.encode('utf-8'),
                     tool_name=f'blast ({blast_type})')
    return _parse_xml(stdout)


def _to_genome_list(selected_genomes) -> list[str]:
    if isinstance(selected_genomes, str):
        return [g.strip() for g in selected_genomes.split(',') if g.strip()]
    if isinstance(selected_genomes, (list, tuple)):
        return [str(g).strip() for g in selected_genomes if str(g).strip()]
    return []


def search(sequence, blast_type: str, selected_genomes,
           data_type: str = 'genome', evalue='1e-5',
           max_hits='10') -> dict:
    """POST /v1/blast/search/ 的服务实现（沿用旧行为：仅取第一个基因组）。"""
    if not sequence:
        raise ValidationError('sequence is required')
    if not blast_type:
        raise ValidationError('blast_type is required')
    genomes = _to_genome_list(selected_genomes)
    if not genomes:
        raise ValidationError('selected_genomes is required')

    genome_id = genomes[0]
    result = run_blast(sequence, blast_type, genome_id,
                       data_type=data_type, evalue=evalue, max_hits=max_hits)
    return {'results': {genome_id: result}}