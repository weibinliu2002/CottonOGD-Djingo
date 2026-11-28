"""系统级 v1 端点：健康检查。"""
from rest_framework.decorators import api_view

from CottonOGD.common.response import ok, v1_api


@api_view(['GET'])
@v1_api
def health(request):
    """GET /v1/health/ — 发布探活。"""
    return ok({'status': 'ok'})
