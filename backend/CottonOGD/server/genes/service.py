"""基因详情/摘要服务（纯数据层，无 HTTP 依赖）。

收敛 views/gene_id_result.py。
"""
from __future__ import annotations

import logging

from CottonOGD.common.errors import InvalidValueError
from CottonOGD.models import (
    GeneMaster,
    gene_go,
    gene_kegg,
)
from CottonOGD.server.annotations.gene import get_annotation
from CottonOGD.server.files.gff_tabix import fetch_rows_by_db_ids
from CottonOGD.server.genes import id_resolver
from CottonOGD.server.seq_fetch import fetch_by_id, fetch_region

logger = logging.getLogger(__name__)


def build_jbrowse_url(seqid: str, start: int, end: int,
                      genome_name: str) -> str:
    """生成 JBrowse 3.6.5 单基因视图 URL。"""
    loc = f'{seqid}:{max(0, start - 1000)}-{end + 1000}'
    return (f'/assets/jbrowse/index.html?config=data/{genome_name}/config.json'
            f'&assembly={genome_name}&loc={loc}&tracks=GFF')


def parse_mrna_ids(attributes: str) -> list[str]:
    """从 GFF attributes 提取 ID=（转录本 ID）；解析失败返回空列表。"""
    if not attributes:
        return []
    for field in attributes.split(';'):
        key, _, value = field.partition('=')
        if key.strip() == 'ID' and value.strip():
            return [value.strip()]
    return []


def _go_rows_by_db_ids(db_ids: list) -> list[dict]:
    """按 db_id 取 GO 注释（gene_go + 本体字典），字段与前端约定一致。"""
    from CottonOGD.server.annotations.ontology import go_meta

    rows = (gene_go.objects
            .filter(id_id__in=db_ids, go_id__isnull=False)
            .values('id_id', 'go_id'))
    definitions = go_meta()
    return [{
        'id_id': row['id_id'],
        'go_id': row['go_id'],
        'name': (definitions.get(row['go_id']) or {}).get('name', ''),
        'namespace': (definitions.get(row['go_id']) or {}).get('namespace', ''),
        'description': (definitions.get(row['go_id']) or {}).get('definition', ''),
    } for row in rows]


def _kegg_rows_by_db_ids(db_ids: list) -> list[dict]:
    """按 db_id 取 KEGG 注释（gene_kegg + 本体字典），字段与前端约定一致。"""
    from CottonOGD.server.annotations.ontology import ko_meta

    rows = (gene_kegg.objects
            .filter(id_id__in=db_ids, kegg_id__isnull=False)
            .values('id_id', 'kegg_id'))
    definitions = ko_meta()
    return [{
        'id_id': row['id_id'],
        'kegg_id': row['kegg_id'],
        'name': (definitions.get(row['kegg_id']) or {}).get('name', ''),
        'description': (definitions.get(row['kegg_id']) or {}).get('full_name', ''),
        'ec_number': (definitions.get(row['kegg_id']) or {}).get('ec_number', ''),
        'is_enzyme': (definitions.get(row['kegg_id']) or {}).get('is_enzyme', False),
    } for row in rows]


def gene_summary(db_ids: list, *, with_gff: bool = True,
                 with_go: bool = True, with_kegg: bool = True) -> dict:
    """轻量基因摘要：注释 + GFF 行 + GO/KEGG 注释。

    GFF 行仍从 tabix 索引随机检索（data/Genome/gff/{genome}.gff.gz +
    .tbi），以便展示 gene/mRNA/CDS/exon 等完整特征；索引缺失或无匹配时
    返回空行。

    热加载：with_gff/with_go/with_kegg 默认 True 保持向后兼容；
    调用方可将其置 False 先返回基础注释（geneid_result），再由独立
    接口按需拉取 GFF/GO/KEGG，避免首次请求阻塞。
    """
    if not db_ids:
        return {'geneid_result': [], 'gene_info_result': [],
                'gene_go_result': [], 'gene_kegg_result': []}

    annotation_result = get_annotation(db_ids)

    gff_rows = _gff_rows_by_db_ids(db_ids) if with_gff else []
    go_rows = _go_rows_by_db_ids(db_ids) if with_go else []
    kegg_rows = _kegg_rows_by_db_ids(db_ids) if with_kegg else []

    return {
        'geneid_result': list(annotation_result),
        'gene_info_result': gff_rows,
        'gene_go_result': go_rows,
        'gene_kegg_result': kegg_rows,
    }


def _gff_rows_by_db_ids(db_ids: list) -> list[dict]:
    """按 db_id 列表取 GFF 行（tabix 随机检索，含全部子特征）。"""
    return fetch_rows_by_db_ids(db_ids)


def _get_transcript_seq(genome_name: str, tr_id: str,
                        gene_type: str) -> str:
    """从产物 fa 文件提取转录本序列；文件/索引/ID 缺失返回 ''。"""
    return fetch_by_id(genome_name, gene_type, tr_id) or ''


