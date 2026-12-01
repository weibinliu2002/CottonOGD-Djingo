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


def _extract_interproscan() -> dict:
    """从 InterProScan 实际命中结果提取 (database_name, accession) 去重列表。

    从 annotation_detail（旧表，作为已入库命中记录）提取实际使用过的
    结构域数据库命名空间 accession；源数据库字典描述在构建阶段从
    interproscan6/data 对应成员库提取。
    """
    from CottonOGD.models import AnnotationDetail
    from django.db import connection
    details = []
    seen = set()
    with connection.cursor() as cursor:
        cursor.execute(
            '''SELECT source_id, annotation_id, COUNT(*) FROM annotation_detail
               GROUP BY source_id, annotation_id'''
        )
        rows = cursor.fetchall()
    source_name_map = _source_name_map()
    for source_id, annotation_id, count in rows:
        name = source_name_map.get(source_id, f'source_{source_id}')
        key = f'{name}:{annotation_id}'
        if key in seen:
            continue
        seen.add(key)
        details.append({
            'database_name': name,
            'accession': annotation_id,
            'count': count,
        })
    return {
        'source': 'interproscan',
        'type': 'database:accession',
        'total': len(details),
        'details': details,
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
    """从 eggNOG emapper 实际命中结果提取去重注释（OG ID 为 accession）。

    源文件（emapper.annotations，列：query/seed_ortholog/evalue/score/
    eggNOG_OGs/Description ...）路径通过环境变量
    ANNOTATION_EGGNOG_ANNOTATIONS 指定；未设置时跳过（eggNOG 字典可由全量
    结果文件统一构建后传入）。只读结果文件，不修改原始注释数据。
    """
    path = os.environ.get('ANNOTATION_EGGNOG_ANNOTATIONS')
    if not path:
        raise FileNotFoundError(
            '未设置环境变量 ANNOTATION_EGGNOG_ANNOTATIONS（emapper.annotations 结果文件），'
            'eggNOG 字典提取跳过'
        )
    if not os.path.exists(path):
        raise FileNotFoundError(f'eggNOG emapper 结果文件不存在: {path}')
    details = []
    seen = set()
    total = 0
    with open(path, encoding='utf-8', errors='replace') as fh:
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
            og_id = og.split('@')[0] if og and '@' in og else og or ''
            description = row[7] if len(row) > 7 and row[7] and row[7] != '-' else ''
            if not og_id:
                continue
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
    return {
        'source': 'eggnog',
        'type': 'og_id',
        'total': len(details),
        'details': details,
    }


def _extract_unifire() -> dict:
    """从 UniFIRE 实际命中规则（annotation_detail）提取去重规则 ID。

    UniFIRE 命中记录的 annotation_id 形如 UniRule URxxxx / PIRSR PiRSRxxxx；
    规则描述在构建阶段从 unifire/data/urml 规则 XML 提取。
    """
    from django.db import connection
    details = []
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT annotation_id, COUNT(*) FROM annotation_detail\n"
            "               WHERE annotation_id LIKE 'UR%' OR annotation_id LIKE 'PIRSR%'\n"
            "               GROUP BY annotation_id"
        )
        rows = cursor.fetchall()
    for rule_id, count in rows:
        details.append({'accession': rule_id, 'count': count})
    return {
        'source': 'unifire',
        'type': 'rule_id',
        'total': len(details),
        'details': details,
    }


def _source_name_map() -> dict:
    from CottonOGD.models import AnnotationSource
    return {s.id: s.name for s in AnnotationSource.objects.all()}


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
