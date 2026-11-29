"""注释描述索引共享服务层：SQLite 字典的版本管理、只读查询、完整性检查。

设计约束（对应任务第八节）：
- 所有路径集中 settings 配置（ANNOTATION_INDEX_DIR），禁止写入服务器绝对路径；
- SQLite 字典只读查询，不写原始注释数据库；
- Redis 缓存由调用方管理，本模块只提供 SQLite 直查；
- 版本目录通过 current 符号链接切换，旧版本保留支持回滚。
"""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from django.conf import settings
from django.core.management.base import CommandError
from django.db import connection

from CottonOGD.common.errors import IndexLookupFailedError, INDEX_NOT_READY


def index_dir() -> Path:
    """注释索引根目录（优先环境变量，保证测试可覆盖；禁止写入绝对路径）。"""
    env = os.environ.get('ANNOTATION_INDEX_DIR')
    base = env or getattr(settings, 'ANNOTATION_INDEX_DIR', '')
    return Path(base).resolve()


def backup_dir() -> Path:
    return Path(getattr(
        settings,
        'ANNOTATION_INDEX_DIR_BACKUP_DIR',
        os.path.join(index_dir(), '..', 'backup'),
    )).resolve()


def version_dir(version: str) -> Path:
    """版本目录：index/<version>。"""
    path = index_dir() / version
    path.mkdir(parents=True, exist_ok=True)
    return path


def current_version() -> str | None:
    """当前版本：优先读取 current 符号链接，失败则返回最新版本。"""
    current = index_dir() / 'current'
    if current.is_symlink() or current.exists():
        try:
            target = os.readlink(current)
            if target and (index_dir() / target).exists():
                return target
        except OSError:
            pass
    if not index_dir().exists():
        return None
    return latest_version()


def latest_version() -> str | None:
    """最新版本：按目录名排序取最大。"""
    if not index_dir().exists():
        return None
    versions = sorted(
        p.name for p in index_dir().iterdir()
        if p.is_dir() and not p.name.startswith('.'))
    return versions[-1] if versions else None


def switch_version(version: str) -> Path:
    """切换 current 符号链接到指定版本，失败抛 INDEX_NOT_READY。"""
    if not version or not version_dir(version).is_dir():
        raise CommandError(
            f'版本目录不存在: {version_dir(version)}，请先构建该版本。')
    current = index_dir() / 'current'
    try:
        if current.exists():
            os.unlink(current)
        os.symlink(version, current)
    except OSError as exc:
        raise CommandError(f'切换版本符号链接失败: {exc}') from exc
    return version_dir(version)


def version_path(version: str, filename: str) -> Path:
    """版本目录下指定文件路径（只读用途，不创建目录）。"""
    return index_dir() / version / filename


def open_readonly_sqlite(path: Path) -> sqlite3.Connection:
    """只读打开 SQLite 字典，忽略只读失败。"""
    conn = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def lookup_dict(source: str, accession: str, version: str) -> dict:
    """查询单个字典条目，返回 {found, entry, missing}。

    - 字典不存在或版本不可用：返回 missing=INDEX_NOT_READY
    - accession 缺失/不存在：返回 missing=MISSING
    """
    if not version:
        return {'found': False, 'missing': 'INDEX_NOT_READY',
                'entry': None, 'reason': 'index_version_not_found'}
    path = version_path(version, _dict_filename(source))
    if not path.exists():
        return {'found': False, 'missing': 'INDEX_NOT_READY',
                'entry': None, 'reason': 'index_version_not_found'}
    try:
        conn = open_readonly_sqlite(path)
    except sqlite3.Error:
        return {'found': False, 'missing': 'INDEX_NOT_READY',
                'entry': None, 'reason': 'sqlite_open_failed'}
    try:
        try:
            cur = conn.cursor()
            cur.execute(
                'SELECT id, accession, name, description, category, metadata '
                'FROM dictionary WHERE accession = ? LIMIT 1',
                (accession,),
            )
            row = cur.fetchone()
            if row is None:
                return {'found': False, 'missing': 'MISSING',
                        'entry': None, 'reason': 'accession_not_found'}
            return {'found': True, 'entry': _row_to_entry(row),
                    'missing': None}
        except sqlite3.Error as exc:
            raise IndexLookupFailedError(
                f'读取 {source} 字典失败: {exc}') from exc
    finally:
        conn.close()


