<script setup lang="ts">
/**
 * 物种总览页：筛选查询区 + 两个图表（BUSCO 分布饼图；各物种基因组数量与基因组大小柱状图，单图表内上下两个 y 轴并列，图表间协作式点击筛选）+
 * 查询后展示的每物种结果表格（与基因组浏览表列一致）。
 * 逻辑：未查询（无筛选条件）→ 展示图表；查询后 → 替换为结果表格。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRouter, useRoute } from 'vue-router'
import type { Species } from '@/stores/modules/genome'
import { useGenomeStore } from '@/stores/modules/genome'
import echarts from '@/utils/echarts'

const { t } = useI18n()
const router = useRouter()
const route = useRoute()
const genomeStore = useGenomeStore()

// ============ 筛选查询条件（与基因组浏览表一致，用于查询后展示结果表格） ============
interface SpeciesFilters {
  keyword: string
  cottonSpecies: string
  genomeType: string
  category: string
  ploidy: string
  busco: string
  lai: string
}
const filters = reactive<SpeciesFilters>({
  keyword: '',
  cottonSpecies: '',
  genomeType: '',
  category: '',
  ploidy: '',
  busco: '',
  lai: '',
})

const routePloidyFilter = computed(() => {
  const ploidy = route.meta.ploidy
  return typeof ploidy === 'string' ? ploidy : ''
})

function applyFixedPloidyFilter(): void {
  filters.ploidy = routePloidyFilter.value
}

function normalize(value: string | undefined | null): string {
  return String(value || '')
    .trim()
    .toLowerCase()
    .replace(/[\s_-]+/g, '')
}

function ploidyMatches(rowPloidy: string | undefined, filterPloidy: string): boolean {
  const rowValue = normalize(rowPloidy)
  const filterValue = normalize(filterPloidy)
  if (!filterValue) return true
  if (!rowValue) return false
  if (rowValue === filterValue) return true

  if (filterValue === 'diploid') {
    return rowValue.includes('diploid') || rowValue.includes('2x') || rowValue.includes('二倍')
  }

  if (filterValue === 'tetraploid') {
    return rowValue.includes('tetraploid') || rowValue.includes('4x') || rowValue.includes('四倍')
  }

  return false
}

function resetFilters(): void {
  filters.keyword = ''
  filters.cottonSpecies = ''
  filters.genomeType = ''
  filters.category = ''
  filters.ploidy = ''
  filters.busco = ''
  filters.lai = ''
  applyFixedPloidyFilter()
  currentPage.value = 1
}

// 路由 query → 筛选条件（图表跳转/路由变化时应用）
function applyRouteQuery(): void {
  const str = (v: unknown): string => (typeof v === 'string' ? v : '')
  filters.keyword = str(route.query.keyword)
  filters.cottonSpecies = str(route.query.cottonSpecies)
  filters.genomeType = str(route.query.genomeType)
  filters.category = str(route.query.category)
  filters.ploidy = str(route.query.ploidy)
  applyFixedPloidyFilter()
  // 仅当 query 中的区间 key 合法时才应用
  const buscoKey = str(route.query.busco)
  filters.busco = BUSCO_BUCKETS.some((b) => b.key === buscoKey) ? buscoKey : ''
  const laiKey = str(route.query.lai)
  filters.lai = LAI_BUCKETS.some((b) => b.key === laiKey) ? laiKey : ''
  currentPage.value = 1
}

watch(() => route.fullPath, () => applyRouteQuery())

// ============ 筛选下拉选项（从 speciesData 去重） ============
const cottonSpeciesOptions = computed(() =>
  [...new Set(genomeStore.speciesData.map((s) => s.Cotton_Species).filter(Boolean) as string[])].sort(),
)
const genomeTypeOptions = computed(() =>
  [...new Set(genomeStore.speciesData.map((s) => s.Genome_type).filter(Boolean) as string[])].sort(),
)
const categoryOptions = computed(() =>
  [...new Set(genomeStore.speciesData.map((s) => s.Category).filter(Boolean) as string[])].sort(),
)
const ploidyOptions = computed(() =>
  [...new Set(genomeStore.speciesData.map((s) => s.Ploidy).filter(Boolean) as string[])].sort(),
)

// ============ BUSCO / LAI 区间定义（与基因组浏览页一致，便于筛选与图表点击跳转参数一致） ============
const BUSCO_BUCKETS: { key: string; label: string; min: number; max: number }[] = [
  { key: '≥95', label: '≥95%', min: 95, max: Infinity },
  { key: '90-95', label: '90-95%', min: 90, max: 95 },
  { key: '80-90', label: '80-90%', min: 80, max: 90 },
  { key: '70-80', label: '70-80%', min: 70, max: 80 },
  { key: '<70', label: '<70%', min: -Infinity, max: 70 },
]
const LAI_BUCKETS: { key: string; label: string; min: number; max: number }[] = [
  { key: '≥20', label: '≥20 (Gold)', min: 20, max: Infinity },
  { key: '10-20', label: '10-20 (Reference)', min: 10, max: 20 },
  { key: '<10', label: '<10 (Draft)', min: -Infinity, max: 10 },
]

// ============ 查询后筛选的数据（用于结果表格） ============
const filteredData = computed<Species[]>(() => {
  const kw = filters.keyword.trim().toLowerCase()
  const buscoBucket = BUSCO_BUCKETS.find((b) => b.key === filters.busco)
  const laiBucket = LAI_BUCKETS.find((b) => b.key === filters.lai)
  return genomeStore.speciesData.filter((row) => {
    if (filters.cottonSpecies && row.Cotton_Species !== filters.cottonSpecies) return false
    if (filters.genomeType && row.Genome_type !== filters.genomeType) return false
    if (filters.category && row.Category !== filters.category) return false
    if (filters.ploidy && !ploidyMatches(row.Ploidy, filters.ploidy)) return false
    // BUSCO 区间筛选：左闭右开，与首页饼图区间一致
    if (buscoBucket) {
      const v = parseBusco(row.Busco)
      if (isNaN(v)) return false
      if (!(v >= buscoBucket.min && v < buscoBucket.max)) return false
    }
    // LAI 区间筛选
    if (laiBucket) {
      const v = parseLai(row.LAI_value)
      if (isNaN(v)) return false
      if (!(v >= laiBucket.min && v < laiBucket.max)) return false
    }
    if (kw) {
      const haystack = [
        row.name,
        row.alias,
        row.Cotton_Species,
        row.Article,
        row.Accession ?? undefined,
        row.Genome_type,
        row.Assembling_institution,
      ]
        .filter(Boolean)
        .join(' ')
        .toLowerCase()
      if (!haystack.includes(kw)) return false
    }
    return true
  })
})

// ============ 分页 ============
const currentPage = ref(1)
const pageSize = ref(10)

const startIndex = computed(() => {
  if (filteredData.value.length === 0) return 0
  return (currentPage.value - 1) * pageSize.value + 1
})
const endIndex = computed(() => Math.min(currentPage.value * pageSize.value, filteredData.value.length))

const pagedData = computed(() => {
  const start = (currentPage.value - 1) * pageSize.value
  return filteredData.value.slice(start, start + pageSize.value)
})

const isQueryActive = computed(
  () =>
    !!filters.keyword ||
    !!filters.cottonSpecies ||
    !!filters.genomeType ||
    !!filters.category ||
    !!filters.ploidy ||
    !!filters.busco ||
    !!filters.lai,
)

watch([filteredData, pageSize], () => {
  nextTick(() => {
    if (startIndex.value > endIndex.value && endIndex.value > 0) {
      currentPage.value = 1
    }
  })
})

// ============ 格式化工具（与基因组浏览表一致） ============
function formatGenomeSize(size: number | null | undefined): string {
  if (size === null || size === undefined || isNaN(size as number)) return '-'
  // 转为 Gb，保留三位小数
  return +(Number(size) / 1_000_000_000).toFixed(3)
}

function parseBusco(busco: string | undefined | null): number {
  if (!busco) return NaN
  const n = Number(String(busco).trim())
  if (isNaN(n)) return NaN
  // 0.952 => 95.2% 形式，若是 <1 的小数按百分比换算；>1 直接用
  return n <= 1 ? n * 100 : n
}

function parseLai(lai: string | undefined | null): number {
  if (!lai) return NaN
  const n = Number(String(lai).trim())
  return isNaN(n) ? NaN : n
}

function formatBusco(busco: string | undefined | null): string {
  const n = parseBusco(busco)
  if (isNaN(n)) return '-'
  return `${n.toFixed(1)}%`
}

function buscoSort(a: Species, b: Species): number {
  const av = parseBusco(a.Busco)
  const bv = parseBusco(b.Busco)
  if (isNaN(av) && isNaN(bv)) return 0
  if (isNaN(av)) return -1
  if (isNaN(bv)) return 1
  return av - bv
}

function genomeSizeSort(a: Species, b: Species): number {
  const av = Number(a.Genome_size)
  const bv = Number(b.Genome_size)
  if (isNaN(av) && isNaN(bv)) return 0
  if (isNaN(av)) return -1
  if (isNaN(bv)) return 1
  return av - bv
}

function laiSort(a: Species, b: Species): number {
  const av = parseLai(a.LAI_value)
  const bv = parseLai(b.LAI_value)
  if (isNaN(av) && isNaN(bv)) return 0
  if (isNaN(av)) return -1
  if (isNaN(bv)) return 1
  return av - bv
}

function buscoTagType(busco: string | undefined | null): '' | 'success' | 'warning' | 'danger' | 'info' {
  const v = parseBusco(busco)
  if (isNaN(v)) return 'info'
  if (v >= 95) return 'success'
  if (v >= 90) return ''
  if (v >= 80) return 'warning'
  return 'danger'
}

// ============ 图表数据 ============
// 基因组数量（柱状图）数据：按 Cotton_Species 聚合，降序排列
const speciesCountMap = computed(() => {
  const map: Record<string, number> = {}
  genomeStore.speciesData.forEach((s) => {
    const name = s.Cotton_Species || s.name || s.alias || 'Unknown'
    map[name] = (map[name] || 0) + 1
  })
  return Object.entries(map).sort((a, b) => b[1] - a[1])
})

// BUSCO 分布（饼图用）：按 ≥95 / 90-95 / 80-90 / 70-80 / <70 五区间统计
const buscoBuckets = computed(() => {
  const bs = BUSCO_BUCKETS.map((b) => ({ ...b, count: 0 }))
  for (const row of genomeStore.speciesData) {
    const n = parseFloat(row.Busco)
    if (!isNaN(n)) {
      const p = n <= 1 ? n * 100 : n
      const b = bs.find((x) => p >= x.min && p < x.max)
      if (b) b.count++
    }
  }
  return bs
})

/** 基因组大小（散点用）：按 Cotton_Species 取该物种的平均大小（非总和），缺失值跳过；无有效值时保留为 null */
const speciesSizeMap = computed<Record<string, number | null>>(() => {
  const sizeSums: Record<string, number[]> = {}
  for (const row of genomeStore.speciesData) {
    const name = row.Cotton_Species || row.name || row.alias || 'Unknown'
    const size = row.Genome_size === null || row.Genome_size === undefined ? null : Number(row.Genome_size)
    if (size === null || isNaN(size)) continue
    const arr = sizeSums[name] === undefined ? [] : sizeSums[name]
    arr.push(+size)
    sizeSums[name] = arr
  }
  const map: Record<string, number | null> = {}
  for (const [name, arr] of Object.entries(sizeSums)) {
    if (arr.length === 0) {
      map[name] = null
    } else {
      map[name] = +(arr.reduce((a, b) => a + b, 0) / arr.length).toFixed(3)
    }
  }
  return map
})

