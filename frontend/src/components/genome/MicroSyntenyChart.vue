<template>
  <div class="micro-synteny">
    <div v-if="layout" class="micro-synteny-head">
      <span class="micro-synteny-source">
        {{ t('ref') }}: {{ layout.sourceLabel }}
      </span>
      <span v-if="blockLabelsText" class="micro-block-labels">{{ blockLabelsText }}</span>
      <span class="micro-synteny-arrow">↔</span>
      <span class="micro-synteny-target">
        {{ t('query') }}: {{ layout.targetLabel }}
      </span>
      <span class="micro-synteny-window">{{ layout.windowLabel }}</span>
    </div>

    <div v-if="layout" class="micro-synteny-chart">
      <!-- 多 block：纵向堆叠展示各共线性块——source 轨道居中，各 block 的 target 轨道分别在上/下，
           每个 block 用浅色标签区分，保证两个块在图上可区分 -->
      <svg
        v-if="multiBlock"
        class="micro-svg"
        :viewBox="stackedViewBox"
        role="img"
        :aria-label="t('synteny_gene_level_chart')"
      >
        <!-- 顶层 block（首个 block）的 target 轨道 -->
        <g v-for="row in topBlockRows" :key="'top-' + row.blockId" class="micro-block-track">
          <line class="micro-block-divider" x1="132" :y1="row.y" x2="1168" :y2="row.y" />
          <g class="micro-block-label">
            <rect x="118" :y="row.y - 22" width="180" height="18" rx="3" fill="#eaf2fb" stroke="#b8d0e3" />
            <text x="128" :y="row.y - 13" class="micro-block-label-text top">{{ row.label }}</text>
          </g>
          <g
            v-for="box in row.target"
            :key="'ttg-' + row.blockId + '-' + box.gene.id"
            class="micro-gene"
            :class="{ query: isGeneQueryBox(box), nested: isNestedBox(box) }"
            role="button"
            tabindex="0"
            @click.stop="openGeneDetail(box)"
            @keydown.enter="openGeneDetail(box)"
          >
            <title>
              {{ box.gene.id }}: {{ box.gene.chr }}:{{ box.gene.start }}-{{ box.gene.end }}
              · {{ box.gene.strand }} · {{ box.gene.block_id }}
              <template v-if="isNestedBox(box)">（嵌套基因）</template>
            </title>
            <rect
              :x="box.x"
              :y="row.y + (box.y - TGT_Y)"
              :width="box.width"
              :height="20"
              rx="2"
              :fill="isNestedBox(box) ? '#c9ddf0' : '#eb6834'"
              :stroke="isNestedBox(box) ? '#2c5282' : '#1f2d3d'"
              :stroke-width="isNestedBox(box) ? 1.5 : (isGeneQueryBox(box) ? 2 : 0)"
            />
          </g>
        </g>
        <!-- source 轨道（居中，包含所有 block 的 source 基因盒与共线连线） -->
        <g class="micro-source-track">
          <line x1="132" :y1="STACK_MID_Y" x2="1168" :y2="STACK_MID_Y" stroke="#ced4da" />
          <g v-for="tick in layout.sourceTicks" :key="'st-' + tick.x">
            <line :x1="tick.x" :y1="STACK_MID_Y" :x2="tick.x" :y2="STACK_MID_Y + 6" stroke="#adb5bd" />
            <text :x="tick.x" :y="STACK_MID_Y + 20" class="axis-tick" text-anchor="middle">{{ tick.label }}</text>
          </g>
          <!-- 共线连线：从居中 source 轨道连到对应 block 的 target 轨道 -->
          <g v-for="link in layout.links" :key="link.id" class="micro-link" :class="{ query: link.query, inverted: link.inverted }">
            <title>
              {{ link.source.gene.id }} ({{ link.source.gene.chr }}:{{ link.source.gene.start }}-{{ link.source.gene.end }})
              ↔
              {{ link.target.gene.id }} ({{ link.target.gene.chr }}:{{ link.target.gene.start }}-{{ link.target.gene.end }})
              <template v-if="link.inverted">· {{ t('synteny_micro_inversion_hint') }}</template>
            </title>
            <path :d="stackedLinkPath(link)" class="micro-link-hit" />
            <path :d="stackedLinkPath(link)" class="micro-link-line" :class="{ query: link.query, inverted: link.inverted, 'micro-link-highlight': isLinkHighlighted(link) }" />
          </g>
          <!-- source 基因盒：查询基因高亮为当前基因，嵌套基因浅色+深色描边区分 -->
          <g
            v-for="box in layout.source"
            :key="'s-' + box.gene.id"
            class="micro-gene"
            :class="{ query: isGeneQueryBox(box), nested: isNestedBox(box) }"
            role="button"
            tabindex="0"
            @click.stop="openGeneDetail(box)"
            @keydown.enter="openGeneDetail(box)"
          >
            <title>
              {{ box.gene.id }}: {{ box.gene.chr }}:{{ box.gene.start }}-{{ box.gene.end }}
              · {{ box.gene.strand }} · {{ box.gene.block_id }}
              <template v-if="isNestedBox(box)">（嵌套基因）</template>
            </title>
            <rect
              :x="box.x"
              :y="STACK_MID_Y + (box.y - SRC_Y)"
              :width="box.width"
              :height="20"
              rx="2"
              :fill="isNestedBox(box) ? '#c9ddf0' : '#3a6ea5'"
              :stroke="isNestedBox(box) ? '#2c5282' : '#1f2d3d'"
              :stroke-width="isNestedBox(box) ? 1.5 : (isGeneQueryBox(box) ? 2 : 0)"
            />
          </g>
        </g>
        <!-- 底部 block（其余 block）的 target 轨道：依次从上到下堆叠，与顶层 block 区分 -->
        <g v-for="row in bottomBlockRows" :key="'bot-' + row.blockId" class="micro-block-track">
          <line class="micro-block-divider" x1="132" :y1="row.y" x2="1168" :y2="row.y" />
          <g class="micro-block-label">
            <rect x="118" :y="row.y - 22" width="180" height="18" rx="3" fill="#e7f4ea" stroke="#bcd9c4" />
            <text x="128" :y="row.y - 13" class="micro-block-label-text bottom">{{ row.label }}</text>
          </g>
          <g
            v-for="box in row.target"
            :key="'btg-' + row.blockId + '-' + box.gene.id"
            class="micro-gene"
            :class="{ query: isGeneQueryBox(box), nested: isNestedBox(box) }"
            role="button"
            tabindex="0"
            @click.stop="openGeneDetail(box)"
            @keydown.enter="openGeneDetail(box)"
          >
            <title>
              {{ box.gene.id }}: {{ box.gene.chr }}:{{ box.gene.start }}-{{ box.gene.end }}
              · {{ box.gene.strand }} · {{ box.gene.block_id }}
              <template v-if="isNestedBox(box)">（嵌套基因）</template>
            </title>
            <rect
              :x="box.x"
              :y="row.y + (box.y - TGT_Y)"
              :width="box.width"
              :height="20"
              rx="2"
              :fill="isNestedBox(box) ? '#c9ddf0' : '#eb6834'"
              :stroke="isNestedBox(box) ? '#2c5282' : '#1f2d3d'"
              :stroke-width="isNestedBox(box) ? 1.5 : (isGeneQueryBox(box) ? 2 : 0)"
            />
          </g>
        </g>
      </svg>
      <svg
        v-else
        class="micro-svg"
        viewBox="0 0 1200 380"
        role="img"
        :aria-label="t('synteny_gene_level_chart')"
      >
        <!-- 两条轨道的中轴线与坐标刻度 -->
        <line x1="132" y1="118" x2="1168" y2="118" stroke="#ced4da" />
        <line x1="132" y1="288" x2="1168" y2="288" stroke="#ced4da" />
        <text x="12" y="70" class="track-label">Ref · {{ layout.sourceLabel }}</text>
        <!-- Query 轨道标签放到 query 轴刻度下方（贴着图表底部），
             避免与两条轨道之间的共线连线在中部区域重叠 -->
        <text x="12" y="330" class="track-label">Query · {{ layout.targetLabel }}</text>
        <g v-for="tick in layout.sourceTicks" :key="'st-' + tick.x">
          <line :x1="tick.x" y1="118" :x2="tick.x" y2="124" stroke="#adb5bd" />
          <text :x="tick.x" y="138" class="axis-tick" text-anchor="middle">{{ tick.label }}</text>
        </g>
        <g v-for="tick in layout.targetTicks" :key="'tt-' + tick.x">
          <line :x1="tick.x" y1="288" :x2="tick.x" y2="294" stroke="#adb5bd" />
          <text :x="tick.x" y="308" class="axis-tick" text-anchor="middle">{{ tick.label }}</text>
        </g>

        <!-- 共线基因连线：全部渲染，点击表格行仅对当前选中的连线加高亮类，
             其它连线保持普通显示，不再按选中状态隐藏 -->
        <g v-for="link in layout.links" :key="link.id" class="micro-link" :class="{ query: link.query, inverted: link.inverted }">
          <title>
            {{ link.source.gene.id }} ({{ link.source.gene.chr }}:{{ link.source.gene.start }}-{{ link.source.gene.end }})
            ↔
            {{ link.target.gene.id }} ({{ link.target.gene.chr }}:{{ link.target.gene.start }}-{{ link.target.gene.end }})
            <template v-if="link.inverted">· {{ t('synteny_micro_inversion_hint') }}</template>
          </title>
          <path :d="link.path" class="micro-link-hit" />
          <path :d="link.path" class="micro-link-line" :class="{ query: link.query, inverted: link.inverted, 'micro-link-highlight': isLinkHighlighted(link) }" />
        </g>

        <!-- source 轨道基因盒：查询基因高亮为当前基因，点击进入基因详情；
             嵌套基因（被同轨道其他基因完全包裹）用浅色+深色描边区分，而不是只高亮单个基因 -->
        <g
          v-for="box in layout.source"
          :key="'s-' + box.gene.id"
          class="micro-gene"
          :class="{
            query: isGeneQueryBox(box),
            nested: isNestedBox(box),
          }"
          role="button"
          tabindex="0"
          @click.stop="openGeneDetail(box)"
          @keydown.enter="openGeneDetail(box)"
        >
          <title>
            {{ box.gene.id }}: {{ box.gene.chr }}:{{ box.gene.start }}-{{ box.gene.end }}
            · {{ box.gene.strand }} · {{ box.gene.block_id }}
            <template v-if="isNestedBox(box)">（嵌套基因）</template>
          </title>
          <rect
            :x="box.x"
            :y="box.y"
            :width="box.width"
            :height="20"
            rx="2"
            :fill="isNestedBox(box) ? '#c9ddf0' : '#3a6ea5'"
            :stroke="isNestedBox(box) ? '#2c5282' : '#1f2d3d'"
            :stroke-width="isNestedBox(box) ? 1.5 : (isGeneQueryBox(box) ? 2 : 0)"
          />
        </g>

        <!-- target 轨道基因盒：查询基因高亮为当前基因，点击进入基因详情；
             嵌套基因（被同轨道其他基因完全包裹）用浅色+深色描边区分 -->
        <g
          v-for="box in layout.target"
          :key="'t-' + box.gene.id"
          class="micro-gene"
          :class="{
            query: isGeneQueryBox(box),
            nested: isNestedBox(box),
          }"
          role="button"
          tabindex="0"
          @click.stop="openGeneDetail(box)"
          @keydown.enter="openGeneDetail(box)"
        >
          <title>
            {{ box.gene.id }}: {{ box.gene.chr }}:{{ box.gene.start }}-{{ box.gene.end }}
            · {{ box.gene.strand }} · {{ box.gene.block_id }}
            <template v-if="isNestedBox(box)">（嵌套基因）</template>
          </title>
          <rect
            :x="box.x"
            :y="box.y"
            :width="box.width"
            :height="20"
            rx="2"
            :fill="isNestedBox(box) ? '#c9ddf0' : '#eb6834'"
            :stroke="isNestedBox(box) ? '#2c5282' : '#1f2d3d'"
            :stroke-width="isNestedBox(box) ? 1.5 : (isGeneQueryBox(box) ? 2 : 0)"
          />
        </g>
      </svg>

      <div class="micro-legend">
        <span><i class="micro-swatch source"></i>{{ t('ref') }} gene</span>
        <span><i class="micro-swatch target"></i>{{ t('query') }} gene</span>
        <span><i class="micro-line-swatch"></i>{{ t('synteny_micro_pair_hint') }}</span>
        <span><i class="micro-line-swatch inverted"></i>{{ t('synteny_micro_inversion_hint') }}</span>
        <span v-if="queryGene" class="micro-query-tag">{{ t('synteny_query_gene') }}</span>
      </div>
    </div>

    <div v-if="layout" class="micro-table-wrap">
      <div class="micro-table-toolbar">
        <el-checkbox v-model="onlyQuery" size="small">
          {{ t('synteny_micro_only_query') }}
        </el-checkbox>
        <span class="micro-table-count">
          {{ t('synteny_micro_pair_count', { total: highlightedPairs.length, shown: pagedPairs.length }) }}
        </span>
      </div>
      <!-- 单 block：微共线性表格展示一级（共线对）表格，保持与多 block 一致的交互与现有行为 -->
      <el-table
        v-if="!hasMultipleBlocks"
        :data="pagedPairs"
        size="small"
        style="width: 100%"
        :row-class-name="queryRowClass"
        @row-click="onTableRowClick"
      >
        <el-table-column prop="blockId" :label="t('synteny_block_id')" min-width="110" />
        <el-table-column :label="t('ref') + ' ' + t('gene_id')" min-width="160">
          <template #default="scope">
            <span :class="{ 'text-query': scope.row.query }">{{ scope.row.sourceGene }}</span>
          </template>
        </el-table-column>
        <el-table-column :label="t('query') + ' ' + t('gene_id')" min-width="160">
          <template #default="scope">
            <span :class="{ 'text-query': scope.row.query }">{{ scope.row.targetGene }}</span>
          </template>
        </el-table-column>
        <el-table-column :label="t('ref') + ' ' + t('genome_position')" min-width="190">
          <template #default="scope">{{ scope.row.sourcePosition }}</template>
        </el-table-column>
        <el-table-column :label="t('query') + ' ' + t('genome_position')" min-width="190">
          <template #default="scope">{{ scope.row.targetPosition }}</template>
        </el-table-column>
      </el-table>
      <!-- 多 block：两级表格，第一级为不同 block 的汇总行，第二级展开每个 block 的基因对 -->
      <template v-else-if="hasMultipleBlocks">
        <el-table
          :data="pairTableRows"
          size="small"
          style="width: 100%"
          :row-class-name="pairBlockRowClass"
          @row-click="onPairBlockRowClick"
        >
          <el-table-column prop="blockId" :label="t('synteny_block_id')" min-width="110" />
          <el-table-column prop="sourceRegion" :label="t('ref') + ' ' + t('genome_position')" min-width="190" />
          <el-table-column prop="targetRegion" :label="t('query') + ' ' + t('genome_position')" min-width="190" />
          <el-table-column :label="t('synteny_gene_pair_count')" width="150">
            <template #default="{ row }">{{ row.pairs.length }}</template>
          </el-table-column>
          <el-table-column type="expand">
            <template #default="{ row }">
              <div class="micro-pair-block-rows">
                <el-table
                  :data="row.pairs"
                  size="small"
                  style="width: 100%"
                  :row-class-name="pairRowClass"
                  @row-click="pairRowClick"
                >
                  <el-table-column prop="blockId" :label="t('synteny_block_id')" min-width="110" />
                  <el-table-column :label="t('ref') + ' ' + t('gene_id')" min-width="160">
                    <template #default="scope">
                      <span :class="{ 'query-row': scope.row.query }">{{ scope.row.sourceGene }}</span>
                    </template>
                  </el-table-column>
                  <el-table-column :label="t('query') + ' ' + t('gene_id')" min-width="160">
                    <template #default="scope">
                      <span :class="{ 'query-row': scope.row.query }">{{ scope.row.targetGene }}</span>
                    </template>
                  </el-table-column>
                  <el-table-column :label="t('ref') + ' ' + t('genome_position')" min-width="190">
                    <template #default="scope">{{ scope.row.sourcePosition }}</template>
                  </el-table-column>
                  <el-table-column :label="t('query') + ' ' + t('genome_position')" min-width="190">
                    <template #default="scope">{{ scope.row.targetPosition }}</template>
                  </el-table-column>
                </el-table>
              </div>
            </template>
          </el-table-column>
        </el-table>
      </template>
      <!-- 分页替代固定 max-height 滚动：固定高度容易让人误以为数据只有一屏（仅单 block 一级表格需要分页） -->
      <div v-if="!hasMultipleBlocks && highlightedPairs.length > pageSize" class="micro-table-pager">
        <el-pagination
          v-model:current-page="page"
          :page-size="pageSize"
          :total="highlightedPairs.length"
          layout="total, prev, pager, next"
          size="small"
          background
        />
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import { buildMicroPairRows, buildPairBlockRows } from './microSynteny'
import type {
  MicroGeneBox,
  MicroLayout,
  MicroPairLink,
  MicroPairRow,
  PairBlockRow,
} from './microSynteny'

