"""jbrowse 域 v1 接口。

* ``config/``：**非信封**原始 JSON，直接交给 JBrowse ``?config=<url>`` 读取；
* ``registry/``：信封响应，供前端列举可选 Assembly / Track / 比较数据 / BAM。
"""
from django.http import JsonResponse
from rest_framework.decorators import api_view

from CottonOGD.common.response import ok, v1_api
from CottonOGD.server.jbrowse import config_builder, registry


def _param(request, name, default=''):
    source = request.query_params if request.method == 'GET' else request.data
    value = source.get(name)
    return default if value in (None, '') else value


@api_view(['GET'])
def config(request):
    try:
        payload = config_builder.build_config(
            genomes=_param(request, 'genomes'),
            tracks=_param(request, 'tracks'),
            compare=_param(request, 'compare'),
            bam=_param(request, 'bam'),
            loc=_param(request, 'loc'),
        )
    except config_builder.ConfigError as exc:
        return JsonResponse({'error': str(exc)}, status=400)
    except registry.RegistryError as exc:
        return JsonResponse({'error': str(exc)}, status=503)
    response = JsonResponse(payload, json_dumps_params={'ensure_ascii': False})
    response['Cache-Control'] = 'no-store'
    return response


@api_view(['GET'])
@v1_api
def registry_view(request):
    try:
        data = registry.load_registry()
    except registry.RegistryError as exc:
        return ok({'error': str(exc)})

    genomes = []
    for name, g in data.get('genomes', {}).items():
        if g.get('legacy'):
            continue
        genomes.append({
            'name': name,
            'refCount': g.get('refCount', 0),
            'tracks': [
                {'kind': t['kind'], 'label': t['label'], 'id': t['id']}
                for t in g.get('tracks', [])
            ],
            'bam': [
                {'sample': b['sample'], 'trackId': b['trackId']}
                for b in data.get('bam', {}).get(name, [])
            ],
        })

    comparisons = [
        {'type': c['type'], 'source': c['source'], 'target': c['target']}
        for c in data.get('comparisons', [])
        if c.get('type') in ('mcscan', 'paf')
    ]

    return ok({
        'version': data.get('version'),
        'generatedAt': data.get('generatedAt'),
        'trackKinds': config_builder.ALL_TRACK_KINDS,
        'genomes': genomes,
        'comparisons': comparisons,
    })
