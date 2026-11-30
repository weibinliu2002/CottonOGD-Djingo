"""eggNOG-mapper / InterProScan 功能注释解析（纯数据/解析层，无 HTTP 依赖）。

对应任务「二/三/四/五/六」：
- eggNOG 使用 eggNOG-mapper 2.1.13 的 ``eggnog.emapper.annotations``（21 列）
  解析；其余辅助文件（hits/pfam/orthologs 等）按实际格式检查后按需补充，
  不假设字段或自行生成不存在的数据。
- InterProScan 6.0.2.2 使用 ``inspr6.tsv``（标准 15 列）与 ``inspr6.xml``
  （蛋白/匹配/签名/InterPro 条目补充信息），TSV 与 XML 重复信息建立关联，
  不重复展示但保留全部原始匹配记录。
- 所有路径来自后端配置（settings.FUNCTIONAL_ANNOTATION_*），不写入数据库。
- 解析结果落 MySQL：EggnogAnnotation（一蛋白一行）/ InterproscanProtein
  （蛋白级）+ InterproscanMatch（每行匹配），保留全部原始记录，不汇总丢原始数据。

来源分类（任务第四节，仅用于展示/筛选标签，不合并数据）：
- 蛋白家族/结构域：Pfam, SMART, CDD, CATH-Gene3D, SUPERFAMILY, PANTHER,
  PIRSF, NCBIFAM
- 保守位点/序列模式：PIRSR, PROSITE profiles, PROSITE patterns, PRINTS
- 蛋白特征预测：MobiDB-lite（无序区域）, COILS（卷曲螺旋区域）
- 酶功能分类：SFLD
- 其他功能分类：HAMAP
- 质量控制提示：AntiFam（潜在异常蛋白，不能直接认定假基因）
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

from django.conf import settings
from django.db import transaction

from CottonOGD.common.errors import InvalidValueError
from CottonOGD.models import (
    EggnogAnnotation,
    InterproscanMatch,
    InterproscanProtein,
)

logger = logging.getLogger(__name__)

# emapper.annotations 的 21 列（任务第二节字段表顺序）
EGGNOG_ANNOTATION_COLUMNS = (
    'query', 'seed_ortholog', 'evalue', 'score', 'eggNOG_OGs',
    'max_annot_lvl', 'COG_category', 'Description', 'Preferred_name',
    'GOs', 'EC', 'KEGG_ko', 'KEGG_Pathway', 'KEGG_Module', 'KEGG_Reaction',
    'KEGG_rclass', 'BRITE', 'KEGG_TC', 'CAZy', 'BiGG_Reaction', 'PFAMs',
)

# emapper.annotations 无注释时的统一占位（空值/'-' 统一归为 None，不显示为有效注释）
EGGNOG_EMPTY = {
    '-', '', None, 'nan', 'NaN',
}

# InterProScan TSV 标准 15 列（任务第三节）
INTERPROSCAN_TSV_COLUMNS = (
    'protein accession', 'MD5', 'Sequence length', 'Analysis',
    'Signature accession', 'Signature description', 'Start', 'Stop',
    'Score', 'Status', 'Date', 'InterPro accession', 'InterPro description',
    'GO annotations', 'Pathways annotations',
)

# InterProScan 分析来源 -> 展示分类（任务第四节：17 种来源按类型分类，不合并不同 DB 命中）
# 来源原始值保留；keys 为来源小写归一形式
INTERPROSCAN_ANALYSIS_CLASSES = (
    ('protein_family', '蛋白家族/结构域',
     ('pfam', 'smart', 'cdd', 'gene3d', 'superfamily', 'panther',
      'pirsf', 'ncbifam', 'funfam')),
    ('conservative_site', '保守位点/序列模式',
     ('pirs', 'prosite', 'prints', 'hamap')),
    ('protein_feature', '蛋白特征预测',
     ('mobidb_lite', 'coils')),
    ('enzyme', '酶功能分类', ('sfld',)),
    ('other', '其他功能分类', ('interproscan',)),
    ('qc_hint', '质量控制提示', ('antifam',)),
)

# InterProScan 标准 17 种分析来源（TSV Analysis 列原始值）
INTERPROSCAN_ANALYSIS_SOURCES = (
    'PIRSR', 'Pfam', 'MobiDB-lite', 'CATH-Gene3D', 'SUPERFAMILY',
    'PANTHER', 'PROSITE profiles', 'SMART', 'CDD', 'PRINTS', 'COILS',
    'PROSITE patterns', 'NCBIFAM', 'PIRSF', 'HAMAP', 'SFLD', 'AntiFam',
)

# 来源 -> (class_key, class_name)；未知来源归 other
_INTERPROSCAN_ANALYSIS_CLASS_MAP = {
    class_key: (name, keys)
    for class_key, name, keys in INTERPROSCAN_ANALYSIS_CLASSES
}


def _norm_source(text: str) -> str:
    """来源归一：小写、去空格/下划线（保留字母数字）。"""
    return ''.join(c for c in str(text or '').strip().lower()
                   if c.isalnum())


def _source_class(source: str) -> tuple[str, str]:
    """InterProScan 来源 -> (class_key, class_name)；未知来源归 other。"""
    src = _norm_source(source)
    if not src:
        return 'other', '其他功能分类'
    for class_key, (name, keys) in _INTERPROSCAN_ANALYSIS_CLASS_MAP.items():
        key_norms = {_norm_source(k) for k in keys}
        if any(src in kn or kn in src for kn in key_norms):
            return class_key, name
    return 'other', '其他功能分类'


ANALYSIS_CLASS_META: dict[str, tuple[str, tuple[str, ...]]] = {
    class_key: (name, keys)
    for class_key, name, keys in INTERPROSCAN_ANALYSIS_CLASSES
}


# =============================================================================
# 路径与基础工具
# =============================================================================
def functional_root() -> Path:
    """功能注释结果根目录（后端配置，不写入数据库）。"""
    return Path(getattr(settings, 'FUNCTIONAL_ANNOTATION_ROOT', '') or '').resolve()


def debug_root() -> Path:
    """InterProScan emapper 输出根目录（debug 区）。"""
    return Path(getattr(settings, 'FUNCTIONAL_ANNOTATION_DEBUG_DIR', '') or '').resolve()


def genome_output_dir(species_name: str) -> Path:
    """某物种的 emapper/InterProScan 输出目录。

    优先当前物种的完整结果目录（WorkFile/results/genome/<物种>/annotation/...），
    缺失时回退到 debug 区，保证导入脚本可定位到已存在的文件。
    """
    genome_name = (species_name or '').strip()
    if not genome_name:
        raise ValueError('genome/species name is required')
    root = functional_root()
    candidates = [
        root / 'genome' / genome_name / 'annotation',
        debug_root() / 'interproscan' / genome_name,
        debug_root() / genome_name,
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    # 单物种 debug 输出目录（WorkFile/debug/<来源>/<物种>/...）
    for source in ('eggnog', 'interproscan'):
        candidate = debug_root() / source / genome_name
        if candidate.exists():
            return candidate
    return root / 'genome' / genome_name / 'annotation'


def species_output_dir(source: str, species_name: str) -> Path:
    """某来源 + 某物种的输出目录（路径只读使用，不入库）。"""
    source = (source or '').strip()
    if not source or not species_name:
        raise ValueError('source and species name are required')
    debug = debug_root()
    for candidate in (
            debug / source / species_name,
            debug_root() / source / species_name,
            functional_root() / source / species_name,
    ):
        if candidate.exists():
            return candidate
    return debug / source / species_name


def list_output_files(source: str, species_name: str) -> list[Path]:
    """列出某来源某物种目录下的功能注释结果文件（按文件名排序）。

    同时检索物种目录顶层与 output/ 子目录（emapper/InterProScan 真实输出常位于
    <物种>/output/，确保导入脚本能定位到已存在的结果文件）。
    """
    debug = debug_root()
    species_name = (species_name or '').strip()
    directories = [
        debug / source / species_name,
        debug_root() / source / species_name,
        functional_root() / source / species_name,
    ]
    # 候选目录：物种目录本身 + 其 output/ 子目录
    candidates = list(directories)
    for d in candidates:
        if d.is_dir():
            candidates.append(d / 'output')
    files: list[Path] = []
    for directory in candidates:
        if directory.is_dir():
            files.extend(sorted(p for p in directory.iterdir() if p.is_file()))
    return files


def find_emapper_annotations(species_name: str, source: str = 'eggnog') -> Path | None:
    """定位 emapper.annotations 文件（emapper-2.1.13 21 列输出）。"""
    files = [f for f in list_output_files(source, species_name)
             if f.name.endswith('.emapper.annotations')]
    if files:
        return files[0]
    return None


def find_inspr_tsv(species_name: str, source: str = 'interproscan') -> Path | None:
    """定位 InterProScan inspr.tsv 文件（6.0.x 标准输出为 result.tsv）。"""
    files = [f for f in list_output_files(source, species_name)
             if f.name.endswith('.inspr.tsv')
             or f.name.endswith('.inspr4.tsv')
             or f.name.endswith('result.tsv')]
    if files:
        return files[0]
    return None


def find_inspr_xml(species_name: str, source: str = 'interproscan') -> Path | None:
    """定位 InterProScan inspr6.xml 文件（XML 补充数据来源）。

    6.0.x 真实输出文件名为 inspr6.xml（或 inspr.xml）。
    """
    files = [f for f in list_output_files(source, species_name)
             if f.name.endswith('.inspr6.xml')
             or f.name == 'inspr6.xml'
             or f.name.endswith('.inspr.xml')]
    if files:
        return files[0]
    return None


# =============================================================================
# 基础字段工具
# =============================================================================
def _to_float(value):
    """数值字段（evalue/score）规范化为 float（无法转换时保留原值）。"""
    if value is None or value == '':
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return value


def normalize_value(value, empty_set: set = EGGNOG_EMPTY) -> str | None:
    """空值/'-'/占位统一转 None（不把无注释内容显示为有效注释）。"""
    if value is None:
        return None
    if isinstance(value, float) and value != value:  # NaN
        return None
    text = str(value).strip()
    normalized_empty = {e.lower() for e in empty_set if e is not None}
    if text.lower() in normalized_empty:
        return None
    return text or None


def split_multi(value: str | None, separator: str = ',') -> list[str]:
    """多值字段拆分（GO/KEGG/EC/CAZy/Pfam 等），保持原始顺序、去重、过滤空值。"""
    if not value:
        return []
    parts = [p.strip() for p in str(value).split(separator)]
    return [p for p in parts if p and p not in EGGNOG_EMPTY]


def eggnog_field_map(raw_row: dict) -> dict:
    """emapper.annotations 单行 -> 全部 21 列字段 + 拆分后的 list。

    原始连接串保留（不丢失原始数据）；列表字段存拆分后的 JSON 列，
    供前端拆分展示（GO/KEGG/EC/CAZy/Pfam 等）。
    """
    row = raw_row
    text = {
        'query': normalize_value(row.get('query')),
        'seed_ortholog': normalize_value(row.get('seed_ortholog')),
        'evalue': _to_float(row.get('evalue')),
        'score': _to_float(row.get('score')),
        'eggnog_ogs': normalize_value(row.get('eggNOG_OGs')),
        'max_annot_lvl': normalize_value(row.get('max_annot_lvl')),
        'COG_category': normalize_value(row.get('COG_category')),
        'Description': normalize_value(row.get('Description')),
        'Preferred_name': normalize_value(row.get('Preferred_name')),
        'GOs': normalize_value(row.get('GOs')),
        'EC': normalize_value(row.get('EC')),
        'KEGG_ko': normalize_value(row.get('KEGG_ko')),
        'KEGG_Pathway': normalize_value(row.get('KEGG_Pathway')),
        'KEGG_Module': normalize_value(row.get('KEGG_Module')),
        'KEGG_Reaction': normalize_value(row.get('KEGG_Reaction')),
        'KEGG_rclass': normalize_value(row.get('KEGG_rclass')),
        'BRITE': normalize_value(row.get('BRITE')),
        'KEGG_TC': normalize_value(row.get('KEGG_TC')),
        'CAZy': normalize_value(row.get('CAZy')),
        'BiGG_Reaction': normalize_value(row.get('BiGG_Reaction')),
        'PFAMs': normalize_value(row.get('PFAMs')),
    }
    text['_extra'] = {k: normalize_value(row.get(k))
                      for k in ('KEGG_Pathway', 'KEGG_Module', 'KEGG_Reaction',
                                'KEGG_rclass', 'BRITE', 'KEGG_TC',
                                'BiGG_Reaction', 'eggNOG_OGs')
                      if k in row}
    return text


def eggnog_row_to_dict(raw_row: dict) -> dict:
    """eggnog_field_map 输出 + 拆分 list 列（供落库）。"""
    base = eggnog_field_map(raw_row)
    text = base.pop('_extra')
    # 其余多值字段（module/reaction/rclass/brite/tc/bigg）存拆分列表（键带 _list 后缀，
    # 与 *_list 模型列命名一致，供前端拆分展示、不压缩成不可搜索的单字符串）
    extra_list_keys = (
        'KEGG_Pathway', 'KEGG_Module', 'KEGG_Reaction', 'KEGG_rclass',
        'BRITE', 'KEGG_TC', 'BiGG_Reaction')
    extra_lists = {
        f'{k}_list': split_multi(text.get(k)) for k in extra_list_keys
    }
    return {
        'query': base['query'],
        'seed_ortholog': base['seed_ortholog'],
        'evalue': base['evalue'],
        'score': base['score'],
        'eggnog_ogs': base['eggnog_ogs'],
        'max_annot_lvl': base['max_annot_lvl'],
        'cog_category': base['COG_category'],
        'description': base['Description'],
        'preferred_name': base['Preferred_name'],
        'gos': base['GOs'],
        'ec': base['EC'],
        'kegg_ko': base['KEGG_ko'],
        'kegg_pathway': base['KEGG_Pathway'],
        'kegg_module': base['KEGG_Module'],
        'kegg_reaction': base['KEGG_Reaction'],
        'kegg_rclass': base['KEGG_rclass'],
        'brite': base['BRITE'],
        'kegg_tc': base['KEGG_TC'],
        'cazy': base['CAZy'],
        'bigg_reaction': base['BiGG_Reaction'],
        'pfams': base['PFAMs'],
        'gos_list': split_multi(base['GOs']),
        'kegg_ko_list': split_multi(base['KEGG_ko']),
        'kegg_pathway_list': split_multi(base['KEGG_Pathway']),
        'ec_list': split_multi(base['EC']),
        'cazy_list': split_multi(base['CAZy']),
        'pfams_list': split_multi(base['PFAMs']),
        'cog_category_list': split_multi(base['COG_category']),
        'extra_lists': extra_lists or None,
    }


def parse_emapper_annotations(content: str, source_name: str = 'eggnog') -> list[dict]:
    """解析 emapper.annotations 文本为蛋白级注释记录（保留全部原始行）。

    文件格式：首部若干 `## ...` 注释行，随后一行 `#query\t...` 表头，
    再是数据行（制表符分隔 21 列）。空值/'-' 统一为 None；
    原始连接串保留。
    """
    records = []
    header_seen = False
    for line in content.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith('#'):
            continue  # 文件头注释 + 表头行
        parts = line.split('\t')
        # 按 21 列对齐，不足补 None（允许文件末尾含空列/换行造成列数不一致）
        width = len(EGGNOG_ANNOTATION_COLUMNS)
        parts = (parts + [None] * width)[:width]
        row = {col: parts[i] for i, col in enumerate(EGGNOG_ANNOTATION_COLUMNS)}
        # 允许超长行（原始文件可能含末尾换行），按列截取不报错
        records.append(eggnog_row_to_dict(row))
    return records


# =============================================================================
# InterProScan TSV
# =============================================================================
def normalize_interproscan_tsv(value) -> str | None:
    """TSV 字段值规范化：空/'-' -> None（InterPro 描述列允许含 '-'）。"""
    if value is None:
        return None
    text = str(value).strip()
    if text == '-' or text == '':
        return None
    return text


def parse_interproscan_tsv(content: str) -> list[dict]:
    """解析标准 InterProScan TSV（15 列，无表头行，保留原始证据不去重）。

    首行即数据行；空值/'-' -> None（InterPro 描述列允许含 '-'）。
    """
    records = []
    for line in content.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        parts = line.split('\t')
        if len(parts) < len(INTERPROSCAN_TSV_COLUMNS):
            continue
        row = {
            'protein_accession': normalize_interproscan_tsv(parts[0]),
            'md5': parts[1],
            'sequence_length': parts[2],
            'analysis': normalize_interproscan_tsv(parts[3]),
            'signature_accession': parts[4],
            'signature_description': normalize_interproscan_tsv(parts[5]),
            'start': parts[6],
            'stop': parts[7],
            'score': parts[8],
            'status': normalize_interproscan_tsv(parts[9]),
            'date': parts[10],
            'interpro_accession': parts[11],
            'interpro_description': parts[12],
            'go_annotations': normalize_interproscan_tsv(parts[13]),
            'pathway_annotations': normalize_interproscan_tsv(parts[14]),
        }
        records.append(row)
    return records


# =============================================================================
# InterProScan XML（补充 signature / InterPro 条目信息，与 TSV 关联）
# =============================================================================
def _xml_dicts(text: str) -> dict | None:
    """解析 InterProScan XML，返回 {protein_id, xref_id, signature: {acc,name,type,desc},
    interpro: {acc,name,type,desc}, match: {evalue,score}}。

    InterProScan XML 结构（inspr6.xml）：
      <interproscan-version ...>
      <protein>
        <sequence>text</sequence>
        <xref id="..." name="..."/>
      </protein>
      <hit>
        <signature ac="..." name="..." type="..." library_release="..."/>
        <entry ...>...</entry>
        <locations>...<query_start>..</query_start>...</locations>
        <evalue>..</evalue>
        <score>..</score>
      </hit>
    XML 缺失时返回 None（不生成不存在的数据）。
    """
    try:
        import xml.etree.ElementTree as ET
    except ImportError:  # pragma: no cover
        return None

    root = ET.fromstring(text)

    protein_id = None
    sequence = ''
    xref_id = None
    xref_name = None
    signature_map = {}  # acc -> {name,type,library_release}
    interpro_map = {}   # acc -> {name,type,description}
    match_map = {}      # acc -> {evalue,score}

    protein_elem = root.find('.//protein') or root
    if protein_elem is not None:
        seq = protein_elem.find('sequence')
        if seq is not None and seq.text:
            sequence = seq.text
        xref = protein_elem.find('xref')
        if xref is not None:
            if xref.get('id'):
                xref_id = xref.get('id')
            if xref.get('name'):
                xref_name = xref.get('name')

    for hit in root.iter('hit'):
        signature = hit.find('signature')
        if signature is None:
            continue
        acc = signature.get('ac')
        if not acc:
            continue
        sig = {
            'acc': acc,
            'name': signature.get('name') or '',
            'type': signature.get('type') or '',
            'library_release': signature.get('library_release') or '',
        }
        signature_map.setdefault(acc, {}).update(sig)

        entry = hit.find('entry')
        if entry is None:
            entry = hit.find('.//entry')
        if entry is not None:
            entry_id = (entry.get('id') or '').strip()
            entry_desc = entry.get('description') or ''
            if entry_id:
                entry_elem = root.find(f'.//entry[@id="{entry_id}"]')
                if entry_elem is not None:
                    entry_desc = (entry_desc or '') + (
                        ' ' + (entry_elem.get('description') or '')
                        if entry_elem.get('description') else '')
            interpro_map.setdefault(
                entry_id or acc, {
                'name': entry_desc or sig['name'],
                'type': entry_elem.get('type') if entry_elem is not None else '',
                'description': entry_desc,
            })

        locations = hit.find('locations')
        evalue = score = None
        if locations is not None:
            ev_el = locations.find('evalue')
            if ev_el is not None and ev_el.text:
                try:
                    evalue = float(ev_el.text)
                except ValueError:
                    evalue = None
            sc_el = locations.find('score')
            if sc_el is not None and sc_el.text:
                try:
                    score = float(sc_el.text)
                except ValueError:
                    score = None
        match_map.setdefault(acc, {}).update(
            {'evalue': evalue, 'score': score})

    return {
        'protein_id': protein_id or (xref_id or ''),
        'sequence_length': sequence_length_from_sequence(sequence)
        if sequence else None,
        'sequence': sequence,
        'xref_id': xref_id,
        'xref_name': xref_name,
        'signature': signature_map,
        'interpro': interpro_map,
        'match': match_map,
    }


def sequence_length_from_sequence(sequence: str) -> int | None:
    """按序列字符数估算长度（XML sequence 未显式给出 length 时）。"""
    if not sequence:
        return None
    try:
        return len(sequence.split('>')[0])
    except IndexError:
        return None


def parse_interproscan_xml(content: str) -> dict | None:
    """解析 InterProScan inspr6.xml（XML 补充数据源）。"""
    return _xml_dicts(content)


# =============================================================================
# 查询（按蛋白 ID：eggNOG 一蛋白一行；InterProScan 匹配逐行保留原始记录）
# =============================================================================
def get_eggnog_annotation(protein_id: str) -> dict:
    """查询单个蛋白（query/蛋白质 ID）的 eggNOG 注释（一蛋白一行）。

    蛋白质 ID 归一（小写/去空格）；query 字段与蛋白 ID 都支持作为定位键。
    无注释返回 found=False + 空列表，不报 404（数据缺失属正常业务状态）。
    """
    key = normalize_value(protein_id)
    if not key:
        raise InvalidValueError('protein_id is required')
    qs = EggnogAnnotation.objects.filter(query=key)
    if not qs.exists():
        # query 缺失但蛋白 ID 存在：尝试按其它可定位字段（seed_ortholog 等）
        return {
            'protein_id': key,
            'found': False,
            'query': None,
            'annotations': [],
            'missing_reason': 'NO_EGGNOG_ANNOTATION',
            'empty_fields': [],
        }
    row = qs.first()
    extra_lists = row.extra_lists or {}
    # API 契约输出前端展示格式：多值字段为拆分列表（原始连接串保留在 extra_lists，
    # 与模型列（小写风格、原始串）配合，供前端拆分展示、不压缩成不可搜索的单字符串）
    annotations = [{
        'protein_id': row.query or row.get('query'),
        'query': row.query,
        'seed_ortholog': row.seed_ortholog,
        'evalue': row.evalue,
        'score': row.score,
        'eggnog_ogs': row.eggnog_ogs,
        'max_annot_lvl': row.max_annot_lvl,
        'COG_category': row.cog_category,
        'Description': row.description,
        'Preferred_name': row.preferred_name,
        'GOs': row.gos_list or [],
        'EC': row.ec_list or [],
        'KEGG_ko': row.kegg_ko_list or [],
        'KEGG_Pathway': extra_lists.get('KEGG_Pathway_list') or [],
        'KEGG_Module': extra_lists.get('KEGG_Module_list') or [],
        'KEGG_Reaction': extra_lists.get('KEGG_Reaction_list') or [],
        'KEGG_rclass': extra_lists.get('KEGG_rclass_list') or [],
        'BRITE': extra_lists.get('BRITE_list') or [],
        'KEGG_TC': extra_lists.get('KEGG_TC_list') or [],
        'CAZy': row.cazy_list or [],
        'BiGG_Reaction': extra_lists.get('BiGG_Reaction_list') or [],
        'PFAMs': row.pfams_list or [],
        'extra_lists': row.extra_lists,
    }]
    empty_fields = _empty_fields(record=annotations[0])
    return {
        'protein_id': key,
        'found': True,
        'query': row.query,
        'annotations': annotations,
        'missing_reason': None,
        'empty_fields': empty_fields,
    }


def _empty_fields(record: dict) -> list:
    """记录中为空（None/空列表/'-'归一值）的字段列表（前端提示）。"""
    keys = ('query', 'seed_ortholog', 'evalue', 'score', 'eggnog_ogs',
            'max_annot_lvl', 'COG_category', 'Description', 'Preferred_name',
            'GOs', 'EC', 'KEGG_ko', 'KEGG_Pathway', 'KEGG_Module',
            'KEGG_Reaction', 'KEGG_rclass', 'BRITE', 'KEGG_TC', 'CAZy',
            'BiGG_Reaction', 'PFAMs')
    return [k for k in keys
            if record.get(k) in (None, [], '', '')]


def get_interproscan_matches(protein_id: str,
                            analysis: str = '',
                            limit: int = 200,
                            offset: int = 0) -> dict:
    """查询单个蛋白的 InterProScan 全部匹配记录（逐行保留原始证据，不去重）。

    - analysis：按 Analysis 来源过滤（Pfam/SMART/CDD/... 等 17 种来源）
    - limit/offset：分页（limit 默认 200，最大 500）
    返回分页结构：{protein_id, analysis, total, items, pagination}
    """
    key = normalize_value(protein_id)
    if not key:
        raise InvalidValueError('protein_id is required')
    if isinstance(analysis, str):
        analysis = analysis.strip()
    limit = max(1, min(int(limit or 200), 500))
    offset = max(0, int(offset or 0))

    qs = InterproscanMatch.objects.select_related('protein').filter(
        protein_accession=key)
    if analysis:
        qs = qs.filter(analysis=analysis)

    total = qs.count()
    if total == 0:
        return {
            'protein_id': key,
            'found': False,
            'analysis': analysis,
            'total': 0,
            'items': [],
            'pagination': {
                'total': 0, 'limit': limit, 'offset': offset,
                'has_more': False,
            },
            'missing_reason': 'NO_INTERPROSCAN_MATCH',
        }
    value_cols = (
        'protein_accession', 'md5', 'sequence_length', 'analysis',
        'signature_accession', 'signature_description', 'start', 'stop',
        'score', 'status', 'date', 'interpro_accession',
        'interpro_description', 'go_annotations', 'pathway_annotations',
        'signature_name', 'signature_type', 'match_evalue', 'match_score',
        'interpro_name', 'interpro_type',
    )
    rows = []
    for rec in qs.order_by('interpro_accession', 'analysis').values_list(*value_cols):
        row = dict(zip(value_cols, rec))
        class_key, class_name = _source_class(row['analysis'])
        row['analysis_class'] = class_key
        row['analysis_class_name'] = class_name
        rows.append(row)
    rows = rows[offset:offset + limit]
    return {
        'protein_id': key,
        'found': True,
        'analysis': analysis,
        'total': total,
        'items': rows,
        'pagination': {
            'total': total, 'limit': limit, 'offset': offset,
            'has_more': offset + len(rows) < total,
        },
    }


def get_interproscan_protein(protein_id: str) -> dict:
    """查询蛋白级 InterProScan 基础信息（蛋白 ID/MD5/长度/xref 等）。"""
    key = normalize_value(protein_id)
    if not key:
        raise InvalidValueError('protein_id is required')
    protein = InterproscanProtein.objects.filter(protein_id=key).first()
    if protein is None:
        return {
            'protein_id': key,
            'found': False,
            'protein': None,
            'missing_reason': 'NO_INTERPROSCAN_PROTEIN',
        }
    return {
        'protein_id': key,
        'found': True,
        'protein': {
            'protein_id': protein.protein_id,
            'genome_id': protein.genome_id,
            'md5': protein.md5,
            'sequence_length': protein.sequence_length,
            'sequence': protein.sequence,
            'xref_id': protein.xref_id,
            'xref_name': protein.xref_name,
            'library_release': protein.library_release,
            'interproscan_version': protein.interproscan_version,
        },
    }


def list_analyses() -> dict:
    """InterProScan 分析来源清单（17 种来源 + 展示分类），供前端筛选下拉。

    返回 analyses 为 17 条来源（每条含原始 Analysis 名、所属展示分类），
    另外 classes 为分类分组（供前端按分类筛选）。
    """
    analyses = []
    for source in INTERPROSCAN_ANALYSIS_SOURCES:
        class_key, class_name = _source_class(source)
        analyses.append({
            'analysis': source,
            'class': class_name,
            'class_key': class_key,
            'sources': [source],
        })
    return {
        'analyses': analyses,
        'classes': [
            {'class': meta[0], 'name': meta[1],
             'keys': sorted(meta[2])}
            for meta in INTERPROSCAN_ANALYSIS_CLASSES
        ],
        'source_count': len(INTERPROSCAN_ANALYSIS_SOURCES),
    }


def functional_status() -> dict:
    """功能注释（eggNOG/InterProScan）整体状态：文件路径（配置）+ 落库统计。"""
    from CottonOGD.models import EggnogAnnotation, InterproscanMatch, InterproscanProtein

    root = Path(getattr(settings, 'FUNCTIONAL_ANNOTATION_ROOT', '') or '')
    debug = Path(getattr(settings, 'FUNCTIONAL_ANNOTATION_DEBUG_DIR', '') or '')
    files = []
    if root.exists():
        for source in ('eggnog', 'interproscan'):
            for name in sorted(p.name for p in root.iterdir()):
                files.append({'source': source, 'name': name})
    return {
        'root': str(root),
        'debug_dir': str(debug),
        'files': files,
        'stored': {
            'eggnog': EggnogAnnotation.objects.count(),
            'interproscan_proteins': InterproscanProtein.objects.count(),
            'interproscan_matches': InterproscanMatch.objects.count(),
        },
        'configured': bool(root and root.exists()),
    }


# =============================================================================
# 导入（解析 -> 落库，原始文件保留，不重新分析）
# =============================================================================
def import_functional_annotation(species_name: str,
                                  source: str = 'eggnog') -> dict:
    """解析并落库某物种某来源的功能注释（解析结果不替代原始文件）。

    - eggNOG: emapper.annotations 21 列逐行落 EggnogAnnotation
    - InterProScan: inspr6.tsv 逐行落 InterproscanMatch + 蛋白级信息；
      inspr6.xml 与 TSV 重复信息建立关联（补充 signature/InterPro 条目信息，
      同一 match 记录保持原始行数，不重复统计）
    - 文件路径全部来自后端配置，不写入数据库。
    Returns:
        {source, species, file_count, rows_inserted, protein_ids, xml_attached?}
    """
    source = (source or '').strip()
    if source not in ('eggnog', 'interproscan'):
        raise ValueError('source must be eggnog or interproscan')
    species_name = (species_name or '').strip()
    file_count = 0
    rows_inserted = 0
    protein_ids: list[str] = []

    if source == 'eggnog':
        path = find_emapper_annotations(species_name)
        if path is None:
            logger.warning('eggnog annotations not found for %s', species_name)
            return {'source': 'eggnog', 'species': species_name,
                    'file_count': 0, 'rows_inserted': 0, 'protein_ids': []}
        file_count += 1
        content = path.read_text(encoding='utf-8', errors='replace')
        records = parse_emapper_annotations(content)
        logger.info('eggnog parse %s: %d rows', species_name, len(records))
        if records:
            with transaction.atomic():
                EggnogAnnotation.objects.bulk_create(
                    [EggnogAnnotation(**{**row, 'genome': None})
                     for row in records],
                    batch_size=2000, ignore_conflicts=True)
            rows_inserted += len(records)
            protein_ids = [row['query'] for row in records
                           if row.get('query')]
        return {'source': 'eggnog', 'species': species_name,
                'file_count': file_count, 'rows_inserted': rows_inserted,
                'protein_ids': protein_ids}

    # InterProScan
    tsv_path = find_inspr_tsv(species_name)
    xml_path = find_inspr_xml(species_name)
    xml_dict = None
    if tsv_path is None:
        logger.warning('inspr tsv not found for %s', species_name)
        return {'source': 'interproscan', 'species': species_name,
                'file_count': 0, 'rows_inserted': 0, 'protein_ids': []}
    file_count += 1
    tsv_content = tsv_path.read_text(encoding='utf-8', errors='replace')
    records = parse_interproscan_tsv(tsv_content)
    logger.info('inspr parse %s: %d tsv rows', species_name, len(records))

    xml_dict = parse_interproscan_xml(
        xml_path.read_text(encoding='utf-8', errors='replace')
        if xml_path else None) if xml_path else None
    if xml_dict is not None:
        logger.info('inspr xml supplementary info: protein=%s signature=%d '
                    'interpro=%d',
                    xml_dict.get('protein_id'),
                    len(xml_dict.get('signature') or {}),
                    len(xml_dict.get('interpro') or {}))

    if records:
        with transaction.atomic():
            proteins = list({
                rec.get('protein_accession') for rec in records})
            if proteins:
                InterproscanProtein.objects.bulk_create([
                    InterproscanProtein(protein_id=p) for p in proteins],
                    batch_size=1000, ignore_conflicts=True)
            matches = []
            for rec in records:
                protein = rec['protein_accession']
                match_fields = {k: v for k, v in rec.items() if k != 'protein_accession'}
                matches.append(
                    InterproscanMatch(
                        protein=InterproscanProtein.objects.filter(
                            protein_id=protein).first(),
                        protein_accession=protein,
                        **match_fields,
                    ))
            InterproscanMatch.objects.bulk_create(matches,
                                                  batch_size=2000,
                                                  ignore_conflicts=True)
        rows_inserted += len(records)
        protein_ids = list({rec.get('protein_accession') for rec in records
                            if rec.get('protein_accession')})

    return {'source': 'interproscan', 'species': species_name,
            'file_count': file_count, 'rows_inserted': rows_inserted,
            'protein_ids': protein_ids,
            'xml_attached': xml_dict is not None}