def lookup_many(source: str, accessions: list[str], version: str) -> dict:
    """批量查询字典条目，避免逐条 SQL 请求。

    返回 {found, missing, entries, results}：
    - results: 成功条目列表
    - missing: 缺失条目列表（accession 或索引不可用）
    """
    if not accessions:
        return {'found': False, 'missing': [],
                'entries': [], 'results': []}
    if not version:
        return {'found': False, 'missing': list(accessions),
                'entries': [], 'results': [],
                'reason': 'index_version_not_found'}
    path = version_path(version, _dict_filename(source))
    if not path.exists():
        return {'found': False, 'missing': list(accessions),
                'entries': [], 'results': [],
                'reason': 'index_version_not_found'}
    try:
        conn = open_readonly_sqlite(path)
    except sqlite3.Error as exc:
        raise IndexLookupFailedError(
            f'读取 {source} 字典失败: {exc}') from exc
    try:
        try:
            cur = conn.cursor()
            wanted = list(dict.fromkeys(
                a for a in accessions if a))
            entries, missing = [], []
            found_map = {}
            CHUNK = 900
            for start in range(0, len(wanted), CHUNK):
                chunk = wanted[start:start + CHUNK]
                placeholders = ','.join('?' * len(chunk))
                cur.execute(
                    'SELECT id, accession, name, description, category, '
                    'metadata FROM dictionary WHERE accession IN ('
                    + f'{placeholders})',
                    chunk,
                )
                for row in cur.fetchall():
                    found_map[row['accession']] = _row_to_entry(row)
            for acc in wanted:
                entry = found_map.get(acc)
                if entry is None:
                    missing.append(acc)
                else:
                    entries.append(entry)
            return {
                'found': bool(entries),
                'missing': missing,
                'entries': entries,
                'results': entries,
            }
        except sqlite3.Error as exc:
            raise IndexLookupFailedError(
                f'读取 {source} 字典失败: {exc}') from exc
    finally:
        conn.close()


def _row_to_entry(row) -> dict:
    """sqlite3.Row -> 字典条目（metadata JSON 解码）。"""
    return {
        'id': row['id'],
        'accession': row['accession'],
        'name': row['name'],
        'description': row['description'],
        'category': row['category'],
        'metadata': json.loads(row['metadata']) if row['metadata'] else None,
    }


def lookup_one(source: str, accession: str, version: str) -> dict:
    """查询单个字典条目（lookup_many 的单元素简化入口）。"""
    if not version:
        return {'found': False, 'missing': 'INDEX_NOT_READY',
                'entry': None, 'reason': 'index_version_not_found'}
    result = lookup_many(source, [accession], version)
    if not result.get('entries'):
        return {'found': False, 'missing': 'MISSING',
                'entry': None, 'reason': 'accession_not_found'}
    return {'found': True, 'entry': result['entries'][0], 'missing': None}


def load_manifest(version: str) -> dict | None:
    """读取版本目录 manifest（构建报告 + SHA256）。"""
    path = version_path(version, 'manifest.json')
    if not path.exists():
        return None
    with path.open('r', encoding='utf-8') as fh:
        return json.load(fh)


def load_build_report(version: str) -> dict | None:
    """读取版本目录构建报告（解析统计等）。"""
    path = version_path(version, 'build_report.json')
    if not path.exists():
        return None
    with path.open('r', encoding='utf-8') as fh:
        return json.load(fh)


def _dict_filename(source: str) -> str:
    """来源名 -> 字典文件名（统一 uniprot/domain/eggnog/unifire 小写）。"""
    return f'{source}.sqlite'


def integrity_check(version: str) -> dict:
    """检查版本目录下四种字典的 SQLite 完整性。"""
    result = {
        'version': version,
        'dictionaries': {},
        'ok': True,
        'error': None,
    }
    for source, _ in (
        ('uniprot', 'uniprot'),
        ('interproscan', 'interproscan'),
        ('eggnog', 'eggnog'),
        ('unifire', 'unifire'),
    ):
        filename = _dict_filename(source)
        path = version_path(version, filename)
        if not path.exists():
            result['dictionaries'][source] = {
                'exists': False, 'error': 'missing'}
            result['ok'] = False
            continue
        try:
            conn = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
            try:
                cur = conn.cursor()
                cur.execute('PRAGMA integrity_check')
                integrity = cur.fetchone()[0]
                cur.execute('PRAGMA journal_mode')
                journal = cur.fetchone()[0]
                cur.execute('SELECT COUNT(*) FROM dictionary')
                count = cur.fetchone()[0]
                result['dictionaries'][source] = {
                    'exists': True,
                    'integrity': integrity,
                    'journal_mode': journal,
                    'entry_count': count,
                }
                if integrity != 'ok':
                    result['ok'] = False
                    result['error'] = (
                        f'{source} 完整性检查失败: {integrity}')
            finally:
                conn.close()
        except sqlite3.Error as exc:
            result['dictionaries'][source] = {
                'exists': True, 'error': str(exc)}
            result['ok'] = False
    return result


def validate_version(version: str) -> dict:
    """校验版本：存在字典、清单、完整性通过。"""
    manifest = load_manifest(version)
    integrity = integrity_check(version)
    ok = integrity['ok'] and manifest is not None
    return {
        'version': version,
        'manifest_exists': manifest is not None,
        'integrity': integrity,
        'ok': ok,
        'error': integrity.get('error') or (
            None if manifest is not None else 'manifest missing'),
    }


def validate_all(versions: list[str]) -> dict:
    """校验多个版本，返回每个版本校验结果。"""
    results = {}
    for version in versions:
        results[version] = validate_version(version)
    return results


def get_database_connection():
    """获取 Django MySQL 数据库连接（构建/迁移时使用）。"""
    return connection
