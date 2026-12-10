"""全量提取三类注释（uniprot/interproscan/eggnog）实际使用的去重条目，输出到
temp/annotation_index_ids/{source}.json，供 annotation_build_index 构建 SQLite 字典。

输入（均在 backend/data/annotation_db 下，原始数据）：
- uniprot: Function2/uniprot/best_hits.m8（internal_id -> accession）+ unique_proteins_map.txt
  + /public2/wbliu/data/pfam_data/uniprot/uniprot_sprot.fasta（sprot tab 格式：
  'sp<TAB>ACC<TAB>NAME+description'，用于补全 name/description；快照字典全为空是
  构建期字段丢失，此处按快照 accession 回填）
- interproscan: intrtproscan/inspr6.tsv（成员库命名空间 accession，保留命名空间，
  元数据带 interproscan:true 来源标志；各成员库内容保留在 accession 命名空间内。
  tsv 的 name（col5）部分成员库为空，IPR 描述（col12）有值，name 缺失时用 IPR 描述回填）
- eggnog: eggnog/eggnog.emapper.annotations（query=内部ID，accession=OG id）+
  /public2/wbliu/data/pfam_data/eggnog/eggnog.db（og.description 字段用于补全
  emapper 结果中为 '-' 的 name/description）

只读原始数据，不修改；去重规则与构建层 dictionary schema 一致：
{dictionary(id, accession, name, description, category, metadata)}。
"""
from __future__ import annotations
import json
import os
import re
import sqlite3
from collections import Counter, defaultdict

TEMPLATE = '\\n'

FPARSA_UNIPROT = '/public2/wbliu/data/pfam_data/uniprot/uniprot_sprot.fasta'
EGGNOG_DB = '/public2/wbliu/data/pfam_data/eggnog/eggnog.db'


def _write_json(path: str, data: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)


def _load_uniprot_fasta_descs() -> dict:
    """从 sprot FASTA 建 {accession: name+description} 映射。

    sprot header 格式（空格分隔，`|` 分隔三段）：`sp|ACC|ENTRYNAME + description...`，
    ACC 取第 2 段，描述取第 3 段。
    """
    descs = {}
    with open(FPARSA_UNIPROT, encoding='utf-8', errors='replace') as fh:
        for line in fh:
            if line.startswith('>'):
                parts = re.split(r'\s*\|\s*', line[1:].strip())
                if len(parts) < 3:
                    continue
                acc = parts[1]
                desc = parts[2]
                descs[acc] = desc
    return descs


def extract_uniprot(path=None):
    """提取去重 UniProt accession（保留列1=accession），name/description 优先
    从 sprot FASTA 回填。

    默认读旧全局 best_hits.m8（Function/）；传 WorkFile Final_Annotation.tsv
    路径时用其 Protein_Name/Full_Header 列补描述。
    """
    if path is None:
        path = '/data/wbliu/data/CottonOGD/Function/uniprot/best_hits.m8'
    unique_map = '/data/wbliu/data/CottonOGD/Function/data/unique_proteins_map.txt'
    fasta_descs = _load_uniprot_fasta_descs()
    details, seen = [], set()

    # Final_Annotation.tsv：accession -> (Protein_Name, Full_Header)
    tsv_desc: dict = {}
    if str(path).endswith('Final_Annotation.tsv'):
        with open(path, encoding='utf-8', errors='replace') as f:
            for line in f:
                parts = line.rstrip('\n').split('\t')
                if parts and parts[0].strip() == 'Query_ID':
                    continue
                if len(parts) >= 8 and parts[1].strip():
                    tsv_desc[parts[1].strip()] = (
                        parts[4].strip(), parts[7].strip())

    with open(path, encoding='utf-8', errors='replace') as f:
        for line in f:
            line = line.rstrip('\n')
            if not line:
                continue
            parts = line.split('\t')
            if len(parts) < 2:
                continue
            acc = parts[1].strip()
            if not acc or acc in seen:
                continue
            seen.add(acc)
            desc = fasta_descs.get(acc, '')
            if not desc and acc in tsv_desc:
                name, header = tsv_desc[acc]
                desc = name or header or ''
            details.append({
                'accession': acc,
                'name': desc,
                'description': desc,
                'category': 'uniprot',
                'metadata': {'source': 'best_hits'},
            })
    report = {'source': 'uniprot', 'type': 'accession',
              'total': len(details), 'details': details}
    print(f'  uniprot: {len(details)} 条去重 accession（已回填 name/description）')
    return report


