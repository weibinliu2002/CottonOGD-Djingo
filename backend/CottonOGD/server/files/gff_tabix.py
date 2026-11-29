"""基因组 GFF 文件的 tabix 加速检索服务（server 层，纯数据层无 HTTP 依赖）。

对 `data/Genome/gff/{genome}.gff.gz`（与配套 `.tbi` 索引）做随机区间
检索，替代对 MySQL `gene_assembly`（~2.45 亿行，COUNT 即超时）的逐基因
扫描。

设计约束（对应任务附件）：
- 所有路径通过 settings/环境变量集中配置，禁止在服务端写绝对路径；
- pysam TabixFile 句柄与基因索引做 LRU/进程缓存，避免每次查询重复打开
  索引（open ~0.45s）或重复扫描全基因组；
- 坐标约定：GFF 1-based inclusive，pysam.fetch(seqid, start, end) 是 0-based
  half-open，取前需 start-1；
- 返回行与 gene_info ORM 列一致，供 genes/service.py 原样消费：
  {id, id_id, seqid, source, type, start, end, strand, phase, value, attributes}。
  id 为连续行号（tabix 行本身无 DB 主键，按查询顺序编号，调用方仅做
  显示/筛选，不作跨请求主键）；
- 基因组文件/索引缺失时返回 []，不抛异常（降级兼容既有行为）。

#attachment:SKILL.md #attachment:ANNOTATION_INDEX_HANDOFF.md
"""
from __future__ import annotations

import gzip
import logging
import os
from functools import lru_cache

import pysam
from django.conf import settings

from CottonOGD.common.errors import InvalidValueError
from CottonOGD.common.paths import safe_join, validate_relative_path

logger = logging.getLogger(__name__)

# GFF 9 列：seqid, source, type, start, end, score, strand, phase, attributes
_GFF_COLUMNS = ('seqid', 'source', 'type', 'start', 'end', 'score',
                'strand', 'phase', 'attributes')

# GFF 文件相对 BASE_DIR/data 的相对路径
_GFF_REL_PATH = 'Genome/gff/{genome}.gff.gz'

# 进程内缓存：genome -> {geneid: (seqid, start, end, strand)}（仅 gene 行）
_GENE_INDEX_CACHE: dict[str, dict[str, tuple]] = {}


def _gff_path(genome: str) -> str:
    """校验 genome 名并返回 gff.gz 物理路径（拒绝穿越）。"""
    genome = str(genome or '').strip()
    if not genome:
        raise InvalidValueError('genome is required')
    rel = _GFF_REL_PATH.format(genome=genome)
    stored, _, err = validate_relative_path(rel)
    if err:
        raise InvalidValueError(f'invalid genome path: {rel} ({err})')
    return str(safe_join(str(settings.BASE_DIR), 'data', stored))


@lru_cache(maxsize=64)
def _open_tabix(genome: str):
    """打开并缓存 pysam.TabixFile；缺失/损坏返回 None。"""
    try:
        path = _gff_path(genome)
    except InvalidValueError:
        return None
    if not os.path.isfile(path) or not os.path.isfile(path + '.tbi'):
        logger.warning('gff 文件或 tabix 索引缺失: %s', path)
        return None
    try:
        return pysam.TabixFile(path)
    except Exception as exc:  # pysam 打开失败（索引不匹配等）
        logger.warning('打开 tabix 索引失败: %s -> %s', path, exc)
        return None


