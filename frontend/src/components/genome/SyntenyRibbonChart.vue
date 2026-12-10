<template>
  <div class="ribbon-chart-wrap">
    <svg
      class="ribbon-svg"
      :viewBox="`0 0 ${layout.width} ${layout.height}`"
      preserveAspectRatio="xMidYMid meet"
      role="img"
    >
      <!-- 上行：源基因组染色体条（横向）；下行：目标基因组染色体条 -->
      <text :x="AXIS_PAD - 6" :y="14" text-anchor="start" class="axis-title">{{ sourceTitle }}</text>
      <text :x="layout.width - AXIS_PAD + 6" :y="14" text-anchor="end" class="axis-title">{{ targetTitle }}</text>
      <g
        v-for="axis in layout.sourceAxis"
        :key="`s-${axis.chr}`"
        @mouseenter="onChrHover('source', axis.chr)"
        @mouseleave="onChrHoverLeave()"
      >
        <rect
          :x="axis.x"
          :y="sourceRowY"
          :width="axis.width"
          :height="chrWidth"
          :class="['chr-bar', { active: isActiveChr('source', axis.chr) }]"
        />
        <text
          :x="axis.x + axis.width / 2"
          :y="sourceLabelY(axis.chr)"
          text-anchor="middle"
          class="chr-label"
        >{{ axis.chr }}</text>
      </g>
      <g
        v-for="axis in layout.targetAxis"
        :key="`t-${axis.chr}`"
        @mouseenter="onChrHover('target', axis.chr)"
        @mouseleave="onChrHoverLeave()"
      >
        <rect
          :x="axis.x"
          :y="targetRowY"
          :width="axis.width"
          :height="chrWidth"
          :class="['chr-bar', 'target', { active: isActiveChr('target', axis.chr) }]"
        />
        <text
          :x="axis.x + axis.width / 2"
          :y="targetLabelY(axis.chr)"
          text-anchor="middle"
          class="chr-label"
        >{{ axis.chr }}</text>
      </g>
      <!-- 共线块色带：两端为块在两侧染色体的真实坐标（曲线形态，竖直流向上/下两行）。
         指定 block 高亮（highlightBlockIds），其余降透明度近乎不可见；选中/悬停时按现有逻辑压暗。 -->
      <g>
        <path
          v-for="(block, i) in layout.blocks"
          :key="`b-${i}`"
          :d="ribbonPath(block)"
          :class="[
            'ribbon-band',
            {
              // 仅对“实际高亮块”加 highlighted 样式；悬停块优先展示，
              // 其他块在有选中/悬停/显式高亮时降透明度。
              highlighted: block.highlighted || highlightSet.has(block.id),
              // 悬停染色体时，触及该染色体的块换色强调，其他块压暗
              'chr-hover':
                activeChr !== null &&
                touchesChr(block, activeChr) &&
                !highlightSet.has(block.id) &&
                block !== activeBlock &&
                block !== props.selectedBlock,
              dimmed:
                (hasSelected && block !== props.selectedBlock && block !== activeBlock) ||
                (!!activeBlock && block !== activeBlock) ||
                (isExplicitlyHighlighted && !highlightSet.has(block.id) && block !== activeBlock) ||
                (activeChr !== null && !touchesChr(block, activeChr)),
            },
          ]"
          @click="onBlockClick(block)"
          @mouseenter="onBlockHover(block)"
          @mouseleave="onBlockHoverLeave()"
        >
          <title>{{ blockTitle(block) }}</title>
        </path>
      </g>
    </svg>
    <div class="ribbon-legend">
      <span class="legend-dot source"></span>
      <span>{{ sourceTitle }}</span>
      <span class="legend-dot target"></span>
      <span>{{ targetTitle }}</span>
      <span v-if="layout.clickHint" class="click-hint">{{ layout.clickHint }}</span>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import type { RibbonBlock, RibbonChrAxis, RibbonLayout, RibbonRenderBlock } from './syntenyRibbon'

const props = defineProps<{
  layout: RibbonLayout
  sourceTitle?: string
  targetTitle?: string
  selectedBlock?: RibbonRenderBlock | RibbonBlock | null
  /** 指定高亮的块 id 列表（指定块高亮，其余块降透明度近乎不可见） */
  highlightBlockIds?: string[]
}>()

