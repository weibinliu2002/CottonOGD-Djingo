#!/usr/bin/env python3
"""Create per-database top-three annotations for OrthoFinder OGs.

ID 链路（InterProScan / UniProt 需两步转换；eggNOG 直接用原始蛋白 ID）：
  注释文件内部 ID (如 22_31898)
    --id 映射（列式 id_cov/unique.id_map.tsv 或星形 unique_proteins_map.txt）
      列式：original_id -> unique_id（自簇）；星形：左列=簇代表，右列=簇内成员
    --SequenceIDs.txt--> 原始蛋白 ID (如 Ghicr24_A10G241900.1)
    --Orthogroups.txt--> OG
"""
import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path


def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument('--orthogroups', required=True)
    p.add_argument('--id-map', required=True)
    p.add_argument('--sequence-ids', required=True)
    p.add_argument('--eggnog-dir', required=True)
    p.add_argument('--interpro-dir', required=True)
    p.add_argument('--interpro-files', default=None,
                   help='可选：只处理指定分片（逗号分隔或 glob），用于试运行。')
    p.add_argument('--uniprot-m8', required=True)
    p.add_argument('--uniprot-fasta', required=True)
    p.add_argument('--outdir', required=True)
    return p.parse_args()


def read_orthogroups(path):
    """Orthogroups.txt 无表头；OG code 带尾冒号（如 'OG0001624:'）。

    原始蛋白 ID 跨物种不保证全局唯一（实测存在同一 ID 出现在多个 OG）。
    对重复基因：gene_og 以第一次出现为准，冲突计数返回给 coverage 报告。
    """
    groups = {}
    conflicts = 0
    gene_og = {}
    with open(path, encoding='utf-8', errors='replace') as fh:
        for line in fh:
            fields = line.strip().split()
            if len(fields) < 2:
                continue
            og = fields[0].rstrip(':')
            genes = set(fields[1:])
            groups[og] = genes
            for gene in genes:
                if gene in gene_og:
                    if gene_og[gene] != og:
                        conflicts += 1
                else:
                    gene_og[gene] = og
    return groups, gene_og, conflicts


def read_id_map(path):
    """读取 ID 映射，支持星形与列式两种格式：

    - 星形格式（unique_proteins_map.txt）：每行两列 left, right，left=簇代表内部ID，right=簇内全部成员内部ID。
    - 列式格式（id_cov/unique.id_map.tsv）：每行 record_index, original_id, unique_id, representative_id, sha256，
      其中 original_id=注释内部ID，映射为自簇（成员即自身），经 SequenceIDs 转换基因ID。

    返回 {任意内部ID -> 该ID所在簇的全部内部ID}。
    """
    # 按首行判断格式：列式有 record_index/original_id 表头
    first_line = open(path, encoding='utf-8', errors='replace').readline()
    is_column = 'original_id' in first_line or 'record_index' in first_line
    clusters = {}

    if is_column:
        with open(path, encoding='utf-8', errors='replace') as fh:
            reader = csv.reader(fh, delimiter='\t')
            next(reader)  # 跳过列式表头
            for row in reader:
                if len(row) >= 3 and row[1] and row[2]:
                    # 列式：original_id 映射为自簇（无簇展开，经 SequenceIDs 转换基因ID）
                    clusters.setdefault(row[1], {row[1]})
    else:
        # 星形格式：每行两列 left, right
        with open(path, encoding='utf-8', errors='replace') as fh:
            for line in fh:
                fields = line.rstrip('\n').split('\t')
                if len(fields) >= 2 and fields[0] and fields[1]:
                    cluster = clusters.setdefault(fields[0], {fields[0]})
                    cluster.add(fields[1])
    # 成员也要能反查到簇（例如注释查询 ID 恰是某个非代表成员）
    lookup = {}
    for representative, members in clusters.items():
        for member in members:
            lookup[member] = members
    return lookup


