"""文件响应工具：X-Accel-Redirect、流式回退、Range 解析、附件头。

收敛原 4 套文件服务实现（DownloadGenome / jbrowes_file / synteny_api /
file_manager）。

生产（nginx）：USE_X_ACCEL=True 时优先返回 X-Accel-Redirect 空响应，
由 nginx internal location 发字节（sendfile + Range 原生支持）。
开发（USE_X_ACCEL=False）：Django 流式响应（支持单段 Range）。
"""
from __future__ import annotations

import os
import re
import urllib.parse
from email.utils import formatdate

from django.conf import settings
from django.http import FileResponse, HttpResponse, HttpResponseRedirect

_RANGE_RE = re.compile(r'bytes=(\d+)-(\d*)$')


def use_x_accel() -> bool:
    """是否使用 X-Accel-Redirect（生产 nginx）。默认：非 DEBUG。"""
    return getattr(settings, 'USE_X_ACCEL', not settings.DEBUG)


def content_disposition(filename: str, *, inline: bool = False) -> str:
    """RFC 5987 附件头（支持中文文件名）。"""
    disposition = 'inline' if inline else 'attachment'
    ascii_name = filename.encode('ascii', 'ignore').decode() or 'download'
    quoted = urllib.parse.quote(filename)
    return f"{disposition}; filename=\"{ascii_name}\"; filename*=UTF-8''{quoted}"


def x_accel_response(internal_uri: str, *, filename: str | None = None,
                     content_type: str = 'application/octet-stream',
                     size: int | None = None,
                     inline: bool = False) -> HttpResponse:
    """构造 X-Accel-Redirect 空响应。

    internal_uri 形如 '/internal-genome/<genome>/<file>'，需与 nginx
    internal location（alias 末尾斜杠）匹配。
    """
    resp = HttpResponse(content_type=content_type)
    resp['X-Accel-Redirect'] = internal_uri
    if filename:
        resp['Content-Disposition'] = content_disposition(filename, inline=inline)
    if size is not None:
        resp['Content-Length'] = size
    return resp


def _parse_range(range_header: str | None, file_size: int):
    """解析单段 Range；合法返回 (start, end)，否则 None。"""
    if not range_header:
        return None
    match = _RANGE_RE.match(range_header.strip())
    if not match:
        return None
    start = int(match.group(1))
    end_raw = match.group(2)
    if start >= file_size:
        return None
    end = int(end_raw) if end_raw else file_size - 1
    end = min(end, file_size - 1)
    if end < start:
        return None
    return start, end


def stream_file(path: str, *, content_type: str = 'application/octet-stream',
                filename: str | None = None, range_header: str | None = None,
                inline: bool = False) -> HttpResponse:
    """Django 流式文件响应（开发回退；支持单段 Range / 206 / Content-Range）。"""
    file_size = os.path.getsize(path)
    rng = _parse_range(range_header, file_size)

    if rng is not None:
        start, end = rng
        fh = open(path, 'rb')
        fh.seek(start)
        length = end - start + 1
        resp = FileResponse(_file_iterator(fh, length), status=206,
                            content_type=content_type)
        resp['Content-Range'] = f'bytes {start}-{end}/{file_size}'
        resp['Content-Length'] = length
        resp['Accept-Ranges'] = 'bytes'
    else:
        resp = FileResponse(open(path, 'rb'), content_type=content_type)
        resp['Content-Length'] = file_size
        resp['Accept-Ranges'] = 'bytes'

    if filename:
        resp['Content-Disposition'] = content_disposition(filename, inline=inline)
    resp['Last-Modified'] = formatdate(os.path.getmtime(path), usegmt=True)
    return resp


def serve_file(request, path: str, *, accel_prefix: str | None = None,
               filename: str | None = None,
               content_type: str = 'application/octet-stream',
               inline: bool = False) -> HttpResponse:
    """统一入口：生产 X-Accel / 开发流式。

    accel_prefix 形如 '/internal-genome'；内部会拼 accel_prefix + 相对路径。
    """
    if accel_prefix and use_x_accel():
        internal_uri = accel_prefix.rstrip('/') + '/' + os.path.relpath(
            path, os.path.commonpath([path])).replace(os.sep, '/')
        return x_accel_response(internal_uri, filename=filename,
                                content_type=content_type,
                                size=os.path.getsize(path), inline=inline)
    return stream_file(path, content_type=content_type, filename=filename,
                       range_header=request.META.get('HTTP_RANGE'),
                       inline=inline)


def _file_iterator(fh, remaining: int, chunk_size: int = 64 * 1024):
    """按剩余字节数迭代读取，读完关闭句柄。"""
    try:
        while remaining > 0:
            chunk = fh.read(min(chunk_size, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk
    finally:
        fh.close()
