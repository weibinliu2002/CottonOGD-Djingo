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
    def test_parse_21_columns_and_normalize_empty(self):
        tab = '\t'
        # 21 列：query, seed_ortholog, evalue, score, eggNOG_OGs, max_annot_lvl,
        # COG_category, Description, Preferred_name, GOs, EC, KEGG_ko, KEGG_Pathway,
        # KEGG_Module, KEGG_Reaction, KEGG_rclass, BRITE, KEGG_TC, CAZy, BiGG_Reaction, PFAMs
        col1 = ['A_PROTEIN', '1.2.3.4', '1e-15', '8.5', 'OG000000',
                '5.0', '', '', '', '', '', '', '', '', '', '', '', '', '',
                '', '']
        col2 = ['1.2.3.4'] + ['-'] * 20
        data_rows = [tab.join(col1), tab.join(col2)]
        header = '#' + tab.join(['query', 'seed_ortholog', 'evalue', 'score',
                           'eggNOG_OGs', 'max_annot_lvl', 'COG_category',
                           'Description', 'Preferred_name', 'GOs', 'EC',
                           'KEGG_ko', 'KEGG_Pathway', 'KEGG_Module',
                           'KEGG_Reaction', 'KEGG_rclass', 'BRITE',
                           'KEGG_TC', 'CAZy', 'BiGG_Reaction', 'PFAMs'])
        text = ('## emapper.annotations\n' +
                header + '\n' + '\n'.join(data_rows) + '\n')
        records = __import__('CottonOGD.server.annotations.functional',
                             fromlist=['parse_emapper_annotations'])
        parsed = records.parse_emapper_annotations(text)
        self.assertEqual(len(parsed), 2)
        first = parsed[0]
        # 关键字段映射（解析层键与模型列一致，小写风格）
        self.assertEqual(first['query'], 'A_PROTEIN')
        self.assertEqual(first['seed_ortholog'], '1.2.3.4')
        self.assertEqual(first['evalue'], 1e-15)
        self.assertEqual(first['score'], 8.5)
        self.assertEqual(first['eggnog_ogs'], 'OG000000')
        self.assertEqual(first['max_annot_lvl'], '5.0')
        self.assertEqual(first['cog_category'], None)  # 空值 -> None
        self.assertEqual(first['description'], None)
        self.assertEqual(first['preferred_name'], None)
        # 空值/'-' 归一为 None（不显示为有效注释）
        self.assertIsNone(first['gos'])
        self.assertIsNone(first['ec'])
        self.assertIsNone(first['kegg_ko'])
        self.assertIsNone(first['kegg_pathway'])
        self.assertIsNone(first['pfams'])
        self.assertIsInstance(first['extra_lists'], dict)

    def test_parse_multi_value_split_into_lists(self):
        # 单行 21 列（含真实表头 '#query'）：multi 字段含逗号连接串
        tab = '\t'
        cols = ['B_PROTEIN', '1.2.3.4', '1e-10', '2.0', 'OG1', '1',
                'COG_X', '-', '-', 'GO_A,GO_B', 'EC1,EC2',
                'KOG1,KOG2,KOG3', 'KPG1,KPG2', 'M1,M2', 'R1',
                'KRR1,KRR2', 'B1', 'KTC1', 'CAZY1', 'BB1', 'PFAM_A']
        text = ('#query\tseed_ortholog\tevalue\tscore\teggNOG_OGs\n'
                '#max_annot_lvl\tCOG_category\tDescription\tPreferred_name\n'
                '#GOs\tEC\tKEGG_ko\tKEGG_Pathway\tKEGG_Module\tKEGG_Reaction\n'
                '#KEGG_rclass\tBRITE\tKEGG_TC\tCAZy\tBiGG_Reaction\tPFAMs\n'
                + tab.join(cols) + '\n')
        records = __import__('CottonOGD.server.annotations.functional',
                             fromlist=['parse_emapper_annotations'])
        parsed = records.parse_emapper_annotations(text)
        self.assertEqual(len(parsed), 1)
        first = parsed[0]
        # 原始连接串保留
        self.assertEqual(first['gos'], 'GO_A,GO_B')
        self.assertEqual(first['kegg_ko'], 'KOG1,KOG2,KOG3')
        # 多值拆分列表（键带 _list，与模型列命名一致）
        self.assertEqual(first['gos_list'], ['GO_A', 'GO_B'])
        self.assertEqual(first['ec_list'], ['EC1', 'EC2'])
        self.assertEqual(first['kegg_ko_list'], ['KOG1', 'KOG2', 'KOG3'])
        self.assertEqual(first['kegg_pathway_list'], ['KPG1', 'KPG2'])
        self.assertEqual(first.get('extra_lists', {}).get('KEGG_Reaction_list'), ['R1'])
        self.assertEqual(first['kegg_rclass_list'] if 'kegg_rclass_list' in first
                         else first['extra_lists']['KEGG_rclass_list'], ['KRR1', 'KRR2'])
        self.assertEqual(first['brite_list'] if 'brite_list' in first
                         else first['extra_lists']['BRITE_list'], ['B1'])
        self.assertEqual(first['kegg_tc_list'] if 'kegg_tc_list' in first
                         else first['extra_lists']['KEGG_TC_list'], ['KTC1'])
        self.assertEqual(first['cazy_list'], ['CAZY1'])
        self.assertEqual(first['extra_lists']['BiGG_Reaction_list'] if 'BiGG_Reaction_list' in first['extra_lists'] else [], ['BB1'])
        self.assertEqual(first['pfams_list'], ['PFAM_A'])
        self.assertEqual(first['cog_category_list'], ['COG_X'])
        # Description/Preferred_name 为 '-' -> None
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
    def test_parse_15_columns_without_header(self):
        records = __import__('CottonOGD.server.annotations.functional',
                             fromlist=['parse_interproscan_tsv'])
        tab = '\t'
        lines = [
            tab.join(['P123', 'md5', '500', 'topfam', 'Pfam-A', 'desc-A',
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
        parsed = records.parse_interproscan_tsv(text)
        self.assertEqual(len(parsed), 3)
        first = parsed[0]
        self.assertEqual(first['protein_accession'], 'P123')
        self.assertEqual(first['analysis'], 'topfam')
        self.assertEqual(first['signature_accession'], 'Pfam-A')
        self.assertEqual(first['start'], '100')
        self.assertEqual(first['stop'], '200')
        self.assertEqual(first['score'], '1.5')
        self.assertEqual(first['go_annotations'], 'GO1,GO2')
        self.assertEqual(first['pathway_annotations'], 'TP1')
        # 空值 -> None（不显示为有效注释）
        second = parsed[1]
        self.assertEqual(second['signature_description'], 'desc-B')
        self.assertIsNone(second['pathway_annotations'])
        self.assertEqual(second['status'], 'T')  # 状态 T（原始值保留）

    def test_parse_analysis_classification(self):
        records = __import__('CottonOGD.server.annotations.functional',
                             fromlist=['_source_class'])
        self.assertEqual(records._source_class('Pfam'), ('protein_family', '蛋白家族/结构域'))
        self.assertEqual(records._source_class('SMART'), ('protein_family', '蛋白家族/结构域'))
        self.assertEqual(records._source_class('CDD'), ('protein_family', '蛋白家族/结构域'))
        self.assertEqual(records._source_class('CATH-Gene3D'), ('protein_family', '蛋白家族/结构域'))
        self.assertEqual(records._source_class('SUPERFAMILY'), ('protein_family', '蛋白家族/结构域'))
        self.assertEqual(records._source_class('PANTHER'), ('protein_family', '蛋白家族/结构域'))
        self.assertEqual(records._source_class('PIRSF'), ('protein_family', '蛋白家族/结构域'))
        self.assertEqual(records._source_class('NCBIFAM'), ('protein_family', '蛋白家族/结构域'))
        self.assertEqual(records._source_class('PIRSR'), ('conservative_site', '保守位点/序列模式'))
        self.assertEqual(records._source_class('PROSITE profiles'), ('conservative_site', '保守位点/序列模式'))
        self.assertEqual(records._source_class('PRINTS'), ('conservative_site', '保守位点/序列模式'))
        self.assertEqual(records._source_class('COILS'), ('protein_feature', '蛋白特征预测'))
        self.assertEqual(records._source_class('MobiDB-lite'), ('protein_feature', '蛋白特征预测'))
        self.assertEqual(records._source_class('SFLD'), ('enzyme', '酶功能分类'))
        self.assertEqual(records._source_class('AntiFam'), ('qc_hint', '质量控制提示'))
        # 17 种来源齐全
        from CottonOGD.server.annotations.functional import INTERPROSCAN_ANALYSIS_SOURCES
        self.assertEqual(len(INTERPROSCAN_ANALYSIS_SOURCES), 17)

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
    """测试库建 v2 关联表（非 Django 模型，需手动建）。annotation_source 由模型建表。"""
    with connection.cursor() as c:
        c.execute(
            'CREATE TABLE IF NOT EXISTS annotation_entry ('
            ' id INTEGER PRIMARY KEY AUTOINCREMENT,'
            ' accession VARCHAR(255) NOT NULL,'
            ' name TEXT, description TEXT, category TEXT, metadata TEXT,'
            ' source_id INTEGER NOT NULL)')
        c.execute(
            'CREATE TABLE IF NOT EXISTS gene_annotation_v2 ('
            ' id INTEGER PRIMARY KEY AUTOINCREMENT,'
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
        for acc, name, desc in rows:
            conn.execute(
                'INSERT INTO dictionary(accession, name, description, category, metadata)'
                ' VALUES (?,?,?,?,?)', (acc, name, desc, source, None))
        conn.commit()
        conn.close()
    current = Path(tmp) / 'current'
    if current.exists() or current.is_symlink():
        current.unlink()
    os.symlink('v1.0.0', current)
    os.environ['ANNOTATION_INDEX_DIR'] = str(tmp)


def _set_v2(source_name: str, gene_id: int, accession: str,
            evalue=None, score=None, extra=None) -> None:
    """写入一条 v2 关联行（自动建 source/entry）。"""
    from CottonOGD.models import AnnotationSource
    src, _ = AnnotationSource.objects.get_or_create(name=source_name)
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
            ('KOG0001', 'OG preferred name', 'OG description'),
        ]})
        gene = _make_gene('GENE_A')
        _set_v2('eggnog', gene.id, 'KOG0001', evalue=1e-15, score=8.5,
                extra={'query': 'GENE_A.1', 'evalue': '1e-15',
                       'eggNOG_OGs': 'KOG0001@1|root',
                       'Description': 'OG description',
                       'Preferred_name': 'OG preferred name'})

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
        ]})
        gene = _make_gene('GENE_B')
        self.gene = gene
        _set_v2('interproscan', gene.id, 'PF00001', score=1.5,
                extra={'database': 'Pfam', 'start': 10, 'stop': 20,
                       'ipr_id': 'IPR000001', 'ipr_desc': 'desc-IPR',
                       'go_annotations': 'GO1,GO2', 'pathway_annotations': 'TP1',
                       'md5': 'md1', 'sequence_length': 500})
        _set_v2('interproscan', gene.id, 'CDD-X', score=2.0,
                extra={'database': 'CDD', 'start': 30, 'stop': 40,
                       'ipr_id': 'IPR000002'})
        _set_v2('interproscan', gene.id, 'SMART-Y', score=0.8,
                extra={'database': 'SMART', 'start': 5, 'stop': 15,
                       'ipr_id': 'IPR000003'})

    def tearDown(self):
        os.environ.pop('ANNOTATION_INDEX_DIR', None)

    def test_matches_pagination(self):
        resp = APIClient().get(V1 + '/annotations/interproscan/matches/',
                               {'protein_id': 'GENE_B.1', 'limit': 2, 'offset': 0})
        assert_ok(resp)
        data = resp.json()['data']
        self.assertTrue(data['found'])
        self.assertEqual(data['total'], 3)
        self.assertEqual(len(data['items']), 2)
        self.assertTrue(data['pagination']['has_more'])
        resp2 = APIClient().get(V1 + '/annotations/interproscan/matches/',
                                {'gene_id': 'GENE_B', 'limit': 2, 'offset': 2})
        data2 = resp2.json()['data']
        self.assertEqual(len(data2['items']), 1)
        self.assertFalse(data2['pagination']['has_more'])

    def test_matches_fields_and_dict_description(self):
        resp = APIClient().get(V1 + '/annotations/interproscan/matches/',
                               {'protein_id': 'GENE_B'})
        data = resp.json()['data']
        item = next(i for i in data['items'] if i['signature_accession'] == 'PF00001')
        self.assertEqual(item['analysis'], 'Pfam')
        self.assertEqual(item['start'], 10)
        self.assertEqual(item['stop'], 20)
        self.assertEqual(item['description'], 'Pfam sig desc')
        self.assertEqual(item['interpro_accession'], 'IPR000001')
        self.assertEqual(item['go_annotations'], 'GO1,GO2')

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

    def test_protein_info(self):
        resp = APIClient().get(V1 + '/annotations/interproscan/protein/',
                               {'protein_id': 'GENE_B'})
        assert_ok(resp)
        data = resp.json()['data']
        self.assertTrue(data['found'])
        self.assertEqual(data['protein']['md5'], 'md1')
        self.assertEqual(data['protein']['sequence_length'], 500)

    def test_gene_matches_route(self):
        resp = APIClient().get(
            V1 + '/annotations/interproscan/matches/gene/GENE_B/')
        assert_ok(resp)
        data = resp.json()['data']
        self.assertTrue(data['found'])
        self.assertEqual(data['total_matches'], 3)
        self.assertEqual(len(data['matches']), 3)


