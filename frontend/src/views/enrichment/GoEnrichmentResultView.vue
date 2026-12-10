<template>
  <div class="container mt-4">
    <h2 class="mb-4">{{ t('go_enrichment_analysis_results') }}</h2>
    
    <!-- 返回按钮 -->
    <router-link to="/tools/go-enrichment" class="mb-4">
      <el-button type="default">{{ t('back') }}</el-button>
    </router-link>
    
    <!-- 加载状态 -->
    <div v-if="isLoading" class="mb-4">
      <el-skeleton :rows="10" animated />
    </div>
    
    <!-- 错误信息 -->
    <el-alert
      v-else-if="errorMessage"
      type="error"
      :title="errorMessage"
      show-icon
      class="mb-4"
    />
    
    <!-- 无结果提示 -->
    <el-alert
      v-else-if="!hasResults"
      type="warning"
      :title="t('no_enrichment_results_found')"
      show-icon
      class="mb-4"
    />
    
    <!-- 结果显示 -->
    <div v-else>
      <!-- 图表区域：ECharts 柱状图 + 富集气泡图；后端图片仅兜底 -->
      <template v-for="cat in CATEGORIES" :key="'plot-'+cat">
        <el-card v-if="(allResults[cat]?.results?.length || 0) > 0" class="mb-4">
          <template #header>
            <span>
              <span v-if="cat === 'MF'">{{ t('molecular_function') }}</span>
              <span v-else-if="cat === 'BP'">{{ t('biological_process') }}</span>
              <span v-else-if="cat === 'CC'">{{ t('cellular_component') }}</span>
              {{ t('enrichment_plot') }}
            </span>
          </template>
          <div v-if="plotImages[cat]" class="text-center mb-3">
            <el-image :src="'data:image/png;base64,' + plotImages[cat]" :alt="t('go_enrichment_plot')" fit="contain" class="w-full" />
          </div>
          <el-row :gutter="16">
            <el-col :xs="24" :lg="12">
              <div :ref="(el:any)=>{barChartRefs[cat].value=el}" style="width:100%;height:380px;"></div>
            </el-col>
            <el-col :xs="24" :lg="12">
              <div :ref="(el:any)=>{bubbleChartRefs[cat].value=el}" style="width:100%;height:380px;"></div>
            </el-col>
          </el-row>
        </el-card>
      </template>
      
      <!-- 按类别展示结果 -->
      <template v-for="(categoryData, category) in paginatedResults" :key="category">
        <div 
          class="mb-5" 
          v-if="categoryData.results.length > 0"
        >
          <h4 class="text-danger mb-3">
            <!-- 类别名称 -->
            <span v-if="category === 'MF'">{{ t('molecular_function') }}</span>
            <span v-else-if="category === 'BP'">{{ t('biological_process') }}</span>
            <span v-else-if="category === 'CC'">{{ t('cellular_component') }}</span>
            <small class="text-muted">
              ({{ t('total') }} {{ allResults[category]?.total || 0 }} {{ t('records') }})
            </small>
          </h4>
          
          <!-- 结果表格 -->
          <el-card class="mb-4">
            <!-- 关键词筛选 + 计数 + 导出（阶段 3.2 新增） -->
            <TableToolbar
              v-model="tableOf(category).keyword"
              :total="tableOf(category).total"
              :columns="goExportColumns"
              :rows="tableOf(category).sortedRows"
              :filename="`go_enrichment_${category}.csv`"
              class="mb-3"
            />

            <el-table
              :data="tableOf(category).pagedData"
              style="width: 100%"
              @sort-change="tableOf(category).handleSortChange"
            >
              <el-table-column prop="go_id" :label="t('go_id')" width="150" sortable="custom" />
              <el-table-column prop="description" :label="t('description')" sortable="custom">
                <template #default="scope">
                  {{ scope.row.description?.name || '' }}
                </template>
              </el-table-column>
              <el-table-column prop="gene_ratio" :label="t('gene_ratio')" width="120" sortable="custom" />
              <el-table-column prop="gene_count" :label="t('gene_count')" width="110" sortable="custom" />
              <!-- GSEA 专属指标：ES / NES -->
              <template v-if="isGsea">
                <el-table-column prop="es" :label="t('es')" width="100" sortable="custom">
                  <template #default="scope">
                    {{ parseFloat(scope.row.es || 0).toFixed(4) }}
                  </template>
                </el-table-column>
                <el-table-column prop="nes" :label="t('nes')" width="100" sortable="custom">
                  <template #default="scope">
                    {{ parseFloat(scope.row.nes || 0).toFixed(4) }}
                  </template>
                </el-table-column>
              </template>
              <el-table-column prop="p_value" :label="isGsea ? t('nominal_p_value') : t('pvalue')" width="130" sortable="custom">
                <template #default="scope">
                  {{ parseFloat(scope.row.p_value || 0).toFixed(6) }}
              </template>
              </el-table-column>
              <el-table-column prop="corrected_p_value" :label="t('q_value')" width="130" sortable="custom">
                <template #default="scope">
                  {{ parseFloat(scope.row.corrected_p_value || 0).toFixed(6) }}
              </template>
              </el-table-column>
              <el-table-column prop="genes" :label="t('genes')" min-width="200" show-overflow-tooltip>
                <template #default="scope">
                  {{ Array.isArray(scope.row.genes) ? scope.row.genes.join(', ') : (scope.row.genes || '') }}
                </template>
              </el-table-column>
            </el-table>
          </el-card>

          <!-- 分页组件：原分页已改绑到增强表格，行为保持一致（前端分页，不重新请求） -->
          <div class="pagination-container">
            <el-pagination
              v-model:current-page="tableOf(category).currentPage"
              v-model:page-size="tableOf(category).pageSize"
              :page-sizes="tableOf(category).pageSizes"
              layout="total, sizes, prev, pager, next, jumper"
              :total="tableOf(category).total"
            />
          </div>
        </div>
      </template>
    </div>
    
    <!-- 回到顶部 -->
    <el-backtop :right="40" :bottom="40" />
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, onBeforeUnmount, nextTick, inject, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { useEnrichmentStore } from '@/stores/modules/enrichment'

