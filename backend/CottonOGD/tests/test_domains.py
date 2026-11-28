from pathlib import Path
from tempfile import TemporaryDirectory
from django.test import SimpleTestCase


class DomainParserTests(SimpleTestCase):
    def test_parses_domain_coordinates_and_evalue(self):
        text = ('gene - 100 Dom PF1 10 1e-20 50 0 1 1 2e-20 3e-20 '
                '40 0 1 10 21 30 22 31 0.95 -\n')
        with TemporaryDirectory() as d:
            p = Path(d) / 'x'
            p.write_text(text)
            from CottonOGD.server.domains.service import _parse_file
            hit = _parse_file(p)[0]
        self.assertEqual(hit['gene_id'], 'gene')
        self.assertEqual(hit['ali_from'], 21)
        self.assertEqual(hit['ali_to'], 30)
        self.assertEqual(hit['i_evalue'], 3e-20)
