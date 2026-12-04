#!/usr/bin/env python3
"""统一注释导入脚本：uniprot + interproscan(domain) + eggnog 三来源，共享同一套内联关联结构。

【边界说明 / 仅限旧全局数据】
本脚本只服务**旧全局布局**的一次性导入：SequenceIDs.txt 内部ID映射、
uniprot best_hits.m8 + unique_proteins_map.txt、全局 inspr6.tsv、
全局 eggnog.emapper.annotations。新数据（WorkFile 单基因组产物）一律走
`import_functional_annotation.py` -> `server/annotations/functional.py`，
不要用本脚本。eggNOG 的 best-OG 选择规则复用 functional._pick_eggnog_og，
与现行导入保持一致（一基因一最佳 OG）。

统一结构（与 uniprot 现有 gene_annotation_v2 一致）：
- annotation_entry：source + accession 唯一（公共注释实体）
- gene_annotation_v2：gene_id（genemaster.id）+ annotation_entry_id + source_id + 证据字段（evalue/score/hit_rank/extra）

映射规则（三来源通用，基于 genemaster.geneid -> genemaster.id）：
- InterProScan query = 内部ID；SequenceIDs.txt 内部ID -> 原始蛋白ID -> 去版本后缀 -> genemaster.geneid -> genemaster.id；accession 取 tsv 第5列（保留 PF/G3DSA 等成员库命名空间）
- eggNOG query = 原始蛋白ID（如 Ghir_A01G013020.1）；去版本后缀 -> genemaster.id；accession 取 eggNOG OG id（去 @tax 后缀）
- uniprot query = 原始蛋白ID（经 best_hits + unique_proteins_map 扩展）；去版本后缀 -> genemaster.id；accession 取 UniProt ID

特性：
- 指定 --genome（逗号分隔 genome name，如 G.hirsutumAD1_TM-1_HAU_v1.1）时只导入该基因组
- 未指定 --genome 时：一次性加载全部 genemaster + SequenceIDs，再分基因组逐个导入，避免一次性装入全部 1600 万基因导致 IN 子句超时
- 幂等：同 (gene_id, source_id, accession) 只插入一次，重复运行安全
"""
import django, os, sys, json, argparse, time
from collections import defaultdict

os.environ['DJANGO_SETTINGS_MODULE'] = 'mysite.settings'
sys.path.insert(0, '/data/web/CottonOGD/OGD/backend')
django.setup()

from django.db import connection, OperationalError, InterfaceError

# 连接级错误（断连/游标失效）：捕获后重连重试
_CONN_ERRORS = (OperationalError, InterfaceError)


def parse_args():
    p = argparse.ArgumentParser(description='统一导入 uniprot/interproscan/eggnog 注释到 gene_annotation_v2')
    p.add_argument('--sequence-ids',
                   default='/data/wbliu/data/CottonOGD/Function2/SequenceIDs.txt')
    p.add_argument('--uniprot-best-hits',
                   default='/data/wbliu/data/CottonOGD/Function/uniprot/best_hits.m8')
    p.add_argument('--unique-map',
                   default='/data/wbliu/data/CottonOGD/Function/data/unique_proteins_map.txt')
    p.add_argument('--interpro-file',
                   default='/data/web/CottonOGD/OGD/backend/data/annotation_db/intrtproscan/inspr6.tsv')
    p.add_argument('--eggnog-dir',
                   default='/data/web/CottonOGD/OGD/backend/data/annotation_db/eggnog')
    p.add_argument('--genome', default=None,
                   help='指定基因组（逗号分隔 genome name），默认全部基因组')
    return p.parse_args()


args = parse_args()
GENOME_NAMES = args.genome.split(',') if args.genome else None  # None = 全部


def protein_to_geneid(protein_id: str) -> str:
    """Ghir_A01G013020.1 -> Ghir_A01G013020（去最后一个 .版本后缀）。"""
    if '.' in protein_id:
        base, suffix = protein_id.rsplit('.', 1)
        if suffix.isdigit():
            return base
    return protein_id