const router = useRouter()
const { t } = useI18n()
const enrichmentStore = useEnrichmentStore()
const showLoading = inject('showLoading') as (() => void) | undefined
const hideLoading = inject('hideLoading') as (() => void) | undefined

// 是否为 GSEA 模式（由表单 store 传入；后端返回 method 也可能带 gseapy_gsea）
const isGsea = computed(() => {
  const m = String(enrichmentStore.method || 'ora').toLowerCase()
  return m === 'gsea' || m.includes('gsea')
})

// 页面数据
const perPage = ref(10)
const currentPages = ref<Record<string, number>>({
  BP: 1,
  MF: 1,
  CC: 1
})

// 完整的结果数据（不分页）
const allResults = ref<Record<string, any>>({
  BP: { results: [], total: 0 },
  MF: { results: [], total: 0 },
  CC: { results: [], total: 0 }
})

// 后端图片兜底（v1 当前不返回 plot_images，保留兼容）
const plotImages = ref<Record<string, string | null>>({ BP: null, MF: null, CC: null })
// ECharts 图表实例
const barChartRefs: Record<string, any> = { BP: ref<HTMLElement|null>(null), MF: ref<HTMLElement|null>(null), CC: ref<HTMLElement|null>(null) }
const bubbleChartRefs: Record<string, any> = { BP: ref<HTMLElement|null>(null), MF: ref<HTMLElement|null>(null), CC: ref<HTMLElement|null>(null) }
const barCharts: Record<string, any> = { BP: null, MF: null, CC: null }
const bubbleCharts: Record<string, any> = { BP: null, MF: null, CC: null }

const hasResults = ref(true)
const isLoading = ref(false)
const errorMessage = ref('')

// 使用配置好的axios实例
import axios from '@/utils/http.js'
import echarts from '@/utils/echarts'
import { useEnhancedTable } from '@/composables/core/useEnhancedTable'
import type { ExportColumn } from '@/utils/exportTable'

/**
 * 表格增强（阶段 3.2）
 *
 * GO 富集结果按 BP / MF / CC 三类分开展示，
 * 因此为每类各建一个增强表格实例，互不干扰（各自独立筛选、排序、分页）。
 */
type EnrichRow = Record<string, any>

const CATEGORIES = ['BP', 'MF', 'CC'] as const

const tables = {
  BP: useEnhancedTable<EnrichRow>(() => allResults.value.BP?.results ?? [], {
    pageSize: perPage.value,
    pageSizes: [5, 10, 25, 50],
    searchFields: ['go_id', 'gene_ratio', 'p_value'],
  }),
  MF: useEnhancedTable<EnrichRow>(() => allResults.value.MF?.results ?? [], {
    pageSize: perPage.value,
    pageSizes: [5, 10, 25, 50],
    searchFields: ['go_id', 'gene_ratio', 'p_value'],
  }),
  CC: useEnhancedTable<EnrichRow>(() => allResults.value.CC?.results ?? [], {
    pageSize: perPage.value,
    pageSizes: [5, 10, 25, 50],
    searchFields: ['go_id', 'gene_ratio', 'p_value'],
  }),
}

