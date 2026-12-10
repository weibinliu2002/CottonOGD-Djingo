"""安装注释索引（annotation_install）。

从发布包安装四种 SQLite 字典到版本目录，校验文件、解压、检查 SQLite 完整性，
并通过 current 符号链接切换版本。保留旧版本支持回滚。

用法：
    python manage.py annotation_install --archive CottonOGD_annotation_v1.0.0.tar.zst
    python manage.py annotation_install --archive <包路径> --rollback

安装失败不得影响当前使用的索引。
"""
from __future__ import annotations

import argparse
import io
import os
import sqlite3
import tarfile
import zstandard

from django.core.management.base import BaseCommand, CommandError

from CottonOGD.server.annotation_index import (
    current_version, integrity_check, index_dir, switch_version, version_dir,
)


class Command(BaseCommand):
    help = '从发布包安装注释索引（校验、解压、完整性检查、版本切换）。'

    def add_arguments(self, parser):
        parser.add_argument('--archive', '-a', required=True,
            help='发布包路径（CottonOGD_annotation_<version>.tar.zst）')
        parser.add_argument('--target-version',
            help='指定目标版本（默认从包名解析）')
        parser.add_argument('--rollback', action='store_true',
            help='安装失败时回滚到当前版本')

    def handle(self, *args, **options):
        archive_path = options['archive']
        if not os.path.exists(archive_path):
            raise CommandError(f'发布包不存在: {archive_path}')

        base = os.path.basename(archive_path)
        target_version = options.get('target_version') or options.get('target-version')
        if target_version:
            version = target_version
        elif '_annotation_' in base:
            version = base.split('_annotation_')[1].split('.')[0]
        else:
            raise CommandError(
                '无法从包名解析版本号，请通过 --target-version 指定'
            )

        try:
            _validate_and_extract(archive_path, version, options)

            self.stdout.write(
                f'[install] 版本 {version} 安装完成，current 已切换。'
            )
            current = current_version()
            self.stdout.write(f'[install] 当前版本: {current}')
            return
        except CommandError:
            raise
        except Exception as exc:
            self.stdout.write(self.style.ERROR(
                f'安装失败: {exc}；当前索引不受影响。'
            ))
            if options['rollback']:
                try:
                    _rollback(version)
                    self.stdout.write('[install] 已回滚到当前版本。')
                except Exception as rb_exc:
                    self.stdout.write(self.style.ERROR(
                        f'回滚失败: {rb_exc}'
                    ))
            raise CommandError(f'安装失败: {exc}') from exc


def _validate_and_extract(archive_path: str, version: str, options) -> None:
    """校验发布包并解压到版本目录。"""
    try:
        with open(archive_path, 'rb') as fh:
            header = fh.read(8)
            if header[:4] != b'(\xb5/\xfd':
                raise CommandError('发布包格式非法：不是合法的 .tar.zst')
    except OSError as exc:
        raise CommandError(f'无法读取发布包: {exc}') from exc

    try:
        with open(archive_path, 'rb') as fh:
            zstd_stream = zstandard.ZstdDecompressor()
            decompressed = zstd_stream.decompress(fh.read())
            with tarfile.open(fileobj=io.BytesIO(decompressed), mode='r') as tar:
                version_dir(version).mkdir(parents=True, exist_ok=True)
                tar.extractall(path=version_dir(version), filter='data')
    except (tarfile.TarError, sqlite3.Error, zstandard.ZstdError) as exc:
        raise CommandError(f'解压发布包失败: {exc}') from exc

    integrity = integrity_check(version)
    if not integrity['ok']:
        raise CommandError(
            f'版本 {version} 完整性检查失败: {integrity.get("error")}'
        )

    try:
        switch_version(version)
    except CommandError as exc:
        raise CommandError(str(exc)) from exc


def _rollback(version: str) -> None:
    """安装失败回滚：将 current 指向最新版本。"""
    candidates = sorted(
        p.name for p in index_dir().iterdir()
        if p.is_dir() and p.name != 'current' and not p.name.startswith('.')
    )
    if candidates:
        switch_version(candidates[-1])
        return
    raise CommandError('无可用回滚版本（索引目录为空）')
