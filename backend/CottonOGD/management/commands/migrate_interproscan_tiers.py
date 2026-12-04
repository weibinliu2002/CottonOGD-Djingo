"""将生产库存量 InterProScan(domain) 行重建为按成员库 source + source.level 三级标注。

存储方案（用户确认版）：
- annotation_source：每个 InterProScan 成员库一行（pfam/cdd/smart/...），
  级别由 source.level 标注；L1（IPR）统一用 'interproscan'；
- annotation_entry 只保留 accession + source_id；name/description/
  category/metadata/level 均不存，描述由 SQLite 字典提供；
- gene_annotation_v2.extra 仅保留 {"ipr": "IPR..."}（有 IPR 的行）；
- 不存储 Start/End/Score/E-value/GO/Pathway。

实现说明：库连接 read_timeout=60s，且 gene_annotation_v2 约 53M 行，
故不做全局聚合/DISTINCT，而是按 gene_id 键集分页流式扫描 legacy 行
（索引 (gene_id) 上顺序推进，单条查询都很短）。

幂等：按基因区间先删目标 source 旧行再写入；重跑安全。
用法：
    python manage.py migrate_interproscan_tiers --batch-size 5000
    python manage.py migrate_interproscan_tiers --dry-run
    python manage.py migrate_interproscan_tiers --force   # 清空目标 source 后全量重建
"""
from __future__ import annotations

import json
import time

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from CottonOGD.models import AnnotationSource
from CottonOGD.server.annotations.interproscan.config import (
    LEVEL_L1, LEVEL_L2, LEVEL_L3, SOURCE_NAME,
    classify_analysis, analysis_source, SOURCE_LEVELS,
)
from CottonOGD.server.annotations.interproscan.pipeline import (
    _ensure_source_id, _ensure_entries, _insert_v2, _existing_pairs,
)

LEGACY_SOURCES = ('domain',)


def _clean(value) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text == '-':
        return None
    return text


def _norm_ipr(value) -> str | None:
    v = _clean(value)
    if not v:
        return None
    return v if v.upper().startswith('IPR') else None


def _desc_key(value) -> str:
    return ' '.join(str(value or '').split()).lower()