def read_sequence_ids(path):
    """SequenceIDs.txt：'内部ID: 原始蛋白ID'（冒号分隔，允许内部 ID 与基因 ID 间含空格）。
    返回 {内部ID -> 原始蛋白ID}。"""
    mapping = {}
    with open(path, encoding='utf-8', errors='replace') as fh:
        for line in fh:
            line = line.rstrip('\n')
            if ':' not in line:
                continue
            internal, orig = line.split(':', 1)
            mapping[internal.strip()] = orig.strip()
    return mapping


def add_hit(counts, seen, og, gene, function_id, description, evidence_id):
    marker = (og, gene, function_id)
    if not function_id or marker in seen:
        return
    seen.add(marker)
    counts[(og, function_id)][0].add(gene)
    counts[(og, function_id)][1].add(evidence_id or function_id)
    if not counts[(og, function_id)][2]:
        counts[(og, function_id)][2] = description


def resolve_internal(internal_id, id_map, sequence_ids):
    """内部 ID -> 原始蛋白 ID 集合（经簇展开 + SequenceIDs 转换）。"""
    members = id_map.get(internal_id, {internal_id})
    originals = set()
    for member in members:
        original = sequence_ids.get(member)
        if original:
            originals.add(original)
    return originals


def read_eggnog(directory, gene_og, counts, seen):
    """eggNOG 查询 ID 即原始蛋白 ID（如 Goano.008G224100-1），直接入 OG。"""
    records = 0
    matched = 0
    for path in sorted(Path(directory).rglob('*.emapper.annotations')):
        with path.open(encoding='utf-8', errors='replace') as fh:
            for line in fh:
                if not line or line.startswith('#'):
                    continue
                row = line.rstrip('\n').split('\t')
                if len(row) >= 8 and row[7] not in ('', '-'):
                    records += 1
                    if row[0] in gene_og:
                        add_hit(counts, seen, gene_og[row[0]], row[0], 'description:' + row[7], row[7], row[1])
                        matched += 1
    return {'records': records, 'matched': matched}


def interpro_paths(directory, pattern=None):
    if pattern:
        names = [n.strip() for n in pattern.split(',') if n.strip()]
        for name in names:
            path = Path(name)
            if path.is_file():
                yield path
            else:
                for path in Path(directory).glob(name):
                    yield path
    else:
        for path in sorted(Path(directory).glob('*interproscan_annotation.txt')):
            yield path


def read_interpro(directory, gene_og, id_map, sequence_ids, counts_by_db, seen_by_db, pattern=None):
    """InterProScan 查询 ID 为内部 ID，需两步转换。按第4列子库分别统计。"""
    records = 0
    matched = 0
    queries_unmatched = set()
    for path in interpro_paths(directory, pattern):
        with path.open(encoding='utf-8', errors='replace') as fh:
            for line in fh:
                row = line.rstrip('\n').split('\t')
                if len(row) < 13:
                    continue
                records += 1
                genes = resolve_internal(row[0], id_map, sequence_ids)
                if not genes:
                    queries_unmatched.add(row[0])
                    continue
                database = row[3] or 'unknown'
                function_id = row[11] if row[11] not in ('', '-') else row[4]
                description = row[12] if row[12] not in ('', '-') else row[5]
                for gene in genes:
                    if gene not in gene_og:
                        continue
                    add_hit(counts_by_db[database], seen_by_db[database], gene_og[gene], gene, function_id, description, row[4])
                    matched += 1
    return {'records': records, 'matched': matched, 'unmatched_queries': len(queries_unmatched)}


def read_fasta_descriptions(path):
    """sprot FASTA header：'sp|ACC|ENTRY_NAME description ...'，取 ACC 与描述。"""
    descriptions = {}
    with open(path, encoding='utf-8', errors='replace') as fh:
        for line in fh:
            if line.startswith('>'):
                header = line[1:].strip()
                first = header.split(None, 1)
                accession = first[0]
                if '|' in accession:
                    accession = accession.split('|')[1]
                descriptions[accession] = first[1] if len(first) > 1 else accession
    return descriptions


