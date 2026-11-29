"""引物设计服务（primer3_core 封装，纯数据层）。

收敛 views/primer_design.py：模板序列来源（直接序列 / 基因坐标经
seq_fetch 提取）、参数校验、Boulder-IO 输入构建、子进程执行与输出解析。
"""
from __future__ import annotations

import logging
import os
import platform
import re

from django.conf import settings

from CottonOGD.common.errors import (
    ConfigurationError,
    InvalidValueError,
    NotFoundError,
    ValidationError,
)
from CottonOGD.common.subprocess import run_cmd
from CottonOGD.server.files.gff_tabix import fetch_gene_coords
from CottonOGD.server.genes.id_resolver import resolve_db_ids
from CottonOGD.server.seq_fetch import fetch_region

logger = logging.getLogger(__name__)

MAX_TEMPLATE_LENGTH = 5000
PRIMER3_TIMEOUT = 30
_SEQUENCE_RE = re.compile('^[ACGT]+$')

DEFAULT_PARAMETERS = {
    'productSizeMin': 100,
    'productSizeMax': 250,
    'primerSizeMin': 18,
    'primerSizeMax': 27,
    'primerTmMin': 57,
    'primerTmMax': 63,
    'primerGCMin': 20,
    'primerGCMax': 80,
}


def _primer3_path() -> tuple[str, str]:
    system = platform.system().lower()
    if system == 'windows':
        directory = os.path.join(settings.BASE_DIR, 'soft', 'windows',
                                 'primer3', 'src')
        exe = 'primer3_core.exe'
    else:
        directory = os.path.join(settings.BASE_DIR, 'soft', 'UNIX',
                                 'primer3', 'src')
        exe = 'primer3_core'
    return os.path.join(directory, exe), directory


def fetch_template(*, sequence=None, db_id=None,
                   gene_id: str = '', genome_id: str = '') -> str:
    if sequence and str(sequence).strip():
        return str(sequence).strip()
    if not db_id and not gene_id:
        raise ValidationError('sequence, db_id or gene_id is required')
    db_ids = resolve_db_ids(
        db_id=db_id, gene_id=gene_id or '', genome_id=genome_id or '')
    if not db_ids:
        raise NotFoundError(
            f'cannot resolve gene: gene_id={gene_id!r} genome_id={genome_id!r}')
    from CottonOGD.models import GeneMaster

    gm = GeneMaster.objects.filter(id=db_ids[0]).first()
    if gm is None:
        raise NotFoundError(
            f'gene coordinates not found for db_id={db_ids[0]}')
    coords = fetch_gene_coords(gm.genome.name, gm.geneid)
    if coords is None:
        raise NotFoundError(
            f'gene coordinates not found for db_id={db_ids[0]}')
    seqid, start, end, strand = coords
    genome_name = gm.genome.name if gm.genome else ''
    seq = fetch_region(genome_name, seqid, start, end, strand)
    if not seq:
        raise NotFoundError(
            f'sequence not available for gene position '
            f'{genome_name}:{seqid}:{start}-{end}')
    logger.info(
        'primer template fetched from genome: %s:%s:%s-%s len=%d',
        genome_name, seqid, start, end, len(seq))
    return seq


def _coerce_parameter(parameters: dict, name: str):
    value = parameters.get(name, DEFAULT_PARAMETERS[name])
    try:
        return int(value)
    except (TypeError, ValueError):
        raise InvalidValueError(
            f'parameters.{name} must be an integer') from None


def build_boulder_input(sequence: str, sequence_id: str = 'default_id',
                        parameters: dict | None = None) -> str:
    parameters = parameters or {}
    if not isinstance(parameters, dict):
        raise InvalidValueError('parameters must be an object')
    values = {
        name: _coerce_parameter(parameters, name)
        for name in DEFAULT_PARAMETERS
    }
    if values['productSizeMin'] > values['productSizeMax']:
        raise InvalidValueError(
            'parameters.productSizeMin must not exceed productSizeMax')
    lines = [
        f'SEQUENCE_ID={sequence_id}',
        f'SEQUENCE_TEMPLATE={sequence}',
        'PRIMER_PRODUCT_SIZE_RANGE='
        f'{values["productSizeMin"]}-{values["productSizeMax"]}',
        f'PRIMER_MIN_SIZE={values["primerSizeMin"]}',
        f'PRIMER_MAX_SIZE={values["primerSizeMax"]}',
        f'PRIMER_MIN_TM={values["primerTmMin"]}',
        f'PRIMER_MAX_TM={values["primerTmMax"]}',
        f'PRIMER_MIN_GC={values["primerGCMin"]}',
        f'PRIMER_MAX_GC={values["primerGCMax"]}',
        '=',
    ]
    return '\n'.join(lines) + '\n'


