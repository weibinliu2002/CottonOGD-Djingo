"""路径安全工具：防穿越的 safe_join 与相对路径校验。

收敛原散落在 synteny_api / conversion_api / jbrowes_file / DownloadGenome /
file_manager 五处的手写路径校验。
"""
from __future__ import annotations

import os
import re

from CottonOGD.common.errors import InvalidValueError

# 组件字符白名单与 file_manager_utils 保持一致（含中文目录名支持）。
_ALLOWED_ASCII = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    "-_. #()+=:,;[]{}"
)


def _is_char_allowed(ch: str) -> bool:
    if ch in _ALLOWED_ASCII:
        return True
    if '一' <= ch <= '鿿':  # CJK 统一表意文字（如 "软件/linux/"）
        return True
    return False


def validate_relative_path(path: str) -> tuple[str, str, str | None]:
    """校验相对路径，返回 (存储用相对路径, 归一化目录路径, 错误信息)。

    - 拒绝绝对路径、'..'、空组件、超长、非法字符
    - 存储相对路径不带尾斜杠（'' 表示根）；归一化目录路径带尾斜杠（根为 ''）
    """
    if path is None:
        return '', '', 'path is required'
    if not isinstance(path, str):
        return '', '', 'path must be a string'

    path = path.strip()
    if path == '':
        return '', '', None

    if path.startswith('/') or path.startswith('\\') or os.path.isabs(path):
        return '', '', 'absolute path is not allowed'

    if path.endswith('/'):
        path = path[:-1]
        if path == '':
            return '', '', None

    components = []
    for raw in path.split('/'):
        if raw == '':
            return '', '', 'path contains empty component'
        if raw in ('.', '..'):
            return '', '', 'path contains "." or ".." (path traversal not allowed)'
        if any(not _is_char_allowed(ch) for ch in raw):
            return '', '', 'path component contains disallowed characters'
        components.append(raw)

    if not components:
        return '', '', 'path is empty'

    normalized = '/'.join(components)
    if len(normalized) > 512:
        return '', '', 'path is too long'

    return normalized, f'{normalized}/', None


def safe_join(base: str, *parts: str) -> str:
    """把 parts 拼接到 base 下并防穿越；任何组件逃逸 base 则抛 InvalidValueError。

    用于数据文件服务（synteny / orthofinder / genome 下载等）。
    """
    if not parts:
        raise InvalidValueError('path components required')
    candidate = os.path.normpath(os.path.join(base, *parts))
    base_norm = os.path.normpath(base) + os.sep
    if not (candidate == os.path.normpath(base)
            or candidate.startswith(base_norm)):
        raise InvalidValueError('path escapes base directory')
    return candidate


_FILENAME_RE = re.compile(r'^[\w.\- #()]+$', re.UNICODE)


def safe_filename(name: str) -> str:
    """单文件名校验：不允许目录分隔符与 '..'；非法抛 InvalidValueError。"""
    if not name or name in ('.', '..') or '/' in name or '\\' in name:
        raise InvalidValueError(f'invalid filename: {name!r}')
    if not _FILENAME_RE.match(name):
        raise InvalidValueError(f'invalid filename characters: {name!r}')
    return name
