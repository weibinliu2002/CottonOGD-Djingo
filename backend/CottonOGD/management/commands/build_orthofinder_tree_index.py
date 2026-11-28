"""持久化合并基因树（Resolved_Gene_Trees.txt）的 OG -> 行首偏移索引。

OrthoFinder 3.2 把所有基因树合并为约 856MB 的
``Resolved_Gene_Trees/Resolved_Gene_Trees.txt``（每行 ``OGxxxx: (newick)``）。
现有视图首次请求时在进程内重建索引；本命令把它持久化到
``<ORTHOFINDER_INDEX_DIR>/tree/tree_offsets.json``，重启后无需重扫。

用法：
  python manage.py build_orthofinder_tree_index
  python manage.py build_orthofinder_tree_index --force
"""
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = '构建/刷新基因树行偏移索引（tree_offsets.json）。'

    def add_arguments(self, parser):
        parser.add_argument('--force', action='store_true')

    def handle(self, *args, **options):
        from CottonOGD.server.orthofinder_files import (
            build_tree_offsets, resolved_tree_path, tree_index_path,
        )
        src = resolved_tree_path()
        if not src.is_file():
            raise CommandError(f'找不到 {src}')
        idx = build_tree_offsets(force=options['force'])
        from CottonOGD.server.orthofinder_files import invalidate_caches
        invalidate_caches()
        self.stdout.write(self.style.SUCCESS(
            f'完成：{len(idx):,} 个 OG，索引写入 {tree_index_path()}'))