const router = useRouter()

// 微共线性图分页状态（与 IdSearchResultsView 保持一致）
const page = ref(1)
const pageSize = 10

const props = withDefaults(defineProps<{
  /** 微共线性布局数据 */
  layout: MicroLayout | null
  /** 当前查询基因 ID（用于表格与图谱中高亮本基因） */
  queryGeneId?: string
  /** 共线性源/目标基因组 ID（用于点击表格跳转共线性页面 gene 级视图） */
  sourceId?: string
  targetId?: string
  /** 默认是否只显示当前基因的共线对：基因详情页 true，基因组共线性页 false */
  onlyQueryDefault?: boolean
  /** 表格行点击：跳转到 /genome/synteny 的 gene 级共线性视图 */
  rowClick?: (row: MicroPairRow) => void
  /** 基因盒点击：由宿主页面实现基因详情跳转（缺省无操作） */
  geneClick?: (box: MicroGeneBox) => void
}>(), {
  queryGeneId: '',
  sourceId: '',
  targetId: '',
  onlyQueryDefault: false,
  rowClick: undefined,
  geneClick: undefined,
})

const { t } = useI18n()

/** 由布局生成的共线基因对表格数据（与图谱同源，保证展示一致） */
const pairs = computed<MicroPairRow[]>(() => buildMicroPairRows(props.layout))