# ===========================================================================
# 核心映射构建（一次性全量加载）
# ===========================================================================
def build_all_core_maps():
    """一次性加载全部 genemaster + SequenceIDs，返回全量映射：
    - geneid_to_dbid: {geneid: dbid}
    - internal_to_dbids: {internal_id: set(dbid...)}
    - geneid_to_genome: {geneid: genome_name}
    """
    print('一次性加载全部 genemaster...')
    with connection.cursor() as c:
        c.execute('SELECT gm.id, gm.geneid, s.name FROM genemaster gm '
                  'JOIN species s ON s.id = gm.genome_id')
        rows = c.fetchall()
    geneid_to_dbid = {}
    geneid_to_genome = {}
    for dbid, geneid, genome_id in rows:
        geneid_to_dbid[geneid] = dbid
        geneid_to_genome[geneid] = genome_id
    print(f'  全部基因数: {len(geneid_to_dbid)}')

    # 反向索引：genome_name -> [geneid...]（用于按基因组快速裁剪，避免全表扫描）
    genome_to_geneids = defaultdict(list)
    for geneid, genome_id in geneid_to_genome.items():
        genome_to_geneids[genome_id].append(geneid)

    print('一次性读取 SequenceIDs.txt（1740 万行左右）...')
    internal_to_dbids_all = defaultdict(set)
    dbid_to_internals_all = defaultdict(set)   # dbid -> 内部ID 集合（反向索引，供按基因组裁剪用）
    seq_count = 0
    with open(args.sequence_ids, encoding='utf-8', errors='replace') as f:
        for line in f:
            if ': ' not in line:
                continue
            internal, protein = line.rstrip('\n').split(': ', 1)
            internal = internal.strip()
            protein = protein.strip()
            if not internal or not protein:
                continue
            seq_count += 1
            geneid = protein_to_geneid(protein)
            dbid = geneid_to_dbid.get(geneid)
            if dbid:
                internal_to_dbids_all[internal].add(dbid)
                dbid_to_internals_all[dbid].add(internal)
    print(f'  SequenceIDs 总行: {seq_count}')
    print(f'  可解析到基因的内部ID: {len(internal_to_dbids_all)}')

    return geneid_to_dbid, dict(internal_to_dbids_all), dict(dbid_to_internals_all), geneid_to_genome, dict(genome_to_geneids)


# ===========================================================================
# 按基因组裁剪子集映射（避免在每个基因组重读大文件，也避免全表扫描）
# ===========================================================================
def crop_for_genome(geneid_to_dbid_all, internal_to_dbids_all, dbid_to_internals_all,
                    genome_to_geneids, genome_name):
    """裁剪出属于指定基因组的子集映射（O(该基因组基因数)，不扫描全部基因）。"""
    target_geneids = genome_to_geneids.get(genome_name, [])
    target_dbids = {geneid_to_dbid_all[g] for g in target_geneids}
    geneid_to_dbid = {g: geneid_to_dbid_all[g] for g in target_geneids}

    # 只取该基因组 dbid 对应的内部ID，再反查内部ID->dbid 映射（全表已加载，这里只建索引子集）
    internal_to_dbids = {}
    related_internals = set()
    for dbid in target_dbids:
        related_internals.update(dbid_to_internals_all.get(dbid, ()))
    for internal in related_internals:
        keep = internal_to_dbids_all[internal] & target_dbids
        if keep:
            internal_to_dbids[internal] = keep
    return geneid_to_dbid, internal_to_dbids


# ===========================================================================
# 通用写入逻辑（annotation_entry + gene_annotation_v2）
# ===========================================================================
_MAX_RETRY = 4


def _reconnect():
    """断连后关闭连接，下次取 cursor 时 Django 自动重连。"""
    try:
        connection.close()
    except Exception:
        pass


def _with_retry(do):
    """执行 do()；命中连接级错误时重连并重试（最多 _MAX_RETRY 次）。"""
    for attempt in range(_MAX_RETRY):
        try:
            return do()
        except _CONN_ERRORS:
            _reconnect()
            if attempt == _MAX_RETRY - 1:
                raise
            time.sleep(3)


