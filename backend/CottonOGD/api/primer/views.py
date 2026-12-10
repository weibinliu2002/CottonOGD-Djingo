"""primer 域 v1 接口：引物设计。"""
import json

from rest_framework.decorators import api_view

from CottonOGD.common.errors import InvalidValueError
from CottonOGD.common.response import ok, v1_api
from CottonOGD.server.primer import service


def _param(request, key, default=None):
    value = request.data.get(key)
    return default if value in (None, '') else value


def _parameters(request) -> dict:
    """parameters 支持 JSON 对象或 JSON 字符串（FormData 场景）。"""
    raw = request.data.get('parameters')
    if raw in (None, ''):
        return {}
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            raise InvalidValueError('parameters must be a JSON object') from None
        if not isinstance(parsed, dict):
            raise InvalidValueError('parameters must be a JSON object')
        return parsed
    raise InvalidValueError('parameters must be a JSON object')


@api_view(['POST'])
@v1_api
def design(request):
    """POST /v1/primer/design/ — 由序列或基因坐标设计引物。

    body: sequence | (db_id | gene_id + genome_id), sequence_id,
          parameters={productSizeMin,...}
    """
    return ok(service.design(
        sequence=_param(request, 'sequence'),
        db_id=_param(request, 'db_id'),
        gene_id=_param(request, 'gene_id', default=''),
        genome_id=_param(request, 'genome_id', default=''),
        sequence_id=_param(request, 'sequence_id', default='default_id'),
        parameters=_parameters(request),
    ))