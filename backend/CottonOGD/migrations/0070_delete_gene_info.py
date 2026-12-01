# 删除 gene_info 模型，对应物理表 gene_assembly（约 2.45 亿行）。
#
# 执行前必须先运行 scripts/import/backfill_gene_coords.py，把坐标回填到
# genemaster / transcriptmaster（见 0067_add_master_coordinates）。
# 代码层已改为 tabix 或新建坐标列读取，不再查询该表。
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("CottonOGD", "0069_genemaster_chromosome_start_index"),
    ]

    operations = [
        migrations.DeleteModel(name="gene_info"),
    ]