def _fetch_existing_pairs(source_id, gene_ids):
    """查询该 source 下这些基因已存在的 (gene_id, entry_id)；分块 + 连接重试。"""
    if not gene_ids:
        return set()

    def _do():
        result = set()
        gids = list(gene_ids)
        for k in range(0, len(gids), 5000):
            chunk = gids[k:k + 5000]
            ph = ','.join(['%s'] * len(chunk))
            with connection.cursor() as c:
                c.execute(
                    f"SELECT gene_id, annotation_entry_id FROM gene_annotation_v2 "
                    f"WHERE source_id=%s AND gene_id IN ({ph})",
                    [source_id] + chunk)
                result.update((g, e) for g, e in c.fetchall())
        return result

    return _with_retry(_do)


def ensure_source_ids():
    """确保 annotation_source 存在三个来源，返回 {name: id}。"""
    def _do():
        with connection.cursor() as c:
            c.execute("SELECT id, name FROM annotation_source")
            smap = {name: sid for sid, name in c.fetchall()}
            for name in ('uniprot', 'interproscan', 'eggnog'):
                if name not in smap:
                    c.execute("INSERT INTO annotation_source(name) VALUES (%s)", [name])
                    smap[name] = c.lastrowid
        return smap

    return _with_retry(_do)


def ensure_entries(source_name, accessions, source_map):
    """确保 annotation_entry 中存在 (source, accession)，返回 {accession: entry_id}。

    annotation_entry 在 (source_id, accession) 上有唯一约束，INSERT IGNORE 可安全重试。
    """
    sid = source_map[source_name]
    acc_to_id = {}
    unique_accs = list(dict.fromkeys(accessions))

    def _do_chunk(chunk):
        p_ph = ','.join(['%s'] * len(chunk))
        with connection.cursor() as c:
            c.execute(
                f"SELECT id, accession FROM annotation_entry "
                f"WHERE source_id=%s AND accession IN ({p_ph})",
                [sid] + chunk)
            for eid, acc in c.fetchall():
                acc_to_id[acc] = eid
            missing = [a for a in chunk if a not in acc_to_id]
            if missing:
                c.executemany(
                    "INSERT IGNORE INTO annotation_entry (accession, source_id) VALUES (%s, %s)",
                    [(a, sid) for a in missing])
                c.execute(
                    f"SELECT id, accession FROM annotation_entry "
                    f"WHERE source_id=%s AND accession IN ({p_ph})",
                    [sid] + chunk)
                for eid, acc in c.fetchall():
                    acc_to_id[acc] = eid

    for i in range(0, len(unique_accs), 5000):
        _with_retry(lambda chunk=unique_accs[i:i + 5000]: _do_chunk(chunk))
    return acc_to_id


_INSERT_V2_SQL = """INSERT INTO gene_annotation_v2
    (gene_id, annotation_entry_id, evalue, score, hit_rank, extra, source_id)
    VALUES (%s, %s, %s, %s, %s, %s, %s)"""


