"""
共线性 / SyntenyTrack 数据文件服务测试。

全部读取真实预计算产物（backend 同级的 WorkFile/results/synteny），
不访问外部网络、不依赖数据库（只做视图逻辑校验）。
"""
import json as _json

from django.test import SimpleTestCase
from rest_framework.test import APIClient

from CottonOGD.api.files.static_views import serve_synteny_file  # noqa: F401  (route target)

# acceptance pair：真实预计算目录 WorkFile/results/synteny/<pair> 存在，
# 且是清单验收要求的 G.hirsutumAD1_TM-1_HAU_v1.1 → G.hirsutumAD1_TM-1_ZJU_v1.1T2T 对，
# 含 synteny.json + work/（anchors/anchors.simple/bed 等文件）
PAIR = "G.hirsutumAD1_TM-1_HAU_v1.1_to_G.hirsutumAD1_TM-1_ZJU_v1.1T2T"

# work/ 下的真实文件名（源/目标 id 中的点已按交接文档规范替换为下划线；
# 形如 <source>.<target>.anchors.simple）
ANCHORS_SIMPLE = "G_hirsutumAD1_TM-1_HAU_v1_1.G_hirsutumAD1_TM-1_ZJU_v1_1T2T.anchors.simple"
ANCHORS = "G_hirsutumAD1_TM-1_HAU_v1_1.G_hirsutumAD1_TM-1_ZJU_v1_1T2T.anchors"
BED = "G_hirsutumAD1_TM-1_ZJU_v1_1T2T.bed"
SYNTENY_JSON = "synteny.json"


class ServeSyntenyFileTest(SimpleTestCase):
    def setUp(self):
        self.client = APIClient()

    def _get(self, filename, source_id_to_target_id=PAIR, **kwargs):
        return self.client.get(
            f"/synteny/{source_id_to_target_id}/work/{filename}",
            params=kwargs,
        )

    def test_anchors_simple_served(self):
        resp = self._get(ANCHORS_SIMPLE)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/octet-stream")
        self.assertTrue(resp["Content-Length"])

    def test_anchors_served(self):
        resp = self._get(ANCHORS)
        self.assertEqual(resp.status_code, 200)

    def test_bed_served(self):
        resp = self._get(BED)
        self.assertEqual(resp.status_code, 200)

    def test_synteny_json_served(self):
        resp = self._get(SYNTENY_JSON)
        self.assertEqual(resp.status_code, 200)
        payload = _json.loads(resp.content)
        self.assertIn("blocks", payload)
        self.assertIn("sankey", payload)
        self.assertTrue(payload["blocks"])

    def test_missing_file_404(self):
        resp = self._get("G_hirsutumAD1_Hai7124_ZJU_v1_1_a1.does_not_exist")
        self.assertEqual(resp.status_code, 404)
        self.assertIn("Available", resp.content.decode("utf-8", "replace"))

    def test_malformed_pair_name_400(self):
        resp = self._get("x.anchors.simple", source_id_to_target_id="onlysource")
        self.assertEqual(resp.status_code, 400)

    def test_missing_pair_work_dir_404(self):
        resp = self._get("x.anchors.simple",
                         source_id_to_target_id="no_such_pair_xyz_to_G.hirsutumAD1_XYZ")
        self.assertEqual(resp.status_code, 404)

    def test_path_traversal_rejected(self):
        # 单段 filename 含 ".." 时视图直接拒绝（400），不返回 synteny 文件内容
        resp = self._get("..", source_id_to_target_id=PAIR)
        self.assertEqual(resp.status_code, 400)
        # 含斜杠的跨目录路径不匹配 /work/<filename> 单段路由，
        # 即使命中 SPA 兜底路由，也不会返回 synteny 文件内容
        resp = self._get("../WorkFile/results/synteny/etc/passwd",
                         source_id_to_target_id=PAIR)
        self.assertNotIn("blocks", resp.content.decode("utf-8", "replace"))

    def test_non_pair_dir_400(self):
        # 无 "_to_" 的 pair 名（即普通文件请求路径）返回 400
        resp = self._get("x.anchors.simple", source_id_to_target_id="not_a_pair")
        self.assertEqual(resp.status_code, 400)
