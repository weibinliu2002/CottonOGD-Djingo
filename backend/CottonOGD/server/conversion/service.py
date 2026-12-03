"""基因组坐标 / 基因 ID 转换工具（id_map 流程产物 + liftOver / CrossMap）。

工作流 ``id_map`` 用 nf-LO 生成 Chain 文件（``chainnet/liftover.chain``）。
本模块**不在 Python 里实现坐标换算**，转换一律交给成熟工具：

* ``tool=liftover`` —— 调用外部 ``liftOver`` 可执行文件（C 程序，单次 ~0.3s）；
* ``tool=crossmap`` —— 调用 CrossMap 的 Python 实现 ``cmmodule``
  （``CrossMap region`` 内部用的就是同一套 ``read_chain_file`` /
  ``map_coordinates``），并在**进程内缓存解析后的 chain 索引**。

为什么 crossmap 用库而不是子进程
--------------------------------
CrossMap 0.7.3 的 CLI **不支持预构建/持久化索引**：每次调用都要重新解析
chain（14MB / 180 万 block 实测：文本解析 3.3s + 构建 IntervalTree 22s，
共 ~26s，而真正查询只要 0.1ms）。索引是 bx-python 的 C 扩展对象，无法
pickle 落盘。因此唯一能"提前构建索引"的方式是在长驻进程里缓存它：
首次加载 ~26s，之后每次查询 ~0.1ms。索引按 (路径, mtime, size) 失效，
chain 文件更新后自动重建。可用 ``ID_MAP_CHAIN_CACHE_SIZE`` 控制缓存条数
（每条链约占数百 MB 内存，默认 2）。

Chain 是**单向**的：一个 chain 文件只支持其原生方向
``source -> target``（与 liftOver / CrossMap 语义一致）。反向转换需要
workflow 生成另一方向的 chain。

坐标系约定
----------
对外接口统一 **1-based inclusive**（与 GFF3 / 网站 ``chr:start-end`` 一致）；
BED / chain 内部是 **0-based half-open**，在本模块写出/解析 BED 时换算。

环境变量
--------
``ID_MAP_CHAIN_ROOTS``      用 ``:`` 分隔的 chain 根目录
``ID_MAP_CHAIN_INDEX``      chain_index.tsv 路径
``LIFTOVER_BIN``            liftOver 可执行文件路径
``CROSSMAP_BIN``            CrossMap 可执行文件（库不可用时回退用）
``ID_MAP_CHAIN_CACHE_SIZE`` 进程内 chain 索引缓存条数（默认 2）
``ID_MAP_CONVERSION_TIMEOUT`` liftOver 子进程超时秒数（默认 300）
``ID_MAP_PRELOAD_CHAINS``   ``1`` 预热显式登记的链，``all`` 预热所有已发现链
"""
from __future__ import annotations

import csv
import json
import logging
import math
import os
import re
import shutil
import tempfile
from functools import lru_cache

from django.conf import settings

from CottonOGD.common.errors import (
    ConfigurationError,
    InvalidValueError,
    NotFoundError,
    UpstreamError,
    ValidationError,
)
from CottonOGD.common.ids import dedupe, split_ids
from CottonOGD.common.subprocess import run_cmd
from CottonOGD.server.genes.locations import (
    fetch_gene_coords, genes_in_region as _genes_in_region)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Chain 文件定位
# ---------------------------------------------------------------------------
_BASE_DIR = str(settings.BASE_DIR)
_REPO_ROOT = os.path.dirname(_BASE_DIR)

_DEFAULT_CHAIN_ROOTS = [
    os.path.join(_BASE_DIR, 'data', 'Conversion'),
    os.path.join(_REPO_ROOT, 'WorkFile', 'results', 'id_map', 'chain'),
    os.path.join(_REPO_ROOT, 'WorkFile', 'test'),
]
_env_roots = os.environ.get('ID_MAP_CHAIN_ROOTS', '').strip()
CHAIN_ROOTS = [p for p in _env_roots.split(os.pathsep) if p] or _DEFAULT_CHAIN_ROOTS

_DEFAULT_CHAIN_INDEX = os.path.join(
    _REPO_ROOT, 'WorkFile', 'results', 'id_map', 'chain_index.tsv')
CHAIN_INDEX_TSV = os.environ.get('ID_MAP_CHAIN_INDEX', _DEFAULT_CHAIN_INDEX)

# 显式登记（测试用）。Chain 原生方向：source -> target。
_EXPLICIT_CHAINS = {
    ('G.hirsutumAD1_Jin668_HAU_v1T2T', 'G.hirsutumAD1_TM-1_HAU_v1.1'):
        os.path.join(_REPO_ROOT, 'WorkFile', 'test', 'TM-1_JIN668',
                     'chainnet', 'liftover.chain'),
}

