#!/usr/bin/env python3
"""
为 JBrowse 生成「基因组两两比较」专用配置（多基因组共线性 / 点图）。

背景
----
``static/jbrowse/data/<genome>/config.json`` 是**单基因组**配置：``defaultSession``
里只有一个 ``LinearGenomeView``，即使 ``assemblies`` 里列了多个物种，也没有
``DotplotView`` / ``LinearSyntenyView``，因此 JBrowse 里无法做两个基因组的比较。

本脚本基于已发布的 jcvi 共线性结果
（``static/synteny/<source>_to_<target>/work/``）为每个**有向**基因组对生成一份
独立配置：

    static/jbrowse/pairs/<source>__<target>.json

配置内容
--------
* ``assemblies``：source 与 target 两个基因组，各自指向自己的
  ``/jbrowse/large/<genome>/<genome>.genome.fa.gz``；
* ``tracks``：两个基因组的 GFF / GO / KEGG 注释 track，以及一条
  ``SyntenyTrack``（``MCScanSimpleAnchorsAdapter``，读取 jcvi 的
  ``<src>.<tgt>.anchors`` + ``<src>.bed`` + ``<tgt>.bed``）；
* ``defaultSession``：一个 ``LinearGenomeView``（source 基因组常规浏览）
  + 一个 ``DotplotView``（两个基因组的全基因组点图）。

用法
----
    python scripts/build_jbrowse_pair_configs.py            # 全量生成
    python scripts/build_jbrowse_pair_configs.py --dry-run   # 只统计
    python scripts/build_jbrowse_pair_configs.py --force     # 覆盖已存在
    python scripts/build_jbrowse_pair_configs.py --pair A_to_B

配套索引 ``static/jbrowse/pairs/index.json`` 供前端列举可比较的基因组对。
"""
import argparse
import json
import os
import re
import sys

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JBROWSE_ROOT = os.path.join(BASE_DIR, 'static', 'jbrowse')
GENOME_DATA = os.path.join(JBROWSE_ROOT, 'data')
# 以实时共线性结果为准（与 v1/synteny、/synteny/ 静态服务同源）；
# static/synteny 只是 675 对有向 pair 的发布快照，会漏掉新结果。
SYNTENY_PUBLIC = os.path.join(BASE_DIR, 'data', 'synteny')
OUT_DIR = os.path.join(JBROWSE_ROOT, 'pairs')

# 单基因组的注释 track（与 data/<genome>/config.json 保持一致的 trackId 后缀）
ANNOTATION_SUFFIXES = [
    ('biological_process_annotation', '_biological_process.sorted.gff.gz', 'GO: Biological Process'),
    ('cellular_component_annotation', '_cellular_component.sorted.gff.gz', 'GO: Cellular Component'),
    ('molecular_function_annotation', '_molecular_function.sorted.gff.gz', 'GO: Molecular Function'),
    ('kegg_annotation', 'KO.sorted.gff.gz', 'KEGG Annotation'),
]


def log(msg):
    print(msg, flush=True)


def safe(name):
    """jcvi ``safe()``：文件名里的点替换为下划线（点会破坏 URL 与文件名解析）。"""
    return name.replace('.', '_')


def genome_dir(genome):
    return os.path.join(GENOME_DATA, genome)


def has_genome_fasta(genome):
    return os.path.exists(os.path.join(genome_dir(genome), f'{genome}.genome.fa.gz'))


def read_fai_info(genome):
    """返回 (第一条序列名, 总长度)，失败返回 (None, 0)。"""
    fai = os.path.join(genome_dir(genome), f'{genome}.genome.fa.gz.fai')
    if not os.path.exists(fai):
        return None, 0
    first, total = None, 0
    try:
        with open(fai, encoding='utf-8') as fh:
            for line in fh:
                parts = line.rstrip('\n').split('\t')
                if len(parts) < 2:
                    continue
                if first is None:
                    first = parts[0]
                try:
                    total += int(parts[1])
                except ValueError:
                    pass
    except OSError:
        return None, 0
    return first, total


def reference_sequence_track(genome):
    base = f'/jbrowse/large/{genome}/{genome}.genome.fa.gz'
    return {
        'type': 'ReferenceSequenceTrack',
        'trackId': f'{genome}-ReferenceSequenceTrack',
        'adapter': {
            'type': 'BgzipFastaAdapter',
            'fastaLocation': {'uri': base, 'locationType': 'UriLocation'},
            'faiLocation': {'uri': base + '.fai', 'locationType': 'UriLocation'},
            'gziLocation': {'uri': base + '.gzi', 'locationType': 'UriLocation'},
        },
    }