// ============ 图表实例与绘制 ============
let pieChart: echarts.ECharts | null = null
let chartRef: echarts.ECharts | null = null
const buscoPieRef = ref<HTMLElement>()
const chartRefBar = ref<HTMLElement>()

function renderAll(): void {
  pieChart?.dispose()
  chartRef?.dispose()
  renderBuscoPie()
  renderCombinedChart()
}

/** 饼图：BUSCO 分布（选中区间高亮加粗放大） */
function renderBuscoPie(): void {
  pieChart = echarts.init(buscoPieRef.value)
  pieChart.setOption({
    title: {
      text: 'BUSCO Distribution',
      subtitle: 'BUSCO percentage distribution by cotton species',
      left: 'center',
      textStyle: { fontSize: 16 },
      subtitleFontSize: 12,
      subtitleColor: '#666',
    },
    tooltip: { trigger: 'item', formatter: '{b}<br/>{c} species ({d}%)' },
    legend: { bottom: 6, type: 'scroll', itemWidth: 12, itemHeight: 12, textStyle: { fontSize: 11 } },
    series: [
      {
        name: 'BUSCO Distribution',
        type: 'pie',
        radius: ['42%', '68%'],
        center: ['50%', '52%'],
        avoidLabelOverlap: true,
        itemStyle: { borderColor: '#fff', borderWidth: 2 },
        label: {
          show: true,
          fontSize: 11,
          color: '#333',
          formatter: '{b}\n{c} species',
        },
        labelLine: { length: 10, length2: 10 },
        data: buscoBuckets.value.map((b) => ({ name: b.label, value: b.count })),
        // 选中区间在提示/图例层面同步可用（图表内点击对应扇区保留筛选，不额外实现交互）
      },
    ],
  })
}