/** 是否仅显示当前查询基因的共线对。true=默认只显示当前基因（基因详情页默认行为），false=默认展示全部（基因组共线性页默认行为）。 */
const onlyQuery = ref(props.onlyQueryDefault)

/** 当前焦点基因ID：优先 props.queryGeneId，其次 layout 中第一个 query: true 的基因，如果都没有则为空 */
const currentFocusGeneId = computed(() => {
  // 优先使用 props 查询基因ID
  if (props.queryGeneId) return props.queryGeneId
  // 其次从 layout 中查找第一个 query: true 的基因
  if (props.layout) {
    for (const box of [...props.layout.source, ...props.layout.target]) {
      if (box.query) return box.gene.id
    }
  }
  return ''
})

/** 当前查询基因 id（优先布局中的 query 标记，其次 props.queryGeneId） */
const currentQueryGeneId = computed(() => props.queryGeneId || queryGeneIdFromLayout.value)

const queryGeneIdFromLayout = computed(() => {
  if (!props.layout) return ''
  for (const box of [...props.layout.source, ...props.layout.target]) {
    if (box.query) return box.gene.id
  }
  return ''
})

/** 判断基因盒是否被同轨道的其他基因盒完全包裹（嵌套关系）。
 * 同一轨道 y 固定、高度一致，只需比较 x 区间：外盒 x 区间严格覆盖内盒 x 区间，
 * 即视为真正包裹。包裹的小基因在图上上移（box.y 已由布局层偏移），呈现
 * “大基因在下、小基因在上”的视觉效果。 */
