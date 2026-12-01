"""统计注释 ID 数量与预计索引规模（构建前预估，避免一次性构建过大内存）。"""
from __future__ import annotations

import argparse
import os
import sys
import json

from django.conf import settings
from django.core.management.base import BaseCommand

from CottonOGD.server.annotation_index import index_dir, latest_version


def temp_ids_dir() -> str:
    return os.path.join(settings.BASE_DIR, 'temp', 'annotation_index_ids')


def main(all_args: bool = False) -> int:
    parser = argparse.ArgumentParser(description='统计注释 ID 数量与规模')
    parser.add_argument('--all', action='store_true', help='统计所有已构建版本')
    if all_args:
        return _run(all_args)
    return _run(False)


def _run(all_args: bool = False) -> int:
    args = argparse.Namespace(all=all_args)
    ids_dir = temp_ids_dir()
    os.makedirs(ids_dir, exist_ok=True)

    versions = []
    current = latest_version()
    if all_args:
        versions = [
            v.name for v in index_dir().iterdir()
            if v.is_dir() and v.name != 'current' and not v.name.startswith('.')
        ]
        if not versions:
            versions = [current] if current else []

    stats = []
    for source in ('uniprot', 'interproscan', 'eggnog', 'unifire'):
        ids_file = os.path.join(ids_dir, f'{source}.json')
        data = None
        if os.path.exists(ids_file):
            with open(ids_file, 'r', encoding='utf-8') as fh:
                data = json.load(fh)
        if not data:
            continue
        stats.append({
            'source': source,
            'total': data.get('total', 0),
            'type': data.get('type', ''),
            'details': len(data.get('details', [])),
            'raw_file': data.get('raw_file', ''),
            'has_error': data.get('error') is not None,
        })
    report = {
        'ids_dir': ids_dir,
        'versions': versions,
        'stats': stats,
        'total_ids': sum(s['total'] for s in stats),
    }
    report_path = os.path.join(ids_dir, 'index_stats.json')
    with open(report_path, 'w', encoding='utf-8') as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)

    print(f'[stats] ID 目录: {ids_dir}')
    print(f'[stats] 来源数量: {len(stats)}')
    print(f'[stats] 去重 ID 总数: {report["total_ids"]}')
    for s in stats:
        print(f'  - {s["source"]}: {s["total"]} 条')
    print(f'[stats] 统计报告: {report_path}')
    return 0


class Command(BaseCommand):
    help = '统计注释 ID 数量与预计索引规模，输出 ID 目录统计报告。'

    def add_arguments(self, parser):
        parser.add_argument('--all', action='store_true', help='统计所有已构建版本')

    def handle(self, *args, **options):
        return main(all_args=bool(options.get('all')))


if __name__ == '__main__':
    main()
