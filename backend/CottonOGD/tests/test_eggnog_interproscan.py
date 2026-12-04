"""eggNOG-mapper / InterProScan 功能注释：解析器、查询、API、导入测试。

覆盖任务二~六的要求：
- 21 列解析、'-'/空值归一、多值拆分；
- 15 列 TSV 解析、来源分类（17 种）、分页/过滤；
- XML 补充信息解析（与 TSV 关联，不重复统计）；
- API：蛋白定位、缺失/无注释状态、来源过滤、分页、整体状态；
- 导入脚本：路径由配置驱动、只解析落库、原始文件保留。
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from CottonOGD.common.errors import InvalidValueError, ValidationError
from CottonOGD.tests.helpers import assert_error, assert_ok

V1 = '/CottonOGD_api/api/v1'

# =============================================================================
# 解析器测试
# =============================================================================
class EggnogParserTests(TestCase):
    def test_parse_keeps_only_required_fields(self):
        tab = '\t'
        # 21 列；仅前 9 列中的 7 个字段会被保留，其余列（GOs/EC/KEGG/PFAMs…）丢弃
        cols = ['A_PROTEIN', '1.2.3.4', '1e-15', '8.5',
                'OG000000@1|root,KOG0001@2|b', '35493|Streptophyta', 'I',
                'Belongs to the CTL (choline transporter-like) family', '',
                'GO_A,GO_B', 'EC1', 'KOG1', 'KPG1', 'M1', 'R1', 'RR1',
                'B1', 'TC1', 'CAZY1', 'BB1', 'PFAM_A']
        header = '#' + tab.join([
            'query', 'seed_ortholog', 'evalue', 'score', 'eggNOG_OGs',
            'max_annot_lvl', 'COG_category', 'Description', 'Preferred_name',
            'GOs', 'EC', 'KEGG_ko', 'KEGG_Pathway', 'KEGG_Module',
            'KEGG_Reaction', 'KEGG_rclass', 'BRITE', 'KEGG_TC', 'CAZy',
            'BiGG_Reaction', 'PFAMs'])
        text = ('## emapper.annotations\n' + header + '\n' +
                tab.join(cols) + '\n')
        records = __import__('CottonOGD.server.annotations.functional',
                             fromlist=['parse_emapper_annotations'])
        parsed = records.parse_emapper_annotations(text)
        self.assertEqual(len(parsed), 1)
        first = parsed[0]
        # 仅 7 个必需字段（Description 保留空格/`-`；Preferred_name 空 -> None）
        self.assertEqual(first, {
            'query': 'A_PROTEIN',
            'seed_ortholog': '1.2.3.4',
            'eggnog_ogs': 'OG000000@1|root,KOG0001@2|b',
            'max_annot_lvl': '35493|Streptophyta',
            'cog_category': 'I',
            'description': 'Belongs to the CTL (choline transporter-like) family',
            'preferred_name': None,
        })
        # 其余列（evalue/score/GOs/EC/KEGG/PFAMs 及拆分列表）均已丢弃
        for dropped in ('evalue', 'score', 'gos', 'ec', 'kegg_ko', 'pfams',
                        'gos_list', 'extra_lists'):
            self.assertNotIn(dropped, first)

    def test_parse_description_with_space_and_dash(self):
        # Description 含空格与 '-'，必须按 tab 分列而非按空格拆分；Preferred_name 保留
        cols = ['B_PROTEIN', '1.2.3.4', '1e-10', '2.0', 'OG1@1|root', '1',
                'COG_X', 'DNA-directed RNA polymerase - subunit beta', 'RPOB']
        records = __import__('CottonOGD.server.annotations.functional',
                             fromlist=['parse_emapper_annotations'])
        first = records.parse_emapper_annotations('\t'.join(cols) + '\n')[0]
        self.assertEqual(first['description'],
                         'DNA-directed RNA polymerase - subunit beta')
        self.assertEqual(first['preferred_name'], 'RPOB')
        self.assertEqual(first['cog_category'], 'COG_X')

    def test_parse_empty_tokens_normalize_to_none(self):
        # 全为 '-' 的行：空值/占位统一为 None
        cols = ['C_PROTEIN', '-', '-', '-', 'OG2@1|root', '-', '-', '-', '-']
        records = __import__('CottonOGD.server.annotations.functional',
                             fromlist=['parse_emapper_annotations'])
        first = records.parse_emapper_annotations('\t'.join(cols) + '\n')[0]
        self.assertEqual(first['query'], 'C_PROTEIN')
        self.assertIsNone(first['seed_ortholog'])
        self.assertIsNone(first['max_annot_lvl'])
        self.assertIsNone(first['cog_category'])
        self.assertIsNone(first['description'])
        self.assertIsNone(first['preferred_name'])

    def test_normalize_other_empty_tokens(self):
        records = __import__('CottonOGD.server.annotations.functional',
                             fromlist=['normalize_value'])
        self.assertIsNone(records.normalize_value('-'))
        self.assertIsNone(records.normalize_value('  '))
        self.assertIsNone(records.normalize_value(None))
        self.assertEqual(records.normalize_value('KOG123'), 'KOG123')


class InterproscanParserTests(TestCase):
    def test_parse_15_columns_tiered_keeps_only_six_fields(self):
        records = __import__('CottonOGD.server.annotations.functional',
                             fromlist=['parse_interproscan_tsv_tiered'])
        tab = '\t'
        lines = [
            tab.join(['P123', 'md5', '500', 'Pfam', 'Pfam-A', 'desc-A',
                      '100', '200', '1.5', 'T', '10-01-01',
                      'IPR000001', 'desc-IPR', 'GO1,GO2', 'TP1']),
            tab.join(['P456', 'md5', '400', 'CATH-Gene3D', 'CATH-B', 'desc-B',
                      '20', '30', '0.3', 'T', '10-01-01',
                      'IPR000002', 'desc-IPR2', '', '']),
            tab.join(['P789', 'md5', '300', 'CDD', 'CDD-X', 'desc-X',
                      '5', '15', '2.0', 'T', '10-01-01',
                      'IPR000003', 'desc-IPR3', '', '']),
        ]
        text = '\n'.join(lines) + '\n'
        parsed = records.parse_interproscan_tsv_tiered(text)
        self.assertEqual(len(parsed), 3)
        first = parsed[0]
        self.assertEqual(first, {
            'protein_accession': 'P123',
            'analysis': 'Pfam',
            'signature_accession': 'Pfam-A',
            'signature_description': 'desc-A',
            'interpro_accession': 'IPR000001',
            'interpro_description': 'desc-IPR',
        })
        # 坐标/Score/E-value/Status/Date/GO/Pathway 均不保留
        for dropped in ('start', 'stop', 'score', 'status', 'date',
                        'go_annotations', 'pathway_annotations'):
            self.assertNotIn(dropped, first)
        # 空值 -> None
        second = parsed[1]
        self.assertEqual(second['signature_description'], 'desc-B')
        self.assertEqual(second['interpro_description'], 'desc-IPR2')
        self.assertNotIn('pathway_annotations', second)

    def test_parse_analysis_classification(self):
        from CottonOGD.server.annotations.interproscan import config
        from CottonOGD.server.annotations.functional import (
            INTERPROSCAN_ANALYSIS_SOURCES,
        )
        # 二级：结构域/家族/位点/指纹
        for analysis in ('Pfam', 'SMART', 'CDD', 'PANTHER',
                         'PROSITE profiles', 'PROSITE patterns',
                         'PRINTS', 'PIRSF', 'NCBIFAM', 'SFLD'):
            self.assertEqual(config.analysis_level(analysis), config.LEVEL_L2,
                             analysis)
        # 三级：结构分类/辅助预测
        for analysis in ('CATH-Gene3D', 'SUPERFAMILY', 'MobiDB-lite',
                         'COILS', 'AntiFam'):
            self.assertEqual(config.analysis_level(analysis), config.LEVEL_L3,
                             analysis)
        # 未识别来源按三级兜底
        self.assertEqual(config.analysis_level('UnknownDB'), config.LEVEL_L3)
        self.assertEqual(len(INTERPROSCAN_ANALYSIS_SOURCES), 18)

    def test_parse_xml_supplementary_info(self):
        records = __import__('CottonOGD.server.annotations.functional',
                             fromlist=['parse_interproscan_xml'])
        xml = """<?xml version="1.0"?>