function isFullyContaining(outer: MicroGeneBox, inner: MicroGeneBox): boolean {
  // 外盒 x 区间严格覆盖内盒 x 区间，即为真正包裹（同轨道 y 相同，无需比较 y）
  return (
    outer.x <= inner.x &&
    outer.x + outer.width > inner.x + inner.width
  )
}

/** 判断当前基因盒是否被同轨道其他基因盒完全包裹（嵌套基因） */
function isNestedBox(box: MicroGeneBox): boolean {
  const layout = props.layout
  if (!layout) return false
  const track = box.role === 'source' ? layout.source : layout.target
  for (const other of track) {
    if (other === box) continue
    // 多 block 时各 block 的基因盒各自铺满绘图区，跨 block 的 x 区间不可比，只在同一 block 内判定嵌套
    if (other.gene.block_id !== box.gene.block_id) continue
    if (isFullyContaining(other, box)) return true
  }
  return false
}

/** 判断基因盒是否应被高亮为查询基因连接伙伴。
 * 如果 box.query 为真，或者该基因 ID 与当前焦点基因有共线连接，则高亮。 */
function isGeneQueryBox(box: MicroGeneBox): boolean {
  if (!props.layout || !currentFocusGeneId.value) return box.query
  // 检查该基因是否在任何链接中与焦点基因相连
  const focusGeneId = currentFocusGeneId.value
  for (const link of props.layout.links) {
    const sourceConnected = link.source.gene.id === focusGeneId
    const targetConnected = link.target.gene.id === focusGeneId
    if (sourceConnected || targetConnected) {
      // 焦点基因的一端是该链接的源基因，检查另一端是否是当前盒子
      const otherEndIsThisBox =
        (link.source.gene.id === focusGeneId && link.target.gene.id === box.gene.id) ||
        (link.target.gene.id === focusGeneId && link.source.gene.id === box.gene.id)
      if (otherEndIsThisBox) return true
    }
  }
  return box.query
}

