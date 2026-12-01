"""eggNOG-mapper / InterProScan 功能注释（纯数据/解析层，无 HTTP 依赖）。

统一存储架构（与 uniprot/interproscan/eggnog 统一注释导入一致，不另建表）：
- ``gene_annotation_v2``：gene_id（genemaster.id）+ annotation_entry_id + source_id
  + 证据字段（evalue/score/hit_rank/extra JSON）；InterProScan 的 Start/Stop
  坐标、分析库名等存入 ``extra``，eggNOG 的 21 列原始字段也存入 ``extra``。
- ``annotation_entry``：source + accession 唯一（eggNOG OG id / InterProScan 签名
  accession）。
- SQLite 注释字典（eggnog.sqlite / interproscan.sqlite）：按 accession 提供
  name/description/category/metadata 描述信息。

查询模式（用户从 gene_annotation_v2 获取 id/证据，从字典获取描述）：
- 按基因或蛋白定位 -> genemaster.id -> gene_annotation_v2 关联行 ->
  批量查 SQLite 字典补全描述。
- 兼容历史来源名：InterProScan 数据在 v2 中可能记为 ``interproscan`` 或
  ``domain``（早期统一导入），两者都映射到 interproscan 字典。

eggNOG/InterProScan 文件位置只在后端配置（settings.FUNCTIONAL_ANNOTATION_*），
不写入数据库、不修改分析产物、不重跑分析程序。
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

from django.conf import settings
from django.db import connection

from CottonOGD.common.errors import InvalidValueError
from CottonOGD.server.annotations import dictionary as _dictionary

logger = logging.getLogger(__name__)

# v2 中的来源名（eggNOG 固定 eggnog；InterProScan 早期统一导入记为 domain）
SOURCE_EGGNOG = 'eggnog'
INTERPROSCAN_SOURCE_NAMES = ('interproscan', 'domain')
# v2 来源名 -> SQLite 字典 source
_DICT_SOURCE = {
    'eggnog': 'eggnog',
    'interproscan': 'interproscan',
    'domain': 'interproscan',
}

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
# gene_annotation_v2 / annotation_entry / SQLite 字典 查询层
# =============================================================================
def _parse_extra(extra) -> dict:
    """v2.extra（JSON 字符串或 dict）-> dict。"""
    if not extra:
        return {}
    if isinstance(extra, dict):
        return extra
    try:
        data = json.loads(extra)
        return data if isinstance(data, dict) else {}
    except (TypeError, ValueError):
        return {}


def _protein_to_base(protein_id: str) -> str:
    """蛋白 ID 去最后一个 .数字 版本后缀（Ghir_A01G013020.1 -> Ghir_A01G013020）。"""
    text = str(protein_id or '').strip()
    if '.' in text:
        base, suffix = text.rsplit('.', 1)
        if suffix.isdigit():
            return base
    return text


def _resolve_gene(key) -> tuple[str | None, int | None]:
    """基因/蛋白/db_id 输入 -> (geneid, genemaster.id)。

    - 纯数字：按 genemaster.id 直取；
    - 蛋白 ID：去版本后缀后按 geneid 匹配；
    - 未匹配到基因时返回 (去版本后的 geneid, None)。
    """
    from CottonOGD.models import GeneMaster

    text = str(key or '').strip()
    if not text:
        return None, None
    if text.isdigit():
        row = (GeneMaster.objects.filter(id=int(text))
               .values('id', 'geneid').first())
        if row:
            return row['geneid'], row['id']
        return None, int(text)
    for candidate in (text, _protein_to_base(text)):
        row = (GeneMaster.objects.filter(geneid=candidate)
               .values('id', 'geneid').first())
        if row:
            return row['geneid'], row['id']
    return _protein_to_base(text), None


def _v2_rows(db_id, source_names):
    """查询某基因在指定来源下的 v2 关联行。

    返回 [(accession, evalue, score, hit_rank, extra, source_name), ...]
    """
    if db_id is None or not source_names:
        return []
    placeholders = ','.join(['%s'] * len(source_names))
    sql = (
        'SELECT ae.accession, ge.evalue, ge.score, ge.hit_rank, ge.extra, '
        's.name AS source_name '
        'FROM gene_annotation_v2 ge '
        'JOIN annotation_entry ae ON ae.id = ge.annotation_entry_id '
        'JOIN annotation_source s ON s.id = ae.source_id '
        f'WHERE ge.gene_id = %s AND s.name IN ({placeholders})'
    )
    with connection.cursor() as cursor:
        cursor.execute(sql, [db_id, *source_names])
        return cursor.fetchall()


def _dict_entries(dict_source: str, accessions) -> dict:
    """批量查 SQLite 字典补全描述；索引不可用时静默返回空（不影响主数据展示）。"""
    accessions = [a for a in dict.fromkeys(accessions) if a]
    if not accessions:
        return {}
    try:
        result = _dictionary.lookup_many(dict_source, accessions)
    except Exception:  # INDEX_NOT_READY / 索引缺失 / 参数错误等
        logger.warning('字典查询失败 source=%s，回退为无描述展示',
                       dict_source, exc_info=True)
        return {}
    return {e.get('accession'): e for e in (result.get('results') or [])}


def _empty_fields(record: dict) -> list:
    """记录中为空（None/空列表/空串）的字段列表（前端提示）。"""
    keys = ('query', 'seed_ortholog', 'evalue', 'score', 'eggnog_ogs',
            'max_annot_lvl', 'COG_category', 'Description', 'Preferred_name',
            'GOs', 'EC', 'KEGG_ko', 'KEGG_Pathway', 'KEGG_Module',
            'KEGG_Reaction', 'KEGG_rclass', 'BRITE', 'KEGG_TC', 'CAZy',
            'BiGG_Reaction', 'PFAMs')
    return [k for k in keys if record.get(k) in (None, [], '')]


def get_eggnog_annotation(protein_id: str) -> dict:
    """查询基因/蛋白的 eggNOG 注释（id 与证据来自 v2，描述来自 eggnog 字典）。

    - 输入可为蛋白 ID（去版本后缀定位基因）、基因 ID 或 db_id；
    - v2 中每条 eggNOG OG 关联一行（来源 eggnog），保留 evalue/score/extra；
    - OG 的描述（name/description）由 eggnog.sqlite 字典按 OG accession 提供。
    无注释返回 found=False（数据缺失属正常业务状态，不报错）。
    """
    key = normalize_value(protein_id)
    if not key:
        raise InvalidValueError('protein_id is required')
    geneid, db_id = _resolve_gene(key)
    rows = _v2_rows(db_id, (SOURCE_EGGNOG,))
    base = {
        'protein_id': key,
        'gene_id': geneid,
        'db_id': db_id,
        'query': None,
        'annotations': [],
    }
    if not rows:
        return {**base, 'found': False,
                'missing_reason': 'NO_EGGNOG_ANNOTATION', 'empty_fields': []}

    entries = _dict_entries('eggnog', [r[0] for r in rows])
    annotations = []
    for accession, evalue, score, hit_rank, extra, _source_name in rows:
        ex = _parse_extra(extra)
        entry = entries.get(accession)
        record = {
            'accession': accession,
            'eggnog_og': accession,
            'name': (entry or {}).get('name') or ex.get('Preferred_name'),
            'description': (entry or {}).get('description') or ex.get('Description'),
            'evalue': evalue if evalue is not None else _to_float(ex.get('evalue')),
            'score': score if score is not None else _to_float(ex.get('score')),
            'hit_rank': hit_rank,
            'metadata': (entry or {}).get('metadata'),
            'extra': ex,
            'missing': entry is None,
        }
        # extra 若携带 21 列原始字段（统一导入写入），一并透传给前端
        for col in EGGNOG_ANNOTATION_COLUMNS:
            if col in ex and col not in record:
                record[col] = ex[col]
        annotations.append(record)

    first = annotations[0]
    return {
        'protein_id': key,
        'gene_id': geneid,
        'db_id': db_id,
        'found': True,
        'query': first.get('query'),
        'annotations': annotations,
        'missing_reason': None,
        'empty_fields': _empty_fields(first),
    }


def get_interproscan_matches(protein_id: str,
                            analysis: str = '',
                            limit: int = 200,
                            offset: int = 0) -> dict:
    """查询基因/蛋白的 InterProScan 全部匹配（v2 + interproscan 字典）。

    - 数据来自 gene_annotation_v2（来源 interproscan/domain），逐条保留原始匹配，
      不合并不同数据库命中；
    - Start/Stop 坐标、分析库名、InterPro 条目等存于 v2.extra（统一导入写入后可用）；
    - 签名描述由 interproscan.sqlite 字典按签名 accession 提供；
    - analysis 按分析库过滤；limit/offset 分页。
    """
    key = normalize_value(protein_id)
    if not key:
        raise InvalidValueError('protein_id is required')
    if isinstance(analysis, str):
        analysis = analysis.strip()
    try:
        limit = max(1, min(int(limit or 200), 500))
    except (TypeError, ValueError):
        limit = 200
    try:
        offset = max(0, int(offset or 0))
    except (TypeError, ValueError):
        offset = 0

    geneid, db_id = _resolve_gene(key)
    rows = _v2_rows(db_id, INTERPROSCAN_SOURCE_NAMES)
    entries = _dict_entries('interproscan', [r[0] for r in rows])

    items = []
    for accession, evalue, score, _hit_rank, extra, source_name in rows:
        ex = _parse_extra(extra)
        analysis_name = (ex.get('database') or ex.get('analysis')
                         or source_name)
        if analysis and analysis != analysis_name:
            continue
        entry = entries.get(accession)
        class_key, class_name = _source_class(analysis_name)
        start = ex.get('start')
        stop = ex.get('stop')
        items.append({
            'accession': accession,
            'protein_accession': ex.get('protein_accession'),
            'md5': ex.get('md5'),
            'sequence_length': ex.get('sequence_length'),
            'signature_accession': ex.get('signature_accession') or accession,
            'signature_description': (entry or {}).get('name')
            or ex.get('signature_description'),
            'name': (entry or {}).get('name'),
            'description': (entry or {}).get('description'),
            'analysis': analysis_name,
            'database': ex.get('database'),
            'start': start,
            'stop': stop,
            'evalue': (evalue if evalue is not None
                       else _to_float(ex.get('evalue', ex.get('score')))),
            'score': score if score is not None else _to_float(ex.get('score')),
            'match_evalue': evalue if evalue is not None else _to_float(ex.get('evalue')),
            'match_score': score if score is not None else _to_float(ex.get('score')),
            'status': ex.get('status'),
            'date': ex.get('date'),
            'interpro_accession': ex.get('ipr_id') or ex.get('interpro_accession'),
            'interpro_description': ex.get('ipr_desc') or ex.get('interpro_description'),
            'go_annotations': ex.get('go_annotations'),
            'pathway_annotations': ex.get('pathway_annotations'),
            'analysis_class': class_key,
            'analysis_class_name': class_name,
            'missing': entry is None,
            'source': source_name,
        })

    items.sort(key=lambda r: (r.get('interpro_accession') or '',
                              r.get('analysis') or '',
                              r.get('start') or 0))
    total = len(items)
    page = items[offset:offset + limit]
    if total == 0:
        return {
            'protein_id': key,
            'gene_id': geneid,
            'db_id': db_id,
            'found': False,
            'analysis': analysis,
            'total': 0,
            'items': [],
            'pagination': {'total': 0, 'limit': limit, 'offset': offset,
                           'has_more': False},
            'missing_reason': 'NO_INTERPROSCAN_MATCH',
        }
    return {
        'protein_id': key,
        'gene_id': geneid,
        'db_id': db_id,
        'found': True,
        'analysis': analysis,
        'total': total,
        'items': page,
        'pagination': {'total': total, 'limit': limit, 'offset': offset,
                       'has_more': offset + len(page) < total},
    }


def get_interproscan_protein(protein_id: str) -> dict:
    """基因/蛋白级 InterProScan 基础信息（MD5/序列长度，取自 v2.extra）。"""
    key = normalize_value(protein_id)
    if not key:
        raise InvalidValueError('protein_id is required')
    geneid, db_id = _resolve_gene(key)
    rows = _v2_rows(db_id, INTERPROSCAN_SOURCE_NAMES)
    for accession, _evalue, _score, _hit_rank, extra, _source in rows:
        ex = _parse_extra(extra)
        if ex.get('md5') or ex.get('sequence_length'):
            return {
                'protein_id': key,
                'gene_id': geneid,
                'db_id': db_id,
                'found': True,
                'protein': {
                    'protein_id': key,
                    'md5': ex.get('md5'),
                    'sequence_length': ex.get('sequence_length'),
                    'sequence': ex.get('sequence'),
                },
            }
    return {
        'protein_id': key,
        'gene_id': geneid,
        'db_id': db_id,
        'found': bool(rows),
        'protein': None,
        'missing_reason': ('NO_INTERPROSCAN_PROTEIN' if not rows
                           else 'NO_PROTEIN_LEVEL_INFO'),
    }


def get_gene_interproscan_matches(gene_id: str) -> dict:
    """基因级 InterProScan 全部匹配（v2 + 字典，一次取全，供基因详情页坐标回填）。

    返回 {gene_id, found, db_id, protein_accessions, matches, total_matches, source}；
    无匹配 found=False（正常状态，不报错）。
    """
    key = normalize_value(gene_id)
    if not key:
        raise InvalidValueError('gene_id is required')
    geneid, db_id = _resolve_gene(key)
    page = get_interproscan_matches(key, limit=500, offset=0)
    items = list(page.get('items') or [])
    offset = len(items)
    while page.get('pagination', {}).get('has_more'):
        page = get_interproscan_matches(key, limit=500, offset=offset)
        items.extend(page.get('items') or [])
        offset = len(items)
    matches = [{
        'protein_accession': it.get('protein_accession'),
        'md5': it.get('md5'),
        'sequence_length': it.get('sequence_length'),
        'analysis': it.get('analysis'),
        'signature_accession': it.get('signature_accession'),
        'signature_description': it.get('signature_description'),
        'start': it.get('start'),
        'stop': it.get('stop'),
        'score': it.get('score'),
        'status': it.get('status'),
        'date': it.get('date'),
        'interpro_accession': it.get('interpro_accession'),
        'interpro_description': it.get('interpro_description'),
        'go_annotations': it.get('go_annotations'),
        'pathway_annotations': it.get('pathway_annotations'),
    } for it in items]
    protein_accessions = sorted({it.get('protein_accession')
                                 for it in items if it.get('protein_accession')})
    return {
        'gene_id': key,
        'found': bool(matches),
        'db_id': db_id,
        'protein_accessions': protein_accessions,
        'matches': matches,
        'total_matches': len(matches),
        'source': 'gene_annotation_v2',
        'missing_reason': None if matches else 'NO_INTERPROSCAN_MATCH',
    }


def list_analyses() -> dict:
    """InterProScan 分析来源清单（17 种来源 + 展示分类），供前端筛选下拉。"""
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
            {'class': meta[0], 'name': meta[1], 'keys': sorted(meta[2])}
            for meta in INTERPROSCAN_ANALYSIS_CLASSES
        ],
        'source_count': len(INTERPROSCAN_ANALYSIS_SOURCES),
    }


def functional_status() -> dict:
    """功能注释整体状态：v2 关联统计（按来源）+ 字典可用性 + 路径配置。

    统计只查 annotation_entry（十万级，快）与 SQLite 字典条目数，
    避免对 gene_annotation_v2（千万级）做全表 COUNT。
    """
    root = Path(getattr(settings, 'FUNCTIONAL_ANNOTATION_ROOT', '') or '')
    debug = Path(getattr(settings, 'FUNCTIONAL_ANNOTATION_DEBUG_DIR', '') or '')

    source_counts = {}
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                'SELECT s.name, COUNT(*) FROM annotation_entry ae '
                'JOIN annotation_source s ON s.id = ae.source_id '
                'GROUP BY s.name'
            )
            source_counts = {name: count for name, count in cursor.fetchall()}
    except Exception:
        logger.warning('功能注释来源统计失败', exc_info=True)

    dictionary_info = {'version': None, 'sources': {}}
    try:
        from CottonOGD.server import annotation_index as _idx
        version = _idx.current_version()
        dictionary_info['version'] = version
        if version:
            for source in ('eggnog', 'interproscan'):
                path = _idx.version_path(version, _idx._dict_filename(source))
                dictionary_info['sources'][source] = path.exists()
    except Exception:
        logger.warning('注释字典状态检查失败', exc_info=True)

    return {
        'root': str(root),
        'debug_dir': str(debug),
        'configured': bool(str(root) and root.exists()),
        'stored': {
            'eggnog_entries': source_counts.get('eggnog', 0),
            'interproscan_entries': (source_counts.get('interproscan', 0)
                                     + source_counts.get('domain', 0)),
            'all_sources': source_counts,
        },
        'dictionary': dictionary_info,
        'note': ('关系与证据存于 gene_annotation_v2，描述来自 SQLite 字典；'
                 'InterProScan Start/Stop 坐标与分析库名存于 v2.extra。'),
    }


# =============================================================================
# 导入：解析结果写入 gene_annotation_v2 + annotation_entry（描述走 SQLite 字典）
# =============================================================================
def _ensure_source_id(source_name: str) -> int:
    with connection.cursor() as cursor:
        cursor.execute('SELECT id FROM annotation_source WHERE name = %s',
                       [source_name])
        row = cursor.fetchone()
        if row:
            return row[0]
        cursor.execute('INSERT INTO annotation_source (name) VALUES (%s)',
                       [source_name])
        return cursor.lastrowid


def _ensure_entry_id(source_id: int, accession: str) -> int | None:
    with connection.cursor() as cursor:
        cursor.execute(
            'SELECT id FROM annotation_entry WHERE source_id = %s AND accession = %s',
            [source_id, accession])
        row = cursor.fetchone()
        if row:
            return row[0]
        cursor.execute(
            'INSERT INTO annotation_entry (accession, source_id) VALUES (%s, %s)',
            [accession, source_id])
        return cursor.lastrowid


def _existing_pairs(source_id: int, gene_ids) -> set:
    gene_ids = [g for g in gene_ids if g]
    if not gene_ids:
        return set()
    pairs = set()
    with connection.cursor() as cursor:
        for i in range(0, len(gene_ids), 5000):
            chunk = gene_ids[i:i + 5000]
            ph = ','.join(['%s'] * len(chunk))
            cursor.execute(
                'SELECT gene_id, annotation_entry_id FROM gene_annotation_v2 '
                f'WHERE source_id = %s AND gene_id IN ({ph})',
                [source_id, *chunk])
            pairs.update((g, e) for g, e in cursor.fetchall())
    return pairs


def _write_v2_rows(source_name: str, rows) -> int:
    """写入 gene_annotation_v2（幂等：同 (gene_id, entry_id) 跳过）。

    rows: [(gene_id, accession, evalue, score, hit_rank, extra_dict), ...]
    """
    if not rows:
        return 0
    source_id = _ensure_source_id(source_name)
    entry_cache = {}
    for _gene_id, accession, *_ in rows:
        if accession and accession not in entry_cache:
            entry_cache[accession] = _ensure_entry_id(source_id, accession)

    existing = _existing_pairs(source_id, {r[0] for r in rows})
    to_insert = []
    for gene_id, accession, evalue, score, hit_rank, extra in rows:
        entry_id = entry_cache.get(accession)
        if not entry_id or (gene_id, entry_id) in existing:
            continue
        existing.add((gene_id, entry_id))
        extra_json = (json.dumps(extra, ensure_ascii=False)
                      if isinstance(extra, (dict, list)) else extra)
        to_insert.append(
            (gene_id, entry_id, evalue, score, hit_rank, extra_json, source_id))
    if to_insert:
        with connection.cursor() as cursor:
            cursor.executemany(
                'INSERT INTO gene_annotation_v2 '
                '(gene_id, annotation_entry_id, evalue, score, hit_rank, '
                ' extra, source_id) VALUES (%s, %s, %s, %s, %s, %s, %s)',
                to_insert)
    return len(to_insert)


def _eggnog_og_ids(eggnog_ogs) -> list:
    """eggNOG_OGs 连接串 -> 去 @tax 后缀的 OG id 列表（去重保序）。"""
    if not eggnog_ogs:
        return []
    seen, result = set(), []
    for part in str(eggnog_ogs).split(','):
        og = part.strip().split('@')[0].strip()
        if og and og != '-' and og not in seen:
            seen.add(og)
            result.append(og)
    return result


def _parse_rows(path) -> list:
    content = Path(path).read_text(encoding='utf-8', errors='replace')
    return content


def import_functional_annotation(species_name: str,
                                 source: str = 'eggnog') -> dict:
    """解析某物种某来源的功能注释并写入统一存储（v2 + annotation_entry）。

    描述性字段不落 MySQL，由 SQLite 字典按 accession 提供；原始文件保留。
    - eggNOG: emapper.annotations 21 列 -> 每条 OG 一行 v2（extra 存 21 列原始字段）
    - InterProScan: inspr6.tsv 逐行 -> 每条匹配一行 v2（extra 存 Start/Stop 等原始字段）
    返回 {source, species, file_count, rows_inserted, skipped_unmapped, protein_ids}
    """
    source = (source or '').strip()
    if source not in ('eggnog', 'interproscan'):
        raise ValueError('source must be eggnog or interproscan')
    species_name = (species_name or '').strip()
    file_count = rows_inserted = skipped = 0
    protein_ids: list[str] = []

    if source == 'eggnog':
        path = find_emapper_annotations(species_name)
        if path is None:
            logger.warning('eggnog annotations not found for %s', species_name)
            return {'source': 'eggnog', 'species': species_name,
                    'file_count': 0, 'rows_inserted': 0,
                    'skipped_unmapped': 0, 'protein_ids': []}
        file_count = 1
        records = parse_emapper_annotations(
            Path(path).read_text(encoding='utf-8', errors='replace'))
        v2_rows = []
        for rec in records:
            query = rec.get('query')
            if not query:
                continue
            geneid, db_id = _resolve_gene(query)
            if db_id is None:
                skipped += 1
                continue
            protein_ids.append(query)
            for og in _eggnog_og_ids(rec.get('eggnog_ogs')):
                v2_rows.append((db_id, og, rec.get('evalue'), rec.get('score'),
                                None, rec))
        rows_inserted = _write_v2_rows('eggnog', v2_rows)
        return {'source': 'eggnog', 'species': species_name,
                'file_count': file_count, 'rows_inserted': rows_inserted,
                'skipped_unmapped': skipped, 'protein_ids': protein_ids}

    # InterProScan
    tsv_path = find_inspr_tsv(species_name)
    xml_path = find_inspr_xml(species_name)
    if tsv_path is None:
        logger.warning('inspr tsv not found for %s', species_name)
        return {'source': 'interproscan', 'species': species_name,
                'file_count': 0, 'rows_inserted': 0,
                'skipped_unmapped': 0, 'protein_ids': []}
    file_count = 1
    records = parse_interproscan_tsv(
        Path(tsv_path).read_text(encoding='utf-8', errors='replace'))

    xml_dict = None
    if xml_path is not None:
        xml_dict = parse_interproscan_xml(
            Path(xml_path).read_text(encoding='utf-8', errors='replace'))

    v2_rows = []
    for rec in records:
        gene_ref = rec.get('protein_accession')
        if not gene_ref:
            continue
        geneid, db_id = _resolve_gene(gene_ref)
        if db_id is None:
            skipped += 1
            continue
        accession = rec.get('signature_accession')
        if not accession or accession == '-':
            continue
        protein_ids.append(gene_ref)
        v2_rows.append((db_id, accession, _to_float(rec.get('score')),
                        None, None, rec))
    rows_inserted = _write_v2_rows('interproscan', v2_rows)
    return {'source': 'interproscan', 'species': species_name,
            'file_count': file_count, 'rows_inserted': rows_inserted,
            'skipped_unmapped': skipped, 'protein_ids': protein_ids,
            'xml_attached': xml_dict is not None}
