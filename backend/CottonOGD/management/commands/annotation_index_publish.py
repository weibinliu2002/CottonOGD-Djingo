"""发布注释索引（annotation_index_publish）。

生成发布包：CottonOGD_annotation_<version>.tar.zst
包含：
- 四种 SQLite 字典
- manifest.json（版本、构建时间、来源统计）
- build_report.json（构建报告）
- sha256 校验文件（包内文件摘要，便于后续校验）

发布前校验版本完整性，发布后生成校验和。
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import tarfile
import zstandard

from django.conf import settings
from django.core.management.base import BaseCommand

from CottonOGD.server.annotation_index import (
    current_version, integrity_check, index_dir, version_dir,
)


SOURCE_FILES = {
    'uniprot': 'uniprot.sqlite',
    'interproscan': 'interproscan.sqlite',
    'eggnog': 'eggnog.sqlite',
    'unifire': 'unifire.sqlite',
}


class Command(BaseCommand):
    help = '发布注释索引包（tar.zst + manifest + sha256）。'

    def create_parser(self, prog_name, subcommand, **kwargs):
        from django.core.management.base import CommandParser, DjangoHelpFormatter

        kwargs.setdefault('formatter_class', DjangoHelpFormatter)
        parser = CommandParser(
            prog=f'{os.path.basename(prog_name)!s} {subcommand!s}',
            description=self.help or None,
            missing_args_message=getattr(self, 'missing_args_message', None),
            called_from_command_line=getattr(self, '_called_from_command_line', None),
            **kwargs,
        )
        parser._actions = [
            action for action in parser._actions
            if not (action.dest == '--version' and action.option_strings == ['--version'])
        ]
        self.add_arguments(parser)
        return parser

    def add_arguments(self, parser):
        parser.add_argument('--version', required=True,
            help='要发布的版本号')
        parser.add_argument('--output', '-o',
            help='发布包输出路径（默认 temp/annotation_index_publish）')

    def handle(self, *args, **options):
        version = options['version']
        output_dir = options['output'] or os.path.join(
            settings.BASE_DIR, 'temp', 'annotation_index_publish'
        )
        os.makedirs(output_dir, exist_ok=True)

        current = current_version()
        if version != current:
            self.stdout.write(self.style.WARNING(
                f'提示：当前 current 版本为 {current or "无"}，将发布指定版本 {version}。'
            ))
        integrity = integrity_check(version)
        if not integrity['ok']:
            self.stderr.write(self.style.ERROR(
                f'版本 {version} 完整性检查失败，无法发布。'
            ))
            return 1

        version_dir(version).mkdir(parents=True, exist_ok=True)

        files_to_archive = []
        sha_map = {}

        def _sha256_file(path: str) -> str:
            h = hashlib.sha256()
            with open(path, 'rb') as fh:
                for chunk in iter(lambda: fh.read(65536), b''):
                    h.update(chunk)
            return h.hexdigest()

        for filename in SOURCE_FILES.values():
            path = version_dir(version) / filename
            if not path.exists():
                continue
            files_to_archive.append(path)
            sha_map[filename] = {
                'path': os.path.relpath(path, version_dir(version)),
                'sha256': _sha256_file(str(path)),
                'size': path.stat().st_size,
            }

        manifest_path = version_dir(version) / 'manifest.json'
        if manifest_path.exists():
            manifest = json.load(open(manifest_path, 'r', encoding='utf-8'))
        else:
            manifest = {
                'version': version,
                'built_at': '',
                'sources': {},
            }
        manifest['sha256'] = sha_map

        inner_tar = io.BytesIO()
        with tarfile.open(fileobj=inner_tar, mode='w') as tar:
            for path in files_to_archive:
                tar.add(path, arcname=os.path.relpath(path, version_dir(version)))
            tar.add(manifest_path, arcname='manifest.json')
            build_report = version_dir(version) / 'build_report.json'
            if build_report.exists():
                tar.add(build_report, arcname='build_report.json')

        inner_data = inner_tar.getvalue()

        zstd_comp = zstandard.ZstdCompressor(level=3)
        zstd_bytes = zstd_comp.compress(inner_data)

        output_path = output_dir / f'CottonOGD_annotation_{version}.tar.zst'
        with open(output_path, 'wb') as fh:
            fh.write(zstd_bytes)

        self.stdout.write(f'[publish] 发布包已生成: {output_path}')
        self.stdout.write(
            f'[publish] 包内文件: {len(sha_map)} 个，校验和见 manifest.sha256'
        )
        return 0