def extract_interproscan(path=None):
    """从 InterProScan TSV 提取全量去重条目（保留成员库命名空间 accession）。

    默认读旧全局 inspr6.tsv；也接受 WorkFile 逐基因组产物
    （<species>/annotation/interproscan/interproscan.tsv 或 debug 的
    result.tsv，列布局相同；interproscan.tsv 首行是真实表头，已跳过）。

    同时输出 IPR 级条目（accession=IPRxxxxxx），供三级体系 L1 从字典解析描述。

    去重规则：按 accession 唯一（同一签名可能整合到多个 IPR，字典按 accession
    唯一查询，保留首次出现的 name/description）。
    """
    if path is None:
        path = '/data/web/CottonOGD/OGD/backend/data/annotation_db/intrtproscan/inspr6.tsv'
    details, seen = [], set()
    ipr_seen = {}
    total = 0
    with open(path, encoding='utf-8', errors='replace') as f:
        for line in f:
            line = line.rstrip('\n')
            if not line:
                continue
            row = line.split('\t')
            if row and row[0].strip() in ('protein_id', 'protein accession'):
                continue  # WorkFile interproscan.tsv 表头
            if len(row) < 13:
                continue
            database = row[3].strip()
            accession = row[4].strip()
            if not database or not accession or accession == '-':
                continue
            ipr_id = row[11].strip()
            ipr_desc = row[12].strip() if len(row) > 12 and row[12] and row[12] != '-' else ''
            name = row[5].strip() if len(row) > 5 and row[5] and row[5] != '-' else ''
            # name 缺失（部分成员库 tsv 的 name 列为空）时用 IPR 描述回填 name；
            # IPR 描述缺失（成员库条目未整合到 InterPro，ipr_id/描述为 '-'）时，
            # description 回退用 name（避免 name 有值而 description 空）
            if not name:
                name = ipr_desc
            if not ipr_desc:
                ipr_desc = name
            if ipr_id.startswith('IPR') and ipr_desc:
                ipr_seen.setdefault(ipr_id, ipr_desc)
            if accession in seen:
                continue
            seen.add(accession)
            details.append({
                'accession': accession,
                'name': name,
                'description': ipr_desc,
                'category': 'interproscan',
                'metadata': {
                    'interproscan': True,  # InterProScan 来源标志（各成员库内容保留单独存放）
                    'database': database,
                    'accession': accession,
                    'ipr_id': ipr_id,
                },
            })
            total += 1

    for ipr_id, ipr_desc in ipr_seen.items():
        if ipr_id in seen:
            continue
        seen.add(ipr_id)
        details.append({
            'accession': ipr_id,
            'name': ipr_desc,
            'description': ipr_desc,
            'category': 'interproscan',
            'metadata': {
                'interproscan': True,
                'database': 'InterPro',
                'accession': ipr_id,
            },
        })
    report = {'source': 'interproscan', 'type': 'database:accession',
              'total': len(details), 'details': details}
    print(f'  interproscan: {len(details)} 条去重条目'
          f'（签名 {total} + IPR {len(ipr_seen)}）', flush=True)
    return report