/** 柱状图（合并在同一图表内）：各物种基因组数量（柱）+ 基因组大小（点），上下两个 y 轴并列 */
function renderCombinedChart(): void {
  const countData = speciesCountMap.value.map(([name, count]) => {
    const active = filters.cottonSpecies === name
    return {
      value: count,
      itemStyle: active
        ? { color: '#2c5282', borderColor: '#1d3a5f', borderWidth: 2, borderRadius: [6, 6, 0, 0], shadowBlur: 12, shadowColor: 'rgba(44,82,130,0.5)' }
        : { color: '#3a6ea5', borderRadius: [4, 4, 0, 0] },
      label: active
        ? { show: true, position: 'top', fontWeight: 'bold', fontSize: 14, color: '#2c5282' }
        : { show: true, position: 'top', fontSize: 11 },
    }
  })
  const sizeData = Object.entries(speciesSizeMap.value)
    .filter(([, size]) => size !== null && size !== undefined)
    .map(([name, size]) => {
      // 散点取基因组大小（Gb，与右侧 y 轴名一致）
      const sizeGb = +(size as number) / 1_000_000_000
      const active = filters.cottonSpecies === name
      return {
        name,
        value: [name, +sizeGb.toFixed(3)],
        itemStyle: active
          ? { color: '#2c5282', borderColor: '#1d3a5f', borderWidth: 2, shadowBlur: 8, shadowColor: 'rgba(44,82,130,0.4)' }
          : { color: '#7297bd' },
        symbolSize: active ? 14 : 10,
        label: active
          ? { show: true, position: 'top', fontWeight: 'bold', fontSize: 13, color: '#2c5282' }
          : { show: false },
      }
    })
  chartRef = echarts.init(chartRefBar.value)
  chartRef.setOption({
    title: {
      text: 'Genome Count & Genome Size per Cotton Species',
      subtitle: 'Genome number and genome size aggregated per cotton species',
      left: 'center',
      textStyle: { fontSize: 16 },
      subtitleStyle: { fontSize: 12, color: '#666' },
    },
    tooltip: { trigger: 'item', axisPointer: { type: 'shadow' } },
    grid: { left: '3%', right: '5%', bottom: '20%', containLabel: true },
    xAxis: {
      type: 'category',
      data: speciesCountMap.value.map((x) => x[0]),
      axisLabel: { rotate: 45, fontSize: 11, interval: 0 },
    },
    yAxis: [
      { type: 'value', name: 'Genomes', minInterval: 1 },
      { type: 'value', name: 'Gb', minInterval: 1 },
    ],
    series: [
      { name: 'Genome Count', type: 'bar', barCategoryGap: '30%', yAxisIndex: 0, data: countData },
      { name: 'Genome Size', type: 'scatter', yAxisIndex: 1, data: sizeData },
    ],
  })
  chartRef.on('click', (p: { name?: string; componentType?: string; seriesType?: string }) => {
    // 只响应柱子点击（忽略轴/散点），再次点击同一物种取消筛选
    if (p.componentType === 'series' && p.seriesType === 'bar' && p.name) {
      filters.cottonSpecies = filters.cottonSpecies === p.name ? '' : p.name
      nextTick(renderAll)
    }
  })
}

