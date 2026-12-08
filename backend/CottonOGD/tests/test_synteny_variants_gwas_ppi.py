"""批 5a 测试：synteny / variants / gwas / ppi。"""
from __future__ import annotations

import json
import os
import tempfile
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TestCase
from rest_framework.test import APIClient

from CottonOGD.models import (
    GwasAccession,
    GwasAssociation,
    GwasPhenotype,
    GwasTrait,
    Syri,
    Variant,
    VariationSet,
)
from CottonOGD.tests.helpers import assert_error, assert_ok

V1 = '/CottonOGD_api/api/v1'


def _gene(genome, chrom, start, end, block, order, strand='+'):
    return {'genome': genome, 'chr': chrom, 'start': start, 'end': end,
            'strand': strand, 'block_id': block, 'order': order}


PAIR_DATA = {
    'source_id': 'A',
    'target_id': 'B',
    'gene_count': 3,
    'sankey': {
        'nodes': [{'name': 'A01', 'genome': 'source', 'chr': 'A01'},
                  {'name': 'B01', 'genome': 'target', 'chr': 'B01'}],
        'links': [{'source': 'A01', 'target': 'B01', 'value': 2,
                   'block_id': 'A01->B01'}],
    },
    'blocks': [{'block_id': 'b1', 'score': 100,
                'source_genes': ['a1', 'a2'],
                'target_genes': ['b1']}],
    'figures': {'dotplot': 'data:image/svg+xml;base64,xx',
                 'depth': 'data:image/svg+xml;base64,yy'},
    'gene_index': {
        'a1': _gene('source', 'A01', 1, 10, 'b1', 0),
        'a2': _gene('source', 'A01', 20, 30, 'b1', 1),
        'b1': _gene('target', 'B01', 5, 15, 'b1', 0),
    },
}


