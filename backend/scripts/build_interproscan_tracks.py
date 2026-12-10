#!/usr/bin/env python3
"""把**逐基因组** InterProScan 结果转成 JBrowse 可用的 GFF3 track（幂等）。

数据源（用户确认：均使用逐基因组跑出来的结果）
------------------------------------------------
``WorkFile/results/genome/<genome>/annotation/interproscan/<genome>.tsv``
（InterProScan 15 列 TSV，第 1 列为蛋白 ID，第 12 列为 InterPro accession）。

不重跑 InterProScan，只做格式转换：
  1. 从 ``static/jbrowse/data/<genome>/<genome>.gff.gz`` 建立「转录本/基因 ID →
     染色体坐标」映射（蛋白 ID 形如 ``Ghir_A01G000030X1`` 对应转录本
     ``Ghir_A01G000030.1``）；
  2. 只保留带 InterPro accession（``IPR...``）的行，按 (基因, IPR) 聚合；
  3. 生成每个基因一个 ``protein_match`` 特征的 GFF3（跨整个基因区间），
     属性含 InterPro / Signature / Note（描述）；
  4. 按 ``.fai`` 染色体顺序 + 坐标排序 → bgzip → tabix；
  5. 产物写入 ``data/interproscan_track/<genome>/``，软链到
     ``static/jbrowse/data/<genome>/<genome>_interproscan.sorted.gff.gz``。

用法::

    python scripts/build_interproscan_tracks.py --dry-run
    python scripts/build_interproscan_tracks.py --genome G.hirsutumAD1_TM-1_HAU_v1
    python scripts/build_interproscan_tracks.py            # 全部有结果的物种
    python scripts/build_interproscan_tracks.py --force    # 已存在的也重建
"""
from __future__ import annotations

import argparse
import gzip
import os
import shutil
import subprocess
import sys
from collections import defaultdict

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORKFILE = '/data/web/CottonOGD/OGD/WorkFile/results/genome'
JBROWSE_DATA = os.path.join(BASE_DIR, 'static', 'jbrowse', 'data')
OUT_ROOT = os.path.join(BASE_DIR, 'data', 'interproscan_track')

BGZIP = shutil.which('bgzip') or '/usr/local/bin/bgzip'
TABIX = shutil.which('tabix') or '/usr/local/bin/tabix'


def log(msg):
    print(msg, flush=True)


def open_text(path):
    if path.endswith('.gz'):
        return gzip.open(path, 'rt', encoding='utf-8')
    return open(path, encoding='utf-8')


def read_fai_order(genome):
    fai = os.path.join(JBROWSE_DATA, genome, f'{genome}.genome.fa.gz.fai')
    order = {}
    if os.path.exists(fai):
        with open(fai, encoding='utf-8') as fh:
            for i, line in enumerate(fh):
                parts = line.split('\t')
                if parts:
                    order[parts[0]] = i
    return order


def normalize_id(text):
    """InterProScan 会把 ID 中的 ``.`` 和 ``-`` 统一替换成 ``X``。

    例：``evm.model.Ga07G0951`` -> ``evmXmodelXGa07G0951``；
        ``rna-gnl|WGS:JABEZY|Gogos_00008258-RA`` -> ``rnaXgnl|...|Gogos_00008258XRA``。
    """
    return text.replace('.', 'X').replace('-', 'X')


def read_loci(genome):
    """返回 (gene_loc, tx_loc)，键均为 ``normalize_id`` 后的 ID。

    gene_loc: {norm_gene_id: (chrom, start, end, strand)}
    tx_loc:   {norm_tx_id: (norm_parent_gene_id, (chrom, start, end, strand))}
    """
    gff = os.path.join(JBROWSE_DATA, genome, f'{genome}.gff.gz')
    gene_loc, tx_loc = {}, {}
    if not os.path.exists(gff):
        return gene_loc, tx_loc
    with open_text(gff) as fh:
        for line in fh:
            if not line or line.startswith('#'):
                continue
            cols = line.rstrip('\n').split('\t')
            if len(cols) < 9:
                continue
            feat = cols[2]
            if feat not in ('gene', 'mRNA', 'transcript'):
                continue
            attrs = dict(
                kv.split('=', 1) for kv in cols[8].split(';') if '=' in kv)
            fid = attrs.get('ID', '')
            if not fid:
                continue
            parent = attrs.get('Parent', '').split(',')[0]
            loc = (cols[0], int(cols[3]), int(cols[4]), cols[6])
            if feat == 'gene':
                gene_loc[normalize_id(fid)] = loc
            else:
                tx_loc[normalize_id(fid)] = (normalize_id(parent), loc)
    return gene_loc, tx_loc


def resolve_locus(protein_id, gene_loc, tx_loc):
    """把 InterProScan 蛋白 ID 解析成 (基因 ID, 坐标)；失败返回 None。"""
    key = normalize_id(protein_id)
    hit = tx_loc.get(key)
    if hit is not None:
        parent, loc = hit
        return (parent or key), loc
    loc = gene_loc.get(key)
    if loc is not None:
        return key, loc
    # 兜底：去掉末尾转录本编号后匹配基因
    base = key.rsplit('X', 1)[0]
    loc = gene_loc.get(base)
    if loc is not None:
        return base, loc
    return None


