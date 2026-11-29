"""Parse MEME/MAST XML into plain Python data.

The XML schema is stable across MEME 5.x.  Only the fields the API needs are
extracted: motif descriptors (width, sites, E-value, IC, consensus), per-motif
contributing sites with flanks, and MAST hit positions.  Letter references in
``<site>`` are resolved against the alphabet declared in the document.
"""
from __future__ import annotations

from typing import Any
from xml.etree import ElementTree as ET

SITE_DETAIL_LIMIT = 200


def _to_int(value, default: int = 0) -> int:
    if value in (None, ''):
        return default
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _to_float(value) -> float | None:
    if value in (None, ''):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _alphabet(root) -> dict[str, str]:
    """letter id -> symbol（用于把 letter_ref 还原成残基）。"""
    mapping: dict[str, str] = {}
    for letter in root.findall('alphabet/letter'):
        lid = letter.get('id', '')
        symbol = letter.get('symbol', lid)
        if not lid:
            continue
        mapping[lid] = symbol
    return mapping


def parse_meme_xml(path: str) -> dict[str, Any]:
    """解析 MEME 输出 XML。"""
    root = ET.parse(path).getroot()
    letters = _alphabet(root)

    seq_nodes = (root.findall('training_set/sequence')
                 or root.findall('training_set/sequences/sequence')
                 or root.findall('sequences/sequence'))
    sequences = {
        seq.get('id', ''): {
            'name': seq.get('name', ''),
            'length': _to_int(seq.get('length')),
        }
        for seq in seq_nodes
    }

    training = root.find('training_set')
    motifs: list[dict] = []
    sites_total = 0
    for motif in root.findall('motifs/motif'):
        sites: list[dict] = []
        for site in motif.findall('contributing_sites/contributing_site'):
            seq_meta = sequences.get(site.get('sequence_id', ''), {})
            residue = ''.join(
                letters.get(letter.get('letter_id', ''),
                            letter.get('letter_id', ''))
                for letter in site.findall('site/letter_ref')
            )
            sites.append({
                'sequence_id': site.get('sequence_id', ''),
                'sequence_name': seq_meta.get('name', ''),
                'position': _to_int(site.get('position')),
                'strand': site.get('strand', ''),
                'pvalue': _to_float(site.get('pvalue')),
                'site': residue,
                'left_flank': (site.findtext('left_flank') or '').strip(),
                'right_flank': (site.findtext('right_flank') or '').strip(),
            })
        sites_total += len(sites)
        motifs.append({
            'id': motif.get('id', ''),
            'alt': motif.get('alt', ''),
            'consensus': motif.get('name', ''),
            'width': _to_int(motif.get('width')),
            'sites': _to_int(motif.get('sites'), len(sites)),
            'ic': _to_float(motif.get('ic')),
            're': _to_float(motif.get('re')),
            'llr': _to_float(motif.get('llr')),
            'p_value': _to_float(motif.get('p_value')),
            'e_value': _to_float(motif.get('e_value')),
            'sites_detail': sites[:SITE_DETAIL_LIMIT],
            'sites_detail_truncated': max(0, len(sites) - SITE_DETAIL_LIMIT),
        })

    return {
        'version': root.get('version', ''),
        'release': root.get('release', ''),
        'sequence_count': _to_int(
            training.get('primary_count') if training is not None else None,
            len(sequences)),
        'residues': _to_int(
            training.get('primary_positions') if training is not None else None),
        'motifs': motifs,
        'sites_total': sites_total,
    }


def parse_mast_xml(path: str) -> dict[str, Any]:
    """解析 MAST 输出 XML。"""
    root = ET.parse(path).getroot()

    motifs = [{
        'id': motif.get('id', ''),
        'alt': motif.get('alt', ''),
        'length': _to_int(motif.get('length')),
        'sites': _to_int(motif.get('nsites')),
        'e_value': _to_float(motif.get('evalue')),
    } for motif in root.findall('motifs/motif')]
    by_index = {str(i): m for i, m in enumerate(motifs)}

    sequences: list[dict] = []
    hits_total = 0
    for seq in root.findall('sequences/sequence'):
        score = seq.find('score')
        hits: list[dict] = []
        for hit in seq.findall('seg/hit'):
            idx = hit.get('idx', '')
            motif = by_index.get(idx, {})
            hits.append({
                'motif_index': (_to_int(idx)
                                if idx.lstrip('-').isdigit() else None),
                'motif_id': motif.get('id', ''),
                'motif_alt': motif.get('alt', ''),
                'position': _to_int(hit.get('pos')),
                'pvalue': _to_float(hit.get('pvalue')),
                'match': hit.get('match', ''),
            })
        hits_total += len(hits)
        sequences.append({
            'name': seq.get('name', ''),
            'length': _to_int(seq.get('length')),
            'combined_pvalue': _to_float(
                score.get('combined_pvalue') if score is not None else None),
            'evalue': _to_float(
                score.get('evalue') if score is not None else None),
            'hits': hits,
        })

    return {
        'version': root.get('version', ''),
        'motifs': motifs,
        'sequences': sequences,
        'hits_total': hits_total,
    }
