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
    """从 eggnog.emapper.annotations 提取全量去重 eggnog 条目（accession=OG id），
    name/description 缺失时从 eggnog.db 的 og.description 补全（emapper 结果中为 '-' 时）。
    新增：从 prots 表统计每个 OG 中出现次数最多的物种层级（如 35493|Streptophyta）
    和最常见的 KEGG KO 编号，放入 metadata['extra'] 供前端展示。"""
    path = '/data/web/CottonOGD/OGD/backend/data/annotation_db/eggnog/eggnog.emapper.annotations'
    # 预加载 eggnog.db 的 {accession: description}（emapper 描述为空时用，仅取非空）
    db_desc = {}
    db_species_counter = defaultdict(Counter)  # og_id -> {species: count}
    db_ko_counter = defaultdict(Counter)      # og_id -> {ko: count}
    if os.path.exists(EGGNOG_DB):
        try:
            conn = sqlite3.connect(f'file:{EGGNOG_DB}?mode=ro', uri=True)
            # 同时从 og 表获取 description，从 prots 表统计物种和 KO
            # 获取 og 表 description
            for row in conn.execute('SELECT og, description FROM og'):
                acc = row[0]
                desc = row[1]
                # key 用去 @ 前缀的代码（与字典 accession 口径一致，字典 accession=OG id 去@）
                code = acc.split('@')[0] if '@' in acc else acc
                if desc and desc.strip() not in ('-', 'None', ''):
                    db_desc[code] = desc.strip()
            # 关键：从 prots 表统计每个 OG 的物种和 KO
            # prots 表字段：ogs (如 '1MUVI@1224,2KUE1@206389,COG3039@1')
            # pname (如 '35493|Streptophyta')
            # kegg_ko (如 'ko:K09391')
            # 注意 prots 表可能很大，只做统计降级处理
            try:
                cursor = conn.execute('SELECT ogs, pname, kegg_ko FROM prots')
                rowcount = 0
                batch_size = 5000
                rows = cursor.fetchmany(batch_size)
                while rows:
                    for ogs, pname, kegg_ko in rows:
                        if not ogs:
                            continue
                        # 解析 ogs：以 @ 分隔多个 OG id（如 '1MUVI@1224,2KUE1@206389,COG3039@1'）
                        # 每个 OG id 后面可能有多个 accession，以逗号分隔
                        og_ids = ogs.split('@')
                        for og_part in og_ids:
                            og_id = og_part.split(',')[0].strip() if ',' in og_part else og_part.strip()
                            if not og_id:
                                continue
                            code = og_id.split('@')[0] if '@' in og_id else og_id
                            # 统计物种：pname 格式如 '35493|Streptophyta' 或多个以逗号分隔
                            if pname:
                                for sp in pname.split(','):
                                    sp = sp.strip()
                                    if '|' in sp:
                                        sp_name = sp.split('|')[1].strip() if '|' in sp else sp.strip()
                                        if sp_name and sp_name not in ('Viridiplantae', 'Eukaryota', 'Streptophyta'):
                                            db_species_counter[code][sp_name] += 1
                                    else:
                                        # 纯名称情况
                                        if sp and sp not in ('Viridiplantae', 'Eukaryota', 'Streptophyta'):
                                            db_species_counter[code][sp] += 1
                            # 统计 KO
                            if kegg_ko:
                                m = re.search(r'ko:([A-Z0-9]+)', kegg_ko)
                                if m:
                                    ko = m.group(1)
                                    db_ko_counter[code][ko] += 1
                    rowcount += len(rows)
                    if rowcount % 100000 == 0:
                        print(f'  eggnog: prots 统计进度 {rowcount}')
                    rows = cursor.fetchmany(batch_size)
            except Exception as e2:
                print(f'  eggnog: prots 统计降级（{type(e2).__name__}: {e2})，仅使用 og 表描述')
            finally:
                conn.close()
        except Exception as exc:  # noqa: BLE001 - 补全失败降级，不阻断主提取
            print(f'  eggnog: eggnog.db 加载失败（补全降级），{exc}')
            conn.close() if 'conn' in dir() else None
    else:
        print(f'  eggnog: eggnog.db 不存在，跳过 prots 统计')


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