_PAIR_DIR_RE = re.compile(r'^(.+)_to_(.+)$')

_SKIP_SUBDIRS = {'work', 'reports', 'stats', 'maf', 'rawchain',
                 'singlechains', 'genome2bit', 'chainnet'}


def _find_chain_file(pair_dir):
    """在 ``{source}_to_{target}/`` 目录下找最终的 liftover.chain。"""
    candidates = [
        os.path.join(pair_dir, 'chainnet', 'liftover.chain'),
        os.path.join(pair_dir, 'liftover.chain'),
    ]
    for candidate in candidates:
        if os.path.isfile(candidate) and os.path.getsize(candidate) > 0:
            return candidate
    try:
        for sub in sorted(os.listdir(pair_dir)):
            if sub in _SKIP_SUBDIRS:
                continue
            candidate = os.path.join(pair_dir, sub, 'liftover.chain')
            if os.path.isfile(candidate) and os.path.getsize(candidate) > 0:
                return candidate
    except OSError:
        pass
    return None


def discover_chains():
    """返回 {(source_id, target_id): chain_path}。每次请求重新扫描目录。"""
    registry = {key: path for key, path in _EXPLICIT_CHAINS.items()
                if os.path.isfile(path)}
    # 1) workflow 权威索引
    if os.path.isfile(CHAIN_INDEX_TSV):
        try:
            with open(CHAIN_INDEX_TSV, 'r', encoding='utf-8') as fh:
                for row in csv.DictReader(fh, delimiter='\t'):
                    src = (row.get('source_id') or '').strip()
                    tgt = (row.get('target_id') or '').strip()
                    path = (row.get('chain_path') or '').strip()
                    if src and tgt and path and os.path.isfile(path):
                        registry.setdefault((src, tgt), path)
        except OSError as exc:
            logger.warning('读取 chain_index.tsv 失败: %s', exc)
    # 2) 目录扫描
    for root in CHAIN_ROOTS:
        if not os.path.isdir(root):
            continue
        try:
            entries = sorted(os.listdir(root))
        except OSError:
            continue
        for entry in entries:
            match = _PAIR_DIR_RE.match(entry)
            if not match:
                continue
            src, tgt = match.group(1), match.group(2)
            if (src, tgt) in registry:
                continue
            chain = _find_chain_file(os.path.join(root, entry))
            if chain:
                registry[(src, tgt)] = chain
    return registry


def resolve_chain(source_genome, target_genome):
    """按 (source, target) 精确匹配**单链方向**，返回 chain_path 或 None。"""
    return discover_chains().get((source_genome, target_genome))


def require_chain(source_genome, target_genome):
    """校验基因组参数并返回 chain 路径；缺失时抛业务异常。"""
    if not source_genome or not target_genome:
        raise ValidationError('source_genome 和 target_genome 必填')
    chain_path = resolve_chain(source_genome, target_genome)
    if chain_path is None:
        raise NotFoundError(
            f'没有 {source_genome} -> {target_genome} 的 chain 文件',
            details={'available': [f'{s} -> {t}' for (s, t) in discover_chains()]})
    return chain_path


# ---------------------------------------------------------------------------
# CrossMap 进程内索引缓存（"提前构建索引"）
# ---------------------------------------------------------------------------
def _chain_cache_size():
    try:
        return max(1, int(os.environ.get('ID_MAP_CHAIN_CACHE_SIZE', '2')))
    except (TypeError, ValueError):
        return 2


@lru_cache(maxsize=_chain_cache_size())
def _load_chain_cached(chain_path, mtime_ns, size):
    """按 (路径, mtime, size) 缓存 CrossMap 解析出的 chain 索引。

    注意：不能用更大的 maxsize 随意堆叠，每条链的 IntervalTree 约占数百 MB。
    """
    from cmmodule.utils import read_chain_file
    maps, target_sizes, source_sizes = read_chain_file(chain_path)
    return maps, target_sizes, source_sizes


def load_chain(chain_path):
    stat = os.stat(chain_path)
    return _load_chain_cached(chain_path, stat.st_mtime_ns, stat.st_size)


def preload_chains(scope='explicit'):
    """在调用线程中预热 chain 索引（供启动后台线程 / 管理命令使用）。

    scope: ``explicit`` 只预热显式登记的链；``all`` 预热所有已发现的链。
    """
    if scope == 'all':
        targets = list(discover_chains().values())
    else:
        targets = [path for (src, tgt), path in _EXPLICIT_CHAINS.items()
                   if os.path.isfile(path)]
    loaded = []
    for path in dict.fromkeys(targets):
        try:
            load_chain(path)
            loaded.append(path)
        except Exception as exc:  # 预热失败不应影响服务启动
            logger.warning('预热 chain 索引失败 %s: %s', path, exc)
    return loaded


