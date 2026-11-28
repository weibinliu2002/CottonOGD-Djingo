"""LLM 工具：基因详情与转录因子家族查询。"""
from __future__ import annotations

from typing import Annotated

from django.db.models import Count

from CottonOGD.common.errors import NotFoundError
from CottonOGD.common.tooling import tool
from CottonOGD.models import Family, GeneMaster
from CottonOGD.server.ai.utils import clip_items, resolve_genome
from CottonOGD.server.genes import id_resolver, service as genes_service


def _resolve_db_ids(gene_id: str, genome: str) -> tuple[list[int], str | None]:
    genome_id = resolve_genome(genome)
    db_ids = id_resolver.resolve_input_ids(gene_id, genome_id)
    if not db_ids:
        raise NotFoundError(
            f"基因 '{gene_id}' 未找到"
            + (f"（限定基因组 {genome_id}）" if genome_id else '')
            + '。可先调用 search_gene 确认正确 ID。')
    return db_ids, genome_id


@tool(domain='genes', name='get_gene_detail', max_result_chars=12000)
def get_gene_detail(
    gene_id: Annotated[str, '基因 ID（必填）'],
    genome: Annotated[str, '所属基因组名（可选，用于消歧）'] = '',
) -> dict:
    """获取单个基因的坐标、转录本、功能注释、GO、KEGG、TF 家族与 JBrowse 链接。"""
    db_ids, _ = _resolve_db_ids(str(gene_id or '').strip(), genome)
    db_id = db_ids[0]

    master = GeneMaster.objects.select_related('genome').filter(id=db_id).first()
    if master is None:
        raise NotFoundError(f'基因主键 {db_id} 不存在')
    summary = genes_service.gene_summary([db_id])
    gff = summary.get('gene_info_result', [])
    gene_row = next((row for row in gff if row.get('type') == 'gene'), None)
    transcripts = []
    for row in gff:
        if row.get('type') != 'mRNA':
            continue
        for tr_id in genes_service.parse_mrna_ids(row.get('attributes')):
            transcripts.append({
                'transcript_id': tr_id,
                'seqid': row.get('seqid'), 'start': row.get('start'),
                'end': row.get('end'), 'strand': row.get('strand'),
            })

    annotations = []
    for ann in clip_items(summary.get('geneid_result', []), 20):
        detail = ann.get('annotation') or {}
        annotations.append({
            'source': (ann.get('source') or {}).get('name'),
            'annotation_id': detail.get('annotation_id'),
            'protein_name': detail.get('protein_name'),
            'description': detail.get('description'),
        })

    family = Family.objects.filter(id=db_id).values(
        'TF_class', 'class_name', 'TF_name').first()
    jbrowse_url = None
    if gene_row and master.genome_id:
        jbrowse_url = genes_service.build_jbrowse_url(
            gene_row['seqid'], gene_row['start'], gene_row['end'],
            master.genome.name)

    return {
        'gene_id': master.geneid,
        'db_id': db_id,
        'genome': master.genome.name if master.genome else '',
        'seqid': gene_row['seqid'] if gene_row else None,
        'start': gene_row['start'] if gene_row else None,
        'end': gene_row['end'] if gene_row else None,
        'strand': gene_row['strand'] if gene_row else None,
        'transcripts': clip_items(transcripts, 10),
        'annotations': annotations,
        'go': [{'go_id': row.get('go_id_id')}
               for row in clip_items(summary.get('gene_go_result', []), 30)],
        'kegg': [{'ko_id': row.get('kegg_id_id')}
                 for row in clip_items(summary.get('gene_kegg_result', []), 15)],
        'tf_family': family,
        'jbrowse_url': jbrowse_url,
    }


@tool(domain='genes', name='search_transcription_factor', max_result_chars=8000)
def search_transcription_factor(
    genome: Annotated[str, '限定基因组（物种名，可留空）'] = '',
    family: Annotated[str, '家族名，如 NAC、MYB、bHLH；留空返回家族列表'] = '',
    type: Annotated[str, "TF=转录因子（默认），TR=转录调节子"] = 'TF',
    limit: Annotated[int, '返回数量，默认 10，最大 50'] = 10,
) -> dict:
    """查询转录因子（TF）/转录调节子（TR）家族及成员基因。"""
    tf_type = str(type or 'TF').strip().upper()
    if tf_type not in ('TF', 'TR'):
        raise ValueError("type 只支持 'TF' 或 'TR'")
    limit = max(1, min(int(limit or 10), 50))
    genome_id = resolve_genome(genome)
    family = str(family or '').strip()

    qs = Family.objects.filter(TF_class=tf_type)
    if genome_id:
        qs = qs.filter(genome__name=genome_id)

    if not family:
        overview = list(qs.values('class_name').annotate(
            count=Count('id')).order_by('-count')[:50])
        return {
            'total_families': len(overview),
            'families': [{'family': row['class_name'], 'count': row['count']}
                         for row in overview],
            'hint': 'family 为空，已返回家族列表；请指定 family 后再次查询基因',
        }

    rows = list(qs.filter(class_name=family).values(
        'geneid', 'TF_class', 'class_name', 'genome__name')[:limit])
    if not rows:
        rows = list(qs.filter(class_name__icontains=family).values(
            'geneid', 'TF_class', 'class_name', 'genome__name')[:limit])
    if not rows:
        return {'total': 0, 'results': [],
                'hint': f'未找到 {tf_type} 家族 {family!r}；family 留空可获取家族列表'}
    return {
        'total': len(rows),
        'results': [{'gene_id': row['geneid'], 'genome': row['genome__name'],
                     'family': row['class_name'], 'type': row['TF_class']}
                    for row in rows],
    }
