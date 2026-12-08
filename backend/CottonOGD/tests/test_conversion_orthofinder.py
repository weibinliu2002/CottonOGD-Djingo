"""批 5b 测试：conversion（含三源证据）与 orthofinder。"""
from __future__ import annotations

import os
import tempfile
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase, override_settings
from rest_framework.test import APIClient

from CottonOGD.models import (
    GeneMaster,
    OrthofinderDuplication,
    OrthofinderOgGene,
    OrthofinderOrthogroup,
    Species_info,
    TranscriptMaster,
)
from CottonOGD.server import orthofinder_files as ofs
from CottonOGD.server.conversion import evidence, service
from CottonOGD.server.orthofinder import service as of_service
from CottonOGD.tests.helpers import assert_error, assert_ok

V1 = '/CottonOGD_api/api/v1'
SP_A = 'G.hirsutumAD1_TM-1_HAU_v1.1'
SP_B = 'G.arboreumB1_HAU_v1'
SP_C = 'G.anomalumB1_HAU_v1'


class FakeCache:
    """隔离生产 Redis 的进程内缓存替身。"""

    def __init__(self):
        self.store = {}

    def get(self, key, default=None):
        return self.store.get(key, default)

    def set(self, key, value, timeout=None):
        self.store[key] = value


# ===========================================================================
# conversion
# ===========================================================================
class ConversionPairsTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def _patch_roots(self):
        patcher = patch.multiple(
            'CottonOGD.server.conversion.service',
            CHAIN_ROOTS=[self.tmp.name], CHAIN_INDEX_TSV='', _EXPLICIT_CHAINS={})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_pairs_empty(self):
        self._patch_roots()
        data = assert_ok(self.client.get(f'{V1}/conversion/pairs/'))
        self.assertEqual(data['count'], 0)
        self.assertEqual(data['pairs'], [])

    def test_pairs_discovered(self):
        self._patch_roots()
        pair_dir = os.path.join(self.tmp.name, 'A_to_B', 'chainnet')
        os.makedirs(pair_dir)
        with open(os.path.join(pair_dir, 'liftover.chain'), 'w') as fh:
            fh.write('chain\n')
        data = assert_ok(self.client.get(f'{V1}/conversion/pairs/'))
        self.assertEqual(data['pairs'][0]['source'], 'A')
        self.assertEqual(data['pairs'][0]['target'], 'B')

    def test_coordinate_missing_genomes(self):
        assert_error(self.client.post(f'{V1}/conversion/coordinate/', {},
                                      format='json'), code=40001)

    def test_coordinate_no_chain(self):
        self._patch_roots()
        payload = assert_error(self.client.post(
            f'{V1}/conversion/coordinate/',
            {'source_genome': 'A', 'target_genome': 'B'}, format='json'),
            code=40401)
        self.assertEqual(payload['data']['available'], [])

    def test_coordinate_bad_tool(self):
        with patch.object(service, 'discover_chains',
                          return_value={('A', 'B'): '/tmp/x.chain'}):
            assert_error(self.client.post(f'{V1}/conversion/coordinate/', {
                'source_genome': 'A', 'target_genome': 'B', 'tool': 'nope',
            }, format='json'), code=40002)

    def test_coordinate_bad_min_match(self):
        with patch.object(service, 'discover_chains',
                          return_value={('A', 'B'): '/tmp/x.chain'}), \
                patch.object(service, 'crossmap_lib_available',
                             return_value=True):
            assert_error(self.client.post(f'{V1}/conversion/coordinate/', {
                'source_genome': 'A', 'target_genome': 'B', 'min_match': 'x',
            }, format='json'), code=40002)

    def test_coordinate_min_match_nan_rejected(self):
        with patch.object(service, 'discover_chains',
                          return_value={('A', 'B'): '/tmp/x.chain'}), \
                patch.object(service, 'crossmap_lib_available',
                             return_value=True):
            assert_error(self.client.post(f'{V1}/conversion/coordinate/', {
                'source_genome': 'A', 'target_genome': 'B',
                'min_match': 'nan',
            }, format='json'), code=40002)

    def test_coordinate_min_match_out_of_range_rejected(self):
        with patch.object(service, 'discover_chains',
                          return_value={('A', 'B'): '/tmp/x.chain'}), \
                patch.object(service, 'crossmap_lib_available',
                             return_value=True):
            assert_error(self.client.post(f'{V1}/conversion/coordinate/', {
                'source_genome': 'A', 'target_genome': 'B',
                'min_map_ratio': '1.5',
            }, format='json'), code=40002)

    def test_coordinate_invalid_region_reported_inline(self):
        with patch.object(service, 'discover_chains',
                          return_value={('A', 'B'): '/tmp/x.chain'}), \
                patch.object(service, 'crossmap_lib_available',
                             return_value=True), \
                patch.object(service, 'load_chain'):
            data = assert_ok(self.client.post(f'{V1}/conversion/coordinate/', {
                'source_genome': 'A', 'target_genome': 'B',
                'chrom': 'A01', 'start': 200, 'end': 100,
            }, format='json'))
        self.assertIn('error', data)
        self.assertEqual(data['chain'], '/tmp/x.chain')

    def test_coordinate_batch_too_large(self):
        with patch.object(service, 'discover_chains',
                          return_value={('A', 'B'): '/tmp/x.chain'}), \
                patch.object(service, 'crossmap_lib_available',
                             return_value=True):
            assert_error(self.client.post(f'{V1}/conversion/coordinate/', {
                'source_genome': 'A', 'target_genome': 'B',
                'regions': [{'chr': 'A01', 'start': 1, 'end': 2}] * 5001,
            }, format='json'), code=40002)

    def test_coordinate_success(self):
        with patch.object(service, 'discover_chains',
                          return_value={('A', 'B'): '/tmp/x.chain'}), \
                patch.object(service, 'crossmap_lib_available',
                             return_value=True), \
                patch.object(service, 'load_chain'), \
                patch.object(service, 'map_query',
                             return_value=([{'chr': 'B01', 'start': 10,
                                             'end': 20}], 1.0)):
            data = assert_ok(self.client.post(f'{V1}/conversion/coordinate/', {
                'source_genome': 'A', 'target_genome': 'B',
                'chr': 'A01', 'start': 5, 'end': 15,
            }, format='json'))
        self.assertEqual(data['status'], 'mapped')
        self.assertEqual(data['target_interval'],
                         {'chr': 'B01', 'start': 10, 'end': 20})

    def test_coordinate_batch(self):
        with patch.object(service, 'discover_chains',
                          return_value={('A', 'B'): '/tmp/x.chain'}), \
                patch.object(service, 'crossmap_lib_available',
                             return_value=True), \
                patch.object(service, 'load_chain'), \
                patch.object(service, 'map_query',
                             return_value=([], 0.0)):
            data = assert_ok(self.client.post(f'{V1}/conversion/coordinate/', {
                'source_genome': 'A', 'target_genome': 'B',
                'regions': [{'chr': 'A01', 'start': 1, 'end': 2},
                            {'chr': 'A02', 'start': 3, 'end': 4}],
            }, format='json'))
        self.assertEqual(data['count'], 2)
        self.assertEqual(data['results'][0]['status'], 'unmapped')


class ConversionGeneIdTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.chain = {('A', 'B'): '/tmp/x.chain'}

    def test_gene_ids_empty(self):
        with patch.object(service, 'discover_chains',
                          return_value=self.chain), \
                patch.object(service, 'crossmap_lib_available',
                             return_value=True):
            assert_error(self.client.post(f'{V1}/conversion/gene-ids/', {
                'source_genome': 'A', 'target_genome': 'B',
            }, format='json'), code=40001)

    def test_gene_ids_success(self):
        # 三源证据全部不可用 → 走纯坐标映射回退路径（chain + map_query）
        unavailable = {
            'liftover': {'available': False, 'reason': 'no chain'},
            'jcvi': {'available': False, 'reason': 'no jcvi'},
            'orthofinder': {'available': False, 'reason': 'no of'},
        }
        with patch.object(service, 'discover_chains',
                          return_value=self.chain), \
                patch.object(service, 'crossmap_lib_available',
                             return_value=True), \
                patch.object(service, 'load_chain'), \
                patch.object(evidence, '_sources',
                             return_value=unavailable), \
                patch.object(service, 'gene_coords',
                             side_effect=lambda g, gid: (
                                 ('A01', 1, 100, '+') if gid == 'G1' else None)), \
                patch.object(service, 'map_query',
                             return_value=([{'chr': 'B01', 'start': 10,
                                             'end': 20}], 1.0)), \
                patch.object(service, 'genes_in_region',
                             return_value=[{'gene_id': 'T1', 'chr': 'B01',
                                            'start': 10, 'end': 20,
                                            'strand': '+'}]):
            data = assert_ok(self.client.post(f'{V1}/conversion/gene-ids/', {
                'source_genome': 'A', 'target_genome': 'B',
                'gene_ids': ['G1', 'G2'],
            }, format='json'))
        self.assertEqual(data['count'], 2)
        self.assertEqual(data['mapped'], 1)
        self.assertEqual(data['results'][0]['status'], 'mapped')
        self.assertEqual(data['results'][1]['status'], 'not_found')

    def test_gene_ids_batch_limit(self):
        with patch.object(service, 'discover_chains',
                          return_value=self.chain), \
                patch.object(service, 'crossmap_lib_available',
                             return_value=True):
            assert_error(self.client.post(f'{V1}/conversion/gene-ids/', {
                'source_genome': 'A', 'target_genome': 'B',
                'gene_ids': [f'G{i}' for i in range(5001)],
            }, format='json'), code=40002)


