from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('CottonOGD', '0062_add_annotation_entry_v2'),
    ]

    operations = [
        migrations.DeleteModel(
            name='gene_annotation',
        ),
    ]
