#!/usr/bin/env python
"""全库一次性回填历史 InterProScan(domain) 行的坐标与证据字段。

只扫描一次 5.9GB 的 ``inspr6.tsv``，把全部 (query_internal, signature_accession)
命中解析后，经临时表用**集合式 UPDATE JOIN** 回填（逐行 UPDATE 太慢）。

存储约定同导入脚本：
- gene_annotation_v2.evalue  <- tsv 第 9 列 (score/evalue)
- gene_annotation_v2.extra   <- 追加 start/stop/evalue/score/status/date/
  ipr_id/ipr_desc/go_annotations/pathway_annotations

幂等；解析结果会落盘缓存 (temp/interpro_updates.tsv)，重跑时跳过扫描。

用法:
    python scripts/import/backfill_interpro_coords_all.py [--dry-run] [--rebuild]
"""
import argparse
import json
import os
import sys
import time

import django

BACKEND_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if BACKEND_ROOT not in sys.path:
    sys.path.insert(0, BACKEND_ROOT)

DEFAULT_TSV = os.path.join(BACKEND_ROOT, 'data', 'annotation_db', 'intrtproscan', 'inspr6.tsv')
DEFAULT_UPDATES = os.path.join(BACKEND_ROOT, 'temp', 'interpro_updates.tsv')
STAGING = 'tmp_interpro_coords2'

COL_ACCESSION = 4
COL_START = 6
COL_STOP = 7
COL_SCORE = 8
COL_STATUS = 9
COL_DATE = 10
COL_IPR = 11
COL_IPR_DESC = 12
COL_GO = 13
COL_PATHWAY = 14


def _clean(row, i):
    v = row[i].strip() if len(row) > i else ''
    return '' if v == '-' else v


def _to_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def load_targets():
    from django.db import connection

    sql = (
        "SELECT ge.id, ge.extra, ae.accession "
        "FROM gene_annotation_v2 ge "
        "JOIN annotation_entry ae ON ae.id = ge.annotation_entry_id "
        "JOIN annotation_source s ON s.id = ge.source_id "
        "WHERE s.name IN ('domain','interproscan')"
    )
    targets = {}
    wanted = set()
    total = 0
    no_internal = 0
    with connection.chunked_cursor() as cur:
        cur.execute(sql)
        while True:
            batch = cur.fetchmany(20000)
            if not batch:
                break
            for v2_id, extra, accession in batch:
                total += 1
                if not accession:
                    continue
                if isinstance(extra, str):
                    try:
                        extra = json.loads(extra)
                    except ValueError:
                        extra = None
                internal = extra.get('query_internal') if isinstance(extra, dict) else None
                if not internal:
                    no_internal += 1
                    continue
                key = (internal, accession)
                targets.setdefault(key, []).append(v2_id)
                wanted.add(internal)
            if total % 1_000_000 == 0:
                print(f'  载入目标行 {total:,} ...', flush=True)
    stats = {'total': total, 'no_internal': no_internal, 'keys': len(targets), 'internals': len(wanted)}
    return targets, wanted, stats


def scan_positions(tsv_path, wanted, targets):
    positions = {}
    total = 0
    started = time.time()
    with open(tsv_path, encoding='utf-8', errors='replace') as f:
        for line in f:
            total += 1
            if total % 4_000_000 == 0:
                rate = total / max(time.time() - started, 1e-6)
                print(f'  扫描 {total:,} 行 ({rate:,.0f} 行/s), 命中 {len(positions):,}', flush=True)
            row = line.rstrip('\n').split('\t')
            if len(row) < 6:
                continue
            internal = row[0]
            if internal not in wanted:
                continue
            accession = _clean(row, COL_ACCESSION)
            if not accession:
                continue
            key = (internal, accession)
            if key in positions or key not in targets:
                continue
            positions[key] = (
                _clean(row, COL_START), _clean(row, COL_STOP),
                _clean(row, COL_SCORE), _clean(row, COL_STATUS),
                _clean(row, COL_DATE), _clean(row, COL_IPR),
                _clean(row, COL_IPR_DESC), _clean(row, COL_GO),
                _clean(row, COL_PATHWAY),
            )
    print(f'  扫描完成: {total:,} 行, 命中 key {len(positions):,}', flush=True)
    return positions


def _esc(value):
    return value.replace('\\', '\\\\').replace('\t', ' ').replace('\n', ' ').replace('\r', ' ')


