# genemaster.genome_id: species.name (varchar) -> species.id (bigint)
#
# 原 FK 指向 species(name)。本迁移新增临时 bigint 列，按 name 回填 species.id，
# 重建索引/唯一约束/外键，并把 alias 统一改为 ``{genome_id}_{geneid}``。
#
# 这是一次重数据迁移（genemaster 约 1700 万行），DDL 与索引重建可能各需
# 数十秒到数分钟；forward 内临时关闭 pymysql 的 read_timeout，避免连接被
# 客户端 60s 超时打断（DDL 仍会在服务端继续执行）。
from django.db import migrations, models
import django.db.models.deletion


BATCH_SIZE = 50000


def _fetch_one(cur, sql, params=None):
    cur.execute(sql, params or [])
    return cur.fetchone()


def _fetch_col(cur, sql, params=None):
    cur.execute(sql, params or [])
    return [row[0] for row in cur.fetchall()]


def _table_max_id(cur, table):
    return int(_fetch_one(cur, f'SELECT COALESCE(MAX(id), 0) FROM {table}')[0])


def _for_each_batch(cur, table, sql, batch_size=BATCH_SIZE):
    last = 0
    max_id = _table_max_id(cur, table)
    while last < max_id:
        upper = min(last + batch_size, max_id)
        cur.execute(sql, [last, upper])
        last = upper


def forwards(apps, schema_editor):
    conn = schema_editor.connection
    conn.ensure_connection()
    raw = conn.connection
    old_timeout = getattr(raw, '_read_timeout', None)
    raw._read_timeout = None  # 长 DDL/索引重建不因客户端读超时断连
    try:
        with conn.cursor() as cur:
            # 0) 确保所有 genome 名都能映射到 species.id
            missing = _fetch_one(cur, """
                SELECT COUNT(*) FROM genemaster g
                LEFT JOIN species s ON s.name = g.genome_id
                WHERE s.id IS NULL
            """)[0]
            if missing:
                raise RuntimeError(
                    f'有 {missing} 行 genemaster.genome_id 无法匹配 species.name，'
                    '请先修正数据再迁移')

            # 1) 临时整数列
            cur.execute(
                'ALTER TABLE genemaster ADD COLUMN genome_id_new BIGINT NULL')

            # 2) 按 name 回填 species.id（按主键分批）
            _for_each_batch(cur, 'genemaster', """
                UPDATE genemaster g
                SET g.genome_id_new = (
                    SELECT s.id FROM species s WHERE s.name = g.genome_id)
                WHERE g.id > %s AND g.id <= %s
            """)
            still_null = _fetch_one(
                cur,
                'SELECT COUNT(*) FROM genemaster WHERE genome_id_new IS NULL')[0]
            if still_null:
                raise RuntimeError(
                    f'回填后仍有 {still_null} 行 genome_id_new 为空')

            # 3) 删除旧外键
            fks = _fetch_col(cur, """
                SELECT CONSTRAINT_NAME
                FROM information_schema.KEY_COLUMN_USAGE
                WHERE TABLE_SCHEMA = DATABASE()
                  AND TABLE_NAME = 'genemaster'
                  AND COLUMN_NAME = 'genome_id'
                  AND REFERENCED_TABLE_NAME IS NOT NULL
            """)
            for fk in fks:
                cur.execute(f'ALTER TABLE genemaster DROP FOREIGN KEY `{fk}`')

            # 4) 删除包含 genome_id 的索引（unique genome_gene / genome 索引 /
            #    region 索引）
            indexes = _fetch_col(cur, """
                SELECT DISTINCT INDEX_NAME
                FROM information_schema.STATISTICS
                WHERE TABLE_SCHEMA = DATABASE()
                  AND TABLE_NAME = 'genemaster'
                  AND COLUMN_NAME = 'genome_id'
            """)
            for idx in indexes:
                cur.execute(f'ALTER TABLE genemaster DROP INDEX `{idx}`')

            # 5) 删除旧列并重命名
            cur.execute('ALTER TABLE genemaster DROP COLUMN genome_id')
            cur.execute('ALTER TABLE genemaster '
                        'CHANGE COLUMN genome_id_new genome_id BIGINT NOT NULL')

            # 6) alias -> {genome_id}_{geneid}；先摘掉唯一索引避免过程冲突
            alias_unique = _fetch_col(cur, """
                SELECT DISTINCT INDEX_NAME
                FROM information_schema.STATISTICS
                WHERE TABLE_SCHEMA = DATABASE()
                  AND TABLE_NAME = 'genemaster'
                  AND COLUMN_NAME = 'alias'
                  AND NON_UNIQUE = 0
            """)
            for idx in alias_unique:
                cur.execute(f'ALTER TABLE genemaster DROP INDEX `{idx}`')
            _for_each_batch(cur, 'genemaster', """
                UPDATE genemaster
                SET alias = CONCAT(genome_id, '_', geneid)
                WHERE id > %s AND id <= %s
            """)
            cur.execute(
                'ALTER TABLE genemaster '
                'ADD UNIQUE INDEX genemaster_alias_2ce51b57_uniq (alias)')

            # 7) 重建唯一约束 / 普通索引 / 外键
            cur.execute('ALTER TABLE genemaster '
                        'ADD UNIQUE INDEX genome_gene (genome_id, geneid)')
            cur.execute('CREATE INDEX genemaster_genome__321e68_idx '
                        'ON genemaster (genome_id)')
            cur.execute('CREATE INDEX genemaster_region_idx '
                        'ON genemaster (genome_id, chromosome, start)')
            cur.execute(
                'ALTER TABLE genemaster ADD CONSTRAINT '
                'genemaster_genome_id_fk_species_id FOREIGN KEY (genome_id) '
                'REFERENCES species (id) ON DELETE CASCADE')
    finally:
        raw._read_timeout = old_timeout


class Migration(migrations.Migration):

    dependencies = [
        ("CottonOGD", "0067_add_master_coordinates"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunPython(forwards, migrations.RunPython.noop),
            ],
            state_operations=[
                migrations.AlterField(
                    model_name="genemaster",
                    name="genome",
                    field=models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        to="CottonOGD.species_info"),
                ),
            ],
        ),
    ]
