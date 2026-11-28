"""批 1 公共件单元测试（common/*）与 v1 系统端点。"""
from __future__ import annotations

import sys
from typing import Annotated, Literal

from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient, APIRequestFactory

from CottonOGD.common.cache import hash_key, make_key
from CottonOGD.common.errors import (
    NOT_FOUND,
    INVALID_VALUE,
    ServiceError,
    ValidationError,
    error_response_body,
)
from CottonOGD.common.files import content_disposition
from CottonOGD.common.ids import clean_gene_id, dedupe, split_ids, strip_version
from CottonOGD.common.paths import safe_filename, safe_join, validate_relative_path
from CottonOGD.common.response import created, ok, paginated, v1_api
from CottonOGD.common.subprocess import run_cmd
from CottonOGD.common.text import clip_json, clip_text
from CottonOGD.common.tooling import (
    REGISTRY,
    ToolContext,
    execute_tool,
    schema_from_signature,
    tool,
)
from CottonOGD.tests.helpers import assert_ok


class EnvelopeTests(SimpleTestCase):
    def test_ok_envelope(self):
        resp = ok({'x': 1})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data, {'code': 0, 'message': 'ok', 'data': {'x': 1}})

    def test_ok_custom_message_and_status(self):
        resp = ok(None, message='accepted', http_status=202)
        self.assertEqual(resp.status_code, 202)
        self.assertEqual(resp.data['message'], 'accepted')
        self.assertIsNone(resp.data['data'])

    def test_created(self):
        resp = created({'id': 7})
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(resp.data['code'], 0)
        self.assertEqual(resp.data['data'], {'id': 7})

    def test_paginated(self):
        resp = paginated([{'id': 1}, {'id': 2}], total=5, limit=2, offset=0,
                         extra={'query': 'q'})
        data = resp.data['data']
        self.assertEqual(data['items'], [{'id': 1}, {'id': 2}])
        self.assertEqual(data['pagination'], {
            'total': 5, 'limit': 2, 'offset': 0, 'has_more': True})
        self.assertEqual(data['query'], 'q')

    def test_paginated_last_page(self):
        data = paginated([1, 2], total=4, limit=2, offset=2).data['data']
        self.assertFalse(data['pagination']['has_more'])


class ErrorTests(SimpleTestCase):
    def test_code_to_http_mapping(self):
        err = ValidationError('bad')
        self.assertEqual(err.code, 40001)
        self.assertEqual(err.http_status, 400)
        self.assertEqual(ServiceError('gone', code=NOT_FOUND).http_status, 404)
        self.assertEqual(ServiceError('boom').http_status, 500)

    def test_error_response_body(self):
        body = error_response_body(ServiceError('nope', code=NOT_FOUND,
                                                details={'what': 'x'}))
        self.assertEqual(body, {'code': 40401, 'message': 'nope',
                                'data': {'what': 'x'}})
        plain = error_response_body(ServiceError('x', code=NOT_FOUND))
        self.assertIsNone(plain['data'])

    def test_v1_api_passthrough_dict(self):
        @v1_api
        def view(request):
            return {'hello': 'world'}

        resp = view(APIRequestFactory().get('/'))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data, {'code': 0, 'message': 'ok',
                                     'data': {'hello': 'world'}})

    def test_v1_api_catches_service_error(self):
        @v1_api
        def view(request):
            raise ServiceError('missing thing', code=NOT_FOUND)

        resp = view(APIRequestFactory().get('/'))
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(resp.data['code'], NOT_FOUND)

    def test_v1_api_catches_unexpected(self):
        @v1_api
        def view(request):
            raise RuntimeError('kaboom')

        resp = view(APIRequestFactory().get('/'))
        self.assertEqual(resp.status_code, 500)
        self.assertEqual(resp.data['code'], 50001)


class IdTests(SimpleTestCase):
    def test_split_ids(self):
        self.assertEqual(split_ids('a,b;c  d'), ['a', 'b', 'c', 'd'])
        self.assertEqual(split_ids(['a', '', ' b ']), ['a', 'b'])
        self.assertEqual(split_ids(None), [])
        self.assertEqual(split_ids(''), [])

    def test_clean_gene_id(self):
        self.assertEqual(clean_gene_id(' "Gh_A01G000100" '), 'Gh_A01G000100')
        self.assertEqual(clean_gene_id(None), '')

    def test_strip_version(self):
        self.assertEqual(strip_version('Gh_A01G000100.5'), 'Gh_A01G000100')
        self.assertEqual(strip_version('Gh_A01G000100'), 'Gh_A01G000100')
        self.assertEqual(strip_version('.1'), '.1')

    def test_dedupe_keeps_order(self):
        self.assertEqual(dedupe(['b', 'a', 'b', '', 'c']), ['b', 'a', 'c'])


