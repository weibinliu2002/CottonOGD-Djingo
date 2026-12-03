"""InterProScan 数据库分级映射（配置化，不在解析函数里硬编码判断）。

spec v1.0.0 三级体系：
- L1：基因整体功能（InterPro IPR）
- L2：功能结构域/蛋白家族/保守位点/指纹
- L3：结构分类/辅助预测

GO/Pathway/KEGG 完全排除；坐标/Score/E-value 不存储。
"""
from __future__ import annotations

# ---------------------------------------------------------------------------
# 级别常量（同时作为 annotation_source.name 写入数据库，满足“source 里标注”）
# ---------------------------------------------------------------------------
LEVEL_L1 = 'interpro_l1'
LEVEL_L2 = 'interpro_l2'
LEVEL_L3 = 'interpro_l3'

SOURCE_L1 = LEVEL_L1
SOURCE_L2 = LEVEL_L2
SOURCE_L3 = LEVEL_L3
LEVEL_SOURCES = (SOURCE_L1, SOURCE_L2, SOURCE_L3)

# 历史来源名（兼容读取，不再作为新写入目标）
LEGACY_SOURCES = ('interproscan', 'domain')
ALL_READ_SOURCES = (*LEVEL_SOURCES, *LEGACY_SOURCES)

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


def is_l2(analysis: str) -> bool:
    return analysis_level(analysis) == LEVEL_L2


def is_l3(analysis: str) -> bool:
    return analysis_level(analysis) == LEVEL_L3
