#!/usr/bin/env python3
"""提取 InterProScan 实际命中的 interproscan 注释（interproscan 字典的 ID/描述来源）。

从 InterProScan 实际结果文件（interproscan_annotation.tsv）流式提取，只提取
实际命中的去重 ID，输出 JSON 供 annotation_build_index 构建 interproscan.sqlite：

- database：成员数据库名（Pfam/SMART/PANTHER/CATH-Gene3D...）
- accession：成员库 accession（结果文件已带命名空间，如 PF00319、PTHR19836、
  G3DSA:2.60.40.790，符合“保留 InterProScan accession 命名空间”要求）
- name：成员库描述
- description：InterPro 整合描述（IPR id 对应条目）

列约定（15 列）：
  [3] database   [4] accession  [5] 成员库描述  [11] IPR id  [12] IPR 描述

各成员库内容保留在 accession 命名空间内，metadata 带 interproscan:true 来源标志。
同时输出 IPR 级条目（accession=IPRxxxxxx，name/description=IPR 描述），供三级
体系 L1 从字典解析 InterPro 描述。只读结果文件，不修改原始注释数据。
"""
import argparse
import json


def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument('--tsv', required=True,
                   help='InterProScan 结果文件（15 列，见模块 docstring）')
    p.add_argument('--out', required=True, help='输出 interproscan.json 路径')
    return p.parse_args()


def main():
    args = parse_args()
    details = []
    seen = set()
    ipr_seen = {}
    total = 0
    with open(args.tsv, encoding='utf-8', errors='replace') as fh:
        for line in fh:
            row = line.rstrip('\n').split('\t')
            if len(row) < 13:
                continue
            database = row[3]
            accession = row[4]
            if not database or not accession or accession == '-':
                continue
            ipr_id = row[11]
            ipr_desc = row[12] if row[12] and row[12] != '-' else ''
            name = row[5] if row[5] and row[5] != '-' else ''
            # IPR 级条目：L1 描述来源（同一 IPR 多成员库命中只保留一条）
            if ipr_id and ipr_id.startswith('IPR') and ipr_desc:
                ipr_seen.setdefault(ipr_id, ipr_desc)
            key = (database, accession, ipr_id, ipr_desc)
            if key in seen:
                continue
            seen.add(key)
            details.append({
                'database_name': database,
                'accession': accession,
                'name': name,
                'description': ipr_desc,
                'metadata': {
                    'interproscan': True,  # InterProScan 来源标志（各成员库内容保留单独存放）
                    'database': database,
                    'accession': accession,
                    'ipr_id': ipr_id,
                },
            })
            total += 1

    for ipr_id, ipr_desc in ipr_seen.items():
        details.append({
            'database_name': 'InterPro',
            'accession': ipr_id,
            'name': ipr_desc,
            'description': ipr_desc,
            'metadata': {
                'interproscan': True,
                'database': 'InterPro',
                'accession': ipr_id,
            },
        })
    print(f'[interproscan] IPR 级条目: {len(ipr_seen)}')
    data = {'source': 'interproscan', 'type': 'database:accession',
            'total': len(details), 'details': details}
    with open(args.out, 'w', encoding='utf-8') as fh:
        json.dump(data, fh, ensure_ascii=False)
    print(f'[interproscan] 提取完成: {total} 条去重 interproscan 注释 -> {args.out}')


if __name__ == '__main__':
    main()
