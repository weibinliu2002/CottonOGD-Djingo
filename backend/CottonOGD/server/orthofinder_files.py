"""OrthoFinder 结果文件的只读访问层。

设计要点
--------
本项目已有的 Orthogroup 成员关系放在 MySQL（``orthofinder_og_gene``），
但另外两类数据体量远超合理入库范围：

* ``Orthologs/<species>.tsv.gz``  约 258 个文件 / 28GB / 约 16 亿行；
* ``Phylogenetic_Hierarchical_Orthogroups/N*.tsv`` 约 18GB / 5437 万 HOG。

因此这两类数据只在磁盘上建立**小型偏移索引**，查询时直接 seek 原始文件：

* Ortholog：每个物种一个 ``{og_code: [start, end]}`` 索引（解压后字节偏移），
  配合 ``indexed_gzip`` 随机读取该 OG 的连续行块；
* HOG：每个节点文件一个「HOG 序号 -> 行首偏移」数组；另为每个物种建立
  「gene -> 最具体（最深）HOG」倒排，用于 Gene -> HOG。

索引目录由 ``settings.ORTHOFINDER_INDEX_DIR`` 指定，原始结果目录始终只读。
所有路径都经过 ``resolve()`` + ``relative_to()`` 校验，杜绝路径穿越。
"""
from __future__ import annotations

import json
import os
import re
import threading
from array import array
from functools import lru_cache
from pathlib import Path

from django.conf import settings

VERSION_RE = re.compile(r'\.\d+$')
HOG_ID_RE = re.compile(r'^(N\d+)\.HOG(\d+)$')


class OrthoFinderDataError(Exception):
    """结果文件/索引缺失或不可用。"""


# ---------------------------------------------------------------------------
# 路径与安全
# ---------------------------------------------------------------------------
def results_dir() -> Path:
    return Path(settings.ORTHOFINDER_RESULTS_DIR).resolve()


def index_dir() -> Path:
    return Path(getattr(settings, 'ORTHOFINDER_INDEX_DIR',
                        Path(settings.BASE_DIR) / 'data' / 'Orthofinder_index')).resolve()


def safe_join(base: Path, *parts: str) -> Path:
    """把 parts 拼到 base 下并 resolve，越界直接拒绝。"""
    base = base.resolve()
    path = base.joinpath(*parts).resolve()
    try:
        path.relative_to(base)
    except ValueError as exc:
        raise OrthoFinderDataError('非法路径') from exc
    return path


def strip_version(geneid: str) -> str:
    return VERSION_RE.sub('', geneid) if geneid else geneid


_VIEW_CACHE_KEYS = (
    'orthofinder:species_set:v1',
    'orthofinder:meta:v1',
    'orthofinder:leaf_species:v1',
)


def invalidate_caches() -> None:
    """重建索引后清理视图层缓存（基因级缓存在 10 分钟内自然过期）。"""
    try:
        from django.core.cache import cache
        cache.delete_many(_VIEW_CACHE_KEYS)
    except Exception:  # pragma: no cover - 缓存不可用不应阻塞索引构建
        pass
    for fn in (_load_ortholog_index, hog_offsets, _load_gene_hog,
               tree_offsets,
               statistics_overall, statistics_per_species,
               ortholog_stats, duplications_per_orthogroup,
               duplications_per_species_tree_node, species_tree_newick,
               species_tree_structure):
        try:
            fn.cache_clear()
        except Exception:
            pass


def _ensure_index_dir(*parts: str) -> Path:
    path = safe_join(index_dir(), *parts)
    path.mkdir(parents=True, exist_ok=True)
    return path


# ---------------------------------------------------------------------------
# Orthologs：每物种「OG -> 解压后字节偏移」+ indexed_gzip
# ---------------------------------------------------------------------------
def ortholog_gz_path(species: str) -> Path:
    return safe_join(results_dir(), 'Orthologs', f'{species}.tsv.gz')


def ortholog_index_path(species: str) -> Path:
    return safe_join(index_dir(), 'orthologs', f'{species}.idx.json')


