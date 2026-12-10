# genemaster 增加 (chromosome, start) 索引。
#
# 区间检索原先只按 genome + chromosome + start 过滤；genome_id 为空时
# （跨物种区间检索）无法使用复合索引，退化为全表扫描。这里补一个
# chromosome-first 索引，让跨基因组查询也能走 range scan。
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("CottonOGD", "0068_genemaster_genome_species_id"),
    ]

    operations = [
        migrations.AddIndex(
            model_name="genemaster",
            index=models.Index(
                fields=["chromosome", "start"],
                name="genemaster_chrom_start_idx",
            ),
        ),
    ]
