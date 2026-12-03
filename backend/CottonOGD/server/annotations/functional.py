"""eggNOG-mapper / InterProScan 功能注释（纯数据/解析层，无 HTTP 依赖）。

统一存储架构（不新增表；source 分级标注；表只存关系，描述走 SQLite 字典）：
- ``annotation_source``：InterProScan 新写入按三级标注为
  ``interpro_l1``（基因整体功能/IPR）、``interpro_l2``（域/家族/位点/指纹）、
  ``interpro_l3``（结构分类/辅助预测）；历史 ``interproscan/domain`` 兼容读取。
- ``gene_annotation_v2``：gene_id + annotation_entry_id + source_id + extra。
  InterProScan extra 仅保留关联关系 ``{"ipr":"IPR..."}``（有 IPR 时），
  **不存储** Start/End/Score/E-value/GO/Pathway。
- ``annotation_entry``：source + accession + category 唯一语义；L2/L3 的
  accession=Signature ID、category=Analysis；L1 的 accession=IPR ID、
  category='interpro'。name/description 不作为权威存储，由字典补全。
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
# InterProScan 三级 source（新写入）；历史 interproscan/domain 兼容读取
INTERPROSCAN_L1 = 'interpro_l1'
INTERPROSCAN_L2 = 'interpro_l2'
INTERPROSCAN_L3 = 'interpro_l3'
INTERPROSCAN_LEVEL_SOURCES = (INTERPROSCAN_L1, INTERPROSCAN_L2, INTERPROSCAN_L3)
INTERPROSCAN_LEGACY_SOURCES = ('interproscan', 'domain')
INTERPROSCAN_SOURCE_NAMES = (*INTERPROSCAN_LEVEL_SOURCES, *INTERPROSCAN_LEGACY_SOURCES)
# v2 来源名 -> SQLite 字典 source
_DICT_SOURCE = {
    'eggnog': 'eggnog',
    'interproscan': 'interproscan',
    'domain': 'interproscan',
    INTERPROSCAN_L1: 'interproscan',
    INTERPROSCAN_L2: 'interproscan',
    INTERPROSCAN_L3: 'interproscan',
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
    """
    records = []
    for line in content.splitlines():
        if not line or line.lstrip().startswith('#'):
            continue  # 文件头注释 + 表头行
        parts = line.split('\t')
        row = {
            col: (parts[idx] if idx < len(parts) else '')
            for col, idx in EGGNOG_KEEP_FIELDS
        }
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