def find_tsv(genome):
    path = os.path.join(WORKFILE, genome, 'annotation', 'interproscan',
                        f'{genome}.tsv')
    return path if os.path.exists(path) else None


def collect(genome):
    """解析 TSV，返回 {(gene, ipr): {...}} 与未映射计数。"""
    tsv = find_tsv(genome)
    gene_loc, tx_loc = read_loci(genome)
    if not gene_loc:
        raise RuntimeError('找不到基因组 GFF，无法映射坐标')

    hits = {}
    unmapped = 0
    total = 0
    with open(tsv, encoding='utf-8') as fh:
        for line in fh:
            cols = line.rstrip('\n').split('\t')
            if len(cols) < 12:
                continue
            ipr = cols[11].strip()
            if not ipr.startswith('IPR'):
                continue
            total += 1
            resolved = resolve_locus(cols[0], gene_loc, tx_loc)
            if resolved is None:
                unmapped += 1
                continue
            gene, loc = resolved
            key = (gene, ipr)
            item = hits.get(key)
            if item is None:
                item = {
                    'loc': loc,
                    'desc': cols[12].strip() if len(cols) > 12 else '',
                    'signatures': set(),
                    'go': set(),
                }
                hits[key] = item
            item['signatures'].add(f'{cols[3]}:{cols[4]}')
            if len(cols) > 13 and cols[13].strip() not in ('', '-'):
                for term in cols[13].split('|'):
                    term = term.strip()
                    if term:
                        item['go'].add(term)

    return hits, total, unmapped


def sanitize(text):
    return str(text).replace(';', '_').replace(',', '_').replace('=', '_')


def write_track(genome, hits, fai_order):
    out_dir = os.path.join(OUT_ROOT, genome)
    os.makedirs(out_dir, exist_ok=True)
    plain = os.path.join(out_dir, f'{genome}_interproscan.sorted.gff')
    gz = plain + '.gz'
    tbi = gz + '.tbi'

    rows = []
    for (gene, ipr), item in hits.items():
        chrom, start, end, strand = item['loc']
        attrs = [
            f'ID={sanitize(gene)}.{ipr}',
            f'Name={sanitize(item["desc"] or ipr)}',
            f'InterPro={ipr}',
            f'Signature={sanitize(",".join(sorted(item["signatures"])))}',
        ]
        if item['desc']:
            attrs.append(f'Note={sanitize(item["desc"])}')
        if item['go']:
            attrs.append(f'Ontology_term={sanitize(",".join(sorted(item["go"])))}')
        rows.append((
            fai_order.get(chrom, 10 ** 9), chrom, start, end,
            '\t'.join([
                chrom, 'InterProScan', 'protein_match',
                str(start), str(end), '.', strand if strand in '+-' else '.',
                '.', ';'.join(attrs),
            ]),
        ))
    rows.sort(key=lambda r: (r[0], r[1], r[2], r[3]))

    with open(plain, 'w', encoding='utf-8') as fh:
        fh.write('##gff-version 3\n')
        for *_, line in rows:
            fh.write(line + '\n')

    subprocess.run([BGZIP, '-f', plain], check=True)
    subprocess.run([TABIX, '-f', '-p', 'gff', gz], check=True)

    link = os.path.join(JBROWSE_DATA, genome,
                        f'{genome}_interproscan.sorted.gff.gz')
    for target, link_path in ((gz, link), (tbi, link + '.tbi')):
        if os.path.lexists(link_path):
            os.remove(link_path)
        os.symlink(os.path.abspath(target), link_path)
    return len(rows), gz


def main():
    ap = argparse.ArgumentParser(description='生成逐基因组 InterProScan JBrowse track')
    ap.add_argument('--genome', help='只处理某个基因组')
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--force', action='store_true', help='已存在的也重建')
    args = ap.parse_args()

    if args.genome:
        genomes = [args.genome]
    else:
        genomes = sorted(
            g for g in os.listdir(WORKFILE)
            if find_tsv(g) and os.path.isdir(os.path.join(JBROWSE_DATA, g))
        )

    built = skipped = 0
    for genome in genomes:
        gz = os.path.join(OUT_ROOT, genome,
                          f'{genome}_interproscan.sorted.gff.gz')
        if os.path.exists(gz) and not args.force:
            log(f'{genome}: 已存在，跳过（--force 重建）')
            skipped += 1
            continue
        try:
            hits, total, unmapped = collect(genome)
        except Exception as exc:  # noqa: BLE001 - 汇总失败原因，继续其它物种
            log(f'{genome}: 跳过（{exc}）')
            skipped += 1
            continue
        log(f'{genome}: IPR 行 {total}，未映射 {unmapped}，聚合特征 {len(hits)}')
        if args.dry_run:
            continue
        n, path = write_track(genome, hits, read_fai_order(genome))
        log(f'  写出 {n} 条 -> {path}')
        built += 1

    log(f'完成：生成 {built} 个，跳过 {skipped} 个')
    return 0


if __name__ == '__main__':
    sys.exit(main())
