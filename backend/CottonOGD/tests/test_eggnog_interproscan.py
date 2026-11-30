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
# 查询 / API 测试（表由 TestCase 自动建）
# =============================================================================
class EggnogApiTests(TestCase):
    @override_settings(FUNCTIONAL_ANNOTATION_ROOT=Path(tempfile.mkdtemp()))
    def setUp(self):
        from CottonOGD.models import EggnogAnnotation
        records = __import__('CottonOGD.server.annotations.functional',
                             fromlist=['parse_emapper_annotations'])
        tab = '\t'
        # 21 列数据行（query, seed_ortholog, evalue, score, eggNOG_OGs,
        # max_annot_lvl, COG_category, Description, Preferred_name, GOs, EC,
        # KEGG_ko, KEGG_Pathway, KEGG_Module, KEGG_Reaction, KEGG_rclass,
        # BRITE, KEGG_TC, CAZy, BiGG_Reaction, PFAMs）
        cols = ['A_PROTEIN', 'seed1', '1e-15', '8.5', 'OG000000', '5.0',
                '', '描述A', '名字A', 'GO_A,GO_B', 'EC1,EC2',
                'KOG1', 'PKG1', 'M1', 'KRR1', 'B1', 'TC1', 'CAZY1',
                '', 'BB1', 'PFAM_A']
        data_lines = [tab.join(cols)]
        header_lines = [
            '#query' + tab + 'seed_ortholog\tevalue\tscore\teggNOG_OGs',
            '#max_annot_lvl' + tab + 'COG_category\tDescription\tPreferred_name',
            '#GOs\tEC\tKEGG_ko\tKEGG_Pathway\tKEGG_Module\tKEGG_Reaction',
            '#KEGG_rclass\tBRITE\tKEGG_TC\tCAZy\tBiGG_Reaction\tPFAMs',
        ]
        text = '\n'.join(header_lines) + '\n' + '\n'.join(data_lines) + '\n'
        parsed = records.parse_emapper_annotations(text)
        self.assertEqual(len(parsed), 1)
        EggnogAnnotation.objects.create(**parsed[0])
        self.eggnog = EggnogAnnotation.objects.first()

    def test_eggnog_api_found(self):
        client = APIClient()
        resp = client.get(V1 + '/annotations/eggnog/',
                          {'protein_id': 'A_PROTEIN'})
        self.assertEqual(resp.status_code, 200)
        assert_ok(resp)
        data = resp.json()['data']
        self.assertTrue(data['found'])
        self.assertEqual(len(data['annotations']), 1)
        ann = data['annotations'][0]
        self.assertEqual(ann['Description'], '描述A')
        self.assertEqual(ann['GOs'], ['GO_A', 'GO_B'])
        self.assertEqual(ann['EC'], ['EC1', 'EC2'])
        self.assertEqual(ann['PFAMs'], ['PFAM_A'])
        # 空值提示
        self.assertIn('COG_category', data['empty_fields'])

    def test_eggnog_api_missing(self):
        client = APIClient()
        resp = client.get(V1 + '/annotations/eggnog/', {'protein_id': 'NO_SUCH'})
        self.assertEqual(resp.status_code, 200)
        assert_ok(resp)
        data = resp.json()['data']
        self.assertFalse(data['found'])
        self.assertEqual(data['annotations'], [])
        self.assertEqual(data['missing_reason'], 'NO_EGGNOG_ANNOTATION')

    def test_eggnog_api_missing_param_raises(self):
        client = APIClient()
        resp = client.get(V1 + '/annotations/eggnog/')
        self.assertEqual(resp.status_code, 400)
        assert_error(resp, code=40001)
        self.assertEqual(resp.json()['code'], 40001)

    def test_eggnog_api_bulk_param(self):
        client = APIClient()
        resp = client.post(V1 + '/annotations/eggnog/',
                           {'protein_id': ['A_PROTEIN', 'A_PROTEIN']})
        self.assertEqual(resp.status_code, 200)
        assert_ok(resp)
        data = resp.json()['data']
        self.assertIsInstance(data, dict)
        self.assertTrue(data['found'])
        self.assertEqual(data['annotations'][0]['query'], 'A_PROTEIN')