def build_updates_file(targets, positions, path):
    """把 (key -> v2_ids) × positions 展开为 v2_id 级 TSV（供 LOAD DATA）。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    count = 0
    with open(path, 'w', encoding='utf-8') as f:
        for key, (start, stop, score, status, date, ipr, ipr_desc, go, pathway) in positions.items():
            evalue = _to_float(score)
            ev = '\\N' if evalue is None else repr(evalue)
            fields = [
                ev, _esc(start), _esc(stop), _esc(score), _esc(status), _esc(date),
                _esc(ipr), _esc(ipr_desc), _esc(go), _esc(pathway),
            ]
            line_body = '\t'.join(fields)
            for v2_id in targets[key]:
                f.write(f'{v2_id}\t{line_body}\n')
                count += 1
    print(f'  生成更新文件 {path}: {count:,} 行', flush=True)
    return count


def ensure_staging(conn, reset=False):
    with conn.cursor() as cur:
        if reset:
            cur.execute(f"DROP TABLE IF EXISTS {STAGING}")
        cur.execute(
            f"CREATE TABLE IF NOT EXISTS {STAGING} ("
            "v2_id BIGINT NOT NULL PRIMARY KEY,"
            "evalue DOUBLE NULL,"
            "start VARCHAR(40), stop VARCHAR(40), score VARCHAR(80), status VARCHAR(80),"
            "date VARCHAR(40), ipr_id VARCHAR(40), ipr_desc TEXT,"
            "go_annotations TEXT, pathway_annotations TEXT"
            ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"
        )
    conn.commit()


def _existing_ids(conn):
    with conn.cursor() as cur:
        cur.execute(f"SELECT v2_id FROM {STAGING}")
        return {row[0] for row in cur.fetchall()}


def _exec_batch(conn, insert, batch, attempts=8):
    """执行一批 INSERT IGNORE；超时/断连时重连重试（IGNORE 幂等）。"""
    from django.db import OperationalError, InterfaceError

    delay = 5
    for i in range(attempts):
        try:
            with conn.cursor() as cur:
                cur.executemany(insert, batch)
            conn.commit()
            return
        except (OperationalError, InterfaceError) as exc:
            print(f'  批次失败({str(exc)[:80]}); {delay}s 后重试 {i + 1}/{attempts}', flush=True)
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass
            time.sleep(delay)
            delay = min(delay * 2, 120)
    raise RuntimeError('批次多次重试仍失败')


def _load_staging_executemany(conn, path, skip_ids=None, batch_size=10000):
    insert = (
        f"INSERT IGNORE INTO {STAGING} (v2_id, evalue, start, stop, score, status, date, "
        "ipr_id, ipr_desc, go_annotations, pathway_annotations) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"
    )
    skip_ids = skip_ids or set()
    batch = []
    total = 0
    skipped = 0
    with open(path, encoding='utf-8') as f:
        for line in f:
            cols = line.rstrip('\n').split('\t')
            if len(cols) < 11:
                continue
            v2_id = int(cols[0])
            if v2_id in skip_ids:
                skipped += 1
                continue
            ev = None if cols[1] == '\\N' else _to_float(cols[1])
            batch.append(tuple([v2_id, ev] + cols[2:11]))
            if len(batch) >= batch_size:
                _exec_batch(conn, insert, batch)
                total += len(batch)
                batch.clear()
                print(f'  staging 插入 {total:,} 行 (跳过已有 {skipped:,})', flush=True)
        if batch:
            _exec_batch(conn, insert, batch)
            total += len(batch)
    print(f'  staging 插入完成: 本次 {total:,} 行, 跳过已有 {skipped:,}', flush=True)
    return total


def load_staging(conn, path, method='auto', skip_ids=None):
    if method == 'executemany' or skip_ids:
        print('  使用分批 executemany 载入 staging', flush=True)
        return _load_staging_executemany(conn, path, skip_ids=skip_ids)
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"LOAD DATA LOCAL INFILE %s INTO TABLE {STAGING} "
                "FIELDS TERMINATED BY '\\t' ESCAPED BY '\\\\' "
                "LINES TERMINATED BY '\\n' "
                "(v2_id, evalue, start, stop, score, status, date, ipr_id, ipr_desc, "
                "go_annotations, pathway_annotations)",
                [path],
            )
        conn.commit()
        with conn.cursor() as cur:
            cur.execute(f"SELECT COUNT(*) FROM {STAGING}")
            n = cur.fetchone()[0]
        print(f'  staging 载入(LOAD DATA) {n:,} 行', flush=True)
        return n
    except Exception as exc:  # noqa: BLE001 - local_infile 可能被禁用
        print(f'  LOAD DATA 失败({exc}); 回退 executemany', flush=True)
        conn.rollback()
        n = _load_staging_executemany(conn, path)
        print(f'  staging 载入(executemany) {n:,} 行', flush=True)
        return n


def apply_updates(conn, chunk=200_000):
    from django.db import OperationalError, InterfaceError

    update_sql = (
        "UPDATE gene_annotation_v2 ge "
        f"JOIN {STAGING} u ON u.v2_id = ge.id "
        "SET ge.evalue = u.evalue, "
        "ge.extra = JSON_SET(COALESCE(ge.extra, JSON_OBJECT()), "
        "'$.start', u.start, '$.stop', u.stop, '$.evalue', u.score, '$.score', u.score, "
        "'$.status', u.status, '$.date', u.date, '$.ipr_id', u.ipr_id, "
        "'$.ipr_desc', u.ipr_desc, '$.go_annotations', u.go_annotations, "
        "'$.pathway_annotations', u.pathway_annotations) "
        "WHERE u.v2_id >= %s AND u.v2_id < %s"
    )
    with conn.cursor() as cur:
        cur.execute(f"SELECT MIN(v2_id), MAX(v2_id) FROM {STAGING}")
        lo, hi = cur.fetchone()
    if lo is None:
        print('  staging 为空')
        return 0
    done = 0
    a = lo
    while a <= hi:
        b = a + chunk
        delay = 5
        for attempt in range(8):
            try:
                with conn.cursor() as cur:
                    cur.execute(update_sql, [a, b])
                    n = cur.rowcount
                conn.commit()
                break
            except (OperationalError, InterfaceError) as exc:
                print(f'  区间 [{a:,},{b:,}) 失败({str(exc)[:70]}); 重试 {attempt + 1}/8', flush=True)
                try:
                    conn.close()
                except Exception:  # noqa: BLE001
                    pass
                time.sleep(delay)
                delay = min(delay * 2, 120)
        else:
            raise RuntimeError(f'区间 [{a},{b}) 多次重试仍失败')
        done += n
        print(f'  区间 [{a:,}, {b:,}) 更新 {n:,} 行, 累计 {done:,}', flush=True)
        a = b
    return done


def main():
    parser = argparse.ArgumentParser(description='全库回填 InterProScan 坐标/证据')
    parser.add_argument('--tsv', default=DEFAULT_TSV)
    parser.add_argument('--updates', default=DEFAULT_UPDATES)
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--rebuild', action='store_true', help='忽略缓存，重新扫描 tsv')
    parser.add_argument('--load-method', choices=['auto', 'executemany'], default='auto',
                        help='staging 载入方式；LOAD DATA 异常时用 executemany')
    parser.add_argument('--reset-staging', action='store_true', help='清空 staging 重新载入')
    args = parser.parse_args()

    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'mysite.settings')
    django.setup()
    from django.db import connection

    # 大事务/高负载下放宽 socket 超时，避免 60s read_timeout 断连
    opts = connection.settings_dict.setdefault('OPTIONS', {})
    opts['read_timeout'] = 600
    opts['write_timeout'] = 600
    try:
        connection.close()
    except Exception:  # noqa: BLE001
        pass

    if args.rebuild or not (os.path.exists(args.updates) and os.path.getsize(args.updates) > 0):
        if not os.path.exists(args.tsv):
            parser.error(f'tsv 不存在: {args.tsv}')
        print('[1/3] 载入目标行 ...', flush=True)
        targets, wanted, stats = load_targets()
        print(f"  目标行 {stats['total']:,}, 无 query_internal {stats['no_internal']:,}, "
              f"可回填 key {stats['keys']:,}, 内部ID {stats['internals']:,}", flush=True)
        if not targets:
            print('  无目标，退出。')
            return
        print(f'[2/3] 扫描 tsv {args.tsv} ...', flush=True)
        positions = scan_positions(args.tsv, wanted, targets)
        print('[3/3] 生成更新文件 ...', flush=True)
        build_updates_file(targets, positions, args.updates)
    else:
        print(f'[1-3] 复用已有更新文件 {args.updates}', flush=True)

    if args.dry_run:
        with open(args.updates, encoding='utf-8') as f:
            n = sum(1 for _ in f)
        print(f'  dry-run: 待更新 {n:,} 行，未写库')
        return

    print('[4/5] 建 staging 并载入 ...', flush=True)
    ensure_staging(connection, reset=args.reset_staging)
    existing = set() if args.reset_staging else _existing_ids(connection)
    print(f'  staging 已有 {len(existing):,} 行，续跑剩余', flush=True)
    load_staging(connection, args.updates, method=args.load_method, skip_ids=existing)
    print('[5/5] 集合式回填 ...', flush=True)
    done = apply_updates(connection)
    with connection.cursor() as cur:
        cur.execute(f"DROP TABLE IF EXISTS {STAGING}")
    connection.commit()
    print(f'  完成: 更新 {done:,} 行', flush=True)


if __name__ == '__main__':
    main()