/** 当前高亮的共线对（单选切换）：默认展示第一对（a-b），点击表格其它行切换为该对；
 * 只展示当前选中的共线对，其它共线对隐藏；同一行再点保持该选中状态（不做取消，避免误清空）。 */
const highlightedLinkKey = ref<string | null>(null)

/** 判断某条共线连线是否应被高亮：与当前选中的共线对 id 一致 */
function isLinkHighlighted(link: MicroPairLink): boolean {
  return highlightedLinkKey.value === link.id
}

/** 当前应展示的共线对：onlyQuery=true 时仅展示与查询基因相关的行；
 * false 时展示全部行。点击表格行仅切换图谱连线高亮，不筛选表格数据，
 * 保持表格完整不收缩。 */
const highlightedPairs = computed<MicroPairRow[]>(() => {
  if (onlyQuery.value) {
    const qid = currentQueryGeneId.value
    if (!qid) return pairs.value
    return pairs.value.filter(
      (p) => p.query || p.sourceGene === qid || p.targetGene === qid,
    )
  }
  return pairs.value
})

/** 是否存在多个共线性 block：只有多个 block 时才启用两级（block 汇总 + 块内基因）表格，
 * 单 block 时保持一级（共线对）表格，避免展示层级冗余 */
const hasMultipleBlocks = computed(() => {
  const blockIds = new Set(pairs.value.map((p) => p.blockId))
  return blockIds.size > 1
})

/** 多 block 堆叠布局：source 轨道居中，其余 block 的 target 轨道分别在上/下。
 * 轨道坐标（viewBox 1200 × stackedViewBox 高度内）：顶层 62、source 居中 150、底部从 300 起依次堆叠。 */
const multiBlock = computed(() => hasMultipleBlocks.value)
const STACK_TOP_Y = 62
const STACK_MID_Y = 150
const STACK_BOT_START = 300
const STACK_GAP = 24
const GENE_HEIGHT = 20
const SRC_Y = 92
const TGT_Y = 262
const stackedViewBox = '0 0 1200 360'

/** 按 block_id 分组 gene 盒与共线连线：保持 block 在连线中首次出现的顺序，
 * 后续补充只有基因盒的 block；分组依据与配对表格一致（block_id）。 */