class FunctionalStatusAndAnalysesApiTests(TestCase):
    def setUp(self):
        _create_v2_tables()

    def test_analyses_and_status(self):
        client = APIClient()
        resp = client.get(V1 + '/annotations/functional/analyses/')
        assert_ok(resp)
        data = resp.json()['data']
        self.assertEqual(len(data['analyses']), 17)
        self.assertIn('Pfam', [a['analysis'] for a in data['analyses']])
        self.assertEqual(len(data['classes']), 6)

        resp2 = client.get(V1 + '/annotations/functional/status/')
        assert_ok(resp2)
        status = resp2.json()['data']
        self.assertIn('eggnog_entries', status['stored'])
        self.assertIn('interproscan_entries', status['stored'])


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
                self.assertEqual(r2['rows_inserted'], 2)
                self.assertEqual(self._count_v2('interproscan'), 2)

                # 坐标/evalue 存于 v2.extra
                from CottonOGD.models import GeneMaster, AnnotationSource
                p2 = GeneMaster.objects.get(geneid='P2')
                src = AnnotationSource.objects.get(name='interproscan')
                with connection.cursor() as c:
                    c.execute(
                        'SELECT extra FROM gene_annotation_v2 '
                        'WHERE source_id=%s AND gene_id=%s',
                        [src.id, p2.id])
                    extra = json.loads(c.fetchone()[0])
                self.assertEqual(extra['start'], '10')
                self.assertEqual(extra['stop'], '20')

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
