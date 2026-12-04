"""InterProScan 数据库分级映射（配置化，不在解析函数里硬编码判断）。

spec v1.0.0 三级体系：
- L1：基因整体功能（InterPro IPR）
- L2：功能结构域/蛋白家族/保守位点/指纹
- L3：结构分类/辅助预测

存储方案（用户确认版）：
- 每个 InterProScan 成员库对应一行 annotation_source（pfam/cdd/smart/...），
  级别由 annotation_source.level 标注；
- L1（IPR）统一放在 annotation_source='interproscan'，其 level='L1'；
- annotation_entry 只存 accession + source_id（描述走 SQLite 字典）。

GO/Pathway/KEGG 完全排除；坐标/Score/E-value 不存储。
"""
from __future__ import annotations

# ---------------------------------------------------------------------------
# 级别常量
# ---------------------------------------------------------------------------
LEVEL_L1 = 'L1'
LEVEL_L2 = 'L2'
LEVEL_L3 = 'L3'

# L1（IPR）所在的 source 名
SOURCE_NAME = 'interproscan'
LEVELS = (LEVEL_L1, LEVEL_L2, LEVEL_L3)

# 历史来源名（已退役，不再读取：'domain'=旧统一导入，'unifire'=旧功能注释，
# 'interpro_l1/l2/l3'=上一版分级方案遗留）
RETIRED_SOURCES = ('domain', 'unifire', 'interpro_l1', 'interpro_l2', 'interpro_l3')

# ---------------------------------------------------------------------------
# Analysis -> (source_name, level)
# source_name 复用既有 annotation_source 行（pfam/cdd/smart/...）；
# 尚未存在的成员库按需新建同名 source 行并标注 level。
# ---------------------------------------------------------------------------
# InterProScan 6 成员库命名：source 名直接用 IPS6 官方成员库名（与 inspr6.tsv
# 的 database 列一致），IPS5 的 TIGRFAMs / Gene3D 等旧名不再作为 source 名。
ANALYSIS_SOURCE_MAP: dict[str, tuple[str, str]] = {
    # L1：InterPro 整体功能
    'interpro': (SOURCE_NAME, LEVEL_L1),
    # L2：结构域/家族/位点/指纹
    'pfam': ('Pfam', LEVEL_L2),
    'smart': ('SMART', LEVEL_L2),
    'cdd': ('CDD', LEVEL_L2),
    'panther': ('PANTHER', LEVEL_L2),
    'prositepatterns': ('PROSITE patterns', LEVEL_L2),
    'prositeprofiles': ('PROSITE profiles', LEVEL_L2),
    'prosite': ('PROSITE patterns', LEVEL_L2),  # 泛称兜底
    'prints': ('PRINTS', LEVEL_L2),
    'pirsf': ('PIRSF', LEVEL_L2),
    'ncbifam': ('NCBIFAM', LEVEL_L2),
    'tigrfams': ('NCBIFAM', LEVEL_L2),  # IPS5 兼容别名
    'sfld': ('SFLD', LEVEL_L2),
    'hamap': ('HAMAP', LEVEL_L2),
    'funfam': ('FunFam', LEVEL_L2),
    'pirsr': ('PIRSR', LEVEL_L2),
    # L3：结构分类/辅助预测
    'cathgene3d': ('CATH-Gene3D', LEVEL_L3),
    'gene3d': ('CATH-Gene3D', LEVEL_L3),  # IPS5 兼容别名
    'superfamily': ('SUPERFAMILY', LEVEL_L3),
    'mobidblite': ('MobiDB-lite', LEVEL_L3),
    'coils': ('COILS', LEVEL_L3),
    'signalp': ('SignalP', LEVEL_L3),
    'tmhmm': ('TMHMM', LEVEL_L3),
    'deeptmhmm': ('TMHMM', LEVEL_L3),
    'tmbed': ('TMHMM', LEVEL_L3),
    'antifam': ('AntiFam', LEVEL_L3),
    'phobius': ('Phobius', LEVEL_L3),
}

# source_name -> level（新建 source 行时使用）
SOURCE_LEVELS: dict[str, str] = {
    src: lvl for _a, (src, lvl) in ANALYSIS_SOURCE_MAP.items()
}

# ---------------------------------------------------------------------------
# Analysis -> (level, subtype) 配置映射
# key 为归一化后的 analysis（小写、去空白/下划线/连字符）
# ---------------------------------------------------------------------------
_ANALYSIS_MAP: dict[str, tuple[str, str]] = {}


def _reg(level: str, subtype: str, *names: str) -> None:
    for name in names:
        _ANALYSIS_MAP[_norm(name)] = (level, subtype)


def _norm(text: str) -> str:
    return ''.join(ch for ch in str(text or '').strip().lower()
                   if ch.isalnum())


