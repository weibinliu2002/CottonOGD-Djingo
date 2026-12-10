"""RNA-seq 表达热图服务（纯数据/分析层，无 HTTP 依赖）。

收敛 views/gene_expression.py。
"""
from __future__ import annotations

import base64
import hashlib
import io
import logging
import re

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import seaborn as sns
from django.core.cache import cache
from matplotlib.colors import LinearSegmentedColormap

from CottonOGD.common.cache import make_key
from CottonOGD.common.errors import NotFoundError, ValidationError
from CottonOGD.models import GenomeTissue, gene_expression
from CottonOGD.server.genes import id_resolver

logger = logging.getLogger(__name__)

try:
    from clustergrammer import Network
    CLUSTERGRAMMER_AVAILABLE = True
except ImportError:
    CLUSTERGRAMMER_AVAILABLE = False
    logger.warning('Clustergrammer-PY not available, will use basic JSON format')

# 组织展示顺序（植物体自下而上 + 生殖器官）；匹配大小写不敏感
TISSUE_ORDER = [
    'Root', 'Stem', 'Cotyledon', 'Leaf', 'Pholem',
    'Sepal', 'Bract', 'Petal', 'Anther', 'Stigma',
    'Ovules', 'Fibers', 'Seed', '武汉', '海南', '新疆',
]
TISSUE_ORDER_LOWER = [t.lower() for t in TISSUE_ORDER]


def tissue_sort_idx(tissue) -> int:
    """组织在展示顺序中的位置，未知组织排到最后。"""
    try:
        return TISSUE_ORDER_LOWER.index(str(tissue).lower())
    except ValueError:
        return len(TISSUE_ORDER)


def stage_sort_key(stage):
    """发育时期自然排序键（支持 5DPA / m2_10 / Nm1D00 / m2-8 等命名）。"""
    s = str(stage)
    nums = [int(n) for n in re.findall(r'\d+', s)]
    if not nums:
        return (9999, 0)
    day = nums[0]
    if re.match(r'^[NX]*m', s):
        day = -day
    hour = nums[1] if len(nums) > 1 else 0
    return (day, hour)


# =============================================================================
# 组织 / 基因组元数据
# =============================================================================
def list_tissues(genome_id: str = '') -> list[str]:
    """某基因组的组织类型列表（缓存 7 天）。"""
    genome_id = (genome_id or '').strip()
    cache_key = make_key('expression', 'tissues', genome_id or 'all')
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    qs = GenomeTissue.objects
    if genome_id:
        qs = qs.filter(genome=genome_id)
    tissues = [t for t in qs.values_list('tissue', flat=True).distinct() if t]
    cache.set(cache_key, tissues, 3600 * 24 * 7)
    return tissues


def list_genomes_with_tissue() -> list[str]:
    """genome_tissue 表中所有唯一 genome（缓存 7 天）。"""
    cache_key = make_key('expression', 'genomes_with_tissue')
    cached = cache.get(cache_key)
    if cached is not None:
        return cached
    genomes = [g for g in
               GenomeTissue.objects.values_list('genome', flat=True).distinct()
               if g]
    cache.set(cache_key, genomes, 3600 * 24 * 7)
    return genomes


# =============================================================================
# 热图绘制
# =============================================================================
def _parse_color(color):
    """rgb()/rgba() -> #hex；其它原样返回。"""
    if not isinstance(color, str):
        return color
    if color.startswith('rgb('):
        try:
            r, g, b = [int(v.strip())
                       for v in color[4:-1].split(',')]
            return f'#{r:02x}{g:02x}{b:02x}'
        except ValueError:
            return color
    if color.startswith('rgba('):
        try:
            r, g, b, _a = [float(v.strip()) for v in color[5:-1].split(',')]
            return f'#{int(r):02x}{int(g):02x}{int(b):02x}'
        except ValueError:
            return color
    return color


def generate_heatmap_image(numeric_data, gene_ids_list, selected_columns,
                           config=None) -> str:
    """基因 x 样本热图 -> base64 PNG（带 1 小时缓存）。"""
    config = config or {}
    low_color = _parse_color(config.get('low_color', '#0000FF'))
    mid_color = _parse_color(config.get('mid_color', '#00FF00'))
    high_color = _parse_color(config.get('high_color', '#FF0000'))
    font_family = config.get('font_family', 'Arial')
    font_size = config.get('font_size', 12)
    use_log2 = config.get('use_log2', False)
    show_values = config.get('show_values', False)
    value_type = config.get('value_type', 'original')
    color_range = config.get('color_range')

    input_str = (f'{gene_ids_list}{selected_columns}{low_color}{mid_color}'
                 f'{high_color}{font_family}{font_size}{use_log2}'
                 f'{show_values}{value_type}{color_range}')
    data_hash = hashlib.md5(str(numeric_data).encode()).hexdigest()
    cache_key = make_key('expression', 'heatmap', data_hash,
                         hashlib.md5(input_str.encode()).hexdigest())
    cached = cache.get(cache_key)
    if cached:
        return cached

    df = pd.DataFrame(numeric_data, index=gene_ids_list,
                      columns=selected_columns)
    original_df = df.copy()
    if use_log2:
        df = np.log2(df + 1)
    display_df = df if (use_log2 and show_values
                        and value_type == 'log2') else original_df

    num_genes, num_tissues = len(gene_ids_list), len(selected_columns)
    fig_width = min(max(12, num_tissues * 0.8), 20)
    fig_height = min(max(5, num_genes * 0.4), 15)

    cmap = LinearSegmentedColormap.from_list(
        'custom', [low_color, mid_color, high_color], N=100)
    f, ax = plt.subplots(figsize=(fig_width, fig_height))
    plt.rcParams['font.family'] = font_family
    plt.rcParams['font.size'] = font_size

    if color_range:
        vmin, vmax = color_range
    else:
        vmin, vmax = df.values.min(), df.values.max()

    ax = sns.heatmap(
        df, cmap=cmap, vmin=vmin, vmax=vmax, xticklabels=True,
        yticklabels=True,
        cbar_kws={'label': 'Log2(FPKM+1)' if use_log2 else 'FPKM'},
        annot=display_df if show_values else False, fmt='.2f',
        linewidths=.5, ax=ax)
    ax.set_xticklabels(ax.get_xticklabels(), rotation=60, ha='right',
                       fontsize=font_size)
    ax.set_yticklabels(ax.get_yticklabels(), fontsize=font_size)
    title = 'Gene Expression Heatmap'
    if use_log2:
        title += ' (Log2 Transformed)'
    ax.set_title(title, fontsize=font_size + 2)
    plt.tight_layout()

    with io.BytesIO() as buffer:
        plt.savefig(buffer, format='png', dpi=100, bbox_inches='tight')
        buffer.seek(0)
        image_base64 = base64.b64encode(buffer.getvalue()).decode('utf-8')
    plt.close(f)

    cache.set(cache_key, image_base64, 3600)
    return image_base64


