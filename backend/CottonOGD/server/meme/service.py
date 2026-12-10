"""MEME motif discovery service (pure data layer, no HTTP).

Accepts protein sequences (FASTA text) and a parameter set, runs MEME and
optionally MAST in a temporary directory via :func:`run_cmd`, parses the XML
into structured Python data, and returns it.

The MEME/MAST binaries and data directory are read from Django settings
(``MEME_BIN`` / ``MAST_BIN`` / ``MEME_DATA_DIR``), which themselves read env
vars so deployment is identical to the other bioinformatics tools.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from django.conf import settings

from CottonOGD.common.errors import (
    ConfigurationError, InvalidValueError, UpstreamError, UpstreamTimeoutError,
    ValidationError,
)
from CottonOGD.common.subprocess import run_cmd
from CottonOGD.server.meme import parser

logger = logging.getLogger(__name__)

MIN_SEQUENCES = 1
MAX_SEQUENCES = 5000
MIN_SEQUENCE_LENGTH = 10
MAX_SEQUENCE_LENGTH = 100000

DEFAULT_TIMEOUT = 600
DEFAULT_MAST_TIMEOUT = 300

ALLOWED_MOD = ('oops', 'zoops', 'anr')
ALLOWED_OBJECTIVE = ('classic', 'de', 'se', 'cd', 'ce')
ALLOWED_PRIOR = ('dirichlet', 'dmix', 'mega', 'megap', 'addone')
ALLOWED_SPMAP = ('uni', 'pam')

SEQ_MODES = ('protein', 'dna', 'rna')
_SEQ_FLAGS = {'protein': '-protein', 'dna': '-dna', 'rna': '-rna'}
_PROTEIN_CHARS = set('ABCDEFGHIKLMNPQRSTVWY')
_DNA_CHARS = set('ACGT')
_RNA_CHARS = set('AACGU')
_FASTA_HEADER_RE = re.compile(r'^>(.*)$')


@dataclass(frozen=True)
class MemeConfig:
    meme_bin: str
    mast_bin: str
    meme_data_dir: str
    default_timeout: int

    @classmethod
    def from_settings(cls) -> 'MemeConfig':
        return cls(
            meme_bin=getattr(settings, 'MEME_BIN', '') or 'meme',
            mast_bin=getattr(settings, 'MAST_BIN', '') or 'mast',
            meme_data_dir=getattr(settings, 'MEME_DATA_DIR', '') or '',
            default_timeout=getattr(settings, 'MEME_TIMEOUT', DEFAULT_TIMEOUT),
        )


MEME_RUN_ROOT_NAME = 'meme_runs'
MEME_RUN_TTL_SECONDS = 21600  # 6 小时
MEME_RUN_ID_RE = re.compile(r'^[A-Za-z0-9_-]{8,64}$')
MEME_RUN_ALLOWED_FILES = {
    'meme.xml', 'meme.txt', 'meme.html',
    'mast.xml', 'mast.txt', 'mast.html',
}


def _run_root() -> Path:
    """任务根目录：优先 TEMP_DIR，否则系统临时目录。"""
    base = getattr(settings, 'TEMP_DIR', None)
    root = Path(base) / MEME_RUN_ROOT_NAME if base else Path(tempfile.gettempdir()) / MEME_RUN_ROOT_NAME
    root.mkdir(parents=True, exist_ok=True)
    return root.resolve()


def _prune_old_runs(root: Path) -> None:
    """删除超过 TTL 的历史任务目录（失败忽略，避免阻塞新任务）。"""
    cutoff = time.time() - MEME_RUN_TTL_SECONDS
    for child in root.iterdir():
        if not child.is_dir():
            continue
        try:
            if child.stat().st_mtime < cutoff:
                shutil.rmtree(child, ignore_errors=True)
        except OSError:
            continue


def create_run_dir() -> tuple[str, Path]:
    """新建唯一任务目录，返回 (run_id, path)。"""
    root = _run_root()
    _prune_old_runs(root)
    run_id = uuid.uuid4().hex[:16]
    path = root / run_id
    path.mkdir(parents=True, exist_ok=False)
    return run_id, path


def _is_allowed_run_file(name: str) -> bool:
    if name in MEME_RUN_ALLOWED_FILES:
        return True
    return bool(re.fullmatch(r'logo(?:_rc)?\d+\.(?:png|eps)', name))


def resolve_run_file(run_id: str, filename: str) -> Path:
    """校验 run_id/filename 并返回任务内可下载文件，禁止路径穿越。"""
    if not MEME_RUN_ID_RE.fullmatch(run_id or ''):
        raise InvalidValueError('invalid run_id')
    if not filename or '/' in filename or '\\' in filename or '..' in filename:
        raise InvalidValueError('invalid filename')
    if not _is_allowed_run_file(filename):
        raise InvalidValueError('file not allowed')
    root = _run_root()
    path = (root / run_id / filename).resolve()
    if not path.is_relative_to(root):
        raise InvalidValueError('invalid path')
    if not path.is_file():
        from CottonOGD.common.errors import NotFoundError
        raise NotFoundError(f'{filename} not found for this run')
    return path


def _which(bin_path: str, tool_name: str) -> str:
    """确认外部可执行文件存在；配置缺失/找不到时抛 ConfigurationError。"""
    if not bin_path:
        raise ConfigurationError(f'{tool_name} binary not configured (set MEME_BIN/MAST_BIN)')
    if not os.path.exists(bin_path):
        # 带路径分隔符时尝试在 PATH 中查找
        if os.path.sep in bin_path:
            found = shutil.which(bin_path)
            if found:
                return found
        raise ConfigurationError(
            f'{tool_name} binary not found: {bin_path}',
            details={'binary': bin_path},
        )
    return bin_path


def clean_sequences(raw: str | None, seq_mode: str = 'protein') -> tuple[str, int, int]:
    """Validate and normalise sequence FASTA input.

    ``seq_mode`` selects the alphabet MEME should search: ``protein`` (20 aa,
    default), ``dna`` (ACGT) or ``rna`` (AACGU).  Rejects empty input,
    sequences shorter than ``MIN_SEQUENCE_LENGTH`` (likely noise),
    sequences longer than ``MAX_SEQUENCE_LENGTH`` (likely wrong data), and
    residues outside the requested alphabet.  Duplicate headers are made
    unique so MEME does not silently merge sequences.
    """
    if not raw or not raw.strip():
        raise ValidationError('sequences is required')
    lines = raw.splitlines()
    if not any(line.startswith('>') for line in lines):
        # 没有 FASTA 头：把整段输入当作单条序列
        seq = ''.join(x.strip() for x in lines if x.strip())
        if not seq:
            raise ValidationError('sequences is empty')
        lines = ['>query', seq]

    records = []
    header = None
    chunks = []
    for line in lines:
        line = line.rstrip()
        if not line:
            continue
        if line.startswith('>'):
            if header is not None:
                records.append((header, ''.join(chunks)))
            header = line[1:].strip() or 'seq'
            chunks = []
            continue
        if line.startswith(';'):
            continue
        chunks.append(line.strip())
    if header is not None:
        records.append((header, ''.join(chunks)))

    if not records:
        raise ValidationError('no FASTA records found')
    if len(records) > MAX_SEQUENCES:
        raise InvalidValueError(
            f'too many sequences ({len(records)} > {MAX_SEQUENCES})')

    seq_mode = (seq_mode or 'protein').strip().lower()
    if seq_mode not in SEQ_MODES:
        raise InvalidValueError(f"seq_mode must be one of {', '.join(SEQ_MODES)}")
    allowed = (
        _DNA_CHARS if seq_mode == 'dna'
        else _RNA_CHARS if seq_mode == 'rna'
        else _PROTEIN_CHARS
    )
    if not set(allowed):
        raise InvalidValueError('invalid seq_mode')

    seen = {}
    fasta_lines = []
    total = 0
    for name, seq in records:
        seq = re.sub(r'\s+', '', seq).upper()
        if not seq:
            raise ValidationError(f'empty sequence: {name}')
        if len(seq) < MIN_SEQUENCE_LENGTH:
            raise InvalidValueError(
                f'sequence {name!r} too short (min '
                f'{MIN_SEQUENCE_LENGTH} residues)')
        if len(seq) > MAX_SEQUENCE_LENGTH:
            raise InvalidValueError(
                f'sequence {name!r} too long (max '
                f'{MAX_SEQUENCE_LENGTH} residues)')
        if not set(seq) <= allowed:
            raise InvalidValueError(
                f'sequence {name!r} contains residues outside the '
                f'{seq_mode} alphabet')
        # 重名 header 追加序号，MEME 才不会把序列合并
        base = name.split()[0] if name else 'seq'
        if base in seen:
            seen[base] += 1
            base = f'{base}_{seen[base] - 1}'
        else:
            seen[base] = 1
        fasta_lines.append(f'>{base}')
        fasta_lines.append(seq)
        total += len(seq)
    return '\n'.join(fasta_lines), len(records), total


def _as_int(value, name: str, *, default, minimum, maximum):
    if value is None or value == '':
        return default
    try:
        result = int(value)
    except (TypeError, ValueError) as exc:
        raise InvalidValueError(f'{name} must be an integer') from exc
    if result < minimum:
        raise InvalidValueError(f'{name} must be >= {minimum}')
    if maximum is not None and result > maximum:
        raise InvalidValueError(f'{name} must be <= {maximum}')
    return result


def _as_float(value, name: str, *, default, minimum=None):
    if value is None or value == '':
        return default
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise InvalidValueError(f'{name} must be a number') from exc
    if minimum is not None and result <= minimum:
        raise InvalidValueError(f'{name} must be > {minimum}')
    return result


def _as_choice(value, name: str, *, default, allowed):
    if value is None or value == '':
        return default
    if str(value) not in allowed:
        raise InvalidValueError(f"{name} must be one of {', '.join(allowed)}")
    return str(value)


def _as_bool(value, name: str) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ('1', 'true', 'yes', 'on'):
        return True
    if text in ('0', 'false', 'no', 'off'):
        return False
    raise InvalidValueError(f'{name} must be a boolean')


def validate_params(params: dict | None) -> dict:
    """Coerce and bound-check the MEME parameter set the API received."""
    p = dict(params or {})
    mod = _as_choice(p.get('mod'), 'mod', default='zoops', allowed=ALLOWED_MOD)
    objfun = _as_choice(p.get('objfun'), 'objfun', default='classic', allowed=ALLOWED_OBJECTIVE)
    prior = _as_choice(p.get('prior'), 'prior', default='dmix', allowed=ALLOWED_PRIOR)
    spmap = _as_choice(p.get('spmap'), 'spmap', default='pam', allowed=ALLOWED_SPMAP)
    nmotifs = _as_int(p.get('nmotifs'), 'nmotifs', default=5, minimum=1, maximum=100)
    minw = _as_int(p.get('minw'), 'minw', default=6, minimum=1, maximum=100)
    maxw = _as_int(p.get('maxw'), 'maxw', default=50, minimum=1, maximum=300)
    if minw > maxw:
        raise InvalidValueError('minw must be <= maxw')
    minsites = _as_int(p.get('minsites'), 'minsites', default=2, minimum=1, maximum=None)
    maxsites = _as_int(p.get('maxsites'), 'maxsites', default=0, minimum=0, maximum=None)
    if maxsites and minsites > maxsites:
        raise InvalidValueError('minsites must be <= maxsites')
    evt = _as_float(p.get('evt'), 'evt', default=0, minimum=None)
    markov_order = _as_int(p.get('markov_order'), 'markov_order', default=0, minimum=0, maximum=10)
    revcomp = p.get('revcomp')
    revcomp = True if revcomp in (None, '') else _as_bool(revcomp, 'revcomp')
    return {
        'mod': mod,
        'nmotifs': nmotifs,
        'minw': minw,
        'maxw': maxw,
        'minsites': minsites,
        'maxsites': maxsites,
        'evt': evt,
        'objfun': objfun,
        'markov_order': markov_order,
        'prior': prior,
        'spmap': spmap,
        'revcomp': revcomp,
    }


def _meme_cmd(cfg: MemeConfig, fasta: str, out_dir: str, p: dict, *,
              threads: int, time_limit: int, seq_mode: str = 'protein') -> list[str]:
    """组装 MEME 命令行（参数已由 validate_params 归一化）。"""
    cmd = [
        cfg.meme_bin, fasta, '-oc', out_dir, '-nostatus',
        '-mod', p['mod'],
        '-nmotifs', str(p['nmotifs']),
        '-minw', str(p['minw']),
        '-maxw', str(p['maxw']),
        '-minsites', str(p['minsites']),
        '-objfun', p['objfun'],
        '-markov_order', str(p['markov_order']),
        '-prior', p['prior'],
        '-spmap', p['spmap'],
        '-p', str(threads),
        '-time', str(time_limit),
    ]
    seq_flag = _SEQ_FLAGS.get(seq_mode, '-protein')
    cmd += [seq_flag]
    if seq_mode in ('dna', 'rna') and p.get('revcomp'):
        cmd += ['-revcomp']
    if p['maxsites']:
        cmd += ['-maxsites', str(p['maxsites'])]
    if p['evt']:
        cmd += ['-evt', str(p['evt'])]
    return cmd


def _mast_cmd(cfg: MemeConfig, meme_xml: str, fasta: str, out_dir: str) -> list[str]:
    return [cfg.mast_bin, meme_xml, fasta, '-oc', out_dir, '-nostatus']


def _collect_output_files(run_dir: Path, meme_dir: Path, mast_dir: Path) -> dict[str, str]:
    """Copy serveable output files into run_dir root and return name->relative path."""
    copied = {}
    for src_dir in (meme_dir, mast_dir):
        if not src_dir.is_dir():
            continue
        for child in src_dir.iterdir():
            if not child.is_file():
                continue
            name = child.name
            if not _is_allowed_run_file(name):
                continue
            dest = run_dir / name
            try:
                shutil.copy2(child, dest)
                copied[name] = name
            except OSError as exc:
                logger.warning('failed to copy %s: %s', child, exc)
    return copied


def run_meme(sequences: str | None, params: dict | None = None, *,
             run_mast: bool = True, threads: int | None = None,
             timeout: int | None = None, keep_dir: str | None = None,
             seq_mode: str = 'protein') -> dict[str, Any]:
    """Run MEME (+MAST) on the supplied sequences and return parsed data.

    Args:
        sequences: protein/nucleotide FASTA text (one or more records, or bare sequence).
        params: MEME parameter set; see :func:`validate_params`.
        run_mast: also run MAST and return its hit table.
        threads: MEME ``-p`` parallelism (default 1; capped by the service).
        timeout: hard subprocess timeout in seconds.
        keep_dir: when set, write outputs there instead of an auto temp dir
            and do not delete them (used for debugging / batch re-runs).
        seq_mode: alphabet for the input sequences: ``protein`` (default),
            ``dna`` (ACGT) or ``rna`` (AACGU).
    """
    cfg = MemeConfig.from_settings()
    _which(cfg.meme_bin, 'MEME')
    fasta_text, count, residues = clean_sequences(sequences, seq_mode)
    validated = validate_params(params)

    threads = max(1, min(int(threads or 1), 8))
    timeout = int(timeout or cfg.default_timeout)
    time_limit = max(60, timeout - 60)

    run_id = None
    if keep_dir:
        tmp_dir = keep_dir
        run_path = Path(tmp_dir)
        run_path.mkdir(parents=True, exist_ok=True)
    else:
        run_id, run_path = create_run_dir()
        tmp_dir = str(run_path)

    fasta_path = os.path.join(tmp_dir, 'sequences.fa')
    with open(fasta_path, 'w', encoding='utf-8') as fh:
        fh.write(fasta_text + '\n')

    meme_dir = os.path.join(tmp_dir, 'meme_work')
    mast_dir = os.path.join(tmp_dir, 'mast_work')
    os.makedirs(meme_dir, exist_ok=True)

    env = dict(os.environ)
    if cfg.meme_data_dir:
        env['MEME_DATA_DIR'] = cfg.meme_data_dir

    meme_cmd = _meme_cmd(
        cfg, fasta_path, meme_dir, validated,
        threads=threads, time_limit=time_limit, seq_mode=seq_mode,
    )

    result = {
        'sequences': count,
        'residues': residues,
        'parameters': validated,
        'seq_mode': seq_mode,
        'motifs': [],
        'meme': {'exit_code': None, 'elapsed_seconds': None},
    }

    try:
        run_cmd(meme_cmd, timeout=timeout, env=env, tool_name='meme')
        result['meme']['exit_code'] = 0
    except UpstreamTimeoutError:
        raise
    except UpstreamError:
        # MEME 偶发非零退出但仍产出可用 XML（例如缺 HTML 辅助程序）
        meme_xml = os.path.join(meme_dir, 'meme.xml')
        if not (os.path.exists(meme_xml) and os.path.getsize(meme_xml) > 0):
            raise
        result['meme']['exit_code'] = -1
        result['meme']['note'] = (
            'MEME exited non-zero but produced a valid meme.xml '
            '(expected when the HTML helper is unavailable)'
        )
        logger.info(
            'MEME reported non-zero exit but produced meme.xml; '
            'continuing (likely missing HTML helper)'
        )

    meme_xml = os.path.join(meme_dir, 'meme.xml')
    if not os.path.exists(meme_xml) or os.path.getsize(meme_xml) == 0:
        raise UpstreamError('MEME produced no meme.xml')
    parsed = parser.parse_meme_xml(meme_xml)
    result['meme'].update({
        'version': parsed['version'],
        'sequence_count': parsed['sequence_count'],
        'motif_count': len(parsed['motifs']),
        'sites_total': parsed['sites_total'],
    })
    result['motifs'] = parsed['motifs']

    if run_mast and parsed['motifs']:
        os.makedirs(mast_dir, exist_ok=True)
        mast_cmd = _mast_cmd(cfg, meme_xml, fasta_path, mast_dir)
        try:
            run_cmd(mast_cmd, timeout=DEFAULT_MAST_TIMEOUT, env=env, tool_name='mast')
        except UpstreamError:
            mast_xml = os.path.join(mast_dir, 'mast.xml')
            if not (os.path.exists(mast_xml) and os.path.getsize(mast_xml) > 0):
                raise
            logger.info('MAST reported non-zero exit but produced mast.xml')
        mast_xml = os.path.join(mast_dir, 'mast.xml')
        if os.path.exists(mast_xml) and os.path.getsize(mast_xml) > 0:
            mast = parser.parse_mast_xml(mast_xml)
            result['mast'] = {
                'version': mast['version'],
                'motif_count': len(mast['motifs']),
                'hits_total': mast['hits_total'],
                'sequences': mast['sequences'],
            }
        else:
            result['mast'] = None
    else:
        result['mast'] = None

    output_files = _collect_output_files(run_path, Path(meme_dir), Path(mast_dir))
    result['output_id'] = run_id
    result['output_files'] = sorted(output_files.keys())
    if keep_dir:
        result['output_dir'] = tmp_dir
    return result


def default_params() -> dict:
    """The parameter schema advertised by the params metadata endpoint."""
    return {
        'seq_mode': {'default': 'protein', 'choices': list(SEQ_MODES)},
        'mod': {'default': 'zoops', 'choices': list(ALLOWED_MOD)},
        'nmotifs': {'default': 5, 'min': 1, 'max': 100},
        'minw': {'default': 6, 'min': 1, 'max': 100},
        'maxw': {'default': 50, 'min': 1, 'max': 300},
        'minsites': {'default': 2, 'min': 1},
        'maxsites': {'default': 0, 'min': 0, 'help': '0 = no limit'},
        'evt': {'default': 0, 'min': 0, 'help': '0 = no E-value filter'},
        'objfun': {'default': 'classic', 'choices': list(ALLOWED_OBJECTIVE)},
        'markov_order': {'default': 0, 'min': 0, 'max': 10},
        'prior': {'default': 'dmix', 'choices': list(ALLOWED_PRIOR)},
        'spmap': {'default': 'pam', 'choices': list(ALLOWED_SPMAP)},
        'revcomp': {'default': True, 'help': 'search both strands (dna/rna only)'},
    }