class ConversionEvidenceTests(TestCase):
    def setUp(self):
        self.client = APIClient()

    def test_confidence_rules(self):
        self.assertEqual(evidence._confidence(3, 3), 'high')
        self.assertEqual(evidence._confidence(2, 2), 'high')
        self.assertEqual(evidence._confidence(2, 3), 'medium')
        self.assertEqual(evidence._confidence(1, 3), 'low')
        self.assertEqual(evidence._confidence(0, 3), 'none')

    def test_combine_three_sources(self):
        result = evidence._combine('G1', {
            'liftover': [{'gene_id': 'X1'}],
            'jcvi': [{'gene_id': 'rawX1', 'block_id': 'blk1'}],
            'orthofinder': [{'gene_id': 'X1.1', 'og_code': 'OG1'}],
        }, {'X1': 'X1', 'rawX1': 'X1', 'X1.1': 'X1'}, evidence.METHODS)
        self.assertEqual(result['confidence'], 'high')
        cand = result['candidates'][0]
        self.assertEqual(cand['supporting_methods'],
                         ['jcvi', 'liftover', 'orthofinder'])
        self.assertEqual(cand['block_ids'], ['blk1'])
        self.assertEqual(cand['og_codes'], ['OG1'])

    def test_evidence_missing_params(self):
        assert_error(self.client.post(f'{V1}/conversion/gene-ids/evidence/',
                                      {}, format='json'), code=40001)

    def test_evidence_same_genome(self):
        assert_error(self.client.post(f'{V1}/conversion/gene-ids/evidence/', {
            'source_genome': 'A', 'target_genome': 'A', 'gene_ids': ['G1'],
        }, format='json'), code=40002)

    def test_evidence_unknown_methods(self):
        payload = assert_error(self.client.post(
            f'{V1}/conversion/gene-ids/evidence/', {
                'source_genome': 'A', 'target_genome': 'B',
                'gene_ids': ['G1'], 'methods': 'liftover,foo',
            }, format='json'), code=40002)
        self.assertEqual(payload['data']['allowed'],
                         ['liftover', 'jcvi', 'orthofinder'])

    def test_evidence_no_available_sources(self):
        with patch.object(evidence, '_sources', return_value={
                m: {'available': False, 'reason': 'x'} for m in evidence.METHODS
        }), patch.object(service, 'parse_tool_params',
                         return_value=('crossmap', 0.95, 0.0)):
            assert_error(self.client.post(
                f'{V1}/conversion/gene-ids/evidence/', {
                    'source_genome': 'A', 'target_genome': 'B',
                    'gene_ids': ['G1'],
                }, format='json'), code=40401)

    def test_evidence_not_found_gene(self):
        with patch.object(evidence, '_sources', return_value={
                'liftover': {'available': True, 'reason': '', 'chain': 'x'}
        }), patch.object(service, 'parse_tool_params',
                         return_value=('crossmap', 0.95, 0.0)), \
                patch.object(evidence, '_resolve_inputs', return_value={
                    'G1': {'input': 'G1', 'geneid': None,
                           'gene_master_id': None, 'transcripts': [],
                           'coords': None}}):
            data = assert_ok(self.client.post(
                f'{V1}/conversion/gene-ids/evidence/', {
                    'source_genome': 'A', 'target_genome': 'B',
                    'gene_ids': ['G1'], 'methods': 'liftover',
                }, format='json'))
        self.assertEqual(data['summary']['none'], 1)
        self.assertEqual(data['results'][0]['status'], 'not_found')


