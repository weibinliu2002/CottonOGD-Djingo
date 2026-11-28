"""Domain annotation API."""
from rest_framework.decorators import api_view

from CottonOGD.common.errors import ValidationError
from CottonOGD.common.response import ok, v1_api
from CottonOGD.server.domains import service


@api_view(['GET'])
@v1_api
def search(request):
    genome = request.query_params.get('genome')
    family = request.query_params.get('family')
    if not genome or not family:
        raise ValidationError('genome and family are required')
    try:
        return ok(service.search(genome=genome, family=family,
                                 gene=request.query_params.get('gene'),
                                 category=request.query_params.get('category', 'TF')))
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc
