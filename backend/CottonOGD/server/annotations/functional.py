"""eggNOG-mapper / InterProScan 功能注释（纯数据/解析层，无 HTTP 依赖）。

统一存储架构（不新增表；表只存关系，描述走 SQLite 字典）：
- ``annotation_source``：InterProScan 每个成员库一行（pfam/cdd/smart/...），
  级别由 ``annotation_source.level`` 标注（L1/L2/L3）；L1（IPR）统一用
  ``interproscan``。已退役来源（domain/unifire/interpro_l1-l3）不再读取。
- ``gene_annotation_v2``：gene_id + annotation_entry_id + source_id + extra。
  InterProScan extra 仅保留关联关系 ``{"ipr":"IPR..."}``（有 IPR 时），
  **不存储** Start/End/Score/E-value/GO/Pathway。
- ``annotation_entry``：只保留 accession + source_id；描述走 SQLite 字典。
- SQLite 字典（interproscan.sqlite）：按 accession 提供 IPR/Signature 描述。

InterProScan GO/Pathway 完全不处理（GO/KEGG 走独立注释系统）。
"""
from __future__ import annotations

import json
import logging
from collections import defaultdict
from pathlib import Path

from django.conf import settings
from django.db import connection

from CottonOGD.common.errors import InvalidValueError
from CottonOGD.server.annotations import dictionary as _dictionary

logger = logging.getLogger(__name__)

# v2 中的来源名
SOURCE_EGGNOG = 'eggnog'
SOURCE_UNIPROT = 'uniprot'
# InterProScan：每个成员库一行 annotation_source（pfam/cdd/...），
# 级别由 annotation_source.level 标注（L1/L2/L3）；
# L1（IPR）统一用 'interproscan'。已退役来源不再读取。
INTERPROSCAN_L1 = 'L1'
INTERPROSCAN_L2 = 'L2'
INTERPROSCAN_L3 = 'L3'
INTERPROSCAN_LEVELS = (INTERPROSCAN_L1, INTERPROSCAN_L2, INTERPROSCAN_L3)
INTERPROSCAN_SOURCE = 'interproscan'  # L1（IPR）
# v2 来源名 -> SQLite 字典 source
_DICT_SOURCE = {
    'eggnog': 'eggnog',
    'interproscan': 'interproscan',
    'uniprot': 'uniprot',
}

# 逐基因组产物的三个来源（WorkFile results/genome/<物种>/annotation/<来源>/）
WORKFILE_SOURCES = ('eggnog', 'uniprot', 'interproscan')

