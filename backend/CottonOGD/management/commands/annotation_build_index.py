"""构建四种注释来源的 SQLite 字典（annotation_build_index）。

- 分批读取临时 ID 文件（annotation_extract_ids 生成），不一次性加载全库；
- 去重、错误报告；某来源失败不影响其他来源；
- 直接写入 SQLite 字典文件（表 schema 与查询层一致）；
- 构建完成后执行 SQLite 完整性检查；
- 输出版本目录：index/<version>/ + manifest.json + build_report.json。
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
from datetime import datetime

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from CottonOGD.server.annotation_index import (
    current_version, integrity_check, index_dir, version_dir,
)


SOURCE_FILES = {
    'uniprot': 'uniprot.sqlite',
    'interproscan': 'interproscan.sqlite',
    'eggnog': 'eggnog.sqlite',
    'unifire': 'unifire.sqlite',
}


_DICT_TABLE = '''CREATE TABLE IF NOT EXISTS dictionary (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    accession TEXT NOT NULL,
    name TEXT,
    description TEXT,
    category TEXT,
    metadata TEXT
)'''


class Command(BaseCommand):
    help = '构建四种注释来源的 SQLite 字典。'

    def create_parser(self, prog_name, subcommand, **kwargs):
        original_add_arguments = self.add_arguments
        self.add_arguments = lambda parser: None
        try:
            parser = super().create_parser(prog_name, subcommand, **kwargs)
        finally:
            self.add_arguments = original_add_arguments
        version_action = next(
            (a for a in parser._actions if '--version' in (a.option_strings or [])),
            None,
        )
        if version_action is not None:
            parser._actions.remove(version_action)
            for opt in version_action.option_strings:
                parser._option_string_actions.pop(opt, None)
            for group in parser._action_groups:
                if version_action in group._group_actions:
                    group._group_actions.remove(version_action)
        parser.add_argument('--all', action='store_true',
            help='构建全部四种字典（默认四种）')
        parser.add_argument('--version', default='v1.0.0',
            help='版本号（默认 v1.0.0）')
        parser.add_argument('--source', '-s',
            help='仅构建指定来源（uniprot/interproscan/eggnog/unifire）')
        parser.add_argument('--batch-size', type=int, default=20000,
            help='每批写入字典条数，避免大内存（默认 20000）')
        parser.add_argument('--merge-json',
            help='追加条目 JSON（{"accession": "description"}），仅用于 interproscan，'
                 '例如 IPR 级描述（accession=IPRxxxxxx）')
        return parser

    def add_arguments(self, parser):
        parser.add_argument('--all', action='store_true', help='构建全部四种字典（默认四种）')
        parser.add_argument('--version', default='v1.0.0', help='版本号（默认 v1.0.0）')
        parser.add_argument('--source', '-s', help='仅构建指定来源（uniprot/interproscan/eggnog/unifire）')
        parser.add_argument('--batch-size', type=int, default=20000, help='每批写入字典条数，避免大内存（默认 20000）')

    def handle(self, *args, **options):
        sources = ['uniprot', 'interproscan', 'eggnog', 'unifire']
        if options['source']:
            source = options['source'].lower()
            if source not in sources:
                raise CommandError(
                    f'未知来源: {options["source"]}，可选: {", ".join(sources)}'
                )
            sources = [source]
        version = options['version']
        batch_size = max(1, min(int(options['batch_size'] or 20000), 100000))
        self._merge_terms = {}
        merge_json = options.get('merge_json')
        if merge_json:
            with open(merge_json, 'r', encoding='utf-8') as fh:
                self._merge_terms = {
                    str(k).strip(): str(v or '').strip()
                    for k, v in json.load(fh).items() if str(k).strip()
                }
            self.stdout.write(
                f'[build] 追加条目: {len(self._merge_terms)} 条（{merge_json}）')

        ids_dir = os.path.join(settings.BASE_DIR, 'temp', 'annotation_index_ids')
        os.makedirs(ids_dir, exist_ok=True)

        self.stdout.write(f'[build] 版本: {version}，来源: {sources}')
        self.stdout.write(f'[build] 字典目录: {index_dir() / version}')

        manifest = {
            'version': version,
            'built_at': datetime.now().isoformat(),
            'sources': {},
            'all_ok': True,
        }
        report = {
            'version': version,
            'built_at': datetime.now().isoformat(),
            'sources': {},
            'total_entries': 0,
        }

        all_ok = True
        for source in sources:
            target_name = SOURCE_FILES.get(source)
            if target_name is None:
                raise ValueError(f'未知来源: {source}')

            old = version_dir(version)
            target_path = old / target_name
            if target_path.exists():
                if target_path.is_file():
                    target_path.unlink()
                elif target_path.is_dir():
                    import shutil
                    shutil.rmtree(target_path)

            try:
                stats = self._build_source(source, ids_dir, version, batch_size)
                report['sources'][source] = stats
                report['total_entries'] += stats.get('entries', 0)
                manifest['sources'][source] = stats
                self.stdout.write(
                    f'[build] {source} 完成: {stats.get("entries", 0)} 条'
                )
            except Exception as exc:
                all_ok = False
                report['sources'][source] = {'error': str(exc)}
                manifest['sources'][source] = {'error': str(exc)}
                self.stdout.write(self.style.ERROR(
                    f'[build] {source} 构建失败: {exc}（其他来源不受影响）'
                ))

        manifest['all_ok'] = all_ok

        version_dir(version).mkdir(parents=True, exist_ok=True)
        with open(version_dir(version) / 'manifest.json', 'w',
                  encoding='utf-8') as fh:
            json.dump(manifest, fh, ensure_ascii=False, indent=2)
        with open(version_dir(version) / 'build_report.json', 'w',
                  encoding='utf-8') as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2)

        integrity = integrity_check(version)
        self.stdout.write(
            f'[build] 完整性检查: {"通过" if integrity["ok"] else "失败"}'
        )
        for source, info in integrity['dictionaries'].items():
            self.stdout.write(
                f'  - {source}: {info.get("integrity", info.get("error", ""))}'
            )

        if not all_ok:
            self.stderr.write(self.style.ERROR(
                '部分来源构建失败，请检查错误报告。'
            ))
            raise CommandError('部分来源构建失败，请检查错误报告。')

    def _build_source(self, source: str, ids_dir: str, version: str,
                      batch_size: int) -> dict:
        filename = SOURCE_FILES.get(source)
        if filename is None:
            raise ValueError(f'未知来源: {source}')
        ids_file = os.path.join(ids_dir, f'{source}.json')
        if not os.path.exists(ids_file):
            raise FileNotFoundError(
                f'{source} 的 ID 文件不存在: {ids_file}，请先运行 python manage.py annotation_extract_ids'
            )

        with open(ids_file, 'r', encoding='utf-8') as fh:
            data = json.load(fh)
        entries = data.get('details', [])
        if source == 'interproscan' and getattr(self, '_merge_terms', None):
            existing = {
                str(e.get('accession', '')).strip()
                for e in entries if isinstance(e, dict)
            }
            added = 0
            for acc, desc in self._merge_terms.items():
                if acc in existing:
                    continue
                existing.add(acc)
                entries.append({
                    'accession': acc, 'name': desc, 'description': desc,
                    'category': 'interproscan',
                    'metadata': {'interproscan': True, 'database': 'InterPro',
                                 'accession': acc},
                })
                added += 1
            self.stdout.write(f'[build] interproscan 追加 IPR 条目: {added} 条')
        if not entries:
            raise ValueError(f'{source} 未提取到任何条目')

        normalized = []
        for entry in entries:
            item = entry if isinstance(entry, dict) else {'accession': str(entry)}
            normalized.append({
                'accession': str(item.get('accession', '')).strip(),
                'name': item.get('name', '') or '',
                'description': item.get('description', '') or '',
                'category': item.get('category', '') or '',
                'metadata': json.dumps(item.get('metadata', {}) or {}, ensure_ascii=False),
            })

        total = 0
        batch = []

        def flush():
            nonlocal total, batch
            if not batch:
                return
            path = version_dir(version) / filename
            conn = sqlite3.connect(path)
            try:
                cur = conn.cursor()
                try:
                    cur.execute(_DICT_TABLE)
                    for item in batch:
                        cur.execute(
                            '''INSERT INTO dictionary
                               (accession, name, description, category, metadata)
                               VALUES (?, ?, ?, ?, ?)''',
                            (
                                item['accession'], item['name'],
                                item['description'], item['category'],
                                item['metadata'],
                            ),
                        )
                    total += len(batch)
                finally:
                    conn.commit()
            finally:
                conn.close()
            batch = []

        for item in normalized:
            batch.append(item)
            if len(batch) >= batch_size:
                flush()

        if batch:
            flush()

        return {
            'source': source,
            'filename': filename,
            'total': total,
            'entries': total,
            'counts': len(entries),
        }
