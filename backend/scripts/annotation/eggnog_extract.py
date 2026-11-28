#!/usr/bin/env python3
"""提取 eggNOG 实际命中注释（domain 之外的 eggNOG 字典 ID/描述来源）。

源文件：eggNOG emapper 结果（{{SECRET_xxx}}.emapper.annotations），列约定：
  [1] query（查询基因）  [2] seed_ortholog（原始蛋白 ID）
  [3] evalue            [4] score
  [5] eggNOG_OGs（含 @ 后缀，如 28H5E@1）
  [6] max_annot_lvl    [7] COG_category
  [8] Description
  [9..21] 其余注释字段（GOs/EC/KEGG 等，不写入字典，避免重复）

提取原则（任务）：只提取实际命中的去重 ID；区分 query/seed_ortholog/eggNOG_OGs；
以 eggNOG OG 为 accession（与现有 annotation_detail eggnog annotation_id 口径一致），
Description 取结果文件描述，metadata 保留 query/seed_ortholog/evalue/score 等证据。
不修改原始注释数据，只读结果文件。
"""
import argparse
import json


def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument('--annotations', required=True,
                   help='emapper.annotations 结果文件路径')
    p.add_argument('--out', required=True, help='输出 eggNOG.json 路径')
    return p.parse_args()


def main():
    args = parse_args()
    # header 前 5 行为注释头（## emapper 等），数据从第 6 行开始
    details = []
    seen = set()
    total = 0
    with open(args.annotations, encoding='utf-8', errors='replace') as fh:
        header = fh.readline()
        for line in fh:
            line = line.rstrip('\n')
            if not line or line.startswith('##'):
                continue
            row = line.split('\t')
            if len(row) < 8:
                continue
            if row[0].lstrip() in ('#query', 'query'):
                continue
            query = row[0]
            seed_ortholog = row[1]
            evalue = row[2] if row[2] and row[2] != '-' else ''
            score = row[3] if row[3] and row[3] != '-' else ''
            og = row[4]
            og_id = og.split('@')[0] if og and '@' in og else (og or '')
            description = row[7] if len(row) > 7 and row[7] and row[7] != '-' else ''
            if not og_id:
                continue
            # 去重键：og_id + query（同 OG 不同基因保留不同条目，描述取该行首描述）
            key = (og_id, query)
            if key in seen:
                continue
            seen.add(key)
            details.append({
                'accession': og_id,
                'name': description,
                'description': description,
                'category': 'eggnog',
                'metadata': {
                    'query': query,
                    'seed_ortholog': seed_ortholog,
                    'eggNOG_OGs': og,
                    'evalue': evalue,
                    'score': score,
                },
            })
            total += 1
    data = {'source': 'eggnog', 'type': 'og_id',
            'total': len(details), 'details': details}
    with open(args.out, 'w', encoding='utf-8') as fh:
        json.dump(data, fh, ensure_ascii=False)
    print(f'[eggNOG] 提取完成: {total} 条去重注释 -> {args.out}')


if __name__ == '__main__':
    main()