class ConversionUnitTests(SimpleTestCase):
    def test_dedupe_intervals(self):
        hits = [{'chr': 'B', 'start': 2, 'end': 3},
                {'chr': 'B', 'start': 2, 'end': 3},
                {'chr': 'A', 'start': 5, 'end': 6}]
        self.assertEqual(service.dedupe_intervals(hits), [
            {'chr': 'A', 'start': 5, 'end': 6},
            {'chr': 'B', 'start': 2, 'end': 3},
        ])

    def test_region_result_states(self):
        one = [{'chr': 'B', 'start': 1, 'end': 2}]
        two = one + [{'chr': 'B', 'start': 5, 'end': 6}]
        self.assertEqual(service._region_result(
            'crossmap', 'A', 'B', 'A01', 1, 2, '+', [])['status'], 'unmapped')
        self.assertEqual(service._region_result(
            'crossmap', 'A', 'B', 'A01', 1, 2, '+', one, 0.5)['status'],
            'partial')
        self.assertEqual(service._region_result(
            'crossmap', 'A', 'B', 'A01', 1, 2, '+', two)['status'], 'split')
        self.assertEqual(service._region_result(
            'crossmap', 'A', 'B', 'A01', 1, 2, '+', one, 1.0)['status'],
            'mapped')

    def test_parse_gene_ids(self):
        self.assertEqual(service.parse_gene_ids('G1, G2 G1;G3'),
                         ['G1', 'G2', 'G3'])

    def test_parse_tool_invalid(self):
        with self.assertRaises(service.InvalidValueError):
            service.parse_tool('bad')

    def test_group_target_intervals(self):
        segs = [
            {'target_chr': 'B02', 'target_start': 10, 'target_end': 20},
            {'target_chr': 'B01', 'target_start': 1, 'target_end': 5},
            {'target_chr': 'B02', 'target_start': 30, 'target_end': 35},
        ]
        grouped = service._group_target_intervals(segs)
        self.assertEqual(grouped[0], {'chr': 'B02', 'start': 10, 'end': 35})
        self.assertEqual(grouped[1], {'chr': 'B01', 'start': 1, 'end': 5})