<interproscan-version version="6.0.2.2">
  <protein>
    <sequence>MKQKGSQD</sequence>
    <xref id="P51133" name="Query: A_PROTEIN"/>
  </protein>
  <hit>
    <signature ac="PFAM-A" name="Pfam A" type="domain" library_release="5.0"/>
    <entry id="IPR000001" description=" description1"/>
    <locations>
      <query_start>10</query_start><query_stop>20</query_stop>
      <evalue>1e-10</evalue><score>1000</score>
    </locations>
  </hit>
</interproscan-version>
"""
        result = records.parse_interproscan_xml(xml)
        self.assertIsNotNone(result)
        self.assertEqual(result['protein_id'], 'P51133')
        self.assertEqual(result['sequence_length'], 8)
        self.assertEqual(result['signature']['PFAM-A']['type'], 'domain')
        self.assertIn('IPR000001', result['interpro'])
        self.assertEqual(result['match']['PFAM-A']['evalue'], 1e-10)
        self.assertEqual(result['match']['PFAM-A']['score'], 1000.0)

# =============================================================================
# 查询 / API 测试（gene_annotation_v2 + annotation_entry + SQLite 字典）
# =============================================================================
import json
import sqlite3

from django.db import connection


def _create_v2_tables():
    """测试库建 v2 关联表（非 Django 模型，需手动建）。annotation_source 由模型建表。

    annotation_entry 只存 accession + source_id（级别由 source.level 标注）。
    """
    # 测试库可能是 SQLite 或 MySQL，自增主键语法不同，按后端选择。
    autoinc = 'AUTO_INCREMENT' if connection.vendor == 'mysql' else 'AUTOINCREMENT'
    with connection.cursor() as c:
        c.execute(
            'CREATE TABLE IF NOT EXISTS annotation_entry ('
            f' id INTEGER PRIMARY KEY {autoinc},'
            ' accession VARCHAR(255) NOT NULL,'
            ' source_id INTEGER NOT NULL)')
        c.execute(
            'CREATE TABLE IF NOT EXISTS gene_annotation_v2 ('
            f' id INTEGER PRIMARY KEY {autoinc},'
            ' gene_id INTEGER NOT NULL,'
            ' annotation_entry_id INTEGER NOT NULL,'
            ' annotation_run_id INTEGER,'
            ' evalue DOUBLE, score DOUBLE, hit_rank INTEGER,'
            ' extra TEXT, source_id INTEGER NOT NULL)')


def _make_dict_index(tmp: str, sources: dict) -> None:
    """构造临时 SQLite 字典索引：<tmp>/v1.0.0/<source>.sqlite + current 符号链接。"""
    ver = Path(tmp) / 'v1.0.0'
    ver.mkdir(parents=True, exist_ok=True)
    for source, rows in sources.items():
        conn = sqlite3.connect(str(ver / f'{source}.sqlite'))
        conn.execute(
            'CREATE TABLE dictionary (id INTEGER PRIMARY KEY AUTOINCREMENT, '
            'accession TEXT, name TEXT, description TEXT, category TEXT, metadata TEXT)')
        for row in rows:
            acc, name, desc = row[:3]
            meta = row[3] if len(row) > 3 else None
            if isinstance(meta, (dict, list)):
                meta = json.dumps(meta, ensure_ascii=False)
            conn.execute(
                'INSERT INTO dictionary(accession, name, description, category, metadata)'
                ' VALUES (?,?,?,?,?)', (acc, name, desc, source, meta))
        conn.commit()
        conn.close()
    current = Path(tmp) / 'current'
    if current.exists() or current.is_symlink():
        current.unlink()
    os.symlink('v1.0.0', current)
    os.environ['ANNOTATION_INDEX_DIR'] = str(tmp)


def _set_v2(source_name: str, gene_id: int, accession: str,
            evalue=None, score=None, extra=None, level=None) -> None:
    """写入一条 v2 关联行（自动建 source/entry）。

    level 标注在 annotation_source.level 上（InterProScan 系）；entry 只存
    accession + source_id。
    """
    from CottonOGD.models import AnnotationSource
    src, _ = AnnotationSource.objects.get_or_create(
        name=source_name, defaults={'level': level})
    if level and src.level != level:
        src.level = level
        src.save(update_fields=['level'])
    with connection.cursor() as c:
        c.execute(
            'INSERT INTO annotation_entry(accession, source_id) VALUES (%s, %s)',
            [accession, src.id])
        entry_id = c.lastrowid
        c.execute(
            'INSERT INTO gene_annotation_v2 '
            '(gene_id, annotation_entry_id, evalue, score, hit_rank, extra, source_id)'
            ' VALUES (%s,%s,%s,%s,%s,%s,%s)',
            [gene_id, entry_id, evalue, score, None,
             json.dumps(extra, ensure_ascii=False) if extra is not None else None,
             src.id])


def _make_gene(geneid: str):
    from CottonOGD.models import GeneMaster, Species_info
    species, _ = Species_info.objects.get_or_create(name='test_genome')
    gene, _ = GeneMaster.objects.get_or_create(
        geneid=geneid, defaults={'genome': species})
    return gene


class EggnogApiTests(TestCase):
    def setUp(self):
        _create_v2_tables()
        self._tmp = tempfile.mkdtemp()
        _make_dict_index(self._tmp, {'eggnog': [
            ('KOG0001', 'OG preferred name', 'OG description', {
                'max_annot_lvl': '35493|Streptophyta',
                'COG_category': 'I',
                'Preferred_name': 'OG preferred name',
            }),
        ]})
        gene = _make_gene('GENE_A')
        # 新导入的 slim extra：仅 query/seed_ortholog/eggNOG_OGs
        _set_v2('eggnog', gene.id, 'KOG0001', evalue=1e-15, score=8.5,
                extra={'query': 'GENE_A.1', 'seed_ortholog': '1.2.3.4',
                       'eggNOG_OGs': 'KOG0001@1|root'})

    def tearDown(self):
        os.environ.pop('ANNOTATION_INDEX_DIR', None)

    def test_eggnog_by_protein_id(self):
        resp = APIClient().get(V1 + '/annotations/eggnog/',
                               {'protein_id': 'GENE_A.1'})
        self.assertEqual(resp.status_code, 200)
        assert_ok(resp)
        data = resp.json()['data']
        self.assertTrue(data['found'])
        self.assertEqual(data['gene_id'], 'GENE_A')
        self.assertEqual(len(data['annotations']), 1)
        ann = data['annotations'][0]
        self.assertEqual(ann['accession'], 'KOG0001')
        self.assertEqual(ann['description'], 'OG description')
        self.assertEqual(ann['name'], 'OG preferred name')
        self.assertEqual(ann['preferred_name'], 'OG preferred name')
        self.assertEqual(ann['cog_category'], 'I')
        self.assertEqual(ann['max_annot_lvl'], '35493|Streptophyta')
        self.assertEqual(ann['seed_ortholog'], '1.2.3.4')
        self.assertEqual(ann['eggnog_ogs'], 'KOG0001@1|root')
        # evalue 仅对历史存量行兼容读取（新导入不再写入）
        self.assertAlmostEqual(ann['evalue'], 1e-15)

    def test_eggnog_by_gene_id(self):
        resp = APIClient().get(V1 + '/annotations/eggnog/', {'gene_id': 'GENE_A'})
        assert_ok(resp)
        self.assertTrue(resp.json()['data']['found'])

    def test_eggnog_missing(self):
        resp = APIClient().get(V1 + '/annotations/eggnog/', {'protein_id': 'NO_SUCH'})
        assert_ok(resp)
        data = resp.json()['data']
        self.assertFalse(data['found'])
        self.assertEqual(data['annotations'], [])
        self.assertEqual(data['missing_reason'], 'NO_EGGNOG_ANNOTATION')

    def test_eggnog_missing_param(self):
        resp = APIClient().get(V1 + '/annotations/eggnog/')
        self.assertEqual(resp.status_code, 400)
        assert_error(resp, code=40001)

    def test_eggnog_bulk_param(self):
        resp = APIClient().post(V1 + '/annotations/eggnog/',
                                {'protein_id': ['GENE_A.1', 'GENE_A.1']},
                                format='json')
        assert_ok(resp)
        data = resp.json()['data']
        self.assertIsInstance(data, list)
        self.assertTrue(data[0]['found'])


class InterproscanApiTests(TestCase):
    def setUp(self):
        _create_v2_tables()
        self._tmp = tempfile.mkdtemp()
        _make_dict_index(self._tmp, {'interproscan': [
            ('PF00001', 'Pfam sig name', 'Pfam sig desc'),
            ('CDD-X', 'CDD sig name', 'CDD sig desc'),
            ('SMART-Y', 'SMART sig name', 'SMART sig desc'),
            ('G3D-Z', 'CATH sig name', 'CATH sig desc'),
            ('IPR000001', 'IPR one desc', 'IPR one desc'),
            ('IPR000002', 'IPR two desc', 'IPR two desc'),
        ]})
        gene = _make_gene('GENE_B')
        self.gene = gene
        # L1：基因级 IPR（source='interproscan'，level='L1'，accession 即 IPR）
        _set_v2('interproscan', gene.id, 'IPR000001', level='L1')
        _set_v2('interproscan', gene.id, 'IPR000002', level='L1')
        # L2：域/家族/位点，各成员库独立 source（pfam/cdd/smart，level='L2'）；
        # extra 只保留 ipr 关联
        _set_v2('Pfam', gene.id, 'PF00001', extra={'ipr': 'IPR000001'}, level='L2')
        _set_v2('CDD', gene.id, 'CDD-X', extra={'ipr': 'IPR000002'}, level='L2')
        _set_v2('SMART', gene.id, 'SMART-Y', level='L2')
        # L3：结构分类（source='cath-gene3d'，level='L3'）
        _set_v2('cath-gene3d', gene.id, 'G3D-Z',
                extra={'ipr': 'IPR000001'}, level='L3')

    def tearDown(self):
        os.environ.pop('ANNOTATION_INDEX_DIR', None)

    def test_matches_pagination(self):
        resp = APIClient().get(V1 + '/annotations/interproscan/matches/',
                               {'protein_id': 'GENE_B.1', 'limit': 3, 'offset': 0})
        assert_ok(resp)
        data = resp.json()['data']
        self.assertTrue(data['found'])
        self.assertEqual(data['total'], 6)  # 2 L1 + 3 L2 + 1 L3
        self.assertEqual(len(data['items']), 3)
        self.assertTrue(data['pagination']['has_more'])
        resp2 = APIClient().get(V1 + '/annotations/interproscan/matches/',
                                {'gene_id': 'GENE_B', 'limit': 3, 'offset': 3})
        data2 = resp2.json()['data']
        self.assertEqual(len(data2['items']), 3)
        self.assertFalse(data2['pagination']['has_more'])

    def test_matches_fields_and_dict_description(self):
        resp = APIClient().get(V1 + '/annotations/interproscan/matches/',
                               {'protein_id': 'GENE_B'})
        data = resp.json()['data']
        item = next(i for i in data['items'] if i['signature_accession'] == 'PF00001')
        self.assertEqual(item['level'], 'L2')
        self.assertEqual(item['analysis'], 'Pfam')
        # 字典 name 字段存签名描述（生产：name=签名名，description=IPR 整合描述）
        self.assertEqual(item['signature_description'], 'Pfam sig name')
        self.assertEqual(item['ipr_accession'], 'IPR000001')
        # 坐标/score/evalue/GO/Pathway 不再返回
        for dropped in ('start', 'stop', 'score', 'evalue',
                        'go_annotations', 'pathway_annotations'):
            self.assertNotIn(dropped, item)
        l1 = next(i for i in data['items'] if i['level'] == 'L1')
        self.assertEqual(l1['ipr_accession'], 'IPR000001')
        self.assertEqual(l1['interpro_description'], 'IPR one desc')

    def test_matches_level_filter(self):
        resp = APIClient().get(V1 + '/annotations/interproscan/matches/',
                               {'protein_id': 'GENE_B', 'level': 'L2'})
        data = resp.json()['data']
        self.assertEqual(data['total'], 3)
        self.assertTrue(all(i['level'] == 'L2' for i in data['items']))
        resp2 = APIClient().get(V1 + '/annotations/interproscan/matches/',
                                {'protein_id': 'GENE_B', 'level': 'L3'})
        self.assertEqual(resp2.json()['data']['total'], 1)

    def test_matches_analysis_filter(self):
        resp = APIClient().get(V1 + '/annotations/interproscan/matches/',
                               {'protein_id': 'GENE_B', 'analysis': 'CDD'})
        data = resp.json()['data']
        self.assertTrue(data['found'])
        self.assertEqual(data['total'], 1)
        self.assertEqual(data['items'][0]['analysis'], 'CDD')
        resp2 = APIClient().get(V1 + '/annotations/interproscan/matches/',
                                {'protein_id': 'GENE_B', 'analysis': 'BLAST'})
        self.assertFalse(resp2.json()['data']['found'])

    def test_missing_param(self):
        resp = APIClient().get(V1 + '/annotations/interproscan/matches/')
        self.assertEqual(resp.status_code, 400)
        assert_error(resp, code=40001)

    def test_protein_info_not_stored(self):
        resp = APIClient().get(V1 + '/annotations/interproscan/protein/',
                               {'protein_id': 'GENE_B'})
        assert_ok(resp)
        data = resp.json()['data']
        self.assertTrue(data['found'])
        self.assertIsNone(data['protein'])
        self.assertEqual(data['missing_reason'],
                         'PROTEIN_LEVEL_INFO_NOT_STORED')

    def test_gene_matches_route(self):
        resp = APIClient().get(
            V1 + '/annotations/interproscan/matches/gene/GENE_B/')
        assert_ok(resp)
        data = resp.json()['data']
        self.assertTrue(data['found'])
        self.assertEqual(data['total_matches'], 6)
        self.assertEqual(len(data['level1']), 2)
        self.assertEqual(len(data['level2']), 3)
        self.assertEqual(len(data['level3']), 1)
        evidence = data['ipr_evidence']
        self.assertEqual(evidence['IPR000001']['level2'],
                         [{'analysis': 'Pfam', 'signature_accession': 'PF00001'}])
        self.assertEqual(evidence['IPR000001']['level3'],
                         [{'analysis': 'CATH-Gene3D', 'signature_accession': 'G3D-Z'}])
        # 无 IPR 的命中不挂到任何 IPR
        for ipr in evidence:
            for item in evidence[ipr]['level2']:
                self.assertNotEqual(item['signature_accession'], 'SMART-Y')

    def test_annotation_tiers_route(self):
        resp = APIClient().get(V1 + '/annotations/interproscan/annotation/',
                               {'protein_id': 'GENE_B'})
        assert_ok(resp)
        data = resp.json()['data']
        self.assertTrue(data['found'])
        self.assertEqual({r['ipr_accession'] for r in data['level1']},
                         {'IPR000001', 'IPR000002'})
        self.assertEqual(len(data['level2']), 3)
        self.assertEqual(len(data['level3']), 1)
        self.assertEqual(data['ipr_evidence']['IPR000002']['level2'],
                         [{'analysis': 'CDD', 'signature_accession': 'CDD-X'}])


class FunctionalStatusAndAnalysesApiTests(TestCase):
    def setUp(self):
        _create_v2_tables()

    def test_analyses_and_status(self):
        client = APIClient()
        resp = client.get(V1 + '/annotations/functional/analyses/')
        assert_ok(resp)
        data = resp.json()['data']
        self.assertEqual(len(data['analyses']), 18)
        self.assertIn('Pfam', [a['analysis'] for a in data['analyses']])
        self.assertEqual(len(data['classes']), 3)
        self.assertEqual([c['level'] for c in data['classes']], ['L1', 'L2', 'L3'])
        self.assertEqual(len(data['levels']), 3)

        resp2 = client.get(V1 + '/annotations/functional/status/')
        assert_ok(resp2)
        status = resp2.json()['data']
        self.assertIn('eggnog_entries', status['stored'])
        self.assertIn('interproscan_entries', status['stored'])
        self.assertIn('interproscan_l1_entries', status['stored'])
        self.assertIn('interproscan_l2_entries', status['stored'])
        self.assertIn('interproscan_l3_entries', status['stored'])


# =============================================================================
# 导入测试（解析 -> 写 gene_annotation_v2；原始文件保留）
# =============================================================================
class ImportFunctionalAnnotationTests(TestCase):
    def setUp(self):
        _create_v2_tables()

    def _count_v2(self, source_name):
        from CottonOGD.models import AnnotationSource
        src = AnnotationSource.objects.filter(name=source_name).first()
        if not src:
            return 0
        with connection.cursor() as c:
            c.execute('SELECT COUNT(*) FROM gene_annotation_v2 WHERE source_id=%s',
                      [src.id])
            return c.fetchone()[0]

    def test_import_writes_v2_and_keeps_raw_files(self):
        for gid in ('X_PROTEIN', 'P2', 'P3'):
            _make_gene(gid)
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            species = 'Gossypium_hirsutum'
            emapper_path = root / 'eggnog' / species / 'eggnog.emapper.annotations'
            emapper_path.parent.mkdir(parents=True, exist_ok=True)
            emapper_path.write_text(
                '#query\tseed_ortholog\tevalue\tscore\teggNOG_OGs\n'
                '#max_annot_lvl\tCOG_category\tDescription\tPreferred_name\n'
                '#GOs\tEC\tKEGG_ko\tKEGG_Pathway\tKEGG_Module\tKEGG_Reaction\n'
                '#KEGG_rclass\tBRITE\tKEGG_TC\tCAZy\tBiGG_Reaction\tPFAMs\n'
                'X_PROTEIN\tseedX\t1e-10\t1.0\tOG001@1|root,OG001@2|b\t1\tCOG_X\t'
                'descX\t\tGO_X,GO_Y\tECX\tKO_X\tPKX\tMX\tR_X\tRR_X\tB_X\tTC_X\t'
                'CA_X\tBB_X\tPFAM_X\t\n',
                encoding='utf-8')
            tsv_path = root / 'interproscan' / species / 'result.tsv'
            tsv_path.parent.mkdir(parents=True, exist_ok=True)
            tsv_path.write_text(
                'P2\tmd5\t500\tPfam\tPFAM-A\tdesc-A\t10\t20\t1.0\tT\t2026-01-01\t'
                'IPR000001\tdesc-IPR\tGO1\t\n'
                'P3\tmd5\t400\tCDD\tCDD-X\tdesc-X\t5\t15\t2.0\tT\t2026-01-01\t'
                'IPR000002\tdesc-IPR2\t\t\n',
                encoding='utf-8')

            from django.conf import settings as s
            old_root = getattr(s, 'FUNCTIONAL_ANNOTATION_ROOT', '')
            old_debug = getattr(s, 'FUNCTIONAL_ANNOTATION_DEBUG_DIR', '')
            s.FUNCTIONAL_ANNOTATION_ROOT = str(root)
            s.FUNCTIONAL_ANNOTATION_DEBUG_DIR = str(root)
            try:
                from CottonOGD.server.annotations import functional
                r1 = functional.import_functional_annotation(species, 'eggnog')
                self.assertEqual(r1['source'], 'eggnog')
                self.assertEqual(r1['file_count'], 1)
                self.assertEqual(r1['rows_inserted'], 1)  # 一个 OG（去重）
                self.assertEqual(self._count_v2('eggnog'), 1)

                r2 = functional.import_functional_annotation(species, 'interproscan')
                self.assertEqual(r2['source'], 'interproscan')
                # 2 条原始记录 -> L1(2 个 IPR, source='interproscan')
                #                 + L2(2 个签名, 按成员库各一行 source)
                self.assertEqual(r2['rows_inserted'], 4)
                self.assertEqual(self._count_v2('interproscan'), 2)  # L1
                self.assertEqual(self._count_v2('Pfam'), 1)         # L2
                self.assertEqual(self._count_v2('CDD'), 1)          # L2
                # 旧的 domain/unifire/interpro_l1-l3 不再作为来源
                for retired in ('domain', 'unifire',
                                'interpro_l1', 'interpro_l2', 'interpro_l3'):
                    self.assertEqual(self._count_v2(retired), 0)

                # 表只存关系：extra 仅保留 ipr；坐标/score/evalue 不落库
                from CottonOGD.models import GeneMaster, AnnotationSource
                p2 = GeneMaster.objects.get(geneid='P2')
                src = AnnotationSource.objects.get(name='Pfam')
                self.assertEqual(src.level, 'L2')
                with connection.cursor() as c:
                    c.execute(
                        'SELECT extra, evalue, score FROM gene_annotation_v2 '
                        'WHERE source_id=%s AND gene_id=%s',
                        [src.id, p2.id])
                    row = c.fetchone()
                self.assertEqual(json.loads(row[0]), {'ipr': 'IPR000001'})
                self.assertIsNone(row[1])
                self.assertIsNone(row[2])
                # annotation_entry 只存 accession + source_id（描述走字典）
                with connection.cursor() as c:
                    c.execute(
                        'SELECT accession FROM annotation_entry '
                        'WHERE source_id=%s AND accession=%s',
                        [src.id, 'PFAM-A'])
                    self.assertEqual(c.fetchone()[0], 'PFAM-A')
                # L1 的 IPR 落在 source='interproscan'（level='L1'）
                l1_src = AnnotationSource.objects.get(name='interproscan')
                self.assertEqual(l1_src.level, 'L1')
                with connection.cursor() as c:
                    c.execute(
                        'SELECT accession FROM annotation_entry '
                        'WHERE source_id=%s', [l1_src.id])
                    self.assertEqual(
                        sorted(r[0] for r in c.fetchall()),
                        ['IPR000001', 'IPR000002'])

                # 原始文件保留
                self.assertTrue(emapper_path.exists())
                self.assertTrue(tsv_path.exists())
            finally:
                s.FUNCTIONAL_ANNOTATION_ROOT = old_root
                s.FUNCTIONAL_ANNOTATION_DEBUG_DIR = old_debug

    def test_import_missing_file_returns_empty(self):
        with tempfile.TemporaryDirectory() as d:
            from django.conf import settings as s
            old_root = getattr(s, 'FUNCTIONAL_ANNOTATION_ROOT', '')
            old_debug = getattr(s, 'FUNCTIONAL_ANNOTATION_DEBUG_DIR', '')
            s.FUNCTIONAL_ANNOTATION_ROOT = d
            s.FUNCTIONAL_ANNOTATION_DEBUG_DIR = d
            try:
                from CottonOGD.server.annotations import functional
                result = functional.import_functional_annotation(
                    'NoSuchSpecies', 'eggnog')
                self.assertEqual(result['file_count'], 0)
                self.assertEqual(result['rows_inserted'], 0)
            finally:
                s.FUNCTIONAL_ANNOTATION_ROOT = old_root
                s.FUNCTIONAL_ANNOTATION_DEBUG_DIR = old_debug


# =============================================================================
# 导入脚本 CLI 冒烟
# =============================================================================
class ImportScriptSmokeTests(TestCase):
    def test_import_script_module_loads(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            'import_functional_annotation',
            os.path.join(os.path.dirname(__file__), '..', '..', 'scripts',
                         'import', 'import_functional_annotation.py'))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertTrue(callable(module.import_one))
        self.assertTrue(callable(module.main))
