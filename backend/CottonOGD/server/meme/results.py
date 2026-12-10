"""Read precomputed MEME groups produced by WorkFile."""
from __future__ import annotations

import csv
from pathlib import Path
from django.conf import settings
from CottonOGD.server.meme import parser


def _root() -> Path:
    return Path(getattr(settings, 'MEME_RESULTS_ROOT', '') or
                Path(settings.BASE_DIR).parent / 'WorkFile' / 'results').resolve()


def _safe(value: str) -> str:
    value = str(value or '').strip()
    if not value or value in {'.', '..'} or '/' in value or '\\' in value:
        raise ValueError('invalid path component')
    return value


def _output_dir(group_id: str, genome: str | None = None) -> Path:
    group_id = _safe(group_id)
    root = _root()
    out = root / _safe(genome) / 'meme' / 'results' / group_id if genome else root / 'meme' / 'results' / group_id
    if not out.resolve().is_relative_to(root):
        raise ValueError('invalid result path')
    return out


def raw_path(*, group_id: str, genome: str, fmt: str) -> Path:
    """Return only the two explicitly downloadable raw MEME files."""
    if fmt not in {'xml', 'txt'}:
        raise ValueError('format must be xml or txt')
    path = _output_dir(group_id, genome) / 'raw' / ('meme.xml' if fmt == 'xml' else 'meme.txt')
    if not path.is_file():
        raise FileNotFoundError(path.name)
    return path


def get(group_id: str, genome: str | None = None) -> dict:
    out = _output_dir(group_id, genome)
    xml = out / 'raw' / 'meme.xml'
    if not xml.is_file():
        return {'group_id': _safe(group_id), 'found': False, 'motifs': [], 'mast': None}
    meme = parser.parse_meme_xml(str(xml))
    mast_xml = out / 'mast' / 'mast.xml'
    mast = parser.parse_mast_xml(str(mast_xml)) if mast_xml.is_file() else None
    return {'group_id': _safe(group_id), 'found': True, 'motifs': meme.get('motifs', []),
            'meme': {'version': meme.get('version'), 'motif_count': len(meme.get('motifs', []))},
            'mast': mast}


def groups(genome: str | None = None) -> list[dict]:
    root = _root()
    manifests = [root / _safe(genome) / 'meme' / 'groups.tsv'] if genome else list(root.glob('*/meme/groups.tsv'))
    rows = []
    for manifest in manifests:
        if not manifest.is_file():
            continue
        with manifest.open(encoding='utf-8', newline='') as fh:
            rows.extend(csv.DictReader(fh, delimiter='\t'))
    return rows
