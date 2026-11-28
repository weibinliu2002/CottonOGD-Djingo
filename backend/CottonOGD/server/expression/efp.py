"""EFP（电子荧光伪彩图）渲染服务（纯数据/分析层，无 HTTP 依赖）。

收敛 views/expression_EFP.py。渲染策略：底图为多器官棉株插画；每个器官
多边形先铺白底再填高不透明度表达色；大面积区域叠加数值标签；颜色按
log10 分位数归一化。
"""
from __future__ import annotations

import base64
import json
import logging
import math
import os
from io import BytesIO

import numpy as np
from django.conf import settings
from matplotlib.colors import LinearSegmentedColormap
from PIL import Image, ImageDraw, ImageFont

from CottonOGD.common.errors import NotFoundError, ValidationError
from CottonOGD.models import gene_expression

logger = logging.getLogger(__name__)

FILL_ALPHA = 235
VALUE_LABEL_MIN_AREA = 6000
NAME_LABEL_MIN_AREA_RATIO = 1.0

DEFAULT_GENOME = 'G.hirsutumAD1_Jin668_HAU_v1T2T'
DEFAULT_COLORS = ('#0000FF', '#00FF00', '#FF0000')

REGION_ALIASES = {
    'fiber': 'fibers', 'fibers': 'fibers',
    'ovule': 'ovules', 'ovules': 'ovules',
    'phloem': 'pholem', 'pholem': 'pholem',
    'cotyledon': 'cotyledon',
}

_COLORMAP_CACHE = {}


def _get_colormap(low_color, mid_color, high_color):
    key = (low_color, mid_color, high_color)
    if key not in _COLORMAP_CACHE:
        _COLORMAP_CACHE[key] = LinearSegmentedColormap.from_list(
            'efp', [low_color, mid_color, high_color], N=256)
    return _COLORMAP_CACHE[key]


def _build_expression_map(gene_data) -> dict:
    """stage_tissue -> 表达值列表（键统一小写）。"""
    mapping = {}
    for item in gene_data:
        stage = (item.stage or '').strip()
        tissue = (item.tissue or '').strip()
        if not stage and not tissue:
            continue
        keys = set()
        keys.add(f'{stage}_{tissue}'.lower() if stage and tissue
                 else (stage or tissue).lower())
        if stage and tissue:
            keys.add(f'{stage}{tissue}'.lower())
            keys.add(tissue.lower())
        for key in keys:
            mapping.setdefault(key, []).append(item.value)
    return mapping


def _load_regions_config() -> dict:
    path = os.path.join(settings.BASE_DIR, 'static', 'ccc.json')
    if not os.path.exists(path):
        raise NotFoundError('EFP regions config not found')
    with open(path, 'r', encoding='utf-8') as f:
        return json.load(f)


def _load_base_image() -> Image.Image:
    path = os.path.join(settings.BASE_DIR, 'static', 'images', 'egg.jpg')
    if not os.path.exists(path):
        raise NotFoundError('EFP base image not found')
    return Image.open(path).convert('RGBA')


def _find_region_values(region_name, stage_tissue_map) -> list:
    """精确 -> 别名 -> 模糊包含。"""
    key = region_name.lower()
    if key in stage_tissue_map:
        return stage_tissue_map[key]
    tissue_key = REGION_ALIASES.get(key, key)
    if tissue_key in stage_tissue_map:
        return stage_tissue_map[tissue_key]
    values = []
    for k, v in stage_tissue_map.items():
        if tissue_key in k or k in tissue_key:
            values.extend(v)
    return values


def _process_regions(regions_config, stage_tissue_map):
    regions_info, values = [], []
    for region in regions_config['regions']:
        region_name = region['name']
        polygon = region.get('polygon', [])
        if not polygon:
            regions_info.append({'name': region_name,
                                 'value': 'No Polygon', 'polygon': []})
            continue
        try:
            polygon = [(int(x), int(y)) for x, y in polygon]
        except (ValueError, TypeError) as exc:
            logger.error('Invalid polygon for %s: %s', region_name, exc)
            regions_info.append({'name': region_name,
                                 'value': 'Invalid Polygon', 'polygon': []})
            continue

        region_values = _find_region_values(region_name, stage_tissue_map)
        if region_values:
            value = sum(region_values) / len(region_values)
            if not math.isnan(value):
                values.append(value)
                regions_info.append({'name': region_name, 'value': value,
                                     'polygon': polygon, 'has_data': True})
                continue
        regions_info.append({'name': region_name, 'value': 'NA',
                             'polygon': polygon, 'has_data': False})
    return regions_info, values