/** 高亮块集合：普通 highlighted 态与组件显式指定的块合并判断 */
const highlightSet = computed(() => {
  const set = new Set<string>()
  for (const b of props.layout.blocks) {
    if (b.highlighted) set.add(b.id)
  }
  for (const id of props.highlightBlockIds ?? []) set.add(id)
  return set
})

const isExplicitlyHighlighted = computed(() => Boolean(highlightSet.value.size))

const emit = defineEmits<{
  (e: 'block-click', block: RibbonRenderBlock): void
}>()

/** 与布局层 AXIS_MARGIN_X 一致的左右边距（chr 条从该 x 起） */
const AXIS_PAD = 24
const chrWidth = 14
/** 染色体标签行距：染色体过多时标签分两行错开摆放，避免相邻 id 重叠 */
const LABEL_STEP = 14
/** 上行（源）染色体条 y（下移一行给两行标签留出空间）；
 * 下行（目标）染色体条 y（靠近图底部，同样预留两行标签空间） */
const sourceRowY = AXIS_PAD + 24
const targetRowY = computed(() => props.layout.height - AXIS_PAD - chrWidth + 4 - LABEL_STEP)

/** 为每条染色体分配标签行号：按 x 顺序贪心放置，当前行放不下就换到下一行。
 * 相邻标签的估算宽度用字符数 × 6.2px，两行足够让 D 亚组这种密集染色体 id 错开。 */
function assignLabelRows(axes: RibbonChrAxis[]): Map<string, number> {
  const rows: number[] = [-Infinity, -Infinity]
  const rowOf = new Map<string, number>()
  for (const axis of axes) {
    const half = (axis.chr.length * 6.2) / 2 + 3
    const left = axis.x + axis.width / 2 - half
    const right = axis.x + axis.width / 2 + half
    let row = 0
    while (row < rows.length - 1 && left < (rows[row] ?? -Infinity)) row += 1
    rows[row] = Math.max(rows[row] ?? -Infinity, right)
    rowOf.set(axis.chr, row)
  }
  return rowOf
}

const sourceLabelRows = computed(() => assignLabelRows(props.layout.sourceAxis))
const targetLabelRows = computed(() => assignLabelRows(props.layout.targetAxis))
/** 源行标签：紧贴染色体条上方，按分配到的行号向上错开 */
const sourceLabelY = (chr: string): number =>
  sourceRowY - 4 - (sourceLabelRows.value.get(chr) ?? 0) * LABEL_STEP
/** 目标行标签：紧贴染色体条下方，按分配到的行号向下错开 */
const targetLabelY = (chr: string): number =>
  targetRowY.value + chrWidth + 12 + (targetLabelRows.value.get(chr) ?? 0) * LABEL_STEP

/** 选中的块存在时压暗其余色带（区域/基因检索：不属于指定块的色带降透明度） */
const hasSelected = computed(() => Boolean(props.selectedBlock))

/** 全基因组模式下鼠标悬停的块：悬停块保持高亮，其余非悬停块降透明度 */
const activeBlock = ref<RibbonRenderBlock | null>(null)
const onBlockHover = (block: RibbonRenderBlock): void => {
  activeBlock.value = block
}
const onBlockHoverLeave = (): void => {
  activeBlock.value = null
}

/** 鼠标悬停染色体条：非该染色体的块全部压暗，便于聚焦单条染色体的共线关系 */
const activeChr = ref<{ side: 'source' | 'target'; chr: string } | null>(null)
const onChrHover = (side: 'source' | 'target', chr: string): void => {
  activeChr.value = { side, chr }
}
const onChrHoverLeave = (): void => {
  activeChr.value = null
}
/** 块是否触及当前悬停染色体（source 或 target 任一端在该染色体上即触及） */
const touchesChr = (
  block: RibbonRenderBlock,
  chr: { side: 'source' | 'target'; chr: string },
): boolean => (chr.side === 'source' ? block.sourceChr : block.targetChr) === chr.chr
const isActiveChr = (
  side: 'source' | 'target',
  chr: string,
): boolean => activeChr.value?.side === side && activeChr.value.chr === chr

