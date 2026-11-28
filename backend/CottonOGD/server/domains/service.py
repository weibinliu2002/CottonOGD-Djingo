"""Read iTAK/HMMER domain hits from the current TF data tree."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from django.conf import settings


HEADER = "target name accession tlen query name accession qlen E-value score bias # of c-Evalue i-Evalue score bias from to from to from to acc description"


def _root() -> Path:
    return Path(getattr(settings, "TF_FAMILY_ROOT", "" ) or
                Path(settings.BASE_DIR) / "data" / "TF_family").resolve()


def _safe_part(value: str, name: str) -> str:
    value = str(value or "").strip()
    if not value or value in {".", ".."} or "/" in value or "\\" in value:
        raise ValueError(f"invalid {name}")
    return value


def _parse_float(value: str) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _parse_file(path: Path, gene: str | None = None) -> list[dict[str, Any]]:
    hits = []
    with path.open(encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if not line.strip() or line.startswith("#"):
                continue
            fields = line.split()
            if len(fields) < 22:
                continue
            if gene and fields[0] != gene:
                continue
            # HMMER tblout: target, query, full-sequence stats, then
            # domain c-Evalue/i-Evalue and alignment coordinates.
            hits.append({
                "gene_id": fields[0], "target_length": int(fields[2]),
                "domain": fields[3], "domain_accession": fields[4],
                "evalue": _parse_float(fields[6]),
                "score": _parse_float(fields[7]),
                "i_evalue": _parse_float(fields[12]),
                "domain_score": _parse_float(fields[13]),
                "hmm_from": int(fields[15]), "hmm_to": int(fields[16]),
                "ali_from": int(fields[17]), "ali_to": int(fields[18]),
                "env_from": int(fields[19]), "env_to": int(fields[20]),
                "accuracy": _parse_float(fields[21]) if len(fields) > 21 else None,
            })
    return hits


def search(*, genome: str, family: str, gene: str | None = None,
           category: str = "TF") -> dict[str, Any]:
    genome = _safe_part(genome, "genome")
    family = _safe_part(family, "family")
    category = _safe_part(category, "category")
    root = _root()
    path = root / genome / "TF_result" / f"{category}_pro" / family / f"{family}.hmm.result"
    if not path.is_file() or not path.resolve().is_relative_to(root):
        return {
            "scope": "transcription_factor",
            "annotation_type": "tf_hmm_domain",
            "source_name": "iTAK",
            "source_format": "HMMER domain table",
            "genome": genome, "category": category, "family": family,
            "gene_id": gene, "hits": [], "found": False,
        }
    hits = _parse_file(path, gene=gene)
    return {
        # This endpoint deliberately exposes only the iTAK TF HMM track.
        "scope": "transcription_factor",
        "annotation_type": "tf_hmm_domain",
        "source_name": "iTAK",
        "source_format": "HMMER domain table",
        "genome": genome, "category": category, "family": family,
        "gene_id": gene, "hits": hits, "found": True,
        "source": str(path.relative_to(root)),
    }
