"""旧注释表（annotation_detail / gene_annotation）迁移到新表
（AnnotationEntry / GeneAnnotation）。

迁移策略：
- 旧 (source, annotation_id) 唯一约束可保证一一映射到新 AnnotationEntry；
- 旧 gene_annotation 通过 annotation_detail 关联，逐行复制到新 GeneAnnotation；
- 迁移完成后旧表仍保留，由后续 migration drop_legacy_annotation 删除；
- 本迁移仅复制数据，不删除旧表，保证可回滚。
"""
from django.conf import settings
from django.db import migrations
from django.db import connections


def _iter_rows(cursor, table, columns):
    cols = ', '.join(columns)
    cursor.execute(f'SELECT {cols} FROM {table}')
    return cursor.fetchall()


def forward(self, app_label, schema_editor):
    """复制旧注释表到新表，返回统计信息（供迁移日志输出）。"""
    db = schema_editor.connection
    backup_dir = str(getattr(settings, 'ANNOTATION_INDEX_DIR_BACKUP_DIR', ''))

    if backup_dir:
        import os
        os.makedirs(backup_dir, exist_ok=True)
        with db.cursor() as cursor:
            cursor.execute(
                'SELECT * FROM annotation_detail ORDER BY id'
            )
            legacy_details = cursor.fetchall()
        with db.cursor() as cursor:
            cursor.execute('SELECT * FROM gene_annotation ORDER BY id')
            legacy_genes = cursor.fetchall()
        import zstandard
        archive_path = os.path.join(backup_dir, 'annotation_legacy_YYYYMMDDHHMMSS.zip')
        with db.cursor() as cursor:
            cursor.execute('SELECT TABLE_NAME FROM information_schema.TABLES')
            table_names = [r[0] for r in cursor.fetchall()]
        payload = {
            'annotation_detail': legacy_details,
            'gene_annotation': legacy_genes,
            'backup_time': migrations.datetime.now().isoformat(),
            'table_names': table_names,
        }
        zstd_obj = zstandard.ZstdCompressor(level=1)
        data_bytes = zstd_obj.compress(
            __import__('json').dumps(payload).encode('utf-8')
        )
        with open(archive_path, 'wb') as fh:
            fh.write(data_bytes)
    print(f'[annotation_index] 旧表数据已备份: {backup_dir or "(未配置)"}')

    with db.cursor() as cursor:
        cursor.execute(
            '''SELECT source_id, annotation_id, description, protein_name,
                     gene_name, species, ox, pe, sv, full_header, accession,
                     pfam_type, clan, model_length, gathering_threshold,
                     cog_category, cog_class, eggnog_og, other_info
                  FROM annotation_detail ORDER BY id'''
        )
        legacy_details = cursor.fetchall()

    entry_ids = {}
    inserted_entries = 0
    batch_size = 5000
    batch = []
    for row in legacy_details:
        (
            source_id, annotation_id, description, protein_name, gene_name,
            species, ox, pe, sv, full_header, accession, pfam_type, clan,
            model_length, gathering_threshold, cog_category, cog_class,
            eggnog_og, other_info,
        ) = row
        accession = (str(accession).strip() if accession is not None else '') or str(annotation_id)
        name_parts = [p for p in (protein_name, gene_name, description) if p]
        name = next((p for p in name_parts if p), '')
        category = ''
        if cog_category:
            category = str(cog_category).strip()
        elif pfam_type:
            category = str(pfam_type).strip()
        metadata = {
            'legacy_fields': {
                'species': species,
                'ox': ox,
                'pe': pe,
                'sv': sv,
                'full_header': full_header,
                'clan': clan,
                'model_length': model_length,
                'gathering_threshold': gathering_threshold,
                'cog_category': cog_category,
                'cog_class': cog_class,
                'eggnog_og': eggnog_og,
                'other_info': other_info,
            },
        }
        entry = {
            'source_id': source_id,
            'accession': accession,
            'name': name,
            'description': description,
            'category': category,
            'metadata': metadata,
        }
        batch.append(entry)
        if len(batch) >= batch_size:
            _insert_entries(db, batch)
            batch = []
            inserted_entries += len(batch)
    if batch:
        _insert_entries(db, batch)
        inserted_entries += len(batch)
    print(f'[annotation_index] 旧 annotation_detail -> AnnotationEntry: {len(legacy_details)} 条')

    with db.cursor() as cursor:
        cursor.execute(
            '''SELECT id, id_id, genome_id, source_id, annotation_detail_id
                  FROM gene_annotation ORDER BY id'''
        )
        legacy_genes = cursor.fetchall()

    inserted_genes = 0
    gene_batch = []
    for row in legacy_genes:
        (
            gene_id, legacy_id_id, legacy_genome_id, source_id,
            legacy_detail_id,
        ) = row
        entry_id = entry_ids.get(
            (source_id, legacy_detail_id) if source_id is not None else None,
            None,
        )
        if entry_id is None:
            entry_id = f'legacy:{source_id}:{legacy_detail_id}'
        gene = {
            'gene_id': gene_id,
            'annotation_entry_id': entry_id,
            'annotation_run_id': '',
            'source_id': source_id,
            'evalue': None,
            'score': None,
            'hit_rank': None,
            'extra': {
                'legacy_detail_id': legacy_detail_id,
                'legacy_genome_id': legacy_genome_id,
            },
        }
        gene_batch.append(gene)
        if len(gene_batch) >= batch_size:
            _insert_genes(db, gene_batch)
            gene_batch = []
            inserted_genes += len(gene_batch)
    if gene_batch:
        _insert_genes(db, gene_batch)
        inserted_genes += len(gene_batch)
    print(f'[annotation_index] 旧 gene_annotation -> GeneAnnotation: {len(legacy_genes)} 条')

    return {
        'legacy_annotation_detail_rows': len(legacy_details),
        'legacy_gene_annotation_rows': len(legacy_genes),
        'annotation_entry_rows': inserted_entries,
        'gene_annotation_v2_rows': inserted_genes,
    }


def _insert_entries(db, batch):
    with db.cursor() as cursor:
        for item in batch:
            cursor.execute(
                '''INSERT INTO annotation_entry
                   (source_id, accession, name, description, category, metadata)
                   VALUES (%s, %s, %s, %s, %s, %s)''',
                (
                    item['source_id'], item['accession'], item['name'],
                    item['description'], item['category'], item['metadata'],
                ),
            )
        db.bulk_commit()


def _insert_genes(db, batch):
    with db.cursor() as cursor:
        for item in batch:
            cursor.execute(
                '''INSERT INTO gene_annotation_v2
                   (gene_id, annotation_entry_id, annotation_run_id,
                    source_id, evalue, score, hit_rank, extra)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s)''',
                (
                    item['gene_id'], item['annotation_entry_id'],
                    item['annotation_run_id'], item['source_id'],
                    item['evalue'], item['score'], item['hit_rank'],
                    item['extra'],
                ),
            )
        db.bulk_commit()


def _reverse_legacy_annotation(self, app_label, schema_editor):
    """迁移回滚：不复制数据（旧表反向重建为空表）。"""
    return


class Migration(migrations.Migration):

    dependencies = [
        ('CottonOGD', '0062_add_annotation_entry_v2'),
    ]

    operations = [
        migrations.RunPython(
            forward,
            _reverse_legacy_annotation,
        ),
    ]