def gene_detail(db_ids: list) -> dict:
    """完整基因详情：GFF、六类转录本序列、基因序列、GO/KEGG、JBrowse URL。"""
    if not db_ids:
        raise ValueError('db_ids is empty')

    annotation_result = get_annotation(db_ids)
    gff_qs = _gff_rows_by_db_ids(db_ids)
    gene = next((item for item in gff_qs if item.get('type') == 'gene'), None)
    seqid, start, end, gene_id, genome_name = '', 0, 0, '', ''
    jbrowse_url = ''
    if gene:
        seqid = gene.get('seqid') or ''
        start = gene.get('start') or 0
        end = gene.get('end') or 0
        gene_master = GeneMaster.objects.filter(id=db_ids[0]).first()
        gene_id = gene_master.geneid if gene_master else ''
        genome_name = gene.get('genome') or ''
        if genome_name and seqid:
            jbrowse_url = build_jbrowse_url(seqid, start, end, genome_name)

    mrna_transcripts = []
    for item in [it for it in gff_qs if it.get('type') == 'mRNA']:
        for tr_id in parse_mrna_ids(item.get('attributes') or ''):
            mrna_transcripts.append({
                'id': tr_id,
                'cdna_seq': _get_transcript_seq(genome_name, tr_id, 'cdna'),
                'cds_seq': _get_transcript_seq(genome_name, tr_id, 'cds'),
                'downstream_seq': _get_transcript_seq(genome_name, tr_id, 'downstream'),
                'mrna_seq': _get_transcript_seq(genome_name, tr_id, 'mrna'),
                'protein_seq': _get_transcript_seq(genome_name, tr_id, 'pro'),
                'upstream_seq': _get_transcript_seq(genome_name, tr_id, 'upstream'),
            })

    # gene_seq 表已删除：基因序列仅从参考基因组 fa 按区间切片。
    gene_seq_text = ''
    if genome_name and seqid and start and end:
        gene_seq_text = fetch_region(genome_name, seqid, start, end, '+') or ''

    return {
        'seqid': seqid,
        'start': start,
        'end': end,
        'genome_id': genome_name,
        'IDs': gene_id,
        'db_id': str(db_ids[0]),
        'gene_seq': gene_seq_text,
        'geneid_result': list(annotation_result),
        'gff_data': list(gff_qs),
        'gene_go_result': _go_rows_by_db_ids(db_ids),
        'gene_kegg_result': _kegg_rows_by_db_ids(db_ids),
        'mrna_transcripts': mrna_transcripts,
        'jbrowse_url': jbrowse_url,
    }


def _orthogroup_summary(geneid: str) -> list[dict]:
    """基因所属 OG 的轻量概览（完整成员走 orthofinder 域接口）。

    大 OG 成员可达数万，不能在基因详情里展开；这里只给 OG 元数据。
    """
    if not geneid:
        return []
    # 局部导入：避免 genes 与 orthofinder 服务在模块加载期互相牵连
    from CottonOGD.server.orthofinder.service import gene_orthogroup_summary

    return gene_orthogroup_summary(geneid)


def gene_lookup(raw_ids, genome_id='', *, mode='summary',
                with_gff: bool = True, with_go: bool = True,
                with_kegg: bool = True) -> dict:
    """统一基因 ID 检索入口：解析输入并返回摘要/详情。

    原先前端在首页、区间检索、基因检索等处分别调用 summary/detail/id-map，
    并各自用 GFF attributes 拼 search_map；这里一次返回解析结果与摘要，
    调用方只需一个请求。

    Args:
        raw_ids: 单个 ID、分隔字符串或列表（db_id/geneid/版本号/alias/转录本）。
        genome_id: 可选基因组名（支持逗号分隔多个）。
        mode: ``ids`` 只返回解析结果；``summary`` 附带轻量摘要；
              ``detail`` 附带完整详情（要求恰好解析出一个基因）。
    """
    mode = (mode or 'summary').strip().lower()
    if mode not in ('ids', 'summary', 'detail'):
        raise InvalidValueError("mode 必须为 'ids' / 'summary' / 'detail'")

    results, unresolved = id_resolver.lookup_inputs(raw_ids, genome_id)
    db_ids = list(dict.fromkeys(
        item['db_id'] for item in results if item['found']))
    search_map = {
        item['input']: {
            'db_id': item['db_id'],
            'geneid': item['geneid'],
            'genome_id': item['genome_id'],
            'alias': item['alias'],
            'match_type': item['match_type'],
        }
        for item in results if item['found']
    }
    payload = {
        'query': {
            'ids': [item['input'] for item in results],
            'genome_id': genome_id or '',
        },
        'results': results,
        'unresolved': unresolved,
        'db_ids': db_ids,
        'search_map': search_map,
    }

    if mode == 'ids':
        return payload
    if mode == 'detail':
        if len(db_ids) != 1:
            raise InvalidValueError(
                'detail 模式要求恰好解析出一个基因，'
                f'当前解析出 {len(db_ids)} 个')
        detail = gene_detail(db_ids)
        # 基因详情一并给出所属 OG（前端无需再单独调 orthofinder 接口）
        geneid = (GeneMaster.objects.filter(id=db_ids[0])
                  .values_list('geneid', flat=True).first()
                  or detail.get('IDs') or '')
        detail['orthogroups'] = _orthogroup_summary(geneid)
        payload['detail'] = detail
        return payload

    if db_ids:
        payload.update(gene_summary(db_ids, with_gff=with_gff,
                                    with_go=with_go, with_kegg=with_kegg))
    else:
        payload.update({'geneid_result': [], 'gene_info_result': [],
                        'gene_go_result': [], 'gene_kegg_result': []})
    return payload