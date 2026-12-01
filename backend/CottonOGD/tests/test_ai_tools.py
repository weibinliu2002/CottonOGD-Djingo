"""批 7 测试：LLM 工具框架（registry/executor）+ ai 域 API。

覆盖：
- registry 工具 schema 生成（tool_specs 形状、含 search_gene 区间参数）
- execute_tool：未知工具 40401、非法 JSON 参数 40001、区间检索命中
- GET /v1/ai/tools/：公开、返回统一信封
- POST /v1/ai/chat/：未认证 40101、未配置 LLM 50301、缺 message 40001
"""
from __future__ import annotations

from unittest.mock import patch

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from CottonOGD.common.tooling import ToolContext
from CottonOGD.models import (
    GeneMaster, Species_info,
)
from CottonOGD.server.ai.registry import execute_tool, tool_names, tool_specs
from CottonOGD.tests.helpers import assert_error, assert_ok

V1 = '/CottonOGD_api/api/v1'


class RegistryTests(TestCase):
    def test_tool_specs_shape(self):
        specs = tool_specs()
        self.assertGreater(len(specs), 0)
        for spec in specs:
            self.assertEqual(spec['type'], 'function')
            self.assertIn('name', spec['function'])
            self.assertIn('description', spec['function'])
            self.assertIn('parameters', spec['function'])
            self.assertEqual(spec['function']['parameters']['type'], 'object')

    def test_search_gene_has_region_params(self):
        specs = {s['function']['name']: s for s in tool_specs()}
        self.assertIn('search_gene', specs)
        props = specs['search_gene']['function']['parameters']['properties']
        # 区间检索参数已注册
        for key in ('query', 'genome', 'chrom', 'start', 'end'):
            self.assertIn(key, props)

    def test_tool_names_sorted(self):
        names = tool_names()
        self.assertEqual(names, sorted(names))
        self.assertIn('search_gene', names)
        self.assertIn('get_gene_detail', names)


class ExecuteToolTests(TestCase):
    def setUp(self):
        self.sp = Species_info.objects.create(name='GenomeA', alias='A')
        gm = GeneMaster.objects.create(geneid='Gh_A01G000100', genome=self.sp)
        GeneMaster.objects.filter(pk=gm.pk).update(
            alias='GenomeA_Gh_A01G000100')

    def test_unknown_tool(self):
        result, elapsed = execute_tool('does_not_exist', {}, ctx=ToolContext())
        self.assertEqual(result['error'], 40401)
        self.assertIn('unknown tool', result['message'])

    def test_invalid_json_arguments(self):
        result, _ = execute_tool('search_gene', 'not-json', ctx=ToolContext())
        self.assertEqual(result['error'], 40001)
        self.assertIn('JSON', result['message'])

    def test_region_search_hit(self):
        # 区间检索走 genemaster 坐标列，这里 mock 数据层返回命中行
        region_row = {
            'id': 1, 'geneid': 'Gh_A01G000100', 'alias': '', 'seqid': 'A01',
            'start': 100, 'end': 500, 'strand': '+',
            'genome_name': 'GenomeA',
        }
        with patch(
                'CottonOGD.server.genes.locations.genes_in_region_all',
                return_value=[region_row]):
            result, _ = execute_tool(
                'search_gene',
                {'genome': 'GenomeA', 'chrom': 'A01',
                 'start': 50, 'end': 200},
                ctx=ToolContext())
        # 命中 Gh_A01G000100（100-500 与 50-200 重叠）
        self.assertNotIn('error', result, result)
        self.assertEqual(result['match_type'], 'region')
        ids = {row['gene_id'] for row in result.get('results', [])}
        self.assertIn('Gh_A01G000100', ids)

    def test_missing_query_and_region(self):
        # 既无 query 也无区间 -> ValueError 被 executor 转为 50001
        result, _ = execute_tool('search_gene', {}, ctx=ToolContext())
        self.assertEqual(result['error'], 50001)


class AiToolsEndpointTests(TestCase):
    def setUp(self):
        self.client = APIClient()

    def test_tools_public_envelope(self):
        data = assert_ok(self.client.get(f'{V1}/ai/tools/'))
        self.assertGreater(data['count'], 0)
        self.assertEqual(len(data['tools']), data['count'])
        self.assertEqual(
            len(data['names']), data['count'])
        self.assertIn('search_gene', data['names'])


class AiChatEndpointTests(TestCase):
    def setUp(self):
        self.client = APIClient()

    def test_chat_requires_session(self):
        # 无 token -> 40101
        assert_error(self.client.post(
            f'{V1}/ai/chat/', {'message': 'hi'}, format='json'),
            code=40101)

    def test_chat_missing_message(self):
        # 带会话但缺 message -> 40001（先过认证，再校验参数）
        from CottonOGD.common.auth import create_session
        _, token = create_session()
        self.client.credentials(HTTP_AUTHORIZATION='Bearer ' + token)
        assert_error(self.client.post(
            f'{V1}/ai/chat/', {}, format='json'), code=40001)

    @override_settings(AI_CHAT_ENABLED=False)
    def test_chat_not_configured(self):
        from CottonOGD.common.auth import create_session
        _, token = create_session()
        self.client.credentials(HTTP_AUTHORIZATION='Bearer ' + token)
        assert_error(self.client.post(
            f'{V1}/ai/chat/', {'message': 'hi'}, format='json'),
            code=50301)

    def test_chat_message_too_long(self):
        from CottonOGD.common.auth import create_session
        _, token = create_session()
        self.client.credentials(HTTP_AUTHORIZATION='Bearer ' + token)
        assert_error(self.client.post(
            f'{V1}/ai/chat/', {'message': 'x' * 9000}, format='json'),
            code=40002)

    def test_chat_success_envelope(self):
        """有效会话 + 已配置 + run_ai_chat mock -> 统一信封。"""
        from CottonOGD.common.auth import create_session
        _, token = create_session()
        self.client.credentials(HTTP_AUTHORIZATION='Bearer ' + token)
        with patch('CottonOGD.api.ai.views.settings.AI_CHAT_ENABLED',
                   True), \
             patch('CottonOGD.api.ai.views.run_ai_chat',
                   return_value={'answer': 'ok', 'tool_calls': [],
                                 'history_turns': 1}):
            data = assert_ok(self.client.post(
                f'{V1}/ai/chat/', {'message': 'hi'}, format='json'))
        self.assertEqual(data['answer'], 'ok')
        self.assertEqual(data['history_turns'], 1)

    def test_chat_upstream_error(self):
        from openai import OpenAIError

        from CottonOGD.common.auth import create_session
        _, token = create_session()
        self.client.credentials(HTTP_AUTHORIZATION='Bearer ' + token)
        with patch('CottonOGD.api.ai.views.settings.AI_CHAT_ENABLED',
                   True), \
             patch('CottonOGD.api.ai.views.run_ai_chat',
                   side_effect=OpenAIError('boom')):
            assert_error(self.client.post(
                f'{V1}/ai/chat/', {'message': 'hi'}, format='json'),
                code=50201)
