"""blast 域 v1 接口。"""
from rest_framework.decorators import api_view

from CottonOGD.common.response import ok, v1_api
from CottonOGD.server.blast import service


def _param(request, *names, default=None):
    for name in names:
        value = request.data.get(name)
        if value not in (None, ''):
            return value
    return default


@api_view(['POST'])
@v1_api
def search(request):
    """POST /v1/blast/search/ — 对单个基因组 BLAST 库执行序列比对。

    body: sequence, blast_type（兼容 type）, selected_genomes（首个生效）,
          data_type=genome|cds|mrna|protein, evalue, max_hits（兼容
          max_target_seqs）
    """
    return ok(service.search(
        sequence=_param(request, 'sequence'),
        blast_type=_param(request, 'blast_type', 'type'),
        selected_genomes=_param(request, 'selected_genomes'),
        data_type=_param(request, 'data_type', default='genome'),
        evalue=_param(request, 'evalue', default='1e-5'),
        max_hits=_param(request, 'max_hits', 'max_target_seqs', default='10'),
    ))