def write_records(source_map, hits, gene_ids, source_id, batch_size=5000):
    """将命中记录写入 gene_annotation_v2（连接断连安全、重试不产生重复）。

    hits: [(gene_dbid, entry_id, evalue, score, hit_rank, extra_json_str)]
    """
    if not gene_ids:
        return 0

    existing = _fetch_existing_pairs(source_id, gene_ids)

    to_insert = []
    for gene_dbid, entry_id, evalue, score, hit_rank, extra in hits:
        if (gene_dbid, entry_id) in existing:
            continue
        if isinstance(extra, dict):
            extra = json.dumps(extra, ensure_ascii=False)
        # 批内去重 + 标记已处理，避免同批重复
        existing.add((gene_dbid, entry_id))
        to_insert.append((gene_dbid, entry_id, evalue, score, hit_rank, extra, source_id))

    total = len(to_insert)
    print(f'  待插入: {total}')
    if not total:
        return 0

    inserted = 0
    for i in range(0, total, batch_size):
        batch_rows = to_insert[i:i + batch_size]

        def _do_batch():
            """插入一批；断连则重连+重查已写入行剔除后重试（有次数上限，防死循环）。"""
            nonlocal batch_rows, inserted
            for attempt in range(_MAX_RETRY + 2):
                if not batch_rows:
                    return
                try:
                    with connection.cursor() as c:
                        c.executemany(_INSERT_V2_SQL, batch_rows)
                    inserted += len(batch_rows)
                    return
                except _CONN_ERRORS:
                    _reconnect()
                    if attempt >= _MAX_RETRY + 1:
                        raise
                    time.sleep(3)
                    # 断连时该批可能已部分写入：剔除库中已存在行后重试，避免重复
                    done = _fetch_existing_pairs(
                        source_id, list({r[0] for r in batch_rows}))
                    batch_rows = [r for r in batch_rows
                                  if (r[0], r[1]) not in done]

        _do_batch()
        print(f'    已插入 {min(i + batch_size, total)}/{total}')
    return inserted


def dedup_hits(hits):
    """按 (gene_dbid, entry_id/acc, extra) 去重，保持顺序。

    extra 参与去重：同一签名在不同坐标命中属于不同匹配，需保留原始记录；
    dict 形式的 extra 先序列化为可哈希字符串。
    """
    seen = set()
    result = []
    for hit in hits:
        extra_key = hit[5]
        if isinstance(extra_key, dict):
            extra_key = json.dumps(extra_key, sort_keys=True, ensure_ascii=False)
        key = (hit[0], hit[1], extra_key)
        if key not in seen:
            seen.add(key)
            result.append(hit)
    return result


# ===========================================================================
# 1) 导入 uniprot（一次性预计算各基因组命中，避免每基因组遍历千万映射）
# ===========================================================================
def precompute_uniprot_by_genome(seq_uniprot, geneid_to_dbid_all, geneid_to_genome):
    """一次性把 seq_uniprot 映射到各基因组：{genome_name: [(dbid, acc)...]}。

    原实现每个基因组都遍历 1000 万条 seq_uniprot，247 个基因组即 ~25 亿次查找；
    这里只遍历一次并按基因组分桶，整体复杂度降为 O(N)。
    """
    print('预计算各基因组 uniprot 命中（单次遍历）...')
    per_genome = defaultdict(set)
    for seq_id, acc in seq_uniprot.items():
        dbid = geneid_to_dbid_all.get(seq_id)
        if not dbid:
            continue
        genome = geneid_to_genome.get(seq_id)
        if genome is None:
            continue
        per_genome[genome].add((dbid, acc))
    total = sum(len(v) for v in per_genome.values())
    print(f'  覆盖基因组: {len(per_genome)}, 命中对总数: {total}')
    return {g: sorted(v) for g, v in per_genome.items()}


def import_uniprot(source_map, genome_uniprot_hits):
    """uniprot：使用已预计算的本基因组 (dbid, accession) 命中。"""
    print('\n===== 导入 uniprot =====')
    if not genome_uniprot_hits:
        print('  uniprot 插入完成: 0')
        return 0

    hits = dedup_hits([(dbid, acc, None, None, None, {})
                       for dbid, acc in genome_uniprot_hits])
    accs = list({h[1] for h in hits})
    acc_to_id = ensure_entries('uniprot', accs, source_map)
    resolved_hits = []
    for gene_dbid, acc, evalue, score, hit_rank, extra in hits:
        entry_id = acc_to_id.get(acc)
        if entry_id:
            resolved_hits.append((gene_dbid, entry_id, evalue, score, hit_rank, extra))
    gene_ids = list({h[0] for h in resolved_hits})
    inserted = write_records(source_map, resolved_hits, gene_ids, source_map['uniprot'], 5000)
    print(f'  uniprot 插入完成: {inserted}')
    return inserted