def _build_gene_index(genome: str) -> dict[str, tuple]:
    """扫描 gff.gz 一次，建立 geneid -> (seqid, start, end, strand) 索引。

    结果进程内缓存，同一基因组只扫一次。只收录 type == 'gene' 行；行号
    与 attributes 中的 ID= 字段匹配（兼容带/不带版本后缀的基因名）。
    """
    if genome in _GENE_INDEX_CACHE:
        return _GENE_INDEX_CACHE[genome]
    path = _gff_path(genome)
    index: dict[str, tuple] = {}
    try:
        with gzip.open(path, 'rt', encoding='utf-8', errors='replace') as fh:
            for line in fh:
                if line.startswith('#') or not line.strip():
                    continue
                fields = line.rstrip('\n').split('\t')
                if len(fields) < 9 or fields[2] != 'gene':
                    continue
                attrs = fields[8]
                gene_id = None
                for token in attrs.split(';'):
                    if token.startswith('ID='):
                        gene_id = token[3:].strip()
                        break
                if not gene_id:
                    continue
                try:
                    start = int(fields[3])
                    end = int(fields[4])
                except ValueError:
                    continue
                index[gene_id] = (fields[0], start, end, fields[6] or '.')
                # 兼容带版本后缀的基因名（GFF 内部不带，外部查询常带 .1）
                if '.' in gene_id:
                    index[gene_id.rsplit('.', 1)[0]] = (fields[0], start, end,
                                                        fields[6] or '.')
    except (OSError, gzip.BadGzipFile) as exc:
        logger.warning('扫描 gff 基因索引失败: %s -> %s', path, exc)
    _GENE_INDEX_CACHE[genome] = index
    return index


def fetch_genes_by_region(genome: str, seqid: str, start: int,
                          end: int) -> list[dict]:
    """按基因组区间取该范围内全部 GFF 行（0-based half-open 输入）。

    内部转为 1-based inclusive 再交给 pysam。缺失文件/索引或非法区间
    返回 []。
    """
    tbx = _open_tabix(genome)
    if tbx is None:
        return []
    start = max(1, int(start)) - 1  # 1-based inclusive -> 0-based half-open
    end = int(end)
    if end < start + 1:
        return []
    try:
        records = tbx.fetch(seqid, start, end)
    except (ValueError, KeyError):
        # seqid 不存在或区间不合法
        return []
    return [_row_to_dict(i, row) for i, row in enumerate(records)]


def fetch_genes_by_geneids(genome: str, geneids: list[str]) -> list[dict]:
    """按基因名列表取全部 GFF 行（每个基因的 gene span 及其全部子特征）。

    先从缓存的基因索引取各基因的 seqid/span，再用 tabix 随机区间取
    该 span 内全部行。未命中的基因名静默跳过。
    """
    if not geneids:
        return []
    index = _build_gene_index(genome)
    tbx = _open_tabix(genome)
    if tbx is None:
        return []
    rows: list[dict] = []
    counter = 0
    for gid in geneids:
        loc = index.get(gid)
        if loc is None:
            # 尝试带/不带版本后缀的另一形式
            alt = gid.rsplit('.', 1)[0] if '.' in gid else gid + '.1'
            loc = index.get(alt)
        if loc is None:
            continue
        seqid, start, end, _strand = loc
        try:
            records = tbx.fetch(seqid, max(1, start) - 1, end)
        except (ValueError, KeyError):
            continue
        for row in records:
            rows.append(_row_to_dict(counter, row))
            counter += 1
    return rows


def _db_id_targets(db_ids: list) -> dict:
    """db_id -> (geneid, genome_name)；GeneMaster 中不存在的 db_id 跳过。"""
    from CottonOGD.models import GeneMaster

    ids = []
    for item in db_ids or []:
        try:
            ids.append(int(item))
        except (TypeError, ValueError):
            continue
    if not ids:
        return {}
    rows = (GeneMaster.objects.filter(id__in=ids)
            .values_list('id', 'geneid', 'genome__name'))
    return {row[0]: (row[1] or '', row[2] or '') for row in rows}


def fetch_rows_by_db_ids(db_ids: list) -> list[dict]:
    """按 db_id 列表取 GFF 行（gene_info ORM 字段兼容）。

    先用 GeneMaster 把 db_id 映射到 (geneid, genome)，再由 tabix 随机
    区间检索该基因 span 内全部行（gene/mRNA/CDS/exon 等）；tabix 无索引
    或无匹配的 db_id 回退 MySQL gene_assembly。

    返回行统一带 ``id_id``（来源 db_id）与 ``genome``（基因组名），
    与 genes/service.py 的消费方式一致。
    """
    targets = _db_id_targets(db_ids)
    if not targets:
        return []

    by_genome: dict[str, dict[str, int]] = {}
    for db_id, (geneid, genome) in targets.items():
        if geneid and genome:
            by_genome.setdefault(genome, {})[geneid] = db_id

    rows: list[dict] = []
    counter = 0
    resolved: set[int] = set()
    for genome, gene_map in by_genome.items():
        for geneid, db_id in gene_map.items():
            gene_rows = fetch_genes_by_geneids(genome, [geneid])
            if not gene_rows:
                continue
            resolved.add(db_id)
            for row in gene_rows:
                row['id'] = counter
                row['id_id'] = db_id
                row['genome'] = genome
                rows.append(row)
                counter += 1

    missing = [db_id for db_id in targets if db_id not in resolved]
    if missing:
        rows.extend(_orm_rows_by_db_ids(missing))
    return rows