def feature_track(track_id, name, genome, gff_name):
    """单条注释 GFF track（gff_name 为该基因组目录下的文件名）。"""
    base = f'/jbrowse/large/{genome}/{gff_name}'
    return {
        'type': 'FeatureTrack',
        'trackId': track_id,
        'name': name,
        'adapter': {
            'type': 'Gff3TabixAdapter',
            'gffGzLocation': {'uri': base, 'locationType': 'UriLocation'},
            'index': {
                'location': {'uri': base + '.tbi', 'locationType': 'UriLocation'},
                'indexType': 'TBI',
            },
        },
        'assemblyNames': [genome],
    }


def annotation_tracks(genome):
    """该基因组可用的注释 track 列表（文件不存在则跳过）。"""
    tracks = []
    gff = f'{genome}.gff.gz'
    if os.path.exists(os.path.join(genome_dir(genome), gff)):
        tracks.append(feature_track(f'GFF::{genome}', genome, genome, gff))
    for suffix, filename, label in ANNOTATION_SUFFIXES:
        gff_name = f'{genome}{filename}'
        if os.path.exists(os.path.join(genome_dir(genome), gff_name)):
            tracks.append(
                feature_track(f'{suffix}::{genome}', label, genome, gff_name)
            )
    return tracks


def find_pair_files(pair_dir, source, target):
    """在已发布的 pair 目录里定位 anchors 与两个 bed 文件。

    返回 ``(anchors, bed1_name, bed2_name)``，任一缺失则返回 ``None``。
    文件名规则：``<src>.<tgt>.anchors`` / ``<src>.bed`` / ``<tgt>.bed``（点已换成下划线）。
    """
    work = os.path.join(pair_dir, 'work')
    if not os.path.isdir(work):
        return None
    try:
        names = set(os.listdir(work))
    except OSError:
        return None

    anchors_name = f'{safe(source)}.{safe(target)}.anchors.simple'
    bed1_name = f'{safe(source)}.bed'
    bed2_name = f'{safe(target)}.bed'
    for name in (anchors_name, bed1_name, bed2_name):
        if name not in names:
            return None
    return anchors_name, bed1_name, bed2_name


def synteny_track(source, target, anchors, bed1, bed2):
    """MCScanSimpleAnchorsAdapter。

    注意：适配器解析的是 jcvi **6 列** ``.anchors.simple``
    （block 首末基因/score/strand），不是 3 列 ``.anchors``——后者会因
    BED 查不到 feature 而抛错。脚本优先选择 ``.anchors.simple``。
    """
    pair = f'{source}_to_{target}'
    track_id = f'synteny::{source}::{target}'
    return {
        'type': 'SyntenyTrack',
        'trackId': track_id,
        'name': f'{source} vs {target} (jcvi anchors)',
        'category': ['Annotation'],
        'assemblyNames': [source, target],
        'adapter': {
            'type': 'MCScanSimpleAnchorsAdapter',
            'mcscanSimpleAnchorsLocation': {
                'uri': f'/synteny/{pair}/work/{anchors}',
                'locationType': 'UriLocation',
            },
            'bed1Location': {
                'uri': f'/synteny/{pair}/work/{bed1}',
                'locationType': 'UriLocation',
            },
            'bed2Location': {
                'uri': f'/synteny/{pair}/work/{bed2}',
                'locationType': 'UriLocation',
            },
            'assemblyNames': [source, target],
        },
    }


