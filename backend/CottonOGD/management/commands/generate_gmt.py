"""管理命令：生成 GMT 文件用于 GO/KEGG 富集分析。

用法：
  python manage.py generate_gmt <genome_name>       # 为单个物种生成 GMT
  python manage.py generate_all_gmt                # 为所有物种生成 GMT
  python manage.py generate_gmt --force            # 强制重新生成（覆盖缓存）
"""
from __future__ import annotations

import os
from datetime import datetime

from django.core.management.base import BaseCommand

from CottonOGD.server.annotations.gmt import (
    get_gmt_for_genome,
    list_available_genomes,
    save_gmt_version,
)


class Command(BaseCommand):
    help = 'Generate GMT files for GO/KEGG enrichment analysis'

    def add_arguments(self, parser):
        parser.add_argument(
            'genome',
            nargs='?',
            type=str,
            help='Genome name (optional, generate for all if not specified)',
        )
        parser.add_argument(
            '--force',
            action='store_true',
            default=False,
            help='Force regeneration even if cache exists',
        )

    def handle(self, *args, **options):
        genome = options.get('genome')
        force = options.get('force', False)

        if genome:
            # Generate GMT for specific genome
            self.stdout.write(
                f'Generating GMT for genome: {genome}...'
            )
            gmt_data = get_gmt_for_genome(genome, force_regenerate=force)
            if gmt_data:
                self.stdout.write(
                    self.style.SUCCESS(
                        f'  GO BP: {len(gmt_data.get("go_bp", []))} terms'
                    )
                )
                self.stdout.write(
                    self.style.SUCCESS(
                        f'  GO MF: {len(gmt_data.get("go_mf", []))} terms'
                    )
                )
                self.stdout.write(
                    self.style.SUCCESS(
                        f'  GO CC: {len(gmt_data.get("go_cc", []))} terms'
                    )
                )
                self.stdout.write(
                    self.style.SUCCESS(
                        f'  KEGG Pathway: {len(gmt_data.get("kegg_pathway", []))} terms'
                    )
                )
                self.stdout.write(
                    self.style.SUCCESS(
                        f'  KEGG KO: {len(gmt_data.get("kegg_ko", []))} terms'
                    )
                )
            else:
                self.stdout.write(
                    self.style.ERROR(f'Failed to generate GMT for {genome}')
                )
        else:
            # Generate GMT for all genomes
            self.stdout.write('Generating GMT for all genomes...')
            genomes = list_available_genomes()
            self.stdout.write(f'Found {len(genomes)} genomes')

            generated = 0
            failed = 0

            for g in genomes:
                try:
                    gmt_data = get_gmt_for_genome(g, force_regenerate=force)
                    if gmt_data:
                        generated += 1
                        # Log progress every 10 genomes
                        if generated % 10 == 0:
                            self.stdout.write(
                                f'  Progress: {generated}/{len(genomes)} generated'
                            )
                    else:
                        failed += 1
                except Exception as e:
                    failed += 1
                    self.stdout.write(
                        self.style.WARNING(
                            f'  Failed {g}: {str(e)[:80]}'
                        )
                    )  # Close self.stdout.write

            # Save version info
            from CottonOGD.server.annotations.gmt import get_gmt_version, save_gmt_version
            version_data = get_gmt_version()
            version_data['last_generated'] = datetime.now().isoformat()
            version_data['total_genomes'] = len(genomes)
            version_data['generated_genomes'] = generated
            save_gmt_version(version_data)

            self.stdout.write(
                self.style.SUCCESS(
                    f'Done: {generated} generated, {failed} failed'
                )
            )