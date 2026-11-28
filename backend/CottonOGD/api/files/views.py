"""files 域 v1 接口：公开文件 / 个人文件 / 基因组下载。

生产环境下载优先 X-Accel-Redirect（nginx internal location），开发环境
自动回退 Django 流式响应（支持 Range）。
"""
from rest_framework.decorators import api_view

from CottonOGD.common.auth import require_user
from CottonOGD.common.errors import ValidationError
from CottonOGD.common.files import stream_file, use_x_accel, x_accel_response
from CottonOGD.common.response import ok, v1_api
from CottonOGD.server.files import service


def _truthy(value, *, default=False):
    if value in (None, ''):
        return default
    return str(value).strip().lower() not in ('0', 'false', 'no')


def _download_response(request, info, *, accel_prefix):
    if use_x_accel():
        return x_accel_response(
            accel_prefix.rstrip('/') + '/' + info['relative'],
            filename=info['filename'], content_type=info['content_type'],
            size=info['size'])
    return stream_file(info['path'], content_type=info['content_type'],
                       filename=info['filename'],
                       range_header=request.META.get('HTTP_RANGE'))


@api_view(['GET'])
@v1_api
def public_tree(request):
    """GET /v1/files/public/tree/?path= — 公开文件目录树。"""
    return ok(service.public_tree(request.query_params.get('path')))


@api_view(['GET'])
@v1_api
def public_download(request, file_id):
    """GET /v1/files/public/<id>/download/ — 公开文件下载。"""
    record = service.public_file(file_id)
    info = service.download_info(record)
    return _download_response(request, info, accel_prefix='/internal-files')


@api_view(['GET'])
@v1_api
@require_user
def my_tree(request):
    """GET /v1/files/my/tree/?path= — 个人文件目录树（owner 隔离）。"""
    return ok(service.user_tree(request.principal.user,
                                request.query_params.get('path')))


@api_view(['POST'])
@v1_api
@require_user
def my_upload(request):
    """POST /v1/files/my/upload/ — multipart：file + path + replace。"""
    uploaded = request.FILES.get('file')
    if uploaded is None:
        raise ValidationError('file is required')
    result = service.save_upload(
        request.principal.user, uploaded,
        path=request.data.get('path', ''),
        replace=_truthy(request.data.get('replace')))
    return ok(result, message='上传成功')


@api_view(['DELETE'])
@v1_api
@require_user
def my_delete(request, file_id):
    """DELETE /v1/files/my/<id>/"""
    return ok(service.delete_file(request.principal.user, file_id),
              message='文件已删除')


@api_view(['POST'])
@v1_api
@require_user
def my_move(request, file_id):
    """POST /v1/files/my/<id>/move/ — {new_path, new_name}。"""
    data = request.data
    return ok(service.move_file(
        request.principal.user, file_id,
        new_path=data.get('new_path', ''), new_name=data.get('new_name', '')),
        message='文件已移动')


@api_view(['GET'])
@v1_api
def genome_download(request, genome_id, file_type):
    """GET /v1/files/genome/<genome_id>/<file_type>/ — 基因组数据文件。"""
    info = service.genome_download(genome_id, file_type)
    return _download_response(request, info, accel_prefix='/internal-genome')
