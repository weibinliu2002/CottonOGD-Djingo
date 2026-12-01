from django.db import migrations


class Migration(migrations.Migration):
    """删除 gene_seq 表：序列统一从 data/Genome 产物 fasta 读取。"""

    dependencies = [
        ('CottonOGD', '0065_merge_0063_0064'),
    ]

    operations = [
        migrations.DeleteModel(
            name='gene_seq',
        ),
    ]
