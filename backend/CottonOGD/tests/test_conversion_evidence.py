"""三源证据基因 ID 转换测试。

覆盖：
  * 置信度规则（3/3、2/2、2/3、1）；
  * 目标 ID 归一（GeneMaster 精确 / 去版本号 / 转录本反查）；
  * 接口参数校验与来源可用性降级（单一来源失败不阻断其他来源）。
"""
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from CottonOGD.models import (
    GeneMaster, Species_info, TranscriptMaster, gene_info,
)
from CottonOGD.server.conversion import evidence as ev
from CottonOGD.tests.helpers import assert_ok

V1 = '/CottonOGD_api/api/v1'


SP_A = 'G.hirsutumAD1_TM-1_HAU_v1.1'
SP_B = 'G.arboreumB1_HAU_v1'


class ConfidenceTest(SimpleTestCase):
    def test_rules(self):
        self.assertEqual(ev._confidence(3, 3), 'high')
        self.assertEqual(ev._confidence(2, 2), 'high')
        self.assertEqual(ev._confidence(2, 3), 'medium')
        self.assertEqual(ev._confidence(1, 3), 'low')
        self.assertEqual(ev._confidence(1, 1), 'low')
        self.assertEqual(ev._confidence(0, 3), 'none')

    def test_combine_three_sources_agree(self):
        evidence = {
            'liftover': [{'gene_id': 'X1'}],
            'jcvi': [{'gene_id': 'rawX1', 'block_id': 'blk1'}],
            'orthofinder': [{'gene_id': 'X1.1', 'og_code': 'OG1'}],
        }
        canonical = {'X1': 'X1', 'rawX1': 'X1', 'X1.1': 'X1'}
        result = ev._combine('G1', evidence, canonical, 3)
        self.assertEqual(result['confidence'], 'high')
        self.assertEqual(len(result['candidates']), 1)
        cand = result['candidates'][0]
        self.assertEqual(cand['gene_id'], 'X1')
        self.assertEqual(cand['supporting_methods'],
                         ['jcvi', 'liftover', 'orthofinder'])
        self.assertEqual(cand['block_ids'], ['blk1'])
        self.assertEqual(cand['og_codes'], ['OG1'])

    def test_combine_two_of_three(self):
        evidence = {
            'liftover': [{'gene_id': 'X1'}],
            'jcvi': [{'gene_id': 'X1'}],
            'orthofinder': [{'gene_id': 'Y1'}],
        }
        canonical = {'X1': 'X1', 'Y1': 'Y1'}
        result = ev._combine('G1', evidence, canonical, 3)
        self.assertEqual(result['confidence'], 'medium')
        self.assertEqual([c['gene_id'] for c in result['candidates']],
                         ['X1', 'Y1'])
        self.assertEqual(result['candidates'][1]['confidence'], 'low')

    def test_combine_single_source(self):
        result = ev._combine('G1', {'jcvi': [{'gene_id': 'X1'}]},
                             {'X1': 'X1'}, 1)
        self.assertEqual(result['confidence'], 'low')

    def test_combine_empty(self):
        result = ev._combine('G1', {}, {}, 3)
        self.assertEqual(result['status'], 'unmapped')
        self.assertEqual(result['confidence'], 'none')


class ParseMethodsTest(SimpleTestCase):
    def test_default_and_subset(self):
        self.assertEqual(ev.parse_methods(None), (ev.METHODS, set()))
        self.assertEqual(ev.parse_methods('jcvi,orthofinder'),
                         (('jcvi', 'orthofinder'), set()))

    def test_unknown(self):
        methods, unknown = ev.parse_methods('jcvi,bogus')
        self.assertEqual(methods, ('jcvi',))
        self.assertEqual(unknown, {'bogus'})


