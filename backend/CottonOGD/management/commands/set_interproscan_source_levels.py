"""标注 InterProScan 成员库 source 行的 level，并确保 source 行存在。

- 复用既有 annotation_source 行（name 用 InterProScan 6 官方成员库名：
  Pfam/SMART/CDD/PANTHER/PROSITE patterns/PROSITE profiles/PRINTS/PIRSF/PIRSR/
  NCBIFAM/HAMAP/SFLD/CATH-Gene3D/SUPERFAMILY/MobiDB-lite/COILS/AntiFam/...）；
- 缺失的成员库按需新建同名行并写 level，同时同步 IPS6 官方描述；
- L1（IPR）用 'interproscan' 行，level='L1'；
- 非 InterProScan 来源（uniprot/eggnog/unifire）level 保持 NULL。

幂等：可重复执行。
用法：
    python manage.py set_interproscan_source_levels --dry-run
"""
from __future__ import annotations

from django.core.management.base import BaseCommand
from django.db import transaction

from CottonOGD.models import AnnotationSource
from CottonOGD.server.annotations.interproscan.config import (
    SOURCE_NAME, SOURCE_LEVELS, SOURCE_DESCRIPTIONS, LEVEL_L1,
)


def _describe(name: str, level: str) -> str:
    """source 行的描述：优先用 InterProScan 6 成员库官方描述。"""
    desc = SOURCE_DESCRIPTIONS.get(name)
    if desc:
        return desc
    return f'InterProScan {name} ({level})'


class Command(BaseCommand):
    help = '确保 InterProScan 成员库 annotation_source 行存在并标注 level'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true',
                            help='只报告，不写库')

    def handle(self, *args, **options):
        dry_run = bool(options['dry_run'])
        wanted = dict(SOURCE_LEVELS)
        wanted[SOURCE_NAME] = LEVEL_L1

        created, updated, skipped = [], [], []
        with transaction.atomic():
            for name, level in sorted(wanted.items()):
                src = AnnotationSource.objects.filter(name=name).first()
                if src is None:
                    if dry_run:
                        created.append((name, level))
                        continue
                    src = AnnotationSource.objects.create(
                        name=name,
                        description=_describe(name, level),
                        level=level,
                    )
                    created.append((name, level))
                    continue
                new_desc = _describe(name, level)
                if src.level == level and src.description == new_desc:
                    skipped.append((name, level))
                    continue
                if dry_run:
                    updated.append((name, src.level, level))
                    continue
                src.level = level
                src.description = new_desc
                src.save(update_fields=['level', 'description'])
                updated.append((name, None, level))
            if dry_run:
                transaction.set_rollback(True)

        self.stdout.write(f'[create] {len(created)}: {created}')
        self.stdout.write(f'[update] {len(updated)}: {updated}')
        self.stdout.write(f'[ok] {len(skipped)}: {skipped}')
        self.stdout.write(self.style.SUCCESS(
            f'InterProScan source 行共 {len(wanted)} 个'
            f'（新建 {len(created)}，更新 {len(updated)}，已正确 {len(skipped)}）'))
