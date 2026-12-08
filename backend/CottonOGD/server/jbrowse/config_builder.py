"""按请求动态拼装 JBrowse 2 config（只读 registry，不扫描目录、不写文件）。

设计要点
--------
* 每个被选中的基因组输出一个 Assembly；注释 Track 只在请求里明确选择时才输出，
  避免初始化即加载全部轨道（性能要求）。
* 多基因组同屏不依赖 ``MultiAssemblyView``（bundle 未打包）：在 ``defaultSession``
  里为每个基因组各放一个 ``LinearGenomeView``，天然支持 1..N 个基因组。
* 两两比较复用经现有 pairs 配置验证过的 ``DotplotView`` + ``SyntenyTrack``：
    - MCScan：``MCScanSimpleAnchorsAdapter``，输入是 **6 列 ``.anchors.simple``**
      （已从 bundle sourcemap 核实：n11/n12/n21/n22/score/strand），不是 3 列 ``.anchors``；
    - PAF：``PAFAdapter``，普通 gzip 原生支持，无索引。
* Chain 不做 Track（需求明确），坐标转换走 ``v1/conversion/coordinate/``。
"""
from __future__ import annotations

from . import registry

# ui 名称 -> registry 中的 track kind
TRACK_KINDS = {
    'GFF': 'GFF',
    'GO_BP': 'GO_BP',
    'GO_CC': 'GO_CC',
    'GO_MF': 'GO_MF',
    'KEGG': 'KEGG',
    'INTERPRO': 'INTERPRO',
}
ALL_TRACK_KINDS = list(TRACK_KINDS)

COMPARE_TYPES = ('mcscan', 'paf')


class ConfigError(Exception):
    """请求参数非法或引用不存在的数据。"""


def _uri(path: str) -> dict:
    return {'uri': path, 'locationType': 'UriLocation'}


def _assembly(genome: dict) -> dict:
    g = genome['name']
    return {
        'name': g,
        'sequence': {
            'type': 'ReferenceSequenceTrack',
            'trackId': f'{g}-ReferenceSequenceTrack',
            'adapter': {
                'type': 'BgzipFastaAdapter',
                'fastaLocation': _uri(genome['fastaUrl']),
                'faiLocation': _uri(genome['faiUrl']),
                'gziLocation': _uri(genome['gziUrl']),
            },
        },
    }


def _annotation_track(genome_name: str, track: dict) -> dict:
    return {
        'type': 'FeatureTrack',
        'trackId': track['id'],
        'name': f"{track['label']} ({genome_name})",
        'category': ['Annotation'],
        'assemblyNames': [genome_name],
        'adapter': {
            'type': 'Gff3TabixAdapter',
            'gffGzLocation': _uri(track['gffUrl']),
            'index': {
                'location': _uri(track['tbiUrl']),
                'indexType': 'TBI',
            },
        },
    }


def _mcscan_track(cmp: dict) -> dict:
    track_id = f"mcscan::{cmp['source']}::{cmp['target']}"
    return {
        'type': 'SyntenyTrack',
        'trackId': track_id,
        'name': f"{cmp['source']} vs {cmp['target']} (MCScan anchors)",
        'category': ['Comparison'],
        'assemblyNames': [cmp['source'], cmp['target']],
        'adapter': {
            'type': 'MCScanSimpleAnchorsAdapter',
            'mcscanSimpleAnchorsLocation': _uri(cmp['anchorsSimpleUrl']),
            'bed1Location': _uri(cmp['bed1Url']),
            'bed2Location': _uri(cmp['bed2Url']),
            'assemblyNames': [cmp['source'], cmp['target']],
        },
    }


def _paf_track(cmp: dict) -> dict:
    track_id = f"paf::{cmp['source']}::{cmp['target']}"
    return {
        'type': 'SyntenyTrack',
        'trackId': track_id,
        'name': f"{cmp['source']} vs {cmp['target']} (PAF)",
        'category': ['Comparison'],
        'assemblyNames': [cmp['source'], cmp['target']],
        'adapter': {
            'type': 'PAFAdapter',
            'pafLocation': _uri(cmp['pafUrl']),
            'queryAssembly': cmp['source'],
            'targetAssembly': cmp['target'],
        },
    }


def _bam_track(genome_name: str, entry: dict) -> dict:
    return {
        'type': 'AlignmentsTrack',
        'trackId': entry['trackId'],
        'name': f"BAM: {entry['sample']}",
        'category': ['RNA-seq'],
        'assemblyNames': [genome_name],
        'adapter': {
            'type': 'BamAdapter',
            'bamLocation': _uri(entry['bamUrl']),
            'index': {
                'location': _uri(entry['baiUrl']),
                'indexType': 'BAI',
            },
        },
    }


def _linear_view(genome: dict, track_ids: list[str], loc: str = '') -> dict:
    """一个基因组一个 LinearGenomeView；有 loc 时只对首个视图应用。"""
    g = genome['name']
    displayed = []
    if loc:
        ref, start, end = _parse_loc(loc)
        displayed = [{'assemblyName': g, 'refName': ref,
                      'start': start, 'end': end}]
    elif genome['refs']:
        ref = genome['refs'][0]
        displayed = [{'assemblyName': g, 'refName': ref['name'],
                      'start': 0, 'end': ref['length']}]
    tracks = []
    for tid in track_ids:
        if tid.startswith('BAM::'):
            display = 'LinearPileupDisplay'
        else:
            display = 'LinearBasicDisplay'
        tracks.append({
            'type': 'AlignmentsTrack' if tid.startswith('BAM::') else 'FeatureTrack',
            'configuration': tid,
            'displays': [{'type': display, 'configuration': f'{tid}-{display}'}],
        })
    view = {
        'id': f'linearGenomeView-{g}',
        'type': 'LinearGenomeView',
        'assembly': g,
        'tracks': tracks,
    }
    if displayed:
        view['displayedRegions'] = displayed
        view['bpPerPx'] = _initial_bp_per_px(displayed[0])
    return view