const blocksByBlock = computed(() => {
  const layout = props.layout
  if (!layout) return []
  const sourceBoxes = layout.source ?? []
  const targetBoxes = layout.target ?? []
  const links = layout.links ?? []
  const sourceByBlock = new Map<string, MicroGeneBox[]>()
  const targetByBlock = new Map<string, MicroGeneBox[]>()
  const linksByBlock = new Map<string, MicroPairLink[]>()
  const pushBox = (map: Map<string, MicroGeneBox[]>, blockId: string, box: MicroGeneBox) => {
    const arr = map.get(blockId) ?? []
    arr.push(box)
    map.set(blockId, arr)
  }
  const pushLink = (map: Map<string, MicroPairLink[]>, blockId: string, link: MicroPairLink) => {
    const arr = map.get(blockId) ?? []
    arr.push(link)
    map.set(blockId, arr)
  }
  for (const box of sourceBoxes) pushBox(sourceByBlock, box.gene?.block_id || '', box)
  for (const box of targetBoxes) pushBox(targetByBlock, box.gene?.block_id || '', box)
  for (const link of links) pushLink(linksByBlock, link.source.gene?.block_id || '', link)
  const order: string[] = []
  const seen = new Set<string>()
  const pushOrder = (blockId: string) => {
    if (blockId && !seen.has(blockId)) {
      seen.add(blockId)
      order.push(blockId)
    }
  }
  for (const link of links) pushOrder(link.source.gene?.block_id || '')
  for (const box of sourceBoxes) pushOrder(box.gene?.block_id || '')
  for (const box of targetBoxes) pushOrder(box.gene?.block_id || '')
  return order.map((blockId) => ({
    blockId,
    label: blockId,
    source: sourceByBlock.get(blockId) ?? [],
    target: targetByBlock.get(blockId) ?? [],
    links: linksByBlock.get(blockId) ?? [],
  }))
})

/** 多 block 堆叠布局：顶层 = 第一个 block 的 target 轨道，底部 = 其余 block 的 target 轨道（依次堆叠） */
const topBlockRows = computed(() =>
  blocksByBlock.value.slice(0, 1).map((block) => ({ ...block, y: STACK_TOP_Y })),
)
const bottomBlockRows = computed(() =>
  blocksByBlock.value
    .slice(1)
    .map((block, index) => ({ ...block, y: STACK_BOT_START + index * STACK_GAP })),
)

/** 图头 block 标签：顶层 block 在上、其余 block 在底部，与堆叠布局一致 */
const blockLabelsText = computed(() => {
  if (!multiBlock.value) return ''
  const topLabel = topBlockRows.value[0]?.label ?? ''
  const bottomLabels = bottomBlockRows.value.map((row) => row.label).join(' · ')
  const bottom = bottomLabels ? ` · ${bottomLabels} ↓` : ''
  return `${topLabel} ↑${bottom}`
})

/** 共线连线目标轨道所在 y：命中该 block 的 target 轨道区，否则回退到 source（居中）轨道 */
function targetRowY(link: MicroPairLink): number {
  const targetBlockId = link.target.gene?.block_id || ''
  for (const row of [...topBlockRows.value, ...bottomBlockRows.value]) {
    if (row.blockId === targetBlockId) return row.y
  }
  return STACK_MID_Y
}

/** 多 block 堆叠布局的共线连线路径：从居中 source 轨道连到对应 block 的 target 轨道，曲线方向随目标上下 */
function stackedLinkPath(link: MicroPairLink): string {
  const source = link.source
  const target = link.target
  const y1 = STACK_MID_Y + (source.y - SRC_Y) + GENE_HEIGHT
  const y2 = targetRowY(link) + (target.y - TGT_Y)
  const dir = y2 > y1 ? 1 : -1
  const sx = source.x + source.width / 2
  const tx = target.x + target.width / 2
  return `M ${sx} ${y1} C ${sx} ${y1 + dir * 16}, ${tx} ${y2 + dir * 10}, ${tx} ${y2}`
}

/** 多 block 两级表格的第一级行：按 blockId 汇总（保持 block 首次出现顺序），
 * 每个 block 对应若干共线对（汇总在 expand 行中展示）；多 block 时由
 * buildPairBlockRows 统一生成，与原始共线对数据同源保证展示一致 */
const pairTableRows = computed<PairBlockRow[]>(() => buildPairBlockRows(pairs.value))

const pagedPairs = computed<MicroPairRow[]>(() => {
  const start = (page.value - 1) * pageSize
  return highlightedPairs.value.slice(start, start + pageSize)
})

watch([highlightedPairs, () => props.layout], () => {
  page.value = 1
})

/** 表格行样式：
 * - 命中当前基因的共线对整行标红（图上连线为蓝色查询色，表格用红色强调本基因的共线对）；
 * - 当前选中高亮的共线对整行加粗（与图谱连线高亮联动）。 */
const queryRowClass = ({ row }: { row: MicroPairRow }): string => {
  const classes: string[] = []
  if (
    row.query ||
    row.sourceGene === currentFocusGeneId.value ||
    row.targetGene === currentFocusGeneId.value
  ) {
    classes.push('query-row')
  }
  if (row.key === highlightedLinkKey.value) classes.push('row-highlighted')
  return classes.join(' ')
}

/** 表格行点击：单选切换微共线性图谱中对应共线对的高亮与展示（只展示当前选中对）。
 * 由宿主页面通过 rowClick 回调自行决定是否导航；若 rowClick 回调未提供，则仅切换高亮与展示，
 * 不跳转，避免与 ribbon 图表交互冲突。 */
function onTableRowClick(row: MicroPairRow): void {
  if (typeof props.rowClick === 'function') {
    props.rowClick(row)
    return
  }
  if (!row.key) return
  highlightedLinkKey.value = row.key
}