class EvidenceViewTest(TestCase):
    URL = f'{V1}/conversion/gene-ids/evidence/'

    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.sa = Species_info.objects.create(name=SP_A, alias='alias-a')
        self.sb = Species_info.objects.create(name=SP_B, alias='alias-b')
        self.gm_a = GeneMaster.objects.create(geneid='GanoA1', genome=self.sa)
        gene_info.objects.create(id_id=self.gm_a.id, genome=self.sa, seqid='Chr1',
                                 source='x', type='gene', start=100, end=200,
                                 strand='+', phase='.', value='.')
        # 目标基因：网站基因级 ID + 转录本 ID（OrthoFinder 用）
        self.gm_b1 = GeneMaster.objects.create(geneid='GanoB1', genome=self.sb)
        self.gm_b2 = GeneMaster.objects.create(geneid='GanoB2', genome=self.sb)
        TranscriptMaster.objects.create(id_id=self.gm_b1.id,
                                        transcriptid='GanoB1.1', genome=self.sb)
        self.sources = {
            'liftover': {'available': True, 'reason': '', 'chain': 'c.chain'},
            'jcvi': {'available': True, 'reason': ''},
            'orthofinder': {'available': True, 'reason': ''},
        }

    def _post(self, data):
        return self.client.post(self.URL, data, format='json')

    @mock.patch.object(ev, '_evidence_orthofinder')
    @mock.patch.object(ev, '_evidence_jcvi')
    @mock.patch.object(ev, '_evidence_liftover')
    @mock.patch.object(ev, '_sources')
    def test_three_sources_high_confidence(self, sources, liftover, jcvi, of):
        sources.return_value = self.sources
        liftover.return_value = {'GanoA1': {'genes': [{'gene_id': 'GanoB1'}]}}
        jcvi.return_value = {'GanoA1': {'candidates': [
            {'gene_id': 'evm.TU.GanoB1', 'block_id': 'blk1'}]}}
        of.return_value = {'GanoA1': {'candidates': [
            {'gene_id': 'GanoB1.1', 'og_code': 'OG1',
             'relation_type': 'one_to_one'}], 'og_codes': ['OG1']}}

        data = assert_ok(self._post(
            {'source_genome': SP_A, 'target_genome': SP_B,
             'gene_ids': ['GanoA1']}))
        result = data['results'][0]
        self.assertEqual(result['status'], 'mapped')
        self.assertEqual(result['confidence'], 'high')
        self.assertEqual(result['candidates'][0]['gene_id'], 'GanoB1')
        self.assertEqual(result['candidates'][0]['support_count'], 3)
        self.assertEqual(data['summary']['high'], 1)
        self.assertTrue(result['methods']['orthofinder']['hit'])

    @mock.patch.object(ev, '_evidence_jcvi')
    @mock.patch.object(ev, '_evidence_liftover')
    @mock.patch.object(ev, '_sources')
    def test_single_source_failure_degrades(self, sources, liftover, jcvi):
        sources.return_value = self.sources
        liftover.side_effect = RuntimeError('liftOver missing')
        jcvi.return_value = {'GanoA1': {'candidates': [
            {'gene_id': 'GanoB1', 'block_id': 'blk1'}]}}
        with mock.patch.object(ev, '_evidence_orthofinder',
                               return_value={'GanoA1': {'candidates': [
                                   {'gene_id': 'GanoB1', 'og_code': 'OG1'}],
                                   'og_codes': ['OG1']}}):
            data = assert_ok(self._post(
                {'source_genome': SP_A, 'target_genome': SP_B,
                 'gene_ids': ['GanoA1']}))
        self.assertFalse(data['sources']['liftover']['available'])
        self.assertIn('坐标转换失败', data['sources']['liftover']['reason'])
        self.assertEqual(data['results'][0]['confidence'], 'high')

    @mock.patch.object(ev, '_sources')
    def test_no_source_available(self, sources):
        sources.return_value = {
            'liftover': {'available': False, 'reason': 'no chain'},
            'jcvi': {'available': False, 'reason': 'no synteny'},
            'orthofinder': {'available': False, 'reason': 'not in run'},
        }
        r = self._post({'source_genome': SP_A, 'target_genome': SP_B,
                        'gene_ids': ['GanoA1']})
        self.assertEqual(r.status_code, 404)
        self.assertIn('sources', r.data['data'])

    @mock.patch.object(ev, '_sources')
    def test_unknown_gene(self, sources):
        sources.return_value = self.sources
        data = assert_ok(self._post(
            {'source_genome': SP_A, 'target_genome': SP_B,
             'gene_ids': ['NOPE']}))
        self.assertEqual(data['results'][0]['status'], 'not_found')
        self.assertEqual(data['summary']['none'], 1)

    def test_validation(self):
        r = self._post({'source_genome': SP_A, 'target_genome': SP_A,
                        'gene_ids': ['GanoA1']})
        self.assertEqual(r.status_code, 400)
        r = self._post({'source_genome': SP_A, 'target_genome': SP_B,
                        'gene_ids': []})
        self.assertEqual(r.status_code, 400)
        r = self._post({'source_genome': SP_A, 'target_genome': SP_B,
                        'gene_ids': ['GanoA1'], 'methods': 'bogus'})
        self.assertEqual(r.status_code, 400)
        r = self._post({'source_genome': SP_A, 'target_genome': SP_B,
                        'gene_ids': [f'G{i}' for i in range(ev.MAX_BATCH + 1)]})
        self.assertEqual(r.status_code, 400)


class ResolveAndCanonicalTest(TestCase):
    def setUp(self):
        cache.clear()
        self.sa = Species_info.objects.create(name=SP_A, alias='alias-a')
        self.sb = Species_info.objects.create(name=SP_B, alias='alias-b')

    def test_resolve_transcript_input(self):
        gm = GeneMaster.objects.create(geneid='GanoA1', genome=self.sa)
        TranscriptMaster.objects.create(id_id=gm.id, transcriptid='GanoA1.1',
                                        genome=self.sa)
        out = ev._resolve_inputs(SP_A, ['GanoA1.1'])
        self.assertEqual(out['GanoA1.1']['geneid'], 'GanoA1')
        self.assertEqual(out['GanoA1.1']['gene_master_id'], gm.id)

    def test_canonicalize_variants(self):
        GeneMaster.objects.create(geneid='GanoB1', genome=self.sb)
        gm = GeneMaster.objects.create(geneid='GanoB2', genome=self.sb)
        TranscriptMaster.objects.create(id_id=gm.id, transcriptid='GanoB2.1',
                                        genome=self.sb)
        canonical = ev._canonicalize_targets(
            SP_B, {'GanoB1', 'evm.TU.GanoB1', 'GanoB2.1', 'unknown.9'})
        self.assertEqual(canonical['GanoB1'], 'GanoB1')
        self.assertEqual(canonical['evm.TU.GanoB1'], 'GanoB1')
        self.assertEqual(canonical['GanoB2.1'], 'GanoB2')
        self.assertEqual(canonical['unknown.9'], 'unknown')

    def test_geneid_candidates(self):
        cands = ev._geneid_candidates('GanoA1')
        self.assertIn('GanoA1', cands)
        self.assertIn('GanoA1.1', cands)
        self.assertIn('GanoA1.9', cands)
