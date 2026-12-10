"""检查注释索引（annotation_index_validate）。

- 校验版本目录存在、manifest 完整、四种字典 SQLite 完整性通过；
- 可选校验多个版本，支持回滚前检查。
"""
from __future__ import annotations

import argparse
import os
import sys

from django.conf import settings
from django.core.management.base import BaseCommand

from CottonOGD.server.annotation_index import (
    current_version, latest_version, validate_version, validate_all, index_dir,
)


SOURCES = ['uniprot', 'interproscan', 'eggnog', 'unifire']


class Command(BaseCommand):
    help = '检查注释索引：版本、字典完整性、manifest 是否有效。'

    def create_parser(self, prog_name, subcommand, **kwargs):
        from django.core.management.base import CommandParser, DjangoHelpFormatter

        kwargs.setdefault('formatter_class', DjangoHelpFormatter)
        parser = CommandParser(
            prog=f'{os.path.basename(prog_name)!s} {subcommand!s}',
            description=self.help or None,
            missing_args_message=getattr(self, 'missing_args_message', None),
            called_from_command_line=getattr(self, '_called_from_command_line', None),
            **kwargs,
        )
        parser.add_argument('--settings', default=None,
            help='The Python path to a settings module, e.g. myproject.settings.main. If not provided, the DJANGO_SETTINGS_MODULE env variable will be used.')
        parser.add_argument('--pythonpath', default=None,
            help='A directory to add to the Python path, e.g. /home/djangoprojects/myproject.')
        parser.add_argument('--traceback', action='store_true',
            help='Display a full stack trace on CommandError exceptions.')
        parser.add_argument('--no-color', action='store_true',
            help="Don't colorize the command output.")
        parser.add_argument('--force-color', action='store_true',
            help='Force colorization of the command output.')
        parser.add_argument('-v', '--verbosity', default=1, type=int,
            choices=[0, 1, 2, 3],
            help='Verbosity level; 0=minimal output, 1=normal output, 2=verbose output, 3=very verbose output')
        if getattr(self, 'requires_system_checks', True):
            parser.add_argument('--skip-checks', action='store_true',
                help='Skip system checks.')
        version_action = next(
            (a for a in parser._actions if '--version' in (a.option_strings or [])),
            None,
        )
        if version_action is not None:
            parser._actions.remove(version_action)
            for opt in version_action.option_strings:
                parser._option_string_actions.pop(opt, None)
            for group in parser._action_groups:
                if version_action in group._group_actions:
                    group._group_actions.remove(version_action)
        self.add_arguments(parser)
        return parser

    def add_arguments(self, parser):
        parser.add_argument('--all', action='store_true', help='校验所有已构建版本')
        parser.add_argument('--version', help='仅校验指定版本')

    def handle(self, *args, **options):
        version = options.get('version')
        if version:
            versions = [version]
        elif options.get('all'):
            versions = [
                v.name for v in index_dir().iterdir()
                if v.is_dir() and v.name != 'current' and not v.name.startswith('.')
            ]
        else:
            versions = [current_version() or latest_version()]
        self.stdout.write(f'[validate] 版本目录: {index_dir()}')
        if not versions:
            self.stdout.write('[validate] 未找到任何版本，请先构建。')
            return 0
        results = validate_all(versions)
        for version, res in results.items():
            status = '通过' if res['ok'] else '失败'
            self.stdout.write(f'[validate] {version}: {status}'
                              + (f' -> {res.get("error")}' if res.get('error') else ''))
            integrity = res.get('integrity', {})
            for source, info in integrity.get('dictionaries', {}).items():
                self.stdout.write(
                    f'  - {source}: {info.get("integrity", info.get("error", ""))}'
                )
        return 0
