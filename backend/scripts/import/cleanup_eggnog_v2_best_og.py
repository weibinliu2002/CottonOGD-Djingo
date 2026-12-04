#!/usr/bin/env python
"""EggNOG v2 存量清理脚本（一次性存量治理工具，跑完即可归档）。

【边界】只处理**旧全局布局**的存量数据（全局 emapper + SequenceIDs 内部ID映射）。
新导入（WorkFile 单基因组 / import_functional_annotation.py）本身已按
「一基因一最佳 OG」写入，无需再跑本脚本。

目标：从 gene_annotation_v2 中删除每个基因多条 eggNOG 行，保留唯一最佳 OG
并把 extra 收敛为 slim 形式。

依赖两个文件：
  - emapper annotations：data/annotation_db/eggnog/eggnog.emapper.annotations
  - SequenceIDs.txt：对应 /data/wbliu/data/Function2/SequenceIDs.txt（每行 internal_id: protein_id）
映射链：
  emapper query (internal_id) --internal-id--> SequenceIDs.txt protein_id --protein_to_geneid--> geneid --genemaster--> db_id

最佳 OG 规则：
  按 max_annot_lvl 的 taxid（如 "35493|Streptophyta" 的首段数字 35493）在
  eggNOG_OGs 中 @35493| 匹配的唯一 OG；无匹配则回退首个有效 OG。

用法：
    cd /data/web/CottonOGD/OGD/backend
    source venv/bin/activate
    DJANGO_SETTINGS_MODULE=mysite.settings PYTHONPATH=. python scripts/import/cleanup_eggnog_v2_best_og.py \
        --emapper data/annotation_db/eggnog/eggnog.emapper.annotations \
        --sequence-ids /data/wbliu/data/CottonOGD/Function2/SequenceIDs.txt \
        [--dry-run]
支持 --dry-run，不执行 DB 变更。

注意：先前端工程确认线上 eggnog 字典已按 OG 去重（65,312 条），目前仅清理 gene_annotation_v2
存量中可能存在的“同一个基因对应多条不同 OG 的行”。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time

# ── Django setup ──
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'mysite.settings')
import django
django.setup()

from django.db import connection, transaction
from django.conf import settings

from CottonOGD.models import GeneMaster  # noqa: E402


def _ensure_long_timeout() -> None:
    """长任务连接：把客户端 socket 读写超时放宽到 600s。

    存量表有 5000 万+ 行，且线上可能有并发大查询（如 interproscan 迁移），
    60s 的默认 read_timeout 会让 DELETE/UPDATE 被客户端提前掐断。
    """
    opts = connection.settings_dict.setdefault('OPTIONS', {})
    opts['read_timeout'] = max(int(opts.get('read_timeout') or 0), 600)
    opts['write_timeout'] = max(int(opts.get('write_timeout') or 0), 600)
    connection.close()


# ── 映射：内部ID → 蛋白ID ──
def load_sequence_ids(path: str) -> dict:
    """读取 SequenceIDs.txt，返回 {internal_id: protein_id}。"""
    mapping = {}
    with open(path, encoding='utf-8', errors='replace') as fh:
        for line in fh:
            if ': ' not in line:
                continue
            internal, protein = line.rstrip('\n').split(': ', 1)
            internal = internal.strip()
            protein = protein.strip()
            if not internal or not protein:
                continue
            mapping[internal] = protein
    return mapping


def protein_to_geneid(protein_id: str) -> str:
    """Ghir_A01G013020.1 -> Ghir_A01G013020（去最后一个 .版本后缀）。"""
    if '.' in protein_id:
        base, suffix = protein_id.rsplit('.', 1)
        if suffix.isdigit():
            return base
    return protein_id


# ── 最佳 OG 规则 ──
def _pick_eggnog_og(eggnog_ogs: str, max_annot_lvl: str) -> str | None:
    if not eggnog_ogs or not max_annot_lvl:
        return None
    taxid = str(max_annot_lvl).split('|')[0].strip()
    if not taxid:
        return None
    target = '@' + taxid + '|'
    for part in str(eggnog_ogs).split(','):
        part = part.strip()
        if target in part:
            og = part.split('@')[0].strip()
            if og and og != '-':
                return og
    target_end = '@' + taxid
    for part in str(eggnog_ogs).split(','):
        part = part.strip()
        if part.endswith(target_end):
            og = part.split('@')[0].strip()
            if og and og != '-':
                return og
    return None


def _first_og(eggnog_ogs: str) -> str | None:
    if not eggnog_ogs:
        return None
    for part in str(eggnog_ogs).split(','):
        og = part.strip().split('@')[0].strip()
        if og and og != '-':
            return og
    return None


# ── 解析 emapper：计算每个 query 的最佳 OG ──
def parse_emapper_best(emapper_path: str, seq_id_map: dict) -> dict:
    """返回 {query: {best_og, seed_ortholog, eggNOG_OGs, protein_id_mapped, query}}。

    对每个 query：
      - 用 seq_id_map 把 internal_id 映射到 protein_id（如 176_42210 -> Ghir_A02G005680.1）
      - 再用 protein_to_geneid 得到 geneid
      - 再用 genemaster.id 得到 db_id
      - 从 eggNOG_OGs / max_annot_lvl 中挑最佳 OG
    """
    best = {}
    with open(emapper_path, encoding='utf-8', errors='replace') as fh:
        for line in fh:
            if not line or line.startswith('#'):
                continue
            row = line.rstrip('\n').split('\t')
            if len(row) < 9:
                continue
            query = row[0].strip()
            if not query or query == 'query':
                continue
            seed = row[1].strip()
            ogs_raw = row[4].strip()
            maxlvl = row[5].strip()
            seed = '' if seed in ('', '-', 'nan', 'NaN') else seed
            ogs_raw = '' if ogs_raw in ('', '-', 'nan', 'NaN') else ogs_raw
            maxlvl = '' if maxlvl in ('', '-', 'nan', 'NaN') else maxlvl

            # 1) 映射 internal_id -> protein_id -> geneid -> db_id
            protein_id = seq_id_map.get(query)
            if protein_id is None:
                # 尝试蛋白 ID 直取（查库）——暂不做，走映射链
                continue
            geneid = protein_to_geneid(protein_id)

            # 2) 按 max_annot_lvl 选最佳 OG
            best_og = _pick_eggnog_og(ogs_raw, maxlvl) or _first_og(ogs_raw)
            if not best_og:
                continue

            best[query] = {
                'query': query,
                'best_og': best_og,
                'seed_ortholog': seed or None,
                'eggNOG_OGs': ogs_raw or None,
                'protein_id': protein_id,
                'geneid': geneid,
            }
    return best


def _tsv_escape(value: str) -> str:
    """LOAD DATA 的转义：反斜杠是转义符，制表/换行不能出现在字段里。"""
    return (str(value).replace('\\', '\\\\')
            .replace('\t', '\\t')
            .replace('\n', '\\n')
            .replace('\r', '\\r'))


def ensure_source_and_entry(source_name: str, accession: str, source_cache: dict, entry_cache: dict):
    with connection.cursor() as c:
        if source_name not in source_cache:
            c.execute("SELECT id FROM annotation_source WHERE name=%s", [source_name])
            row = c.fetchone()
            if row:
                source_cache[source_name] = row[0]
            else:
                c.execute("INSERT INTO annotation_source(name) VALUES (%s)", [source_name])
                source_cache[source_name] = c.lastrowid
        sid = source_cache[source_name]
        key = (sid, accession)
        if key not in entry_cache:
            c.execute("SELECT id FROM annotation_entry WHERE source_id=%s AND accession=%s", [sid, accession])
            row = c.fetchone()
            if row:
                entry_cache[key] = row[0]
            else:
                c.execute(
                    "INSERT INTO annotation_entry(source_id, accession) VALUES (%s, %s)",
                    [sid, accession],
                )
                entry_cache[key] = c.lastrowid
        return sid, entry_cache[key]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--emapper', required=True)
    ap.add_argument('--sequence-ids', required=True,
                    help='Path to SequenceIDs.txt (e.g. /data/wbliu/data/Function2/SequenceIDs.txt)')
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--batch-size', type=int, default=2000,
                    help='兼容旧参数；纯 SQL 模式请用 --chunk-size')
    ap.add_argument('--chunk-size', type=int, default=20000,
                    help='每个 SQL 区间覆盖的基因数（按 gene_id 顺序推进）')
    ap.add_argument('--stage-table', default='tmp_eggnog_best_og',
                    help='暂存表名（运行结束会删除）')
    ap.add_argument('--keep-stage', action='store_true',
                    help='保留暂存表，便于事后核对')
    ap.add_argument('--limit-genes', type=int, default=0,
                    help='只处理前 N 个基因（0=全部），用于小批量验证')
    args = ap.parse_args()

    _ensure_long_timeout()

    print('[1/5] 读取 SequenceIDs.txt ...')
    seq_id_map = load_sequence_ids(args.sequence_ids)
    print(f'  internal_id 映射数: {len(seq_id_map)}')

    print('[2/5] 解析 emapper，计算每个 query 的最佳 OG ...')
    best = parse_emapper_best(args.emapper, seq_id_map)
    print(f'  queries with best OG: {len(best)}')

    # 3) group by db_id
    # build geneid -> db_id via GeneMaster
    print('[3/5] 构建 geneid -> db_id 映射 ...')
    with connection.cursor() as c:
        c.execute("SELECT geneid, id FROM genemaster")
        geneid_to_dbid = {row[0]: row[1] for row in c.fetchall()}
    print(f'  geneid_to_dbid: {len(geneid_to_dbid)} entries')

    db_best = {}
    tx_unresolved = {}  # geneid 缺失的 query -> info；等 transcriptmaster 回填
    resolved = 0
    for q, info in best.items():
        geneid = info.get('geneid')
        if geneid is None:
            continue
        dbid = geneid_to_dbid.get(geneid)
        if dbid is None:
            # transcript ID（如 Ghir_A01G013020.1）：等 transcriptmaster.id_id 回填
            tx_unresolved[q] = info
            continue
        resolved += 1
        if dbid not in db_best:
            db_best[dbid] = info
    print(f'  resolved via geneid: {resolved}/{len(best)}  '
          f'transcript 待回填: {len(tx_unresolved)}')

    # 3b) 通过 transcriptmaster 把转录本 ID 解析回 genemaster.id（id_id 即 gene db_id）
    if tx_unresolved:
        print('[3b/5] transcriptmaster 回填转录本 ID ...')
        txids = sorted({info['protein_id'] for info in tx_unresolved.values()})
        print(f'  待查 transcriptid: {len(txids)}')
        tx_to_dbid = {}
        with connection.cursor() as c:
            for j in range(0, len(txids), 2000):
                chunk = txids[j:j + 2000]
                ph = ','.join(['%s'] * len(chunk))
                c.execute(
                    f"SELECT transcriptid, id_id FROM transcriptmaster "
                    f"WHERE transcriptid IN ({ph})", chunk)
                for txid, dbid in c.fetchall():
                    # 同一转录本可能对应多个 genome 拷贝，都收下
                    tx_to_dbid.setdefault(txid, set()).add(dbid)
                if (j // 2000) % 50 == 0:
                    print(f'  transcript scanned: {min(j + 2000, len(txids))}/{len(txids)}')
        print(f'  transcript 命中: {len(tx_to_dbid)}/{len(txids)}')

        backfilled = 0
        multi = 0
        for q, info in tx_unresolved.items():
            dbids = tx_to_dbid.get(info['protein_id'])
            if not dbids:
                continue
            if len(dbids) > 1:
                # 多 genome 拷贝：每个 db_id 都写一份最佳 OG
                multi += 1
            for dbid in sorted(dbids):
                resolved += 1
                if dbid not in db_best:
                    db_best[dbid] = info
                backfilled += 1
        print(f'  回填成功: {backfilled} 个 query -> db_id '
              f'(多拷贝 query: {multi})')

    print(f'  resolved to db_id total: {resolved}/{len(best)}  '
          f'distinct gene db_ids: {len(db_best)}')

    if not db_best:
        print('  没有可清理的记录（未能解析出 db_id），退出。')
        return

    source_cache, entry_cache = {}, {}
    # get eggnog source id
    with connection.cursor() as c:
        c.execute("SELECT id FROM annotation_source WHERE name='eggnog'")
        row = c.fetchone()
        if not row:
            print('No eggnog source found, nothing to do.')
            return
        eggnog_sid = row[0]
    source_cache['eggnog'] = eggnog_sid

    # Pre-resolve best OG entry IDs
    print('[3/5] 确保最佳 OG 的 annotation_entry 存在 ...')
    best_ogs = sorted({info['best_og'] for info in db_best.values()})
    for i in range(0, len(best_ogs), 2000):
        chunk = best_ogs[i:i + 2000]
        with transaction.atomic():
            for acc in chunk:
                ensure_source_and_entry('eggnog', acc, source_cache, entry_cache)
        if (i // 2000) % 10 == 0:
            print(f'  entries ensured: {min(i + 2000, len(best_ogs))}/{len(best_ogs)}')
    print(f'  entry cache size: {len(entry_cache)}')

    print('[4/5] 准备暂存表（每个基因的最佳 OG） ...')
    # 4a) 释放大内存对象，后续只需要 db_best
    dbids = sorted(db_best)
    if args.limit_genes:
        dbids = dbids[:args.limit_genes]
        print(f'  --limit-genes: 只处理前 {len(dbids)} 个基因')
    stage_rows = []
    for dbid in dbids:
        info = db_best[dbid]
        extra = {k: v for k, v in {
            # 与 functional.py 导入路径一致：query 存 emapper 内部 ID
            'query': info['query'],
            'seed_ortholog': info['seed_ortholog'],
            'eggNOG_OGs': info['eggNOG_OGs'],
        }.items() if v}
        stage_rows.append((
            dbid,
            entry_cache[(eggnog_sid, info['best_og'])],
            info['best_og'],
            json.dumps(extra, ensure_ascii=False),
        ))
    print(f'  暂存行数: {len(stage_rows)}')
    del best, seq_id_map, geneid_to_dbid
    try:
        del tx_to_dbid
    except NameError:
        pass

    # 4b) 写 TSV + LOAD DATA LOCAL INFILE（比逐行 INSERT 快一个量级）
    tsv_path = os.path.join(tempfile.gettempdir(), 'eggnog_best_og_stage.tsv')
    with open(tsv_path, 'w', encoding='utf-8', newline='\n') as fh:
        for gene_id, entry_id, acc, extra_json in stage_rows:
            fh.write('\t'.join((
                str(gene_id), str(entry_id), _tsv_escape(acc),
                _tsv_escape(extra_json))) + '\n')
    print(f'  TSV 已写出: {tsv_path} '
          f'({os.path.getsize(tsv_path) / 1024 / 1024:.1f} MB)')

    stage = args.stage_table
    with connection.cursor() as c:
        c.execute(f"DROP TABLE IF EXISTS {stage}")
        c.execute(
            f"""CREATE TABLE {stage} (
                gene_id BIGINT NOT NULL,
                entry_id BIGINT NOT NULL,
                accession VARCHAR(64) NOT NULL,
                extra TEXT,
                PRIMARY KEY (gene_id)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""")
    try:
        with connection.cursor() as c:
            c.execute(
                f"LOAD DATA LOCAL INFILE %s INTO TABLE {stage} "
                f"FIELDS TERMINATED BY '\\t' ESCAPED BY '\\\\' "
                f"LINES TERMINATED BY '\\n' "
                f"(gene_id, entry_id, accession, extra)",
                [tsv_path])
        print(f'  LOAD DATA 完成，插入 {c.rowcount} 行')
    except Exception as exc:  # noqa: BLE001 退回 executemany
        print(f'  LOAD DATA 失败（{exc}），改用 executemany ...')
        with connection.cursor() as c:
            for j in range(0, len(stage_rows), 2000):
                c.executemany(
                    f"INSERT INTO {stage} (gene_id, entry_id, accession, extra) "
                    f"VALUES (%s, %s, %s, %s)",
                    stage_rows[j:j + 2000])
        print(f'  executemany 完成，插入 {len(stage_rows)} 行')
    with connection.cursor() as c:
        c.execute(f"SELECT COUNT(*) FROM {stage}")
        print(f'  暂存表行数: {c.fetchone()[0]}')

    # 4c) 纯 SQL 清理：按 gene_id 区间分块，让 MySQL 顺着 gene_id 索引顺序扫
    print('[5/5] 执行清理（纯 SQL，按 gene_id 区间分块） ...')
    total_deleted = 0
    total_updated = 0
    total_inserted = 0

    for i in range(0, len(dbids), args.chunk_size):
        lo, hi = dbids[i], dbids[min(i + args.chunk_size, len(dbids)) - 1]
        if args.dry_run:
            with connection.cursor() as c:
                c.execute(
                    f"""SELECT COUNT(*) FROM gene_annotation_v2 g
                        JOIN {stage} b ON b.gene_id = g.gene_id
                        WHERE g.source_id=%s AND b.gene_id BETWEEN %s AND %s
                          AND (g.annotation_entry_id <> b.entry_id
                               OR g.annotation_entry_id IS NULL)""",
                    [eggnog_sid, lo, hi])
                n_del = c.fetchone()[0]
                c.execute(
                    f"""SELECT COUNT(*) FROM gene_annotation_v2 g
                        JOIN {stage} b ON b.gene_id = g.gene_id
                        WHERE g.source_id=%s AND b.gene_id BETWEEN %s AND %s
                          AND g.annotation_entry_id = b.entry_id""",
                    [eggnog_sid, lo, hi])
                n_upd = c.fetchone()[0]
                c.execute(
                    f"""SELECT COUNT(*) FROM {stage} b
                        LEFT JOIN gene_annotation_v2 g
                          ON g.gene_id = b.gene_id AND g.source_id = %s
                         AND g.annotation_entry_id = b.entry_id
                        WHERE b.gene_id BETWEEN %s AND %s AND g.id IS NULL""",
                    [eggnog_sid, lo, hi])
                n_ins = c.fetchone()[0]
            total_deleted += n_del
            total_updated += n_upd
            total_inserted += n_ins
        else:
            with transaction.atomic():
                with connection.cursor() as c:
                    # 1) 保留行改写为 slim extra，并清空证据字段
                    c.execute(
                        f"""UPDATE gene_annotation_v2 g
                            JOIN {stage} b ON b.gene_id = g.gene_id
                            SET g.extra = b.extra, g.evalue = NULL,
                                g.score = NULL, g.hit_rank = NULL
                            WHERE g.source_id = %s AND b.gene_id BETWEEN %s AND %s
                              AND g.annotation_entry_id = b.entry_id""",
                        [eggnog_sid, lo, hi])
                    n_upd = c.rowcount
                    # 2) 删掉同基因下指向其它 OG 的行
                    c.execute(
                        f"""DELETE g FROM gene_annotation_v2 g
                            JOIN {stage} b ON b.gene_id = g.gene_id
                            WHERE g.source_id = %s AND b.gene_id BETWEEN %s AND %s
                              AND (g.annotation_entry_id <> b.entry_id
                                   OR g.annotation_entry_id IS NULL)""",
                        [eggnog_sid, lo, hi])
                    n_del = c.rowcount
                    # 3) 同一基因同一 OG 只保留最小 id 的一行
                    c.execute(
                        f"""DELETE g FROM gene_annotation_v2 g
                            JOIN {stage} b ON b.gene_id = g.gene_id
                            JOIN (SELECT gene_id, MIN(id) AS mid FROM gene_annotation_v2
                                  WHERE source_id = %s AND gene_id BETWEEN %s AND %s
                                  GROUP BY gene_id) k ON k.gene_id = g.gene_id
                            WHERE g.source_id = %s AND b.gene_id BETWEEN %s AND %s
                              AND g.annotation_entry_id = b.entry_id
                              AND g.id <> k.mid""",
                        [eggnog_sid, lo, hi, eggnog_sid, lo, hi])
                    n_del += c.rowcount
                    # 4) 原本没有该 OG 的基因补插一行
                    c.execute(
                        f"""INSERT INTO gene_annotation_v2
                            (gene_id, annotation_entry_id, evalue, score, hit_rank, extra, source_id)
                            SELECT b.gene_id, b.entry_id, NULL, NULL, NULL, b.extra, %s
                            FROM {stage} b
                            LEFT JOIN gene_annotation_v2 g
                              ON g.gene_id = b.gene_id AND g.source_id = %s
                             AND g.annotation_entry_id = b.entry_id
                            WHERE b.gene_id BETWEEN %s AND %s AND g.id IS NULL""",
                        [eggnog_sid, eggnog_sid, lo, hi])
                    n_ins = c.rowcount
            total_deleted += n_del
            total_updated += n_upd
            total_inserted += n_ins

        if (i // args.chunk_size) % 10 == 0:
            print(f'  progress {min(i + args.chunk_size, len(dbids))}/{len(dbids)} '
                  f'del={total_deleted} upd={total_updated} ins={total_inserted}',
                  flush=True)

    print('[6/6] 完成')
    print(f'  deleted={total_deleted} updated={total_updated} inserted={total_inserted}')
    if args.dry_run:
        print('  (dry-run, no DB changes)')
    if not args.keep_stage:
        with connection.cursor() as c:
            c.execute(f"DROP TABLE IF EXISTS {stage}")
        print(f'  暂存表 {stage} 已删除')


if __name__ == '__main__':
    main()
