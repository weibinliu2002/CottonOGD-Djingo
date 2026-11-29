<script setup lang="ts">
/**
 * 物种总览页：基因组 / 基因总数（来自 Orthogenerator Statistics 总体统计）+ 两个图表
 * —— 各物种基因组数量（柱状）+ 基因组大小按物种聚集（散点，按 BUSCO 染色），两者共享协作式点击筛选。
 * 复用项目既有的图表绘制逻辑与基因组数据（genomeStore），不重复实现统计接口。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { getOrthofinderStatistics } from '@/api/index'
import echarts from '@/utils/echarts'
import { useGenomeStore } from '@/stores/modules/genome'

const { t } = useI18n()
const genomeStore = useGenomeStore()

// 图表筛选状态：点击任一图表图元后，另一个图表同步按该条件过滤/高亮（协作式筛选）
const buscoFilter = ref('')
const speciesFilter = ref('')

let barChart: echarts.ECharts | null = null
let scatterChart: echarts.ECharts | null = null
const barRef = ref<HTMLElement>()
const scatterRef = ref<HTMLElement>()

/** 从 Orthogenerator Statistics（总体）读取基因组/基因总数等关键统计项 */
const overallStats = ref<Record<string, string>>({})
async function loadOverallStats() {
  try {
    const res = await getOrthofinderStatistics({ type: 'overall' })
    const kv = (res && (res.overall_kv || res.data || res) as Record<string, any>) || {}
    overallStats.value = kv
  } catch (e) {
    console.warn('Failed to load Orthofinder overall stats:', e)
  }
}

// 各物种的基因组数量（柱状图数据），按物种聚合
const speciesCountMap = computed(() => {
  const map: Record<string, number> = {}
  genomeStore.speciesData.forEach((s) => {
    const name = s.Cotton_Species || s.name || s.alias || 'Unknown'
    map[name] = (map[name] || 0) + 1
  })
  return Object.entries(map).sort((a, b) => b[1] - a[1])
})

// 各物种基因组大小（Gb，平均），散点图按物种聚簇
const speciesSizeData = computed(() => {
  const map: Record<string, { totalGb: number; count: number; busco: number | null }> = {}
  genomeStore.speciesData.forEach((s) => {
    const name = s.Cotton_Species || s.name || s.alias || 'Unknown'
    const sizeGb =
      typeof s.Genome_size === 'number' && s.Genome_size > 0 ? +(s.Genome_size / 1e9).toFixed(3) : null
    let buscoPct: number | null = null
    if (s.Busco) {
      const v = parseFloat(s.Busco)
      if (!isNaN(v)) buscoPct = v <= 1 ? +(v * 100).toFixed(2) : +v.toFixed(2)
    }
    const entry = (map[name] || {})
    entry.totalGb += sizeGb ?? 0
    entry.count += 1
    entry.busco = buscoPct ?? entry.busco
    map[name] = entry
  })
  return Object.values(map).map((it) => ({
    species: Object.keys(map).find((n) => n === it.species) ?? it.species,
    genomeName: it.species,
    sizeGb: it.totalGb / (it.count || 1),
    buscoPct: it.busco,
  }))
})

/** 散点 x 轴：去重物种列表 */
const scatterSpecies = computed(() => {
  const set = new Set<string>()
  speciesSizeData.value.forEach((it) => set.add(it.species))
  return Array.from(set)
})

/** 当前生效筛选下的数据（协作筛选：任一筛选条件都会应用到两张图表） */
const filteredSpecies = computed(() => {
  return speciesCountMap.value.filter(([name]) => {
    if (speciesFilter.value && name !== speciesFilter.value) return false
    const busco = speciesSizeData.value.find((it) => it.species === name)?.buscoPct
    if (buscoFilter.value && busco !== null && String(busco) !== String(buscoFilter.value)) return false
    return true
  })
})

/** 按筛选后的物种列表绘制柱状图 */
function renderBar() {
  if (!barRef.value || filteredSpecies.value.length === 0) return
  if (!barChart) barChart = echarts.init(barRef.value)
  const selectedSpecies = speciesFilter.value
  barChart.setOption({
    title: { text: 'Genomes per Cotton Species', left: 'center', textStyle: { fontSize: 16 } },
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
    grid: { left: '3%', right: '5%', bottom: '20%', containLabel: true },
    dataZoom: [{ type: 'inside', start: 0, end: 100 }, { type: 'slider', height: 18, bottom: 8 }],
    xAxis: {
      type: 'category',
      data: filteredSpecies.value.map(([name]) => name),
      axisLabel: { rotate: 45, fontSize: 11, interval: 0 },
    },
    yAxis: { type: 'value', name: 'Count', minInterval: 1 },
    series: [
      {
        name: 'Genomes',
        type: 'bar',
        data: filteredSpecies.value.map(([, c]) => {
          const active = selectedSpecies === nameOf(filteredSpecies.value, [name])
          return {
            value: c,
            itemStyle: active
              ? { color: '#2c5282', borderColor: '#1d3a5f', borderWidth: 2, borderRadius: [4, 4, 0, 0], shadowBlur: 12, shadowColor: 'rgba(44,82,130,0.5)' }
              : { color: '#3a6ea5', borderRadius: [4, 4, 0, 0] },
            label: active
              ? { show: true, position: 'top', fontWeight: 'bold', fontSize: 13, color: '#2c5282' }
              : { show: true, position: 'top' },
          }
        }),
      },
    ],
  })
  barChart.on('click', (p: any) => {
    if (p.componentType === 'series' && p.seriesType === 'bar' && p.name) {
      // 再次点击同一物种取消筛选
      buscoFilter.value = ''
      speciesFilter.value = selectedSpecies === p.name ? '' : p.name
      // 切换后重绘
      nextTick(() => {
        renderBar()
        renderScatter()
      })
    }
  })
}