def _v2_rows_tiered(db_id, source_names=INTERPROSCAN_SOURCE_NAMES):
    """查询某基因的 InterProScan v2 行，携带 source_name 与 entry.category。

    返回 [(accession, extra, source_name, category, entry_id), ...]
    """
    if db_id is None or not source_names:
        return []
    ph = ','.join(['%s'] * len(source_names))
    sql = (
        'SELECT ae.accession, ge.extra, s.name AS source_name, '
        'ae.category, ae.id AS entry_id '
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


def _level_for_source(source_name: str, category: str | None, analysis: str | None) -> str:
    if source_name in (INTERPROSCAN_L1, INTERPROSCAN_L2, INTERPROSCAN_L3):
        return source_name
    # legacy interproscan/domain: 按 analysis 分类
    if analysis:
        return _ipr_cfg.analysis_level(analysis)
    if category and category.lower() == 'interpro':
        return INTERPROSCAN_L1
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
    for acc, extra, _src, _cat, _eid in rows:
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

    for acc, extra, src, category, _eid in rows:
        ex = _parse_extra(extra)
        analysis = ex.get('database') or ex.get('analysis') or category or src
        sig_desc = (dict_entries.get(acc) or {}).get('description') \
            or (dict_entries.get(acc) or {}).get('name') \
            or ex.get('signature_description') or ex.get('ipr_desc')
        ipr = _norm_source_ipr(ex.get('ipr') or ex.get('ipr_id') or ex.get('interpro_accession'))
        ipr_desc = _ipr_desc_from_dict(dict_entries, ipr) or ex.get('ipr_desc') or ex.get('interpro_description')

        level = _level_for_source(src, category, analysis)

        if level == INTERPROSCAN_L1 or (src in INTERPROSCAN_LEGACY_SOURCES and ipr and acc == ipr):
            # L1 记录：来自 L1 source，或 legacy 中 accession 本身是 IPR
            ipr_acc = ipr or (acc if str(acc).upper().startswith('IPR') else None)
            if not ipr_acc:
                # legacy 行无 IPR 不能升为 L1
                pass
            else:
                if ipr_acc not in l1_map:
                    l1_map[ipr_acc] = {
                        'gene_id': geneid,
                        'ipr_accession': ipr_acc,
                        'interpro_description': ipr_desc or sig_desc,
                    }
                elif not l1_map[ipr_acc]['interpro_description'] and (ipr_desc or sig_desc):
                    l1_map[ipr_acc]['interpro_description'] = ipr_desc or sig_desc
                # legacy L1 行本身不作为 L2/L3 证据
                if src in INTERPROSCAN_LEVEL_SOURCES:
                    continue
                # legacy 行若同时携带 signature 信息，继续作为证据处理
                if not analysis or not acc or str(acc).upper().startswith('IPR'):
                    continue

        if level == INTERPROSCAN_L1 and src in INTERPROSCAN_LEVEL_SOURCES:
            continue

        # legacy 行：也可能贡献 L1（有 ipr）
        if src in INTERPROSCAN_LEGACY_SOURCES and ipr:
            if ipr not in l1_map:
                l1_map[ipr] = {
                    'gene_id': geneid,
                    'ipr_accession': ipr,
                    'interpro_description': ipr_desc,
                }
            elif not l1_map[ipr]['interpro_description'] and ipr_desc:
                l1_map[ipr]['interpro_description'] = ipr_desc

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

    ipr_sources = (INTERPROSCAN_L1, INTERPROSCAN_L2, INTERPROSCAN_L3,
                   'interproscan', 'domain')
    return {
        'root': str(root),
        'debug_dir': str(debug),
        'configured': bool(str(root) and root.exists()),
        'stored': {
            'eggnog_entries': source_counts.get('eggnog', 0),
            'interproscan_entries': sum(source_counts.get(s, 0) for s in ipr_sources),
            'interproscan_l1_entries': source_counts.get(INTERPROSCAN_L1, 0),
            'interproscan_l2_entries': source_counts.get(INTERPROSCAN_L2, 0),
            'interproscan_l3_entries': source_counts.get(INTERPROSCAN_L3, 0),
            'all_sources': source_counts,
        },
        'dictionary': dictionary_info,
        'note': ('InterProScan 采用三级 source(interpro_l1/l2/l3) 存关系，'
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
                                 source: str = 'eggnog') -> dict:
    """解析某物种某来源的功能注释并写入统一存储（v2 + annotation_entry）。

    描述性字段不落 MySQL，由 SQLite 字典按 accession 提供；原始文件保留。
    - eggNOG: emapper.annotations -> 每条 OG 一行 slim v2；
      extra 仅存 query/seed_ortholog/eggNOG_OGs（文本，只存储不参与逻辑），
      不再写 evalue/score/hit_rank（描述/分类由 eggnog 字典提供）。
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
        rows_inserted = _write_v2_rows('eggnog', v2_rows)
        return {'source': 'eggnog', 'species': species_name,
                'file_count': file_count, 'rows_inserted': rows_inserted,
                'skipped_unmapped': skipped, 'protein_ids': protein_ids}

    # InterProScan（三级体系：L1/L2/L3，source 标注；描述走 SQLite 字典）
    from CottonOGD.server.annotations.interproscan import (
        process_records,
    )
    tsv_path = find_inspr_tsv(species_name)
    if tsv_path is None:
        logger.warning('inspr tsv not found for %s', species_name)
        return {'source': 'interproscan', 'species': species_name,
                'file_count': 0, 'rows_inserted': 0,
                'skipped_unmapped': 0, 'protein_ids': [],
                'l1_rows': 0, 'l2_rows': 0, 'l3_rows': 0}
    file_count = 1
    records = parse_interproscan_tsv_tiered(
        Path(tsv_path).read_text(encoding='utf-8', errors='replace'))

    # protein_accession -> genemaster.id
    gene_id_map = {}
    unique_keys = list({r['protein_accession'] for r in records})
    from CottonOGD.models import GeneMaster
    for key in unique_keys:
        geneid, db_id = _resolve_gene(key)
        if db_id is None:
            skipped += 1
            continue
        gene_id_map[key] = db_id

    replace_ids = set(gene_id_map.values())
    stats = process_records(records, gene_id_map=gene_id_map,
                            replace_gene_ids=replace_ids)
    rows_inserted = stats['l1_rows'] + stats['l2_rows'] + stats['l3_rows']
    protein_ids = list(gene_id_map.keys())
    return {'source': 'interproscan', 'species': species_name,
            'file_count': file_count, 'rows_inserted': rows_inserted,
            'skipped_unmapped': skipped, 'protein_ids': protein_ids,
            'l1_rows': stats['l1_rows'], 'l2_rows': stats['l2_rows'],
            'l3_rows': stats['l3_rows'],
            'l1_entries': stats['l1_entries'], 'l2_entries': stats['l2_entries'],
            'l3_entries': stats['l3_entries']}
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
