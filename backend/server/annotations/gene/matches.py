"""基因级 InterProScan 匹配只读查询接口（纯只读，不改分析流程、不重新运行注释程序）。

映射链路与统一注释导入脚本一致：gene_id -> db_id（genemaster）-> internal_id
（SequenceIDs.txt）-> protein accession（intrtproscan_mapped.tsv）-> inspr6.tsv
原始匹配行（流式读取）。数据来自现有映射文件与 InterProScan 结果产物，
保留真实 Start/Stop、Analysis 具体库名、签名/InterPro accession 与描述、GO/Pathway。

不落库、不修改分析产物、不重跑注释程序；无匹配时返回 found=False（正常状态，不报错）。
"""

from __future__ import annotations

import csv
import os
from typing import Any, Dict, List

from CottonOGD.common.errors import InvalidValueError

# 映射文件路径（只读数据，与统一注释导入链路一致）
SEQUENCE_IDS_PATH = '/data/web/CottonOGD/OGD/backend/data/annotation_db/id_cov/SequenceIDs.txt'
INTRPROSCAN_MAPPED_PATH = '/data/web/CottonOGD/OGD/backend/temp/annotation_index_ids/intrtproscan_mapped.tsv'

# inspr6.tsv 列索引（标准 15 列，与 functional.parse_interproscan_tsv 列顺序一致）
TSV_COL_INDEX = {
    'record_index': 0,
    'md5': 1,
    'sequence_length': 2,
    'analysis': 3,
    'signature_accession': 4,
    'signature_description': 5,
    'start': 6,
    'stop': 7,
    'score': 8,
    'status': 9,
    'date': 10,
    'interpro_accession': 11,
    'interpro_description': 12,
    'go_annotations': 13,
    'pathway_annotations': 14,
}


def get_gene_interproscan_matches(gene_id: str) -> Dict[str, Any]:
    """查询单个基因（gene_id）的 InterProScan 全部匹配（逐行保留原始证据）。

    - 映射链路：gene_id -> db_id（genemaster）-> internal_id（SequenceIDs.txt）->
      protein accession（intrtproscan_mapped.tsv），与统一注释导入链路一致；
    - 匹配数据来自 inspr6.tsv 流式读取，保留真实 Start/Stop、Analysis 具体库名、
      签名 accession/描述、InterPro accession/描述、GO/Pathway 等原始字段；
    - 不去重（与 InterproscanMatch 落库语义一致），保留同一蛋白全部匹配；
    - 无匹配时返回 found=False + 空列表，不报错（数据缺失属正常状态）。

    Args:
        gene_id: 基因详情页查询对象（geneid/基因 ID）。

    Returns:
        {gene_id, found, db_id, protein_accessions, matches, total_matches, source, missing_reason?}
    """
    key = (gene_id or '').strip()
    if not key:
        raise InvalidValueError('gene_id is required')

    # 1. 获取基因对应的 db_id（genemaster 反查 geneid -> db_id）
    try:
        from CottonOGD.models import GeneMaster
        gene_master = GeneMaster.objects.filter(id=key).first()
        if gene_master is None:
            return {
                'gene_id': key,
                'found': False,
                'db_id': '',
                'protein_accessions': [],
                'matches': [],
                'total_matches': 0,
                'missing_reason': 'NO_GENE',
                'source': 'interproscan_gene_level',
            }
        db_id = gene_master.id
    except Exception:
        # 极端情况下 ORM 查询失败时，返回缺失状态（不中断页面）
        return {
            'gene_id': key,
            'found': False,
            'db_id': '',
            'protein_accessions': [],
            'matches': [],
            'total_matches': 0,
            'missing_reason': 'GENE_LINK_FAILED',
            'source': 'interproscan_gene_level',
        }

    # 2. db_id -> internal_id（SequenceIDs.txt：internal_id: protein_id，protein 去版本后缀匹配）
    internal_ids: List[str] = []
    if not os.path.exists(SEQUENCE_IDS_PATH):
        return {
            'gene_id': key,
            'found': False,
            'db_id': str(db_id),
            'protein_accessions': [],
            'matches': [],
            'total_matches': 0,
            'missing_reason': 'NO_SEQUENCE_IDS',
            'source': 'interproscan_gene_level',
        }
    with open(SEQUENCE_IDS_PATH, 'r', encoding='utf-8') as f:
        for line in f:
            if ': ' not in line:
                continue
            internal, protein = line.rstrip('\n').split(': ', 1)
            if not internal or not protein:
                continue
            if protein == key or protein_to_base(protein) == key:
                internal_ids.append(internal)
    if not internal_ids:
        return {
            'gene_id': key,
            'found': False,
            'db_id': str(db_id),
            'protein_accessions': [],
            'matches': [],
            'total_matches': 0,
            'missing_reason': 'NO_INTERNAL_ID',
            'source': 'interproscan_gene_level',
        }

    # 3. internal_id -> protein accession（intrtproscan_mapped.tsv，mapped = protein_accession）
    protein_accessions: List[str] = []
    if not os.path.exists(INTRPROSCAN_MAPPED_PATH):
        return {
            'gene_id': key,
            'found': False,
            'db_id': str(db_id),
            'protein_accessions': [],
            'matches': [],
            'total_matches': 0,
            'missing_reason': 'NO_INTRPROSCAN_MAPPED',
            'source': 'interproscan_gene_level',
        }
    with open(INTRPROSCAN_MAPPED_PATH, 'r', encoding='utf-8') as f:
        reader = csv.reader(f, delimiter='\t')
        next(reader, None)  # 跳表头
        for row in reader:
            if len(row) < 7:
                continue
            record_index, source, original_id, unique_id, representative_id, sha256, mapped = row
            if original_id in internal_ids and mapped and mapped not in protein_accessions:
                protein_accessions.append(mapped)
    if not protein_accessions:
        return {
            'gene_id': key,
            'found': False,
            'db_id': str(db_id),
            'protein_accessions': [],
            'matches': [],
            'total_matches': 0,
            'missing_reason': 'NO_PROTEIN_ACCESSION',
            'source': 'interproscan_gene_level',
        }

    # 4. 流式读取 inspr6.tsv，提取该蛋白所有匹配行（保留原始证据，不去重）
    matches: List[Dict[str, Any]] = []
    for accession in protein_accessions:
        matches.extend(_stream_inspr6_tsv(accession))

    return {
        'gene_id': key,
        'found': True,
        'db_id': str(db_id),
        'protein_accessions': protein_accessions,
        'matches': matches,
        'total_matches': len(matches),
        'source': 'interproscan_gene_level',
    }