# =============================================================================
# 表达量查询
# =============================================================================
def _resolve_ids(db_id=None, gene_id: str = '', genome_id: str = '') -> list:
    """统一走 id_resolver（db_id / geneid / 版本号 / alias / 转录本）。"""
    if not db_id and not (gene_id and genome_id):
        raise ValidationError(
            'db_id or (gene_id and genome_id) are required')
    ids = id_resolver.resolve_db_ids(
        db_id=db_id, gene_id=gene_id, genome_id=genome_id)
    if not ids:
        raise NotFoundError('no gene resolved from the given input')
    return ids


def expression_heatmap(db_id=None, gene_id: str = '', genome_id: str = '',
                       tissue=None) -> dict:
    """基因表达热图数据（含图片与 Clustergrammer JSON）。"""
    db_ids = _resolve_ids(db_id, gene_id, genome_id)
    tissues = tissue.split(',') if isinstance(tissue, str) and tissue else tissue

    qs = gene_expression.objects.filter(id_id__in=db_ids)
    if tissues:
        qs = qs.filter(tissue__in=tissues)
    df = pd.DataFrame(list(qs.values('id_id', 'geneid', 'stage', 'tissue',
                                     'value')))
    if df.empty:
        raise NotFoundError('no expression data found')

    df['stage'] = df['stage'].fillna('')
    df['tissue'] = df['tissue'].fillna('Unknown')
    df['sample'] = df.apply(
        lambda row: re.sub(r'^X(\d+)', r'\1', row['stage']) + row['tissue']
        if row['stage'] else row['tissue'], axis=1)
    df['tissue_idx'] = df['tissue'].apply(tissue_sort_idx)
    df['stage_order'] = df['stage'].apply(stage_sort_key)
    df = df.sort_values(by=['tissue_idx', 'stage_order'], ascending=True)

    result = df.pivot_table(index=['id_id', 'geneid'], columns='sample',
                            values='value', aggfunc='mean').reset_index()
    result.columns.name = None
    sample_order = df['sample'].unique()
    columns = [col for col in sample_order if col in result.columns]
    result = result[['id_id', 'geneid'] + columns]

    genes_data = [{
        'gene_id': row['geneid'],
        'expression': {col: float(row[col]) if pd.notna(row[col]) else 0
                       for col in columns},
    } for _, row in result.iterrows()]

    numeric_values = result.drop(columns=['id_id', 'geneid']).values
    heatmap_image = generate_heatmap_image(
        numeric_data=numeric_values,
        gene_ids_list=result['geneid'].tolist(),
        selected_columns=result.columns[2:],
        config={'use_log2': False})

    payload = {
        'expression': result.to_dict(orient='records'),
        'genes': genes_data,
        'tissues': columns,
        'heatmap_image': heatmap_image,
    }

    if CLUSTERGRAMMER_AVAILABLE:
        try:
            net = Network()
            for _, row in result.iterrows():
                for col in columns:
                    net.add_row(row['geneid'], col,
                                float(row[col]) if pd.notna(row[col]) else 0)
            net.make_clust()
            payload['clustergrammer_data'] = net.export_net_json()
        except Exception as exc:  # noqa: BLE001 聚类失败降级为基本格式
            logger.error('Error generating Clustergrammer JSON: %s', exc)
    return payload


def regenerate_heatmap(genes, tissues, config=None) -> dict:
    """按前端传入的矩阵与配置重新渲染热图。"""
    if not genes or not tissues:
        raise ValidationError('genes and tissues are required')

    gene_ids_list, numeric_data = [], []
    for gene in genes:
        gene_id = gene.get('gene_id')
        if not gene_id:
            continue
        expression = gene.get('expression', {})
        gene_ids_list.append(gene_id)
        numeric_data.append([expression.get(t, 0) for t in tissues])

    image = generate_heatmap_image(numeric_data=numeric_data,
                                   gene_ids_list=gene_ids_list,
                                   selected_columns=tissues,
                                   config=config or {})
    return {'image': image}