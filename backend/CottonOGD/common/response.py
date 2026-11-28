"""统一响应信封与 v1 API 视图装饰器。

成功：{code: 0, message: 'ok', data: {...}}
错误：{code: <int>, message: '...', data: null|{...}}

用法（api 层）：

    @api_view(['POST'])
    @v1_api
    def genes_detail(request):
        return ok(server.genes.service.detail(**parse(request)))

信封由本模块统一产出；视图函数正常 return dict/List 或 ok()/paginated()，
抛 ServiceError / Django Http404 / DRF ValidationError 均被捕获转错误信封。
"""
from __future__ import annotations

import functools
import logging
import traceback

from django.http import Http404, HttpResponseBase
from rest_framework.exceptions import APIException
from rest_framework.response import Response
from rest_framework import status as http_status

from CottonOGD.common.errors import (
    ServiceError,
    OK,
    INVALID_PARAM,
    NOT_FOUND,
    INTERNAL_ERROR,
    error_response_body,
)

logger = logging.getLogger(__name__)


def ok(data=None, *, message: str = 'ok', http_status: int = 200) -> Response:
    """成功信封。"""
    return Response({'code': OK, 'message': message, 'data': data},
                    status=http_status)


def paginated(items: list, *, total: int, limit: int, offset: int,
              message: str = 'ok', http_status: int = 200,
              extra: dict | None = None) -> Response:
    """分页成功信封：data = {items, pagination, **extra}。"""
    data = {
        'items': items,
        'pagination': {
            'total': total,
            'limit': limit,
            'offset': offset,
            'has_more': (offset + len(items)) < total,
        },
    }
    if extra:
        data.update(extra)
    return ok(data, message=message, http_status=http_status)


def created(data=None, *, message: str = 'created') -> Response:
    return ok(data, message=message, http_status=http_status.HTTP_201_CREATED)


def clamp_pagination(limit, offset, *, max_limit: int = 500):
    """limit/offset 钳制：非整数回默认，越界封顶。"""
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = 20
    try:
        offset = int(offset)
    except (TypeError, ValueError):
        offset = 0
    limit = max(1, min(limit, max_limit))
    offset = max(0, offset)
    return limit, offset


_clamp_limit_offset = clamp_pagination  # 兼容旧名


def _error_response(err: ServiceError) -> Response:
    return Response(error_response_body(err), status=err.http_status)


def _wrap_drf_exception(exc: APIException) -> Response:
    """DRF APIException -> 统一错误信封（保留原 HTTP 状态）。"""
    http = exc.status_code
    if http == 400:
        code = INVALID_PARAM
    elif http == 404:
        code = NOT_FOUND
    else:
        code = http * 100
    return Response({'code': code, 'message': str(exc.detail) if getattr(exc, 'detail', None) else str(exc),
                     'data': None}, status=http)


def v1_api(view_func):
    """v1 API 视图装饰器：统一异常 -> 错误信封。

    视图可返回：
    - dict/list：自动包成 ok() 信封（200）；
    - Response（已由 ok()/paginated() 构造）：原样返回；
    - ServiceError / Http404 / APIException：转错误信封；
    - 其它异常：记录 traceback，返回 50001。
    """

    @functools.wraps(view_func)
    def wrapper(request, *args, **kwargs):
        try:
            result = view_func(request, *args, **kwargs)
        except ServiceError as err:
            return _error_response(err)
        except Http404 as exc:
            return _error_response(
                ServiceError(str(exc) or 'Not found', code=NOT_FOUND))
        except APIException as exc:
            return _wrap_drf_exception(exc)
        except Exception as exc:  # noqa: BLE001 兜底
            logger.exception('unhandled error in %s', view_func.__name__)
            if getattr(settings_guard(), 'DEBUG', False):
                return Response({'code': INTERNAL_ERROR,
                                 'message': str(exc),
                                 'data': {'traceback': traceback.format_exc()}},
                                status=500)
            return Response({'code': INTERNAL_ERROR,
                             'message': 'internal server error',
                             'data': None}, status=500)
        if isinstance(result, (Response, HttpResponseBase)):
            return result
        return ok(result)

    return wrapper


def settings_guard():
    """惰性取 settings，避免模块导入期依赖 Django 初始化。"""
    from django.conf import settings
    return settings
