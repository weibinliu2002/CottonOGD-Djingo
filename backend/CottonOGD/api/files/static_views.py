"""非 v1 信封的原始文件端点。

这些 URL 不由前端 ``api.*`` 调用，而是交给浏览器 / JBrowse / nginx 直接取字节：

* ``/jbrowse/large/<genome>/<file>``：JBrowse 3 大文件（BAM/CRAM/bgzip），支持 Range；
* ``/static/jbrowse/data/<genome>/<file>``：同上（配置文件里的绝对路径形式）；
* ``/synteny/<source>_to_<target>/work/<file>``：SyntenyTrack 读取的锚点/BED/GFF。

生产环境优先由 nginx 直出（见 ``scripts/nginx_api_v1.snippet``）；这里的实现
是开发回退，同时也是 nginx 未配置时的兜底。路径校验与流式响应统一走
``common.paths.safe_join`` 与 ``common.files.stream_file``。
"""
from __future__ import annotations

import os

from django.conf import settings
from django.http import HttpResponse, HttpResponseNotFound

from CottonOGD.common.files import stream_file
from CottonOGD.common.paths import safe_join
from CottonOGD.server.synteny import service as synteny_service

JBROWSE_ROOT = os.path.join(str(settings.BASE_DIR), 'static', 'jbrowse', 'data')

# JBrowse 只把体积大 / 需要随机访问的格式交给本端点；其余走静态文件服务。
_LARGE_FILE_EXTENSIONS = (
    '.bam', '.cram', '.vcf.gz', '.gff.gz', '.bigwig', '.beddb',
    '.tbi', '.fai', '.gzi', '.fa.gz', '.fa',
    '.paf', '.paf.gz',
)

# JBrowse 的 bgzf-filehandle / 索引适配器依赖这些 MIME；不要加 Content-Encoding，
# 让前端自己解压。
_CONTENT_TYPES = (
    ('.gff.gz', 'application/gff3+gzip'),
    ('.fa.gz', 'text/x-fasta+gzip'),
    ('.tbi', 'application/octet-stream'),
    ('.fa', 'text/x-fasta'),
    ('.fai', 'text/plain'),
    ('.gff', 'application/gff3'),
    ('.paf', 'text/plain'),
    ('.paf.gz', 'text/plain'),
)

_SYNTENY_SERVE_EXTENSIONS = (
    '.anchors', '.anchors.new', '.anchors.simple',
    '.bed', '.bed.gz', '.gff', '.gff.gz',
    '.json',
)


def _content_type(filename: str) -> str:
    for suffix, content_type in _CONTENT_TYPES:
        if filename.endswith(suffix):
            return content_type
    return 'application/octet-stream'


def serve_large_file(request, genome_name: str, filename: str):
    """Serve a JBrowse data file with single-range support."""
    if '..' in genome_name or '..' in filename:
        return HttpResponse(status=400)

    try:
        path = safe_join(JBROWSE_ROOT, genome_name, filename)
    except Exception:
        return HttpResponse(status=400)

    if not os.path.isfile(path):
        return HttpResponseNotFound('File not found')
    if not filename.endswith(_LARGE_FILE_EXTENSIONS):
        return HttpResponseNotFound('File not found')

    return stream_file(
        path,
        content_type=_content_type(filename),
        range_header=request.META.get('HTTP_RANGE'),
    )


def serve_synteny_file(request, source_id_to_target_id: str, filename: str):
    """Serve a per-pair jcvi file (``work/`` 或 pair 根目录下的 ``synteny.json``).

    先查 pair 根目录，再查 ``work/``；只允许白名单扩展名。返回原始字节，
    JBrowse 适配器直接读取响应体，因此不设 Content-Encoding。
    """
    if '_to_' not in source_id_to_target_id:
        return HttpResponse(status=400)
    source_id, target_id = source_id_to_target_id.rsplit('_to_', 1)

    if '/' in filename or '..' in filename:
        return HttpResponse(status=400)
    if not filename.endswith(_SYNTENY_SERVE_EXTENSIONS):
        return HttpResponseNotFound(
            f'no synteny file {filename} for {source_id} -> {target_id}. '
            'Available: .anchors, .anchors.new, .anchors.simple, .bed, .gff, .json')

    work_dir = synteny_service.pair_work_dir(source_id, target_id)
    pair_root = synteny_service.pair_root(source_id, target_id)
    if not os.path.isdir(work_dir) and not os.path.isdir(pair_root):
        return HttpResponseNotFound(
            f'no synteny pair dir for {source_id} -> {target_id}')

    for base in (pair_root, work_dir):
        try:
            path = safe_join(base, filename)
        except Exception:
            continue
        if os.path.isfile(path):
            with open(path, 'rb') as fh:
                body = fh.read()
            response = HttpResponse(body,
                                    content_type='application/octet-stream')
            response['Content-Length'] = str(len(body))
            response['Accept-Ranges'] = 'none'
            return response

    return HttpResponseNotFound(
        f'no synteny file {filename} for {source_id} -> {target_id}. '
        'Available: .anchors, .anchors.new, .anchors.simple, .bed, .gff, .json')