/**
 * 按类别取增强表格实例。
 * 模板里 v-for 的 key 是 string，直接下标访问会被 TS 判为可能 undefined，
 * 这里收敛为穷举分支，既消除告警也杜绝拼错类别名。
 */
function tableOf(category: string) {
  if (category === 'MF') return tables.MF
  if (category === 'CC') return tables.CC
  return tables.BP
}

// 与原 perPage 联动：原下拉修改时同步所有分类的每页条数
watch(perPage, (size) => {
  CATEGORIES.forEach((c) => {
    tables[c].pageSize = size
  })
})
watch(allResults, () => renderAllCharts(), { deep: true })

/** 导出列定义（三类共用；GSEA 时追加 ES / NES） */
const goExportColumns = computed<ExportColumn<EnrichRow>[]>(() => {
  const cols: ExportColumn<EnrichRow>[] = [
    { key: 'go_id', label: 'GO ID' },
    { key: 'description', label: 'Description', formatter: (row) => row.description?.name ?? '' },
    { key: 'gene_ratio', label: 'Gene Ratio' },
    { key: 'gene_count', label: 'Gene Count' },
  ]
  if (isGsea.value) {
    cols.push(
      { key: 'es', label: 'ES', formatter: (row) => Number(row.es ?? 0).toFixed(4) },
      { key: 'nes', label: 'NES', formatter: (row) => Number(row.nes ?? 0).toFixed(4) },
    )
  }
  cols.push(
    { key: 'p_value', label: 'p-value', formatter: (row) => Number(row.p_value ?? 0).toFixed(6) },
    { key: 'corrected_p_value', label: 'q-value', formatter: (row) => Number(row.corrected_p_value ?? 0).toFixed(6) },
    { key: 'genes', label: 'Genes', formatter: (row) => Array.isArray(row.genes) ? row.genes.join(', ') : String(row.genes ?? '') },
  )
  return cols
})

// 分页后的结果（原逻辑保留，供模板其余部分使用）
const paginatedResults = computed(() => {
  const result: Record<string, any> = {
    BP: { results: [], total: 0 },
    MF: { results: [], total: 0 },
    CC: { results: [], total: 0 }
  }
  
  const categories = ['BP', 'MF', 'CC']
  categories.forEach(category => {
    const currentPage = currentPages.value[category] ?? 1
    const start = (currentPage - 1) * perPage.value
    const end = start + perPage.value
    result[category] = {
      results: allResults.value[category]?.results.slice(start, end) || [],
      total: allResults.value[category]?.total || 0
    }
  })
  
  return result
})