# ---------------------------------------------------------------------------
# 外部转换程序（liftOver 子进程 / CrossMap 库）
# ---------------------------------------------------------------------------
_LIFTOVER_BIN = (os.environ.get('LIFTOVER_BIN') or shutil.which('liftOver')
                 or '/home/web/bin/liftOver')
_VENV_CROSSMAP = os.path.join(_BASE_DIR, 'venv', 'bin', 'CrossMap')
_CROSSMAP_BIN = (os.environ.get('CROSSMAP_BIN')
                 or (_VENV_CROSSMAP if os.path.isfile(_VENV_CROSSMAP) else None)
                 or shutil.which('CrossMap'))

DEFAULT_TOOL = 'crossmap'
DEFAULT_MIN_MATCH = 0.95        # liftOver -minMatch
DEFAULT_MIN_MAP_RATIO = 0.0     # CrossMap -r
TOOL_TIMEOUT = int(os.environ.get('ID_MAP_CONVERSION_TIMEOUT', '300'))

_TOOL_ALIASES = {
    'liftover': 'liftover', 'lift': 'liftover', 'ucsc': 'liftover',
    'crossmap': 'crossmap', 'cm': 'crossmap',
}


@lru_cache(maxsize=1)
def crossmap_lib_available():
    try:
        import cmmodule.utils  # noqa: F401
        return True
    except Exception:  # pragma: no cover - 未安装时回退 CLI
        return False


def available_tools():
    liftover = (_LIFTOVER_BIN if _LIFTOVER_BIN
                and os.path.isfile(_LIFTOVER_BIN)
                and os.access(_LIFTOVER_BIN, os.X_OK) else None)
    if crossmap_lib_available():
        crossmap = 'cmmodule'
    elif _CROSSMAP_BIN and os.path.isfile(_CROSSMAP_BIN):
        crossmap = _CROSSMAP_BIN
    else:
        crossmap = None
    return {'liftover': liftover, 'crossmap': crossmap}


def parse_tool(value):
    tool = _TOOL_ALIASES.get(str(value or DEFAULT_TOOL).strip().lower())
    if tool is None:
        raise InvalidValueError('tool 必须是 liftover 或 crossmap')
    if available_tools().get(tool) is None:
        raise ConfigurationError(f'服务端未找到 {tool} 可执行文件/库')
    return tool


def parse_float(value, name, default):
    """解析比例型浮点参数：拒绝非数字、NaN/Inf 与 [0, 1] 之外的值。"""
    if value in (None, ''):
        return default
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError):
        raise InvalidValueError(f'{name} 必须是数字')
    if not math.isfinite(number):
        raise InvalidValueError(f'{name} 必须是有限数字')
    if not 0 <= number <= 1:
        raise InvalidValueError(f'{name} 必须在 0 到 1 之间')
    return number


def parse_tool_params(tool=None, min_match=None, min_map_ratio=None):
    """解析并校验工具参数，返回 (tool, min_match, min_map_ratio)。"""
    return (parse_tool(tool),
            parse_float(min_match, 'min_match', DEFAULT_MIN_MATCH),
            parse_float(min_map_ratio, 'min_map_ratio', DEFAULT_MIN_MAP_RATIO))


# ------------------------------- liftOver ---------------------------------
def _write_bed(rows, path):
    """rows: [(chrom, start0, end0, name)]，按 chrom/start 排序后写 BED。"""
    with open(path, 'w', encoding='utf-8') as fh:
        for chrom, start0, end0, name in sorted(rows, key=lambda r: (r[0], r[1])):
            fh.write(f'{chrom}\t{start0}\t{end0}\t{name}\n')


def _parse_mapped_bed(path):
    """解析映射后的 BED -> {name: [ {chr,start,end,map_ratio}, ... ]}（1-based）。"""
    mapped = {}
    if not os.path.isfile(path):
        return mapped
    with open(path, 'r', encoding='utf-8') as fh:
        for line in fh:
            if not line.strip() or line.startswith('#'):
                continue
            fields = line.rstrip('\n').split('\t')
            if len(fields) < 3:
                fields = line.split()
            if len(fields) < 3:
                continue
            try:
                start0, end0 = int(fields[1]), int(fields[2])
            except ValueError:
                continue
            name = fields[3] if len(fields) > 3 else ''
            ratio = None
            for extra in fields[4:]:
                if extra.startswith('map_ratio='):
                    try:
                        ratio = float(extra.split('=', 1)[1])
                    except (ValueError, IndexError):
                        pass
            mapped.setdefault(name, []).append({
                'chr': fields[0], 'start': start0 + 1, 'end': end0,
                'map_ratio': ratio,
            })
    return mapped