class InterproscanApiTests(TestCase):
    @override_settings(FUNCTIONAL_ANNOTATION_ROOT=Path(tempfile.mkdtemp()))
    def setUp(self):
        from CottonOGD.models import InterproscanProtein, InterproscanMatch
        p1 = InterproscanProtein.objects.create(protein_id='P1', md5='md1',
                                                sequence_length=500)
        # 3 条匹配：覆盖不同来源，验证过滤与分页
        InterproscanMatch.objects.create(
            protein=p1, protein_accession='P1', analysis='Pfam',
            signature_accession='PFAM-A', signature_description='desc-A',
            start=10, stop=20, score=1.5, interpro_accession='IPR000001',
            interpro_description='desc-IPR', go_annotations='GO1,GO2',
            pathway_annotations='TP1',
        )
        InterproscanMatch.objects.create(
            protein=p1, protein_accession='P1', analysis='CDD',
            signature_accession='CDD-X', signature_description='desc-X',
            start=30, stop=40, score=2.0, interpro_accession='IPR000002',
            interpro_description='desc-IPR2',
        )
        InterproscanMatch.objects.create(
            protein=p1, protein_accession='P1', analysis='SMART',
            signature_accession='SMART-Y', signature_description='desc-Y',
            start=5, stop=15, score=0.8, interpro_accession='IPR000003',
            interpro_description='desc-IPR3',
        )

    def test_interproscan_matches_pagination(self):
        client = APIClient()
        resp = client.get(V1 + '/annotations/interproscan/matches/',
                          {'protein_id': 'P1', 'limit': 2, 'offset': 0})
        self.assertEqual(resp.status_code, 200)
        assert_ok(resp)
        data = resp.json()['data']
        self.assertTrue(data['found'])
        self.assertEqual(data['total'], 3)
        self.assertEqual(len(data['items']), 2)
        self.assertEqual(data['pagination']['has_more'], True)
        # 第二页
        resp2 = client.get(V1 + '/annotations/interproscan/matches/',
                           {'protein_id': 'P1', 'limit': 2, 'offset': 2})
        data2 = resp2.json()['data']
        self.assertEqual(len(data2['items']), 1)
        self.assertEqual(data2['pagination']['has_more'], False)

    def test_interproscan_matches_analysis_filter(self):
        client = APIClient()
        resp = client.get(V1 + '/annotations/interproscan/matches/',
                          {'protein_id': 'P1', 'analysis': 'CDD'})
        assert_ok(resp)
        data = resp.json()['data']
        self.assertTrue(data['found'])
        self.assertEqual(data['total'], 1)
        self.assertEqual(data['items'][0]['analysis'], 'CDD')
        # 未知来源 -> 无匹配状态
        resp2 = client.get(V1 + '/annotations/interproscan/matches/',
                           {'protein_id': 'P1', 'analysis': 'BLAST'})
        data2 = resp2.json()['data']
        self.assertFalse(data2['found'])
        self.assertEqual(data2['missing_reason'], 'NO_INTERPROSCAN_MATCH')

    def test_interproscan_matches_missing_param(self):
        client = APIClient()
        resp = client.get(V1 + '/annotations/interproscan/matches/')
        self.assertEqual(resp.status_code, 400)
        assert_error(resp, code=40001)

    def test_interproscan_protein_api(self):
        client = APIClient()
        resp = client.get(V1 + '/annotations/interproscan/protein/',
                          {'protein_id': 'P1'})
        self.assertEqual(resp.status_code, 200)
        assert_ok(resp)
        data = resp.json()['data']
        self.assertTrue(data['found'])
        self.assertEqual(data['protein']['md5'], 'md1')
        self.assertEqual(data['protein']['sequence_length'], 500)

    def test_interproscan_protein_missing(self):
        client = APIClient()
        resp = client.get(V1 + '/annotations/interproscan/protein/',
                          {'protein_id': 'NO_SUCH'})
        assert_ok(resp)
        self.assertFalse(resp.json()['data']['found'])


class FunctionalStatusAndAnalysesApiTests(TestCase):
    def test_functional_analyses_and_status(self):
        client = APIClient()
        resp = client.get(V1 + '/annotations/functional/analyses/')
        self.assertEqual(resp.status_code, 200)
        assert_ok(resp)
        data = resp.json()['data']
        # 17 种来源 + 分类
        self.assertEqual(len(data['analyses']), 17)
        self.assertIn('Pfam', [a['analysis'] for a in data['analyses']])
        self.assertEqual(len(data['classes']), 6)

        resp2 = client.get(V1 + '/annotations/functional/status/')
        self.assertEqual(resp2.status_code, 200)
        assert_ok(resp2)
        status = resp2.json()['data']
        self.assertIn('eggnog', status['stored'])
        self.assertIn('interproscan_matches', status['stored'])