/** 按筛选后的物种列表绘制散点图（大小按物种聚集，颜色按 BUSCO 染色） */
function renderScatter() {
  if (!scatterRef.value) return
  if (!scatterChart) scatterChart = echarts.init(scatterRef.value)
  const speciesList = scatterSpecies.value.filter((s) => speciesFilter.value ? s === speciesFilter.value : true)
  // 同物种点之间的间距（数值 x 轴单位）：点数多时自动缩小，保证聚簇不超出 ±1 边界
  const maxCount = Math.max(
    ...speciesList.reduce((acc: number[], s) => {
      const i = acc.indexOf(s)
      if (i < 0) acc.push(s)
      return acc
    }, []).reduce((acc: number[], it) => {
      const i = acc.indexOf(it)
      if (i < 0) acc.push(it)
      return acc
    }, []),
  )
  const step = maxCount > 1 ? Math.min(0.18, 1.8 / (maxCount - 1)) : 0.18

  // 先统计每个物种的基因组总数，用于居中散布
  const speciesCounts: Record<string, number> = {}
  speciesSizeData.value.forEach((it) => {
    if (speciesFilter.value && it.species !== speciesFilter.value) return
    speciesCounts[it.species] = (speciesCounts[it.species] || 0) + 1
  })
  const speciesSeen: Record<string, number> = {}

  const data = speciesSizeData.value
    .filter((it) => speciesFilter.value ? it.species === speciesFilter.value : true)
    .map((it) => {
      const speciesIdx = speciesList.indexOf(it.species)
      const total = speciesCounts[it.species] || 0
      const j = speciesSeen[it.species] || 0
      speciesSeen[it.species] = j + 1
      const jitter = (Math.random() - 0.5) * 1.8
      const x = speciesIdx + 0.5 + (j - (total - 1) / 2) * step + jitter
      const busco = it.buscoPct ?? null
      const buscoLabel = busco === null || busco === undefined ? 'N/A' : `${busco}%`
      return {
        name: it.genomeName,
        value: [x, it.sizeGb, busco, it.species],
        busco: busco,
      }
    })

  scatterChart.setOption({
    title: { text: 'Genome Size per Species (colored by BUSCO)', left: 'center', textStyle: { fontSize: 16 } },
    tooltip: {
      trigger: 'item',
      formatter: (p: any) => {
        const [, size, busco, species] = p.value as [number, number, number | null, string]
        const buscoTxt = busco === null || busco === undefined ? 'N/A' : `${busco}%`
        return `${p.name}<br/>Species: ${species}<br/>Genome Size: <b>${size} Gb</b><br/>BUSCO: <b>${buscoTxt}</b>`
      },
    },
    grid: { left: '4%', right: '12%', bottom: '18%', top: '15%', containLabel: true },
    dataZoom: [{ type: 'inside', start: 0, end: 100 }, { type: 'slider', height: 18, bottom: 8 }],
    xAxis: {
      type: 'category',
      data: speciesList,
      axisLabel: { rotate: 30, fontSize: 11, interval: 0 },
      axisTick: { alignWithLabel: true },
      axisLine: { onZero: false },
      splitLine: { show: false },
    },
    yAxis: {
      type: 'value',
      min: (value: { min: number; max: number }) => Math.floor((value.min - 0.2) * 10) / 10,
      name: 'Genome Size (Gb)',
      nameTextStyle: { color: '#3a6ea5' },
      axisLabel: { color: '#3a6ea5', formatter: '{value} Gb' },
      splitLine: { lineStyle: { type: 'dashed', color: '#eee' } },
    },
    visualMap: {
      min: 70,
      max: 100,
      dimension: 2,
      orient: 'vertical',
      right: 10,
      top: 'middle',
      text: ['High', 'Low'],
      calculable: true,
      itemHeight: 120,
      inRange: { color: ['#67C23A', '#409EFF', '#E6A23C', '#F56C6C'] },
    },
    series: [
      {
        name: 'Genome Size',
        type: 'scatter',
        data,
        symbolSize: 12,
        clip: false,
        itemStyle: { opacity: 0.85 },
        emphasis: {
          focus: 'self',
          itemStyle: { borderWidth: 2, borderColor: '#333', shadowBlur: 6, shadowColor: 'rgba(0,0,0,0.3)' },
        },
      },
    ],
  })
  scatterChart.on('click', (p: any) => {
    if (p.componentType === 'series' && p.seriesType === 'scatter' && p.value?.[3]) {
      buscoFilter.value = ''
      speciesFilter.value = selectedSpeciesFromScatter(p.value) ? '' : selectedSpeciesFromScatter(p.value)
      nextTick(() => {
        renderBar()
        renderScatter()
      })
    }
  })
}