def _calculate_value_range(values):
    """log10 缩放范围（5%-95% 分位数抗异常值）。"""
    if not values:
        return 0, 10, 0, 1
    log_values = np.log10(np.array(values) + 1)
    min_log = np.percentile(log_values, 5)
    max_log = np.percentile(log_values, 95)
    if max_log - min_log < 0.1:
        mean_log = (min_log + max_log) / 2
        min_log, max_log = mean_log - 0.05, mean_log + 0.05
    return 10 ** min_log - 1, 10 ** max_log - 1, min_log, max_log


def _polygon_area(polygon) -> float:
    n = len(polygon)
    if n < 3:
        return 0
    area = 0
    for i in range(n):
        x1, y1 = polygon[i]
        x2, y2 = polygon[(i + 1) % n]
        area += x1 * y2 - x2 * y1
    return abs(area) / 2


def _polygon_centroid(polygon):
    n = len(polygon)
    if n == 0:
        return (0, 0)
    return (int(sum(p[0] for p in polygon) / n),
            int(sum(p[1] for p in polygon) / n))


def _normalized_value(value, min_log, max_log) -> float:
    log_value = math.log10(value + 1)
    if max_log > min_log:
        return max(0.0, min(1.0, (log_value - min_log) / (max_log - min_log)))
    return 0.5


def _value_color(normalized, cmap):
    r, g, b, _ = cmap(normalized)
    return (int(r * 255), int(g * 255), int(b * 255))


def _load_font(size):
    try:
        return ImageFont.truetype('arial.ttf', size)
    except OSError:
        return ImageFont.load_default()


def _draw_heatmap(base_image, regions_info, min_log, max_log,
                  low_color, mid_color, high_color):
    image = base_image.copy()
    draw = ImageDraw.Draw(image, 'RGBA')
    cmap = _get_colormap(low_color, mid_color, high_color)

    name_area = {}
    for region in regions_info:
        if region.get('has_data'):
            area = _polygon_area(region['polygon'])
            if area > name_area.get(region['name'], 0):
                name_area[region['name']] = area

    label_font = _load_font(22)
    value_font = _load_font(20)

    for region in regions_info:
        polygon = region['polygon']
        if not polygon:
            continue
        if not region.get('has_data'):
            draw.polygon(polygon, fill=(238, 238, 238, FILL_ALPHA))
            draw.line(polygon + [polygon[0]], fill=(150, 150, 150, 255),
                      width=3, joint='curve')
            continue

        value = region['value']
        normalized = _normalized_value(value, min_log, max_log)
        color = _value_color(normalized, cmap)
        draw.polygon(polygon, fill=(255, 255, 255, 255))
        draw.polygon(polygon, fill=color + (FILL_ALPHA,))
        draw.line(polygon + [polygon[0]], fill=(45, 45, 45, 255),
                  width=3, joint='curve')
        region['color'] = color
        region['normalized'] = round(float(normalized), 4)

        area = _polygon_area(polygon)
        if area >= VALUE_LABEL_MIN_AREA:
            cx, cy = _polygon_centroid(polygon)
            display = region['name'].replace('_', ' ')
            show_name = area >= name_area[region['name']] * \
                NAME_LABEL_MIN_AREA_RATIO
            text = f'{display}\n{value:.2f}' if show_name else f'{value:.2f}'
            draw.text((cx, cy), text, fill=(20, 20, 20, 255), font=value_font,
                      anchor='mm', align='center', stroke_width=2,
                      stroke_fill=(255, 255, 255, 255))
            _ = label_font
    return image


def _image_to_base64(image) -> str:
    with BytesIO() as buffer:
        image.save(buffer, format='PNG')
        return base64.b64encode(buffer.getvalue()).decode()


