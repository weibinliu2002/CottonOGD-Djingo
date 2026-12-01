#!/usr/bin/env python3
"""
导入 eggNOG-mapper / InterProScan 功能注释结果到统一存储（只解析结果文件，不重新运行分析）。

- 输入：后端配置 FUNCTIONAL_ANNOTATION_* 指定的 emapper.annotations / inspr6.tsv / inspr6.xml
  实际产物文件（只读解析，路径不入库）；
- 输出：写入 gene_annotation_v2 + annotation_entry（关系与证据，含 evalue/坐标），
  描述性字段由 SQLite 注释字典按 accession 提供，保留全部原始记录；
- 不修改现有分析流程、不修改 eggNOG-mapper/InterProScan 参数与结果文件。

用法：
    python scripts/import/import_functional_annotation.py --species 物种名 [--source eggnog|interproscan|all]
"""

import argparse
import os
import sys

# 设置 Django 环境
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'mysite.settings')

import django  # noqa: E402

django.setup()

from CottonOGD.server.annotations import functional  # noqa: E402


def import_one(species_name: str, source: str) -> dict:
    """导入单物种单来源的功能注释（解析结果 -> 落库）。"""
    print(f'\n===== 导入 {source} {species_name} =====')
    return functional.import_functional_annotation(species_name, source)


def import_all(species_name: str) -> dict:
    """all：两套来源都导入，返回合并统计。"""
    stats = {}
    for source in ('eggnog', 'interproscan'):
        stats[source] = import_one(species_name, source)
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(
        description='导入 eggNOG-mapper / InterProScan 功能注释结果（只解析，不重新分析）')
    parser.add_argument('--species', required=True, help='物种名（如 Gossypium_hirsutum）')
    parser.add_argument('--source', default='all',
                        choices=['all', 'eggnog', 'interproscan'],
                        help='来源：all 两套都处理，指定单套')
    parser.add_argument('--root', default=None,
                        help='覆盖 FUNCTIONAL_ANNOTATION_ROOT（调试模式用，默认读后端配置）')
    args = parser.parse_args()

    if args.root:
        os.environ['FUNCTIONAL_ANNOTATION_ROOT'] = args.root

    if args.source in ('eggnog', 'interproscan', 'all'):
        if args.source == 'all':
            result = import_all(args.species)
            print('===== all 导入完成 =====')
            for source, r in result.items():
                print(f"[{source}] 文件数: {r['file_count']}, "
                      f"写入 v2 行数: {r['rows_inserted']}, "
                      f"未映射跳过: {r.get('skipped_unmapped', 0)}, "
                      f"蛋白数: {len(r['protein_ids'])}")
        else:
            result = import_one(args.species, args.source)
            print(f'===== {args.source} {args.species} 导入完成 =====')
            print(f"文件数: {result['file_count']}, 写入 v2 行数: {result['rows_inserted']}, "
                  f"未映射跳过: {result.get('skipped_unmapped', 0)}, "
                  f"蛋白数: {len(result['protein_ids'])}, xml 关联: {result.get('xml_attached', False)}")


if __name__ == '__main__':
    main()