def extract_eggnog(path=None):
    """从 emapper.annotations 提取「按 OG 去重」的字典条目。

    默认读旧全局 eggnog.emapper.annotations；传 --workfile-species 时改读
    WorkFile debug 目录下该物种的产物（query 列内容不同，但列布局一致）。

    accession = 去 `@tax` 后缀的 OG id（eggNOG_OGs 中逗号分隔的每个 OG）；
    同一 OG 仅保留一条。emapper 的 Description / COG_category / Preferred_name /
    max_annot_lvl 按 query 给出，不同 query 可能不一致，这里取非空众数作为代表。
    seed_ortholog / eggNOG_OGs 属 per-query 信息，不入字典（由 v2.extra 存储）。
    """
    if path is None:
        path = ('/data/web/CottonOGD/OGD/backend/data/annotation_db/eggnog/'
                'eggnog.emapper.annotations')

    def _clean(value):
        text = (value or '').strip()
        return '' if text in ('', '-', 'nan', 'NaN') else text

    fields = ('description', 'COG_category', 'Preferred_name', 'max_annot_lvl')
    # og_id -> {字段: Counter(值 -> 出现次数)}
    agg = {}
    with open(path, encoding='utf-8', errors='replace') as f:
        for line in f:
            if not line or line.startswith('#'):
                continue  # 文件头注释 + #query 表头
            row = line.rstrip('\n').split('\t')
            if len(row) < 9 or row[0].strip().lstrip('#') == 'query':
                continue  # #query 表头 + WorkFile eggnog.tsv 真实表头
            og_raw = _clean(row[4])
            if not og_raw:
                continue
            values = {
                'max_annot_lvl': _clean(row[5]),
                'COG_category': _clean(row[6]),
                'description': _clean(row[7]),
                'Preferred_name': _clean(row[8]),
            }
            for og_full in og_raw.split(','):
                og_id = og_full.strip().split('@')[0].strip()
                if not og_id:
                    continue
                slot = agg.get(og_id)
                if slot is None:
                    slot = agg[og_id] = {k: Counter() for k in fields}
                for k in fields:
                    if values[k]:
                        slot[k][values[k]] += 1

    details = []
    for og_id, slot in agg.items():
        def top(k):
            counter = slot[k]
            return counter.most_common(1)[0][0] if counter else ''

        description = top('description')
        preferred = top('Preferred_name')
        metadata = {
            k: top(k) for k in ('max_annot_lvl', 'COG_category', 'Preferred_name')
        }
        metadata = {k: v for k, v in metadata.items() if v}
        details.append({
            'accession': og_id,
            'name': preferred or description,
            'description': description,
            'category': 'eggnog',
            'metadata': metadata,
        })
    print(f'  eggnog: {len(details)} 条去重 OG 条目（按 OG id 合并）')
    return {'source': 'eggnog', 'type': 'og_id',
            'total': len(details), 'details': details}

EXTRACTORS = {
    'uniprot': extract_uniprot,
    'interproscan': extract_interproscan,
    'eggnog': extract_eggnog,
}

# WorkFile 新流程（单基因组）的产物目录：debug/<source>/<species>/
WORKFILE_DEBUG_DIR = '/data/web/CottonOGD/OGD/WorkFile/debug'
# 逐基因组产物根目录：<root>/<species>/annotation/<source>/...
WORKFILE_RESULTS_DIR = '/data/web/CottonOGD/OGD/WorkFile/results/genome'
WORKFILE_SOURCE_FILES = {
    'eggnog': ('eggnog.tsv', '{species}.emapper.annotations'),
    'uniprot': ('Final_Annotation.tsv', 'best_hits.m8'),
    'interproscan': ('interproscan.tsv', '{species}.tsv'),
}


def find_workfile_results_file(source: str, species: str) -> str | None:
    """在逐基因组结果目录下定位某物种某来源的结果文件（按优先级）。"""
    base = os.path.join(WORKFILE_RESULTS_DIR, species, 'annotation', source)
    if not os.path.isdir(base):
        return None
    for name in WORKFILE_SOURCE_FILES.get(source, ()):
        path = os.path.join(base, name.format(species=species))
        if os.path.isfile(path) and os.path.getsize(path):
            return path
    return None