# ===========================================================================
# 一次性预扫描（避免每个基因组重复读大文件）
# ===========================================================================
def pre_scan_uniprot():
    """一次性加载 uniprot best_hits + unique_map，返回 {seq_id: uniprot_id} 扩展后映射。"""
    print('一次性加载 uniprot best_hits...')
    best_hits = {}
    with open(args.uniprot_best_hits, encoding='utf-8', errors='replace') as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            parts = line.split('\t')
            if len(parts) >= 2:
                best_hits[parts[0].strip()] = parts[1].strip()
    print(f'  best_hits: {len(best_hits)} 条')

    print('一次性加载 uniprot unique_map...')
    unique_map = {}
    with open(args.unique_map, encoding='utf-8', errors='replace') as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            parts = line.split('\t')
            if len(parts) >= 2:
                a, b = parts[0].strip(), parts[1].strip()
                unique_map.setdefault(a, []).append(b)
                unique_map.setdefault(b, []).append(a)
    print(f'  unique_map: {len(unique_map)} 条')

    seq_uniprot = {}
    for seq_id, uniprot_id in best_hits.items():
        seq_uniprot[seq_id] = uniprot_id
        for other in unique_map.get(seq_id, []):
            if other != seq_id:
                seq_uniprot[other] = uniprot_id
    print(f'  uniprot 扩展后映射: {len(seq_uniprot)} 条')
    return seq_uniprot

def pre_scan_interpro():
    """一次性预扫描 InterProScan tsv：tsv 每行对应一个成员数据库的命中，
    覆盖全部成员数据库（Pfam/SMART/PROSITE/CDD 等），accession 保留成员库命名空间。"""
    print('一次性预扫描 InterProScan tsv...')
    internal_to_rows = defaultdict(list)
    line_count = 0
    with open(args.interpro_file, encoding='utf-8', errors='replace') as f:
        for line in f:
            line_count += 1
            row = line.rstrip('\n').split('\t')
            if len(row) < 6:
                continue
            internal_id = row[0]
            accession = row[4].strip()
            if not accession or accession == '-':
                continue

            def _col(i):
                v = row[i].strip() if len(row) > i else ''
                return '' if v == '-' else v
            # 三级体系只需要：分析库 + 签名 + 签名描述 + IPR + IPR 描述；
            # 坐标/Score/E-value/GO/Pathway 不存储
            extra = json.dumps(
                {'database': _col(3), 'sig_desc': _col(5),
                 'ipr_id': _col(11), 'ipr_desc': _col(12),
                 'query_internal': internal_id},
                ensure_ascii=False)
            internal_to_rows[internal_id].append((accession, extra))
    print(f'  扫描行数: {line_count}, 涉及内部ID: {len(internal_to_rows)}')
    return dict(internal_to_rows)




def pre_scan_eggnog(genome_names):
    """预扫描 eggnog 数据，返回 (mode, payload)。

    支持两种布局（自动探测）：
    - 新全局布局：eggnog 目录下单个 `eggnog.emapper.annotations`，query 列为**内部ID**
      （如 176_42210），需经 SequenceIDs 内部ID→基因映射（与 InterProScan 同链路）。
      payload = {internal_id: [(og_id, evalue, score, extra_json), ...]}
    - 旧按基因组布局：`<genome>/*.emapper.annotations`，query 列为原始蛋白ID；
      payload = {genome_name: [file_paths]}
    """
    base = args.eggnog_dir
    global_file = os.path.join(base, 'eggnog.emapper.annotations')
    # 新布局优先级最高：根目录直接存在合并后的 eggnog.emapper.annotations 即全局模式
    if os.path.isfile(global_file):
        return ('global', _pre_scan_eggnog_global(global_file))

    print('收集 eggnog annotations 文件（旧：按基因组目录）...')
    genome_to_files = defaultdict(list)
    for root, dirs, files in os.walk(base):
        for fn in files:
            if not fn.endswith('.emapper.annotations'):
                continue
            genome_to_files[os.path.basename(root)].append(
                os.path.join(root, fn))
    total = sum(len(v) for v in genome_to_files.values())
    print(f'  涉及基因组: {len(genome_to_files)}, 文件总数: {total}')
    return ('per_genome', dict(genome_to_files))


