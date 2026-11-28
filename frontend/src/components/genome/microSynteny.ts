/**
 * 微共线性（基因级）数据层与共享组件：
 * 基于后端 microsynteny 响应构建微共线性图谱布局（两条基因轨道 + 共线连线）与共线基因对表格数据，
 * 供 MicroSyntenyChart 渲染微共线性图与「与本基因有共线性的基因」表格，
 * 供基因详情页与共线性页面共用，保证两处展示与交互一致。
 */
import type { SyntenyTrackGene, MicrosyntenyResult } from '@/api'

/** 解析微共线性响应：按 block_id 聚合两侧基因，构建共线基因对与图谱布局数据
 * 供组件渲染微共线性图与表格，复用原共线性页面的内联绘制逻辑（不改动展示行为）。 */
export function parseMicroSyntenyData(
  data: MicrosyntenyResult | null,
  queryGeneId?: string,
): { layout: MicroLayout | null } | null {
  if (!data) return null
  const layout = buildMicroLayout(data, queryGeneId || '')
  return { layout }
}

/** 微共线性图谱布局（JCVI MCscan Microsynteny 风格：两条基因轨道 + 共线连线） */
export interface MicroLayout {
  source: MicroGeneBox[]
  target: MicroGeneBox[]
  links: MicroPairLink[]
  sourceLabel: string
  targetLabel: string
  sourceTicks: MicroAxisTick[]
  targetTicks: MicroAxisTick[]
  windowLabel: string
}

export interface MicroGeneBox {
  gene: SyntenyTrackGene
  role: 'source' | 'target'
  x: number
  width: number
  y: number
  query: boolean
}

export interface MicroPairLink {
  id: string
  source: MicroGeneBox
  target: MicroGeneBox
  path: string
  query: boolean
  inverted: boolean
}

export interface MicroAxisTick {
  x: number
  label: string
}

/** 一个共线基因对：本基因侧（source，通常为当前基因所在侧）与目标侧 */
export interface MicroPairRow {
  key: string
  sourceGene: string
  sourcePosition: string
  targetGene: string
  targetPosition: string
  blockId: string
  query?: boolean
}

const PLOT_LEFT = 132
const PLOT_RIGHT = 1168
const GENE_HEIGHT = 20
const SRC_Y = 92
const TGT_Y = 262
const PLOT_WIDTH = PLOT_RIGHT - PLOT_LEFT

/** 微共线性坐标轴刻度：1 位小数足够读数，不堆叠过多标签 */
function formatAxisBp(bp: number): string {
  return bp >= 1e6 ? `${(bp / 1e6).toFixed(1)} Mb` : `${(bp / 1e3).toFixed(0)} kb`
}

function geneSpan(genes: SyntenyTrackGene[]): { min: number; max: number } {
  const starts = genes.map((g) => g.start).filter(Number.isFinite)
  const ends = genes.map((g) => g.end).filter(Number.isFinite)
  if (!starts.length || !ends.length) return { min: 0, max: 1 }
  return { min: Math.min(...starts), max: Math.max(...ends) }
}

/** 微共线性布局：参照 JCVI MCscan Microsynteny visualization，
 * 画两条水平基因轨道（source / target），基因按基因组坐标排布，共线基因对用曲线连接。
 * 查询基因所在共线性块可能包含数百个基因，这里只截取查询基因上下游各 25 个基因，
 * 保持局部微共线性可读；目标轨道按相同 order 区间对齐。 */
