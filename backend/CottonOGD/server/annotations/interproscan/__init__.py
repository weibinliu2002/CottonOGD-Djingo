"""InterProScan 三级注释流水线（解析/分类/去重/关联/存储）。

对外稳定入口见本包 __all__；HTTP/ORM 细节不在此层泄漏。
"""
from .config import (
    LEVEL_L1, LEVEL_L2, LEVEL_L3,
    SOURCE_L1, SOURCE_L2, SOURCE_L3, LEVEL_SOURCES,
    classify_analysis, analysis_level,
)
from .parser import parse_tsv, parse_tsv_file, normalize_value
from .pipeline import build_tiers, store_tiers, process_tsv, process_records

__all__ = [
    'LEVEL_L1', 'LEVEL_L2', 'LEVEL_L3',
    'SOURCE_L1', 'SOURCE_L2', 'SOURCE_L3', 'LEVEL_SOURCES',
    'classify_analysis', 'analysis_level',
    'parse_tsv', 'parse_tsv_file', 'normalize_value',
    'build_tiers', 'store_tiers', 'process_tsv', 'process_records',
]