def _pre_scan_eggnog_global(path):
    """一次性解析全局 eggnog annotations（query=内部ID），返回 internal_id→OG 列表。

    与 functional.py 的现行规则一致：每基因只保留按 max_annot_lvl taxid
    选出的**唯一最佳 OG**（无匹配时回退首个 OG），而不是全部 OG。
    """
    from CottonOGD.server.annotations.functional import _pick_eggnog_og

    print(f'一次性预扫描全局 eggnog annotations（query=内部ID）: {path}')
    internal_to_og = defaultdict(list)
    data_lines = 0
    with open(path, encoding='utf-8', errors='replace') as f:
        for line in f:
            if not line or line.startswith('#'):
                continue
            row = line.rstrip('\n').split('\t')
            if len(row) < 5:
                continue
            internal_id = row[0].strip()
            if not internal_id or internal_id == 'query':
                continue
            og_raw = row[4].strip()
            if not og_raw or og_raw == '-':
                continue
            evalue = None
            score = None
            try:
                if row[2] and row[2] != '-':
                    evalue = float(row[2])
            except ValueError:
                pass
            try:
                if row[3] and row[3] != '-':
                    score = float(row[3])
            except ValueError:
                pass
            extra = json.dumps(
                {'query_internal': internal_id,
                 'evalue': row[2] if len(row) > 2 else ''},
                ensure_ascii=False)
            # best-OG 选择：按 max_annot_lvl 的 taxid 挑唯一 OG，与
            # functional.import_eggnog 注入规则一致；无匹配回退首个 OG。
            max_lvl = row[5].strip() if len(row) > 5 else ''
            best_og = _pick_eggnog_og(og_raw, max_lvl)
            if best_og is None:
                og_ids = [
                    p.split('@')[0].strip()
                    for p in og_raw.split(',') if p.strip()]
                og_ids = [o for o in og_ids if o and o != '-']
                best_og = og_ids[0] if og_ids else None
            if best_og:
                internal_to_og[internal_id].append(
                    (best_og, evalue, score, extra))
            data_lines += 1
    print(f'  数据行: {data_lines}, 覆盖内部ID: {len(internal_to_og)}')
    return dict(internal_to_og)


# ===========================================================================
# 2) 导入 interproscan（使用预扫描数据）
# ===========================================================================
def import_interpro(source_map, internal_to_dbids, internal_to_rows):
    """InterProScan：内部ID -> 基因，交给三级流水线去重/关联/写入。

    每个 InterProScan 成员库各写一行 annotation_source（pfam/cdd/smart/...），
    级别由 source.level 标注；L1（IPR）统一写 source='interproscan'（level='L1'）。
    不存储坐标/Score/E-value/GO/Pathway；L2/L3 仅用 extra.ipr 关联同一基因的 L1。
    """
    print('\n===== 导入 interproscan（三级） =====')
    from CottonOGD.server.annotations.interproscan import build_tiers, store_tiers

    records = []
    matched_lines = 0
    for internal_id, dbids in internal_to_dbids.items():
        rows = internal_to_rows.get(internal_id)
        if not rows:
            continue
        for accession, extra_json in rows:
            matched_lines += 1
            extra = json.loads(extra_json)
            for dbid in dbids:
                records.append({
                    'protein_accession': str(dbid),
                    'analysis': extra.get('database') or '',
                    'signature_accession': accession,
                    'signature_description': extra.get('sig_desc') or '',
                    'interpro_accession': extra.get('ipr_id') or '',
                    'interpro_description': extra.get('ipr_desc') or '',
                })

    print(f'  匹配行: {matched_lines}, 记录: {len(records)}')
    tiers = build_tiers(records)
    gene_ids = {int(r['protein_accession']) for r in records}
    stats = store_tiers(tiers, gene_id_map=None, replace_gene_ids=gene_ids)
    inserted = stats['l1_rows'] + stats['l2_rows'] + stats['l3_rows']
    print(f'  interproscan 插入完成: {inserted} '
          f'(L1={stats["l1_rows"]}, L2={stats["l2_rows"]}, '
          f'L3={stats["l3_rows"]}, unmapped={stats["skipped_unmapped"]})')
    return inserted