# 二级：蛋白结构域识别
_reg(LEVEL_L2, 'domain', 'Pfam', 'SMART', 'CDD')
# 二级：蛋白家族识别
_reg(LEVEL_L2, 'family', 'PANTHER')
# 二级：保守功能位点及模式识别
_reg(LEVEL_L2, 'site_profile', 'PROSITE profiles', 'PROSITEprofiles', 'ProSiteProfiles')
_reg(LEVEL_L2, 'site_pattern', 'PROSITE patterns', 'PROSITEpatterns', 'ProSitePatterns')
# 二级：蛋白家族指纹识别
_reg(LEVEL_L2, 'fingerprint', 'PRINTS')

# 三级：蛋白结构分类
_reg(LEVEL_L3, 'structure', 'CATH-Gene3D', 'GENE3D', 'SUPERFAMILY')
# 三级：蛋白无序区域预测
_reg(LEVEL_L3, 'disorder', 'MobiDBLite', 'MobiDB-lite', 'mobidb_lite')

# 其他实际存在但 spec 未显式列入的 InterProScan 数据库：
# 按生物学用途归类（不丢弃）。这些不会进入 L1；保留为 L2/L3 证据。
# 蛋白家族/域类 -> L2
_reg(LEVEL_L2, 'family', 'PIRSF', 'NCBIfam', 'NCBIFAM', 'SFLD', 'HAMAP')
_reg(LEVEL_L2, 'site', 'PIRSR')
_reg(LEVEL_L2, 'family', 'FunFam')
# 预测/特征/质控类 -> L3（辅助证据）
_reg(LEVEL_L3, 'feature', 'Coils', 'COILS', 'Phobius', 'SignalP_EUK',
     'SignalP_GRAM_NEGATIVE', 'SignalP_GRAM_POSITIVE', 'TMHMM')
_reg(LEVEL_L3, 'qc', 'AntiFam', 'ANTIFAM')

# 用于测试/文档的显式清单（spec 重点数据库）
SPEC_L2_ANALYSES = ('Pfam', 'SMART', 'CDD', 'PANTHER',
                    'PROSITE profiles', 'PROSITE patterns', 'PRINTS')
SPEC_L3_ANALYSES = ('CATH-Gene3D', 'SUPERFAMILY', 'MobiDB-lite')


def classify_analysis(analysis: str) -> tuple[str, str]:
    """返回 (level, subtype)。未知 analysis 默认归 L3 evidence，不丢数据。"""
    raw = str(analysis or '').strip()
    if not raw:
        return LEVEL_L3, 'unknown'
    key = _norm(raw)
    hit = _ANALYSIS_MAP.get(key)
    if hit:
        return hit
    # 模糊兜底：处理 ProSiteProfiles/ProSitePatterns 等变体
    if 'prositeprofile' in key:
        return LEVEL_L2, 'site_profile'
    if 'prositepattern' in key:
        return LEVEL_L2, 'site_pattern'
    if 'mobidb' in key:
        return LEVEL_L3, 'disorder'
    if 'gene3d' in key or key.startswith('g3dsa'):
        return LEVEL_L3, 'structure'
    if 'superfamily' in key or key.startswith('ssf'):
        return LEVEL_L3, 'structure'
    return LEVEL_L3, 'other'


def analysis_level(analysis: str) -> str:
    return classify_analysis(analysis)[0]


def analysis_source(analysis: str) -> tuple[str, str]:
    """返回 (source_name, level)；未知 analysis 落到兜底 source。

    兜底 source 名取 analysis 归一化后的字符串（小写、仅字母数字、'-'），
    由调用方按 SOURCE_LEVELS/级别规则建行并标 level。
    """
    key = _norm(analysis)
    hit = ANALYSIS_SOURCE_MAP.get(key)
    if hit:
        return hit
    # 变体兜底：ProSiteProfiles / ProSitePatterns 等
    if 'prositeprofile' in key:
        return ANALYSIS_SOURCE_MAP['prositeprofiles']
    if 'prositepattern' in key:
        return ANALYSIS_SOURCE_MAP['prositepatterns']
    if 'mobidb' in key:
        return ANALYSIS_SOURCE_MAP['mobidblite']
    if 'gene3d' in key or key.startswith('g3dsa'):
        return ANALYSIS_SOURCE_MAP['cathgene3d']
    if 'superfamily' in key or key.startswith('ssf'):
        return ANALYSIS_SOURCE_MAP['superfamily']
    if 'signalp' in key:
        return ANALYSIS_SOURCE_MAP['signalp']
    # 未知 analysis：L3 证据，source 名沿用原始成员库名（与 tsv database 列一致）
    return (str(analysis or '').strip() or 'interproscan-other', LEVEL_L3)


