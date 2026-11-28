"""根据基因 ID 查询注释。

v2 结构：gene_annotation_v2（gene -> entry） + annotation_entry（source+accession）
+ annotation_detail（富字段，按 source+annotation_id 对应 entry.accession）。
"""
from CottonOGD.models import (
    AnnotationEntry,
    AnnotationDetail,
    AnnotationSource,
    GeneAnnotation,
    GeneMaster,
)

# AnnotationDetail 上与旧接口一致、需原样透出的字段
_LEGACY_FIELDS = (
    'protein_name', 'gene_name', 'species', 'ox', 'pe', 'sv', 'full_header',
    'pfam_type', 'clan', 'model_length', 'gathering_threshold',
    'cog_category', 'cog_class', 'eggnog_og',
)


def _legacy_fields(entry) -> dict:
    """entry.metadata['legacy_fields'] 兜底（迁移 0063 写入）。"""
    if entry is None or not isinstance(entry.metadata, dict):
        return {}
    return entry.metadata.get('legacy_fields') or {}


def _details_for(entries) -> dict:
    """批量取 detail：{(source_id, accession): AnnotationDetail}。"""
    entries = [e for e in entries if e is not None and e.accession]
    if not entries:
        return {}
    source_ids = {e.source_id for e in entries}
    accessions = {e.accession for e in entries}
    details = AnnotationDetail.objects.filter(
        source_id__in=source_ids,
        annotation_id__in=accessions,
    ).select_related('source')
    return {(d.source_id, d.annotation_id): d for d in details}


def _annotation_block(entry, detail) -> dict:
    """组装单条注释（detail 优先，缺失时回退 entry/metadata）。"""
    legacy = _legacy_fields(entry)
    block = {
        'id': detail.id if detail else (entry.id if entry else None),
        'annotation_id': (detail.annotation_id if detail
                          else (entry.accession if entry else None)),
        'description': (detail.description if detail
                        else (entry.description if entry else None)),
    }
    for field in _LEGACY_FIELDS:
        block[field] = (getattr(detail, field) if detail else legacy.get(field))
    block['accession'] = (detail.accession if detail
                          else (entry.accession if entry else None))
    block['other_info'] = (detail.other_info if detail
                           else legacy.get('other_info'))
    return block


def _source_dict(source) -> dict:
    return {
        'id': source.id if source else None,
        'name': source.name if source else None,
        'description': source.description if source else None,
    }


def get_annotation(id_id):
    """根据基因 ID（单个或列表）查询注释信息。"""
    if not id_id:
        return []
    if isinstance(id_id, str):
        ids = [id_id]
    elif isinstance(id_id, list):
        ids = id_id
    else:
        return []
    if not ids:
        return []

    links = list(GeneAnnotation.objects.filter(gene_id__in=ids).values(
        'gene_id', 'annotation_entry_id', 'source_id'))
    if not links:
        return []

    entry_ids = {link['annotation_entry_id'] for link in links
                 if link['annotation_entry_id'] is not None}
    entries = {e.id: e for e in AnnotationEntry.objects
               .filter(id__in=entry_ids).select_related('source')}
    details = _details_for(entries.values())
    genome_by_id = dict(GeneMaster.objects.filter(id__in=ids)
                        .values_list('id', 'genome_id'))
    source_by_id = {}
    if any(e is None for e in (entries.get(link['annotation_entry_id'])
                               for link in links)):
        source_by_id = {s.id: s for s in AnnotationSource.objects.all()}

    result = []
    for link in links:
        entry = entries.get(link['annotation_entry_id'])
        detail = (details.get((entry.source_id, entry.accession))
                  if entry else None)
        source = entry.source if entry else source_by_id.get(link['source_id'])
        result.append({
            'id_id': link['gene_id'],
            'genome_id': genome_by_id.get(link['gene_id']),
            'source': _source_dict(source),
            'annotation': _annotation_block(entry, detail),
        })
    return result


def get_annotation_source():
    """获取所有注释来源。"""
    sources = AnnotationSource.objects.all()
    return [{'id': s.id, 'name': s.name, 'description': s.description}
            for s in sources]


def get_genes_by_annotation_id(annotation_id: str, genome_ids: list = None):
    """根据注释 accession 取关联基因（db_id）列表，可按基因组过滤。"""
    entry_ids = list(AnnotationEntry.objects
                     .filter(accession=annotation_id)
                     .values_list('id', flat=True))
    if not entry_ids:
        return []
    gene_ids = list(GeneAnnotation.objects
                    .filter(annotation_entry_id__in=entry_ids)
                    .values_list('gene_id', flat=True))
    if genome_ids:
        valid = set(GeneMaster.objects
                    .filter(id__in=gene_ids, genome_id__in=genome_ids)
                    .values_list('id', flat=True))
        gene_ids = [gid for gid in gene_ids if gid in valid]
    return gene_ids


def get_annotation_detail(annotation_id: str):
    """根据注释 accession 取详情（detail 优先，缺失回退 entry）。"""
    detail = (AnnotationDetail.objects.filter(annotation_id=annotation_id)
              .select_related('source').first())
    if detail is not None:
        payload = {
            'id': detail.id,
            'annotation_id': detail.annotation_id,
            'source': detail.source.name if detail.source else None,
            'description': detail.description,
        }
        for field in _LEGACY_FIELDS:
            payload[field] = getattr(detail, field)
        payload['accession'] = detail.accession
        payload['other_info'] = detail.other_info
        return payload

    entry = (AnnotationEntry.objects.filter(accession=annotation_id)
             .select_related('source').first())
    if entry is None:
        return None
    legacy = _legacy_fields(entry)
    payload = {
        'id': entry.id,
        'annotation_id': entry.accession,
        'source': entry.source.name if entry.source else None,
        'description': entry.description,
    }
    for field in _LEGACY_FIELDS:
        payload[field] = legacy.get(field)
    payload['accession'] = entry.accession
    payload['other_info'] = legacy.get('other_info')
    return payload