def ortholog_gzip_index_path(species: str) -> Path:
    return safe_join(index_dir(), 'orthologs', f'{species}.idx.gzi')


@lru_cache(maxsize=48)
def _load_ortholog_index(species: str) -> dict:
    path = ortholog_index_path(species)
    if not path.is_file():
        raise OrthoFinderDataError(
            f'Ortholog 索引未构建：{path.name}，请运行 '
            f'build_orthofinder_ortholog_index')
    with open(path, 'r', encoding='utf-8') as fh:
        data = json.load(fh)
    return data


def has_ortholog_index(species: str) -> bool:
    return ortholog_index_path(species).is_file()


def ortholog_ogs(species: str) -> dict:
    """返回 {og_code: [start, end]}（解压后字节偏移）。"""
    return _load_ortholog_index(species)['ogs']


def read_ortholog_og_chunk(species: str, og_code: str) -> bytes:
    """读取某物种 Orthologs 文件中该 OG 的连续行块（不含表头）。"""
    index = ortholog_ogs(species)
    span = index.get(og_code)
    if not span:
        return b''
    gz_path = ortholog_gz_path(species)
    if not gz_path.is_file():
        raise OrthoFinderDataError(f'Orthologs 文件不存在：{species}')
    try:
        import indexed_gzip  # 延迟导入，避免未安装时影响其他接口
    except ImportError as exc:  # pragma: no cover - 部署检查
        raise OrthoFinderDataError(
            '缺少 indexed_gzip 依赖，无法随机读取 Orthologs 文件') from exc

    gzi = ortholog_gzip_index_path(species)
    kwargs = {'filename': str(gz_path)}
    if gzi.is_file():
        kwargs['index_file'] = str(gzi)
    fh = indexed_gzip.IndexedGzipFile(**kwargs)
    try:
        fh.seek(span[0])
        return fh.read(max(0, span[1] - span[0]))
    finally:
        fh.close()


def orthologs_for_gene(species: str, geneid: str,
                       og_codes: list[str],
                       partner_species: str | None = None) -> list[dict]:
    """从真实 Orthologues 输出解析某基因的直系同源关系。

    返回每个 OG 一条：
      {
        og_code,
        partners: [{
            species, genes: [...], query_gene_count, partner_gene_count,
            relation_type: one_to_one|one_to_many|many_to_one|many_to_many
        }]
      }
    ``query_gene_count`` / ``partner_gene_count`` 是该行原始集合大小，
    不是“同 OG 推断”，而是 OrthoFinder Orthologues 文件直接给出的内容。
    """
    out: list[dict] = []
    for og in og_codes:
        chunk = read_ortholog_og_chunk(species, og)
        if not chunk:
            continue
        partners: dict[str, dict] = {}
        for raw in chunk.decode('utf-8', 'replace').splitlines():
            parts = raw.split('\t')
            if len(parts) < 4:
                continue
            _og, partner, qcell, ocell = parts[0], parts[1], parts[2], parts[3]
            if partner_species and partner != partner_species:
                continue
            qgenes = [g.strip() for g in qcell.split(',') if g.strip()]
            if geneid not in qgenes and strip_version(geneid) not in {
                    strip_version(g) for g in qgenes}:
                continue
            ogenes = [g.strip() for g in ocell.split(',') if g.strip()]
            item = partners.setdefault(partner, {
                'species': partner, 'genes': [], 'query_gene_count': len(qgenes),
                'partner_gene_count': len(ogenes),
            })
            for g in ogenes:
                if g not in item['genes']:
                    item['genes'].append(g)
        if not partners:
            continue
        for item in partners.values():
            qn, on = item['query_gene_count'], item['partner_gene_count']
            if qn == 1 and on == 1:
                item['relation_type'] = 'one_to_one'
            elif qn == 1 and on > 1:
                item['relation_type'] = 'one_to_many'
            elif qn > 1 and on == 1:
                item['relation_type'] = 'many_to_one'
            else:
                item['relation_type'] = 'many_to_many'
        out.append({'og_code': og, 'partners': list(partners.values())})
    return out


