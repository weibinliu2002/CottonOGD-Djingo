"""LLM 工具：直系同源查询。"""
from __future__ import annotations

from typing import Annotated

from CottonOGD.common.tooling import tool
from CottonOGD.server.orthofinder import service


@tool(domain='orthofinder', name='gene_orthologs', max_result_chars=10000)
def gene_orthologs(
    geneid: Annotated[str, '基因 ID'],
    species: Annotated[str, '限定该基因所属物种（可选）'] = '',
    partner_species: Annotated[str, '只返回与这些物种的直系同源（逗号分隔，可选）'] = '',
    og_code: Annotated[str, '限定 Orthogroup（可选）'] = '',
) -> dict:
    """查询基因在其它物种中的真实直系同源基因。"""
    return service.gene_orthologs(
        str(geneid or ''), species=species,
        partner_species=partner_species, og_code=og_code)