// 数据/筛选变化：重绘所有图表
watch(
  [
    () => genomeStore.speciesData,
    () => routePloidyFilter.value,
    () => filters.busco,
    () => filters.cottonSpecies,
  ],
  () => nextTick(renderAll),
  { deep: true },
)

onMounted(() => {
  applyRouteQuery()
  // 初始渲染图表（图表仅在点击筛选后才会被动重绘，挂载时不画会导致空白）
  nextTick(() => renderAll())
})

onBeforeUnmount(() => {
  pieChart?.dispose()
  chartRef?.dispose()
})

// ============ 结果表格（查询后展示） ============
function goDetail(row: Species): void {
  if (!row.name && !row.id) {
    ElMessage.warning('Cannot identify this genome')
    return
  }
  // 优先用 name 作为路径参数（更可读），name 不存在时退化为 id
  const key = row.name ?? String(row.id)
  router.push({
    path: `/genome/detail/${encodeURIComponent(key)}`,
  })
}

function handleRowClick(row: Species): void {
  goDetail(row)
}
</script>

<template>
  <div class="container mt-4">
    <h1>{{ t('species_overview') }}</h1>
    <p class="page-subtitle mb-4">{{ t('species_overview_charts') }}</p>

    <!-- 筛选查询区：有任一筛选条件（已查询）时展示下方结果表格，未查询时展示图表 -->
    <el-card shadow="never" class="filter-card mb-4">
      <el-form :inline="true" class="filter-form" size="default">
        <el-form-item label="Keyword">
          <el-input
            v-model="filters.keyword"
            placeholder="Name, Species, Article..."
            clearable
            style="width: 240px"
            @keyup.enter="currentPage = 1"
            @clear="currentPage = 1"
          />
        </el-form-item>

        <el-form-item label="Cotton Species">
          <el-select
            v-model="filters.cottonSpecies"
            placeholder="All species"
            clearable
            filterable
            style="width: 200px"
            @change="currentPage = 1"
          >
            <el-option v-for="opt in cottonSpeciesOptions" :key="opt" :label="opt" :value="opt" />
          </el-select>
        </el-form-item>

        <el-form-item label="Genome Type">
          <el-select
            v-model="filters.genomeType"
            placeholder="All types"
            clearable
            filterable
            style="width: 160px"
            @change="currentPage = 1"
          >
            <el-option v-for="opt in genomeTypeOptions" :key="opt" :label="opt" :value="opt" />
          </el-select>
        </el-form-item>

        <el-form-item label="Category">
          <el-select
            v-model="filters.category"
            placeholder="All categories"
            clearable
            filterable
            style="width: 180px"
            @change="currentPage = 1"
          >
            <el-option v-for="opt in categoryOptions" :key="opt" :label="opt" :value="opt" />
          </el-select>
        </el-form-item>

        <el-form-item label="Ploidy">
          <el-select
            v-model="filters.ploidy"
            placeholder="All ploidies"
            clearable
            filterable
            :disabled="!!routePloidyFilter"
            style="width: 140px"
            @change="currentPage = 1"
          >
            <el-option v-for="opt in ploidyOptions" :key="opt" :label="opt" :value="opt" />
          </el-select>
        </el-form-item>

        <el-form-item label="BUSCO">
          <el-select
            v-model="filters.busco"
            placeholder="All BUSCO"
            clearable
            style="width: 170px"
            @change="currentPage = 1"
          >
            <el-option v-for="b in BUSCO_BUCKETS" :key="b.key" :label="b.label" :value="b.key" />
          </el-select>
        </el-form-item>

        <el-form-item label="LAI">
          <el-select
            v-model="filters.lai"
            placeholder="All LAI"
            clearable
            style="width: 180px"
            @change="currentPage = 1"
          >
            <el-option v-for="b in LAI_BUCKETS" :key="b.key" :label="b.label" :value="b.key" />
          </el-select>
        </el-form-item>

        <el-form-item class="filter-item-gap">
          <el-button type="primary" @click="currentPage = 1">Search</el-button>
          <el-button @click="resetFilters">Reset</el-button>
        </el-form-item>
      </el-form>
    </el-card>

    <!-- 图表区：BUSCO 分布饼图 + 各物种基因组数量/基因组大小柱状图（单张图表内两个 y 轴并列，上下合并展示） -->
    <section class="charts-section">
      <div class="container">
        <h2 class="section-title">{{ t('species_overview_charts') }}</h2>
        <el-row :gutter="24">
          <el-col :xs="24" :lg="12">
            <el-card shadow="hover">
              <div ref="buscoPieRef" class="chart-container" />
            </el-card>
          </el-col>
          <el-col :xs="24" :lg="12">
            <el-card shadow="hover">
              <div ref="chartRefBar" class="chart-container" />
            </el-card>
          </el-col>
        </el-row>
      </div>
    </section>

    <!-- 结果表格：有筛选条件（已查询）时展示，未查询时隐藏 -->
    <div v-if="isQueryActive" class="result-section">
      <el-card shadow="never" class="mb-4">
        <template #header>
          <span class="card-header">{{ t('species_overview_results') }}</span>
        </template>
        <el-alert
          v-if="filteredData.length === 0"
          type="info"
          :title="t('no_species_match')"
          show-icon
          class="mb-4"
        />
        <el-table
          v-else
          :data="pagedData"
          stripe
          border
          style="width: 100%"
          class="species-table"
          :row-class-name="() => 'row-clickable'"
          @row-click="handleRowClick"
          empty-text="No genomes match the current filters"
        >
          <el-table-column label="No." type="index" width="60" align="center">
            <template #default="scope">
              {{ (currentPage - 1) * pageSize + scope.$index + 1 }}
            </template>
          </el-table-column>

          <el-table-column label="Genome Alias" min-width="240" prop="alias">
            <template #default="scope">
              <el-link type="primary" :underline="false" @click.stop="goDetail(scope.row)">
                {{ scope.row.alias || scope.row.name || '-' }}
              </el-link>
            </template>
          </el-table-column>

          <el-table-column label="Cotton Species" min-width="200" prop="Cotton_Species">
            <template #default="scope">
              {{ scope.row.Cotton_Species || '-' }}
            </template>
          </el-table-column>

          <el-table-column label="Type" width="110" prop="Genome_type" align="center">
            <template #default="scope">
              <el-tag size="small" type="success">{{ scope.row.Genome_type || '-' }}</el-tag>
            </template>
          </el-table-column>

          <el-table-column label="Ploidy" width="110" prop="Ploidy" align="center">
            <template #default="scope">
              <el-tag size="small" type="warning">{{ scope.row.Ploidy || '-' }}</el-tag>
            </template>
          </el-table-column>

          <el-table-column label="Category" width="150" prop="Category" sortable :sort-method="genomeSizeSort">
            <template #default="scope">
              {{ scope.row.Category || '-' }}
            </template>
          </el-table-column>

          <el-table-column
            label="Genome Size (Gb)"
            width="150"
            prop="Genome_size"
            align="right"
            sortable
            :sort-method="genomeSizeSort"
          >
            <template #default="scope">
              {{ formatGenomeSize(scope.row.Genome_size) }}
            </template>
          </el-table-column>

          <el-table-column label="BUSCO" width="110" prop="Busco" align="center" sortable :sort-method="buscoSort">
            <template #default="scope">
              <el-tag size="small" :type="buscoTagType(scope.row.Busco)">
                {{ formatBusco(scope.row.Busco) }}
              </el-tag>
            </template>
          </el-table-column>

          <el-table-column label="LAI" width="100" prop="LAI_value" align="center" sortable :sort-method="laiSort">
            <template #default="scope">
              {{ scope.row.LAI_value || '-' }}
            </template>
          </el-table-column>

          <el-table-column label="Assembling Institution" min-width="220" prop="Assembling_institution">
            <template #default="scope">
              {{ scope.row.Assembling_institution || '-' }}
            </template>
          </el-table-column>

          <el-table-column label="Article" min-width="160" prop="Article">
            <template #default="scope">
              {{ scope.row.Article || '-' }}
            </template>
          </el-table-column>

          <el-table-column label="Actions" width="90" fixed="right" align="center">
            <template #default="scope">
              <el-button type="primary" link size="small" @click.stop="goDetail(scope.row)">
                Detail
              </el-button>
            </template>
          </el-table-column>
        </el-table>

        <div class="d-flex justify-content-end mt-3">
          <el-pagination
            v-model:current-page="currentPage"
            v-model:page-size="pageSize"
            :page-sizes="[10, 20, 50]"
            layout="total, sizes, prev, pager, next, jumper"
            :total="filteredData.length"
          />
        </div>
      </el-card>
    </div>

    <!-- 回到顶部 -->
    <el-backtop :right="40" :bottom="40" />
  </div>
