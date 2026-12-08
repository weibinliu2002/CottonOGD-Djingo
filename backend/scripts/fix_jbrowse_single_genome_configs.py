#!/usr/bin/env python3
"""修正单基因组 ``config.json`` 中的跨基因组轨道（幂等）。

单基因组配置的语义是「只含自身 Assembly + 自身轨道」。历史上少量配置由一次性
脚本写入了跨基因组 ``SyntenyTrack`` / 多 Assembly，其中部分引用未注册的
Assembly，JBrowse 解析时会报错或静默失败。

本脚本只做**定向修正**，不做全量覆盖：
* 删除 ``assemblies`` 中不是本目录基因组名的条目；
* 删除 ``assemblyNames`` 不是 ``[本基因组]`` 的 track；
* 同步清理 ``defaultSession`` 中对已删除 track 的引用；
* 只在确有改动时写回，并在 ``data/jbrowse/backups/`` 留一份首次备份。

用法::

    python scripts/fix_jbrowse_single_genome_configs.py --dry-run
    python scripts/fix_jbrowse_single_genome_configs.py
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_ROOT = os.path.join(BASE_DIR, 'static', 'jbrowse', 'data')
BACKUP_ROOT = os.path.join(BASE_DIR, 'data', 'jbrowse', 'backups')


def log(msg):
    print(msg, flush=True)


def clean_config(genome: str, config: dict):
    """返回 (new_config, changed, removed_track_ids)。"""
    assemblies = config.get('assemblies', [])
    kept_assemblies = [a for a in assemblies if a.get('name') == genome]
    changed = len(kept_assemblies) != len(assemblies)

    kept_tracks = []
    removed_ids = set()
    for track in config.get('tracks', []):
        names = track.get('assemblyNames')
        if names and names != [genome]:
            removed_ids.add(track.get('trackId'))
            changed = True
            continue
        kept_tracks.append(track)

    # 清理 defaultSession 中对被删除 track 的引用
    session = config.get('defaultSession') or {}
    for view in session.get('views', []):
        tracks = view.get('tracks') or []
        kept_view_tracks = [
            t for t in tracks
            if t.get('configuration') not in removed_ids
        ]
        if len(kept_view_tracks) != len(tracks):
            view['tracks'] = kept_view_tracks
            changed = True

    if changed:
        config['assemblies'] = kept_assemblies
        config['tracks'] = kept_tracks
    return config, changed, removed_ids


def backup(genome: str, path: str):
    dest_dir = os.path.join(BACKUP_ROOT, genome)
    dest = os.path.join(dest_dir, 'config.json')
    if os.path.exists(dest):
        return
    os.makedirs(dest_dir, exist_ok=True)
    shutil.copy2(path, dest)


def main():
    ap = argparse.ArgumentParser(description='修正单基因组 JBrowse config 的跨基因组轨道')
    ap.add_argument('--dry-run', action='store_true')
    args = ap.parse_args()

    fixed = 0
    for genome in sorted(os.listdir(DATA_ROOT)):
        path = os.path.join(DATA_ROOT, genome, 'config.json')
        if not os.path.isfile(path):
            continue
        with open(path, encoding='utf-8') as fh:
            config = json.load(fh)
        new_config, changed, removed = clean_config(genome, config)
        if not changed:
            continue
        fixed += 1
        log(f'{"[dry-run] " if args.dry_run else ""}{genome}: '
            f'移除跨基因组 track {sorted(x for x in removed if x)} '
            f'assemblies -> {[a.get("name") for a in new_config["assemblies"]]}')
        if args.dry_run:
            continue
        backup(genome, path)
        with open(path, 'w', encoding='utf-8') as fh:
            json.dump(new_config, fh, ensure_ascii=False, indent=1)
    log(f'共修正 {fixed} 份配置')
    return 0


if __name__ == '__main__':
    sys.exit(main())
