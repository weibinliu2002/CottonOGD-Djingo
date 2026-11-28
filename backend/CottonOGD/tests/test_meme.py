"""Tests for the MEME server layer and v1 API.

The MEME/MAST binaries are never invoked here: ``run_cmd`` is patched to write
canned XML files into the output directory, exercising the parsing and
parameter-validation paths.
"""
from __future__ import annotations

import os
import tempfile
from unittest.mock import patch

from django.test import TestCase
from rest_framework.test import APIClient

from CottonOGD.common.errors import InvalidValueError, ValidationError
from CottonOGD.tests.helpers import assert_error, assert_ok

V1 = '/CottonOGD_api/api/v1'

MEME_XML = """<?xml version="1.0"?>
<MEME version="5.5.9" release="r">
  <alphabet>
    <letter id="A" symbol="A"/><letter id="M" symbol="M"/>
    <letter id="K" symbol="K"/><letter id="L" symbol="L"/>
  </alphabet>
  <training_set primary_sequences="sequences.fa" primary_count="4"
                primary_positions="160"/>
  <sequences>
    <sequence id="sequence_0" name="seq0" length="40"/>
    <sequence id="sequence_1" name="seq1" length="40"/>
  </sequences>
  <motifs>
    <motif id="motif_1" name="MKAM" alt="MEME-1" width="4" sites="4"
           ic="10.0" re="8.0" llr="100" p_value="1e-9" e_value="1e-4">
      <contributing_sites>
        <contributing_site sequence_id="sequence_0" position="5"
                           strand="none" pvalue="1e-9">
          <left_flank>AAA</left_flank>
          <site>
            <letter_ref letter_id="M"/><letter_ref letter_id="K"/>
            <letter_ref letter_id="A"/><letter_ref letter_id="M"/>
          </site>
          <right_flank>GGG</right_flank>
        </contributing_site>
      </contributing_sites>
    </motif>
  </motifs>
</MEME>
"""

MAST_XML = """<?xml version="1.0"?>
<mast version="5.5.9" release="r">
  <motifs>
    <motif db="0" id="MKAM" alt="MEME-1" length="4" nsites="4"
           evalue="1e-4"/>
  </motifs>
  <sequences>
    <sequence db="0" name="seq0" comment="" length="40">
      <score strand="both" combined_pvalue="1e-8" evalue="1e-7"/>
      <seg start="1">
        <data>AAAMKAMGGG</data>
        <hit pos="4" idx="0" pvalue="1e-9" match="++++"/>
      </seg>
    </sequence>
  </sequences>
</mast>
"""


def _write_xml_side_effect(canned_meme=MEME_XML, canned_mast=MAST_XML):
    """Return a side_effect that fakes run_cmd by writing the XML files.

    The fake inspects the command: a ``meme`` command writes ``meme.xml`` into
    its ``-oc`` directory; a ``mast`` command writes ``mast.xml``.
    """
    def _side_effect(cmd, **kwargs):
        tool = os.path.basename(cmd[0])
        # Locate -oc <dir>
        oc = ""
        for i, token in enumerate(cmd):
            if token == "-oc" and i + 1 < len(cmd):
                oc = cmd[i + 1]
                break
        if tool == "meme" or "meme" in tool:
            os.makedirs(oc, exist_ok=True)
            with open(os.path.join(oc, "meme.xml"), "w") as fh:
                fh.write(canned_meme)
        elif tool == "mast" or "mast" in tool:
            os.makedirs(oc, exist_ok=True)
            with open(os.path.join(oc, "mast.xml"), "w") as fh:
                fh.write(canned_mast)
        return ""
    return _side_effect


A20 = "MKAMKLAAAAMKAMGGGAAC"