# ===========================================================================
# orthofinder
# ===========================================================================
class OrthofinderTestBase(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.cache_patch = patch.object(of_service, 'cache', FakeCache())
        self.cache_patch.start()
        self.addCleanup(self.cache_patch.stop)
        self.sp = {
            name: Species_info.objects.create(name=name, alias=f'alias-{i}')
            for i, name in enumerate((SP_A, SP_B, SP_C))
        }
        for code, members, single in [
            ('OG1', [(SP_A, 'A1'), (SP_B, 'B1'), (SP_C, 'C1')], True),
            ('OG2', [(SP_A, 'A2'), (SP_B, 'B2')], False),
            ('OG3', [(SP_A, 'A3'), (SP_A, 'A3b'), (SP_B, 'B3')], False),
        ]:
            OrthofinderOrthogroup.objects.create(
                og_code=code, gene_count=len(members),
                species_count=len({s for s, _ in members}),
                is_single_copy=single)
            for sp, gid in members:
                OrthofinderOgGene.objects.create(
                    og_code=code, species=self.sp[sp], geneid=gid)
        # genemaster 映射：A1 -> GmA1
        gm = GeneMaster.objects.create(geneid='GmA1', genome=self.sp[SP_A])
        TranscriptMaster.objects.create(
            id_id=gm.id, transcriptid='A1', genome=self.sp[SP_A])

    def post(self, path, data):
        return self.client.post(f'{V1}{path}', data, format='json')


class OrthofinderApiTests(OrthofinderTestBase):
    def test_meta(self):
        data = assert_ok(self.client.get(f'{V1}/orthofinder/meta/'))
        self.assertEqual(len(data['species']), 3)
        self.assertEqual({s['name']: s['alias'] for s in data['species']},
                         {SP_A: 'alias-0', SP_B: 'alias-1', SP_C: 'alias-2'})

    def test_gene_orthogroups(self):
        data = assert_ok(self.post('/orthofinder/genes/orthogroups/',
                                   {'geneid': 'A1'}))
        self.assertTrue(data['found'])
        self.assertEqual(data['orthogroups'][0]['og_code'], 'OG1')
        members = data['orthogroups'][0]['species_members']
        genes = {g['ortho_gene']: g['genemaster_geneid']
                 for m in members for g in m['genes']}
        self.assertEqual(genes['A1'], 'GmA1')

    def test_gene_orthogroups_missing(self):
        assert_error(self.post('/orthofinder/genes/orthogroups/', {}),
                     code=40001)

    def test_orthogroups_search_intersection(self):
        data = assert_ok(self.post('/orthofinder/orthogroups/search/', {
            'species': [SP_A, SP_B, SP_C], 'mode': 'all',
        }))
        self.assertEqual([o['og_code'] for o in data['orthogroups']], ['OG1'])
        self.assertEqual(data['total'], 1)

    def test_orthogroups_search_union(self):
        data = assert_ok(self.post('/orthofinder/orthogroups/search/', {
            'species': [SP_A, SP_B], 'mode': 'any',
        }))
        self.assertEqual({o['og_code'] for o in data['orthogroups']},
                         {'OG1', 'OG2', 'OG3'})

    def test_orthogroups_search_bad_mode(self):
        assert_error(self.post('/orthofinder/orthogroups/search/', {
            'species': [SP_A], 'mode': 'nope',
        }), code=40002)

    def test_orthogroups_search_bad_limit(self):
        assert_error(self.post('/orthofinder/orthogroups/search/', {
            'limit': 'x',
        }), code=40002)

    def test_orthogroup_detail(self):
        data = assert_ok(self.post('/orthofinder/orthogroups/detail/', {
            'og_code': 'OG3'}))
        self.assertTrue(data['found'])
        self.assertEqual(data['relation_type'], 'one_to_many')
        self.assertEqual(data['species_members'][0]['n'], 2)

    def test_orthogroup_detail_without_genes(self):
        data = assert_ok(self.post('/orthofinder/orthogroups/detail/', {
            'og_code': 'OG1', 'include_genes': '0'}))
        self.assertNotIn('genes', data['species_members'][0])

    def test_orthogroup_detail_unknown(self):
        data = assert_ok(self.post('/orthofinder/orthogroups/detail/', {
            'og_code': 'NOPE'}))
        self.assertFalse(data['found'])

    def test_orthogroup_members_pagination(self):
        data = assert_ok(self.post('/orthofinder/orthogroups/members/', {
            'og_code': 'OG3', 'limit': 1, 'offset': 0}))
        self.assertEqual(data['total'], 3)
        self.assertEqual(len(data['members']), 1)
        self.assertTrue(data['has_more'])

    def test_genome_pair(self):
        data = assert_ok(self.post('/orthofinder/genome-pairs/', {
            'genome_a': SP_A, 'genome_b': SP_B}))
        self.assertTrue(data['found'])
        codes = {o['og_code'] for o in data['orthogroups']}
        self.assertEqual(codes, {'OG1', 'OG2', 'OG3'})

    def test_genome_pair_missing(self):
        assert_error(self.post('/orthofinder/genome-pairs/', {}), code=40001)

    @patch.object(ofs, 'orthologs_for_gene')
    def test_gene_orthologs(self, mock_orthologs):
        mock_orthologs.return_value = [{'og_code': 'OG1', 'partners': []}]
        data = assert_ok(self.post('/orthofinder/genes/orthologs/',
                                   {'geneid': 'A1'}))
        self.assertTrue(data['found'])
        self.assertEqual(data['results'][0]['species'], SP_A)

    @patch.object(ofs, 'read_hog_row')
    @patch.object(ofs, 'deepest_hog_for_gene', return_value='N1.HOG0001')
    def test_gene_hog(self, _deepest, mock_row):
        mock_row.return_value = {'node': 'N1', 'og_code': 'OG1',
                                 'parent_clade': 'N0', 'species_count': 2,
                                 'gene_count': 3}
        data = assert_ok(self.post('/orthofinder/genes/hogs/',
                                   {'geneid': 'A1'}))
        self.assertEqual(data['hogs'][0]['hog_id'], 'N1.HOG0001')

    @patch.object(ofs, 'read_hog_row')
    def test_hog_detail(self, mock_row):
        mock_row.return_value = {'hog_id': 'N1.HOG0001', 'node': 'N1'}
        data = assert_ok(self.post('/orthofinder/hogs/detail/',
                                   {'hog_id': 'N1.HOG0001'}))
        self.assertTrue(data['found'])

    @patch.object(ofs, 'read_hog_row',
                  side_effect=ofs.OrthoFinderDataError('missing'))
    def test_hog_detail_not_found(self, _mock):
        assert_error(self.post('/orthofinder/hogs/detail/',
                               {'hog_id': 'N1.HOGX'}), code=40401)

    @patch.object(ofs, 'species_tree_structure')
    def test_species_tree_json(self, mock_tree):
        mock_tree.return_value = {'newick': '(A,B);', 'root': 'N1',
                                  'leaves': ['A', 'B'],
                                  'leaf_parent': {'A': 'N1', 'B': 'N1'},
                                  'nodes': [{'id': 'N1'}]}
        data = assert_ok(self.client.get(f'{V1}/orthofinder/species/tree/'))
        self.assertEqual(data['leaf_count'], 2)
        self.assertEqual(data['nodes'], [{'id': 'N1'}])

    @patch.object(ofs, 'species_tree_newick', return_value='(A,B);')
    def test_species_tree_newick(self, _mock):
        resp = self.client.get(f'{V1}/orthofinder/species/tree/',
                               {'fmt': 'newick'})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.content, b'(A,B);')

    @patch.object(ofs, 'statistics_overall',
                  return_value={'n_species': 3})
    def test_statistics_overall(self, _mock):
        data = assert_ok(self.client.get(f'{V1}/orthofinder/statistics/'))
        self.assertEqual(data['n_species'], 3)

    def test_statistics_unknown(self):
        assert_error(self.client.get(f'{V1}/orthofinder/statistics/',
                                     {'type': 'nope'}), code=40002)

    def test_og_sequences(self):
        with tempfile.TemporaryDirectory() as tmp:
            sub = os.path.join(tmp, 'Orthogroup_Sequences')
            os.makedirs(sub)
            with open(os.path.join(sub, 'OG1.fa'), 'w') as fh:
                fh.write('>A1\nMKV\n')
            with override_settings(ORTHOFINDER_RESULTS_DIR=tmp):
                resp = self.client.get(
                    f'{V1}/orthofinder/og/OG1/sequences/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(b''.join(resp.streaming_content), b'>A1\nMKV\n')

    def test_og_sequences_missing(self):
        with tempfile.TemporaryDirectory() as tmp, \
                override_settings(ORTHOFINDER_RESULTS_DIR=tmp):
            assert_error(self.client.get(
                f'{V1}/orthofinder/og/NOPE/sequences/'), code=40401)

    @patch.object(ofs, 'read_gene_tree', return_value='(A1,B1);')
    @override_settings(ORTHOFINDER_RESULTS_DIR='')
    def test_og_tree_text(self, _mock):
        resp = self.client.get(f'{V1}/orthofinder/og/OG1/tree/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.content, b'(A1,B1);')

    def test_og_tandem(self):
        OrthofinderDuplication.objects.create(
            og_code='OG1', species_node=SP_A, dup_type='Terminal',
            support=1.0, gene_tree_node='n1', genes1='A1', genes2='A1b')
        data = assert_ok(self.client.get(f'{V1}/orthofinder/og/OG1/tandem/'))
        self.assertEqual(data['total_events'], 1)
        self.assertEqual(data['by_type'], {'Terminal': 1})
        self.assertEqual(data['species'][SP_A], [{'geneid': 'A1', 'n': 1},
                                                 {'geneid': 'A1b', 'n': 1}])

    def test_og_tandem_empty(self):
        data = assert_ok(self.client.get(f'{V1}/orthofinder/og/NOPE/tandem/'))
        self.assertEqual(data, {})

    # -- 旧 test_orthofinder_api.py 覆盖迁移 -------------------------------
    def test_orthogroups_search_og_code_filters(self):
        data = assert_ok(self.post('/orthofinder/orthogroups/search/',
                                   {'species': [SP_A], 'og_code': 'OG2'}))
        self.assertEqual([o['og_code'] for o in data['orthogroups']], ['OG2'])
        data = assert_ok(self.post('/orthofinder/orthogroups/search/',
                                   {'species': [SP_A], 'og_code_like': 'g3'}))
        self.assertEqual([o['og_code'] for o in data['orthogroups']], ['OG3'])

    def test_orthogroups_search_count_filters(self):
        data = assert_ok(self.post('/orthofinder/orthogroups/search/',
                                   {'species': [SP_A, SP_B], 'min_genes': 3}))
        self.assertEqual({o['og_code'] for o in data['orthogroups']},
                         {'OG1', 'OG3'})
        data = assert_ok(self.post('/orthofinder/orthogroups/search/', {
            'species': [SP_A, SP_B],
            'min_selected_species': 1, 'max_selected_species': 1,
        }))
        self.assertEqual(data['orthogroups'], [])
        data = assert_ok(self.post('/orthofinder/orthogroups/search/', {
            'species': [SP_A], 'min_selected_species': 1,
        }))
        self.assertEqual({o['og_code'] for o in data['orthogroups']},
                         {'OG1', 'OG2', 'OG3'})

    def test_orthogroups_search_pagination(self):
        data = assert_ok(self.post('/orthofinder/orthogroups/search/',
                                   {'species': [SP_A], 'limit': 2,
                                    'offset': 2}))
        self.assertEqual(data['total'], 3)
        self.assertEqual(len(data['orthogroups']), 1)
        self.assertFalse(data['has_more'])

    def test_orthogroups_search_no_species_browses_metadata(self):
        data = assert_ok(self.post('/orthofinder/orthogroups/search/',
                                   {'min_species': 3}))
        self.assertTrue(data['found'])
        self.assertEqual([o['og_code'] for o in data['orthogroups']], ['OG1'])

    def test_orthogroup_detail_genemaster_mapping(self):
        data = assert_ok(self.post('/orthofinder/orthogroups/detail/',
                                   {'og_code': 'OG1'}))
        genes = {m['species']: m['genes'] for m in data['species_members']}
        self.assertEqual(genes[SP_A][0]['genemaster_geneid'], 'GmA1')
        self.assertIsNone(genes[SP_B][0]['genemaster_geneid'])

    def test_orthogroup_members_species_filter(self):
        data = assert_ok(self.post('/orthofinder/orthogroups/members/', {
            'og_code': 'OG3', 'species': [SP_B]}))
        self.assertEqual([m['ortho_gene'] for m in data['members']], ['B3'])

    def test_gene_orthologs_payload(self):
        from CottonOGD.server import orthofinder_files as ofs_mod
        payload = [{'og_code': 'OG1', 'partners': [
            {'species': SP_B, 'genes': ['B1'], 'query_gene_count': 1,
             'partner_gene_count': 1, 'relation_type': 'one_to_one'}]}]
        with patch.object(ofs_mod, 'orthologs_for_gene',
                          return_value=payload) as mock_orthologs:
            data = assert_ok(self.post('/orthofinder/genes/orthologs/',
                                       {'geneid': 'A1'}))
        self.assertTrue(data['found'])
        end = data['results'][0]['orthogroups'][0]['partners'][0]
        self.assertEqual(end['genes'], ['B1'])
        mock_orthologs.assert_called_once()

    def test_genome_pair_note(self):
        data = assert_ok(self.post('/orthofinder/genome-pairs/', {
            'genome_a': SP_A, 'genome_b': SP_B}))
        self.assertEqual(data['relationship'], 'shared_orthogroup_members')
        self.assertIn('不自动互为 Ortholog', data['note'])

    def test_statistics_ortholog_pair_value(self):
        stats = {'kind': 'totals', 'species': [SP_A, SP_B],
                 'matrix': {SP_A: {SP_B: '123'}}}
        with patch.object(ofs, 'ortholog_stats', return_value=stats):
            data = assert_ok(self.client.get(f'{V1}/orthofinder/statistics/', {
                'type': 'orthologs', 'kind': 'totals',
                'species_a': SP_A, 'species_b': SP_B}))
        self.assertEqual(data['value'], '123')

    def test_og_msa_and_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            sub = os.path.join(tmp, 'MultipleSequenceAlignments')
            os.makedirs(sub)
            with open(os.path.join(sub, 'OG1.fa'), 'w') as fh:
                fh.write('>A1\nMKV\n')
            with override_settings(ORTHOFINDER_RESULTS_DIR=tmp):
                resp = self.client.get(
                    f'{V1}/orthofinder/og/OG1/msa/')
                self.assertEqual(resp.status_code, 200)
                self.assertEqual(b''.join(resp.streaming_content),
                                 b'>A1\nMKV\n')
                assert_error(self.client.get(
                    f'{V1}/orthofinder/og/OG404/msa/'), code=40401)