/** 从散点点击参数中提取所属物种 */
function selectedSpeciesFromScatter(pValue: unknown): string | null {
  const v = pValue as [number, number, number | null, string]
  return v?.[3] ?? null
}

/** 从柱状点击参数中提取物种名（用于显示当前筛选） */
function nameOf(list: Array<[string, number]>, item: unknown): string {
  const itemMap = item as { name?: string }
  return itemMap?.name ?? ''
}

/** 响应窗口大小变化 */
function handleResize() {
  barChart?.resize()
  scatterChart?.resize()
}

/** 筛选条件变化：重绘两张图表 */
watch(
  [buscoFilter, speciesFilter],
  () => nextTick(() => {
    renderBar()
    renderScatter()
  }),
  { deep: true },
)

/** 统计卡片：从 Orthogenerator Statistics 总体统计中提取关键项 */
const statsItems = computed(() => {
  const items: { value: string; label: string }[] = []
  if (overallStats.value['Number of species'] != null) {
    items.push({
      value: String(overallStats.value['Number of species']),
      label: 'Cotton Species',
    })
  }
  if (overallStats.value['Number of genes'] != null) {
    items.push({
      value: String(overallStats.value['Number of genes']),
      label: 'Annotated Genes',
    })
  }
  if (overallStats.value['Number of genes in orthogroups'] != null) {
    items.push({
      value: String(overallStats.value['Number of genes in orthogroups']),
      label: 'Genes in Orthogroups',
    })
  }
  if (overallStats.value['Number of orthogroups'] != null) {
    items.push({
      value: String(overallStats.value['Number of orthogroups']),
      label: 'Orthogroups',
    })
  }
  return items
})

onMounted(async () => {
  window.addEventListener('resize', handleResize)
  genomeStore.fetchGenomes()
  await nextTick()
  loadOverallStats()
  // 数据就绪后绘制图表
  const tryInit = () => {
    if (genomeStore.genomeOptions.length > 0 && speciesCountMap.value.length > 0) {
      nextTick(() => {
        renderBar()
        renderScatter()
      })
    }
  }
  if (genomeStore.genomeOptions.length > 0) tryInit()
  else watch(genomeStore.genomeOptions, tryInit, { immediate: false })
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', handleResize)
  barChart?.dispose()
  scatterChart?.dispose()
})
</script>

<template>
  <div class="container mt-4">
    <h1>{{ t('species_overview') }}</h1>
    <p class="page-subtitle mb-4">{{ t('species_overview_charts') }}</p>

    <!-- 基因组 / 基因统计（来自 Orthogenerator Statistics 总体统计） -->
    <section class="stats-section bg-light">
      <div class="container">
        <h2 class="section-title">{{ t('database_statistics') }}</h2>
        <el-row :gutter="24">
          <el-col v-for="(stat, index) in statsItems" :key="index" :xs="12" :sm="8" :md="4">
            <div class="stats-card">
              <div class="stats-icon">
                <i class="fas fa-dna"></i>
              </div>
              <div class="stats-content">
                <div class="stats-value">{{ stat.value }}</div>
                <div class="stats-label">{{ stat.label }}</div>
              </div>
            </div>
          </el-col>
        </el-row>
      </div>
    </section>

    <!-- 两个图表：协作式点击筛选（柱状 + 散点，点击任一图元同步筛选另一张图） -->
    <section class="charts-section">
      <div class="container">
        <h2 class="section-title">{{ t('species_overview_charts') }}</h2>
        <el-row :gutter="24">
          <el-col :xs="24" :md="12">
            <el-card shadow="hover">
              <div ref="barRef" class="chart-container"></div>
            </el-card>
          </el-col>
          <el-col :xs="24" :md="12">
            <el-card shadow="hover">
              <div ref="scatterRef" class="chart-container chart-container-wide"></div>
            </el-card>
          </el-col>
        </el-row>
      </div>
    </section>

    <!-- 回到顶部 -->
    <el-backtop :right="40" :bottom="40" />
  </div>
</template>

<style scoped>
.species-overview {
  padding-bottom: 0;
}

/* 统计区域 */
.stats-section {
  margin: 0 0 48px;
  padding: 48px 0 0;
}

.stats-section.bg-light {
  background-color: #f8f9fa;
}

.charts-section {
  padding: 60px 0;
  background-color: #ffffff;
}

.chart-container {
  width: 100%;
  height: 380px;
}

.chart-container-wide {
  height: 420px;
}

/* 响应式：移动端上下布局 */
@media (max-width: 768px) {
  .charts-section {
    padding: 40px 12px 0;
  }

  .chart-container {
    height: 300px;
  }

  .chart-container-wide {
    height: 300px;
  }
}
</style>