class MemeSequenceValidationTests(TestCase):
    def test_bare_sequence_wrapped(self):
        from CottonOGD.server.meme import service
        fasta, count, residues = service.clean_sequences(A20)
        self.assertEqual(count, 1)
        self.assertEqual(residues, 20)
        self.assertIn(">query", fasta)

    def test_fasta_kept(self):
        from CottonOGD.server.meme import service
        text = ">a\n" + A20 + "\n>b\n" + "M" * 20
        fasta, count, _ = service.clean_sequences(text)
        self.assertEqual(count, 2)

    def test_empty_rejected(self):
        from CottonOGD.server.meme import service
        with self.assertRaises(ValidationError):
            service.clean_sequences("")

    def test_short_sequence_rejected(self):
        from CottonOGD.server.meme import service
        with self.assertRaises(InvalidValueError):
            service.clean_sequences(">a\nMK")

    def test_non_letter_rejected(self):
        from CottonOGD.server.meme import service
        with self.assertRaises(InvalidValueError):
            service.clean_sequences(">a\nMKAM!KL*")

    def test_duplicate_headers_made_unique(self):
        from CottonOGD.server.meme import service
        text = f">seq\n{A20}\n>seq\n{A20}"
        fasta, count, _ = service.clean_sequences(text)
        self.assertEqual(count, 2)
        self.assertIn(">seq\n", fasta)
        self.assertIn(">seq_1\n", fasta)


class MemeParamValidationTests(TestCase):
    def test_defaults(self):
        from CottonOGD.server.meme import service
        p = service.validate_params({})
        self.assertEqual(p["mod"], "zoops")
        self.assertEqual(p["nmotifs"], 5)
        self.assertEqual(p["minw"], 6)
        self.assertEqual(p["maxw"], 50)

    def test_minw_gt_maxw(self):
        from CottonOGD.server.meme import service
        with self.assertRaises(InvalidValueError):
            service.validate_params({"minw": 50, "maxw": 6})

    def test_invalid_mod(self):
        from CottonOGD.server.meme import service
        with self.assertRaises(InvalidValueError):
            service.validate_params({"mod": "bogus"})

    def test_invalid_nmotifs(self):
        from CottonOGD.server.meme import service
        with self.assertRaises(InvalidValueError):
            service.validate_params({"nmotifs": "abc"})

    def test_coercion(self):
        from CottonOGD.server.meme import service
        p = service.validate_params({"nmotifs": "8", "minw": "5"})
        self.assertEqual(p["nmotifs"], 8)
        self.assertEqual(p["minw"], 5)


class MemeParserTests(TestCase):
    def test_parse_meme(self):
        from CottonOGD.server.meme import parser
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "meme.xml")
            with open(path, "w") as fh:
                fh.write(MEME_XML)
            parsed = parser.parse_meme_xml(path)
        self.assertEqual(parsed["version"], "5.5.9")
        self.assertEqual(len(parsed["motifs"]), 1)
        motif = parsed["motifs"][0]
        self.assertEqual(motif["consensus"], "MKAM")
        self.assertEqual(motif["width"], 4)
        self.assertEqual(motif["sites"], 4)
        self.assertEqual(len(motif["sites_detail"]), 1)
        site = motif["sites_detail"][0]
        self.assertEqual(site["site"], "MKAM")
        self.assertEqual(site["left_flank"], "AAA")
        self.assertEqual(site["right_flank"], "GGG")

    def test_parse_mast(self):
        from CottonOGD.server.meme import parser
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "mast.xml")
            with open(path, "w") as fh:
                fh.write(MAST_XML)
            parsed = parser.parse_mast_xml(path)
        self.assertEqual(len(parsed["motifs"]), 1)
        self.assertEqual(parsed["hits_total"], 1)
        self.assertEqual(parsed["sequences"][0]["name"], "seq0")
        self.assertEqual(len(parsed["sequences"][0]["hits"]), 1)


class MemeServiceRunTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="cottonogd_meme_test_")
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    @patch("CottonOGD.server.meme.service.run_cmd")
    def test_run_returns_parsed_motifs_and_mast(self, mock_run):
        from CottonOGD.server.meme import service
        mock_run.side_effect = _write_xml_side_effect()
        result = service.run_meme(
            f">a\n{A20}\n>b\n{A20}",
            params={"nmotifs": 3, "minw": 4, "maxw": 8, "minsites": 1},
            keep_dir=self.tmp,
        )
        self.assertEqual(result["sequences"], 2)
        self.assertEqual(result["meme"]["motif_count"], 1)
        self.assertEqual(len(result["motifs"]), 1)
        self.assertEqual(result["motifs"][0]["consensus"], "MKAM")
        self.assertIsNotNone(result["mast"])
        self.assertEqual(result["mast"]["hits_total"], 1)
        # keep_dir must be retained for inspection in tests.
        self.assertTrue(os.path.isdir(self.tmp))

    @patch("CottonOGD.server.meme.service.run_cmd")
    def test_run_no_mast(self, mock_run):
        from CottonOGD.server.meme import service
        mock_run.side_effect = _write_xml_side_effect()
        result = service.run_meme(
            f">a\n{A20}\n>b\n{A20}",
            params={"nmotifs": 3, "minw": 4, "maxw": 8, "minsites": 1},
            run_mast=False,
        )
        self.assertIsNone(result["mast"])

    @patch("CottonOGD.server.meme.service.run_cmd")
    def test_run_accepts_nonzero_exit_with_xml(self, mock_run):
        from CottonOGD.common.errors import UpstreamError
        from CottonOGD.server.meme import service

        calls = {"count": 0}

        def _side_effect(cmd, **kwargs):
            calls["count"] += 1
            # Locate -oc dir.
            oc = ""
            for i, token in enumerate(cmd):
                if token == "-oc" and i + 1 < len(cmd):
                    oc = cmd[i + 1]
                    break
            tool = os.path.basename(cmd[0])
            if "meme" in tool:
                os.makedirs(oc, exist_ok=True)
                with open(os.path.join(oc, "meme.xml"), "w") as fh:
                    fh.write(MEME_XML)
                raise UpstreamError("meme failed (exit 1)",
                                    details={"stderr": "html helper missing"})
            if "mast" in tool:
                os.makedirs(oc, exist_ok=True)
                with open(os.path.join(oc, "mast.xml"), "w") as fh:
                    fh.write(MAST_XML)
            return ""

        mock_run.side_effect = _side_effect
        result = service.run_meme(
            f">a\n{A20}\n>b\n{A20}",
            params={"nmotifs": 3, "minw": 4, "maxw": 8, "minsites": 1},
            keep_dir=self.tmp,
        )
        self.assertEqual(result["meme"]["exit_code"], -1)
        self.assertEqual(len(result["motifs"]), 1)

    @patch("CottonOGD.server.meme.service.run_cmd")
    def test_run_raises_when_no_xml_and_nonzero(self, mock_run):
        from CottonOGD.common.errors import UpstreamError
        from CottonOGD.server.meme import service

        def _side_effect(cmd, **kwargs):
            raise UpstreamError("meme failed", details={"stderr": "boom"})

        mock_run.side_effect = _side_effect
        with self.assertRaises(UpstreamError):
            service.run_meme(
                f">a\n{A20}\n>b\n{A20}",
                keep_dir=self.tmp,
            )


class MemeApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()

    def test_params_endpoint(self):
        data = assert_ok(self.client.get(f'{V1}/meme/params/'))
        self.assertIn("mod", data)
        self.assertEqual(data["mod"]["default"], "zoops")

    def test_search_missing_sequences(self):
        assert_error(self.client.post(f'{V1}/meme/search/', {
            "nmotifs": 3,
        }, format="json"), code=40001)

    def test_search_short_sequence(self):
        assert_error(self.client.post(f'{V1}/meme/search/', {
            "sequences": ">a\nMKAM",
        }, format="json"), code=40002)

    def test_search_invalid_param(self):
        assert_error(self.client.post(f'{V1}/meme/search/', {
            "sequences": ">a\n" + A20,
            "mod": "bogus",
        }, format="json"), code=40002)

    @patch("CottonOGD.server.meme.service.run_cmd")
    def test_search_success(self, mock_run):
        mock_run.side_effect = _write_xml_side_effect()
        data = assert_ok(self.client.post(f'{V1}/meme/search/', {
            "sequences": f">a\n{A20}\n>b\n{A20}",
            "nmotifs": 3,
            "minw": 4,
            "maxw": 8,
            "minsites": 1,
        }, format="json"))
        self.assertEqual(data["sequences"], 2)
        self.assertEqual(data["meme"]["motif_count"], 1)
        self.assertEqual(len(data["motifs"]), 1)
        self.assertIsNotNone(data["mast"])
        self.assertEqual(data["parameters"]["mod"], "zoops")

    @patch("CottonOGD.server.meme.service.run_cmd")
    def test_search_no_mast(self, mock_run):
        mock_run.side_effect = _write_xml_side_effect()
        data = assert_ok(self.client.post(f'{V1}/meme/search/', {
            "sequences": f">a\n{A20}\n>b\n{A20}",
            "run_mast": False,
        }, format="json"))
        self.assertIsNone(data["mast"])
