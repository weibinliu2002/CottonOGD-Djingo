#!/usr/bin/env python3
"""从原始本体文件构建 GO / KO / Pathway SQLite 字典。

数据源（backend/data/go_ontology/，全部为原始下载文件，不读 MySQL）：
  - go-basic.obo        -> go.sqlite        (GO:xxxxx 术语：name/def/namespace/obsolete/is_a/part_of)
  - ko_list.tsv         -> ko.sqlite        (Kxxxxx：名称/EC 号/是否酶)
  - ko_pathway.tsv      -> (ko.metadata.pathways / pathway.metadata.kos)
  - ko.txt + rest.kegg.jp.txt + ko00001.json -> pathway.sqlite (koxxxxx 通路：名称/BRITE 分类)

输出写入注释索引版本目录（annotation_index 体系）：
  data/annotation_db/index/<version>/{go,ko,pathway}.sqlite
  schema 与 uniprot 等字典一致：
    dictionary(id, accession, name, description, category, metadata JSON)

与既有字典的关系：
  - 查询层零改动：server/annotation_index.lookup_dict 按 <source>.sqlite 查；
    只需在 server/annotations/dictionary.py 的 DICT_SOURCES 加 'go'/'ko'/'pathway'。
  - 构建幂等：同版本重跑会先删旧文件；建议新版本号 + annotation_index_publish 切换。

用法：
  python scripts/build_ontology_dictionaries.py                # 构建到当前版本
  python scripts/build_ontology_dictionaries.py --version v1.1.0
  python scripts/build_ontology_dictionaries.py --source go
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import time
from collections import defaultdict

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'mysite.settings')

import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402

ONTOLOGY_DIR = os.path.join(BASE_DIR, 'data', 'go_ontology')
OBO_PATH = os.path.join(ONTOLOGY_DIR, 'go-basic.obo')
KO_LIST = os.path.join(ONTOLOGY_DIR, 'ko_list.tsv')
KO_PATHWAY = os.path.join(ONTOLOGY_DIR, 'ko_pathway.tsv')
KO_TXT = os.path.join(ONTOLOGY_DIR, 'ko.txt')            # ko01100\t名称
REST_TXT = os.path.join(ONTOLOGY_DIR, 'rest.kegg.jp.txt')  # map01100\t名称
KO00001_JSON = os.path.join(ONTOLOGY_DIR, 'ko00001.json')  # BRITE 层级

NAMESPACE_SHORT = {
    'biological_process': 'BP',
    'molecular_function': 'MF',
    'cellular_component': 'CC',
}

_DICT_TABLE = '''CREATE TABLE IF NOT EXISTS dictionary (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    accession TEXT NOT NULL,
    name TEXT,
    description TEXT,
    category TEXT,
    metadata TEXT
)'''

DICT_FILES = {
    'go': 'go.sqlite',
    'ko': 'ko.sqlite',
    'pathway': 'pathway.sqlite',
}


def log(msg: str) -> None:
    print(f'[{time.strftime("%H:%M:%S")}] {msg}', flush=True)


def index_root() -> str:
    env = os.environ.get('ANNOTATION_INDEX_DIR')
    base = env or getattr(settings, 'ANNOTATION_INDEX_DIR', '')
    return os.path.join(base) if base else os.path.join(
        BASE_DIR, 'data', 'annotation_db', 'index')


def version_dir(version: str) -> str:
    if version == 'current':
        link = os.path.join(index_root(), 'current')
        if os.path.islink(link):
            version = os.readlink(link)
        else:  # 回退：最新版本目录
            versions = sorted(
                d for d in os.listdir(index_root())
                if os.path.isdir(os.path.join(index_root(), d))
                and not d.startswith('.') and d != 'current')
            version = versions[-1] if versions else 'v1.0.0'
    path = os.path.join(index_root(), version)
    os.makedirs(path, exist_ok=True)
    return path


def write_dict(path: str, entries: list, source: str) -> int:
    """写 SQLite 字典（同 annotation_build_index 的 schema），返回条数。"""
    tmp = f'{path}.tmp'
    if os.path.exists(tmp):
        os.unlink(tmp)
    conn = sqlite3.connect(tmp)
    try:
        conn.execute(_DICT_TABLE)
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_dictionary_accession '
            'ON dictionary(accession)')
        rows = [(e['accession'], e['name'], e['description'],
                 e['category'], json.dumps(e['metadata'], ensure_ascii=False))
                for e in entries]
        conn.executemany(
            'INSERT INTO dictionary(accession, name, description, category, '
            'metadata) VALUES (?, ?, ?, ?, ?)', rows)
        conn.commit()
        conn.execute('PRAGMA optimize')
    finally:
        conn.close()
    os.replace(tmp, path)
    log(f'{source}: {len(rows)} 条 -> {path}')
    return len(rows)


# ---------------------------------------------------------------------------
# GO：解析 go-basic.obo
# ---------------------------------------------------------------------------
def parse_obo(path: str) -> list:
    """返回字典条目；metadata 含 is_a/part_of 祖先与 obsolete 标记。"""
    entries = []
    in_term = False
    term: dict = {}
    with open(path, encoding='utf-8', errors='ignore') as fh:
        for raw in fh:
            line = raw.rstrip('\n')
            if line.startswith('['):
                if in_term and term.get('accession'):
                    entries.append(term)
                in_term = line.strip() == '[Term]'
                term = {}
                continue
            if not in_term:
                continue
            if line.startswith('id: '):
                term['accession'] = line[4:].strip()
                term['name'] = ''
                term['description'] = ''
                term['category'] = ''
                term['metadata'] = {}
            elif line.startswith('name: '):
                term['name'] = line[6:].strip()
            elif line.startswith('def: '):
                term['description'] = line[5:].split('[')[0].strip().strip('"')
            elif line.startswith('namespace: '):
                ns = line[11:].strip()
                term['category'] = NAMESPACE_SHORT.get(ns, ns)
                term['metadata']['namespace'] = ns
            elif line.startswith('is_a: '):
                parent = line[6:].split('!')[0].strip()
                term['metadata'].setdefault('is_a', []).append(parent)
            elif line.startswith('relationship: part_of '):
                parent = line[len('relationship: part_of '):].split('!')[0].strip()
                term['metadata'].setdefault('part_of', []).append(parent)
            elif line.startswith('is_obsolete: true'):
                term['metadata']['obsolete'] = True
            elif line.startswith('alt_id: '):
                # 别名 ID 也登记，指向同一条目（查得到即可）
                alt = line[8:].split('!')[0].strip()
                if alt:
                    entries.append({
                        'accession': alt,
                        'name': term.get('name', ''),
                        'description': term.get('description', ''),
                        'category': term.get('category', ''),
                        'metadata': {'alt_of': term['accession']},
                    })
    if in_term and term.get('id') if False else term.get('accession'):
        entries.append(term)
    return entries


# ---------------------------------------------------------------------------
# KEGG：ko_list.tsv / ko_pathway.tsv / ko.txt / rest.kegg.jp.txt / ko00001.json
# ---------------------------------------------------------------------------
def load_pathway_names() -> dict:
    """通路名合并：ko.txt (koxxxxx) + rest.kegg.jp.txt (mapxxxxx)。

    统一剥离 ko/map 前缀，返回 {5位码: 名称}（同名通路取先出现的 ko 源）。
    """
    names = {}
    for path in (KO_TXT, REST_TXT):
        with open(path, encoding='utf-8', errors='ignore') as fh:
            for line in fh:
                line = line.rstrip('\n')
                if not line or '\t' not in line:
                    continue
                pid, name = line.split('\t', 1)
                code = re.sub(r'^(ko|map)', '', pid.strip())
                if code:
                    names.setdefault(code, name.strip())
    return names


def load_brite() -> tuple:
    """ko00001.json -> (pathway -> 分类路径 list, category_names set)。

    JSON 结构：name="ko00001"，逐层 children，节点 name 形如
    "09101 Carbohydrate metabolism" 或 "00010 Glycolysis ... [PATH:ko00010]"。
    """
    with open(KO00001_JSON, encoding='utf-8', errors='ignore') as fh:
        tree = json.load(fh)

    def node_code(name: str) -> str:
        m = re.match(r'^(\d{5})\s', name or '')
        return m.group(1) if m else ''

    pathway_categories: dict[str, list] = defaultdict(list)
    categories: dict[str, str] = {}  # 5 位码 -> 名称

    def walk(node, trail):
        """trail: [(code, display), ...]（不含当前节点）。"""
        name = node.get('name', '')
        code = node_code(name)
        children = node.get('children') or []
        label = re.sub(r'\s*\[PATH:ko\d+\]$', '', name).strip()
        display = re.sub(r'^\d{5}\s+', '', label)
        if code:
            categories[code] = display
        is_pathway = '[PATH:ko' in name
        if is_pathway:
            pid = re.search(r'\[PATH:ko(\d+)\]', name).group(1)
            pathway_categories[pid] = list(trail)
            return
        for child in children:
            walk(child, trail + ([(code, display)] if code else []))

    walk(tree, [])
    return pathway_categories, categories


def load_ko_pathways() -> dict:
    """ko_pathway.tsv -> {KO: [pathway_id(5位), ...]}（map/ko 去重）。"""
    mapping: dict[str, set] = defaultdict(set)
    with open(KO_PATHWAY, encoding='utf-8', errors='ignore') as fh:
        for line in fh:
            line = line.rstrip('\n')
            if not line or '\t' not in line:
                continue
            ko, path = line.split('\t', 1)
            m = re.match(r'^ko:(K\d+)$', ko.strip())
            p = re.match(r'^path:(?:map|ko)(\d+)$', path.strip())
            if m and p:
                mapping[m.group(1)].add(p.group(1))
    return {k: sorted(v) for k, v in mapping.items()}


_EC_RE = re.compile(r'\[EC:([^\]]+)\]')


def build_ko_entries() -> list:
    """ko_list.tsv -> ko.sqlite 条目（metadata 含 ec/pathways）。

    name/description 对齐 MySQL ko_term 语义：
      name       = 描述去掉符号前缀（保留 [EC:x] 后缀），如
                   'alcohol dehydrogenase [EC:1.1.1.1]'
      description = full_name = '<KO>  <原始描述>'
    """
    ko_paths = load_ko_pathways()
    entries = []
    with open(KO_LIST, encoding='utf-8', errors='ignore') as fh:
        for line in fh:
            line = line.rstrip('\n')
            if not line or '\t' not in line:
                continue
            ko, desc = line.split('\t', 1)
            ko = ko.strip()
            desc = desc.strip()
            ec = _EC_RE.findall(desc)
            name = desc.split('; ', 1)[-1] if '; ' in desc else desc
            entries.append({
                'accession': ko,
                'name': name,
                'description': f'{ko}  {desc}',
                'category': 'enzyme' if ec else '',
                'metadata': {
                    'ec_number': ec[0] if len(ec) == 1 else (ec or ''),
                    'is_enzyme': bool(ec),
                    'pathways': ko_paths.get(ko, []),
                },
            })
    return entries


def build_pathway_entries() -> list:
    """ko.txt/rest.kegg.jp.txt + BRITE -> pathway.sqlite 条目。

    accession 统一为 koXXXXX；metadata.kos 为该通路的 KO 列表（由
    ko_pathway.tsv 反转）；metadata.category 为 BRITE 分类路径。
    """
    pathway_categories, _ = load_brite()
    ko_paths = load_ko_pathways()

    pathway_kos: dict[str, list] = defaultdict(list)
    for ko, pids in ko_paths.items():
        for pid in pids:
            pathway_kos[pid].append(ko)

    names = load_pathway_names()
    entries = []
    seen = set()
    for raw_pid, name in names.items():
        pid = re.sub(r'^(ko|map)', '', raw_pid)
        if pid in seen:
            continue
        seen.add(pid)
        cat = pathway_categories.get(pid, [])
        # cat: [(code, display), ...]；category_id 取最深层级 BRITE 5 位码，
        # category_name 取对应名称，category_path 保留完整 code->名称路径
        category_id = cat[-1][0] if cat else ''
        category_name = cat[-1][1] if cat else ''
        entries.append({
            'accession': f'ko{pid}',
            'name': name,
            'description': f'{name} [PATH:ko{pid}]',
            'category': category_name,
            'metadata': {
                'pathway_id': pid,
                'category_path': [display for _, display in cat],
                'category_id': category_id,
                'category_name': category_name,
                'kos': sorted(pathway_kos.get(pid, [])),
            },
        })
    return entries


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version', default='current',
                        help='索引版本目录名（默认 current）')
    parser.add_argument('--source', action='append', default=[],
                        choices=list(DICT_FILES),
                        help='只构建指定来源（可重复）')
    args = parser.parse_args(argv)

    sources = args.source or list(DICT_FILES)
    target_dir = version_dir(args.version)
    log(f'字典目录: {target_dir}')

    builders = {
        'go': lambda: parse_obo(OBO_PATH),
        'ko': build_ko_entries,
        'pathway': build_pathway_entries,
    }

    ok = True
    for source in sources:
        try:
            entries = builders[source]()
            write_dict(os.path.join(target_dir, DICT_FILES[source]),
                       entries, source)
        except Exception as exc:  # noqa: BLE001
            ok = False
            log(f'!! {source} 构建失败: {type(exc).__name__}: {exc}')

    if not ok:
        return 1
    log('完成')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
