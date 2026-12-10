"""annotation_source 改用 InterProScan 6 官方成员库名 + 三级 level（数据迁移，走 ORM）。

处理内容：
1. 旧内部小写成员库名 -> IPS6 官方成员库名（与 inspr6.tsv 的 database 列一致）：
   pfam->Pfam、smart->SMART、cdd->CDD、panther->PANTHER、prosite->PROSITE patterns、
   prints->PRINTS、pirsf->PIRSF、pirsr->PIRSR、ncbifam->NCBIFAM、sfld->SFLD、
   hamap->HAMAP、funfam->FunFam、mobidb-lite->MobiDB-lite、coils->COILS、
   antifam->AntiFam、signalp->SignalP、tmhmm->TMHMM、phobius->Phobius、
   superfamily->SUPERFAMILY、gene3d/cath-gene3d->CATH-Gene3D；
2. 拆分 PROSITE：IPS6 分 PROSITE patterns / PROSITE profiles 两个成员库，
   旧 'prosite' 行改名为 'PROSITE patterns'，新建 'PROSITE profiles' 行；
3. 补齐缺失的成员库 source 行，并按 interproscan.config.SOURCE_LEVELS
   标注 level（L1=interproscan(IPR)，L2=结构域/家族/位点/指纹，
   L3=结构分类/辅助预测）；
4. 退役旧版统一来源 'domain'（IPS5 时代的合并来源）。

注：level 的语义已由 source.level 承载，annotation_entry 不再存 level。
"""
from django.db import migrations

# 旧内部名 -> IPS6 官方成员库名
RENAMES = {
    'pfam': 'Pfam',
    'smart': 'SMART',
    'cdd': 'CDD',
    'panther': 'PANTHER',
    'prosite': 'PROSITE patterns',
    'prints': 'PRINTS',
    'pirsf': 'PIRSF',
    'pirsr': 'PIRSR',
    'ncbifam': 'NCBIFAM',
    'sfld': 'SFLD',
    'hamap': 'HAMAP',
    'funfam': 'FunFam',
    'mobidb-lite': 'MobiDB-lite',
    'coils': 'COILS',
    'antifam': 'AntiFam',
    'signalp': 'SignalP',
    'tmhmm': 'TMHMM',
    'phobius': 'Phobius',
    'superfamily': 'SUPERFAMILY',
    'gene3d': 'CATH-Gene3D',
    'cath-gene3d': 'CATH-Gene3D',
    'cathgene3d': 'CATH-Gene3D',
}

# 旧版统一来源（IPS5 时代的合并 domain 行）
LEGACY_SOURCES = ('domain',)


def _source_levels():
    from CottonOGD.server.annotations.interproscan.config import SOURCE_LEVELS
    return dict(SOURCE_LEVELS)


def _source_descriptions():
    from CottonOGD.server.annotations.interproscan.config import (
        SOURCE_DESCRIPTIONS)
    return dict(SOURCE_DESCRIPTIONS)


def forwards(apps, schema_editor):
    AnnotationSource = apps.get_model('CottonOGD', 'AnnotationSource')
    AnnotationEntry = apps.get_model('CottonOGD', 'AnnotationEntry')

    # 1) 退役旧版统一来源
    AnnotationSource.objects.filter(name__in=LEGACY_SOURCES).delete()

    # 2) 改名（目标名已存在时把 entry 迁到目标行，重复项丢弃）
    for old, new in RENAMES.items():
        src = AnnotationSource.objects.filter(name=old).first()
        if not src:
            continue
        target = AnnotationSource.objects.filter(name=new).first()
        if not target:
            src.name = new
            src.save(update_fields=['name'])
            continue
        AnnotationEntry.objects.filter(source=src).update(source=target)
        src.delete()

    # 3) 补齐成员库 source 行 + 4) 标注 level 与 IPS6 描述
    levels = _source_levels()
    descriptions = _source_descriptions()
    for name, level in levels.items():
        src = AnnotationSource.objects.filter(name=name).first()
        if not src:
            AnnotationSource.objects.create(
                name=name,
                description=descriptions.get(
                    name, f'InterProScan {name} ({level})'),
                level=level)
            continue
        updates = []
        if src.level != level:
            src.level = level
            updates.append('level')
        desc = descriptions.get(name)
        if desc and src.description != desc:
            src.description = desc
            updates.append('description')
        if updates:
            src.save(update_fields=updates)


def backwards(apps, schema_editor):
    AnnotationSource = apps.get_model('CottonOGD', 'AnnotationSource')
    levels = _source_levels()
    for name, level in levels.items():
        AnnotationSource.objects.filter(name=name).update(level=level)


class Migration(migrations.Migration):

    dependencies = [
        ("CottonOGD", "0078_remove_annotationentry_category"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
