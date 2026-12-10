"""InterProScan 三级注释流水线（解析/分类/去重/关联/存储）。

对外稳定入口见本包 __all__；HTTP/ORM 细节不在此层泄漏。
"""
from .config import (
    LEVEL_L1, LEVEL_L2, LEVEL_L3,
    SOURCE_NAME, LEVELS, SOURCE_LEVELS, SOURCE_DISPLAY_NAMES,
    classify_analysis, analysis_level, analysis_source, source_level,
    source_display_name,
)
from .parser import parse_tsv, parse_tsv_file, normalize_value
from .pipeline import build_tiers, store_tiers, process_tsv, process_records

__all__ = [
    'LEVEL_L1', 'LEVEL_L2', 'LEVEL_L3',
    'SOURCE_NAME', 'LEVELS', 'SOURCE_LEVELS', 'SOURCE_DISPLAY_NAMES',
    'classify_analysis', 'analysis_level', 'analysis_source', 'source_level',
    'source_display_name',
    'parse_tsv', 'parse_tsv_file', 'normalize_value',
    'build_tiers', 'store_tiers', 'process_tsv', 'process_records',
]
