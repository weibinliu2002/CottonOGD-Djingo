<template>
  <section class="charts-section">
    <div class="charts-header">
      <h2 class="section-title">{{ t('data_visualization') || 'Data Visualization' }}</h2>
      <!-- 当前生效的图表筛选（BUSCO 区间 / 物种），可单独移除 -->
      <div v-if="activeFilters.length" class="active-filter-tags">
        <span class="active-filter-label">Chart filter:</span>
        <el-tag
          v-for="f in activeFilters"
          :key="f.key"
          closable
          size="small"
          type="primary"
          effect="light"
          @close="clearFilter(f.key)"
        >
          {{ f.label }}: {{ f.value }}
        </el-tag>
        <el-button link size="small" type="primary" @click="clearAll">Clear all</el-button>
      </div>
    </div>
    <el-row :gutter="20">
      <el-col :xs="24" :lg="10"><el-card shadow="never" class="chart-card"><div ref="pieRef" class="chart-container" /></el-card></el-col>
      <el-col :xs="24" :lg="14"><el-card shadow="never" class="chart-card"><div ref="barRef" class="chart-container chart-container-wide" /></el-card></el-col>
    </el-row>
  </section>
</template>
<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import echarts from '@/utils/echarts'
import { useGenomeStore } from '@/stores/modules/genome'

export interface ChartFilters {
  busco: string
  cottonSpecies: string
}

/**
 * 图表数据始终基于全量（ploidy 过滤后）数据；
 * filters 仅用于高亮选中项（加粗/放大），不会让其他图元消失。
 */
const props = defineProps<{
  ploidy: string
  filters: ChartFilters
}>()
const emit = defineEmits<{ (e: 'update', patch: Partial<ChartFilters>): void }>()

const { t } = useI18n()
const store = useGenomeStore()
const pieRef = ref<HTMLElement>()
const barRef = ref<HTMLElement>()
let pie: echarts.ECharts | null = null
let bar: echarts.ECharts | null = null

const buscoBuckets = [
  { name: '≥95', min: 95, max: Infinity },
  { name: '90-95', min: 90, max: 95 },
  { name: '80-90', min: 80, max: 90 },
  { name: '70-80', min: 70, max: 80 },
  { name: '<70', min: -Infinity, max: 70 },
]

function normalize(value: string | undefined | null) {
  return String(value || '').trim().toLowerCase().replace(/[\s_-]+/g, '')
}
function matches(value: string | undefined, filter: string) {
  const row = normalize(value)
  const wanted = normalize(filter)
  if (!wanted) return true
  if (!row) return false
  if (row === wanted) return true
  if (wanted === 'diploid') return row.includes('diploid') || row.includes('2x') || row.includes('二倍')
  if (wanted === 'tetraploid') return row.includes('tetraploid') || row.includes('4x') || row.includes('四倍')
  return false
}

const rows = computed(() => store.speciesData.filter((row) => matches(row.Ploidy, props.ploidy)))

const busco = computed(() => {
  const bs = buscoBuckets.map((b) => ({ ...b, count: 0 }))
  rows.value.forEach((r) => {
    const n = parseFloat(r.Busco || '')
    if (!isNaN(n)) {
      const p = n <= 1 ? n * 100 : n
      const b = bs.find((x) => p >= x.min && p < x.max)
      if (b) b.count++
    }
  })
  return bs
})

const species = computed(() => {
  const c: Record<string, number> = {}
  rows.value.forEach((r) => {
    const n = r.Cotton_Species || r.name || r.alias || 'Unknown'
    c[n] = (c[n] || 0) + 1
  })
  return Object.entries(c).sort((a, b) => b[1] - a[1])
})

const speciesSizes = computed(() => {
  const sums: Record<string, number> = {}
  const counts: Record<string, number> = {}
  rows.value.forEach((r) => {
    const name = r.Cotton_Species || r.name || r.alias || 'Unknown'
    if (typeof r.Genome_size === 'number' && r.Genome_size > 0) {
      sums[name] = (sums[name] || 0) + r.Genome_size / 1e9
      counts[name] = (counts[name] || 0) + 1
    }
  })
  return species.value.map(([name]) =>
    counts[name] ? +((sums[name] ?? 0) / (counts[name] ?? 1)).toFixed(2) : 0,
  )
})

/** 当前生效的图表筛选标签 */
const activeFilters = computed(() => {
  const list: { key: keyof ChartFilters; label: string; value: string }[] = []
  if (props.filters.busco) list.push({ key: 'busco', label: 'BUSCO', value: props.filters.busco })
  if (props.filters.cottonSpecies) list.push({ key: 'cottonSpecies', label: 'Species', value: props.filters.cottonSpecies })
  return list
})

function clearFilter(key: keyof ChartFilters): void {
  emit('update', { [key]: '' })
}
function clearAll(): void {
  emit('update', { busco: '', cottonSpecies: '' })
}