# ---------------------------------------------------------------------------
# PHOG / HOG
# ---------------------------------------------------------------------------
def hog_node_files() -> dict[str, Path]:
    root = safe_join(results_dir(), 'Phylogenetic_Hierarchical_Orthogroups')
    if not root.is_dir():
        raise OrthoFinderDataError('Phylogenetic_Hierarchical_Orthogroups 不存在')
    files = {}
    for path in root.glob('N*.tsv'):
        m = re.fullmatch(r'(N\d+)\.tsv', path.name)
        if m:
            files[m.group(1)] = path
    return files


def hog_offsets_path(node: str) -> Path:
    return safe_join(index_dir(), 'hog', 'offsets', f'{node}.npy')


@lru_cache(maxsize=12)
def hog_offsets(node: str) -> array:
    path = hog_offsets_path(node)
    if not path.is_file():
        raise OrthoFinderDataError(
            f'HOG 索引未构建：{path.name}，请运行 build_orthofinder_hog_index')
    arr = array('Q')
    with open(path, 'rb') as fh:
        arr.fromfile(fh, os.path.getsize(path) // arr.itemsize)
    return arr


def parse_hog_id(hog_id: str) -> tuple[str, int]:
    m = HOG_ID_RE.fullmatch((hog_id or '').strip())
    if not m:
        raise OrthoFinderDataError(f'非法 HOG id：{hog_id}')
    return m.group(1), int(m.group(2))


def read_hog_row(hog_id: str) -> dict:
    """按 HOG id 直接定位并解析该行。"""
    node, ordinal = parse_hog_id(hog_id)
    files = hog_node_files()
    path = files.get(node)
    if path is None:
        raise OrthoFinderDataError(f'HOG 节点文件不存在：{node}')
    offsets = hog_offsets(node)
    if ordinal >= len(offsets):
        raise OrthoFinderDataError(f'HOG 不存在：{hog_id}')
    start = offsets[ordinal]
    end = offsets[ordinal + 1] if ordinal + 1 < len(offsets) else path.stat().st_size
    with open(path, 'rb') as fh:
        fh.seek(start)
        line = fh.read(max(0, end - start)).decode('utf-8', 'replace').rstrip('\n')
    with open(path, 'r', encoding='utf-8') as fh:
        header = fh.readline().rstrip('\n').split('\t')
    parts = line.split('\t')
    species_cols = header[3:]
    members = []
    for idx, species in enumerate(species_cols):
        cell = parts[3 + idx] if 3 + idx < len(parts) else ''
        genes = [g.strip() for g in cell.split(',') if g.strip()]
        if genes:
            members.append({'species': species, 'genes': genes, 'n': len(genes)})
    return {
        'hog_id': parts[0],
        'node': node,
        'og_code': parts[1] if len(parts) > 1 else '',
        'parent_clade': parts[2] if len(parts) > 2 else '',
        'species_count': len(members),
        'gene_count': sum(m['n'] for m in members),
        'members': members,
    }


def gene_hog_path(species: str) -> Path:
    return safe_join(index_dir(), 'hog', 'genes', f'{species}.json')


@lru_cache(maxsize=32)
def _load_gene_hog(species: str) -> dict:
    path = gene_hog_path(species)
    if not path.is_file():
        raise OrthoFinderDataError(
            f'Gene->HOG 索引未构建：{path.name}，请运行 build_orthofinder_hog_index')
    with open(path, 'r', encoding='utf-8') as fh:
        return json.load(fh)


def deepest_hog_for_gene(species: str, geneid: str) -> str | None:
    idx = _load_gene_hog(species)
    return idx.get(geneid) or idx.get(strip_version(geneid))


# ---------------------------------------------------------------------------
# 统计文件
# ---------------------------------------------------------------------------
def _stats_path(name: str) -> Path:
    return safe_join(results_dir(), 'Comparative_Genomics_Statistics', name)


def _read_tsv(path: Path) -> list[list[str]]:
    if not path.is_file():
        raise OrthoFinderDataError(f'统计文件不存在：{path.name}')
    rows = []
    with open(path, 'r', encoding='utf-8') as fh:
        for line in fh:
            rows.append(line.rstrip('\n').split('\t'))
    return rows


@lru_cache(maxsize=1)
def statistics_overall() -> dict:
    rows = _read_tsv(_stats_path('Statistics_Overall.tsv'))
    flat = {}
    for row in rows:
        if len(row) >= 2 and row[0]:
            flat[row[0]] = row[1]
    return {'raw': rows, 'kv': flat}


@lru_cache(maxsize=1)
def statistics_per_species() -> dict:
    rows = _read_tsv(_stats_path('Statistics_PerSpecies.tsv'))
    header = rows[0]
    species = [s for s in header[1:] if s]
    metrics = []
    for row in rows[1:]:
        if not row or not row[0]:
            continue
        metrics.append({'metric': row[0], 'values': row[1:]})
    return {'species': species, 'metrics': metrics}


_ORTHOLOG_FILES = {
    'one-to-one': 'OrthologsStats_one-to-one.tsv',
    'one-to-many': 'OrthologsStats_one-to-many.tsv',
    'many-to-one': 'OrthologsStats_many-to-one.tsv',
    'many-to-many': 'OrthologsStats_many-to-many.tsv',
    'totals': 'OrthologsStats_Totals.tsv',
}


@lru_cache(maxsize=8)
def ortholog_stats(kind: str) -> dict:
    fname = _ORTHOLOG_FILES.get(kind)
    if not fname:
        raise OrthoFinderDataError(f'未知统计类型：{kind}')
    rows = _read_tsv(_stats_path(fname))
    species = [s for s in rows[0][1:] if s]
    matrix = {}
    for row in rows[1:]:
        if not row or not row[0]:
            continue
        matrix[row[0]] = {species[i]: row[i + 1]
                          for i in range(min(len(species), len(row) - 1))}
    return {'kind': kind, 'species': species, 'matrix': matrix}


@lru_cache(maxsize=1)
def duplications_per_orthogroup() -> dict:
    rows = _read_tsv(_stats_path('Duplications_per_Orthogroup.tsv'))
    out = {}
    for row in rows[1:]:
        if len(row) >= 3:
            out[row[0]] = {'all': row[1], 'support_50': row[2]}
    return out


@lru_cache(maxsize=1)
def duplications_per_species_tree_node() -> list[dict]:
    rows = _read_tsv(_stats_path('Duplications_per_Species_Tree_Node.tsv'))
    out = []
    for row in rows[1:]:
        if len(row) >= 3:
            out.append({'node': row[0], 'all': row[1], 'support_50': row[2]})
    return out


def clean_dup_gene(raw: str, species_node: str = '') -> str:
    """清洗 Duplications.tsv 基因列中的物种前缀。

    基因列形如 ``<SpeciesWithUnderscores>_<Geneid>``（物种名里的 ``.``
    在基因列中写作 ``_``，逗号聚合多个基因）。这里只去掉物种前缀，
    保留基因 id 原有的下划线与点号。
    """
    raw = raw.strip()
    if species_node:
        prefix = species_node.replace('.', '_') + '_'
        if raw.startswith(prefix):
            raw = raw[len(prefix):]
    return raw


# ---------------------------------------------------------------------------
# 物种树
# ---------------------------------------------------------------------------
@lru_cache(maxsize=1)
def species_tree_newick() -> str:
    path = safe_join(results_dir(), 'Species_Tree',
                     'SpeciesTree_rooted_node_labels.txt')
    if not path.is_file():
        raise OrthoFinderDataError('物种树文件不存在')
    return path.read_text(encoding='utf-8')


class _Node:
    __slots__ = ('label', 'length', 'children')

    def __init__(self):
        self.label = ''
        self.length = ''
        self.children = []


def _parse_newick(text: str) -> _Node:
    """轻量 Newick 解析（支持节点标签与枝长，不依赖 Biopython）。"""
    i = 0
    n = len(text)

    def parse_node():
        nonlocal i
        node = _Node()
        while i < n and text[i].isspace():
            i += 1
        if i < n and text[i] == '(':
            i += 1
            while True:
                node.children.append(parse_node())
                while i < n and text[i].isspace():
                    i += 1
                if i < n and text[i] == ',':
                    i += 1
                    continue
                if i < n and text[i] == ')':
                    i += 1
                    break
        # label
        start = i
        while i < n and text[i] not in '(),:;':
            i += 1
        node.label = text[start:i].strip()
        # length
        while i < n and text[i].isspace():
            i += 1
        if i < n and text[i] == ':':
            i += 1
            start = i
            while i < n and text[i] not in '(),;':
                i += 1
            node.length = text[start:i].strip()
        return node

    return parse_node()


@lru_cache(maxsize=1)
def species_tree_structure() -> dict:
    text = species_tree_newick()
    root = _parse_newick(text)
    nodes = []
    leaves = []
    leaf_parent = {}

    def walk(node, parent_label, ancestors):
        label = node.label
        is_leaf = not node.children
        rec = {
            'id': label,
            'parent': parent_label,
            'is_leaf': is_leaf,
            'branch_length': node.length,
            'ancestors': list(ancestors),
        }
        if is_leaf:
            rec['species'] = label
            leaves.append(label)
            if parent_label:
                leaf_parent[label] = parent_label
        nodes.append(rec)
        for child in node.children:
            walk(child, label, ancestors + [label])

    walk(root, None, [])
    return {'newick': text, 'leaves': leaves, 'leaf_parent': leaf_parent,
            'nodes': nodes, 'root': root.label}


# ---------------------------------------------------------------------------
# 合并基因树（Resolved_Gene_Trees.txt）持久化偏移索引
# ---------------------------------------------------------------------------
_TREE_LOCK = threading.Lock()


def resolved_tree_path() -> Path:
    return safe_join(results_dir(), 'Resolved_Gene_Trees',
                     'Resolved_Gene_Trees.txt')


def tree_index_path() -> Path:
    return safe_join(index_dir(), 'tree', 'tree_offsets.json')


@lru_cache(maxsize=1)
def tree_offsets() -> dict:
    path = tree_index_path()
    if path.is_file():
        with open(path, 'r', encoding='utf-8') as fh:
            return json.load(fh)
    return {}


def build_tree_offsets(force: bool = False) -> dict:
    """构建并持久化 OG -> 行首字节偏移；供视图首次请求时兜底调用。"""
    with _TREE_LOCK:
        path = tree_index_path()
        if path.is_file() and not force:
            return tree_offsets()
        src = resolved_tree_path()
        if not src.is_file():
            raise OrthoFinderDataError('Resolved_Gene_Trees.txt 不存在')
        path.parent.mkdir(parents=True, exist_ok=True)
        idx = {}
        with open(src, 'rb') as fh:
            offset = 0
            for line in fh:
                colon = line.find(b':')
                if colon > 0:
                    key = line[:colon].decode('utf-8', 'replace').strip()
                    if key and key not in idx:
                        idx[key] = offset
                offset += len(line)
        tmp = path.with_suffix('.json.tmp')
        with open(tmp, 'w', encoding='utf-8') as fh:
            json.dump(idx, fh)
        os.replace(tmp, path)
        tree_offsets.cache_clear()
        return idx


def read_gene_tree(og_code: str) -> str | None:
    idx = tree_offsets()
    if not idx:
        idx = build_tree_offsets()
    offset = idx.get(og_code)
    if offset is None:
        return None
    with open(resolved_tree_path(), 'rb') as fh:
        fh.seek(offset)
        line = fh.readline().decode('utf-8', 'replace')
    if ':' in line:
        line = line.split(':', 1)[1].lstrip()
    return line.strip()
