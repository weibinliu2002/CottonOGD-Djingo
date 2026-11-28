/**
 * 共线性 ribbon（带状图）数据层：
 * - 解析 JCVI 输出的 anchors.simple（s1 s2 t1 t2 score strand）与两侧 .bed 坐标表
 * - 把块映射到上下两行横向染色体条的真实 bp 坐标布局，供 SyntenyRibbonChart 渲染
 *
 * 数据文件由后端 /synteny/<source>_to_<target>/work/<filename> 文件路由提供：
 * - work/<source_dotted>.<target_dotted>.anchors.simple（点号替换为下划线）
 * - work/<source_dotted>.bed / work/<target_dotted>.bed
 */

/** /synteny 文件路由不可用时的特征错误串（视图据此切换提示文案） */
export const SYNTENY_FILE_UNAVAILABLE = 'synteny file unavailable'

/** .bed 一行：chr start end gene_id score strand（0-based 起点，展示时 +1） */
export interface BedGene {
  chr: string
  start: number
  end: number
  gene: string
  strand: string
}

/** anchors.simple 中的一个共线块（四端点基因 + 坐标来自 bed 反查） */
export interface RibbonBlock {
  sourceChr: string
  targetChr: string
  sourceStart: number
  sourceEnd: number
  targetStart: number
  targetEnd: number
  /** 块首尾基因（anchors.simple 的 4 个端点，用于点击跳转与精确高亮） */
  s1: string
  s2: string
  t1: string
  t2: string
  score: number
  strand: string
  /** 块唯一标识（由四端点生成，用于组件高亮匹配） */
  id: string
}

export interface RibbonChrAxis {
  chr: string
  /** 染色体条在 SVG 中的水平区间（px） */
  x: number
  width: number
  /** 染色体实际长度（bp）；bed 缓存不足该染色体时用块坐标估计 */
  lengthBp: number
}

export interface RibbonLayout {
  width: number
  height: number
  sourceAxis: RibbonChrAxis[]
  targetAxis: RibbonChrAxis[]
  blocks: RibbonRenderBlock[]
  clickHint?: string
}

/** 渲染用块：在 RibbonBlock 基础上加两端像素坐标与高亮态 */
export interface RibbonRenderBlock extends RibbonBlock {
  sourceX1: number
  sourceX2: number
  targetX1: number
  targetX2: number
  highlighted: boolean
}

export type ChromosomeLengths = Record<string, number>

const pairDataCache = new Map<string, SyntenyPairData>()

export interface SyntenyPairData {
  anchors: RawAnchor[]
  sourceBed: Map<string, BedGene>
  targetBed: Map<string, BedGene>
}

interface RawAnchor {
  s1: string
  s2: string
  t1: string
  t2: string
  score: number
  strand: string
}

const fileCache = new Map<string, string>()

async function fetchText(uri: string): Promise<string> {
  const cached = fileCache.get(uri)
  if (cached !== undefined) return cached
  // httpInstance 对非 JSON 响应原样返回（见 http.js 拦截器），这里统一按文本处理
  const { default: httpInstance } = await import('@/utils/http.js')
  const res: any = await httpInstance.get(uri, { responseType: 'text' })
  const text = typeof res === 'string' ? res : String(res?.data ?? '')
  if (/^\s*<!DOCTYPE html|^\s*<html/i.test(text)) {
    // SPA 兜底 HTML：文件路由未命中
    throw new Error(SYNTENY_FILE_UNAVAILABLE)
  }
  fileCache.set(uri, text)
  return text
}

const dotted = (id: string) => id.replace(/\./g, '_')

/** 解析 .bed（gene_id -> BedGene） */
export function parseBed(text: string): Map<string, BedGene> {
  const bed = new Map<string, BedGene>()
  for (const line of text.split(/\r?\n/)) {
    if (!line || line.startsWith('#')) continue
    const cols = line.split('\t')
    if (cols.length < 4) continue
    const [chr = '', start, end, gene = '', score = '0', strand = '+'] = cols
    bed.set(gene, { chr, start: Number(start), end: Number(end), gene, strand: strand || '+' })
  }
  return bed
}

