"""InterProScan 6 成员库 source 规范化 + level 标注（数据迁移，走 ORM）。

处理内容：
1. 删除上一版方案遗留的 interpro_l1 / interpro_l2 / interpro_l3 source 行
   （级别已改由各成员库 source 的 level 列承载）；
2. InterProScan 5 -> 6 改名：tigrfams -> ncbifam（IPS6 用 NCBIfam 取代
   TIGRFAMs）、gene3d -> cath-gene3d；
3. 补齐缺失的成员库 source 行（ncbifam / pirsr / cath-gene3d / mobidb-lite /
   coils / antifam / signalp / tmhmm / phobius ...）；
4. 按 interproscan.config.SOURCE_LEVELS 标注各 source 的 level
   （L1=interproscan(IPR)，L2=域/家族/位点/指纹，L3=结构分类/辅助预测）。

注：legacy 'domain' / 'unifire' 的存量数据需先由
`manage.py migrate_interproscan_tiers` 重建到各成员库 source，之后再退役。
"""
from django.db import migrations

# InterProScan 5 -> 6 的 source 改名
RENAMES = {
    'tigrfams': 'ncbifam',
    'gene3d': 'cath-gene3d',
}

# 遗留的上一版分级 source（级别改由成员库 source 承载）
LEGACY_TIER_SOURCES = ('interpro_l1', 'interpro_l2', 'interpro_l3')


def _source_levels():
    from CottonOGD.server.annotations.interproscan.config import SOURCE_LEVELS
    return dict(SOURCE_LEVELS)


def forwards(apps, schema_editor):
    AnnotationSource = apps.get_model('CottonOGD', 'AnnotationSource')
    AnnotationEntry = apps.get_model('CottonOGD', 'AnnotationEntry')

    # 1) 删除遗留 tier source（其 v2 行已清空；entry 级联删除）
    AnnotationSource.objects.filter(name__in=LEGACY_TIER_SOURCES).delete()

    # 2) InterProScan 5 -> 6 改名（目标名已存在时合并旧行）
    for old, new in RENAMES.items():
        src = AnnotationSource.objects.filter(name=old).first()
        if not src:
            continue
        target = AnnotationSource.objects.filter(name=new).first()
        if not target:
            src.name = new
            src.save(update_fields=['name'])
            continue
        # 旧行若有 entry，迁到新行（唯一键冲突的重复项直接丢弃）
        AnnotationEntry.objects.filter(source=src).update(source=target)
        src.delete()

    # 3) 补齐成员库 source 行 + 4) 标注 level
    levels = _source_levels()
    for name, level in levels.items():
        src = AnnotationSource.objects.filter(name=name).first()
        if not src:
            AnnotationSource.objects.create(
                name=name,
                description=f'InterProScan {name} ({level})',
                level=level)
            continue
        if src.level != level:
            src.level = level
            src.save(update_fields=['level'])


def backwards(apps, schema_editor):
    AnnotationSource = apps.get_model('CottonOGD', 'AnnotationSource')
    levels = _source_levels()
    for name, level in levels.items():
        AnnotationSource.objects.filter(name=name).update(level=level)


class Migration(migrations.Migration):

    dependencies = [
        ("CottonOGD", "0076_annotation_entry_drop_desc_columns"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]