def protein_to_base(protein_id: str) -> str:
    """蛋白 ID 去最后一个版本后缀（取最后一个 .数字 后缀）。"""
    if '.' in protein_id:
        base, suffix = protein_id.rsplit('.', 1)
        if suffix.isdigit():
            return base
    return protein_id


def _stream_inspr6_tsv(accession: str) -> List[Dict[str, Any]]:
    """流式读取 inspr6.tsv，返回指定蛋白 accession 的全部匹配行。

    只读原始 TSV，不修改分析产物；保留真实 Start/Stop 坐标与各来源证据。
    """
    base_dir = os.environ.get(
        'FUNCTIONAL_ANNOTATION_ROOT',
        '/data/web/CottonOGD/OGD/backend/WorkFile/results/genome')
    candidates = [
        os.path.join(base_dir, 'interproscan', 'inspr6.tsv'),
        os.path.join(base_dir, '..', '..', '..', 'WorkFile', 'debug',
                     'interproscan', 'inspr6.tsv'),
    ]
    tsv_path = next((p for p in candidates if os.path.exists(p)), None)
    if tsv_path is None:
        return []

    matches: List[Dict[str, Any]] = []
    with open(tsv_path, 'r', encoding='utf-8', errors='replace') as f:
        reader = csv.reader(f, delimiter='\t')
        for row in reader:
            if len(row) < len(TSV_COL_INDEX):
                continue
            record_index = row[TSV_COL_INDEX['record_index']].strip()
            if record_index != accession:
                continue
            def _num(field: str):
                value = row[TSV_COL_INDEX[field]].strip()
                return int(value) if value.isdigit() else None
            matches.append({
                'protein_accession': accession,
                'md5': row[TSV_COL_INDEX['md5']].strip(),
                'sequence_length': row[TSV_COL_INDEX['sequence_length']].strip(),
                'analysis': row[TSV_COL_INDEX['analysis']].strip(),
                'signature_accession': row[TSV_COL_INDEX['signature_accession']].strip(),
                'signature_description': row[TSV_COL_INDEX['signature_description']].strip(),
                'start': _num('start'),
                'stop': _num('stop'),
                'score': row[TSV_COL_INDEX['score']].strip() or None,
                'status': row[TSV_COL_INDEX['status']].strip(),
                'date': row[TSV_COL_INDEX['date']].strip(),
                'interpro_accession': row[TSV_COL_INDEX['interpro_accession']].strip(),
                'interpro_description': row[TSV_COL_INDEX['interpro_description']].strip(),
                'go_annotations': row[TSV_COL_INDEX['go_annotations']].strip(),
                'pathway_annotations': row[TSV_COL_INDEX['pathway_annotations']].strip(),
            })
    return matches