/** 解析 anchors.simple（tab 分隔 6 列；容忍多余空白与 -- 列数差异） */
export function parseAnchors(text: string): RawAnchor[] {
  const anchors: RawAnchor[] = []
  for (const line of text.split(/\r?\n/)) {
    if (!line || line.startsWith('#')) continue
    const cols = line.trim().split(/\s+/)
    if (cols.length < 4) continue
    const [s1 = '', s2 = '', t1 = '', t2 = '', score = '0', strand = '+'] = cols
    anchors.push({
      s1, s2, t1, t2,
      score: Number(score) || 0,
      strand: strand.startsWith('-') ? '-' : '+',
    })
  }
  return anchors
}

/** 加载一个基因组对的 anchors + 两侧 bed（带缓存）。文件缺失时抛 SYNTENY_FILE_UNAVAILABLE。 */
export async function loadSyntenyPairData(source: string, target: string): Promise<SyntenyPairData> {
  const key = `${source}|${target}`
  const cached = pairDataCache.get(key)
  if (cached) return cached
  const base = `/synteny/${source}_to_${target}/work`
  const [anchorsText, srcBedText, tgtBedText] = await Promise.all([
    fetchText(`${base}/${dotted(source)}.${dotted(target)}.anchors.simple`),
    fetchText(`${base}/${dotted(source)}.bed`),
    fetchText(`${base}/${dotted(target)}.bed`),
  ])
  const data: SyntenyPairData = {
    anchors: parseAnchors(anchorsText),
    sourceBed: parseBed(srcBedText),
    targetBed: parseBed(tgtBedText),
  }
  pairDataCache.set(key, data)
  return data
}

/** 染色体自然排序：数字段按数值，字母段按字典序（A01 < A02 < A10） */
export function compareChr(a: string, b: string): number {
  const pa = a.split(/(\d+)/)
  const pb = b.split(/(\d+)/)
  for (let i = 0; i < Math.max(pa.length, pb.length); i++) {
    const xa = pa[i] ?? ''
    const xb = pb[i] ?? ''
    const na = Number(xa)
    const nb = Number(xb)
    if (Number.isFinite(na) && Number.isFinite(nb) && xa !== '' && xb !== '') {
      if (na !== nb) return na - nb
    } else if (xa !== xb) {
      return xa < xb ? -1 : 1
    }
  }
  return 0
}

/** anchors + 两侧 bed -> RibbonBlock 列表（坐标取端点基因在 bed 中的跨度） */
export function toRibbonBlocks(
  anchors: RawAnchor[],
  sourceBed: Map<string, BedGene>,
  targetBed: Map<string, BedGene>,
): RibbonBlock[] {
  const blocks: RibbonBlock[] = []
  for (const a of anchors) {
    const s1 = sourceBed.get(a.s1)
    const s2 = sourceBed.get(a.s2)
    const t1 = targetBed.get(a.t1)
    const t2 = targetBed.get(a.t2)
    if (!s1 || !s2 || !t1 || !t2) continue
    // id 必须用端点基因 id 字符串：这里 s1/t1 等是 bed 反查出的对象，
    // 误用会把 id 拼成 "[object Object]|...|score|strand"，导致同分同向的块共享 id，
    // 高亮集合按 id 匹配时把无关块一起点亮（用户实测：点一个块高亮出两条无关色带）。
    const blockId = `${a.s1}|${a.s2}|${a.t1}|${a.t2}|${a.score}|${a.strand}`
    blocks.push({
      sourceChr: s1.chr,
      targetChr: t1.chr,
      sourceStart: Math.min(s1.start, s2.start),
      sourceEnd: Math.max(s1.end, s2.end),
      targetStart: Math.min(t1.start, t2.start),
      targetEnd: Math.max(t1.end, t2.end),
      s1: a.s1,
      s2: a.s2,
      t1: a.t1,
      t2: a.t2,
      score: a.score,
      strand: a.strand,
      id: blockId,
    })
  }
  return blocks
}