function render() {
  pie?.dispose()
  bar?.dispose()
  const selectedBusco = props.filters.busco
  const selectedSpecies = props.filters.cottonSpecies

  // ---- 饼图：选中扇区外扩 + 标签加粗放大；其余扇区保持原样 ----
  if (pieRef.value && busco.value.some((b) => b.count)) {
    pie = echarts.init(pieRef.value)
    pie.setOption({
      title: { text: 'BUSCO Distribution', left: 'center', textStyle: { fontSize: 16 } },
      tooltip: { trigger: 'item', formatter: '{a} <br/>{b}: {c} ({d}%)' },
      legend: { orient: 'vertical', left: 'left', top: 'middle' },
      color: ['#F56C6C', '#E6A23C', '#909399', '#409EFF', '#67C23A'],
      series: [
        {
          name: 'BUSCO',
          type: 'pie',
          radius: ['40%', '70%'],
          center: ['60%', '55%'],
          selectedMode: 'single',
          selectedOffset: 14,
          select: {
            itemStyle: { shadowBlur: 12, shadowColor: 'rgba(0,0,0,0.35)' },
            label: { show: true, fontWeight: 'bold', fontSize: 15 },
          },
          itemStyle: { borderRadius: 6, borderColor: '#fff', borderWidth: 2 },
          label: { show: true, formatter: '{b}: {c}' },
          data: busco.value
            .filter((b) => b.count)
            .map((b) => {
              const active = selectedBusco === b.name
              return {
                name: b.name,
                value: b.count,
                selected: active,
                label: active ? { fontWeight: 'bold', fontSize: 15 } : undefined,
                itemStyle: active
                  ? { borderWidth: 3, borderColor: '#3a6ea5', shadowBlur: 10, shadowColor: 'rgba(58,110,165,0.45)' }
                  : undefined,
              }
            }),
        },
      ],
    })
    pie.on('click', (p: { name?: string }) => {
      if (!p.name) return
      // 联合筛选：再次点击同一扇区取消，否则切换
      emit('update', { busco: selectedBusco === p.name ? '' : p.name })
    })
  }

  // ---- 柱状+折线：选中柱加深描边放大 + 数字加粗；其余柱保持原样 ----
  if (barRef.value && species.value.length) {
    bar = echarts.init(barRef.value)
    const hasSpeciesSel = !!selectedSpecies
    bar.setOption({
      title: { text: 'Genome Count and Average Size', left: 'center', textStyle: { fontSize: 16 } },
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
      grid: { left: '3%', right: '5%', bottom: '20%', containLabel: true },
      dataZoom: [{ type: 'inside' }, { type: 'slider', height: 18, bottom: 8 }],
      xAxis: {
        type: 'category',
        data: species.value.map((x) => x[0]),
        axisLabel: { rotate: 45, fontSize: 11, interval: 0 },
      },
      yAxis: [
        { type: 'value', name: 'Genomes', minInterval: 1 },
        { type: 'value', name: 'Average size (Gb)', position: 'right' },
      ],
      series: [
        {
          name: 'Genomes',
          type: 'bar',
          barCategoryGap: '30%',
          data: species.value.map(([name, count]) => {
            const active = selectedSpecies === name
            return {
              value: count,
              itemStyle: active
                ? { color: '#2c5282', borderColor: '#1d3a5f', borderWidth: 2, borderRadius: [6, 6, 0, 0], shadowBlur: 12, shadowColor: 'rgba(44,82,130,0.5)' }
                : { color: '#3a6ea5', borderRadius: [4, 4, 0, 0] },
              label: active
                ? { show: true, position: 'top', fontWeight: 'bold', fontSize: 14, color: '#2c5282' }
                : { show: true, position: 'top' },
            }
          }),
        },
        {
          name: 'Average size (Gb)',
          type: 'line',
          yAxisIndex: 1,
          data: speciesSizes.value,
          smooth: true,
          symbolSize: 8,
          itemStyle: { color: '#e6a23c' },
          lineStyle: { color: '#e6a23c', width: 2 },
        },
      ],
    })
    // 物种筛选时自动把 dataZoom 对准选中柱
    if (hasSpeciesSel) {
      const idx = species.value.findIndex(([name]) => name === selectedSpecies)
      if (idx >= 0) {
        const span = Math.min(species.value.length, 12)
        const start = Math.max(0, idx - Math.floor(span / 2))
        bar.dispatchAction({ type: 'dataZoom', startValue: start, endValue: Math.min(species.value.length - 1, start + span - 1) })
      }
    }
    bar.on('click', (p: { name?: string; componentType?: string; seriesType?: string }) => {
      // 只响应柱子点击（忽略折线点/轴），再次点击同一物种取消
      if (p.componentType === 'series' && p.seriesType === 'bar' && p.name) {
        emit('update', { cottonSpecies: selectedSpecies === p.name ? '' : p.name })
      }
    })
  }
}

function resize() {
  bar?.resize()
  pie?.resize()
}

watch(
  [() => store.speciesData, () => props.ploidy, () => props.filters.busco, () => props.filters.cottonSpecies],
  () => nextTick(render),
  { deep: true },
)
onMounted(() => {
  window.addEventListener('resize', resize)
  nextTick(render)
})
onBeforeUnmount(() => {
  window.removeEventListener('resize', resize)
  pie?.dispose()
  bar?.dispose()
})
</script>
<style scoped>
.charts-section { margin-top: 32px; padding: 28px 24px 8px; background-color: #f8f9fa; border: 1px solid #e9ecef; border-radius: 12px; }
.charts-header { display: flex; align-items: baseline; gap: 16px; flex-wrap: wrap; }
.section-title { margin: 0 0 24px; }
.charts-header .section-title { margin-bottom: 24px; }
.active-filter-tags { display: flex; align-items: center; gap: 8px; margin-bottom: 24px; flex-wrap: wrap; }
.active-filter-label { color: #666; font-size: 0.875rem; }
.chart-card { border: 1px solid #e9ecef; border-radius: 10px; }
.chart-container { width: 100%; height: 360px; cursor: pointer; }
.chart-container-wide { height: 460px; }
</style>