class PathTests(SimpleTestCase):
    def test_validate_relative_path_ok(self):
        storage, normalized, err = validate_relative_path('a/b/')
        self.assertIsNone(err)
        self.assertEqual(storage, 'a/b')
        self.assertEqual(normalized, 'a/b/')

    def test_validate_relative_path_root(self):
        self.assertEqual(validate_relative_path(''), ('', '', None))

    def test_validate_relative_path_rejects_traversal(self):
        for bad in ('../etc', 'a/../b', '/abs', 'a//b', 'a/./b'):
            _, _, err = validate_relative_path(bad)
            self.assertIsNotNone(err, bad)

    def test_validate_relative_path_allows_cjk(self):
        storage, _, err = validate_relative_path('软件/linux/')
        self.assertIsNone(err)
        self.assertEqual(storage, '软件/linux')

    def test_safe_join(self):
        base = '/tmp/base'
        self.assertEqual(safe_join(base, 'a', 'b.txt'), '/tmp/base/a/b.txt')
        with self.assertRaises(ServiceError) as ctx:
            safe_join(base, '..', 'etc')
        self.assertEqual(ctx.exception.code, INVALID_VALUE)

    def test_safe_filename(self):
        self.assertEqual(safe_filename('a b.txt'), 'a b.txt')
        for bad in ('../x', 'a/b', '', '..'):
            with self.assertRaises(ServiceError):
                safe_filename(bad)


class FileHelperTests(SimpleTestCase):
    def test_content_disposition_rfc5987(self):
        header = content_disposition('基因.fa')
        self.assertTrue(header.startswith('attachment;'))
        self.assertIn("filename*=UTF-8''", header)
        inline = content_disposition('a.txt', inline=True)
        self.assertTrue(inline.startswith('inline;'))
        self.assertIn('filename="a.txt"', inline)


class TextTests(SimpleTestCase):
    def test_clip_text(self):
        self.assertEqual(clip_text('abc', 5), 'abc')
        out = clip_text('abcdefghij', 6)
        self.assertEqual(len(out), 6)
        out = clip_text('abcdefghij' * 5, 20)
        self.assertEqual(len(out), 20)
        self.assertTrue(out.endswith('…[truncated]'))

    def test_clip_json(self):
        self.assertEqual(clip_json({'a': 1}, 100), '{"a": 1}')
        self.assertTrue(clip_json({'a': 'x' * 100}, 20).endswith('…[truncated]'))


class SubprocessTests(SimpleTestCase):
    def test_run_cmd_returns_stdout(self):
        out = run_cmd([sys.executable, '-c', 'print("hi")'], timeout=30)
        self.assertEqual(out.strip(), 'hi')

    def test_run_cmd_nonzero_raises(self):
        with self.assertRaises(ServiceError) as ctx:
            run_cmd([sys.executable, '-c', 'import sys; sys.exit(2)'], timeout=30)
        self.assertEqual(ctx.exception.code, 50201)
        self.assertIn('exit 2', ctx.exception.message)

    def test_run_cmd_missing_binary(self):
        with self.assertRaises(ServiceError) as ctx:
            run_cmd(['definitely-not-a-binary-xyz'], timeout=10)
        self.assertEqual(ctx.exception.code, 40003)


class CacheKeyTests(SimpleTestCase):
    def test_make_key(self):
        self.assertEqual(make_key('search', 'a', 1), 'cache:search:a:1')
        self.assertEqual(make_key('session', 'abc'), 'auth_token:abc')
        self.assertEqual(make_key('unknown'), 'cache:unknown:')

    def test_hash_key_is_stable(self):
        a = hash_key('genes', {'x': [1, 2]})
        b = hash_key('genes', {'x': [1, 2]})
        self.assertEqual(a, b)
        self.assertNotEqual(a, hash_key('genes', {'x': [2, 1]}))


class ToolingTests(SimpleTestCase):
    def test_schema_from_signature(self):
        def sample(query: Annotated[str, 'gene keyword'],
                   limit: int = 10,
                   mode: Literal['fast', 'full'] = 'fast',
                   ctx: ToolContext = None):
            """Sample tool."""
            return {}

        schema = schema_from_signature(sample)
        self.assertEqual(schema['type'], 'object')
        self.assertEqual(schema['required'], ['query'])
        self.assertEqual(schema['properties']['query'],
                         {'type': 'string', 'description': 'gene keyword'})
        self.assertEqual(schema['properties']['limit']['default'], 10)
        self.assertEqual(schema['properties']['mode']['enum'], ['fast', 'full'])
        self.assertNotIn('ctx', schema['properties'])

    def test_tool_registration_and_execution(self):
        @tool(domain='test', name='test_echo_tool', description='echo text')
        def echo(text: str, times: int = 1, ctx: ToolContext | None = None):
            return {'text': text * times,
                    'session': ctx.session_uuid if ctx else None}

        spec = REGISTRY.get('test_echo_tool')
        self.assertIsNotNone(spec)
        self.assertEqual(spec.description, 'echo text')
        self.assertTrue(spec.read_only)

        result, elapsed = execute_tool(
            'test_echo_tool', '{"text": "ab", "times": 2}',
            ctx=ToolContext(session_uuid='u1'))
        self.assertEqual(result, {'text': 'abab', 'session': 'u1'})
        self.assertIsInstance(elapsed, int)

    def test_execute_unknown_tool(self):
        result, _ = execute_tool('no_such_tool_xyz', {})
        self.assertEqual(result['error'], NOT_FOUND)

    def test_execute_bad_arguments(self):
        @tool(domain='test', name='test_needs_int')
        def needs_int(n: int):
            return {'n': n}

        result, _ = execute_tool('test_needs_int', {'n': 'not-an-int'})
        self.assertEqual(result['error'], 40001)


class HealthEndpointTests(TestCase):
    def test_health(self):
        resp = APIClient().get('/CottonOGD_api/api/v1/health/')
        data = assert_ok(resp)
        self.assertEqual(data, {'status': 'ok'})

    def test_health_rejects_post(self):
        resp = APIClient().post('/CottonOGD_api/api/v1/health/')
        self.assertEqual(resp.status_code, 405)