# ===========================================================================
# 3) 导入 eggnog（仅读该基因组自己的 emapper.annotations）
# ===========================================================================
def import_eggnog_for_genome(source_map, protein_to_dbid, anno_paths):
    """eggNOG：query=原始蛋白ID，accession=最佳 OG id（functional._pick_eggnog_og 规则）。"""
    from CottonOGD.server.annotations.functional import _pick_eggnog_og

    print(f'\n===== 导入 eggnog（{len(anno_paths)} 个文件）=====')
    og_hits = []
    seen_hits = set()

    for anno_path in anno_paths:
        with open(anno_path, encoding='utf-8', errors='replace') as f:
            for line in f:
                if not line or line.startswith('#'):
                    continue
                row = line.rstrip('\n').split('\t')
                if len(row) < 5:
                    continue
                query = row[0].strip()
                if query == 'query':
                    continue
                dbid = protein_to_dbid.get(protein_to_geneid(query))
                if not dbid:
                    continue
                og_raw = row[4].strip()
                if not og_raw or og_raw == '-':
                    continue
                # 一基因一最佳 OG（与 functional.py 现行导入一致）
                max_lvl = row[5].strip() if len(row) > 5 else ''
                acc = _pick_eggnog_og(og_raw, max_lvl)
                if acc is None:
                    og_ids = [p.split('@')[0].strip()
                              for p in og_raw.split(',') if p.strip()]
                    og_ids = [o for o in og_ids if o and o != '-']
                    acc = og_ids[0] if og_ids else None
                if not acc:
                    continue
                evalue = None
                score = None
                try:
                    if row[2] and row[2] != '-': evalue = float(row[2])
                except:
                    pass
                try:
                    if row[3] and row[3] != '-': score = float(row[3])
                except:
                    pass
                extra = {'query': query, 'evalue': row[2] if len(row) > 2 else ''}
                key = (dbid, acc)
                if key in seen_hits:
                    continue
                seen_hits.add(key)
                og_hits.append((dbid, acc, evalue, score, None,
                                json.dumps(extra, ensure_ascii=False)))

    hits = dedup_hits(og_hits)
    accs = list({h[1] for h in hits})
    acc_to_id = ensure_entries('eggnog', accs, source_map)
    resolved_hits = []
    for gene_dbid, acc, evalue, score, hit_rank, extra in hits:
        entry_id = acc_to_id.get(acc)
        if entry_id:
            resolved_hits.append((gene_dbid, entry_id, evalue, score, hit_rank, extra))
    gene_ids = list({h[0] for h in resolved_hits})
    inserted = write_records(source_map, resolved_hits, gene_ids, source_map['eggnog'], 5000)
    print(f'  eggnog 插入完成: {inserted}')
    return inserted


def import_eggnog_global(source_map, internal_to_dbids, internal_to_og):
    """eggNOG（新全局布局）：内部ID -> 基因，accession=OG id（去 @tax 后缀）。

    与 import_interpro 同一模式：internal_to_dbids 已是本基因组的裁剪子集，
    internal_to_og 为全量预扫描结果，按内部ID查 OG 命中。
    """
    print('\n===== 导入 eggnog（全局文件，内部ID映射）=====')
    og_hits = []
    seen_hits = set()
    matched_lines = 0

    for internal_id, dbids in internal_to_dbids.items():
        rows = internal_to_og.get(internal_id)
        if not rows:
            continue
        for og_id, evalue, score, extra_json in rows:
            matched_lines += 1
            for dbid in dbids:
                key = (dbid, og_id)
                if key in seen_hits:
                    continue
                seen_hits.add(key)
                og_hits.append((dbid, og_id, evalue, score, None, extra_json))

    print(f'  匹配行: {matched_lines}')
    hits = dedup_hits(og_hits)
    accs = list({h[1] for h in hits})
    acc_to_id = ensure_entries('eggnog', accs, source_map)
    resolved_hits = []
    for gene_dbid, acc, evalue, score, hit_rank, extra in hits:
        entry_id = acc_to_id.get(acc)
        if entry_id:
            resolved_hits.append((gene_dbid, entry_id, evalue, score, hit_rank, extra))
    gene_ids = list({h[0] for h in resolved_hits})
    inserted = write_records(source_map, resolved_hits, gene_ids, source_map['eggnog'], 5000)
    print(f'  eggnog 插入完成: {inserted}')
    return inserted