def _dotplot_view(cmp: dict, track_id: str) -> dict:
    return {
        'id': 'dotplotView',
        'type': 'DotplotView',
        'displayName': f"{cmp['source']} vs {cmp['target']} dotplot",
        'assemblyNames': [cmp['source'], cmp['target']],
        'hview': {'displayedRegions': [], 'bpPerPx': 200, 'offsetPx': 0},
        'vview': {'displayedRegions': [], 'bpPerPx': 200, 'offsetPx': 0},
        'tracks': [{
            'type': 'SyntenyTrack',
            'configuration': track_id,
            'displays': [{'type': 'DotplotDisplay',
                          'configuration': f'{track_id}-DotplotDisplay'}],
        }],
    }


def _initial_bp_per_px(region: dict) -> float:
    # 让整条染色体大约铺满 1000px，避免初始视图停在 1bp/px。
    length = max(int(region.get('end', 1)) - int(region.get('start', 0)), 1)
    return max(length / 1000.0, 0.05)


def _parse_loc(loc: str):
    """解析 ``ref:start-end``（1-based 闭区间，转 0-based 半开）。"""
    try:
        ref, span = loc.rsplit(':', 1)
        start_s, end_s = span.replace(',', '').split('-', 1)
        start = max(int(start_s) - 1, 0)
        end = int(end_s)
    except (ValueError, AttributeError) as exc:
        raise ConfigError(f'invalid loc: {loc!r} (expect ref:start-end)') from exc
    if end <= start:
        raise ConfigError(f'invalid loc range: {loc!r}')
    return ref, start, end


def _split(value: str) -> list[str]:
    return [x.strip() for x in (value or '').split(',') if x.strip()]


def build_config(genomes: str = '', tracks: str = '', compare: str = '',
                 bam: str = '', loc: str = '') -> dict:
    """拼装一份完整的 JBrowse config。

    参数
    ----
    genomes: 逗号分隔的基因组名（1..N，至少 1 个）
    tracks:  逗号分隔的 track kind（GFF/GO_BP/GO_CC/GO_MF/KEGG/INTERPRO），
             留空则输出所选基因组全部可用注释轨
    compare: ``mcscan`` / ``paf`` / 空；仅在恰好 2 个基因组时生效
    bam:     逗号分隔的 sample 名，或 ``all``
    loc:     可选 ``ref:start-end``，只应用于首个基因组的视图
    """
    names = _split(genomes)
    if not names:
        raise ConfigError('genomes is required')
    if len(set(names)) != len(names):
        raise ConfigError('duplicated genome in genomes')

    genome_objs = []
    for name in names:
        g = registry.genome(name)
        if g is None:
            raise ConfigError(f'unknown genome: {name}')
        genome_objs.append(g)

    # 选轨：显式白名单校验
    wanted = _split(tracks) or None
    if wanted:
        bad = [t for t in wanted if t not in TRACK_KINDS]
        if bad:
            raise ConfigError(f'unknown tracks: {bad}')
        wanted = [TRACK_KINDS[t] for t in wanted]

    assemblies = [_assembly(g) for g in genome_objs]
    track_defs = []
    view_track_ids = {g['name']: [] for g in genome_objs}

    for g in genome_objs:
        for t in g['tracks']:
            if wanted is not None and t['kind'] not in wanted:
                continue
            track_defs.append(_annotation_track(g['name'], t))
            view_track_ids[g['name']].append(t['id'])

    # BAM：默认不加载（数量大、体积大），只有显式请求时才输出。
    wanted_bam = _split(bam)
    for g in genome_objs:
        if not wanted_bam:
            break
        entries = registry.bam_tracks(g['name'])
        if not entries:
            continue
        selected = entries
        if 'all' not in wanted_bam:
            selected = [e for e in entries if e['sample'] in wanted_bam]
        for e in selected:
            track_defs.append(_bam_track(g['name'], e))
            view_track_ids[g['name']].append(e['trackId'])

    # 比较轨道（仅两两）
    cmp_obj = None
    cmp_track_id = None
    if compare:
        if compare not in COMPARE_TYPES:
            raise ConfigError(f'unknown compare: {compare}')
        if len(names) != 2:
            raise ConfigError('compare requires exactly 2 genomes')
        matches = registry.comparisons(names[0], names[1], kind=compare)
        if not matches:
            matches = registry.comparisons(names[1], names[0], kind=compare)
            if matches:
                # 选择反向数据时保持视图顺序与数据方向一致
                names = [names[1], names[0]]
                genome_objs = [genome_objs[1], genome_objs[0]]
        if not matches:
            raise ConfigError(
                f'no {compare} comparison for {names[0]} and {names[1]}')
        cmp_obj = matches[0]
        if compare == 'mcscan':
            track = _mcscan_track(cmp_obj)
        else:
            track = _paf_track(cmp_obj)
        cmp_track_id = track['trackId']
        track_defs.append(track)

    views = []
    for idx, g in enumerate(genome_objs):
        views.append(_linear_view(
            g, view_track_ids.get(g['name'], []),
            loc=loc if idx == 0 else ''))
    if cmp_obj is not None and cmp_track_id:
        views.append(_dotplot_view(cmp_obj, cmp_track_id))

    return {
        'formatVersion': 1,
        'assemblies': assemblies,
        'tracks': track_defs,
        'defaultSession': {
            'name': ' + '.join(names),
            'views': views,
        },
    }