</template>

<style scoped>
.container {
  padding: 0 24px;
}

.page-subtitle {
  color: #666;
}

.filter-card :deep(.el-card__body) {
  padding: 16px 20px 4px;
}

.filter-form {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
}

.filter-item-gap {
  display: flex;
  gap: 8px;
}

/* 图表区 */
.charts-section {
  margin-top: 32px;
  padding: 28px 24px 8px;
  background-color: #f8f9fa;
  border: 1px solid #e9ecef;
  border-radius: 12px;
}

.charts-section .section-title {
  margin-bottom: 24px;
}

.chart-container {
  width: 100%;
  height: 360px;
}

/* 结果表格 */
.result-section {
  margin-top: 24px;
}

.result-section .el-card :deep(.el-card__body) {
  padding: 16px 20px 4px;
}

.species-table {
  width: 100%;
  border: 1px solid #e9ecef;
  border-radius: 10px;
}

.species-table :deep(.row-clickable) {
  cursor: pointer;
  transition: background-color 0.15s;
}

.species-table :deep(.row-clickable:hover > td) {
  background-color: #ecf5ff !important;
}

.card-header {
  font-size: 16px;
  font-weight: 500;
}

.d-flex {
  display: flex;
}

.justify-content-end {
  justify-content: flex-end;
}

.mt-3 {
  margin-top: 1rem;
}

/* 响应式：移动端上下布局 */
@media (max-width: 768px) {
  .container {
    padding: 0 12px;
  }

  .charts-section {
    padding: 24px 12px 8px;
  }

  .chart-container {
    height: 280px;
  }

  .filter-form {
    flex-direction: column;
    gap: 12px;
  }

  .filter-item-gap {
    flex-direction: row;
  }
}
</style>