/** 把色带两端点连成曲线：上下两行水平基线之间夹一条带状曲线。
 * 上边界从源端 (xS, yTop) 曲线到目标端 (xT, yBottom)，向中间（下行方向）内凸；
 * 下边界从目标端 (xTe, yBottom) 曲线回源端 (xSe, yTop)，向中间（上行方向）内凸；
 * 上下两行基线之间保留水平直边，形成连续的带状曲线。 */
const ribbonPath = (block: RibbonRenderBlock): string => {
  const yTop = sourceRowY + chrWidth + 2
  const yBottom = targetRowY.value - 2
  const xS = Math.min(block.sourceX1, block.sourceX2)
  const xSe = Math.max(block.sourceX1, block.sourceX2)
  const xT = Math.min(block.targetX1, block.targetX2)
  const xTe = Math.max(block.targetX1, block.targetX2)
  const cx1 = (xS + xT) / 2
  const cx2 = (xTe + xSe) / 2
  const lift = Math.max(4, Math.min(14, (yBottom - yTop) / 2 - 4))
  return [
    `M ${xS} ${yTop}`,
    `C ${cx1} ${yTop + lift}, ${cx1} ${yBottom}, ${xT} ${yBottom}`,
    `L ${xTe} ${yBottom}`,
    `C ${cx2} ${yBottom - lift}, ${cx2} ${yTop}, ${xSe} ${yTop}`,
    `L ${xS} ${yTop}`,
    'Z',
  ].join(' ')
}

const blockTitle = (block: RibbonRenderBlock): string => {
  const dir = block.strand === '-' ? '(-)' : '(+)'
  return [
    `${block.sourceChr}:${block.sourceStart}-${block.sourceEnd} -> ${block.targetChr}:${block.targetStart}-${block.targetEnd} ${dir}`,
    `${block.s1} ~ ${block.t1}`,
    `${block.s2} ~ ${block.t2}`,
    `score: ${block.score}`,
  ].join('\n')
}

const onBlockClick = (block: RibbonRenderBlock) => {
  emit('block-click', block)
}
</script>

<style scoped>
.ribbon-chart-wrap {
  width: 100%;
  overflow-x: auto;
}

.ribbon-svg {
  display: block;
  width: 100%;
  min-width: 720px;
  height: auto;
}

.axis-title {
  font-size: 13px;
  font-weight: 600;
  fill: #495057;
}

.chr-bar {
  fill: #3a6ea5;
  rx: 3;
}

.chr-bar.target {
  fill: #eb6834;
}

.chr-bar.active {
  filter: brightness(1.25);
}

.chr-label {
  font-size: 11px;
  fill: #495057;
}

.ribbon-band {
  fill: rgba(58, 110, 165, 0.18);
  stroke: rgba(58, 110, 165, 0.5);
  stroke-width: 0.6;
  cursor: pointer;
  transition: fill-opacity 0.15s ease;
}

.ribbon-band:hover {
  fill: rgba(58, 110, 165, 0.4);
}

.ribbon-band.highlighted {
  fill: rgba(235, 104, 52, 0.35);
  stroke: #eb6834;
  stroke-width: 1.4;
}

/* 悬停染色体时：触及该染色体的块改色强调，其余块整体降低透明度 */
.ribbon-band.chr-hover {
  fill: rgba(64, 158, 255, 0.42);
  stroke: rgba(64, 158, 255, 0.95);
  stroke-width: 1.2;
  fill-opacity: 1;
  stroke-opacity: 1;
}

.ribbon-band.dimmed {
  fill-opacity: 0.03;
  stroke-opacity: 0.06;
}

.ribbon-legend {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 8px;
  font-size: 12px;
  color: #6c757d;
}

.legend-dot {
  display: inline-block;
  width: 12px;
  height: 12px;
  border-radius: 3px;
}

.legend-dot.source { background: #3a6ea5; }
.legend-dot.target { background: #eb6834; }

.click-hint {
  margin-left: auto;
  font-size: 12px;
  color: #adb5bd;
}
</style>