# 每个来源在逐基因组目录下的候选文件名（按优先级）
WORKFILE_FILES = {
    'eggnog': ('eggnog.tsv', '{species}.emapper.annotations'),
    'uniprot': ('Final_Annotation.tsv', 'best_hits.m8'),
    'interproscan': ('interproscan.tsv', '{species}.tsv'),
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

# InterProScan 分级配置（配置化映射，见 interproscan/config.py）
from CottonOGD.server.annotations.interproscan import config as _ipr_cfg  # noqa: E402

INTERPROSCAN_ANALYSIS_CLASSES = (
    ('L1', '一级：基因整体功能注释', ('InterPro',)),
    ('L2', '二级：功能结构域及蛋白家族注释', _ipr_cfg.SPEC_L2_ANALYSES),
    ('L3', '三级：结构分类及辅助预测', _ipr_cfg.SPEC_L3_ANALYSES),
)

# InterProScan 分析来源清单（前端筛选）；spec 明确列出的优先，其余实际存在的跟随数据
INTERPROSCAN_ANALYSIS_SOURCES = (
    'Pfam', 'SMART', 'CDD', 'PANTHER', 'PROSITE profiles', 'PROSITE patterns', 'PRINTS',
    'CATH-Gene3D', 'SUPERFAMILY', 'MobiDB-lite',
    'PIRSR', 'NCBIFAM', 'PIRSF', 'HAMAP', 'FunFam', 'SFLD', 'COILS', 'AntiFam',
)

ANALYSIS_CLASS_META: dict[str, tuple[str, tuple[str, ...]]] = {
    class_key: (name, keys)
    for class_key, name, keys in INTERPROSCAN_ANALYSIS_CLASSES
}


def _norm_source(text: str) -> str:
    return ''.join(c for c in str(text or '').strip().lower() if c.isalnum())


def _source_class(source: str) -> tuple[str, str]:
    """兼容旧调用：返回 (level, level_name)。"""
    level = _ipr_cfg.analysis_level(source)
    return level, _level_name(level)


def _level_name(level: str) -> str:
    return {
        INTERPROSCAN_L1: '一级：基因整体功能注释',
        INTERPROSCAN_L2: '二级：功能结构域及蛋白家族注释',
        INTERPROSCAN_L3: '三级：结构分类及辅助预测',
    }.get(level, level)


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
        root / genome_name / 'annotation',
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
    return root / genome_name / 'annotation'


def species_annotation_dir(source: str, species_name: str) -> Path:
    """某来源 + 某物种的逐基因组产物目录。

    布局：<FUNCTIONAL_ANNOTATION_ROOT>/<物种>/annotation/<来源>/
    （兼容 root/genome/<物种>/annotation/<来源>/ 的旧写法）。
    """
    source = (source or '').strip()
    species_name = (species_name or '').strip()
    if not source or not species_name:
        raise ValueError('source and species name are required')
    root = functional_root()
    candidates = [
        root / species_name / 'annotation' / source,
        root / 'genome' / species_name / 'annotation' / source,
    ]
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    return candidates[0]


def find_workfile_file(source: str, species_name: str) -> Path | None:
    """定位某物种某来源的逐基因组结果文件（按 WORKFILE_FILES 优先级）。"""
    directory = species_annotation_dir(source, species_name)
    if not directory.is_dir():
        return None
    for name in WORKFILE_FILES.get(source, ()):
        path = directory / name.format(species=species_name)
        if path.is_file() and path.stat().st_size:
            return path
    return None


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


# emapper.annotations 仅保留的 7 个字段 -> 列索引（0-based）。
# 其余列（GOs/EC/KEGG_*/PFAMs 等）解析时直接丢弃，避免 v2/字典膨胀。
EGGNOG_KEEP_FIELDS = (
    ('query', 0),
    ('seed_ortholog', 1),
    ('eggNOG_OGs', 4),
    ('max_annot_lvl', 5),
    ('COG_category', 6),
    ('Description', 7),
    ('Preferred_name', 8),
)


def eggnog_row_to_dict(raw_row: dict) -> dict:
    """emapper.annotations 单行 -> 仅 7 个必需字段（其余列丢弃）。

    - Description 保留原始文本（可能含空格/`-`，因此调用方必须按 tab 分列）；
    - Preferred_name 为空/`-` 时归 None（不显示为有效注释）；
    - seed_ortholog / eggNOG_OGs 只存储（写入 v2.extra 文本），不参与查询逻辑。
    """
    return {
        'query': normalize_value(raw_row.get('query')),
        'seed_ortholog': normalize_value(raw_row.get('seed_ortholog')),
        'eggnog_ogs': normalize_value(raw_row.get('eggNOG_OGs')),
        'max_annot_lvl': normalize_value(raw_row.get('max_annot_lvl')),
        'cog_category': normalize_value(raw_row.get('COG_category')),
        'description': normalize_value(raw_row.get('Description')),
        'preferred_name': normalize_value(raw_row.get('Preferred_name')),
    }


def eggnog_field_map(raw_row: dict) -> dict:
    """兼容别名（历史调用）：等价于 eggnog_row_to_dict。"""
    return eggnog_row_to_dict(raw_row)


def parse_emapper_annotations(content: str, source_name: str = 'eggnog') -> list[dict]:
    """解析 emapper.annotations 文本为蛋白级注释记录（仅 7 个必需字段）。

    文件格式：首部若干 `## ...` 注释行，随后一行 `#query\t...` 表头，
    再是数据行（制表符分隔）。Description 可能含空格/`-`，必须按 tab 分列，
    不能按空格拆分；所有 `#` 开头的行跳过。空值/`-` 统一为 None。

    WorkFile 逐基因组产物 `eggnog.tsv` 首行是**不带 # 的真实表头**
    （query/seed_ortholog/...），这里同样跳过（query 列值为 'query'）。
    """
    records = []
    for line in content.splitlines():
        if not line or line.lstrip().startswith('#'):
            continue  # 文件头注释 + 表头行
        parts = line.split('\t')
        if parts and parts[0].strip().lstrip('#') == 'query':
            continue  # 真实表头行（WorkFile eggnog.tsv）
        row = {
            col: (parts[idx] if idx < len(parts) else '')
            for col, idx in EGGNOG_KEEP_FIELDS
        }
        records.append(eggnog_row_to_dict(row))
    return records


# UniProt 最终注释表（WorkFile parse_uniprot.py 产出）
UNIPROT_TSV_COLUMNS = (
    'Query_ID', 'UniProt_ID', 'Identity', 'E-value', 'Protein_Name',
    'Gene_Name', 'Species', 'Full_Header', 'OX', 'PE', 'SV',
)


def parse_uniprot_tsv(content: str) -> list[dict]:
    """Final_Annotation.tsv -> UniProt 命中记录。

    表头可选（首行以 Query_ID 开头则按列名解析，否则按固定列序解析）。
    空值/`-` 归 None；Identity/E-value 归 float（失败为 None）。
    """
    records = []
    header = None
    for line in content.splitlines():
        if not line.strip():
            continue
        parts = line.split('\t')
        first = parts[0].strip()
        if header is None and first == 'Query_ID':
            header = [p.strip() for p in parts]
            continue
        if header is None:
            header = list(UNIPROT_TSV_COLUMNS)
        row = {name: (parts[i].strip() if i < len(parts) else '')
               for i, name in enumerate(header)}
        accession = row.get('UniProt_ID') or ''
        if not accession or accession == '-':
            continue
        records.append({
            'query': row.get('Query_ID') or '',
            'accession': accession,
            'identity': _to_float(row.get('Identity')),
            'evalue': _to_float(row.get('E-value')),
            'protein_name': normalize_value(row.get('Protein_Name')),
            'gene_name': normalize_value(row.get('Gene_Name')),
            'species': normalize_value(row.get('Species')),
            'full_header': normalize_value(row.get('Full_Header')),
        })
    return records


def parse_uniprot_m8(content: str) -> list[dict]:
    """BLASTP m8（best_hits.m8，12 列无表头）-> UniProt 命中记录。

    列：query, subject(accession), identity, alignment, mismatches, gap_open,
    qstart, qend, tstart, tend, evalue, bitscore。
    """
    records = []
    for line in content.splitlines():
        if not line.strip():
            continue
        parts = line.split('\t')
        if len(parts) < 12:
            continue
        accession = parts[1].strip()
        if not accession or accession == '-':
            continue
        records.append({
            'query': parts[0].strip(),
            'accession': accession,
            'identity': _to_float(parts[2]),
            'evalue': _to_float(parts[10]),
            'protein_name': None,
            'gene_name': None,
            'species': None,
            'full_header': None,
        })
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


def parse_interproscan_tsv_tiered(content: str) -> list[dict]:
    """标准 TSV -> 三级流水线统一记录（仅保留 spec 需要的字段）。

    解析 15 列；丢弃 start/stop/score/status/date/go/pathway 等不存储字段；
    '-'/'空' 归 None；缺 analysis/signature/protein 的行跳过。
    """
    out = []
    for line in content.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith('#'):
            continue
        parts = line.split('\t')
        if parts and parts[0].strip() in ('protein_id', 'protein accession'):
            continue  # WorkFile interproscan.tsv 的真实表头行
        if len(parts) < 15:
            parts = parts + [''] * (15 - len(parts))
        protein = normalize_interproscan_tsv(parts[0])
        analysis = normalize_interproscan_tsv(parts[3])
        sig = normalize_interproscan_tsv(parts[4])
        if not protein or not analysis or not sig:
            continue
        ipr = normalize_interproscan_tsv(parts[11]) if len(parts) > 11 else None
        ipr_desc = normalize_interproscan_tsv(parts[12]) if len(parts) > 12 else None
        sig_desc = normalize_interproscan_tsv(parts[5])
        out.append({
            'protein_accession': protein,
            'analysis': analysis,
            'signature_accession': sig,
            'signature_description': sig_desc,
            'interpro_accession': ipr,
            'interpro_description': ipr_desc,
        })
    return out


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


def _sanitize_seq_id(text: str) -> str:
    """按 WorkFile 的 ``tr '.*-' 'XXX'`` 规则净化序列 ID。

    WorkFile 跑 eggNOG / InterProScan 前会把蛋白 FASTA **整体**（含表头）过一遍
    ``tr '.*-' 'XXX'``——因为 CDS 翻译出的序列里残留 '.'（内部终止子）会让
    DIAMOND 报错。所以注释结果里的 query ID 是「净化后」的名字：原 ID 中的
    '.' / '-' / '*' 都被换成了 'X'（例如 ``Ghir_D13G009280.12`` ->
    ``Ghir_D13G009280X12``）。库里存的是原名，导入时必须能反查。
    """
    return str(text or '').replace('.', 'X').replace('*', 'X').replace('-', 'X')


def _sanitized_id_regex(text: str) -> str:
    """把净化 ID 还原成匹配原名的正则（每个 'X' 匹配 '.'/'-'/'*'/'X'）。"""
    import re

    value = str(text or '')
    if not value or 'X' not in value:
        return ''
    return '^' + ''.join('[.\\-*X]' if ch == 'X' else re.escape(ch)
                          for ch in value) + '$'


def _protein_to_base(protein_id: str) -> str:
    """蛋白 ID 去最后一个 .数字 版本后缀（Ghir_A01G013020.1 -> Ghir_A01G013020）。"""
    text = str(protein_id or '').strip()
    if '.' in text:
        base, suffix = text.rsplit('.', 1)
        if suffix.isdigit():
            return base
    return text


def _species_name_candidates(species_name: str) -> list[str]:
    """物种名候选（按优先级）。

    WorkFile 的结果目录名常带流程后缀（``<genome>_1000`` 分子集、
    ``<genome>_clean`` 清洗集），而库里的 species.name 是不带后缀的基因组名。
    这里按「原名 -> 去 _clean -> 去 _数字 -> 两者组合」生成候选，
    供按基因组过滤时逐个尝试。
    """
    base = str(species_name or '').strip()
    if not base:
        return []
    out, seen = [], set()

    def _add(value: str) -> None:
        value = value.strip()
        if value and value not in seen:
            seen.add(value)
            out.append(value)

    _add(base)
    stripped = base
    for suffix in ('_clean',):
        if stripped.endswith(suffix):
            stripped = stripped[:-len(suffix)]
            _add(stripped)
    if '_' in stripped:
        head, tail = stripped.rsplit('_', 1)
        if tail.isdigit():
            _add(head)
    return out


def _species_genome_id(species_name: str):
    """物种名 -> (species.id, 命中的物种名)；找不到返回 (None, None)。

    按候选名依次查 species 表，命中第一个即返回；全部落空时返回 None，
    调用方据此**不加**基因组过滤（避免因名称不匹配导致 0 命中）。
    """
    from CottonOGD.models import Species_info

    for candidate in _species_name_candidates(species_name):
        row = (Species_info.objects.filter(name=candidate)
               .values('id', 'name').first())
        if row:
            return row['id'], row['name']
    return None, None


def _resolve_gene(key, species_id=None) -> tuple[str | None, int | None]:
    """基因/蛋白/db_id 输入 -> (geneid, genemaster.id)。

    - 纯数字：按 genemaster.id 直取；
    - 蛋白 ID：去版本后缀后按 geneid 匹配；
    - 转录本 ID（如 ``rna-XM_053025439.1``，WorkFile 流程的蛋白 FASTA 表头）：
      按 transcriptmaster.transcriptid 查其 id_id（即所属基因的 genemaster.id），
      这是 WorkFile 单基因组产物接上 genemaster 的唯一通路；
    - ``species_id`` 给定时按基因组过滤，避免跨基因组同名 geneid 串写
      （genemaster 唯一键是 (genome, geneid)，geneid 本身可重复）；
    - 未匹配到基因时返回 (去版本后的 geneid, None)。
    """
    from CottonOGD.models import GeneMaster, TranscriptMaster

    text = str(key or '').strip()
    if not text:
        return None, None
    if text.isdigit():
        row = (GeneMaster.objects.filter(id=int(text))
               .values('id', 'geneid').first())
        if row:
            return row['geneid'], row['id']
        return None, int(text)

    def _gene_by_geneid(candidate):
        qs = GeneMaster.objects.filter(geneid=candidate)
        if species_id is not None:
            qs = qs.filter(genome_id=species_id)
        return qs.values('id', 'geneid').first()

    def _gene_by_transcript(candidate):
        qs = TranscriptMaster.objects.filter(transcriptid=candidate)
        if species_id is not None:
            qs = qs.filter(genome_id=species_id)
        row = qs.values('id_id').first()
        if not row:
            return None
        gid = GeneMaster.objects.filter(id=row['id_id']) \
            .values('id', 'geneid').first()
        return gid

    for candidate in (text, _protein_to_base(text)):
        row = _gene_by_geneid(candidate)
        if row:
            return row['geneid'], row['id']
    for candidate in (text, _protein_to_base(text)):
        row = _gene_by_transcript(candidate)
        if row:
            return row['geneid'], row['id']

    # 净化 ID 反查（WorkFile 的 tr '.*-' 'XXX' 结果）：把 query 里的 'X'
    # 还原成原 ID 里可能是 '.'/'-'/'*' 的位置，用正则反查原名。
    for candidate in (text, _protein_to_base(text)):
        pattern = _sanitized_id_regex(candidate)
        if not pattern:
            continue
        row = (GeneMaster.objects.filter(geneid__regex=pattern)
               .values('id', 'geneid').first())
        if row:
            return row['geneid'], row['id']
        row = (TranscriptMaster.objects.filter(transcriptid__regex=pattern)
               .values('id_id').first())
        if row:
            gid = GeneMaster.objects.filter(id=row['id_id']) \
                .values('id', 'geneid').first()
            if gid:
                return gid['geneid'], gid['id']
    return _protein_to_base(text), None


def _resolve_genes_bulk(keys, genome_id=None) -> dict:
    """批量版 _resolve_gene：keys -> {key: (geneid, db_id)}。

    一次性载入该基因组的 genemaster.geneid 与 transcriptmaster.transcriptid
    映射（带 genome 过滤），避免逐条 ORM 查询；数字 id 直接按主键取。
    """
    from CottonOGD.models import GeneMaster, TranscriptMaster

    keys = [k for k in {str(k or '').strip() for k in keys} if k]
    out: dict[str, tuple] = {}
    numeric = [k for k in keys if k.isdigit()]
    if numeric:
        for row in GeneMaster.objects.filter(id__in=[int(k) for k in numeric]) \
                .values('id', 'geneid'):
            out[str(row['id'])] = (row['geneid'], row['id'])

    def _qs_gene():
        qs = GeneMaster.objects.all()
        if genome_id is not None:
            qs = qs.filter(genome_id=genome_id)
        return qs.values_list('geneid', 'id')

    def _qs_tx():
        qs = TranscriptMaster.objects.all()
        if genome_id is not None:
            qs = qs.filter(genome_id=genome_id)
        return qs.values_list('transcriptid', 'id_id')

    gene_by_id: dict = {}
    for geneid, gid in _qs_gene():
        gene_by_id[geneid] = gid
    tx_by_id: dict = {}
    for txid, gid in _qs_tx():
        tx_by_id[txid] = gid

    # WorkFile 的注释结果里的 query 是「净化后」的 ID（'.'/'-'/'*' -> 'X'），
    # 库里存原名，这里按「原名净化后」建反查索引。
    san_gene: dict[str, list] = {}
    for geneid, gid in gene_by_id.items():
        san_gene.setdefault(_sanitize_seq_id(geneid), []).append((geneid, gid))
    san_tx: dict[str, list] = {}
    for txid, gid in tx_by_id.items():
        san_tx.setdefault(_sanitize_seq_id(txid), []).append((txid, gid))

    def _pick_sanitized(table: dict, candidate: str):
        """净化索引取值；多个原名净化后同名时取「含更多 '.'」的那个。

        '.' 是最常见的版本分隔符，优先它可以避免把注释挂到同名的另一个基因上；
        仍并列时按原名字典序取第一个，保证结果确定。
        """
        items = table.get(candidate)
        if not items:
            return None
        if len(items) == 1:
            return items[0][1]
        items = sorted(items, key=lambda kv: (-kv[0].count('.'), kv[0]))
        return items[0][1]

    remaining = [k for k in keys if k not in out]
    for key in remaining:
        db_id = None
        candidates = (key, _protein_to_base(key))
        for candidate in candidates:
            db_id = gene_by_id.get(candidate)
            if db_id is None:
                db_id = tx_by_id.get(candidate)
            if db_id is not None:
                break
        if db_id is None:
            # 净化 ID 反查（WorkFile 的 tr '.*-' 'XXX' 结果）
            for candidate in candidates:
                db_id = _pick_sanitized(san_gene, candidate)
                if db_id is None:
                    db_id = _pick_sanitized(san_tx, candidate)
                if db_id is not None:
                    break
        out[key] = (_protein_to_base(key), db_id)
    return out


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
    keys = ('query', 'seed_ortholog', 'eggnog_ogs', 'max_annot_lvl',
            'cog_category', 'description', 'preferred_name')
    return [k for k in keys if record.get(k) in (None, [], '')]


def get_eggnog_annotation(protein_id: str) -> dict:
    """查询基因/蛋白的 eggNOG 注释（id 与证据来自 v2，描述来自 eggnog 字典）。

    - 输入可为蛋白 ID（去版本后缀定位基因）、基因 ID 或 db_id；
    - v2 中每条 eggNOG OG 关联一行（来源 eggnog），extra 仅存
      query/seed_ortholog/eggNOG_OGs（文本，只存储、不参与查询逻辑）；
    - OG 描述（name/description）、max_annot_lvl、COG_category、
      Preferred_name 由 eggnog.sqlite 字典按 OG accession 提供；
    - evalue/score/hit_rank 仅对历史存量行做兼容读取，新导入不再写入。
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
        entry = entries.get(accession) or {}
        meta = entry.get('metadata') or {}
        if not isinstance(meta, dict):
            meta = {}
        preferred_name = (entry.get('name') or ex.get('Preferred_name')
                          or ex.get('preferred_name'))
        description = (entry.get('description') or ex.get('Description')
                       or ex.get('description'))
        record = {
            'accession': accession,
            'eggnog_og': accession,
            'name': preferred_name,
            'description': description,
            'preferred_name': preferred_name,
            'query': ex.get('query'),
            'cog_category': (meta.get('COG_category')
                             or ex.get('COG_category')
                             or ex.get('cog_category')),
            'max_annot_lvl': (meta.get('max_annot_lvl')
                             or ex.get('max_annot_lvl')),
            'seed_ortholog': ex.get('seed_ortholog'),
            'eggnog_ogs': ex.get('eggNOG_OGs') or ex.get('eggnog_ogs'),
            'evalue': evalue if evalue is not None else _to_float(ex.get('evalue')),
            'score': score if score is not None else _to_float(ex.get('score')),
            'hit_rank': hit_rank,
            'metadata': entry.get('metadata'),
            'extra': ex,
            'missing': not entry,
        }
        # 兼容历史存量：extra 若仍携带旧 21 列字段则透传给前端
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


def _interpro_source_names() -> list[str]:
    """InterProScan 相关 source 名。

    优先读 annotation_source.level IN (L1,L2,L3) 的行；失败时回退配置映射。
    """
    names = {INTERPROSCAN_SOURCE}
    try:
        with connection.cursor() as cur:
            cur.execute(
                "SELECT name FROM annotation_source "
                "WHERE level IN ('L1','L2','L3')")
            names.update(r[0] for r in cur.fetchall())
    except Exception:
        # 迁移尚未应用时，按配置映射兜底
        names.update(_ipr_cfg.SOURCE_LEVELS.keys())
    return sorted(names)


def _v2_rows_tiered(db_id, source_names=None):
    """查询某基因的 InterProScan v2 行，携带 source_name 与 source.level。

    返回 [(accession, extra, source_name, level, entry_id), ...]
    """
    if db_id is None:
        return []
    if source_names is None:
        source_names = _interpro_source_names()
    if not source_names:
        return []
    ph = ','.join(['%s'] * len(source_names))
    sql = (
        'SELECT ae.accession, ge.extra, s.name AS source_name, '
        's.level, ae.id AS entry_id '
        'FROM gene_annotation_v2 ge '
        'JOIN annotation_entry ae ON ae.id = ge.annotation_entry_id '
        'JOIN annotation_source s ON s.id = ae.source_id '
        f'WHERE ge.gene_id = %s AND s.name IN ({ph})'
    )
    with connection.cursor() as cursor:
        cursor.execute(sql, [db_id, *source_names])
        return cursor.fetchall()


def _ipr_desc_from_dict(entries: dict, ipr: str | None) -> str | None:
    if not ipr:
        return None
    e = entries.get(ipr) or {}
    return e.get('description') or e.get('name') or None


def _level_for_source(source_name: str, level: str | None, analysis: str | None) -> str:
    """行级别：source.level 优先；legacy 行（level 为空）按 analysis 分类。"""
    if level in INTERPROSCAN_LEVELS:
        return level
    # level 缺失的行（异常数据）：按 analysis 分类兜底
    if analysis:
        return _ipr_cfg.analysis_level(analysis)
    # source 名本身也可能是成员库（pfam/cdd/...）
    src_lvl = _ipr_cfg.source_level(source_name)
    if src_lvl:
        return src_lvl
    return INTERPROSCAN_L2


def get_interproscan_annotation(protein_id: str) -> dict:
    """按三级体系返回基因/蛋白的 InterProScan 注释。

    一级(L1): Gene ID + IPR ID + InterPro Description
    二级(L2): Gene ID + Analysis + Signature ID + Signature Description
    三级(L3): Gene ID + Analysis + Signature ID + Signature Description
    关联：L2/L3 通过 extra.ipr/ipr_id 关联到 L1（仅同一 gene+IPR）。
    不返回 GO/Pathway/坐标/Score/E-value。
    """
    key = normalize_value(protein_id)
    if not key:
        raise InvalidValueError('protein_id is required')
    geneid, db_id = _resolve_gene(key)
    rows = _v2_rows_tiered(db_id)
    if not rows:
        return {
            'protein_id': key, 'gene_id': geneid, 'db_id': db_id,
            'found': False, 'missing_reason': 'NO_INTERPROSCAN_MATCH',
            'level1': [], 'level2': [], 'level3': [],
            'ipr_evidence': {},
        }

    # 收集需要查字典的 accession（签名 + IPR）
    accessions = []
    for acc, extra, _src, _level, _eid in rows:
        if acc:
            accessions.append(acc)
        ex = _parse_extra(extra)
        ipr = ex.get('ipr') or ex.get('ipr_id') or ex.get('interpro_accession')
        if ipr:
            accessions.append(ipr)
    dict_entries = _dict_entries('interproscan', accessions)

    l1_map = {}  # ipr -> record
    l2_map = {}  # (analysis,sig) -> record
    l3_map = {}  # (analysis,sig,desc_key) -> record
    ipr_evidence = defaultdict(lambda: {'level2': [], 'level3': []})

    for acc, extra, src, row_level, _eid in rows:
        ex = _parse_extra(extra)
        analysis = (ex.get('database') or ex.get('analysis')
                    or _ipr_cfg.source_display_name(src))
        # 签名描述取成员库描述（字典 name 字段）；description 字段在旧字典中
        # 可能是 IPR 整合描述，仅在 name 缺失时兜底
        sig_desc = (dict_entries.get(acc) or {}).get('name') \
            or (dict_entries.get(acc) or {}).get('description') \
            or ex.get('signature_description') or ex.get('ipr_desc')
        ipr = _norm_source_ipr(ex.get('ipr') or ex.get('ipr_id') or ex.get('interpro_accession'))
        ipr_desc = _ipr_desc_from_dict(dict_entries, ipr) or ex.get('ipr_desc') or ex.get('interpro_description')

        level = _level_for_source(src, row_level, analysis)

        # L1：source.level 标注为 L1 的行（IPR）
        if ipr or str(acc or '').upper().startswith('IPR'):
            ipr_acc = ipr or (acc if str(acc).upper().startswith('IPR') else None)
            if level == INTERPROSCAN_L1:
                if ipr_acc and ipr_acc not in l1_map:
                    l1_map[ipr_acc] = {
                        'gene_id': geneid,
                        'ipr_accession': ipr_acc,
                        'interpro_description': ipr_desc or sig_desc,
                    }
                elif ipr_acc and not l1_map[ipr_acc]['interpro_description'] and (ipr_desc or sig_desc):
                    l1_map[ipr_acc]['interpro_description'] = ipr_desc or sig_desc
                continue

        if level == INTERPROSCAN_L1:
            continue

        evidence_level = level if level in (INTERPROSCAN_L2, INTERPROSCAN_L3) else _ipr_cfg.analysis_level(analysis)
        rec = {
            'gene_id': geneid,
            'analysis': analysis,
            'signature_accession': acc,
            'signature_description': sig_desc,
        }
        if ipr:
            rec['ipr_accession'] = ipr

        if evidence_level == INTERPROSCAN_L2:
            k2 = (str(analysis), str(acc))
            if k2 not in l2_map:
                l2_map[k2] = rec
            else:
                if not l2_map[k2].get('signature_description') and sig_desc:
                    l2_map[k2]['signature_description'] = sig_desc
                if not l2_map[k2].get('ipr_accession') and ipr:
                    l2_map[k2]['ipr_accession'] = ipr
        else:
            dk = ' '.join(str(sig_desc or '').split()).lower()
            k3 = (str(analysis), str(acc), dk)
            if k3 not in l3_map:
                l3_map[k3] = rec
            else:
                if not l3_map[k3].get('signature_description') and sig_desc:
                    l3_map[k3]['signature_description'] = sig_desc
                if not l3_map[k3].get('ipr_accession') and ipr:
                    l3_map[k3]['ipr_accession'] = ipr

    # 关联：只把有相同 ipr 的证据挂到该 ipr（不把同基因所有证据挂给所有 IPR）
    for rec in l2_map.values():
        ipr = rec.get('ipr_accession')
        if ipr and ipr in l1_map:
            ipr_evidence[ipr]['level2'].append({
                'analysis': rec['analysis'],
                'signature_accession': rec['signature_accession'],
            })
    for rec in l3_map.values():
        ipr = rec.get('ipr_accession')
        if ipr and ipr in l1_map:
            ipr_evidence[ipr]['level3'].append({
                'analysis': rec['analysis'],
                'signature_accession': rec['signature_accession'],
            })

    l1 = sorted(l1_map.values(), key=lambda x: x['ipr_accession'])
    l2 = sorted(l2_map.values(), key=lambda x: (x['analysis'] or '', x['signature_accession'] or ''))
    l3 = sorted(l3_map.values(), key=lambda x: (x['analysis'] or '', x['signature_accession'] or ''))
    return {
        'protein_id': key, 'gene_id': geneid, 'db_id': db_id,
        'found': True,
        'level1': l1, 'level2': l2, 'level3': l3,
        'ipr_evidence': {k: v for k, v in ipr_evidence.items() if v['level2'] or v['level3']},
    }


def _norm_source_ipr(value) -> str | None:
    if not value:
        return None
    v = str(value).strip()
    if not v or v == '-':
        return None
    return v if v.upper().startswith('IPR') else None


def get_interproscan_matches(protein_id: str,
                             analysis: str = '',
                             level: str = '',
                             limit: int = 200,
                             offset: int = 0) -> dict:
    """兼容旧 matches 接口，返回扁平化条目（不含坐标/score/evalue/GO/Pathway）。

    新增 level 参数：L1/L2/L3/all。analysis 仍可过滤。
    """
    key = normalize_value(protein_id)
    if not key:
        raise InvalidValueError('protein_id is required')
    analysis = str(analysis or '').strip()
    level_filter = str(level or '').strip().upper()
    try:
        limit = max(1, min(int(limit or 200), 500))
    except (TypeError, ValueError):
        limit = 200
    try:
        offset = max(0, int(offset or 0))
    except (TypeError, ValueError):
        offset = 0

    ann = get_interproscan_annotation(key)
    items = []
    for rec in ann.get('level1', []):
        if level_filter and level_filter not in ('ALL', 'L1'):
            continue
        # analysis 过滤对 L1 同样生效（L1 的 analysis 恒为 'InterPro'）
        if analysis and analysis.lower() not in ('interpro', 'interproscan'):
            continue
        items.append({
            'level': 'L1',
            'gene_id': rec['gene_id'],
            'ipr_accession': rec['ipr_accession'],
            'interpro_description': rec.get('interpro_description'),
            'analysis': 'InterPro',
            'signature_accession': rec['ipr_accession'],
            'signature_description': rec.get('interpro_description'),
        })
    for rec in ann.get('level2', []):
        if level_filter and level_filter not in ('ALL', 'L2'):
            continue
        if analysis and analysis != rec.get('analysis'):
            continue
        items.append({
            'level': 'L2',
            'gene_id': rec['gene_id'],
            'analysis': rec.get('analysis'),
            'signature_accession': rec.get('signature_accession'),
            'signature_description': rec.get('signature_description'),
            'ipr_accession': rec.get('ipr_accession'),
        })
    for rec in ann.get('level3', []):
        if level_filter and level_filter not in ('ALL', 'L3'):
            continue
        if analysis and analysis != rec.get('analysis'):
            continue
        items.append({
            'level': 'L3',
            'gene_id': rec['gene_id'],
            'analysis': rec.get('analysis'),
            'signature_accession': rec.get('signature_accession'),
            'signature_description': rec.get('signature_description'),
            'ipr_accession': rec.get('ipr_accession'),
        })

    total = len(items)
    page = items[offset:offset + limit]
    return {
        'protein_id': key,
        'gene_id': ann.get('gene_id'),
        'db_id': ann.get('db_id'),
        'found': bool(total),
        'analysis': analysis,
        'level': level_filter or 'ALL',
        'total': total,
        'items': page,
        'pagination': {'total': total, 'limit': limit, 'offset': offset,
                       'has_more': offset + len(page) < total},
        'missing_reason': None if total else 'NO_INTERPROSCAN_MATCH',
    }


def get_interproscan_protein(protein_id: str) -> dict:
    """兼容旧 protein 端点：新分级存储不再保留 MD5/序列长度/坐标。"""
    key = normalize_value(protein_id)
    if not key:
        raise InvalidValueError('protein_id is required')
    geneid, db_id = _resolve_gene(key)
    rows = _v2_rows_tiered(db_id)
    return {
        'protein_id': key,
        'gene_id': geneid,
        'db_id': db_id,
        'found': bool(rows),
        'protein': None,
        'missing_reason': 'PROTEIN_LEVEL_INFO_NOT_STORED' if rows else 'NO_INTERPROSCAN_MATCH',
        'note': 'InterProScan 分级存储不保留坐标/Score/E-value/MD5/序列长度。',
    }


def get_gene_interproscan_matches(gene_id: str) -> dict:
    """基因级 InterProScan 三级注释（兼容旧字段名，内容按 spec 精简）。

    旧 matches 字段保留键名但不再提供坐标/score/evalue/GO/Pathway。
    """
    key = normalize_value(gene_id)
    if not key:
        raise InvalidValueError('gene_id is required')
    ann = get_interproscan_annotation(key)
    items = []
    for rec in ann.get('level1', []):
        items.append({
            'level': 'L1',
            'analysis': 'InterPro',
            'signature_accession': rec['ipr_accession'],
            'signature_description': rec.get('interpro_description'),
            'interpro_accession': rec['ipr_accession'],
            'interpro_description': rec.get('interpro_description'),
        })
    for rec in ann.get('level2', []):
        items.append({
            'level': 'L2',
            'analysis': rec.get('analysis'),
            'signature_accession': rec.get('signature_accession'),
            'signature_description': rec.get('signature_description'),
            'interpro_accession': rec.get('ipr_accession'),
            'interpro_description': _ipr_desc_from_dict(_dict_entries('interproscan', [rec['ipr_accession']]) if rec.get('ipr_accession') else {}, rec.get('ipr_accession')),
        })
    for rec in ann.get('level3', []):
        items.append({
            'level': 'L3',
            'analysis': rec.get('analysis'),
            'signature_accession': rec.get('signature_accession'),
            'signature_description': rec.get('signature_description'),
            'interpro_accession': rec.get('ipr_accession'),
            'interpro_description': _ipr_desc_from_dict(_dict_entries('interproscan', [rec['ipr_accession']]) if rec.get('ipr_accession') else {}, rec.get('ipr_accession')),
        })
    return {
        'gene_id': key,
        'found': ann.get('found', False),
        'db_id': ann.get('db_id'),
        'protein_accessions': [],
        'level1': ann.get('level1', []),
        'level2': ann.get('level2', []),
        'level3': ann.get('level3', []),
        'ipr_evidence': ann.get('ipr_evidence', {}),
        'matches': items,
        'total_matches': len(items),
        'source': 'gene_annotation_v2',
        'missing_reason': ann.get('missing_reason'),
    }


def list_analyses() -> dict:
    """InterProScan 分析来源清单（三级分类）。"""
    analyses = []
    for source in INTERPROSCAN_ANALYSIS_SOURCES:
        level = _ipr_cfg.analysis_level(source)
        analyses.append({
            'analysis': source,
            'level': level,
            'level_name': _level_name(level),
            'class': _level_name(level),
            'class_key': level,
            'sources': [source],
        })
    return {
        'analyses': analyses,
        'classes': [
            {'level': meta[0], 'name': meta[1], 'keys': list(meta[2])}
            for meta in INTERPROSCAN_ANALYSIS_CLASSES
        ],
        'levels': [
            {'level': INTERPROSCAN_L1, 'name': _level_name(INTERPROSCAN_L1)},
            {'level': INTERPROSCAN_L2, 'name': _level_name(INTERPROSCAN_L2)},
            {'level': INTERPROSCAN_L3, 'name': _level_name(INTERPROSCAN_L3)},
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
    level_counts = {}
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                'SELECT s.name, COUNT(*) FROM annotation_entry ae '
                'JOIN annotation_source s ON s.id = ae.source_id '
                'GROUP BY s.name'
            )
            source_counts = {name: count for name, count in cursor.fetchall()}
            cursor.execute(
                "SELECT COALESCE(s.level, ''), COUNT(*) FROM annotation_entry ae "
                "JOIN annotation_source s ON s.id = ae.source_id "
                "WHERE s.level IN ('L1','L2','L3') "
                "GROUP BY s.level"
            )
            level_counts = {level: count for level, count in cursor.fetchall()}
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

    ipr_sources = [n for n in source_counts
                   if n in _ipr_cfg.SOURCE_LEVELS or n == INTERPROSCAN_SOURCE]
    return {
        'root': str(root),
        'debug_dir': str(debug),
        'configured': bool(str(root) and root.exists()),
        'stored': {
            'eggnog_entries': source_counts.get('eggnog', 0),
            'interproscan_entries': sum(source_counts.get(s, 0) for s in ipr_sources),
            'interproscan_l1_entries': level_counts.get(INTERPROSCAN_L1, 0),
            'interproscan_l2_entries': level_counts.get(INTERPROSCAN_L2, 0),
            'interproscan_l3_entries': level_counts.get(INTERPROSCAN_L3, 0),
            'all_sources': source_counts,
        },
        'dictionary': dictionary_info,
        'note': ('InterProScan 各成员库一行 annotation_source（pfam/cdd/...），'
                 '级别由 source.level 标注；entry 只存 accession；'
                 '描述来自 SQLite 字典；不存储坐标/Score/E-value/GO/Pathway。'),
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
        # 唯一键 (source_id, accession)：并发安全用 INSERT IGNORE + 回读
        if connection.vendor == 'mysql':
            cursor.execute(
                'INSERT IGNORE INTO annotation_entry (accession, source_id) '
                'VALUES (%s, %s)', [accession, source_id])
        else:
            cursor.execute(
                'INSERT INTO annotation_entry (accession, source_id) '
                'VALUES (%s, %s)', [accession, source_id])
        cursor.execute(
            'SELECT id FROM annotation_entry WHERE source_id = %s AND accession = %s',
            [source_id, accession])
        row = cursor.fetchone()
        return row[0] if row else None


def _ensure_entry_ids(source_id: int, accessions) -> dict:
    """批量版 _ensure_entry_id：返回 {accession: entry_id}（INSERT IGNORE + 回读）。"""
    uniq = sorted({a for a in accessions if a})
    result: dict = {}
    if not uniq:
        return result
    with connection.cursor() as cursor:
        for i in range(0, len(uniq), 500):
            chunk = uniq[i:i + 500]
            ph = ','.join(['%s'] * len(chunk))
            cursor.execute(
                f'SELECT accession, id FROM annotation_entry '
                f'WHERE source_id = %s AND accession IN ({ph})',
                [source_id, *chunk])
            found = {acc: int(eid) for acc, eid in cursor.fetchall()}
            missing = [a for a in chunk if a not in found]
            if missing:
                if connection.vendor == 'mysql':
                    sql = ('INSERT IGNORE INTO annotation_entry '
                           '(accession, source_id) VALUES (%s, %s)')
                else:
                    sql = ('INSERT INTO annotation_entry '
                           '(accession, source_id) VALUES (%s, %s)')
                cursor.executemany(sql, [(a, source_id) for a in missing])
                cursor.execute(
                    f'SELECT accession, id FROM annotation_entry '
                    f'WHERE source_id = %s AND accession IN ({ph})',
                    [source_id, *chunk])
                found = {acc: int(eid) for acc, eid in cursor.fetchall()}
            result.update(found)
    return result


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
    entry_cache = _ensure_entry_ids(
        source_id, {r[1] for r in rows if r[1]})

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


def _source_names_for(source: str) -> list[str]:
    """来源名 -> 实际涉及的 annotation_source.name 列表。

    interproscan 展开为「L1 的 interproscan + 全部成员库 source」。
    """
    source = (source or '').strip()
    if source == 'interproscan':
        return [_ipr_cfg.SOURCE_NAME] + sorted(_ipr_cfg.SOURCE_LEVELS)
    return [source] if source else []


def _source_ids_for_names(source_names) -> list[int]:
    names = [n for n in (source_names or []) if n]
    if not names:
        return []
    ids = []
    with connection.cursor() as cursor:
        for i in range(0, len(names), 500):
            chunk = names[i:i + 500]
            ph = ','.join(['%s'] * len(chunk))
            cursor.execute(
                f'SELECT id FROM annotation_source WHERE name IN ({ph})', chunk)
            ids.extend(int(r[0]) for r in cursor.fetchall())
    return ids


def _delete_v2_by_source_ids(source_ids: list[int], chunk: int = 20000) -> int:
    """按 source_id 删除 gene_annotation_v2 全部行（键集分页，避免大范围锁表）。

    生产库 read_timeout=60s，只按 id 主键分页扫描，不做 MIN/MAX/DISTINCT/COUNT。
    """
    if not source_ids:
        return 0
    wanted = set(source_ids)
    deleted = 0
    last_id = 0
    with connection.cursor() as cursor:
        while True:
            cursor.execute(
                'SELECT id, source_id FROM gene_annotation_v2 '
                'WHERE id > %s ORDER BY id LIMIT %s', [last_id, chunk])
            rows = cursor.fetchall()
            if not rows:
                break
            last_id = int(rows[-1][0])
            ids = [int(r[0]) for r in rows if int(r[1]) in wanted]
            if not ids:
                continue
            for i in range(0, len(ids), 5000):
                sub = ids[i:i + 5000]
                ph = ','.join(['%s'] * len(sub))
                cursor.execute(
                    f'DELETE FROM gene_annotation_v2 WHERE id IN ({ph})', sub)
                deleted += cursor.rowcount
    return deleted


def _delete_v2_by_gene_ids(gene_ids: list[int], source_ids: list[int]) -> int:
    """按 (source_id, gene_id) 删除 v2 行（单物种重建）。"""
    if not gene_ids or not source_ids:
        return 0
    deleted = 0
    ph_src = ','.join(['%s'] * len(source_ids))
    with connection.cursor() as cursor:
        for i in range(0, len(gene_ids), 5000):
            chunk = gene_ids[i:i + 5000]
            ph = ','.join(['%s'] * len(chunk))
            cursor.execute(
                f'DELETE FROM gene_annotation_v2 WHERE source_id IN ({ph_src}) '
                f'AND gene_id IN ({ph})', [*source_ids, *chunk])
            deleted += cursor.rowcount
    return deleted


def delete_annotation_entries(source_names) -> int:
    """删除指定来源的 annotation_entry（v2 行清空后调用，entry 由导入重建）。"""
    source_ids = _source_ids_for_names(source_names)
    if not source_ids:
        return 0
    deleted = 0
    ph = ','.join(['%s'] * len(source_ids))
    with connection.cursor() as cursor:
        cursor.execute(
            f'DELETE FROM annotation_entry WHERE source_id IN ({ph})', source_ids)
        deleted = cursor.rowcount
    return deleted


def reset_annotation_rows(source_names, species_name: str | None = None) -> int:
    """清空指定来源的 v2 旧行（可限定单物种）。

    - species_name 给定：只删该物种基因的行（逐基因组重建用）；
    - species_name 为 None：删该来源的全部行（全局存量治理）。
    """
    source_ids = _source_ids_for_names(source_names)
    if not source_ids:
        return 0
    if species_name:
        from CottonOGD.models import GeneMaster

        genome_id, _ = _species_genome_id(species_name)
        if genome_id is None:
            logger.warning('reset skipped: species %s not found', species_name)
            return 0
        gene_ids = list(
            GeneMaster.objects.filter(genome_id=genome_id)
            .values_list('id', flat=True))
        return _delete_v2_by_gene_ids(gene_ids, source_ids)
    return _delete_v2_by_source_ids(source_ids)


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


def _pick_eggnog_og(eggnog_ogs: str, max_annot_lvl: str) -> str | None:
    """按 max_annot_lvl 的 taxid 从 eggNOG_OGs 中选唯一最佳 OG。

    max_annot_lvl 形如 "35493|Streptophyta"，taxid 为首段数字。
    eggNOG_OGs 形如 "KOG1362@1|root,KOG1362@2759|Eukaryota,37JCY@33090|Viridiplantae,3GCF3@35493|Streptophyta"。
    返回匹配该 taxid 的 OG id；若无匹配或任一为空，返回 None（调用方再退回首个 OG）。
    """
    if not eggnog_ogs or not max_annot_lvl:
        return None
    taxid = str(max_annot_lvl).split('|')[0].strip()
    if not taxid:
        return None
    target = '@' + taxid + '|'
    for part in str(eggnog_ogs).split(','):
        part = part.strip()
        if target in part:
            og = part.split('@')[0].strip()
            if og and og != '-':
                return og
    # fallback: 以 @taxid 结尾
    target_end = '@' + taxid
    for part in str(eggnog_ogs).split(','):
        part = part.strip()
        if part.endswith(target_end):
            og = part.split('@')[0].strip()
            if og and og != '-':
                return og
    return None


def _parse_rows(path) -> list:
    content = Path(path).read_text(encoding='utf-8', errors='replace')
    return content


def import_functional_annotation(species_name: str,
                                 source: str = 'eggnog',
                                 *, reset: bool = False,
                                 dry_run: bool = False) -> dict:
    """解析某物种某来源的功能注释并写入统一存储（v2 + annotation_entry）。

    描述性字段不落 MySQL，由 SQLite 字典按 accession 提供；原始文件保留。
    - eggNOG: 逐基因组产物（eggnog.tsv / emapper.annotations）-> 每基因一条最佳 OG；
      extra 仅存 query/seed_ortholog/eggNOG_OGs（文本，只存储不参与逻辑）。
    - UniProt: Final_Annotation.tsv -> 每条命中一行 v2（evalue/score 落专用列，
      extra 仅存 query）；一个基因可保留多条命中。
    - InterProScan: 逐行 -> L1(IPR)/L2/L3 三级 v2（extra 只存 {"ipr": ...}）。
    返回 {source, species, file_count, rows_inserted, skipped_unmapped, protein_ids}
    """
    source = (source or '').strip()
    if source not in WORKFILE_SOURCES:
        raise ValueError('source must be one of %s' % (WORKFILE_SOURCES,))
    species_name = (species_name or '').strip()
    file_count = rows_inserted = skipped = 0
    protein_ids: list[str] = []

    # 按基因组过滤（避免跨基因组同名 geneid 串写）；物种名在库中不存在时
    # 退回不带过滤，保持与旧行为一致（只是可能张冠李戴，不会 0 命中）。
    genome_id, matched_species = _species_genome_id(species_name)
    if genome_id is None and species_name:
        logger.warning(
            'species %s not found in species table; gene mapping '
            'will not be restricted to one genome', species_name)

    # 重建前先清掉该物种该来源的旧行（幂等重跑不残留旧注释）
    if reset and not dry_run:
        removed = reset_annotation_rows(_source_names_for(source),
                                        species_name=species_name or None)
        logger.info('reset %s rows for %s: %s', source, species_name, removed)

    if source == 'eggnog':
        path = find_workfile_file('eggnog', species_name) \
            or find_emapper_annotations(species_name)
        if path is None:
            logger.warning('eggnog annotations not found for %s', species_name)
            return {'source': 'eggnog', 'species': species_name,
                    'file_count': 0, 'rows_inserted': 0,
                    'skipped_unmapped': 0, 'protein_ids': []}
        file_count = 1
        records = parse_emapper_annotations(
            Path(path).read_text(encoding='utf-8', errors='replace'))
        id_map = _resolve_genes_bulk(
            [r.get('query') for r in records if r.get('query')], genome_id)
        v2_rows = []
        for rec in records:
            query = rec.get('query')
            if not query:
                continue
            geneid, db_id = id_map.get(query) or (None, None)
            if db_id is None:
                skipped += 1
                continue
            protein_ids.append(query)
            # slim extra：seed_ortholog / eggNOG_OGs 仅存储（不参与查询逻辑），
            # query 用于溯源；空值不写入。evalue/score/hit_rank 不再存储。
            extra = {
                'query': query,
                'seed_ortholog': rec.get('seed_ortholog'),
                'eggNOG_OGs': rec.get('eggnog_ogs'),
            }
            extra = {k: v for k, v in extra.items() if v}
            # 只写入 max_annot_lvl 指定层级对应的唯一 OG
            best_og = _pick_eggnog_og(rec.get('eggnog_ogs'), rec.get('max_annot_lvl'))
            if best_og is None:
                # 回退：取首个有效 OG
                ogs = _eggnog_og_ids(rec.get('eggnog_ogs'))
                best_og = ogs[0] if ogs else None
            if best_og:
                v2_rows.append((db_id, best_og, None, None, None, extra))
        rows_inserted = 0 if dry_run else _write_v2_rows('eggnog', v2_rows)
        return {'source': 'eggnog', 'species': species_name,
                'file_count': file_count, 'rows_inserted': rows_inserted,
                'skipped_unmapped': skipped, 'protein_ids': protein_ids,
                'file': str(path)}

    if source == 'uniprot':
        path = find_workfile_file('uniprot', species_name)
        if path is None:
            logger.warning('uniprot annotation not found for %s', species_name)
            return {'source': 'uniprot', 'species': species_name,
                    'file_count': 0, 'rows_inserted': 0,
                    'skipped_unmapped': 0, 'protein_ids': []}
        file_count = 1
        content = Path(path).read_text(encoding='utf-8', errors='replace')
        # m8 无表头且每基因只有一条 best hit；Final_Annotation.tsv 表头完整。
        records = parse_uniprot_m8(content) if path.name == 'best_hits.m8' \
            else parse_uniprot_tsv(content)
        id_map = _resolve_genes_bulk(
            [r.get('query') for r in records if r.get('query')], genome_id)
        v2_rows = []
        ranks: dict[int, int] = {}
        for rec in records:
            query = rec.get('query')
            if not query:
                continue
            geneid, db_id = id_map.get(query) or (None, None)
            if db_id is None:
                skipped += 1
                continue
            protein_ids.append(query)
            ranks[db_id] = ranks.get(db_id, 0) + 1
            # 描述走 SQLite 字典；v2 只存关系 + E-value/Identity/命中序号
            v2_rows.append((db_id, rec['accession'], rec.get('evalue'),
                            rec.get('identity'), ranks[db_id],
                            {'query': query}))
        rows_inserted = 0 if dry_run else _write_v2_rows('uniprot', v2_rows)
        return {'source': 'uniprot', 'species': species_name,
                'file_count': file_count, 'rows_inserted': rows_inserted,
                'skipped_unmapped': skipped, 'protein_ids': protein_ids,
                'file': str(path)}

    # InterProScan（三级体系：L1/L2/L3，source 标注；描述走 SQLite 字典）
    from CottonOGD.server.annotations.interproscan import (
        process_records,
    )
    tsv_path = find_workfile_file('interproscan', species_name) \
        or find_inspr_tsv(species_name)
    if tsv_path is None:
        logger.warning('inspr tsv not found for %s', species_name)
        return {'source': 'interproscan', 'species': species_name,
                'file_count': 0, 'rows_inserted': 0,
                'skipped_unmapped': 0, 'protein_ids': [],
                'l1_rows': 0, 'l2_rows': 0, 'l3_rows': 0}
    file_count = 1
    records = parse_interproscan_tsv_tiered(
        Path(tsv_path).read_text(encoding='utf-8', errors='replace'))

    # protein_accession -> genemaster.id（批量解析）
    gene_id_map = {}
    id_map = _resolve_genes_bulk(
        {r['protein_accession'] for r in records}, genome_id)
    for key in {r['protein_accession'] for r in records}:
        _geneid, db_id = id_map.get(key) or (None, None)
        if db_id is None:
            skipped += 1
            continue
        gene_id_map[key] = db_id

    replace_ids = set(gene_id_map.values())
    if dry_run:
        stats = {'l1_rows': 0, 'l2_rows': 0, 'l3_rows': 0,
                 'l1_entries': 0, 'l2_entries': 0, 'l3_entries': 0}
    else:
        stats = process_records(records, gene_id_map=gene_id_map,
                                replace_gene_ids=replace_ids)
    rows_inserted = stats['l1_rows'] + stats['l2_rows'] + stats['l3_rows']
    protein_ids = list(gene_id_map.keys())
    return {'source': 'interproscan', 'species': species_name,
            'file_count': file_count, 'rows_inserted': rows_inserted,
            'skipped_unmapped': skipped, 'protein_ids': protein_ids,
            'file': str(tsv_path),
            'l1_rows': stats['l1_rows'], 'l2_rows': stats['l2_rows'],
            'l3_rows': stats['l3_rows'],
            'l1_entries': stats['l1_entries'], 'l2_entries': stats['l2_entries'],
            'l3_entries': stats['l3_entries']}
