"""提取实际使用的注释 ID（按来源），输出到临时目录供构建/统计复用。

提取原则（任务第五节）：
- 只提取实际使用过的去重 ID，不复制完整公共数据库；
- UniProt 从现有命中映射（best_hits / sequenceid_to_uniprot / unique_proteins_map）提取；
- InterProScan / eggNOG / UniFIRE 从实际结果文件/索引提取；
- 输出为 JSON 临时文件，便于断点恢复与统计。
"""
from __future__ import annotations

import json
import os
from collections import Counter

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


def temp_ids_dir() -> str:
    return os.path.join(settings.BASE_DIR, 'temp', 'annotation_index_ids')


def _write_json(path: str, data: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)


def _read_json(path: str) -> dict | None:
    if not os.path.exists(path):
        return None
    with open(path, 'r', encoding='utf-8') as fh:
        return json.load(fh)


def _extract_uniprot() -> dict:
    """从 UniProt 命中映射文件提取去重 accession（实际命中的 Swiss-Prot ID）。"""
    mapping_file = os.environ.get(
        'ANNOTATION_UNIPROT_MAPPING',
        '/data/wbliu/data/CottonOGD/Function/data/sequenceid_to_uniprot.txt',
    )
    if not os.path.exists(mapping_file):
        raise FileNotFoundError(
            f'UniProt 命中映射文件不存在: {mapping_file}'
            '，可通过环境变量 ANNOTATION_UNIPROT_MAPPING 指定路径'
        )
    accessions = set()
    with open(mapping_file, 'r', encoding='utf-8', errors='replace') as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            parts = line.split('\t')
            if len(parts) >= 2 and parts[1].strip():
                accessions.add(parts[1].strip())
    return {
        'source': 'uniprot',
        'type': 'accession',
        'total': len(accessions),
        'details': [],
    }


def _extract_interproscan_full() -> dict:
    """从 InterProScan 实际结果文件提取 interproscan 字典条目（含命名空间 accession 与描述）。

    结果文件（15 列）已带成员库命名空间（PF/PANTHER/CATH-Gene3D...）、成员库
    accession、成员库描述与 InterPro 整合描述（IPR id）。只提取实际命中的去重条目，
    输出到 interproscan.json 供 annotation_build_index 构建 interproscan.sqlite。

    结果文件路径通过环境变量 ANNOTATION_INTERPRO_DOMAIN_TSV 指定；未设置时跳过
    （interproscan 字典可由全量结果文件统一构建后传入）。
    """
    path = os.environ.get('ANNOTATION_INTERPRO_DOMAIN_TSV')
    if not path:
        raise FileNotFoundError(
            '未设置环境变量 ANNOTATION_INTERPRO_DOMAIN_TSV（InterProScan 结果 tsv），'
            'interproscan 字典提取跳过'
        )
    if not os.path.exists(path):
        raise FileNotFoundError(f'InterProScan 结果文件不存在: {path}')
    details = []
    seen = set()
    total = 0
    with open(path, encoding='utf-8', errors='replace') as fh:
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
                    'interproscan': True,
                    'database': database,
                    'accession': accession,
                    'ipr_id': ipr_id,
                },
            })
            total += 1
    return {
        'source': 'interproscan',
        'type': 'database:accession',
        'total': len(details),
        'details': details,
    }


def _extract_eggnog() -> dict:
    """从 eggNOG emapper 实际命中结果提取「按 OG 去重」的字典条目。

    源文件 emapper.annotations（tab 分隔）路径通过环境变量
    ANNOTATION_EGGNOG_ANNOTATIONS 指定；只读结果文件，不修改原始数据。

    去重口径：accession = 去 `@tax` 后缀的 OG id（eggNOG_OGs 中逗号分隔的每个
    OG），同一 OG 仅保留一条。emapper 的 Description / COG_category /
    Preferred_name / max_annot_lvl 是「按 query」给出的，同一 OG 在不同 query
    上可能不一致，这里按出现次数取众数（仅统计非空值）作为该 OG 的代表值。
    seed_ortholog / eggNOG_OGs 属 per-query 信息，不入字典（由 v2.extra 存储）。
    """
    path = os.environ.get('ANNOTATION_EGGNOG_ANNOTATIONS')
    if not path:
        raise FileNotFoundError(
            '未设置环境变量 ANNOTATION_EGGNOG_ANNOTATIONS（emapper.annotations 结果文件），'
            'eggNOG 字典提取跳过'
        )
    if not os.path.exists(path):
        raise FileNotFoundError(f'eggNOG emapper 结果文件不存在: {path}')

    def _clean(value: str) -> str:
        text = (value or '').strip()
        return '' if text in ('', '-', 'nan', 'NaN') else text

    fields = ('description', 'COG_category', 'Preferred_name', 'max_annot_lvl')
    # og_id -> {字段: Counter(值 -> 出现次数)}
    agg: dict[str, dict[str, Counter]] = {}
    with open(path, encoding='utf-8', errors='replace') as fh:
        for line in fh:
            if not line or line.startswith('#'):
                continue  # 文件头注释 + #query 表头
            row = line.rstrip('\n').split('\t')
            if len(row) < 9 or row[0].strip().lstrip('#') == 'query':
                continue
            og_raw = _clean(row[4])
            if not og_raw:
                continue
            values = {
                'max_annot_lvl': _clean(row[5]),
                'COG_category': _clean(row[6]),
                'description': _clean(row[7]),
                'Preferred_name': _clean(row[8]),
            }
            for og_full in og_raw.split(','):
                og_id = og_full.strip().split('@')[0].strip()
                if not og_id:
                    continue
                slot = agg.get(og_id)
                if slot is None:
                    slot = agg[og_id] = {f: Counter() for f in fields}
                for f in fields:
                    if values[f]:
                        slot[f][values[f]] += 1

    details = []
    for og_id, slot in agg.items():
        def top(field: str) -> str:
            counter = slot[field]
            return counter.most_common(1)[0][0] if counter else ''

        description = top('description')
        preferred = top('Preferred_name')
        metadata = {
            'max_annot_lvl': top('max_annot_lvl'),
            'COG_category': top('COG_category'),
            'Preferred_name': preferred,
        }
        metadata = {k: v for k, v in metadata.items() if v}
        details.append({
            'accession': og_id,
            'name': preferred or description,
            'description': description,
            'category': 'eggnog',
            'metadata': metadata,
        })
    return {
        'source': 'eggnog',
        'type': 'og_id',
        'total': len(details),
        'details': details,
    }