def run_liftover(chain_path, bed_rows, min_match):
    """调用 liftOver 子进程，返回 {name: [interval, ...]}（1-based）。"""
    if not (_LIFTOVER_BIN and os.path.isfile(_LIFTOVER_BIN)):
        raise ConfigurationError('服务端未找到 liftOver 可执行文件')
    workdir = tempfile.mkdtemp(prefix='idmap_conv_')
    try:
        in_bed = os.path.join(workdir, 'in.bed')
        out_bed = os.path.join(workdir, 'out.bed')
        unmap_bed = os.path.join(workdir, 'unmap.bed')
        _write_bed(bed_rows, in_bed)
        cmd = [_LIFTOVER_BIN, in_bed, chain_path, out_bed, unmap_bed,
               f'-minMatch={min_match}']
        try:
            run_cmd(cmd, timeout=TOOL_TIMEOUT, cwd=workdir, tool_name='liftOver')
        except UpstreamError as exc:
            raise UpstreamError(f'liftOver 执行失败: {exc.message}')
        return _parse_mapped_bed(out_bed)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def run_crossmap_cli(chain_path, bed_rows, min_map_ratio):
    """CrossMap 库不可用时的 CLI 回退，返回 {name: [interval, ...]}。"""
    if not (_CROSSMAP_BIN and os.path.isfile(_CROSSMAP_BIN)):
        raise ConfigurationError('服务端未找到 CrossMap 可执行文件')
    workdir = tempfile.mkdtemp(prefix='idmap_conv_')
    try:
        in_bed = os.path.join(workdir, 'in.bed')
        out_bed = os.path.join(workdir, 'out.bed')
        _write_bed(bed_rows, in_bed)
        cmd = [_CROSSMAP_BIN, 'region']
        if min_map_ratio:
            cmd += ['-r', str(min_map_ratio)]
        cmd += [chain_path, in_bed, out_bed]
        try:
            run_cmd(cmd, timeout=TOOL_TIMEOUT, cwd=workdir,
                    tool_name='CrossMap')
        except UpstreamError as exc:
            raise UpstreamError(f'CrossMap 执行失败: {exc.message}')
        return _parse_mapped_bed(out_bed)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


# ------------------------------- CrossMap ---------------------------------
def _crossmap_segments(maps, chrom, start, end, strand='+'):
    """CrossMap ``map_coordinates``：1-based -> 0-based 查询，返回分段（1-based）。"""
    from cmmodule.utils import map_coordinates
    raw = map_coordinates(maps, chrom, start - 1, end,
                          q_strand=strand, chrom_style='a')
    if not raw:
        return []
    segments = []
    for i in range(0, len(raw) - 1, 2):
        q, t = raw[i], raw[i + 1]
        segments.append({
            'source_chr': q[0], 'source_start': q[1] + 1, 'source_end': q[2],
            'target_chr': t[0], 'target_start': t[1] + 1, 'target_end': t[2],
            'strand': t[3],
        })
    return segments


def _group_target_intervals(segments):
    """同一 target 染色体的多段合并为一条区间（按覆盖碱基数排序）。"""
    grouped = {}
    for seg in segments:
        chrom = seg['target_chr']
        bases = seg['target_end'] - seg['target_start'] + 1
        item = grouped.get(chrom)
        if item is None:
            grouped[chrom] = {'chr': chrom, 'start': seg['target_start'],
                              'end': seg['target_end'], 'bases': bases}
        else:
            item['start'] = min(item['start'], seg['target_start'])
            item['end'] = max(item['end'], seg['target_end'])
            item['bases'] += bases
    ordered = sorted(grouped.values(), key=lambda x: (-x['bases'], x['chr']))
    for item in ordered:
        item.pop('bases', None)
    return ordered


# ------------------------------- 结果整理 ---------------------------------
def dedupe_intervals(hits):
    seen, out = set(), []
    for hit in hits:
        key = (hit['chr'], hit['start'], hit['end'])
        if key in seen:
            continue
        seen.add(key)
        out.append({'chr': hit['chr'], 'start': hit['start'], 'end': hit['end']})
    out.sort(key=lambda x: (x['chr'], x['start']))
    return out