def _orm_rows_by_db_ids(db_ids: list) -> list[dict]:
    """MySQL gene_assembly 回退：按 id_id 批量取行并映射 genome 名。"""
    from CottonOGD.models import gene_info

    orm_rows = list(gene_info.objects.filter(id_id__in=db_ids).values(
        'id', 'id_id', 'seqid', 'source', 'type', 'start', 'end', 'strand',
        'phase', 'value', 'attributes', 'genome'))
    if not orm_rows:
        return []
    from CottonOGD.models import Species_info

    genome_ids = {row['genome'] for row in orm_rows if row.get('genome')}
    name_map = dict(Species_info.objects.filter(id__in=genome_ids)
                    .values_list('id', 'name'))
    for row in orm_rows:
        row['genome'] = name_map.get(row.get('genome'), '')
        row['geneid'] = _geneid_from_attrs(row.get('attributes') or '')
    return orm_rows


def fetch_gene_coords(genome: str, target: str):
    """geneid + genome -> (seqid, start, end, strand)；找不到返回 None。

    走进程内缓存的基因索引（只扫一次 gff.gz）；兼容带/不带版本后缀。
    """
    target = str(target or '').strip()
    if not target:
        return None
    index = _build_gene_index(genome)
    loc = index.get(target)
    if loc is None:
        cleaned = target.rsplit('.', 1)[0] if '.' in target else target
        loc = index.get(cleaned)
    return loc


def fetch_genes_in_region(genome: str, seqid: str, start: int,
                          end: int) -> list[dict]:
    """区间内 type == 'gene' 的 GFF 行（输入 1-based inclusive）。"""
    rows = fetch_genes_by_region(genome, seqid, start, end)
    return [row for row in rows if row.get('type') == 'gene']


def _geneid_from_attrs(attrs: str) -> str | None:
    """从 GFF attributes 里提取基因名（ID= 或 Parent= 的第一段，去版本后缀）。"""
    if not attrs:
        return None
    for token in attrs.split(';'):
        key, _, value = token.partition('=')
        if key.strip() in ('ID', 'Parent') and value.strip():
            # 子特征 Parent=Ghir_A01G000070.1；取主基因名（去 .1 版本后缀）
            return value.strip().rsplit('.', 1)[0]
    return None


def _row_to_dict(index: int, fields: list[str] | str) -> dict:
    """把 pysam 拆分后的 GFF 行转为与 gene_info ORM 一致的 dict。

    pysam 的 TabixLine 是 str 子类，这里统一按 '\t' 拆分后再映射列；
    额外带出 `geneid`（供调用方把 tabix 行映射回 genemaster.id / db_id）；
    tabix 行本身无 DB 主键，id_id 留空，由调用方填充。
    """
    if isinstance(fields, str):
        fields = fields.split('\t')
    while len(fields) < 9:
        fields.append('')
    row = dict(zip(_GFF_COLUMNS, fields))
    return {
        'id': index,
        'id_id': None,  # tabix 行无 DB 主键，调用方用 id_id 做关联时留空
        'geneid': _geneid_from_attrs(row['attributes']),
        'seqid': row['seqid'],
        'source': row['source'],
        'type': row['type'],
        'start': int(row['start']) if row['start'].isdigit() else 0,
        'end': int(row['end']) if row['end'].isdigit() else 0,
        'strand': row['strand'] or '.',
        'phase': row['phase'] or '',
        'value': row['score'] or '',
        'attributes': row['attributes'] or '',
    }