def _extract_unifire() -> dict:
    """从 UniFIRE 实际命中规则提取去重规则 ID。

    来源已迁移至 gene_annotation_v2（annotation_entry 条目）+ SQLite 字典。
    现不再从 MySQL 旧表读取；如需重建 UniFIRE 去重 ID，请直接从
    temp/annotation_index_ids/unifire.json 构建（若存在）。
    """
    path = temp_ids_dir()
    unifire_file = os.path.join(path, 'unifire.json')
    if os.path.exists(unifire_file):
        cached = _read_json(unifire_file)
        if cached and not cached.get('error'):
            return cached
    return {
        'source': 'unifire',
        'type': 'rule_id',
        'total': 0,
        'details': [],
    }


EXTRACTORS = {
    'uniprot': _extract_uniprot,
    'interproscan': _extract_interproscan_full,
    'eggnog': _extract_eggnog,
    'unifire': _extract_unifire,
}


class Command(BaseCommand):
    help = '提取实际使用的注释 ID（按来源去重），输出 JSON 供构建/统计复用。'

    def add_arguments(self, parser):
        parser.add_argument(
            '--source', '-s',
            help='仅提取指定来源（uniprot/interproscan/eggnog/unifire）',
        )
        parser.add_argument(
            '--force', action='store_true',
            help='覆盖已有提取结果（默认跳过已有文件，支持断点恢复）',
        )

    def handle(self, *args, **options):
        ids_dir = temp_ids_dir()
        os.makedirs(ids_dir, exist_ok=True)

        sources = ['uniprot', 'interproscan', 'eggnog', 'unifire']
        if options['source']:
            source = options['source'].lower()
            if source not in sources:
                raise CommandError(
                    f'未知来源: {options["source"]}，可选: {", ".join(sources)}'
                )
            sources = [source]

        result = {}
        failed = []
        for source in sources:
            extractor = EXTRACTORS.get(source)
            if extractor is None:
                self.stderr.write(self.style.ERROR(
                    f'[skip] {source}: 无对应提取程序'
                ))
                continue
            ids_file = os.path.join(ids_dir, f'{source}.json')
            if not options['force'] and os.path.exists(ids_file):
                cached = _read_json(ids_file)
                if cached and not cached.get('error'):
                    result[source] = cached
                    self.stdout.write(
                        f'[skip] {source}: 已有提取结果 {ids_file}'
                    )
                    continue
            try:
                data = extractor()
                data.setdefault('source', source)
                _write_json(ids_file, data)
                result[source] = data
                self.stdout.write(
                    f'[extract] {source}: {data.get("total", 0)} 条去重ID -> {ids_file}'
                )
            except Exception as exc:
                failed.append(source)
                result[source] = {'source': source, 'error': str(exc)}
                self.stderr.write(self.style.ERROR(
                    f'[error] {source} 提取失败: {exc}'
                ))

        report = {
            'extracted_at': __import__('datetime').datetime.now().isoformat(),
            'ids_dir': ids_dir,
            'sources': result,
            'failed': failed,
        }
        _write_json(os.path.join(ids_dir, 'extract_report.json'), report)
        summary = {
            k: v.get('total', v.get('error', ''))
            for k, v in result.items()
        }
        self.stdout.write(f'[extract] 完成: {json.dumps(summary, ensure_ascii=False)}')
        if failed:
            self.stderr.write(self.style.ERROR(f'失败来源: {failed}'))
            return 1
        return 0