class _SyntenyBase(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        os.makedirs(os.path.join(self.root, 'input'), exist_ok=True)
        self._patch = patch.multiple(
            'CottonOGD.server.synteny.service',
            SYNTENY_ROOT=self.root,
            _INPUT_DIR=os.path.join(self.root, 'input'))
        self._patch.start()
        self.addCleanup(self._patch.stop)
        self.addCleanup(self.tmp.cleanup)

    def write_pair(self, source='A', target='B', data=None):
        pair_dir = os.path.join(self.root, f'{source}_to_{target}')
        os.makedirs(pair_dir, exist_ok=True)
        with open(os.path.join(pair_dir, 'synteny.json'), 'w') as fh:
            json.dump(data or PAIR_DATA, fh)


class SyntenyApiTests(_SyntenyBase):
    def test_pairs(self):
        self.write_pair()
        data = assert_ok(self.client.get(f'{V1}/synteny/pairs/'))
        self.assertEqual(data['pairs'], [{'source': 'A', 'target': 'B'}])

    def test_genome(self):
        self.write_pair()
        data = assert_ok(self.client.post(f'{V1}/synteny/genome/', {
            'source': 'A', 'target': 'B',
        }, format='json'))
        self.assertEqual(data['source_id'], 'A')
        self.assertEqual(data['block_count'], 1)
        self.assertNotIn('blocks', data)
        self.assertIn('dotplot', data['figures'])
        self.assertIn('depth', data['figures'])

    def test_genome_include_blocks(self):
        self.write_pair()
        data = assert_ok(self.client.post(f'{V1}/synteny/genome/', {
            'source': 'A', 'target': 'B', 'include_blocks': 'true',
        }, format='json'))
        self.assertEqual(len(data['blocks']), 1)

    def test_genome_reversed(self):
        swapped = dict(PAIR_DATA)
        swapped['source_id'], swapped['target_id'] = 'B', 'A'
        self.write_pair(source='B', target='A', data=swapped)
        data = assert_ok(self.client.post(f'{V1}/synteny/genome/', {
            'reference_genome': 'A', 'query_genome': 'B',
        }, format='json'))
        self.assertTrue(data['reversed'])
        self.assertEqual(data['source_id'], 'A')
        self.assertEqual(data['target_id'], 'B')

    def test_genome_missing_params(self):
        assert_error(self.client.post(f'{V1}/synteny/genome/', {},
                                      format='json'), code=40001)

    def test_genome_not_precomputed(self):
        payload = assert_error(self.client.post(f'{V1}/synteny/genome/', {
            'source': 'A', 'target': 'B',
        }, format='json'), code=40401)
        self.assertEqual(payload['data']['pairs'], [])

    def test_genome_corrupt_json_structure_is_not_found(self):
        # 产物损坏（JSON 顶层不是对象）时按“无该方向对”返回 404，而不是 500。
        self.write_pair(data=[1, 2, 3])
        assert_error(self.client.post(f'{V1}/synteny/genome/', {
            'source': 'A', 'target': 'B',
        }, format='json'), code=40401)

    def test_genome_null_blocks_and_sankey(self):
        # 部分版本产物把 blocks / sankey 写成 null，应归一为空结构。
        data = dict(PAIR_DATA)
        data['blocks'] = None
        data['sankey'] = None
        data['gene_index'] = None
        self.write_pair(data=data)
        payload = assert_ok(self.client.post(f'{V1}/synteny/genome/', {
            'source': 'A', 'target': 'B',
        }, format='json'))
        self.assertEqual(payload['block_count'], 0)
        self.assertEqual(payload['sankey'], {'nodes': [], 'links': []})

    def test_genome_missing_ids_fall_back_to_request(self):
        # 旧产物缺 source_id / target_id 时回退到请求参数。
        data = dict(PAIR_DATA)
        data.pop('source_id')
        data.pop('target_id')
        self.write_pair(data=data)
        payload = assert_ok(self.client.post(f'{V1}/synteny/genome/', {
            'source': 'A', 'target': 'B',
        }, format='json'))
        self.assertEqual(payload['source_id'], 'A')
        self.assertEqual(payload['target_id'], 'B')

    def test_micro(self):
        self.write_pair()
        data = assert_ok(self.client.post(f'{V1}/synteny/micro/', {
            'gene_ids': ['a1'], 'source': 'A', 'target': 'B',
        }, format='json'))
        self.assertEqual([n['id'] for n in data['graph']['nodes']], ['a1'])
        self.assertEqual([g['id'] for g in data['tracks']['source']],
                         ['a1', 'a2'])
        self.assertEqual([g['id'] for g in data['tracks']['target']], ['b1'])
        self.assertEqual(len(data['graph']['links']), 1)

    def test_micro_missing_genes(self):
        assert_error(self.client.post(f'{V1}/synteny/micro/', {
            'source': 'A', 'target': 'B',
        }, format='json'), code=40001)

    def test_block(self):
        self.write_pair()
        data = assert_ok(self.client.post(f'{V1}/synteny/block/', {
            'source_genes': 'a1,a2', 'target_genes': 'b1',
            'source': 'A', 'target': 'B',
        }, format='json'))
        self.assertEqual(data['block_count'], 1)
        self.assertEqual(data['blocks'][0]['matched_source_genes'],
                         ['a1', 'a2'])

    def test_block_missing_genes(self):
        assert_error(self.client.post(f'{V1}/synteny/block/', {},
                                      format='json'), code=40001)


class VariantsApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.set = VariationSet.objects.create(name='pan', caller='v1',
                                               sample_count=10)
        Syri.objects.create(ref_genome_id=1, query_genome_id=2,
                            ref_genome_chr='A01', ref_start=100,
                            ref_end=200, query_start=10, query_end=20,
                            son_type='INV')
        self.variant = Variant.objects.create(
            set_id=self.set.id, chrom='A01', pos=150, end_pos=150,
            svtype='SNP', ref='A', alt='T', qual=30.0, filter='PASS')

    def test_syri_pairs(self):
        data = assert_ok(self.client.get(f'{V1}/variants/syri/pairs/'))
        self.assertEqual(len(data['pairs']), 1)
        self.assertEqual(data['pairs'][0]['ref_genome_id'], 1)
        self.assertEqual(data['pairs'][0]['query_genome_id'], 2)

    def test_syri_structural(self):
        data = assert_ok(self.client.get(
            f'{V1}/variants/syri/structural/',
            {'ref_genome_id': 1, 'query_genome_id': 2, 'chrom': 'A01'}))
        self.assertEqual(data['count'], 1)
        self.assertEqual(data['type_stat'], [{'son_type': 'INV', 'count': 1}])

    def test_syri_structural_missing_pair(self):
        assert_error(self.client.get(f'{V1}/variants/syri/structural/'),
                     code=40001)

    def test_syri_structural_multiple_types(self):
        Syri.objects.create(ref_genome_id=1, query_genome_id=2,
                            ref_genome_chr='A01', ref_start=300,
                            ref_end=400, query_start=30, query_end=40,
                            son_type='SYN')
        data = assert_ok(self.client.get(
            f'{V1}/variants/syri/structural/',
            {'ref_genome_id': 1, 'query_genome_id': 2, 'son_type': 'INV,SYN'}))
        self.assertEqual(data['count'], 2)

    def test_syri_sequence(self):
        Syri.objects.create(ref_genome_id=1, query_genome_id=2,
                            ref_genome_chr='A01', ref_start=500,
                            ref_end=600, query_start=50, query_end=60,
                            son_type='HDR')
        data = assert_ok(self.client.get(
            f'{V1}/variants/syri/sequence/',
            {'ref_genome_id': 1, 'query_genome_id': 2}))
        self.assertEqual(data['count'], 1)
        self.assertEqual(data['type_stat'], [{'son_type': 'HDR', 'count': 1}])

    def test_sets(self):
        data = assert_ok(self.client.get(f'{V1}/variants/sets/'))
        self.assertEqual(data['sets'][0]['name'], 'pan')

    def test_region(self):
        data = assert_ok(self.client.post(f'{V1}/variants/region/', {
            'set_id': self.set.id, 'chrom': 'A01', 'start': 1, 'end': 1000,
        }, format='json'))
        self.assertEqual(data['count'], 1)
        self.assertEqual(data['rows'][0]['svtype'], 'SNP')

    def test_region_missing_set(self):
        assert_error(self.client.get(f'{V1}/variants/region/'), code=40001)

    def test_detail(self):
        data = assert_ok(self.client.get(
            f'{V1}/variants/detail/', {'id': self.variant.id}))
        self.assertEqual(data['alt'], 'T')

    def test_detail_missing(self):
        assert_error(self.client.get(f'{V1}/variants/detail/'), code=40001)

    def test_detail_not_found(self):
        assert_error(self.client.get(f'{V1}/variants/detail/', {'id': 9999}),
                     code=40401)

    def test_density(self):
        data = assert_ok(self.client.post(f'{V1}/variants/density/', {
            'set_id': self.set.id, 'chrom': 'A01', 'start': 1, 'end': 200,
            'bins': 2,
        }, format='json'))
        self.assertEqual(data['total'], 1)
        self.assertEqual(len(data['histogram']), 2)

    def test_density_bad_range(self):
        assert_error(self.client.post(f'{V1}/variants/density/', {
            'set_id': self.set.id, 'chrom': 'A01', 'start': 200, 'end': 100,
        }, format='json'), code=40002)

    @patch('CottonOGD.server.variants.service.run_cmd')
    @patch('CottonOGD.server.variants.service.os.path.exists',
           return_value=True)
    @patch('CottonOGD.server.variants.service.VariationFile.objects.filter')
    def test_genotype(self, mock_filter, _exists, mock_run):
        mock_filter.return_value = [SimpleNamespace(path='/data/x.vcf.gz')]
        mock_run.side_effect = [
            '#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tS1\tS2\n',
            'GHIR_A01\t150\trs1\tA\tT\t30\tPASS\t.\tGT\t0/1\t1/1\n',
        ]
        data = assert_ok(self.client.post(f'{V1}/variants/genotype/', {
            'set_id': 2, 'chrom': 'A01', 'pos': 150,
        }, format='json'))
        self.assertEqual(data['samples'], ['S1', 'S2'])
        self.assertEqual(data['records'][0]['genotypes'],
                         {'S1': '0/1', 'S2': '1/1'})
        self.assertEqual(mock_run.call_args_list[0].args[0],
                         ['tabix', '-H', '/data/x.vcf.gz', 'GHIR_A01:150-150'])

    def test_genotype_chrom_required(self):
        assert_error(self.client.post(f'{V1}/variants/genotype/', {
            'set_id': 2,
        }, format='json'), code=40001)

    def test_genotype_bad_chrom(self):
        assert_error(self.client.post(f'{V1}/variants/genotype/', {
            'set_id': 2, 'chrom': 'chr1', 'pos': 150,
        }, format='json'), code=40002)


class GwasApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.trait = GwasTrait.objects.create(code='FE', name='Fiber')
        self.acc = GwasAccession.objects.create(name='ACC1',
                                                species='G. hirsutum')
        GwasPhenotype.objects.create(accession_id=self.acc.id,
                                     trait_id=self.trait.id, value=1.5)
        GwasAssociation.objects.create(trait_id=self.trait.id, chrom='A01',
                                       pos=100, pvalue=0.001)

    def test_traits(self):
        data = assert_ok(self.client.get(f'{V1}/gwas/traits/'))
        self.assertEqual(data['traits'][0]['code'], 'FE')

    def test_accessions_filtered(self):
        data = assert_ok(self.client.get(f'{V1}/gwas/accessions/',
                                         {'species': 'G. hirsutum'}))
        self.assertEqual(len(data['accessions']), 1)
        data = assert_ok(self.client.get(f'{V1}/gwas/accessions/',
                                         {'species': 'nope'}))
        self.assertEqual(data['accessions'], [])

    def test_phenotype(self):
        data = assert_ok(self.client.get(f'{V1}/gwas/phenotype/',
                                         {'trait_code': 'FE'}))
        self.assertEqual(data['rows'][0]['accession'], 'ACC1')
        self.assertEqual(data['rows'][0]['value'], 1.5)

    def test_phenotype_unknown_trait(self):
        assert_error(self.client.get(f'{V1}/gwas/phenotype/',
                                     {'trait_code': 'ZZ'}), code=40401)

    def test_markers_requires_set(self):
        assert_error(self.client.get(f'{V1}/gwas/markers/'), code=40001)

    def test_associations(self):
        data = assert_ok(self.client.get(f'{V1}/gwas/associations/',
                                         {'trait_code': 'FE'}))
        self.assertEqual(data['count'], 1)

    def test_associations_bad_threshold(self):
        assert_error(self.client.get(f'{V1}/gwas/associations/',
                                     {'threshold': 'abc'}), code=40002)


class PpiApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.payload = {'gene_ids': ['g1'], 'genome_id': 'GenomeA'}

    def test_missing_genome(self):
        assert_error(self.client.post(f'{V1}/ppi/string/',
                                      {'gene_ids': ['g1']}, format='json'),
                     code=40001)

    def test_gene_ids_not_list(self):
        assert_error(self.client.post(f'{V1}/ppi/string/', {
            'gene_ids': 'g1', 'genome_id': 'GenomeA',
        }, format='json'), code=40001)

    def test_too_many_genes(self):
        assert_error(self.client.post(f'{V1}/ppi/string/', {
            'gene_ids': [f'g{i}' for i in range(301)],
            'genome_id': 'GenomeA',
        }, format='json'), code=40002)

    def test_bad_score(self):
        assert_error(self.client.post(f'{V1}/ppi/string/', {
            'gene_ids': ['g1'], 'genome_id': 'GenomeA',
            'score_threshold': 10,
        }, format='json'), code=40002)

    @patch('CottonOGD.server.ppi.service.string_service')
    def test_success(self, mock_string):
        mock_string.resolve_taxon.return_value = '3635'
        mock_string.map_genes_to_string.return_value = (
            {'g1': {'string_id': '3635.x'}}, [])
        mock_string.fetch_interactions.return_value = [{'a': 1}]
        mock_string.build_cytoscape_network.return_value = {
            'nodes': [{'id': 'g1'}], 'edges': []}
        data = assert_ok(self.client.post(
            f'{V1}/ppi/string/', self.payload, format='json'))
        self.assertEqual(data['stats']['mapped_genes'], 1)
        self.assertEqual(data['stats']['edges'], 0)

    @patch('CottonOGD.server.ppi.service.string_service')
    def test_no_mapping(self, mock_string):
        mock_string.resolve_taxon.return_value = '3635'
        mock_string.map_genes_to_string.return_value = ({}, ['g1'])
        assert_error(self.client.post(f'{V1}/ppi/string/', self.payload,
                                      format='json'), code=40401)

    @patch('CottonOGD.server.ppi.service.string_service')
    def test_upstream_timeout(self, mock_string):
        import requests
        mock_string.resolve_taxon.return_value = '3635'
        mock_string.map_genes_to_string.return_value = (
            {'g1': {'string_id': '3635.x'}}, [])
        mock_string.fetch_interactions.side_effect = requests.Timeout()
        assert_error(self.client.post(f'{V1}/ppi/string/', self.payload,
                                      format='json'), code=50401)

    @patch('CottonOGD.server.ppi.service.string_service')
    def test_upstream_connection_error(self, mock_string):
        import requests
        mock_string.resolve_taxon.return_value = '3635'
        mock_string.map_genes_to_string.return_value = (
            {'g1': {'string_id': '3635.x'}}, [])
        mock_string.fetch_interactions.side_effect = requests.ConnectionError()
        assert_error(self.client.post(f'{V1}/ppi/string/', self.payload,
                                      format='json'), code=50201)

    @patch('CottonOGD.server.ppi.service.string_service')
    def test_partial_unmapped_note(self, mock_string):
        mock_string.resolve_taxon.return_value = '3635'
        mock_string.map_genes_to_string.return_value = (
            {'g1': {'string_id': '3635.x'}}, ['g2', 'g3'])
        mock_string.fetch_interactions.return_value = []
        mock_string.build_cytoscape_network.return_value = {
            'nodes': [{'data': {'id': 'g1', 'label': 'g1'}}], 'edges': []}
        data = assert_ok(self.client.post(
            f'{V1}/ppi/string/',
            {'gene_ids': ['g1', 'g2', 'g3'], 'genome_id': 'GenomeA'},
            format='json'))
        self.assertEqual(data['stats']['unmapped_genes'], 2)
        self.assertIn('g2', data['note'])

    @patch('CottonOGD.server.ppi.service.string_service')
    def test_no_edges_still_returns_nodes(self, mock_string):
        mock_string.resolve_taxon.return_value = '3635'
        mock_string.map_genes_to_string.return_value = (
            {'g1': {'string_id': '3635.x'}}, [])
        mock_string.fetch_interactions.return_value = []
        mock_string.build_cytoscape_network.return_value = {
            'nodes': [{'data': {'id': 'g1', 'label': 'g1'}}], 'edges': []}
        data = assert_ok(self.client.post(f'{V1}/ppi/string/', self.payload,
                                          format='json'))
        self.assertEqual(data['stats']['edges'], 0)
        self.assertEqual(len(data['elements']['nodes']), 1)

    def test_gene_ids_non_string_elem(self):
        assert_error(self.client.post(f'{V1}/ppi/string/', {
            'gene_ids': ['g1', 123], 'genome_id': 'GenomeA',
        }, format='json'), code=40001)

    def test_gene_ids_empty_list(self):
        assert_error(self.client.post(f'{V1}/ppi/string/', {
            'gene_ids': [], 'genome_id': 'GenomeA',
        }, format='json'), code=40001)

    def test_empty_genome_id(self):
        assert_error(self.client.post(f'{V1}/ppi/string/', {
            'gene_ids': ['g1'], 'genome_id': '   ',
        }, format='json'), code=40001)

    @patch('CottonOGD.server.ppi.service.string_service')
    def test_genome_without_string_mapping(self, mock_string):
        mock_string.resolve_taxon.return_value = None
        assert_error(self.client.post(f'{V1}/ppi/string/', {
            'gene_ids': ['g1'], 'genome_id': 'UnknownGenome_XYZ',
        }, format='json'), code=40002)

    @patch('CottonOGD.server.ppi.service.string_service')
    def test_mapping_runtime_error(self, mock_string):
        mock_string.resolve_taxon.return_value = '3635'
        mock_string.map_genes_to_string.side_effect = RuntimeError('no trembl')
        assert_error(self.client.post(f'{V1}/ppi/string/', self.payload,
                                      format='json'), code=40002)

    @patch('CottonOGD.server.ppi.service.string_service')
    def test_cytoscape_structure(self, mock_string):
        from CottonOGD.server import string_service as real
        mapping = {
            'geneA': {'string_id': '3635.A1', 'preferred_name': 'GeneA'},
            'geneB': {'string_id': '3635.B1', 'preferred_name': 'GeneB'},
            'geneC': {'string_id': '3635.C1', 'preferred_name': 'GeneC'},
        }
        mock_string.resolve_taxon.return_value = '3635'
        mock_string.map_genes_to_string.return_value = (mapping, [])
        mock_string.fetch_interactions.return_value = [
            {'stringId_A': '3635.A1', 'stringId_B': '3635.B1',
             'score': 0.85},
            {'stringId_A': '3635.B1', 'stringId_B': '3635.C1',
             'score': 0.72},
        ]
        mock_string.build_cytoscape_network.side_effect = \
            real.build_cytoscape_network
        data = assert_ok(self.client.post(f'{V1}/ppi/string/', {
            'gene_ids': ['geneA', 'geneB', 'geneC'],
            'genome_id': 'GenomeA',
        }, format='json'))
        nodes = data['elements']['nodes']
        edges = data['elements']['edges']
        node_ids = [n['data']['id'] for n in nodes]
        self.assertEqual(len(node_ids), len(set(node_ids)))
        self.assertEqual(len(node_ids), 3)
        edge_ids = [e['data']['id'] for e in edges]
        self.assertEqual(len(edge_ids), len(set(edge_ids)))
        node_set = set(node_ids)
        for edge in edges:
            self.assertIn(edge['data']['source'], node_set)
            self.assertIn(edge['data']['target'], node_set)
            self.assertIsInstance(edge['data']['score'], int)
            self.assertGreaterEqual(edge['data']['score'], 0)
            self.assertLessEqual(edge['data']['score'], 1000)
        for node in nodes:
            self.assertIn('id', node['data'])
            self.assertIn('label', node['data'])