def _region_result(tool, source_genome, target_genome, chrom, start, end,
                   strand, target_intervals, map_ratio=None):
    """把某个查询的命中整理成与参考实现一致的返回结构。"""
    if not target_intervals:
        state = 'unmapped'
    elif map_ratio is not None and map_ratio < 1:
        state = 'partial'
    elif len(target_intervals) > 1:
        state = 'split'
    else:
        state = 'mapped'

    segments = [
        {'target_chr': iv['chr'], 'target_start': iv['start'],
         'target_end': iv['end']}
        for iv in target_intervals
    ]
    return {
        'query': {'genome': source_genome, 'chr': chrom,
                  'start': start, 'end': end, 'strand': strand},
        'target_genome': target_genome,
        'tool': tool,
        'status': state,
        'found': bool(target_intervals),
        'map_ratio': map_ratio,
        'target_interval': target_intervals[0] if len(target_intervals) == 1 else None,
        'target_intervals': target_intervals,
        'segments': segments,
    }


def map_query(tool, chain_path, chrom, start, end, strand='+',
              min_match=DEFAULT_MIN_MATCH,
              min_map_ratio=DEFAULT_MIN_MAP_RATIO):
    """单个区间的转换，返回 (target_intervals, map_ratio)。"""
    if tool == 'liftover':
        mapped = run_liftover(chain_path, [(chrom, start - 1, end, 'q')],
                              min_match)
        return dedupe_intervals(mapped.get('q', [])), None

    if crossmap_lib_available():
        maps, _, _ = load_chain(chain_path)
        segments = _crossmap_segments(maps, chrom, start, end, strand)
        query_bases = end - start + 1
        mapped_bases = sum(s['source_end'] - s['source_start'] + 1
                           for s in segments)
        ratio = round(mapped_bases / query_bases, 6) if query_bases else 0.0
        if ratio < min_map_ratio:
            return [], None
        return _group_target_intervals(segments), ratio

    mapped = run_crossmap_cli(chain_path, [(chrom, start - 1, end, 'q')],
                              min_map_ratio)
    hits = mapped.get('q', [])
    ratios = [h['map_ratio'] for h in hits if h.get('map_ratio') is not None]
    return dedupe_intervals(hits), (round(min(ratios), 6) if ratios else None)


# ---------------------------------------------------------------------------
# 基因坐标查询（genemaster / transcriptmaster 坐标列）
# ---------------------------------------------------------------------------
def gene_coords(genome, gene_id):
    """geneid + genome -> (seqid, start, end, strand)；找不到返回 None。

    直接查 genemaster 坐标列（fetch_gene_coords 内部兼容带/不带版本后缀）。
    """
    return fetch_gene_coords(genome, gene_id)


def genes_in_region(genome, chrom, start, end):
    """目标基因组与 [start, end] 重叠的基因（1-based inclusive）。

    每条带 gene_id、chr/start/end/strand，与调用方预期字段一致。
    """
    rows = _genes_in_region(genome, chrom, start, end)
    return [{
        'gene_id': r['geneid'],
        'chr': r['seqid'] or chrom,
        'start': r['start'],
        'end': r['end'],
        'strand': r['strand'] if r['strand'] != '.' else '+',
    } for r in rows]


# 基因 ID 转换反查时，目标基因至少要被映射区间覆盖的比例
# （源基因整个 span liftOver 后往往跨多个目标基因，纯"有重叠"会带出大量擦边基因）
TARGET_GENE_MIN_COVERAGE = 0.5


def filter_target_genes(genes, intervals, min_coverage=TARGET_GENE_MIN_COVERAGE):
    """按映射区间对目标基因的覆盖比例过滤并排序。

    覆盖比例 = 区间与基因的交集长度 / 基因长度；取所有区间的最大值。
    保留 >= min_coverage 的基因，按覆盖降序、再按坐标排序。
    """
    scored = []
    for gene in genes:
        g_len = max(1, gene['end'] - gene['start'] + 1)
        best = 0.0
        for iv in intervals:
            if iv['chr'] != gene['chr']:
                continue
            ov = min(iv['end'], gene['end']) - max(iv['start'], gene['start']) + 1
            if ov > 0:
                best = max(best, ov / g_len)
        if best >= min_coverage:
            scored.append((best, gene))
    scored.sort(key=lambda x: (-x[0], x[1]['chr'], x[1]['start']))
    return [{'gene': gene, 'coverage': round(cov, 6)}
            for cov, gene in scored]


# ---------------------------------------------------------------------------
# 参数解析
# ---------------------------------------------------------------------------
MAX_BATCH = 5000


def _parse_strand(value, default='+'):
    value = (value or default).strip()
    return value if value in {'+', '-'} else default


