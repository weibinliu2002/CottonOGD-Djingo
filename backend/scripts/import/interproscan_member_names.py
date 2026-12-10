"""解析 InterProScan 成员库本地名称 + 可选的运行结果 XML，补全字典中为空的 name/description。

背景：interproscan.sqlite 的部分条目（成员库未整合进 InterPro，结果 tsv 的 ipr_id 与
IPR 描述均为 '-'，name 列也可能为空）无法从结果 tsv 回填。这些名称实际存在于本地成员库文件
与本地运行结果中，本脚本解析它们：

成员库本地文件（/data/wbliu/soft/interproscan6/data/<member>/）：
- CDD      cdd/<v>/data/cddid.tbl          列: PSSM-ID, accession, 短名, 描述, 长度
- SMART    smart/<v>/hmmer3/smart.HMMs      NAME / ACC 行（description 用短名）
- PRINTS   prints/<v>/prints.kdat          gx; acc 块内 gc; 短名、gt; 描述
- PIRSR    pirsr/<v>/sr_uru.json            TR 字段链接 PIRSF（pirsf.dat 描述）或 InterPro
                                           entries.json；无链接时 DC 仅类型、不填
- Gene3D/PANTHER/CATH 本地无可读名称文件（这些 member 的签名 name/desc 常为 null）

运行结果 XML（可选，--xml 指定；旧 UnifyFire output.xml 或 IPS6 的 inspr6.xml）：
  <match source="..."><signature ac="ACC" name="N" desc="D"><entry ac="ENT" desc="D2" name="N2"/></signature>...</match>
可补成员库签名（当该 XML 中存在该 accession 且带名称字段时）。
注意：`unifire` 来源已在三级体系下退役，默认不再自动读取旧的 UnifyFire XML，
需要时用 --xml 显式指定。

只读原始文件，不修改；输出 {accession: {name, description, source}}，可写独立 JSON，
或在 --apply 时把非空值回填进 temp/annotation_index_ids/interproscan.json（只填空字段）。

用法（backend 目录）：
    python -I scripts/import/interproscan_member_names.py                    # 干跑，打印覆盖率
    python -I scripts/import/interproscan_member_names.py --xml <out.xml>    # 加上运行结果解析
    python -I scripts/import/interproscan_member_names.py --apply            # 回填 interproscan.json
回填后需重建字典：
    python manage.py annotation_build_index --source interproscan --version v1.0.0
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sqlite3

DEFAULT_DATA_DIR = '/data/wbliu/soft/interproscan6/data'
DEFAULT_TARGET = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    'temp', 'annotation_index_ids', 'interproscan.json')
DEFAULT_INDEX = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    'data', 'annotation_db', 'index', 'v1.0.0', 'interproscan.sqlite')
# 旧的 UnifyFire output.xml 已随 `unifire` 来源退役而不再默认读取；
# 需要时用 --xml 显式指定（IPS6 的 inspr6.xml 亦可）。
DEFAULT_XML = ''


def _ver_dir(data_dir: str, member: str, preferred: str | None = None) -> str | None:
    """在 member 目录下找版本子目录（优先 preferred，否则取排序最后一个）。"""
    base = os.path.join(data_dir, member)
    if preferred:
        cand = os.path.join(base, preferred)
        if os.path.isdir(cand):
            return cand
    versions = sorted(d for d in glob.glob(os.path.join(base, '*')) if os.path.isdir(d))
    return versions[-1] if versions else None


# ---------------------------------------------------------------------------
# 各成员库本地文件解析器：返回 {accession: {name, description}}
# ---------------------------------------------------------------------------

def parse_cdd(data_dir: str) -> dict:
    """CDD cddid.tbl：列1=PSSM-ID, 列2=accession, 列3=短名, 列4=描述, 列5=长度"""
    out = {}
    path = os.path.join(_ver_dir(data_dir, 'cdd') or '', 'data', 'cddid.tbl')
    if not os.path.isfile(path):
        print(f'  [cdd] 跳过，未找到 {path}')
        return out
    with open(path, encoding='utf-8', errors='replace') as fh:
        for line in fh:
            parts = line.rstrip('\n').split('\t')
            if len(parts) < 4:
                continue
            acc = parts[1].strip()
            if not acc:
                continue
            out[acc] = {'name': parts[2].strip(), 'description': parts[3].strip()}
    return out


def parse_smart(data_dir: str) -> dict:
    """SMART hmmer3/smart.HMMs：NAME（短名）后跟 ACC，无 DESC 行，description 用短名。"""
    out = {}
    base = _ver_dir(data_dir, 'smart')
    if not base:
        print('  [smart] 跳过，未找到版本目录')
        return out
    path = os.path.join(base, 'hmmer3', 'smart.HMMs')
    if not os.path.isfile(path):
        path = os.path.join(base, 'smart.HMMs')
    if not os.path.isfile(path):
        print(f'  [smart] 跳过，未找到 HMM 文件')
        return out
    name = None
    with open(path, encoding='utf-8', errors='replace') as fh:
        for line in fh:
            if line.startswith('NAME'):
                name = line[4:].strip()
            elif line.startswith('ACC'):
                acc = line[3:].strip()
                if acc and name:
                    out[acc] = {'name': name, 'description': name}
                    name = None
    return out


def parse_prints(data_dir: str) -> dict:
    """PRINTS prints.kdat：gx; acc 块内 gc; 短名、gt; 描述。"""
    out = {}
    base = _ver_dir(data_dir, 'prints')
    path = os.path.join(base or '', 'prints.kdat')
    if not os.path.isfile(path):
        print(f'  [prints] 跳过，未找到 {path}')
        return out
    cur = {'acc': '', 'name': '', 'description': ''}

    def flush():
        acc, name, desc = cur.get('acc'), cur.get('name', ''), cur.get('description', '')
        if acc:
            out[acc] = {'name': name, 'description': desc or name}

    with open(path, encoding='utf-8', errors='replace') as fh:
        for line in fh:
            line = line.rstrip('\n')
            if line.startswith('gc;'):
                flush()
                cur = {'acc': '', 'name': line[3:].strip(), 'description': ''}
            elif line.startswith('gx;'):
                cur['acc'] = line[3:].strip()
            elif line.startswith('gt;'):
                cur['description'] = line[3:].strip()
    flush()
    return out


def _load_pirsf_descriptions(data_dir: str) -> dict:
    """PIRSF pirsf.dat：>PIRSFxxxxx 后第一行即描述。"""
    descs = {}
    base = _ver_dir(data_dir, 'pirsf')
    path = os.path.join(base or '', 'pirsf.dat')
    if not os.path.isfile(path):
        print(f'  [pirsf] 跳过，未找到 {path}')
        return descs
    cur = None
    with open(path, encoding='utf-8', errors='replace') as fh:
        for line in fh:
            line = line.rstrip('\n')
            if line.startswith('>PIRSF'):
                cur = re.sub(r'\s+child:\s*.*$', '', line[1:]).strip()  # 兼容 child: 列表头，只取编号
            elif cur and line.strip() and not line.startswith('BLAST'):
                if cur and cur not in descs:
                    descs[cur] = line.strip()
                cur = None
    return descs


def _load_interpro_entries(data_dir: str) -> dict:
    """InterPro entries.json：{IPRxxxxxx: {name, description, ...}}，用于 PIRSR 的 IPR 链接回填。"""
    base = _ver_dir(data_dir, 'interpro')
    path = os.path.join(base or '', 'entries.json')
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, encoding='utf-8', errors='replace') as fh:
            return json.load(fh)
    except Exception as exc:  # noqa: BLE001 - 回填失败降级，不阻断
        print(f'  [interpro] entries.json 加载失败（降级），{exc}')
        return {}


def parse_pirsr(data_dir: str) -> dict:
    """PIRSR sr_uru.json：TR 字段链接 PIRSF（pirsf.dat 描述）或 InterPro（entries.json），
    用对应描述回填；无链接时 DC 仅 Domain/Site 类型、不填。"""
    out = {}
    base = _ver_dir(data_dir, 'pirsr')
    path = os.path.join(base or '', 'sr_uru.json')
    if not os.path.isfile(path):
        print(f'  [pirsr] 跳过，未找到 {path}')
        return out
    pirsf_desc = _load_pirsf_descriptions(data_dir)
    ipr_entries = _load_interpro_entries(data_dir)
    with open(path, encoding='utf-8', errors='replace') as fh:
        data = json.load(fh)
    for acc, rec in data.items():
        tr = rec.get('TR') or ''
        m = re.search(r'PIRSF\d+', tr)
        desc = pirsf_desc.get(m.group(0), '') if m else ''
        if not desc:
            m = re.search(r'IPR\d+', tr)
            if m:
                e = ipr_entries.get(m.group(0)) or {}
                desc = e.get('description') or e.get('name') or ''
        if desc:
            out[acc] = {'name': desc, 'description': desc}
    return out


PARSERS = {
    'cdd': parse_cdd,
    'smart': parse_smart,
    'prints': parse_prints,
    'pirsr': parse_pirsr,
}


def collect_member_names(data_dir: str) -> dict:
    names = {}
    for member, parser in PARSERS.items():
        got = parser(data_dir)
        print(f'  [{member}] 解析 {len(got)} 条')
        names.update(got)
    return names


# ---------------------------------------------------------------------------
# 运行结果 XML 解析（流式，只提取目标 accession）
# ---------------------------------------------------------------------------

PAT_SIG_OPEN = re.compile(r'<(signature\b[^>]*)>\s*')
PAT_SIG_CLOSE = re.compile(r'</signature\s*>')
PAT_ENTRY = re.compile(r'<(entry\b[^>]*)>')


def _attr(block, attr: str) -> str | None:
    m = re.search(rf'{attr}="([^"]*)"', block)
    return m.group(1) if m else None


def extract_xml(targets: set, xml_path: str) -> dict:
    """流式扫描 XML，返回 {accession: {name, desc, source}}（仅目标 accession 且取到名称字段）。"""
    out = {}
    block = ''
    cur_acc = cur_name = cur_desc = None
    with open(xml_path, encoding='utf-8', errors='replace') as fh:
        for line in fh:
            m = PAT_SIG_OPEN.search(line)
            if m:
                attrs = m.group(1)
                acc = _attr(attrs, 'ac')
                name = _attr(attrs, 'name')
                block += line
                if acc:
                    cur_acc = acc
                if name:
                    cur_name = name
                continue
            m = PAT_SIG_CLOSE.search(line)
            if m and cur_acc is not None:
                if cur_acc in targets:
                    entry = PAT_ENTRY.search(block)
                    if entry:
                        ed = _attr(entry.group(1), 'desc')
                        en = _attr(entry.group(1), 'name')
                        if ed and ed != '':
                            cur_desc = ed
                        if en and en != '':
                            cur_name = en or cur_name
                    # name 与 accession 相同视为无名称（UnifyFire 对未整合
                    # 签名的 name 输出就是 accession 本身，无信息量）
                    name = cur_name if cur_name and cur_name != cur_acc else ''
                    desc = cur_desc or ''
                    if name or desc:
                        out[cur_acc] = {
                            'name': name,
                            'description': desc,
                            'source': 'UnifyFire output.xml',
                        }
                cur_acc = None
                cur_name = None
                cur_desc = None
                block = ''
                continue
            if cur_acc is not None:
                block += line
    return out


def _empty_gap_accessions(index_sqlite: str, target_json: str) -> set:
    """取双空 accession：优先读现有 sqlite，否则读 interproscan.json。"""
    gap = set()
    if index_sqlite and os.path.isfile(index_sqlite):
        conn = sqlite3.connect(f'file:{index_sqlite}?mode=ro', uri=True)
        for (acc,) in conn.execute(
                "SELECT accession FROM dictionary "
                "WHERE (name='' OR name IS NULL) AND (description='' OR description IS NULL)"):
            gap.add(acc)
        conn.close()
    elif target_json and os.path.isfile(target_json):
        with open(target_json, encoding='utf-8') as fh:
            data = json.load(fh)
        for x in data.get('details', []):
            if not x.get('name') and not x.get('description'):
                gap.add(x['accession'])
    return gap


def _apply(names: dict, target_json: str) -> tuple[int, int]:
    if not os.path.isfile(target_json):
        raise SystemExit(f'--apply 需要存在目标文件: {target_json}')
    with open(target_json, encoding='utf-8') as fh:
        data = json.load(fh)
    filled_name = filled_desc = 0
    for x in data.get('details', []):
        rec = names.get(x.get('accession'))
        if not rec:
            continue
        if not x.get('name') and rec.get('name'):
            x['name'] = rec['name']
            filled_name += 1
        if not x.get('description') and rec.get('description'):
            x['description'] = rec['description']
            filled_desc += 1
    with open(target_json, 'w', encoding='utf-8') as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    return filled_name, filled_desc


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--data-dir', default=DEFAULT_DATA_DIR)
    ap.add_argument('--xml', default=DEFAULT_XML,
                    help='运行结果 XML（可选；旧 UnifyFire output.xml 或 IPS6 inspr6.xml）')
    ap.add_argument('--target', default=DEFAULT_TARGET, help='interproscan.json（--apply 时回填）')
    ap.add_argument('--index-sqlite', default=DEFAULT_INDEX, help='用于统计双空 accessions')
    ap.add_argument('--output', default=None, help='把解析结果写成独立 JSON')
    ap.add_argument('--apply', action='store_true', help='把非空值回填进 --target 的空字段')
    args = ap.parse_args()

    print(f'[members] 数据目录: {args.data_dir}')
    names = collect_member_names(args.data_dir)

    gap = _empty_gap_accessions(args.index_sqlite, args.target)
    names.update(extract_xml(gap, args.xml) if args.xml else {})

    covered = {a for a in gap if names.get(a, {}).get('name') or names.get(a, {}).get('description')}
    print(f'[members] 字典双空 accession: {len(gap)} | 成员库/XML 可覆盖: {len(covered)} | 仍缺: {len(gap - covered)}')
    remaining = sorted(gap - covered)
    from collections import Counter
    by_prefix = Counter('G3DSA' if a.startswith('G3DSA') else a.split(':')[0] for a in remaining)
    print(f'[members] 仍缺按前缀: {dict(by_prefix)}')
    print(f'[members] 仍缺样例: {remaining[:8]}')

    if args.output:
        with open(args.output, 'w', encoding='utf-8') as fh:
            json.dump(names, fh, ensure_ascii=False, indent=2)
        print(f'[members] 解析结果已写入 {args.output}')

    if args.apply:
        filled_name, filled_desc = _apply(names, args.target)
        print(f'[members] 回填 {args.target}: name {filled_name} 条, description {filled_desc} 条')
        print('[members] 下一步: python manage.py annotation_build_index '
              '--source interproscan --version v1.0.0')


if __name__ == '__main__':
    main()