export function buildMicroLayout(data: MicrosyntenyResult, queryGeneId: string): MicroLayout | null {
  const srcAll = data.tracks?.source ?? []
  const tgtAll = data.tracks?.target ?? []
  if (!srcAll.length && !tgtAll.length) return null

  const queries = new Set(data.query_genes ?? [])
  const queryGene =
    srcAll.find((g) => g.query || queries.has(g.id)) ??
    tgtAll.find((g) => g.query || queries.has(g.id)) ??
    null
  const blockId = queryGene?.block_id || srcAll[0]?.block_id || tgtAll[0]?.block_id
  const srcBlock = srcAll.filter((g) => !blockId || g.block_id === blockId).sort(
    (a, b) => a.order - b.order,
  )
  const tgtBlock = tgtAll
    .filter((g) => !blockId || g.block_id === blockId)
    .sort((a, b) => a.order - b.order)
  const queryInSource = !!queryGene && srcBlock.some((g) => g.id === queryGene.id)
  const anchor = queryInSource ? srcBlock : tgtBlock
  const anchorIndex = queryGene ? anchor.findIndex((g) => g.id === queryGene.id) : -1

  let srcShown: SyntenyTrackGene[]
  let tgtShown: SyntenyTrackGene[]
  const flank = 25
  if (anchorIndex >= 0) {
    const start = Math.max(0, anchorIndex - flank)
    const slice = anchor.slice(start, anchorIndex + flank + 1)
    const minOrder = Math.min(...slice.map((g) => g.order))
    const maxOrder = Math.max(...slice.map((g) => g.order))
    srcShown = queryInSource ? slice : srcBlock.filter(
      (g) => g.order >= minOrder && g.order <= maxOrder,
    )
    tgtShown = queryInSource ? tgtBlock.filter(
      (g) => g.order >= minOrder && g.order <= maxOrder,
    ) : slice
  } else {
    srcShown = srcBlock.slice(0, flank * 2 + 1)
    tgtShown = tgtBlock.slice(0, flank * 2 + 1)
  }
  if (!srcShown.length) srcShown = srcAll.slice(0, flank * 2 + 1)
  if (!tgtShown.length) tgtShown = tgtAll.slice(0, flank * 2 + 1)

  const toBox = (
    g: SyntenyTrackGene,
    role: 'source' | 'target',
    range: { min: number; max: number },
    y: number,
  ): MicroGeneBox => {
    const span = Math.max(1, range.max - range.min)
    const x = PLOT_LEFT + ((g.start - range.min) / span) * PLOT_WIDTH
    const width = Math.max(2.5, Math.min(60, ((g.end - g.start) / span) * PLOT_WIDTH))
    return {
      gene: g,
      role,
      x,
      width,
      y,
      query: g.query || queries.has(g.id),
    }
  }
  const source = srcShown.map((g) => toBox(g, 'source', geneSpan(srcShown), SRC_Y))
  const target = tgtShown.map((g) => toBox(g, 'target', geneSpan(tgtShown), TGT_Y))

  /** 嵌套基因：小基因在上（y 向上抬升到完全高于包裹它的大基因），大基因在下（保持轨道 y 位置）。
   * 同轨道内若一个基因盒的 x 区间被另一个完全包裹，则被包裹的小基因上移一个基因高度再加间隙，
   * 让它完整地落在包裹它的大基因上方，实现“大基因在下、小基因在上”的清晰视觉。 */
  function offsetNestedBoxes(boxes: MicroGeneBox[], trackY: number): void {
    for (const box of boxes) {
      const isNested = boxes.some(
        (other) =>
          other !== box &&
          other.x <= box.x &&
          other.x + other.width >= box.x + box.width
      )
      if (isNested) box.y = trackY - GENE_HEIGHT - 4
    }
  }
  offsetNestedBoxes(source, SRC_Y)
  offsetNestedBoxes(target, TGT_Y)
  const tgtByOrder = new Map(
    target.map((b) => [`${b.gene.block_id}#${b.gene.order}`, b]),
  )
  const links: MicroPairLink[] = []
  const pairTrace: { link: MicroPairLink; sourceStart: number; targetStart: number }[] = []
  for (const s of source) {
    const key = `${s.gene.block_id}#${s.gene.order}`
    const t = tgtByOrder.get(key)
    if (!t) continue
    const sx = s.x + s.width / 2
    const tx = t.x + t.width / 2
    // 连线起点/终点贴到基因盒自身底边，嵌套基因上移后仍与连线相连（普通基因 y 不变，等价于原常量）
    const y1 = s.y + GENE_HEIGHT
    const y2 = t.y
    const link: MicroPairLink = {
      id: `${key}-${s.gene.id}-${t.gene.id}`,
      source: s,
      target: t,
      path: `M ${sx} ${y1} C ${sx} 170, ${tx} 205, ${tx} ${y2}`,
      query: s.query || t.query,
      inverted: false,
    }
    links.push(link)
    pairTrace.push({ link, sourceStart: s.gene.start, targetStart: t.gene.start })
  }
  // 倒位判定：相邻两对共线基因，源基因组坐标同向变化而目标基因组坐标反向变化，
  // 说明这一小段在目标基因组中发生了倒位/重排；把相邻两条连线一起标成倒位色。
  for (let i = 1; i < pairTrace.length; i++) {
    const prev = pairTrace[i - 1]!
    const cur = pairTrace[i]!
    const sourceDir = Math.sign(cur.sourceStart - prev.sourceStart)
    const targetDir = Math.sign(cur.targetStart - prev.targetStart)
    if (sourceDir !== 0 && targetDir !== 0 && sourceDir !== targetDir) {
      prev.link.inverted = true
      cur.link.inverted = true
    }
  }
  const ticks = (range: { min: number; max: number }): MicroAxisTick[] =>
    Array.from({ length: 5 }, (_, i) => {
      const value = range.min + ((range.max - range.min) * i) / 4
      return {
        x: PLOT_LEFT + (PLOT_WIDTH * i) / 4,
        label: formatAxisBp(value),
      }
    })
  const srcChr = srcShown[0]?.chr || ''
  const tgtChr = tgtShown[0]?.chr || ''
  const srcRange = geneSpan(srcShown)
  const tgtRange = geneSpan(tgtShown)
  return {
    source,
    target,
    links,
    sourceLabel: `${srcChr}:${formatAxisBp(srcRange.min)}-${formatAxisBp(srcRange.max)}`,
    targetLabel: `${tgtChr}:${formatAxisBp(tgtRange.min)}-${formatAxisBp(tgtRange.max)}`,
    sourceTicks: ticks(srcRange),
    targetTicks: ticks(tgtRange),
    windowLabel: `${source.length} ↔ ${target.length}`,
  }
}