def _parse_int(value, name):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        raise InvalidValueError(f'{name} 必须是整数')


def parse_gene_ids(value):
    return dedupe(split_ids(value))


# ---------------------------------------------------------------------------
# 服务接口
# ---------------------------------------------------------------------------
def list_pairs():
    """列出当前可用的 (source, target) 单链转换对 + 可用工具。"""
    registry = discover_chains()
    pairs = [
        {'source': src, 'target': tgt, 'chain': path}
        for (src, tgt), path in sorted(registry.items())
    ]
    return {
        'pairs': pairs,
        'count': len(pairs),
        'tools': available_tools(),
        'default_tool': DEFAULT_TOOL,
    }


def example_genes(source_genome, target_genome=None, *, min_match=None,
                  min_map_ratio=None, limit=2):
    """示例基因 + 真实坐标（供前端“加载示例”）。

    直接查 genemaster 取源基因组中真实存在、带坐标的基因；若同时给了目标
    基因组且 chain / liftOver 可用，再用同一套坐标映射筛出**确实能落到
    目标基因上**的候选，保证示例输入可以直接转换出结果。
    """
    source_genome = str(source_genome or '').strip()
    target_genome = str(target_genome or '').strip()
    if not source_genome:
        raise ValidationError('source_genome 必填')
    try:
        limit = max(1, min(int(limit or 2), 10))
    except (TypeError, ValueError):
        raise InvalidValueError('limit 必须是整数')

    from django.db.models import Count

    from CottonOGD.models import GeneMaster

    base = GeneMaster.objects.filter(genome__name=source_genome,
                                     chromosome__isnull=False)
    # 取基因数最多的两条染色体取样：避免整表按染色体名排序时落到
    # 叶绿体/线粒体等小 contig（如 NC_016668.1）上
    chroms = [r['chromosome'] for r in (
        base.exclude(chromosome='')
        .values('chromosome').annotate(n=Count('id'))
        .order_by('-n')[:2]
    )]
    rows = []
    for chrom in chroms:
        rows.extend(
            base.filter(chromosome=chrom, geneid__isnull=False,
                        start__isnull=False, end__isnull=False,
                        start__gte=1)
            .order_by('start')
            .values_list('geneid', 'chromosome', 'start', 'end', 'strand')[:20]
        )
    rows = [r for r in rows if r[3] >= r[2]]
    if not rows:
        raise NotFoundError(f'{source_genome} 没有带坐标的基因，无法生成示例')

    chain_path = (resolve_chain(source_genome, target_genome)
                  if target_genome else None)
    if chain_path and available_tools().get('liftover'):
        try:
            _, min_match, _ = parse_tool_params(
                'liftover', min_match, min_map_ratio)
            bed = [(chrom, start - 1, end, f'e{idx}')
                   for idx, (_gid, chrom, start, end, _strand)
                   in enumerate(rows)]
            mapped = run_liftover(chain_path, bed, min_match)
            picked = []
            for idx, row in enumerate(rows):
                intervals = mapped.get(f'e{idx}') or []
                if not intervals:
                    continue
                hits, seen = [], set()
                for iv in intervals:
                    for gene in genes_in_region(target_genome, iv['chr'],
                                                iv['start'], iv['end']):
                        if gene['gene_id'] not in seen:
                            seen.add(gene['gene_id'])
                            hits.append(gene)
                if filter_target_genes(hits, intervals):
                    picked.append(row)
                if len(picked) >= limit:
                    break
            if picked:
                rows = picked
        except Exception as exc:  # 校验失败不影响示例可用性
            logger.warning('example_genes: 跳过映射校验: %s', exc)

    return {
        'source_genome': source_genome,
        'target_genome': target_genome or None,
        'genes': [{
            'gene_id': geneid,
            'chr': chrom,
            'start': start,
            'end': end,
            'strand': _parse_strand(strand),
            'region': f'{chrom}:{start}-{end}',
        } for geneid, chrom, start, end, strand in rows[:limit]],
    }


def _parse_regions(regions):
    if isinstance(regions, str):
        try:
            regions = json.loads(regions)
        except ValueError:
            raise InvalidValueError('regions 必须是 JSON 数组')
    if not isinstance(regions, list):
        raise InvalidValueError('regions 必须是 JSON 数组')
    if len(regions) > MAX_BATCH:
        raise InvalidValueError(f'一次最多 {MAX_BATCH} 个区间')
    return regions