# source_name -> 展示用成员库名（API 的 analysis 字段）
SOURCE_DISPLAY_NAMES: dict[str, str] = {
    'interproscan': 'InterPro',
    'Pfam': 'Pfam',
    'SMART': 'SMART',
    'CDD': 'CDD',
    'PANTHER': 'PANTHER',
    'PROSITE patterns': 'PROSITE patterns',
    'PROSITE profiles': 'PROSITE profiles',
    'PRINTS': 'PRINTS',
    'PIRSF': 'PIRSF',
    'PIRSR': 'PIRSR',
    'NCBIFAM': 'NCBIFAM',
    'SFLD': 'SFLD',
    'HAMAP': 'HAMAP',
    'FunFam': 'FunFam',
    'CATH-Gene3D': 'CATH-Gene3D',
    'SUPERFAMILY': 'SUPERFAMILY',
    'MobiDB-lite': 'MobiDB-lite',
    'COILS': 'COILS',
    'SignalP': 'SignalP',
    'TMHMM': 'TMHMM',
    'AntiFam': 'AntiFam',
    'Phobius': 'Phobius',
}

# source_name -> 描述（InterProScan 6 成员库官方名；IPS5 的
# TIGRFAMs/NCBIfam、Gene3D/CATH-Gene3D 等旧名不再使用）
SOURCE_DESCRIPTIONS: dict[str, str] = {
    'interproscan': (
        'InterProScan 6 整合注释：L1=InterPro（IPR）整体功能，'
        'L2=成员库结构域/家族/保守位点/指纹，L3=结构分类/辅助预测'
    ),
    'Pfam': 'Pfam protein family database（InterProScan 6 成员库）',
    'SMART': 'SMART protein domain database（InterProScan 6 成员库）',
    'CDD': 'Conserved Domain Database（InterProScan 6 成员库）',
    'PANTHER': 'PANTHER protein classification system（InterProScan 6 成员库）',
    'PROSITE patterns': 'PROSITE patterns 保守位点模式（InterProScan 6 成员库）',
    'PROSITE profiles': 'PROSITE profiles 保守位点轮廓（InterProScan 6 成员库）',
    'PRINTS': 'PRINTS protein fingerprint database（InterProScan 6 成员库）',
    'PIRSF': 'PIR SuperFamily（InterProScan 6 成员库）',
    'PIRSR': 'PIRSR（InterProScan 6 成员库）',
    'NCBIFAM': 'NCBIfam protein families（InterProScan 6 成员库，IPS5 名 TIGRFAMs）',
    'SFLD': 'SFLD protein families（InterProScan 6 成员库）',
    'HAMAP': 'High-quality Automated and Manual Annotation of Proteins（InterProScan 6 成员库）',
    'FunFam': 'FunFam functional families（InterProScan 6 成员库）',
    'CATH-Gene3D': 'CATH-Gene3D structural classification（InterProScan 6 成员库，IPS5 名 Gene3D）',
    'SUPERFAMILY': 'SUPERFAMILY database（InterProScan 6 成员库）',
    'MobiDB-lite': 'MobiDB-lite（InterProScan 6 成员库）',
    'COILS': 'Coils 螺旋线圈结构预测（InterProScan 6 成员库）',
    'SignalP': 'SignalP 信号肽预测（InterProScan 6 成员库）',
    'TMHMM': 'TMHMM 跨膜结构预测（InterProScan 6 成员库）',
    'AntiFam': 'AntiFam 假基因/伪蛋白识别（InterProScan 6 成员库）',
    'Phobius': 'Phobius（InterProScan 6 成员库）',
}


def _norm_key(text: str) -> str:
    """source 名归一化：小写 + 只保留字母数字（'CATH-Gene3D'/'cathgene3d' 视为同名）。"""
    return ''.join(ch for ch in str(text or '').strip().lower() if ch.isalnum())


_DISPLAY_BY_KEY = {_norm_key(k): v for k, v in SOURCE_DISPLAY_NAMES.items()}
_LEVELS_BY_KEY = {_norm_key(k): v for k, v in SOURCE_LEVELS.items()}


def source_display_name(source_name: str) -> str:
    """source 行名 -> 成员库展示名；未登记的原样返回。

    source 名使用 IPS6 官方大小写（如 'CATH-Gene3D'），查找时大小写/连字符不敏感。
    """
    key = str(source_name or '').strip()
    if key in SOURCE_DISPLAY_NAMES:
        return SOURCE_DISPLAY_NAMES[key]
    return _DISPLAY_BY_KEY.get(_norm_key(key), source_name)


def source_level(source_name: str) -> str:
    """source 行应标注的级别；未知 source 返回 None（非 InterProScan 系）。"""
    key = str(source_name or '').strip()
    if key in SOURCE_LEVELS:
        return SOURCE_LEVELS[key]
    return _LEVELS_BY_KEY.get(_norm_key(key))


def is_l2(analysis: str) -> bool:
    return analysis_level(analysis) == LEVEL_L2


def is_l3(analysis: str) -> bool:
    return analysis_level(analysis) == LEVEL_L3
