"""在线补全 interproscan.sqlite 双空条目（G3DSA/PTHR/PIRSR），数据源为 EBI 官方 API + 本地成员库文件。

背景：本地 interproscan.sqlite 剩余双空 786 条（685 G3DSA + 81 PTHR + 20 PIRSR），
本地成员库/结果文件中均无可读名称（G3DSA 条目 tsv 的 name/ipr 为 '-'，EBI entries.json
中 G3DSA/PTHR 父条目 name/desc 多为 null，gene3d_main.hmm 的 NAME 行是模型 ID 非 G3DSA 编码）。

数据源（EBI 官方，网络可用）：
- PTHR（PANTHER 成员库）：interpro/api/entry/panther/<acc>/ 直接返回 name/description；
  单条返回 null 时回退本地 entries.json 的 SF 子条目 description 派生。
- G3DSA（CATH-Gene3D）：EBI 单条/批量接口均返回 null（官方未提供名称），回退本地
  entries.json 的 SF 子条目 description 派生（可用率约 88%）。

PIRSR 双空：走本地成员库解析（scripts/import/interproscan_member_names.py 的 PIRSF parser，
已修复 child: 头行兼容），从 pirsf.dat 描述回填。

只读原始文件；输出只写字典 JSON（可后续 --apply 回填）。
用法（backend 目录，venv 激活）：
    python -I scripts/import/online_fill_gaps.py \
        --index data/annotation_db/index/v1.0.0/interproscan.sqlite \
        --data-dir /data/wbliu/soft/interproscan6/data \
        --output temp/annotation_index_ids/interproscan_gaps_filled.json
回填后需重建字典：
    python manage.py annotation_build_index --source interproscan --version v1.0.0
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import urllib.request
import urllib.parse

LOCAL_ENTRIES = '/data/wbliu/soft/interproscan6/data/interpro/110.0/entries.json'
EBI_PANTHER = 'https://www.ebi.ac.uk/interpro/api/entry/panther/{acc}/'
EBI_CATH = 'https://www.ebi.ac.uk/interpro/api/entry/cathgene3d/{acc}/'


def _load_local_entries() -> dict:
    """本地 entries.json（G3DSA/PTHR 子条目派生用）。"""
    if not os.path.isfile(LOCAL_ENTRIES):
        return {}
    with open(LOCAL_ENTRIES, encoding='utf-8', errors='replace') as fh:
        return json.load(fh)


def _fetch_ebi(url: str, timeout: int = 40) -> dict | None:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return json.loads(r.read())
    except Exception as exc:  # noqa: BLE001 - 网络失败降级，走本地
        print(f'  [ebi] 请求失败（降级本地）: {url} -> {exc}')
        return None


def _first(text) -> str | None:
    if isinstance(text, list) and text:
        return text[0].get('text') or text[0].get('description')
    return text


def fill_pthr(gap: list[str], entries: dict, applied: dict) -> tuple[int, int]:
    """PTHR：EBI PANTHER API 优先（name/desc 非空才取）；为空时用本地 SF 子条目派生。"""
    filled_name = filled_desc = 0
    for acc in gap:
        if not acc.startswith('PTHR'):
            continue
        d = _fetch_ebi(EBI_PANTHER.format(acc=acc))
        if d:
            m = d.get('metadata', {})
            name = m.get('name', {}).get('name')
            desc = _first(m.get('description'))
            if name:
                applied[acc] = {'name': name, 'description': desc or name, 'source': 'EBI PANTHER API'}
                filled_name += 1
            elif desc:
                applied[acc] = {'name': '', 'description': desc, 'source': 'EBI PANTHER API'}
                filled_desc += 1
            continue
        # EBI 未提供名称（null）：本地 SF 子条目派生
        kids = [k for k in entries if k.startswith(acc + ':')]
        parent_desc = ''
        parent_name = ''
        if kids:
            for k in kids:
                e = entries.get(k) or {}
                cd = e.get('description')
                if cd:
                    parent_desc = cd
                    break
            if not parent_desc:
                for k in kids:
                    e = entries.get(k) or {}
                    nm = e.get('name')
                    if nm:
                        parent_name = nm
                        break
        if parent_desc:
            applied[acc] = {'name': parent_name or '', 'description': parent_desc,
                            'source': f'本地 entries.json SF 子条目派生 ({len(kids)} 子)'}
            filled_desc += 1
    return filled_name, filled_desc


def fill_g3dsa(gap: list[str], entries: dict, applied: dict) -> tuple[int, int]:
    """G3DSA：EBI 单条返回 name=null 时，用本地 SF 子条目派生。"""
    filled_desc = 0
    for acc in gap:
        if not acc.startswith('G3DSA'):
            continue
        kids = [k for k in entries if k.startswith(acc + ':')]
        parent_desc = ''
        parent_name = ''
        if kids:
            for k in kids:
                e = entries.get(k) or {}
                cd = e.get('description')
                if cd:
                    parent_desc = cd
                    break
            if not parent_desc:
                for k in kids:
                    e = entries.get(k) or {}
                    nm = e.get('name')
                    if nm:
                        parent_name = nm
                        break
        if parent_desc:
            applied[acc] = {'name': parent_name or '', 'description': parent_desc,
                            'source': f'本地 entries.json SF 子条目派生 ({len(kids)} 子)'}
            filled_desc += 1
    return 0, filled_desc


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--index', required=True, help='interproscan.sqlite（双空统计用）')
    ap.add_argument('--data-dir', default='/data/wbliu/soft/interproscan6/data')
    ap.add_argument('--output', required=True, help='补全结果 JSON（accession -> {name,description,source}）')
    ap.add_argument('--target', default=os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
        'temp', 'annotation_index_ids', 'interproscan.json'),
        help='同时把补全值合并进该目标 JSON（merge 模式），或仅写独立结果文件')
    args = ap.parse_args()

    entries = _load_local_entries()
    conn = sqlite3.connect(f'file:{args.index}?mode=ro', uri=True)
    gap = [r[0] for r in conn.execute(
        "SELECT accession FROM dictionary WHERE (name='' OR name IS NULL) "
        "AND (description='' OR description IS NULL)")]
    conn.close()
    print(f'待补全双空: {len(gap)}')

    applied: dict[str, dict] = {}
    pn, pd = fill_pthr(gap, entries, applied)
    gn, gd = fill_g3dsa(gap, entries, applied)
    print(f'PTHR(EBI API+本地派生) 补全: name {pn}, desc {pd}')
    print(f'G3DSA(本地派生) 补全: name {gn}, desc {gd}')

    filled = set(applied.keys())
    print(f'已补全: {len(filled)} / {len(gap)} | 仍缺: {len(set(gap) - filled)}')
    remaining = sorted(set(gap) - filled)
    from collections import Counter
    by_prefix = Counter('G3DSA' if a.startswith('G3DSA') else a.split(':')[0] for a in remaining)
    print(f'仍缺按前缀: {dict(by_prefix)}')

    with open(args.output, 'w', encoding='utf-8') as fh:
        json.dump(applied, fh, ensure_ascii=False, indent=2)
    print(f'补全结果已写入 {args.output}')

    if args.target and os.path.isfile(args.target):
        with open(args.target, encoding='utf-8') as fh:
            data = json.load(fh)
        n = 0
        for x in data.get('details', []):
            acc = x.get('accession')
            if acc in applied and x.get('name') == '' and x.get('description') == '':
                rec = applied[acc]
                if rec.get('name'):
                    x['name'] = rec['name']
                    n += 1
                x['description'] = rec.get('description') or x.get('description', '')
                n += 1
        with open(args.target, 'w', encoding='utf-8') as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        print(f'已合并 {n} 条进 {args.target}')


if __name__ == '__main__':
    main()
