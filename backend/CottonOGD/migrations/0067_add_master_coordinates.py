# 给 genemaster / transcriptmaster 增加坐标列（chromosome/start/end/strand），
# 供区间检索直接命中，避免每次先解析 GFF。
#
# 注意：本迁移只加列与索引，**不迁数据**。请在应用本迁移后、应用
# 0068_delete_gene_info 之前运行 scripts/import/backfill_gene_coords.py，
# 从 gene_assembly 回填坐标。
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("CottonOGD", "0066_delete_gene_seq"),
    ]

    operations = [
        migrations.AddField(
            model_name="genemaster",
            name="chromosome",
            field=models.CharField(blank=True, max_length=100, null=True,
                                   verbose_name="染色体"),
        ),
        migrations.AddField(
            model_name="genemaster",
            name="start",
            field=models.IntegerField(blank=True, null=True, verbose_name="起始位置"),
        ),
        migrations.AddField(
            model_name="genemaster",
            name="end",
            field=models.IntegerField(blank=True, null=True, verbose_name="终止位置"),
        ),
        migrations.AddField(
            model_name="genemaster",
            name="strand",
            field=models.CharField(blank=True, max_length=10, null=True,
                                   verbose_name="链方向"),
        ),
        migrations.AddIndex(
            model_name="genemaster",
            index=models.Index(fields=["genome", "chromosome", "start"],
                               name="genemaster_region_idx"),
        ),
        migrations.AddField(
            model_name="transcriptmaster",
            name="chromosome",
            field=models.CharField(blank=True, max_length=100, null=True,
                                   verbose_name="染色体"),
        ),
        migrations.AddField(
            model_name="transcriptmaster",
            name="start",
            field=models.IntegerField(blank=True, null=True, verbose_name="起始位置"),
        ),
        migrations.AddField(
            model_name="transcriptmaster",
            name="end",
            field=models.IntegerField(blank=True, null=True, verbose_name="终止位置"),
        ),
        migrations.AddField(
            model_name="transcriptmaster",
            name="strand",
            field=models.CharField(blank=True, max_length=10, null=True,
                                   verbose_name="链方向"),
        ),
        migrations.AddIndex(
            model_name="transcriptmaster",
            index=models.Index(fields=["genome", "chromosome", "start"],
                               name="transcript_region_idx"),
        ),
    ]
