#!/usr/bin/env python3
"""导入逐基因组功能注释结果（eggNOG / UniProt / InterProScan）到统一存储。

- 输入：WorkFile 逐基因组产物（只读解析，路径不入库）：
    results/genome/<物种>/annotation/eggnog/eggnog.tsv
    results/genome/<物种>/annotation/uniprot/Final_Annotation.tsv
    results/genome/<物种>/annotation/interproscan/interproscan.tsv
- 输出：写入 gene_annotation_v2（基因 id -> 注释 id）+ annotation_entry（只存
  accession + source_id）；描述一律走 SQLite 注释字典（字典重新生成见
  scripts/import/extract_full_annotation_ids.py + manage.py annotation_build_index）。
- 旧数据清理：--reset 先清掉该物种三来源的旧 v2 行再导入；--reset-all 一次性
  清空三个来源的全局旧行与对应 annotation_entry（存量治理）。

用法：
    # 单物种（默认导入三个来源）
    python scripts/import/import_functional_annotation.py --species G.arboreumA2_DC086_HAU_v1 --reset
    # 全物种批量
    python scripts/import/import_functional_annotation.py --all-species --reset
    # 只看会写多少行（不写库）
    python scripts/import/import_functional_annotation.py --species <sp> --dry-run
"""

import argparse
import os
import sys

# 设置 Django 环境（--root 必须在 django.setup() 之前生效：settings 在导入时
# 就把 FUNCTIONAL_ANNOTATION_ROOT 读进常量，事后改环境变量无效）
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'mysite.settings')


def _root_from_argv(argv) -> str | None:
    """从命令行里提前取出 --root（供 django.setup() 之前设置环境变量）。"""
    for i, arg in enumerate(argv):
        if arg == '--root' and i + 1 < len(argv):
            return argv[i + 1]
        if arg.startswith('--root='):
            return arg.split('=', 1)[1]
    return None


_root = _root_from_argv(sys.argv[1:])
if _root:
    os.environ['FUNCTIONAL_ANNOTATION_ROOT'] = _root

import django  # noqa: E402

django.setup()

from CottonOGD.server.annotations import functional  # noqa: E402

SOURCES = ('eggnog', 'uniprot', 'interproscan')


def _species_dirs(root: str) -> list:
    """结果根目录下的物种目录名（有 annotation/ 子目录的）。"""
    if not os.path.isdir(root):
        return []
    out = []
    for name in sorted(os.listdir(root)):
        if os.path.isdir(os.path.join(root, name, 'annotation')):
            out.append(name)
    return out


def import_one(species_name: str, source: str, *, reset: bool = False,
               dry_run: bool = False) -> dict:
    """导入单物种单来源的功能注释（解析结果 -> 落库）。"""
    print(f'\n===== 导入 {source} {species_name} =====')
    return functional.import_functional_annotation(
        species_name, source, reset=reset, dry_run=dry_run)


def import_all(species_name: str, *, reset: bool = False,
               dry_run: bool = False) -> dict:
    """all：三个来源都导入，返回合并统计。"""
    stats = {}
    for source in SOURCES:
        stats[source] = import_one(species_name, source, reset=reset,
                                   dry_run=dry_run)
    return stats


def _print_stats(source: str, r: dict) -> None:
    print(f"[{source}] 文件数: {r['file_count']}, "
          f"写入 v2 行数: {r['rows_inserted']}, "
          f"未映射跳过: {r.get('skipped_unmapped', 0)}, "
          f"蛋白数: {len(r['protein_ids'])}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description='导入逐基因组功能注释结果（eggNOG/UniProt/InterProScan，只解析不重跑）')
    parser.add_argument('--species', default=None, help='物种名（如 G.arboreumA2_DC086_HAU_v1）')
    parser.add_argument('--all-species', action='store_true',
                        help='遍历结果根目录下的全部物种')
    parser.add_argument('--source', default='all', choices=['all', *SOURCES],
                        help='来源：all 三个都处理，指定单套')
    parser.add_argument('--root', default=None,
                        help='覆盖 FUNCTIONAL_ANNOTATION_ROOT（默认 WorkFile/results/genome）')
    parser.add_argument('--reset', action='store_true',
                        help='导入前清空该物种三个来源的旧 v2 行')
    parser.add_argument('--reset-all', action='store_true',
                        help='一次性清空三个来源的全局旧 v2 行与对应 annotation_entry'
                             '（存量治理；与 --species/--all-species 互斥）')
    parser.add_argument('--dry-run', action='store_true',
                        help='只解析与统计，不写数据库')
    args = parser.parse_args()

    if args.reset_all:
        if args.species or args.all_species:
            parser.error('--reset-all 不能与 --species/--all-species 同用')
        if args.dry_run:
            print('[reset-all] dry-run：仅统计，不删除')
        else:
            names = []
            for source in SOURCES:
                names.extend(functional._source_names_for(source))
            names = list(dict.fromkeys(names))
            removed = functional.reset_annotation_rows(names)
            entries = functional.delete_annotation_entries(names)
            print(f'[reset-all] 删除 v2 行 {removed} 条，'
                  f'annotation_entry {entries} 条')
        return

    if not args.species and not args.all_species:
        parser.error('必须指定 --species 或 --all-species')

    if args.species:
        species_list = [args.species]
    else:
        species_list = _species_dirs(functional.functional_root())
        print(f'[all-species] 共 {len(species_list)} 个物种')

    totals = {}
    for species_name in species_list:
        if args.source == 'all':
            result = import_all(species_name, reset=args.reset,
                                dry_run=args.dry_run)
            for source, r in result.items():
                _print_stats(source, r)
                totals[source] = totals.get(source, 0) + r['rows_inserted']
        else:
            result = import_one(species_name, args.source, reset=args.reset,
                                dry_run=args.dry_run)
            _print_stats(args.source, result)
            totals[args.source] = totals.get(args.source, 0) + result['rows_inserted']

    print('===== 导入完成 =====')
    for source, rows in totals.items():
        print(f'[{source}] 累计写入 v2 行数: {rows}')


if __name__ == '__main__':
    main()
