"""文件管理服务：公开/个人文件树、上传、下载、移动、删除、基因组下载。

存储约定：FileRecord.relative_path 为带尾斜杠的目录路径（根目录为 ''）。
所有路径输入先经 common.paths 校验，拒绝绝对路径、'..' 与非法字符。
"""
from __future__ import annotations

import mimetypes
import os
import shutil
import uuid

from django.conf import settings

from CottonOGD.common.errors import (
    ConflictError,
    InvalidValueError,
    NotFoundError,
    ValidationError,
)
from CottonOGD.common.paths import safe_join, validate_relative_path
from CottonOGD.common.storage import resolve_storage_root
from CottonOGD.models import FileRecord

CHUNK_SIZE = 1024 * 1024  # 1MB 分块，避免大文件占满内存

GENOME_FILE_TYPES = {
    'genome': '.genome.fa.gz',
    'gene': '.gene_genome.fa.gz',
    'cds': '.cds.fa.gz',
    'protein': '.pro.fa.gz',
    'upstream2000': '.upstream.fa.gz',
    'gff3': '.gff.gz',
}

_DOWNLOAD_URL = '/CottonOGD_api/api/v1/files/public/{file_id}/download/'


# =============================================================================
# 序列化
# =============================================================================
def validate_filename(name: str) -> str:
    """单段文件名：禁止分隔符/'..'，字符集与目录组件一致。"""
    name = (name or '').strip()
    if not name or name in ('.', '..') or '/' in name or '\\' in name:
        raise InvalidValueError('invalid filename')
    stored, _, err = validate_relative_path(name)
    if err or stored != name:
        raise InvalidValueError(err or 'invalid filename')
    return name


def guess_content_type(filename: str) -> str:
    content_type, _ = mimetypes.guess_type(filename)
    return content_type or 'application/octet-stream'


def file_summary(record) -> dict:
    """文件列表条目（不含大字段）。"""
    return {
        'id': str(record.id),
        'filename': record.filename,
        'size': record.size,
        'content_type': record.content_type,
        'created_at': record.created_at.isoformat() if record.created_at else None,
        'download_url': _DOWNLOAD_URL.format(file_id=record.id),
    }


def file_detail(record) -> dict:
    return {
        **file_summary(record),
        'owner': record.owner_id,
        'relative_path': record.relative_path,
        'is_public': record.is_public,
    }


# =============================================================================
# 目录树
# =============================================================================
def normalize_dir_path(path_param) -> str:
    """把 path 参数规范化为目录路径（尾斜杠；根为 ''）。非法抛 InvalidValueError。"""
    if path_param is None or path_param == '':
        return ''
    stored, _, err = validate_relative_path(path_param)
    if err:
        from CottonOGD.common.errors import InvalidValueError

        raise InvalidValueError(err)
    return f'{stored}/' if stored else ''


def tree_payload(queryset, path_param) -> dict:
    """构建目录树：当前目录下文件 + 由更深层记录聚合出的直接子目录。"""
    norm = normalize_dir_path(path_param)

    files_qs = queryset.filter(relative_path=norm).order_by('created_at', 'id')
    subdirs = set()
    prefix = norm or ''
    if prefix:
        deeper = queryset.filter(relative_path__startswith=prefix)
    else:
        deeper = queryset.exclude(relative_path='')
    prefix_len = len(prefix)
    for rel in deeper.values_list('relative_path', flat=True).distinct():
        rest = rel[prefix_len:]
        if rest:
            subdirs.add(rest.split('/', 1)[0])

    return {
        'path': norm,
        'dirs': sorted(subdirs),
        'files': [file_summary(record) for record in files_qs],
    }


def public_tree(path_param=None) -> dict:
    return tree_payload(FileRecord.objects.filter(is_public=True), path_param)


def user_tree(user, path_param=None) -> dict:
    return tree_payload(FileRecord.objects.filter(owner=user), path_param)


# =============================================================================
# 查询与下载
# =============================================================================
def public_file(file_id) -> FileRecord:
    record = FileRecord.objects.filter(id=file_id, is_public=True).first()
    if record is None:
        raise NotFoundError('file not found')
    return record


def owned_file(user, file_id) -> FileRecord:
    record = FileRecord.objects.filter(id=file_id).first()
    # 非本人资源一律 404（不泄露存在性）
    if record is None or record.owner_id != user.id:
        raise NotFoundError('file not found')
    return record