# ===========================================================================
# 主流程
# ===========================================================================
def run_one_genome(source_map, genome_name, geneid_to_dbid_all, internal_to_dbids_all,
                   dbid_to_internals_all, genome_to_geneids, uniprot_by_genome,
                   internal_to_rows, eggnog_data):
    """对单个基因组执行完整的三来源导入。eggnog_data=(mode, payload)。"""
    print(f'\n########## 基因组: {genome_name} ##########', flush=True)
    geneid_to_dbid, internal_to_dbids = crop_for_genome(
        geneid_to_dbid_all, internal_to_dbids_all, dbid_to_internals_all,
        genome_to_geneids, genome_name)
    print(f'  该基因组基因数: {len(geneid_to_dbid)}, 可解析内部ID: {len(internal_to_dbids)}')
    import_uniprot(source_map, uniprot_by_genome.get(genome_name, []))
    import_interpro(source_map, internal_to_dbids, internal_to_rows)
    eggnog_mode, eggnog_payload = eggnog_data
    if eggnog_mode == 'global':
        import_eggnog_global(source_map, internal_to_dbids, eggnog_payload)
    else:
        import_eggnog_for_genome(source_map, geneid_to_dbid,
                                 eggnog_payload.get(genome_name, []))


def main():
    print('===== 统一注释导入启动 =====')
    print(f'  基因组范围: {args.genome if args.genome else "全部（分基因组执行）"}')

    source_map = ensure_source_ids()
    print(f'  source_map: {source_map}')

    # 一次性全量加载（避免每个基因组重读 1740 万行 SequenceIDs）
    (geneid_to_dbid_all, internal_to_dbids_all, dbid_to_internals_all,
     geneid_to_genome, genome_to_geneids) = build_all_core_maps()

    # 一次性预扫描大文件（每个基因组只读一次，避免 258 次重复扫描）
    seq_uniprot = pre_scan_uniprot()
    internal_to_rows = pre_scan_interpro()
    eggnog_data = pre_scan_eggnog(GENOME_NAMES)
    print(f'  eggnog 布局: {eggnog_data[0]}', flush=True)
    # uniprot 命中按基因组一次性预分桶（避免每基因组遍历千万映射）
    uniprot_by_genome = precompute_uniprot_by_genome(
        seq_uniprot, geneid_to_dbid_all, geneid_to_genome)

    if GENOME_NAMES:
        # 指定了基因组：只处理指定的
        for genome_name in GENOME_NAMES:
            run_one_genome(source_map, genome_name, geneid_to_dbid_all,
                           internal_to_dbids_all, dbid_to_internals_all, genome_to_geneids,
                           uniprot_by_genome, internal_to_rows, eggnog_data)
    else:
        # 全部基因组：分基因组逐个导入，避免一次性装入全部基因导致 IN 子句超时
        all_genomes = sorted(set(geneid_to_genome.values()))
        print(f'  共发现 {len(all_genomes)} 个基因组，将分基因组导入', flush=True)
        for i, genome_name in enumerate(all_genomes, 1):
            print(f'\n===== 进度 {i}/{len(all_genomes)} =====', flush=True)
            run_one_genome(source_map, genome_name, geneid_to_dbid_all,
                           internal_to_dbids_all, dbid_to_internals_all, genome_to_geneids,
                           uniprot_by_genome, internal_to_rows, eggnog_data)

    print('\n===== 统一注释导入完成 =====', flush=True)


if __name__ == '__main__':
    main()