def convert_coordinate(source_genome, target_genome, *, regions=None,
                       single_region=None, tool=None, min_match=None,
                       min_map_ratio=None):
    """区间坐标转换（source -> target）。

    ``regions`` 为 ``[{chr,start,end,strand}, ...]`` 时返回 ``results`` 列表；
    否则用 ``single_region`` 作为单条查询，返回单条结果对象。
    """
    chain_path = require_chain(source_genome, target_genome)
    tool, min_match, min_map_ratio = parse_tool_params(
        tool, min_match, min_map_ratio)

    batch = bool(regions)
    if batch:
        regions = _parse_regions(regions)
    else:
        regions = [single_region or {}]

    parsed = []  # [(index, error, (chrom, start, end, strand))]
    for idx, region in enumerate(regions):
        try:
            chrom = str(region.get('chrom') or region.get('chr') or '').strip()
            if not chrom:
                raise InvalidValueError('chrom 必填')
            start = _parse_int(region.get('start'), 'start')
            end = _parse_int(region.get('end'), 'end')
            strand = _parse_strand(region.get('strand'))
            if start < 1 or end < start:
                raise InvalidValueError('区间非法：需要 1 <= start <= end')
        except (AttributeError, InvalidValueError) as exc:
            parsed.append((idx, str(exc), None))
            continue
        parsed.append((idx, None, (chrom, start, end, strand)))

    mapped = {}
    if tool == 'liftover':
        bed_rows = []
        for idx, error, coords in parsed:
            if coords is None:
                continue
            chrom, start, end, _strand = coords
            bed_rows.append((chrom, start - 1, end, f'q{idx}'))
        mapped = run_liftover(chain_path, bed_rows, min_match)

    if tool == 'crossmap' and crossmap_lib_available():
        load_chain(chain_path)  # 预热/复用缓存索引

    results = []
    for idx, error, coords in parsed:
        if error is not None:
            results.append({'error': error,
                            'input': regions[idx] if batch else None})
            continue
        chrom, start, end, strand = coords
        if tool == 'liftover':
            intervals = dedupe_intervals(mapped.get(f'q{idx}', []))
            ratio = None
        else:
            intervals, ratio = map_query(
                tool, chain_path, chrom, start, end, strand,
                min_match=min_match, min_map_ratio=min_map_ratio)
        results.append(_region_result(
            tool, source_genome, target_genome,
            chrom, start, end, strand, intervals, ratio))

    if batch:
        return {'chain': chain_path, 'tool': tool,
                'results': results, 'count': len(results)}
    result = results[0]
    result['chain'] = chain_path
    return result


def _evidence_to_gene_ids_payload(evidence_result, gene_ids):
    """把三源证据结果适配成 /conversion/gene-ids/ 的旧契约结构。

    前端只认 {gene_id, status, source, target_genes, target_intervals}；
    三源合并后 target_genes 按置信度排序（candidates 已按 support_count
    排好），每个候选附 confidence / supporting_methods 供前端与 CSV 导出。
    """
    results = []
    mapped_count = 0
    for gid in gene_ids:
        rec = next((r for r in evidence_result['results'] if r['gene_id'] == gid), None)
        if rec is None:
            results.append({'gene_id': gid, 'status': 'not_found',
                            'source': None, 'target_genes': [],
                            'target_intervals': []})
            continue
        src = rec.get('source_gene') or {}
        coords = src.get('coords') or None
        if coords:
            source = {'chr': coords.get('chr'), 'start': coords.get('start'),
                      'end': coords.get('end'), 'strand': coords.get('strand')}
        else:
            source = None
        # 候选降级排序：support_count 已排，这里保证高置信在前
        candidates = rec.get('candidates') or []
        target_genes = [{
            'gene_id': c['gene_id'],
            'confidence': c.get('confidence'),
            'supporting_methods': c.get('supporting_methods') or [],
            'support_count': c.get('support_count', 0),
            'og_codes': c.get('og_codes') or [],
            'block_ids': c.get('block_ids') or [],
        } for c in candidates]
        if target_genes:
            mapped_count += 1
            state = 'mapped'
        else:
            state = 'unmapped' if rec.get('status') == 'unmapped' else rec.get('status', 'unmapped')
        results.append({
            'gene_id': gid,
            'status': state,
            'confidence': rec.get('confidence', 'none'),
            'source': source,
            'target_genes': target_genes,
            # 三源模式没有单独的 target_intervals（liftOver 区间在 candidates
            # 的 aliases 里），保持空数组即可，前端对空值已有兜底
            'target_intervals': [],
        })
    return {
        'source_genome': evidence_result['source_genome'],
        'target_genome': evidence_result['target_genome'],
        'tool': evidence_result.get('tool'),
        'methods': evidence_result.get('methods') or [],
        'results': results,
        'count': len(results),
        'mapped': mapped_count,
    }