def extract_workfile_all(ids_dir: str) -> dict:
    """合并提取全部物种的逐基因组产物（三个来源）。

    逐物种抽取去重条目后合并（按 accession 去重），输出与单来源提取相同的
    temp/annotation_index_ids/{source}.json，随后用 annotation_build_index
    重建 SQLite 字典。
    """
    results = {}
    for source in ('uniprot', 'interproscan', 'eggnog'):
        species_list = []
        root = WORKFILE_RESULTS_DIR
        if os.path.isdir(root):
            for name in sorted(os.listdir(root)):
                if find_workfile_results_file(source, name):
                    species_list.append(name)
        print(f'[extract] {source}: {len(species_list)} 个物种有逐基因组产物',
              flush=True)
        details, seen = [], set()
        for i, species in enumerate(species_list, 1):
            path = find_workfile_results_file(source, species)
            if i % 25 == 0 or i == len(species_list):
                print(f'  {source} {i}/{len(species_list)}: {species}',
                      flush=True)
            if source == 'uniprot':
                report = extract_uniprot(path)
                for item in report['details']:
                    if item['accession'] not in seen:
                        seen.add(item['accession'])
                        details.append(item)
            else:
                # 复用单文件提取器，再按 accession 合并
                partial = EXTRACTORS[source](path)
                for item in partial['details']:
                    if item['accession'] not in seen:
                        seen.add(item['accession'])
                        details.append(item)
        report = {'source': source, 'type': 'workfile-all',
                  'total': len(details), 'details': details}
        ids_file = os.path.join(ids_dir, f'{source}.json')
        _write_json(ids_file, report)
        results[source] = report
        print(f'[extract] {source} -> {ids_file}（{len(details)} 条）', flush=True)
    return results


def _find_workfile_file(source: str, species: str) -> str | None:
    """在 WorkFile debug 目录下定位某物种某来源的结果文件。

    eggnog:   <debug>/eggnog/<species>/[output/]<...>.emapper.annotations
    interproscan: <debug>/interproscan/<species>/result.tsv（也接受 *.inspr.tsv）
    """
    base = os.path.join(WORKFILE_DEBUG_DIR, source, species)
    if not os.path.isdir(base):
        return None
    candidates = []
    for root, _dirs, files in os.walk(base):
        for fn in files:
            if source == 'eggnog':
                if fn.endswith('.emapper.annotations'):
                    candidates.append(os.path.join(root, fn))
            else:
                if fn == 'result.tsv' or fn.endswith(('.inspr.tsv', '.inspr4.tsv')):
                    candidates.append(os.path.join(root, fn))
    return sorted(candidates)[0] if candidates else None


def main():
    import argparse
    ap = argparse.ArgumentParser(
        description='提取注释字典条目（默认全量；--source 可只重建单一来源）')
    ap.add_argument('--source', default='all',
                    choices=['all', 'uniprot', 'interproscan', 'eggnog'],
                    help='只提取指定来源（all=全部）')
    ap.add_argument('--ids-dir',
                    default='/data/web/CottonOGD/OGD/backend/temp/annotation_index_ids',
                    help='输出目录')
    ap.add_argument('--workfile-species', default=None,
                    help='改从 WorkFile debug 目录读取该物种的产物'
                         '（如 G.arboreumA2_Shixiya1_HAU_v2_1000）；'
                         '只影响 interproscan/eggnog 两个来源')
    ap.add_argument('--workfile-all', action='store_true',
                    help='合并提取全部物种的逐基因组产物（results/genome/*/'
                         'annotation/），三个来源都走 WorkFile 数据')
    args = ap.parse_args()

    ids_dir = args.ids_dir
    os.makedirs(ids_dir, exist_ok=True)

    if args.workfile_all:
        extract_workfile_all(ids_dir)
        return

    sources = ['uniprot', 'interproscan', 'eggnog'] if args.source == 'all' \
        else [args.source]
    results = {}
    for source in sources:
        if args.workfile_species and source in ('interproscan', 'eggnog'):
            path = _find_workfile_file(source, args.workfile_species)
            if not path:
                print(f'[extract] {source}: 未找到 {args.workfile_species} 的 '
                      f'WorkFile 产物（{WORKFILE_DEBUG_DIR}/{source}/），跳过')
                continue
            print(f'[extract] {source}: 使用 WorkFile 产物 {path}')
            report = EXTRACTORS[source](path)
        else:
            report = EXTRACTORS[source]()
        ids_file = os.path.join(ids_dir, f'{source}.json')
        _write_json(ids_file, report)
        results[source] = report
        print(f'[extract] {source} -> {ids_file}', flush=True)
    summary = {k: v.get('total', v.get('error', '')) for k, v in results.items()}
    print(f'[extract] 完成: {summary}')


if __name__ == '__main__':
    main()
