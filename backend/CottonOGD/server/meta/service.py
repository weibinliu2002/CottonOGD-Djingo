"""物种/家族元数据服务（纯数据层，无 HTTP 依赖）。

收敛 views/base_info.py 的数据库访问逻辑。
"""
from __future__ import annotations

import logging

from CottonOGD.common.errors import InvalidValueError, NotFoundError
from CottonOGD.models import Family, Species_info
from CottonOGD.server import orthofinder_files as ofs

logger = logging.getLogger(__name__)

# OrthoFinder 统计分区：默认只返回体积可控的三部分；orthologs 矩阵与
# duplications 明细体积大（258x258 / 12 万行），需显式请求。
STATISTICS_SECTIONS = ('overall', 'per_species', 'duplications', 'orthologs',
                       'species_overlaps')
DEFAULT_STATISTICS_SECTIONS = ('overall', 'per_species', 'duplications')


def list_species() -> list[dict]:
    """全部物种信息（Species_info 全字段）。"""
    return list(Species_info.objects.all().values())


def get_species_by_name(name: str) -> dict | None:
    return Species_info.objects.filter(name=name).values().first()


def family_info(selected_genome: str = '', tf_class: str = '') -> dict:
    """家族信息：过滤（基因组 + TF 分类可选）并按 TF_name 计数。

    与原 get_family_info 一致：两个过滤条件同时给出才生效，否则返回全量。

    Returns:
        {'family_info': [{'name','count'}, ...], 'family_list': [...]}
    """
    selected_genome = (selected_genome or '').strip()
    tf_class = (tf_class or '').strip()

    if selected_genome and tf_class:
        species = Species_info.objects.filter(name=selected_genome).first()
        if species is None:
            raise NotFoundError(f'species not found: {selected_genome}')
        family_list = list(
            Family.objects.filter(genome_id=species.id, TF_class=tf_class)
            .values())
    else:
        family_list = list(Family.objects.all().values())

    counts: dict[str, int] = {}
    for family in family_list:
        name = family.get('TF_name')
        if name in counts:
            counts[name] += 1
        else:
            counts[name] = 1

    return {
        'family_info': [{'name': name, 'count': count}
                        for name, count in counts.items()],
        'family_list': family_list,
    }


def require_species(name: str) -> Species_info:
    """按名称取物种，不存在抛 40401。"""
    if not (name or '').strip():
        raise InvalidValueError('genome name is required')
    species = Species_info.objects.filter(name=name.strip()).first()
    if species is None:
        raise NotFoundError(f'species not found: {name}')
    return species


def orthofinder_statistics(sections=None, kind: str = 'totals') -> dict:
    """OrthoFinder 统计数据汇总（供前端像物种/TF 数据一样一次性缓存）。

    默认返回 overall / per_species / duplications（物种树节点）三部分：
    体积可控且都是页面概览需要的。``orthologs``（258x258 矩阵）与
    ``duplications`` 的 OG 明细（12 万行）体积大，需通过 ``sections``
    显式请求。

    Args:
        sections: 逗号分隔字符串或列表；缺省为 DEFAULT_STATISTICS_SECTIONS。
        kind: orthologs 分区的统计类型（totals/one-to-one/one-to-many/
              many-to-one/many-to-many）。
    """
    if sections is None or sections == '':
        selected = list(DEFAULT_STATISTICS_SECTIONS)
    elif isinstance(sections, str):
        selected = [s.strip().lower() for s in sections.split(',') if s.strip()]
    else:
        selected = [str(s).strip().lower() for s in sections if str(s).strip()]

    unknown = [s for s in selected if s not in STATISTICS_SECTIONS]
    if unknown:
        raise InvalidValueError(
            f'未知统计分区：{", ".join(unknown)}；可选：'
            f'{", ".join(STATISTICS_SECTIONS)}')

    kind = (kind or 'totals').strip().lower()
    try:
        result = {'type': 'orthofinder', 'sections': selected}
        if 'overall' in selected:
            result['overall'] = ofs.statistics_overall()
        if 'per_species' in selected:
            result['per_species'] = ofs.statistics_per_species()
        if 'duplications' in selected:
            result['duplications'] = {
                'tree_nodes': ofs.duplications_per_species_tree_node(),
            }
        if 'orthologs' in selected:
            result['orthologs'] = ofs.ortholog_stats(kind)
        if 'species_overlaps' in selected:
            result['species_overlaps'] = {
                'available': False,
                'error': 'Orthogroups_SpeciesOverlaps.tsv 未由本次 '
                         'OrthoFinder 运行生成',
            }
    except ofs.OrthoFinderDataError as exc:
        raise NotFoundError(str(exc)) from exc
    return result