interface LayoutOptions {
  blocks: RibbonBlock[]
  sourceChrs: string[]
  targetChrs: string[]
  sourceLengths?: ChromosomeLengths
  targetLengths?: ChromosomeLengths
  width: number
  height: number
  showTicks?: boolean
  clickHint?: string
  isHighlight?: (b: RibbonBlock) => boolean
}

/** 染色体条区距 SVG 左右两边的边距（px），组件侧的行标题/条宽与其对齐 */
const AXIS_MARGIN_X = 24

/** 把块列表映射到上下两行横向染色体条：染色体条宽度 ∝ 真实 bp，色带两端取块的真实坐标 */
export function buildRibbonLayout(opts: LayoutOptions): RibbonLayout {
  const {
    blocks, sourceChrs, targetChrs,
    sourceLengths = {}, targetLengths = {},
    width, height, clickHint, isHighlight,
  } = opts

  // 每条染色体条占的宽度按其 bp 长度在总长中的比例分配（留出左右边距与间隙）
  const usable = Math.max(80, width - AXIS_MARGIN_X * 2)
  const gap = 6
  const spanOf = (lengths: ChromosomeLengths, chrs: string[], blocksOf: (chr: string) => number) => {
    const lengthsById = chrs.map((chr) => {
      const known = Number(lengths[chr])
      if (Number.isFinite(known) && known > 0) return known
      // .fai 缺失时用该染色体上块的最大坐标估计长度
      const maxCoord = blocksOf(chr)
      return maxCoord > 0 ? maxCoord : 1
    })
    const total = lengthsById.reduce((sum, len) => sum + len, 0) || 1
    const gaps = Math.max(0, chrs.length - 1) * gap
    const drawWidth = usable - gaps
    return chrs.map((chr, i) => {
      // lengthsById 与 chrs 同长，按索引取值必然存在；兜底 1 防御 noUncheckedIndexedAccess
      const lengthBp = lengthsById[i] ?? 1
      const widthI = Math.max(8, (lengthBp / total) * drawWidth)
      return { chr, lengthBp, widthI }
    })
  }

  const maxSrc = (chr: string) => Math.max(
    0, ...blocks.filter((b) => b.sourceChr === chr).map((b) => b.sourceEnd),
  )
  const maxTgt = (chr: string) => Math.max(
    0, ...blocks.filter((b) => b.targetChr === chr).map((b) => b.targetEnd),
  )

  const srcSpans = spanOf(sourceLengths, sourceChrs, maxSrc)
  const tgtSpans = spanOf(targetLengths, targetChrs, maxTgt)

  const sourceAxis: RibbonChrAxis[] = []
  let x = AXIS_MARGIN_X
  for (const span of srcSpans) {
    sourceAxis.push({ chr: span.chr, x, width: span.widthI, lengthBp: span.lengthBp })
    x += span.widthI + gap
  }
  const targetAxis: RibbonChrAxis[] = []
  x = AXIS_MARGIN_X
  for (const span of tgtSpans) {
    targetAxis.push({ chr: span.chr, x, width: span.widthI, lengthBp: span.lengthBp })
    x += span.widthI + gap
  }

  const srcAxisOf = new Map(sourceAxis.map((a) => [a.chr, a]))
  const tgtAxisOf = new Map(targetAxis.map((a) => [a.chr, a]))

  const renderBlocks: RibbonRenderBlock[] = blocks
    .filter((b) => srcAxisOf.has(b.sourceChr) && tgtAxisOf.has(b.targetChr))
    .map((b) => {
      const src = srcAxisOf.get(b.sourceChr)!
      const tgt = tgtAxisOf.get(b.targetChr)!
      const srcScale = src.width / (src.lengthBp || 1)
      const tgtScale = tgt.width / (tgt.lengthBp || 1)
      return {
        ...b,
        sourceX1: src.x + b.sourceStart * srcScale,
        sourceX2: src.x + b.sourceEnd * srcScale,
        targetX1: tgt.x + b.targetStart * tgtScale,
        targetX2: tgt.x + b.targetEnd * tgtScale,
        highlighted: isHighlight ? isHighlight(b) : false,
      }
    })

  return {
    width,
    height,
    sourceAxis,
    targetAxis,
    blocks: renderBlocks,
    clickHint,
  }
}