def add_colorbar(draw, image_width, image_height, min_val, max_val,
                 low_color, mid_color, high_color):
    cmap = _get_colormap(low_color, mid_color, high_color)
    bar_width, bar_height, margin = 30, 240, 20
    bar_x = image_width - margin - bar_width - 60
    bar_y = int(image_height * 0.30)

    panel = [(bar_x - 14, bar_y - 44),
             (bar_x + bar_width + 92, bar_y + bar_height + 14)]
    draw.rounded_rectangle(panel, radius=10, fill=(255, 255, 255, 215),
                           outline=(120, 120, 120, 255), width=2)

    for i in range(bar_height):
        normalized = i / bar_height
        color = _value_color(normalized, cmap) + (255,)
        y_pos = bar_y + bar_height - i
        draw.line([(bar_x, y_pos), (bar_x + bar_width, y_pos)],
                  fill=color, width=1)
    draw.rectangle([(bar_x, bar_y), (bar_x + bar_width, bar_y + bar_height)],
                   outline='black', width=2)

    font = _load_font(16)
    title_font = _load_font(17)

    def fmt(v):
        return f'{v:.2f}' if v < 10 else f'{v:.1f}'

    draw.text((bar_x + bar_width + 8, bar_y + bar_height - 8), fmt(min_val),
              fill='black', font=font, anchor='lm')
    draw.text((bar_x + bar_width + 8, bar_y), fmt(max_val), fill='black',
              font=font, anchor='lm')
    mid_val = 10 ** ((math.log10(min_val + 1) + math.log10(max_val + 1)) / 2) - 1
    draw.text((bar_x + bar_width + 8, bar_y + bar_height // 2), fmt(mid_val),
              fill='black', font=font, anchor='lm')
    draw.text((bar_x - 8, bar_y - 36), 'Expression', fill='black',
              font=title_font, anchor='lm')
    draw.text((bar_x - 8, bar_y - 16), '(log scale)', fill=(90, 90, 90),
              font=font, anchor='lm')


def add_gene_info(draw, image_width, image_height, gene_id, valid_count,
                  total_count):
    font = _load_font(26)
    small_font = _load_font(16)
    title = f'Gene: {gene_id}'
    bbox = draw.textbbox((0, 0), title, font=font)
    draw.text(((image_width - (bbox[2] - bbox[0])) // 2, 12), title,
              fill='black', font=font,
              stroke_width=1, stroke_fill=(255, 255, 255, 180))
    draw.text((20, image_height - 30),
              f'Valid: {valid_count}/{total_count} | Gray: NA',
              fill=(90, 90, 90), font=small_font)


def render_efp(gene_id: str, genome_id: str = '',
               low_color: str = DEFAULT_COLORS[0],
               mid_color: str = DEFAULT_COLORS[1],
               high_color: str = DEFAULT_COLORS[2]) -> dict:
    """生成 EFP 伪彩图。"""
    gene_id = str(gene_id or '').strip()
    if not gene_id:
        raise ValidationError('gene_id is required')
    genome_id = str(genome_id or DEFAULT_GENOME).strip()
    logger.info('EFP: gene_id=%s genome=%s colors=(%s,%s,%s)', gene_id,
                genome_id, low_color, mid_color, high_color)

    gene_data = list(gene_expression.objects.filter(geneid=gene_id,
                                                    genome=genome_id))
    if not gene_data:
        raise NotFoundError(
            f'gene "{gene_id}" not found in genome "{genome_id}"')

    stage_tissue_map = _build_expression_map(gene_data)
    regions_config = _load_regions_config()
    base_image = _load_base_image()
    regions_info, values = _process_regions(regions_config, stage_tissue_map)
    min_val, max_val, min_log, max_log = _calculate_value_range(values)

    image = _draw_heatmap(base_image, regions_info, min_log, max_log,
                          low_color, mid_color, high_color)
    draw = ImageDraw.Draw(image, 'RGBA')
    add_colorbar(draw, image.width, image.height, min_val, max_val,
                 low_color, mid_color, high_color)
    add_gene_info(draw, image.width, image.height, gene_id, len(values),
                  len(regions_config['regions']))

    return {
        'image': f'data:image/png;base64,{_image_to_base64(image)}',
        'regions_info': regions_info,
        'image_width': image.width,
        'image_height': image.height,
        'gene_id': gene_id,
        'genome_id': genome_id,
        'min_value': float(min_val),
        'max_value': float(max_val),
        'valid_regions': len(values),
        'total_regions': len(regions_config['regions']),
        'drawing_method': 'PIL',
    }