// 获取结果数据（只在初始化时调用一次）
const fetchResults = async () => {
  showLoading?.()
  isLoading.value = true
  try {
    // 从Pinia store获取数据
    const geneId = enrichmentStore.geneList || ''
    const genomeId = enrichmentStore.selectedGenome || 'G.kirkii_ISU_ISU_v3.0'
    const pValueThreshold = enrichmentStore.pValue || 0.05
    const qValueThreshold = enrichmentStore.qValue || 0.05
    
    console.log('从store获取的数据:', { geneId, genomeId, pValueThreshold, qValueThreshold })
    
    if (!geneId) {
      errorMessage.value = 'Missing gene_id parameter'
      hasResults.value = false
      // 如果store中没有数据，返回上一页
      router.push({ name: 'GoEnrichment' })
      return
    }
    
    // 使用multipart/form-data格式发送请求（根据API文档）
    const formData = new FormData()
    formData.append('gene_id', geneId)
    formData.append('genome_id', genomeId)
    formData.append('p_value_threshold', String(pValueThreshold))
    formData.append('q_value_threshold', String(qValueThreshold))

    // 新参数：富集方法 / GO 分类 / 自定义背景 / GSEA 排序分值
    const method = String(enrichmentStore.method || 'ora').toLowerCase()
    formData.append('method', method)

    const categories = (enrichmentStore.goCategory || []).filter(Boolean)
    if (categories.length) {
      formData.append('category', categories.join(','))
    }

    const background = String(enrichmentStore.background || '').trim()
    if (background) {
      formData.append('background', background)
    }

    const rankScores = String(enrichmentStore.rankScores || '').trim()
    if (method === 'gsea' && rankScores) {
      formData.append('rank_scores', rankScores)
    }

    console.log('请求参数:', {
      gene_id: geneId,
      genome_id: genomeId,
      p_value_threshold: pValueThreshold,
      q_value_threshold: qValueThreshold,
      method,
      category: categories.join(','),
      background: background ? '(set)' : '',
      rank_scores: rankScores ? '(set)' : '',
    })
    
    // 富集计算较慢（实测单基因约 60s+），显式放宽超时，避免 30s 默认超时导致无数据
    const response = await axios.post('/CottonOGD_api/api/v1/annotations/go/enrichment/', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 180000,
    }) as any
    
    console.log('完整的后端返回数据:', JSON.stringify(response, null, 2))
    
    // v1：拦截器已解包，业务字段直接在 response 上（旧版为 {status, data}）
    if (response.status === 'success' || Array.isArray(response.results)) {
      // 拦截器已解包：response 即业务数据；旧版才嵌在 response.data
      const data = response.data || response
      
      // 按GO类别组织结果
      const categories = ['BP', 'MF', 'CC']
      categories.forEach(category => {
        const categoryResults = data.results.filter((r: any) => r.go_type === category)
        
        // 解析每个结果中的description字段（如果是字符串）
        const parsedResults = categoryResults.map((result: any) => {
          if (typeof result.description === 'string') {
            try {
              result.description = JSON.parse(result.description)
            } catch (error) {
              console.error('解析description失败:', error)
              result.description = { name: result.description, definition: '' }
            }
          }
          return result
        })
        
        allResults.value[category] = {
          results: parsedResults,
          total: categoryResults.length
        }
        
        // 获取图表数据
        if (data.plot_images && data.plot_images[category]) {
          plotImages.value[category] = data.plot_images[category]
        }
      })
      
      // 检查是否有结果
      let anyResults = false
      for (const category in allResults.value) {
        if (allResults.value[category].results.length > 0) {
          anyResults = true
          break
        }
      }
      hasResults.value = anyResults
      
      console.log('最终结果数据:', allResults.value)
      console.log('图表数据:', plotImages.value)
    } else {
      errorMessage.value = response.error || 'Failed to get results'
      hasResults.value = false
    }
  } catch (error: any) {
    errorMessage.value = 'Failed to get results: ' + (error.message || error)
    console.error('Error fetching results:', error)
    hasResults.value = false
  } finally {
    isLoading.value = false
    hideLoading?.()
  }
}

// 每页条数变更（前端分页，不重新请求）
const handleSizeChange = (category: string, size: number) => {
  perPage.value = size
  currentPages.value[category] = 1
}

// 当前页变更（前端分页，不重新请求）
const handleCurrentChange = (category: string, page: number) => {
  currentPages.value[category] = page
}

// ==================== ECharts 柱状图 + 富集气泡图 ====================
/** 取某类前 N 条显著结果（按 corrected_p_value 升序） */
function topRows(category: string, n = 15): any[] {
  const rows = (allResults.value[category]?.results ?? []) as any[]
  return [...rows]
    .sort((a, b) => Number(a.corrected_p_value ?? a.p_value ?? 1) - Number(b.corrected_p_value ?? b.p_value ?? 1))
    .slice(0, n)
}

function rowName(row: any): string {
  return String(row?.description?.name ?? row?.description?.definition ?? row?.go_id ?? row?.pathway_id ?? '')
}

