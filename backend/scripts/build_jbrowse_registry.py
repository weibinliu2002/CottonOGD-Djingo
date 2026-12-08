#!/usr/bin/env python3
"""生成 JBrowse 2 多基因组平台的统一注册表。

设计原则（与 GO/KEGG 富集升级一致：生成与检索分离）
----------------------------------------------------
本脚本只负责**扫描磁盘、生成注册表**；运行期由 ``server/jbrowse`` 只读
``registry.json`` 动态拼装 JBrowse config，不再扫描目录或写文件。

注册表内容
----------
* ``genomes``：每个基因组的 Assembly（fasta/fai/gzi 的公开 URL）与可用的
  注释 Track（GFF / GO BP/CC/MF / KEGG），以及其染色体列表（读 ``.fai``）。
* ``comparisons``：可用的比较数据
    - ``mcscan``：jcvi ``anchors.simple`` + 两侧 ``bed``（以实时
      ``backend/data/synteny`` 为准）；
    - ``paf``：Minimap2 ``*.paf.gz``（普通 gzip，PAFAdapter 原生支持）；
    - ``chain``：nf-LO ``liftover.chain``（供坐标转换，不作 Track）。
* ``bam``：有 ``.bai`` 的 BAM（关联参考 Assembly）。

不复制、不移动任何原始文件；仅为 BAM 在 ``static/jbrowse/data/<g>/`` 下建立
软链，使既有 ``/jbrowse/large/`` 端点可以直出（支持 HTTP Range）。

用法::

    python scripts/build_jbrowse_registry.py            # 生成
    python scripts/build_jbrowse_registry.py --dry-run  # 只统计
    python scripts/build_jbrowse_registry.py --no-bam-links
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JBROWSE_DATA = os.path.join(BASE_DIR, 'static', 'jbrowse', 'data')
SYNTENY_LIVE = os.path.join(BASE_DIR, 'data', 'synteny')
CHAIN_ROOT = os.path.join(BASE_DIR, 'data', 'Conversion', 'chain')
BAM_ROOT = os.path.join(BASE_DIR, 'data', 'RNA-seq', 'Bam')
OUT_PATH = os.path.join(BASE_DIR, 'data', 'jbrowse', 'registry.json')

URL_PREFIX = '/jbrowse/large'

ANNOTATION_TRACKS = [
    ('GFF', 'GFF', '{g}.gff.gz', 'Genes'),
    ('GO_BP', 'GO: Biological Process', '{g}_biological_process.sorted.gff.gz',
     'GO: Biological Process'),
    ('GO_CC', 'GO: Cellular Component', '{g}_cellular_component.sorted.gff.gz',
     'GO: Cellular Component'),
    ('GO_MF', 'GO: Molecular Function', '{g}_molecular_function.sorted.gff.gz',
     'GO: Molecular Function'),
    ('KEGG', 'KEGG', '{g}KO.sorted.gff.gz', 'KEGG Annotation'),
    # InterProScan track 由 build_interproscan_tracks.py 生成，命名固定
    ('INTERPRO', 'InterProScan', '{g}_interproscan.sorted.gff.gz',
     'InterProScan'),
]


def log(msg):
    print(msg, flush=True)


def safe(name):
    """jcvi ``safe()``：文件名中的点替换为下划线。"""
    return name.replace('.', '_')


# 只保留 fai 前若干条（通常是主染色体）供默认定位；JBrowse 自身仍会读完整 fai。
MAX_PRIMARY_REFS = 40


def read_refs(fai_path):
    """返回 (primary_refs, ref_count)。

    fai 里除主染色体外常有数万 scaffold，全部塞进注册表会让文件膨胀到数百 MB，
    这里只保留前 ``MAX_PRIMARY_REFS`` 条（fai 通常按染色体在前排序）。
    """
    refs = []
    count = 0
    try:
        with open(fai_path, encoding='utf-8') as fh:
            for line in fh:
                parts = line.rstrip('\n').split('\t')
                if len(parts) < 2:
                    continue
                count += 1
                if len(refs) >= MAX_PRIMARY_REFS:
                    continue
                try:
                    refs.append({'name': parts[0], 'length': int(parts[1])})
                except ValueError:
                    pass
    except OSError:
        return [], 0
    return refs, count


def url_for(genome, filename):
    return f'{URL_PREFIX}/{genome}/{filename}'


def scan_genomes():
    genomes = {}
    for name in sorted(os.listdir(JBROWSE_DATA)):
        gdir = os.path.join(JBROWSE_DATA, name)
        if not os.path.isdir(gdir):
            continue
        fasta = f'{name}.genome.fa.gz'
        fai = fasta + '.fai'
        gzi = fasta + '.gzi'
        # 只有真正有 FASTA 的目录才注册为 Assembly
        if not os.path.exists(os.path.join(gdir, fasta)):
            continue
        if not os.path.exists(os.path.join(gdir, fai)):
            continue

        tracks = []
        for kind, label, pattern, display in ANNOTATION_TRACKS:
            filename = pattern.format(g=name)
            if os.path.exists(os.path.join(gdir, filename)):
                tracks.append({
                    'id': f'{kind}::{name}',
                    'kind': kind,
                    'label': display,
                    'filename': filename,
                    'gffUrl': url_for(name, filename),
                    'tbiUrl': url_for(name, filename + '.tbi'),
                })

        refs, ref_count = read_refs(os.path.join(gdir, fai))
        genomes[name] = {
            'name': name,
            'legacy': not name.startswith('G.'),
            'fastaUrl': url_for(name, fasta),
            'faiUrl': url_for(name, fai),
            'gziUrl': url_for(name, gzi),
            'refs': refs,
            'refCount': ref_count,
            'tracks': tracks,
        }
    return genomes


def scan_paf(genomes):
    comparisons = []
    for name in sorted(os.listdir(JBROWSE_DATA)):
        gdir = os.path.join(JBROWSE_DATA, name)
        if not os.path.isdir(gdir):
            continue
        for fn in sorted(os.listdir(gdir)):
            if not fn.endswith('.paf.gz'):
                continue
            stem = fn[:-len('.paf.gz')]  # <src>_vs_<tgt>
            if '_vs_' not in stem:
                continue
            source, target = stem.split('_vs_', 1)
            if source != name or source not in genomes or target not in genomes:
                continue
            comparisons.append({
                'type': 'paf',
                'source': source,
                'target': target,
                'pafUrl': url_for(name, fn),
            })
    return comparisons


def scan_mcscan(genomes):
    comparisons = []
    if not os.path.isdir(SYNTENY_LIVE):
        return comparisons
    for pair in sorted(os.listdir(SYNTENY_LIVE)):
        if '_to_' not in pair:
            continue
        source, target = pair.split('_to_', 1)
        if source not in genomes or target not in genomes:
            continue
        work = os.path.join(SYNTENY_LIVE, pair, 'work')
        if not os.path.isdir(work):
            continue
        try:
            names = set(os.listdir(work))
        except OSError:
            continue
        simple = f'{safe(source)}.{safe(target)}.anchors.simple'
        anchors = f'{safe(source)}.{safe(target)}.anchors'
        bed1 = f'{safe(source)}.bed'
        bed2 = f'{safe(target)}.bed'
        if simple not in names or bed1 not in names or bed2 not in names:
            continue
        comparisons.append({
            'type': 'mcscan',
            'source': source,
            'target': target,
            'anchorsSimpleUrl': f'/synteny/{pair}/work/{simple}',
            'anchorsUrl': (f'/synteny/{pair}/work/{anchors}'
                           if anchors in names else ''),
            'bed1Url': f'/synteny/{pair}/work/{bed1}',
            'bed2Url': f'/synteny/{pair}/work/{bed2}',
        })
    return comparisons


def scan_chain(genomes):
    comparisons = []
    if not os.path.isdir(CHAIN_ROOT):
        return comparisons
    for pair in sorted(os.listdir(CHAIN_ROOT)):
        if '_to_' not in pair:
            continue
        source, target = pair.split('_to_', 1)
        if source not in genomes or target not in genomes:
            continue
        chain = os.path.join(CHAIN_ROOT, pair, 'Whole', 'liftover.chain')
        if not os.path.isfile(chain):
            chain = os.path.join(CHAIN_ROOT, pair, 'liftover.chain')
        if not os.path.isfile(chain):
            continue
        comparisons.append({
            'type': 'chain',
            'source': source,
            'target': target,
            'chainPath': chain,
        })
    return comparisons


def scan_bam(genomes, make_links=True):
    out = {}
    if not os.path.isdir(BAM_ROOT):
        return out
    for genome in sorted(os.listdir(BAM_ROOT)):
        gdir = os.path.join(BAM_ROOT, genome)
        if not os.path.isdir(gdir) or genome not in genomes:
            continue
        entries = []
        jb_dir = os.path.join(JBROWSE_DATA, genome)

        def add(bam_path, bai_path, sample):
            if make_links:
                link = os.path.join(jb_dir, os.path.basename(bam_path))
                if not os.path.lexists(link):
                    os.symlink(os.path.abspath(bam_path), link)
                link_bai = link + '.bai'
                if not os.path.lexists(link_bai):
                    os.symlink(os.path.abspath(bai_path), link_bai)
            entries.append({
                'sample': sample,
                'bamUrl': url_for(genome, os.path.basename(bam_path)),
                'baiUrl': url_for(genome, os.path.basename(bam_path) + '.bai'),
                'trackId': f'BAM::{genome}::{sample}',
            })

        for fn in sorted(os.listdir(gdir)):
            if not fn.endswith('.bam') or 'sortedByCoord' not in fn:
                continue
            if fn.endswith('.bai'):
                continue
            bam = os.path.join(gdir, fn)
            bai = bam + '.bai'
            if not os.path.isfile(bai):
                continue
            sample = fn.split('Aligned')[0]
            add(bam, bai, sample)

        # bam2 子目录
        sub = os.path.join(gdir, 'bam2')
        if os.path.isdir(sub):
            for fn in sorted(os.listdir(sub)):
                if not fn.endswith('.bam') or 'sortedByCoord' not in fn:
                    continue
                bam = os.path.join(sub, fn)
                bai = bam + '.bai'
                if not os.path.isfile(bai):
                    bai = os.path.join(gdir, fn + '.bai')
                if not os.path.isfile(bai):
                    continue
                sample = fn.split('Aligned')[0] + '_bam2'
                add(bam, bai, sample)

        if entries:
            # 只收录「索引基本齐全」的基因组：部分索引（如 TM-1 仅 3/52）
            # 会造成轨道时有时无，先不注册，待补齐后再纳入。
            all_bams = [
                fn for fn in os.listdir(gdir)
                if fn.endswith('.bam') and 'sortedByCoord' in fn
            ]
            if len(entries) * 2 >= len(all_bams):
                out[genome] = entries
    return out


def main():
    ap = argparse.ArgumentParser(description='生成 JBrowse 多基因组注册表')
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--no-bam-links', action='store_true',
                    help='不为 BAM 建立 static/jbrowse/data 软链')
    args = ap.parse_args()

    genomes = scan_genomes()
    comparisons = scan_mcscan(genomes) + scan_paf(genomes) + scan_chain(genomes)
    bam = scan_bam(genomes, make_links=not args.no_bam_links)

    registry = {
        'version': 1,
        'generatedAt': datetime.now(timezone.utc).isoformat(),
        'genomes': genomes,
        'comparisons': comparisons,
        'bam': bam,
    }

    by_type = {}
    for c in comparisons:
        by_type[c['type']] = by_type.get(c['type'], 0) + 1
    log(f'基因组 Assembly：{len(genomes)} 个')
    log(f'注释 Track 总数：{sum(len(g["tracks"]) for g in genomes.values())}')
    log(f'比较数据：{by_type}')
    log(f'BAM 基因组：{len(bam)} 个，共 {sum(len(v) for v in bam.values())} 个文件')

    if args.dry_run:
        return 0

    os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)
    with open(OUT_PATH, 'w', encoding='utf-8') as fh:
        json.dump(registry, fh, ensure_ascii=False, indent=1)
    log(f'写出 {OUT_PATH}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