def build_pair_config(source, target, anchors, bed1_name, bed2_name):
    track_id = f'synteny::{source}::{target}'
    syn = synteny_track(source, target, anchors, bed1_name, bed2_name)

    tracks = []
    tracks.extend(annotation_tracks(source))
    tracks.extend(annotation_tracks(target))
    tracks.append(syn)

    src_ref, src_len = read_fai_info(source)
    tgt_ref, tgt_len = read_fai_info(target)
    # 全基因组点图的缩放：让整条基因组落在 ~1000px 内
    bp_per_px = max(1, round(max(src_len, tgt_len) / 1000)) if max(src_len, tgt_len) else 100000

    lgv_tracks = []
    for t in tracks:
        if t['type'] != 'FeatureTrack':
            continue
        if t['assemblyNames'] != [source]:
            continue
        suffix = t['trackId'].split('::', 1)[1] if '::' in t['trackId'] else t['trackId']
        lgv_tracks.append({
            'type': 'FeatureTrack',
            'configuration': t['trackId'],
            'displays': [{
                'type': 'LinearBasicDisplay',
                'configuration': f"{t['trackId']}-LinearBasicDisplay",
            }],
        })

    return {
        'formatVersion': 1,
        'assemblies': [
            {'name': source, 'sequence': reference_sequence_track(source)},
            {'name': target, 'sequence': reference_sequence_track(target)},
        ],
        'configuration': {},
        'connections': [],
        'tracks': tracks,
        'defaultSession': {
            'name': f'{source} vs {target}',
            'views': [
                {
                    'id': 'linearGenomeView',
                    'type': 'LinearGenomeView',
                    'tracks': lgv_tracks,
                },
                {
                    'id': 'dotplotView',
                    'type': 'DotplotView',
                    'displayName': f'{source} vs {target} dotplot',
                    'assemblyNames': [source, target],
                    'hview': {'displayedRegions': [], 'bpPerPx': bp_per_px, 'offsetPx': 0},
                    'vview': {'displayedRegions': [], 'bpPerPx': bp_per_px, 'offsetPx': 0},
                    'tracks': [{
                        'type': 'SyntenyTrack',
                        'configuration': track_id,
                        'displays': [{
                            'type': 'DotplotDisplay',
                            'configuration': f'{track_id}-DotplotDisplay',
                        }],
                    }],
                },
            ],
        },
    }, {
        'source': source,
        'target': target,
        'source_ref': src_ref,
        'target_ref': tgt_ref,
        'source_length': src_len,
        'target_length': tgt_len,
        'bed1': bed1_name,
        'bed2': bed2_name,
    }


def main():
    ap = argparse.ArgumentParser(description='生成 JBrowse 两基因组比较配置')
    ap.add_argument('--dry-run', action='store_true', help='只统计不写文件')
    ap.add_argument('--force', action='store_true', help='覆盖已存在的配置')
    ap.add_argument('--pair', help='只处理某个 pair 目录名，如 G.x_to_G.y')
    args = ap.parse_args()

    if not os.path.isdir(SYNTENY_PUBLIC):
        log(f'找不到已发布的共线性目录: {SYNTENY_PUBLIC}')
        return 1

    pair_dirs = sorted(
        d for d in os.listdir(SYNTENY_PUBLIC)
        if '_to_' in d and os.path.isdir(os.path.join(SYNTENY_PUBLIC, d))
    )
    if args.pair:
        pair_dirs = [d for d in pair_dirs if d == args.pair]

    os.makedirs(OUT_DIR, exist_ok=True)

    index = []
    written = skipped = 0
    for pair_dir in pair_dirs:
        source, target = pair_dir.split('_to_', 1)
        if source == target:
            skipped += 1
            continue
        if not (has_genome_fasta(source) and has_genome_fasta(target)):
            skipped += 1
            continue
        found = find_pair_files(os.path.join(SYNTENY_PUBLIC, pair_dir), source, target)
        if not found:
            skipped += 1
            continue
        anchors, bed1_name, bed2_name = found

        config, meta = build_pair_config(
            source, target, anchors, bed1_name, bed2_name
        )
        out_name = f'{source}__{target}.json'
        out_path = os.path.join(OUT_DIR, out_name)
        meta['config'] = f'pairs/{out_name}'
        index.append(meta)
        if args.dry_run:
            continue
        if os.path.exists(out_path) and not args.force:
            skipped += 1
            continue
        with open(out_path, 'w', encoding='utf-8') as fh:
            json.dump(config, fh, ensure_ascii=False, indent=1)
        written += 1

    if not args.dry_run:
        index.sort(key=lambda x: (x['source'], x['target']))
        with open(os.path.join(OUT_DIR, 'index.json'), 'w', encoding='utf-8') as fh:
            json.dump({'pairs': index}, fh, ensure_ascii=False, indent=1)

    log(f'共线对目录 {len(pair_dirs)} 个，写出配置 {written} 个，跳过 {skipped} 个')
    return 0


if __name__ == '__main__':
    sys.exit(main())
