# 新注释表：AnnotationEntry（条目去重）+ GeneAnnotation（基因-条目关联）。
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('CottonOGD', '0061_orthofinderoggene_idx_og_species_code_and_more'),
    ]

    operations = [
        migrations.CreateModel(
            name='AnnotationEntry',
            fields=[
                ('id', models.BigAutoField(primary_key=True, serialize=False)),
                ('accession', models.CharField(max_length=200)),
                ('name', models.CharField(blank=True, max_length=500, null=True)),
                ('description', models.TextField(blank=True, null=True)),
                ('category', models.CharField(blank=True, max_length=100, null=True)),
                ('metadata', models.JSONField(blank=True, null=True)),
                ('source',
                 models.ForeignKey(
                     on_delete=django.db.models.deletion.CASCADE,
                     related_name='entries',
                     to='CottonOGD.annotationsource',
                 )),
            ],
            options={
                'db_table': 'annotation_entry',
                'indexes': [
                    models.Index(
                        fields=['source', 'accession'],
                        name='annotation__source__b26089_idx',
                    ),
                ],
                'constraints': [
                    models.UniqueConstraint(
                        fields=('source', 'accession'),
                        name='annotation_entry_source_accession',
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name='GeneAnnotation',
            fields=[
                ('id', models.BigAutoField(primary_key=True, serialize=False)),
                ('gene_id', models.BigIntegerField(null=True)),
                ('annotation_entry_id', models.BigIntegerField(null=True)),
                ('annotation_run_id',
                 models.CharField(blank=True, max_length=200, null=True)),
                ('evalue', models.FloatField(blank=True, null=True)),
                ('score', models.FloatField(blank=True, null=True)),
                ('hit_rank', models.IntegerField(blank=True, null=True)),
                ('extra', models.JSONField(blank=True, null=True)),
                ('source',
                 models.ForeignKey(
                     null=True,
                     on_delete=django.db.models.deletion.CASCADE,
                     to='CottonOGD.annotationsource',
                 )),
            ],
            options={
                'db_table': 'gene_annotation_v2',
                'indexes': [
                    models.Index(
                        fields=['gene_id'],
                        name='gene_annota_gene_id_9f4539_idx',
                    ),
                    models.Index(
                        fields=['annotation_entry_id'],
                        name='gene_annota_annotat_e90534_idx',
                    ),
                ],
            },
        ),
    ]