class Command(BaseCommand):
    help = ('生产库存量 InterProScan(domain) 行 -> 各成员库 source '
            '+ annotation_source.level 三级标注（不新建表）')

    def add_arguments(self, parser):
        parser.add_argument('--batch-size', type=int, default=5000,
                            help='每批处理的 legacy 行数（默认 5000）')
        parser.add_argument('--dry-run', action='store_true',
                            help='只统计，不写库')
        parser.add_argument('--force', action='store_true',
                            help='目标 source 已有数据时先清空')
        parser.add_argument('--max-genes', type=int, default=0,
                            help='仅处理前 N 个基因（冒烟测试）')
        parser.add_argument('--drop-legacy', action='store_true',
                            help='重建完成后退役 legacy source（domain/unifire）')
        parser.add_argument('--keep-legacy', action='store_true',
                            help='保留 legacy domain 行（默认重建后按区间删除）')

    def handle(self, *args, **options):
        batch_size = max(100, int(options['batch_size']))
        dry_run = bool(options['dry_run'])
        force = bool(options['force'])
        max_genes = int(options['max_genes'] or 0)

        # 预先确保所有 InterProScan 成员库 source 行存在并标注 level
        target_ids = []
        for src_name, lvl in SOURCE_LEVELS.items():
            sid = _ensure_source_id(src_name, lvl)
            target_ids.append(sid)
        # L1 也在 SOURCE_LEVELS 中（interproscan）

        legacy_ids = list(AnnotationSource.objects.filter(
            name__in=LEGACY_SOURCES).values_list('id', flat=True))
        if not legacy_ids:
            raise CommandError('未找到 domain 来源')

        if not dry_run:
            self._check_targets(target_ids, force)

        stats = {
            'genes': 0, 'legacy_rows': 0, 'l1_rows': 0, 'l2_rows': 0,
            'l3_rows': 0, 'skipped_no_analysis': 0,
        }
        last_gene = 0
        started = time.time()
        since_log = 0

        while True:
            rows = self._fetch_batch(legacy_ids, last_gene, batch_size)
            if not rows:
                break
            hi = rows[-1][1]
            last_id = rows[-1][0]
            while True:
                more = self._fetch_gene_tail(legacy_ids, hi, last_id, batch_size)
                if not more:
                    break
                rows.extend(more)
                last_id = more[-1][0]
            lo = rows[0][1]
            last_gene = hi

            stats['legacy_rows'] += len(rows)
            tiers, skipped = self._build(rows)
            stats['skipped_no_analysis'] += skipped
            stats['genes'] += len({r[1] for r in rows})

            if not dry_run:
                with transaction.atomic():
                    self._delete_range(target_ids, lo, hi)
                    self._write(tiers)
                    if not options.get('keep_legacy'):
                        # 同一基因区间的 legacy 行已重建到各成员库 source
                        self._delete_legacy_range(legacy_ids, lo, hi)
            stats['l1_rows'] += len(tiers['l1'])
            stats['l2_rows'] += len(tiers['l2'])
            stats['l3_rows'] += len(tiers['l3'])
            since_log += len(rows)

            if max_genes and stats['genes'] >= max_genes:
                self.stdout.write(f'[max-genes] 达到 {max_genes}，停止')
                break

            if since_log >= 50_000:
                elapsed = time.time() - started
                rate = stats['legacy_rows'] / max(elapsed, 1)
                self.stdout.write(
                    f"  进度 gene_id>{last_gene:,} | 基因 {stats['genes']:,} | "
                    f"legacy {stats['legacy_rows']:,} 行 | "
                    f"L1 {stats['l1_rows']:,} L2 {stats['l2_rows']:,} "
                    f"L3 {stats['l3_rows']:,} | {rate:.0f} 行/s | "
                    f"剩余估计 {((18_438_068 - stats['legacy_rows']) / max(rate, 1)) / 3600:.1f}h | "
                    f"{elapsed:.0f}s")
                since_log = 0

        self.stdout.write(self.style.SUCCESS(
            f'完成: {json.dumps(stats, ensure_ascii=False)}'))
        self.stdout.write(f'耗时: {time.time() - started:.0f}s')

        if options.get('drop_legacy'):
            self._drop_legacy(legacy_ids)

    # ------------------------------------------------------------------
    def _drop_legacy(self, legacy_ids):
        """退役 legacy source（domain/unifire）及其条目/关联行。"""
        from CottonOGD.models import AnnotationEntry, GeneAnnotation
        names = list(AnnotationSource.objects.filter(
            id__in=legacy_ids).values_list('name', flat=True))
        extra = list(AnnotationSource.objects.filter(
            name='unifire').values_list('id', flat=True))
        ids = list(legacy_ids) + extra
        if not ids:
            return
        deleted_v2 = 0
        with connection.cursor() as cur:
            ph = ','.join(['%s'] * len(ids))
            cur.execute(
                f'DELETE FROM gene_annotation_v2 WHERE source_id IN ({ph})', ids)
            deleted_v2 = cur.rowcount
        deleted_entry = AnnotationEntry.objects.filter(source_id__in=ids).delete()[0]
        AnnotationSource.objects.filter(id__in=ids).delete()
        self.stdout.write(self.style.WARNING(
            f'[drop-legacy] 已退役来源 {names}：'
            f'v2 行 {deleted_v2}，entry {deleted_entry}'))

    def _check_targets(self, target_ids, force):
        """检查/清空目标 source 的存量行。

        注意：gene_annotation_v2 约 53M 行，source_id 上没有以它为前缀的索引，
        直接 `WHERE source_id IN (...)` 的 COUNT/DELETE 必超时（read_timeout=60s）。
        这里改为按 annotation_entry_id 走索引：先取目标 source 的 entry id
        （annotation_entry 上 (source_id, accession) 有索引），再按 entry id 分块删 v2 行。

        默认（不加 --force）为"续跑"语义：已重建区间的 legacy 行已被删除，
        对应的新行保留，不清空；本次只处理剩余的 legacy 行。
        """
        entry_ids = self._target_entry_ids(target_ids)
        existing = len(entry_ids)
        if existing and not force:
            self.stdout.write(
                f'[续跑] 目标 source 已有 {existing} 条 entry，'
                f'保留已重建区间，仅处理剩余 legacy 行')
            return
        if existing and force:
            self.stdout.write(f'[force] 清空目标 source {existing} 条 entry ...')
            deleted = self._delete_by_entry_ids(entry_ids)
            self.stdout.write(f'[force] 已删除 {deleted} 行')

    def _target_entry_ids(self, target_ids) -> list[int]:
        """目标 source 的 annotation_entry id 列表（走 (source_id, accession) 索引）。"""
        ids: list[int] = []
        with connection.cursor() as cur:
            for sid in target_ids:
                cur.execute(
                    'SELECT id FROM annotation_entry WHERE source_id=%s', [sid])
                ids.extend(int(r[0]) for r in cur.fetchall())
        return ids

    def _delete_by_entry_ids(self, entry_ids) -> int:
        """按 annotation_entry_id 分块删除 v2 行（走 annotation_entry_id 索引）。"""
        deleted = 0
        CHUNK = 2000
        with connection.cursor() as cur:
            for i in range(0, len(entry_ids), CHUNK):
                chunk = entry_ids[i:i + CHUNK]
                ph = ','.join(['%s'] * len(chunk))
                cur.execute(
                    f'DELETE FROM gene_annotation_v2 '
                    f'WHERE annotation_entry_id IN ({ph})', chunk)
                deleted += cur.rowcount
        return deleted

    def _fetch_batch(self, legacy_ids, last_gene, batch_size) -> list:
        ph = ','.join(['%s'] * len(legacy_ids))
        sql = (
            'SELECT ge.id, ge.gene_id, ae.accession, ge.extra '
            'FROM gene_annotation_v2 ge '
            'JOIN annotation_entry ae ON ae.id = ge.annotation_entry_id '
            f'WHERE ge.source_id IN ({ph}) AND ge.gene_id > %s '
            'ORDER BY ge.gene_id, ge.id LIMIT %s'
        )
        with connection.cursor() as cur:
            cur.execute(sql, [*legacy_ids, last_gene, batch_size])
            return list(cur.fetchall())

    def _fetch_gene_tail(self, legacy_ids, gene_id, last_id, batch_size) -> list:
        ph = ','.join(['%s'] * len(legacy_ids))
        sql = (
            'SELECT ge.id, ge.gene_id, ae.accession, ge.extra '
            'FROM gene_annotation_v2 ge '
            'JOIN annotation_entry ae ON ae.id = ge.annotation_entry_id '
            f'WHERE ge.source_id IN ({ph}) AND ge.gene_id = %s AND ge.id > %s '
            'ORDER BY ge.id LIMIT %s'
        )
        with connection.cursor() as cur:
            cur.execute(sql, [*legacy_ids, gene_id, last_id, batch_size])
            return list(cur.fetchall())

    def _build(self, rows) -> tuple[dict, int]:
        l1: dict[tuple, dict] = {}
        l2: dict[tuple, dict] = {}
        l3: dict[tuple, dict] = {}
        skipped = 0

        for _rid, gene_id, accession, extra in rows:
            if isinstance(extra, str):
                try:
                    ex = json.loads(extra)
                except ValueError:
                    ex = {}
            elif isinstance(extra, dict):
                ex = extra
            else:
                ex = {}
            analysis = _clean(ex.get('database'))
            sig = _clean(accession)
            if not sig:
                skipped += 1
                continue
            ipr = _norm_ipr(ex.get('ipr_id') or ex.get('ipr'))
            if not analysis:
                if ipr:
                    l1.setdefault((gene_id, ipr),
                                  {'gene_id': gene_id, 'ipr': ipr})
                else:
                    skipped += 1
                continue

            if ipr:
                l1.setdefault((gene_id, ipr), {'gene_id': gene_id, 'ipr': ipr})

            level, _sub = classify_analysis(analysis)
            if level == LEVEL_L2:
                key2 = (gene_id, analysis, sig)
                cur = l2.setdefault(
                    key2, {'gene_id': gene_id, 'analysis': analysis,
                           'sig': sig, 'ipr': ipr})
                if not cur.get('ipr') and ipr:
                    cur['ipr'] = ipr
            else:
                dk = _desc_key(_clean(ex.get('signature_description')) or
                               _clean(ex.get('sig_desc')))
                key3 = (gene_id, analysis, sig, dk)
                cur = l3.setdefault(
                    key3, {'gene_id': gene_id, 'analysis': analysis,
                           'sig': sig, 'ipr': ipr})
                if not cur.get('ipr') and ipr:
                    cur['ipr'] = ipr

        return {'l1': l1, 'l2': l2, 'l3': l3}, skipped

    def _delete_range(self, target_ids, lo, hi):
        with connection.cursor() as cur:
            ph = ','.join(['%s'] * len(target_ids))
            cur.execute(
                f'DELETE FROM gene_annotation_v2 WHERE source_id IN ({ph}) '
                'AND gene_id BETWEEN %s AND %s', [*target_ids, lo, hi])

    def _delete_legacy_range(self, legacy_ids, lo, hi):
        """删除已重建区间的 legacy 行（按 gene_id 区间，走索引）。"""
        with connection.cursor() as cur:
            ph = ','.join(['%s'] * len(legacy_ids))
            cur.execute(
                f'DELETE FROM gene_annotation_v2 WHERE source_id IN ({ph}) '
                'AND gene_id BETWEEN %s AND %s', [*legacy_ids, lo, hi])

    def _write(self, tiers):
        # L1：accession 即 IPR，source=interproscan
        src_l1 = _ensure_source_id(SOURCE_NAME, LEVEL_L1)
        e1 = _ensure_entries(src_l1, [r['ipr'] for r in tiers['l1'].values()])
        gene_ids = list({r['gene_id'] for r in tiers['l1'].values()})
        for bucket in (tiers['l2'], tiers['l3']):
            gene_ids.extend(r['gene_id'] for r in bucket.values())
        # 收集本批涉及的全部 source_id
        analyses = {r['analysis'] for r in tiers['l2'].values()} | \
                   {r['analysis'] for r in tiers['l3'].values()}
        all_src_ids = {src_l1}
        for a in analyses:
            sn, lvl = analysis_source(a)
            all_src_ids.add(_ensure_source_id(sn, lvl))
        existing = _existing_pairs(list(all_src_ids), list(set(gene_ids)))

        _insert_v2(src_l1, [
            (r['gene_id'], e1[r['ipr']], None)
            for r in tiers['l1'].values() if r['ipr'] in e1
        ], existing)

        for level, key in ((LEVEL_L2, 'l2'), (LEVEL_L3, 'l3')):
            by_src: dict[str, list] = {}
            for r in tiers[key].values():
                sn, _lvl = analysis_source(r['analysis'])
                by_src.setdefault(sn, []).append(r)
            for sn, recs in by_src.items():
                sid = _ensure_source_id(sn, SOURCE_LEVELS.get(sn, level))
                entries = _ensure_entries(sid, [r['sig'] for r in recs])
                _insert_v2(sid, [
                    (r['gene_id'], entries[r['sig']], r.get('ipr'))
                    for r in recs if r['sig'] in entries
                ], existing)