/** 多 block 两级表格第一级行（block 汇总行）点击：同样切换对应 block 下所有共线对的高亮，
 * 与二级展开行的行为保持一致 */
function onPairBlockRowClick(row: PairBlockRow): void {
  if (typeof props.rowClick === 'function' && row.pairs.length) {
    props.rowClick(row.pairs[0]!)
    return
  }
  for (const pair of row.pairs) {
    highlightedLinkKey.value = pair.key
  }
}

/** 二级展开行（单个共线对行）点击：与一级共线对行行为一致，切换高亮 */
function pairRowClick(row: MicroPairRow): void {
  onTableRowClick(row)
}

/** 多 block 两级表格行样式：命中当前基因的共线对整行标红；选中高亮的共线对整行加粗（与图谱连线高亮联动） */
function pairRowClass({ row }: { row: MicroPairRow }): string {
  const classes: string[] = []
  if (row.query || row.sourceGene === currentFocusGeneId.value || row.targetGene === currentFocusGeneId.value) {
    classes.push('query-row')
  }
  if (row.key === highlightedLinkKey.value) classes.push('row-highlighted')
  return classes.join(' ')
}

function pairBlockRowClass({ row }: { row: PairBlockRow }): string {
  return row.pairs.some((pair) =>
    pair.query || pair.sourceGene === currentFocusGeneId.value || pair.targetGene === currentFocusGeneId.value,
  ) ? 'pair-block-row-query' : ''
}

// 默认高亮查询基因所在的共线对：首次有数据时优先选中带 query 标记的那一对，
// 没有 query 标记时退回第一对；之后由用户点行切换。
watch(
  pairs,
  (list) => {
    if (highlightedLinkKey.value === null && list.length > 0) {
      const queryPair = list.find((p) => p.query)
      highlightedLinkKey.value = (queryPair ?? list[0])!.key
    }
  },
  { immediate: true }
)

/** 当前查询基因（优先 query 标记，其次 queryGeneId） */
const queryGene = computed(() => {
  if (!props.layout) return ''
  for (const link of props.layout.links) {
    if (link.query) return link.id
  }
  for (const box of [...props.layout.source, ...props.layout.target]) {
    if (box.query) return box.gene.id
  }
  return props.queryGeneId || currentFocusGeneId.value
})

/** 基因详情跳转：优先由宿主页面传入 geneClick 实现；否则保留为空操作 */
function openGeneDetail(box: MicroGeneBox): void {
  if (typeof props.geneClick === 'function') {
    props.geneClick(box)
    return
  }
  // 跳转逻辑由使用页面实现（复用现有基因详情打开逻辑）
}

/** 共线性页面 gene 级视图跳转：保留当前查询基因、源/目标基因组与检索模式，供表格/基因块点击跳转 */
function openSyntenyGeneView(queryGeneId: string, sourceId: string, targetId: string): void {
  router.push({
    name: 'GenomeSynteny',
    query: {
      gene_id: queryGeneId,
      source: sourceId,
      target: targetId,
      mode: 'gene',
    },
  })
}
</script>

<style scoped>
.micro-synteny-head {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 10px;
  font-size: 13px;
  color: #495057;
}

.micro-synteny-source {
  color: #3a6ea5;
  font-weight: 600;
}

.micro-synteny-arrow {
  color: #adb5bd;
  font-size: 12px;
}

.micro-synteny-target {
  color: #eb6834;
  font-weight: 600;
}

.micro-synteny-window {
  margin-left: auto;
  color: #6c757d;
  font-size: 12px;
}

/* 多 block 堆叠布局：block 标签与轨道分隔线（区分不同共线性块） */
.micro-block-labels {
  display: inline-flex;
  align-items: center;
  padding: 1px 8px;
  border: 1px solid #dee2e6;
  border-radius: 10px;
  background: #f8f9fa;
  color: #495057;
  font-size: 12px;
  font-weight: 600;
}

.micro-block-divider {
  stroke: #dee2e6;
  stroke-width: 1;
}

.micro-block-label-text {
  font-size: 12px;
  font-weight: 600;
}

.micro-block-label-text.top {
  fill: #1f4e79;
}

.micro-block-label-text.bottom {
  fill: #1f5e2e;
}

.micro-synteny-chart {
  width: 100%;
  overflow-x: auto;
  padding: 0 0 8px;
}

.micro-svg {
  display: block;
  width: 100%;
  min-width: 720px;
  height: auto;
}

.track-label {
  font-size: 12px;
  font-weight: 600;
  fill: #495057;
}

.axis-tick {
  font-size: 10px;
  fill: #868e96;
}

.micro-gene {
  cursor: pointer;
}

.micro-gene.query rect {
  outline: 2px solid #3a6ea5;
  outline-offset: 1px;
}

/* 嵌套基因（被同轨道其他基因完全包裹）：浅色填充 + 深色描边区分，避免与常规基因混淆 */
.micro-gene.nested rect {
  fill: #c9ddf0;
  stroke: #2c5282;
  stroke-width: 1.5;
}
.micro-gene.nested.query rect {
  fill: #d4edf5;
  stroke: #1f2d3d;
  stroke-width: 2;
}