def read_uniprot(m8, fasta, gene_og, id_map, sequence_ids, counts, seen):
    """UniProt m8 查询 ID 为内部 ID，两步转换；每个查询取最佳命中。"""
    if not Path(m8).is_file():
        return {'queries': 0, 'matched': 0, 'unmatched_queries': 0, 'skipped': 'm8 not found'}
    descriptions = read_fasta_descriptions(fasta)
    best = {}
    with open(m8, encoding='utf-8', errors='replace') as fh:
        for line in fh:
            row = line.rstrip('\n').split('\t')
            if len(row) < 12:
                continue
            try:
                candidate = (float(row[10]), -float(row[11]), row[1])
            except ValueError:
                continue
            if row[0] not in best or candidate < best[row[0]][0]:
                best[row[0]] = (candidate, row[1])
    records = 0
    matched = 0
    queries_unmatched = set()
    for query, (_, accession) in best.items():
        genes = resolve_internal(query, id_map, sequence_ids)
        if not genes:
            queries_unmatched.add(query)
            continue
        for gene in genes:
            if gene not in gene_og:
                continue
            add_hit(counts, seen, gene_og[gene], gene, 'uniprot:' + accession, descriptions.get(accession, accession), accession)
            matched += 1
    return {'queries': len(best), 'matched': matched, 'unmatched_queries': len(queries_unmatched)}


def write_table(database, counts, groups, outdir):
    rows = []
    for (og, function_id), (genes, evidence, description) in counts.items():
        rows.append((og, len(genes), function_id, description, sorted(evidence)))
    rows.sort(key=lambda row: (row[0], -row[1], row[2]))
    path = outdir / f'og_{database}.tsv'
    with path.open('w', encoding='utf-8', newline='') as fh:
        writer = csv.writer(fh, delimiter='\t')
        writer.writerow(['og_code', 'database', 'rank', 'function_id', 'description', 'support_genes', 'og_gene_count', 'support_ratio', 'evidence_ids'])
        ranks = defaultdict(int)
        for og, support, function_id, description, evidence in rows:
            ranks[og] += 1
            if ranks[og] > 3:
                continue
            total = len(groups[og])
            writer.writerow([og, database, ranks[og], function_id, description, support, total, f'{support / total:.6f}' if total else '0', ','.join(evidence)])
    return path


def main():
    options = parse_args()
    outdir = Path(options.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    groups, gene_og, conflicts = read_orthogroups(options.orthogroups)
    id_map = read_id_map(options.id_map)
    sequence_ids = read_sequence_ids(options.sequence_ids)
    coverage = {'orthogroups': len(groups), 'genes': len(gene_og),
                'gene_id_conflicts': conflicts,
                'id_map_ids': len(id_map), 'sequence_ids': len(sequence_ids)}
    counts, seen = defaultdict(lambda: [set(), set(), '']), set()
    coverage['eggnog'] = read_eggnog(options.eggnog_dir, gene_og, counts, seen)
    write_table('eggnog', counts, groups, outdir)
    inter_counts = defaultdict(lambda: defaultdict(lambda: [set(), set(), '']))
    inter_seen = defaultdict(set)
    coverage['interproscan'] = read_interpro(
        options.interpro_dir, gene_og, id_map, sequence_ids,
        inter_counts, inter_seen, options.interpro_files)
    coverage['interproscan_databases'] = sorted(inter_counts)
    for database in sorted(inter_counts):
        write_table('interproscan_' + database, inter_counts[database], groups, outdir)
    counts, seen = defaultdict(lambda: [set(), set(), '']), set()
    coverage['uniprot'] = read_uniprot(
        options.uniprot_m8, options.uniprot_fasta, gene_og,
        id_map, sequence_ids, counts, seen)
    write_table('uniprot', counts, groups, outdir)
    (outdir / 'coverage.json').write_text(json.dumps(coverage, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
