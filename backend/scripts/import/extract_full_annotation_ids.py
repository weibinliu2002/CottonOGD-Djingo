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


def extract_uniprot():
    """从 best_hits.m8 提取全量去重 UniProt accession（保留 best_hits 列1=accession），
    并从 sprot FASTA 回填 name/description（快照字典构建期字段丢失，此处补全）。"""
    best_hits = '/data/wbliu/data/CottonOGD/Function/uniprot/best_hits.m8'
    unique_map = '/data/wbliu/data/CottonOGD/Function/data/unique_proteins_map.txt'
    fasta_descs = _load_uniprot_fasta_descs()
    details, seen = [], set()
    with open(best_hits, encoding='utf-8', errors='replace') as f:
        for line in f:
            line = line.rstrip('\n')
            if not line:
                continue
            parts = line.split('\t')
            if len(parts) < 2:
                continue
            acc = parts[1].strip()
            if not acc:
                continue
            if acc in seen:
                continue
            seen.add(acc)
            desc = fasta_descs.get(acc, '')
            details.append({
                'accession': acc,
                'name': desc,
                'description': desc,
                'category': 'uniprot',
                'metadata': {'source': 'best_hits'},
            })
    report = {'source': 'uniprot', 'type': 'accession',
              'total': len(details), 'details': details}
    print(f'  uniprot: {len(details)} 条去重 accession（已从 sprot FASTA 回填 name/description）')
    return report


def extract_interproscan():
    """从 inspr6.tsv 提取全量去重 InterProScan 条目（保留成员库命名空间 accession）。"""
    path = '/data/web/CottonOGD/OGD/backend/data/annotation_db/intrtproscan/inspr6.tsv'
    details, seen = [], set()
    total = 0
    with open(path, encoding='utf-8', errors='replace') as f:
        for line in f:
            line = line.rstrip('\n')
            if not line:
                continue
            row = line.split('\t')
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
            key = (database, accession, ipr_id, ipr_desc)
            if key in seen:
                continue
            seen.add(key)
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
    report = {'source': 'interproscan', 'type': 'database:accession',
              'total': len(details), 'details': details}
    print(f'  interproscan: {len(details)} 条去重条目（tsv 有效行 {total}）')
    return report


def extract_eggnog():
    """从 eggnog.emapper.annotations 提取「按 OG 去重」的字典条目。

    accession = 去 `@tax` 后缀的 OG id（eggNOG_OGs 中逗号分隔的每个 OG）；
    同一 OG 仅保留一条。emapper 的 Description / COG_category / Preferred_name /
    max_annot_lvl 按 query 给出，不同 query 可能不一致，这里取非空众数作为代表。
    seed_ortholog / eggNOG_OGs 属 per-query 信息，不入字典（由 v2.extra 存储）。
    """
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
                continue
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


def main():
    ids_dir = '/data/web/CottonOGD/OGD/backend/temp/annotation_index_ids'
    os.makedirs(ids_dir, exist_ok=True)
    results = {}
    for source, extractor in EXTRACTORS.items():
        report = extractor()
        ids_file = os.path.join(ids_dir, f'{source}.json')
        _write_json(ids_file, report)
        results[source] = report
        print(f'[extract] {source} -> {ids_file}')
    summary = {k: v.get('total', v.get('error', '')) for k, v in results.items()}
    print(f'[extract] 完成: {summary}')


if __name__ == '__main__':
    main()
