"""meme 域 v1 接口：接受序列 + 参数，运行 MEME/MAST，返回结构化 motif 数据。"""
import mimetypes

from django.http import FileResponse
from rest_framework.decorators import api_view

from CottonOGD.common.response import ok, v1_api
from CottonOGD.server.meme import service, results


def _param(request, *names, default=None):
    for name in names:
        value = request.data.get(name)
        if value not in (None, ''):
            return value
    return default


def _bool(value, default=False):
    if value is None or value == '':
        return default
    if isinstance(value, bool):
        return value
    return str(value).lower() in ('1', 'true', 'yes', 'on')


def _params(request):
    """Collect every recognised MEME parameter from the request body."""
    return {
        'seq_mode': _param(request, 'seq_mode'),
        'mod': _param(request, 'mod'),
        'nmotifs': _param(request, 'nmotifs'),
        'minw': _param(request, 'minw', 'min_width'),
        'maxw': _param(request, 'maxw', 'max_width'),
        'minsites': _param(request, 'minsites', 'min_sites'),
        'maxsites': _param(request, 'maxsites', 'max_sites'),
        'evt': _param(request, 'evt', 'evalue_threshold'),
        'objfun': _param(request, 'objfun', 'objective_function'),
        'markov_order': _param(request, 'markov_order', 'markov_order'),
        'prior': _param(request, 'prior'),
        'spmap': _param(request, 'spmap'),
        'revcomp': _param(request, 'revcomp'),
    }


@api_view(['POST'])
@v1_api
def search(request):
    """POST /v1/meme/search/ — run MEME motif discovery on submitted sequences.

    body:
      sequences (required) — protein FASTA text or bare sequence
      seq_mode — protein (default, 20 aa) / dna (ACGT) / rna (AACGU)
      mod, nmotifs, minw, maxw, minsites, maxsites, evt, objfun,
      markov_order, prior, spmap — MEME parameters
      run_mast (default true) — also run MAST and return hit positions
      threads (default 1, max 8) — MEME parallelism
      timeout (seconds, optional) — hard subprocess timeout
    """
    return ok(service.run_meme(
        sequences=_param(request, 'sequences', 'sequence', 'fasta'),
        params=_params(request),
        run_mast=_bool(_param(request, 'run_mast'), default=True),
        threads=_param(request, 'threads'),
        timeout=_param(request, 'timeout'),
        seq_mode=_param(request, 'seq_mode'),
    ))


@api_view(['GET'])
@v1_api
def params(request):
    """GET /v1/meme/params/ — advertise the accepted MEME parameters."""
    return ok(service.default_params())


@api_view(['GET'])
@v1_api
def groups(request):
    """List precomputed workflow groups for a genome."""
    return ok(results.groups(request.query_params.get('genome')))


@api_view(['GET'])
@v1_api
def raw(request):
    """Download the original workflow MEME XML or TXT file."""
    from CottonOGD.common.errors import ValidationError
    try:
        path = results.raw_path(group_id=request.query_params.get('group_id'),
                                genome=request.query_params.get('genome'),
                                fmt=request.query_params.get('format', 'xml'))
    except (ValueError, FileNotFoundError) as exc:
        raise ValidationError(str(exc)) from exc
    return FileResponse(path.open('rb'), as_attachment=True, filename=path.name)


@api_view(['GET'])
@v1_api
def result(request):
    """Return parsed precomputed MEME/MAST output for one group."""
    group_id = request.query_params.get('group_id')
    if not group_id:
        from CottonOGD.common.errors import ValidationError
        raise ValidationError('group_id is required')
    try:
        return ok(results.get(group_id, request.query_params.get('genome')))
    except ValueError as exc:
        from CottonOGD.common.errors import ValidationError
        raise ValidationError(str(exc)) from exc


@api_view(['GET'])
def output_file(request, run_id: str, filename: str):
    """Serve a file from an on-demand MEME run (HTML/logo/xml/txt).

    Not wrapped in @v1_api because the response is a raw file (the native MEME
    HTML embeds its own assets as data URIs, so the browser loads it in an
    iframe and we must return the file bytes directly).
    """
    from CottonOGD.common.errors import ServiceError
    from CottonOGD.common.response import _error_response

    try:
        path = service.resolve_run_file(run_id, filename)
    except ServiceError as exc:
        return _error_response(exc)

    content_type, _ = mimetypes.guess_type(path.name)
    if not content_type:
        content_type = 'application/octet-stream'
    # HTML is rendered in an iframe; other files are downloaded/embedded.
    as_attachment = not path.name.endswith('.html')
    resp = FileResponse(path.open('rb'), as_attachment=as_attachment,
                        filename=path.name, content_type=content_type)
    # Allow iframe embedding from same origin; short cache for run lifetime.
    resp['X-Content-Type-Options'] = 'nosniff'
    resp['Cache-Control'] = 'private, max-age=300'
    return resp