.micro-link {
  cursor: pointer;
  outline: none;
}

/* 细线：与桑葚图的宽带区分；hit 路径只扩大点击热区，不显示 */
.micro-link-line {
  fill: none;
  stroke: #5c7c9f;
  stroke-width: 1;
  stroke-opacity: 0.55;
  vector-effect: non-scaling-stroke;
  transition: stroke-opacity 0.15s ease, stroke-width 0.15s ease;
}

.micro-link-hit {
  fill: none;
  stroke: transparent;
  stroke-width: 10;
  pointer-events: stroke;
}

.micro-link.query .micro-link-line {
  stroke: #3a6ea5;
  stroke-width: 1.8;
  stroke-opacity: 0.95;
}

/* 倒位/重排：红色虚线，作为颜色之外的第二重编码 */
.micro-link.inverted .micro-link-line {
  stroke: #c92a2a;
  stroke-width: 1.2;
  stroke-opacity: 0.9;
  stroke-dasharray: 5 3;
}

.micro-link:hover .micro-link-line,
.micro-link:focus-visible .micro-link-line {
  stroke-width: 2;
  stroke-opacity: 1;
}

/* 表格行点击切换高亮：当前高亮对应的共线连线加粗并上色，与表格高亮联动。
   注意：倒位连线有 `.micro-link.inverted .micro-link-line`（0,3,0）、查询连线有
   `.micro-link.query .micro-link-line`（0,3,0）的更高优先级规则，单纯 `.micro-link-highlight`
   （0,1,0）会被覆盖，导致倒位/查询对的连线无法高亮。这里用匹配或更高的选择器把
   ink 高亮压过它们，并取消虚线，使选中态清晰可辨。 */
.micro-link .micro-link-line.micro-link-highlight,
.micro-link.query .micro-link-line.micro-link-highlight,
.micro-link.inverted .micro-link-line.micro-link-highlight {
  stroke: #c92a2a;
  stroke-width: 3;
  stroke-opacity: 1;
  stroke-dasharray: none;
}

.micro-legend {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 14px;
  margin-top: 8px;
  font-size: 13px;
  color: #495057;
}

.micro-legend > span {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.micro-swatch {
  display: inline-block;
  width: 12px;
  height: 12px;
  border-radius: 2px;
}

.micro-swatch.source { background: #3a6ea5; }
.micro-swatch.target { background: #eb6834; }

.micro-line-swatch {
  display: inline-block;
  width: 26px;
  height: 0;
  border-top: 1.5px solid #5c7c9f;
}

.micro-line-swatch.inverted {
  border-top-color: #c92a2a;
  border-top-style: dashed;
}

.micro-query-tag {
  margin-left: auto;
  font-size: 12px;
  color: #3a6ea5;
  font-weight: 600;
}

.micro-table-wrap {
  margin-top: 10px;
}

/* 表格工具条：仅显示当前基因开关 + 计数 */
.micro-table-toolbar {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 6px;
}

.micro-table-count {
  font-size: 12px;
  color: #adb5bd;
}

.micro-table-pager {
  display: flex;
  justify-content: flex-end;
  margin-top: 8px;
}

.text-query {
  color: #3a6ea5;
  font-weight: 600;
  background: rgba(58, 110, 165, 0.08);
  border-radius: 3px;
  padding: 1px 4px;
}

/* 当前基因的共线基因对整行标红 */
:deep(.el-table .query-row),
:deep(.el-table .query-row td.el-table__cell) {
  color: #c92a2a;
  font-weight: 600;
}

:deep(.el-table .query-row .text-query) {
  color: #c92a2a;
  background: rgba(201, 42, 42, 0.08);
}

/* 当前选中高亮的共线对：整行加粗（与图谱连线高亮联动），放在 query-row 之后以覆盖其 600 字重 */
:deep(.el-table .row-highlighted),
:deep(.el-table .row-highlighted td.el-table__cell) {
  font-weight: 800;
}

/* 多 block 两级表格第一级 block 汇总行：命中当前基因的 block 整行突出，与二级基因对表格的高亮联动 */
:deep(.el-table .pair-block-row-query),
:deep(.el-table .pair-block-row-query td.el-table__cell) {
  color: #c92a2a;
  background: rgba(201, 42, 42, 0.05);
  font-weight: 600;
}

/* 多 block 两级表格二级展开行：命中当前基因的基因对整行标红 */
:deep(.micro-pair-block-rows .el-table .query-row),
:deep(.micro-pair-block-rows .el-table .query-row td.el-table__cell) {
  color: #c92a2a;
  font-weight: 600;
}

/* 多 block 两级表格二级展开行中命中当前基因的基因标签高亮 */
:deep(.micro-pair-block-rows .el-table .text-query) {
  color: #3a6ea5;
  font-weight: 600;
  background: rgba(58, 110, 165, 0.08);
  border-radius: 3px;
  padding: 1px 4px;
}
</style>