function renderCategoryCharts(category: string): void {
  const rowsAll = (allResults.value[category]?.results ?? []) as any[]
  const rows = [...rowsAll]
    .sort((a, b) => Number(a.corrected_p_value ?? a.p_value ?? 1) - Number(b.corrected_p_value ?? b.p_value ?? 1))
    .slice(0, 15)
    .reverse() // 横向 y 轴从下到上，反转后显著项在顶部
  const barEl = barChartRefs[category]?.value as HTMLElement | null
  const bubbleEl = bubbleChartRefs[category]?.value as HTMLElement | null
  const rowName = (r: any) => String(r?.description?.name ?? r?.description?.definition ?? r?.go_id ?? r?.pathway_id ?? '')
  const qValue = (r: any) => { const q = Number(r?.corrected_p_value ?? r?.p_value ?? 1); return Number.isFinite(q) && q > 0 ? q : 1e-300 }
  const geneRatioNum = (r: any) => { const [a,b]=String(r?.gene_ratio||'0/1').split('/'); return Number(a)/Math.max(1,Number(b)) }
  const names = rows.map(rowName)
  const qvals = rows.map(qValue)
  const minQ = Math.min(...qvals, 1), maxQ = Math.max(...qvals, minQ)

  // clusterProfiler barplot: y=Term, x=Count, fill=p.adjust
  if (rows.length && barEl) {
    if (!barCharts[category]) barCharts[category] = echarts.init(barEl)
    barCharts[category].setOption({
      title: { text: 'Barplot', left: 'center', textStyle: { fontSize: 13 } },
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' }, formatter: (ps:any)=>{ const p=Array.isArray(ps)?ps[0]:ps; const r=rows[p.dataIndex]; return `${rowName(r)}<br/>Count: ${r.gene_count}<br/>GeneRatio: ${r.gene_ratio}<br/>p.adjust: ${qValue(r).toExponential(3)}` } },
      grid: { left: 220, right: 80, top: 32, bottom: 40 },
      xAxis: { type: 'value', name: 'Count', nameLocation: 'middle', nameGap: 28 },
      yAxis: { type: 'category', data: names, axisLabel: { fontSize: 11, width: 200, overflow: 'truncate' } },
      visualMap: { min: minQ, max: maxQ, orient: 'vertical', right: 0, top: 'center', text: ['p.adjust',''], dimension: 1, inRange: { color: ['#d73027','#fc8d59','#4575b4'] }, formatter: (v:number)=>Number(v).toExponential(1) },
      series: [{ type: 'bar', data: rows.map((r)=>[Number(r.gene_count ?? 0), qValue(r)]), barMaxWidth: 18 }],
    }, true)
  } else if (barCharts[category]) { barCharts[category].clear() }

  // clusterProfiler dotplot: x=GeneRatio, y=Term, size=Count, color=p.adjust
  if (rows.length && bubbleEl) {
    if (!bubbleCharts[category]) bubbleCharts[category] = echarts.init(bubbleEl)
    const counts = rows.map((r)=>Number(r.gene_count ?? r.genes?.length ?? 0))
    const minC = Math.min(...counts,1), maxC=Math.max(...counts,minC)
    const sizeFor = (c:number)=>8 + 22*(maxC===minC?0.5:(c-minC)/(maxC-minC))
    bubbleCharts[category].setOption({
      title: { text: 'Dotplot', left: 'center', textStyle: { fontSize: 13 } },
      tooltip: { formatter: (p:any)=>{ const r=rows[p.dataIndex]; return `${rowName(r)}<br/>GeneRatio: ${r.gene_ratio}<br/>Count: ${r.gene_count}<br/>p.adjust: ${qValue(r).toExponential(3)}` } },
      grid: { left: 220, right: 90, top: 32, bottom: 40 },
      xAxis: { type: 'value', name: 'GeneRatio', nameLocation: 'middle', nameGap: 28, min: 0 },
      yAxis: { type: 'category', data: names, axisLabel: { fontSize: 11, width: 200, overflow: 'truncate' } },
      visualMap: { min: minQ, max: maxQ, orient: 'vertical', right: 0, top: 'center', text: ['p.adjust',''], dimension: 2, inRange: { color: ['#d73027','#fc8d59','#4575b4'] }, formatter: (v:number)=>Number(v).toExponential(1) },
      series: [{ type: 'scatter', symbolSize: (val:any)=>sizeFor(Number(val[1])), data: rows.map((r)=>[geneRatioNum(r), Number(r.gene_count ?? 0), qValue(r)]) }],
    }, true)
  } else if (bubbleCharts[category]) { bubbleCharts[category].clear() }
}

function renderAllCharts(): void {
  nextTick(() => { for (const c of CATEGORIES) renderCategoryCharts(c) })
}

const handleResize = () => { for (const c of CATEGORIES) { barCharts[c]?.resize(); bubbleCharts[c]?.resize() } }
window.addEventListener('resize', handleResize)
onBeforeUnmount(() => {
  window.removeEventListener('resize', handleResize)
  for (const c of CATEGORIES) { barCharts[c]?.dispose(); bubbleCharts[c]?.dispose() }
})

// 生命周期
onMounted(async () => {
  await fetchResults()
  renderAllCharts()
})
</script>

<style scoped>
/* 铺满页面：全局 .container 已限制 100% 宽度 */
/* 容器宽度移除（全局 .container 已覆盖） */

.pagination-container {
  display: flex;
  justify-content: center;
  margin-top: 1rem;
}

.text-danger {
  color: #dc3545;
}

.text-muted {
  color: #6c757d;
}

.mb-3 {
  margin-bottom: 1rem;
}

.mb-4 {
  margin-bottom: 1.5rem;
}

.mb-5 {
  margin-bottom: 3rem;
}

.mt-4 {
  margin-top: 1.5rem;
}
</style>