/** 微共线性图配对的表格行（与 buildMicroLayout 结果对齐，用于无障碍替代视图） */
export interface MicroPairRow {
  key: string
  sourceGene: string
  sourcePosition: string
  targetGene: string
  targetPosition: string
  blockId: string
  query?: boolean
}

/** 微共线性两级表格（多 block）的第一级 block 汇总行：第一级为不同 block 的汇总行，
 * 第二级为每个 block 展开的共线对行（与 buildMicroPairRows 结果同源） */
export interface PairBlockRow {
  key: string
  blockId: string
  sourceRegion: string
  targetRegion: string
  /** 该 block 下的所有共线对行（二级表展开用） */
  pairs: MicroPairRow[]
}

export function buildPairBlockRows(
  rows: MicroPairRow[],
): PairBlockRow[] {
  const byBlock = new Map<string, PairBlockRow>()
  const blockOrder: string[] = []
  for (const row of rows) {
    let item = byBlock.get(row.blockId)
    if (!item) {
      item = {
        key: `pair-block-${row.blockId}`,
        blockId: row.blockId,
        sourceRegion: row.sourcePosition || '—',
        targetRegion: row.targetPosition || '—',
        pairs: [],
      }
      byBlock.set(row.blockId, item)
      blockOrder.push(row.blockId)
    }
    item.pairs.push(row)
  }
  return blockOrder.map((blockId) => byBlock.get(blockId)!)
}

/** 微共线性图配对的表格行（与 buildMicroLayout 结果对齐，用于无障碍替代视图） */
export function buildMicroPairRows(
  layout: MicroLayout | null,
): MicroPairRow[] {
  if (!layout) return []
  const rows: MicroPairRow[] = []
  for (const link of layout.links) {
    rows.push({
      key: link.id,
      sourceGene: link.source.gene.id,
      sourcePosition: `${link.source.gene.chr}:${link.source.gene.start}-${link.source.gene.end}`,
      targetGene: link.target.gene.id,
      targetPosition: `${link.target.gene.chr}:${link.target.gene.start}-${link.target.gene.end}`,
      blockId: link.source.gene.block_id || '',
      query: link.query,
    })
  }
  return rows
}