# =============================================================================
# 导入脚本测试（路径由配置驱动；临时目录放文件，验证只解析落库、原始文件保留）
# =============================================================================
class ImportFunctionalAnnotationTests(TestCase):
    def test_import_parses_and_keeps_raw_files(self):
        from CottonOGD.models import InterproscanProtein, InterproscanMatch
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
                'X_PROTEIN\tseedX\t1e-10\t1.0\tOG001\t1\tCOG_X\t'
                '\t\tGO_X,GO_Y\tECX\tKO_X\tPKX\tMX\tR_X\tRR_X\tB_X\tTC_X\t'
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
            xml_path = root / 'interproscan' / species / 'inspr6.xml'
            xml_path.write_text(
                '<?xml version="1.0"?>\n<interproscan-version version="6.0.2.2">'
                '<protein>'
                '<sequence>MKQKGSQD</sequence><xref id="P2" name="X"/>'
                '</protein><hit><signature ac="PFAM-A" name="Pfam A" '
                'type="domain" library_release="5.0"/>'
                '<entry id="IPR000001" description="d"/>'
                '<locations><query_start>10</query_start><query_stop>20</query_stop>'
                '<evalue>1e-5</evalue><score>100</score></locations>'
                '</hit></interproscan-version>',
                encoding='utf-8')

            import django
            from django.conf import settings
            settings.FUNCTIONAL_ANNOTATION_ROOT = str(root)
            settings.FUNCTIONAL_ANNOTATION_DEBUG_DIR = str(root)
            try:
                from CottonOGD.server.annotations import functional
                result = functional.import_functional_annotation(
                    species, 'eggnog')
                self.assertEqual(result['source'], 'eggnog')
                self.assertEqual(result['file_count'], 1)
                self.assertEqual(result['rows_inserted'], 1)

                result2 = functional.import_functional_annotation(species, 'interproscan')
                self.assertEqual(result2['source'], 'interproscan')
                self.assertEqual(result2['rows_inserted'], 2)
                self.assertTrue(result2['xml_attached'])
                self.assertEqual(InterproscanProtein.objects.count(), 2)
                self.assertEqual(InterproscanMatch.objects.count(), 2)
                self.assertEqual(InterproscanMatch.objects.first().start, 10)
                self.assertEqual(InterproscanMatch.objects.first().stop, 20)

                # 原始文件保留（解析结果不替代原始数据）
                self.assertTrue(emapper_path.exists())
                self.assertTrue(tsv_path.exists())
                self.assertTrue(xml_path.exists())
            finally:
                from django.conf import settings as s2
                settings.FUNCTIONAL_ANNOTATION_ROOT = str(
                    Path(getattr(s2, 'FUNCTIONAL_ANNOTATION_ROOT', '')))
                settings.FUNCTIONAL_ANNOTATION_DEBUG_DIR = str(
                    Path(getattr(s2, 'FUNCTIONAL_ANNOTATION_DEBUG_DIR', '')))

    def test_import_missing_file_returns_empty(self):
        with tempfile.TemporaryDirectory() as d:
            from django.conf import settings
            settings.FUNCTIONAL_ANNOTATION_ROOT = str(Path(d))
            settings.FUNCTIONAL_ANNOTATION_DEBUG_DIR = str(Path(d))
            try:
                from CottonOGD.server.annotations import functional
                result = functional.import_functional_annotation(
                    'NoSuchSpecies', 'eggnog')
                self.assertEqual(result['file_count'], 0)
                self.assertEqual(result['rows_inserted'], 0)
            finally:
                from django.conf import settings as s2
                settings.FUNCTIONAL_ANNOTATION_ROOT = str(
                    Path(getattr(s2, 'FUNCTIONAL_ANNOTATION_ROOT', '')))
                settings.FUNCTIONAL_ANNOTATION_DEBUG_DIR = str(
                    Path(getattr(s2, 'FUNCTIONAL_ANNOTATION_DEBUG_DIR', '')))


# =============================================================================
# 导入脚本 CLI 冒烟（解析器 + 状态接口验证）
# =============================================================================
class ImportScriptSmokeTests(TestCase):
    def test_import_script_module_loads(self):
        # 脚本仅在命令行执行（避免导入副作用）；这里验证模块可导入
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            'import_functional_annotation',
            os.path.join(os.path.dirname(__file__), '..', '..', 'scripts',
                         'import', 'import_functional_annotation.py'))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertTrue(callable(module.import_one))
        self.assertTrue(callable(module.main))