def parse_output(output: str) -> list[dict]:
    values = {}
    for line in (output or '').strip().split('\n'):
        line = line.strip()
        if '=' not in line:
            continue
        key, value = line.split('=', 1)
        values[key] = value

    pair_count = 0
    while f'PRIMER_PAIR_{pair_count + 1}_PENALTY' in values:
        pair_count += 1

    def _float(key: str) -> float:
        try:
            return float(values.get(key, 0))
        except ValueError:
            return 0.0

    def _primer(prefix: str) -> dict:
        position = values.get(f'{prefix}POS', '0,0')
        try:
            start, size = (int(v) for v in position.split(','))
        except ValueError:
            start, size = 0, 0
        return {
            'SEQUENCE': values.get(f'{prefix}SEQUENCE', ''),
            'TM': _float(f'{prefix}TM'),
            'GC_PERCENT': _float(f'{prefix}GC_PERCENT'),
            'SELF_ANY': _float(f'{prefix}SELF_ANY_TH'),
            'SELF_END': _float(f'{prefix}SELF_END_TH'),
            'HAIRPIN': _float(f'{prefix}HAIRPIN_TH'),
            'END_STABILITY': _float(f'{prefix}END_STABILITY'),
            'START': start,
            'SIZE': size,
        }

    results = []
    for index in range(1, pair_count + 1):
        try:
            product_size = int(
                values.get(f'PRIMER_PAIR_{index}_PRODUCT_SIZE', 0))
        except ValueError:
            product_size = 0
        results.append({
            'forward': _primer(f'PRIMER_LEFT_{index}_'),
            'reverse': _primer(f'PRIMER_RIGHT_{index}_'),
            'penalty': _float(f'PRIMER_PAIR_{index}_PENALTY'),
            'productSize': product_size,
            'productTm': _float(f'PRIMER_PAIR_{index}_PRODUCT_TM'),
            'complAny': _float(f'PRIMER_PAIR_{index}_COMPL_ANY_TH'),
            'complEnd': _float(f'PRIMER_PAIR_{index}_COMPL_END_TH'),
        })
    return results


def design(*, sequence=None, db_id=None, gene_id='', genome_id='',
           sequence_id='default_id', parameters=None) -> dict:
    """POST /v1/primer/design/ 的服务实现。"""
    template = fetch_template(
        sequence=sequence, db_id=db_id, gene_id=gene_id, genome_id=genome_id)
    if len(template) > MAX_TEMPLATE_LENGTH:
        raise InvalidValueError(
            f'sequence is too long (max {MAX_TEMPLATE_LENGTH} characters, '
            f'got {len(template)})')
    template = template.upper()
    if not _SEQUENCE_RE.match(template):
        raise InvalidValueError('sequence must contain only ACTG characters')
    boulder_input = build_boulder_input(template, sequence_id, parameters)

    primer3_path, primer3_dir = _primer3_path()
    if not os.path.exists(primer3_path):
        raise ConfigurationError(
            f'primer3 executable not found: {primer3_path}')
    env = os.environ.copy()
    env['PRIMER3_CONFIG'] = primer3_dir
    logger.info(
        'running primer3: sequence_id=%s length=%d',
        sequence_id, len(template))
    stdout = run_cmd(
        [primer3_path],
        timeout=PRIMER3_TIMEOUT,
        input_bytes=boulder_input.encode('utf-8', errors='replace'),
        cwd=primer3_dir,
        env=env,
        tool_name='primer3',
    )
    return {'results': parse_output(stdout)}