def download_info(record: FileRecord) -> dict:
    """返回物理路径、存储相对路径与下载元数据。"""
    physical = record.physical_path()
    if not physical or not os.path.isfile(physical):
        raise NotFoundError('file not found on disk')
    return {
        'path': physical,
        'relative': os.path.relpath(physical, resolve_storage_root()).replace(
            os.sep, '/'),
        'filename': record.filename,
        'content_type': record.content_type or guess_content_type(record.filename),
        'size': os.path.getsize(physical),
    }


# =============================================================================
# 上传 / 删除 / 移动
# =============================================================================
def _validate_upload_path(path_param) -> str:
    _, normalized, err = validate_relative_path(path_param)
    if err:
        raise InvalidValueError(err)
    return normalized  # 尾斜杠；根目录为 ''


def save_upload(user, uploaded, *, path: str = '', replace: bool = False) -> dict:
    """保存上传文件；同名且未 replace 时 409。"""
    relative_path = _validate_upload_path(path)
    filename = validate_filename(uploaded.name)
    content_type = guess_content_type(filename)
    size = getattr(uploaded, 'size', 0)

    existing = FileRecord.objects.filter(filename=filename, owner=user).first()
    if existing and not replace:
        raise ConflictError(
            'file with same name already exists; use replace=1 to overwrite')

    if existing and replace:
        stored_name = existing.stored_name
        physical_dir = os.path.dirname(existing.physical_path())
        os.makedirs(physical_dir, exist_ok=True)
        target_path = os.path.join(physical_dir, stored_name)
        with open(target_path, 'wb') as fh:
            for chunk in uploaded.chunks(CHUNK_SIZE):
                fh.write(chunk)
        existing.relative_path = relative_path
        existing.size = size
        existing.content_type = content_type
        existing.filename = filename
        existing.save(update_fields=['relative_path', 'size', 'content_type',
                                     'filename'])
        return file_detail(existing)

    stored_name = uuid.uuid4().hex
    physical_dir = FileRecord.dir_path(user.id, relative_path).rstrip('/')
    os.makedirs(physical_dir, exist_ok=True)
    target_path = os.path.join(physical_dir, stored_name)
    with open(target_path, 'wb') as fh:
        for chunk in uploaded.chunks(CHUNK_SIZE):
            fh.write(chunk)

    record = FileRecord(
        owner=user, filename=filename, stored_name=stored_name,
        relative_path=relative_path, size=size, content_type=content_type,
        is_public=False)
    record.save()
    return file_detail(record)


def delete_file(user, file_id) -> dict:
    record = owned_file(user, file_id)
    physical = record.physical_path()
    if physical and os.path.isfile(physical):
        os.remove(physical)
    file_id_str = str(record.id)
    record.delete()
    return {'deleted': True, 'id': file_id_str}


def move_file(user, file_id, *, new_path: str = '',
              new_name: str = '') -> dict:
    record = owned_file(user, file_id)
    new_name = validate_filename(new_name)

    new_dir_stored, new_dir_norm, err = validate_relative_path(new_path)
    if err:
        raise InvalidValueError(err)

    source = record.physical_path()
    if not source or not os.path.isfile(source):
        raise NotFoundError('source file not found')

    owner_root = os.path.join(resolve_storage_root(), str(user.id))
    target_dir = (os.path.join(owner_root, new_dir_stored)
                  if new_dir_stored else owner_root)
    os.makedirs(target_dir, exist_ok=True)
    target_path = os.path.join(target_dir, record.stored_name)

    conflict = FileRecord.objects.filter(
        owner=user, relative_path=new_dir_norm, filename=new_name
    ).exclude(id=record.id).first()
    if conflict:
        raise ConflictError('target name already exists in destination')

    shutil.move(source, target_path)
    record.relative_path = new_dir_norm
    record.filename = new_name
    record.size = os.path.getsize(target_path)
    record.save(update_fields=['relative_path', 'filename', 'size'])
    return file_detail(record)


# =============================================================================
# 基因组文件下载
# =============================================================================
def genome_download(genome_id: str, file_type: str) -> dict:
    """校验 genome/file_type 后返回物理路径（防穿越）。"""
    if file_type not in GENOME_FILE_TYPES:
        from CottonOGD.common.errors import InvalidValueError

        raise InvalidValueError('Invalid file type')

    genome_id = (genome_id or '').strip()
    if not genome_id:
        raise ValidationError('genome_id is required')
    filename = f'{genome_id}{GENOME_FILE_TYPES[file_type]}'
    base = os.path.join(settings.BASE_DIR, 'data', 'genome')
    path = safe_join(base, genome_id, filename)
    if not os.path.isfile(path):
        raise NotFoundError('File not found')
    return {
        'path': path,
        'filename': filename,
        'content_type': 'application/octet-stream',
        'size': os.path.getsize(path),
        'relative': f'{genome_id}/{filename}',
    }