def convert_gene_ids(source_genome, target_genome, gene_ids, *, tool=None,
                     min_match=None, min_map_ratio=None, methods=None):
    """基因 ID 转换（source -> target）。

    优先走三源证据（liftOver / JCVI 共线性 / OrthoFinder）合并打分，
    一对多时按置信度筛选排序；任一来源不可用时自动降级为可用来源，
    全部不可用才回退到纯坐标映射（chain liftOver + 区间反查）。
    """
    gene_ids = dedupe(split_ids(gene_ids))
    if not gene_ids:
        raise ValidationError('gene_ids 不能为空')
    if len(gene_ids) > MAX_BATCH:
        raise InvalidValueError(f'一次最多 {MAX_BATCH} 个基因 ID')
    tool, min_match, min_map_ratio = parse_tool_params(
        tool, min_match, min_map_ratio)

    # 优先三源证据（liftOver + 共线性 + OrthoFinder 合并打分）；该基因组对
    # 没有任何证据来源时（连 chain 都没有 / OrthoFinder 未覆盖）才走纯坐标映射
    try:
        # 局部导入：避免 conversion 与 evidence 在模块加载期互相牵连
        from CottonOGD.server.conversion import evidence as evidence_mod
        ev = evidence_mod.gene_id_evidence(
            source_genome, target_genome, gene_ids,
            methods=methods, tool=tool,
            min_match=min_match, min_map_ratio=min_map_ratio,
        )
        return _evidence_to_gene_ids_payload(ev, gene_ids)
    except (NotFoundError, ConfigurationError):
        logger.info(
            'convert_gene_ids: 三源证据不可用，回退纯坐标映射 %s -> %s',
            source_genome, target_genome)

    # 0) 纯坐标映射需要 chain 文件
    chain_path = require_chain(source_genome, target_genome)

    # 1) 源基因坐标
    source_info = {gene_id: gene_coords(source_genome, gene_id)
                   for gene_id in gene_ids}

    # 2) 转换
    named_intervals = {}   # index -> (intervals, ratio)
    if tool == 'liftover':
        bed_rows = []
        for idx, gene_id in enumerate(gene_ids):
            loc = source_info[gene_id]
            if loc is not None:
                chrom, start, end, _strand = loc
                bed_rows.append((chrom, start - 1, end, f'g{idx}'))
        mapped = run_liftover(chain_path, bed_rows, min_match)
        for idx in range(len(gene_ids)):
            named_intervals[idx] = (
                dedupe_intervals(mapped.get(f'g{idx}', [])), None)
    else:
        if crossmap_lib_available():
            load_chain(chain_path)
        for idx, gene_id in enumerate(gene_ids):
            loc = source_info[gene_id]
            if loc is None:
                named_intervals[idx] = ([], None)
                continue
            chrom, start, end, strand = loc
            named_intervals[idx] = map_query(
                tool, chain_path, chrom, start, end, strand,
                min_match=min_match, min_map_ratio=min_map_ratio)

    # 3) 反查目标基因
    results = []
    mapped_count = 0
    for idx, gene_id in enumerate(gene_ids):
        loc = source_info[gene_id]
        if loc is None:
            results.append({'gene_id': gene_id, 'status': 'not_found',
                            'source': None, 'target_genes': [],
                            'target_intervals': []})
            continue
        chrom, start, end, strand = loc
        source = {'chr': chrom, 'start': start, 'end': end, 'strand': strand}
        intervals, _ratio = named_intervals[idx]
        if not intervals:
            results.append({'gene_id': gene_id, 'status': 'unmapped',
                            'source': source, 'target_genes': [],
                            'target_intervals': []})
            continue
        # 先粗查区间内全部重叠基因，再按覆盖比例过滤（避免擦边基因误命中）
        candidates, seen = [], set()
        for iv in intervals:
            for gene in genes_in_region(target_genome, iv['chr'],
                                        iv['start'], iv['end']):
                if gene['gene_id'] not in seen:
                    seen.add(gene['gene_id'])
                    candidates.append(gene)
        filtered = filter_target_genes(candidates, intervals)
        target_genes = [item['gene'] for item in filtered]
        if target_genes:
            mapped_count += 1
            state = 'mapped'
        else:
            state = 'no_target_gene'
        results.append({
            'gene_id': gene_id,
            'status': state,
            'source': source,
            'target_genes': target_genes,
            'target_coverages': [item['coverage'] for item in filtered],
            'target_intervals': intervals,
        })

    return {
        'source_genome': source_genome,
        'target_genome': target_genome,
        'chain': chain_path,
        'tool': tool,
        'results': results,
        'count': len(results),
        'mapped': mapped_count,
    }