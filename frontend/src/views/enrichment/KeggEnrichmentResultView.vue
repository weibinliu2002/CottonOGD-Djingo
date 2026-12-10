<template>
  <div class="container mt-4">
    <h2 class="mb-4">{{ t('kegg_pathway_enrichment_analysis_results') }}</h2>
    
    <!-- 返回按钮 -->
    <router-link to="/tools/kegg-enrichment" class="mb-3">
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
    
    <!-- 结果显示 -->
    <div v-else>
      <!-- 无结果提示 -->
      <el-alert
        v-if="!hasResults"
        type="warning"
        :title="t('no_kegg_enrichment_results')"
        show-icon
        class="mb-4"
      />
      
      <!-- 图表区域：ECharts 柱状图 + 富集气泡图；后端图片仅兜底 -->
      <el-card v-if="hasResults || plotImage" class="mb-4">
        <template #header><span>{{ t('kegg_enrichment_plot') }}</span></template>
        <div v-if="plotImage" class="text-center mb-3">
          <el-image :src="'data:image/png;base64,' + plotImage" :alt="t('kegg_enrichment_plot')" fit="contain" class="w-full" />
        </div>
        <el-row v-if="hasResults" :gutter="16">
          <el-col :xs="24" :lg="12"><div ref="barChartRef" style="width:100%;height:360px;"></div></el-col>
          <el-col :xs="24" :lg="12"><div ref="bubbleChartRef" style="width:100%;height:360px;"></div></el-col>
        </el-row>
      </el-card>
      
      <!-- 显著结果表格 (只有有结果时才显示) -->
      <div v-if="hasResults">
        <el-card class="mb-5">
          <template #header>
            <div class="d-flex justify-content-between align-items-center">
              <h4 class="text-danger m-0">{{ t('kegg_pathways') }}</h4>
            <el-tag type="info">({{ t('total') }} {{ totalItems }} {{ t('records') }})</el-tag>
            </div>
          </template>
          
          <!-- 表格区域 -->
          <el-table
            :data="table.pagedData"
            style="width: 100%"
            @sort-change="table.handleSortChange"
          >
            <el-table-column prop="pathway_id" :label="t('pathway_id')" width="120" sortable="custom" />
            <el-table-column prop="description.name" :label="t('description')" sortable="custom">
              <template #default="scope">
                <div>
                  {{ scope.row.description?.name || '' }}
                  <el-tooltip v-if="scope.row.description?.definition" :content="scope.row.description.definition" placement="top">
                    <i class="el-icon-info text-muted ml-1"></i>
                  </el-tooltip>
                </div>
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

        <!-- 关键词筛选 + 计数 + 导出（阶段 3.2 新增） -->
        <TableToolbar
          v-model="table.keyword"
          :total="table.total"
          :columns="keggExportColumns"
          :rows="table.sortedRows"
          filename="kegg_enrichment_results.csv"
          class="mt-4"
        />

        <!-- 分页组件 -->
        <div class="pagination-container">
          <el-pagination
            v-model:current-page="table.currentPage"
            v-model:page-size="table.pageSize"
            :page-sizes="table.pageSizes"
            layout="total, sizes, prev, pager, next, jumper"
            :total="table.total"
          />
        </div>
      </div>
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

const { t } = useI18n()
const router = useRouter()
const enrichmentStore = useEnrichmentStore()
const showLoading = inject('showLoading') as (() => void) | undefined
const hideLoading = inject('hideLoading') as (() => void) | undefined

// 页面数据
const allResults = ref<any[]>([])
const hasResults = ref(true)
const isLoading = ref(false)
const errorMessage = ref('')
const executionTime = ref(0)
const plotImage = ref<string | null>(null)
const barChartRef = ref<HTMLElement | null>(null)
const bubbleChartRef = ref<HTMLElement | null>(null)
let barChart: ReturnType<typeof echarts.init> | null = null
let bubbleChart: ReturnType<typeof echarts.init> | null = null
const totalItems = ref(0)
const currentPage = ref(1)
const perPage = ref(10)

// 使用统一的axios实例
import axios from '@/utils/http.js'
import echarts from '@/utils/echarts'
import { useEnhancedTable } from '@/composables/core/useEnhancedTable'
import type { ExportColumn } from '@/utils/exportTable'

/**
 * 表格增强（阶段 3.2）
 *
 * 在原分页（paginatedResults / currentPage / perPage）之上叠加筛选与排序。
 * 原有分页状态与回调全部保留，仅将表格改绑到 table.*。
 */
type KeggEnrichRow = Record<string, any>

const table = useEnhancedTable<KeggEnrichRow>(allResults, {
  pageSize: perPage.value,
  pageSizes: [10, 25, 50],
  searchFields: ['pathway_id', 'gene_ratio', 'p_value'],
})

// 与原 perPage 联动
watch(perPage, (size) => {
  table.pageSize = size
})

/** 导出列定义（GSEA 时追加 ES / NES） */
const keggExportColumns = computed<ExportColumn<KeggEnrichRow>[]>(() => {
  const cols: ExportColumn<KeggEnrichRow>[] = [
    { key: 'pathway_id', label: 'Pathway ID' },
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

/** 是否为 GSEA 模式（由表单 store 传入） */
const isGsea = computed(() => {
  const m = String(enrichmentStore.method || 'ora').toLowerCase()
  return m === 'gsea' || m.includes('gsea')
})

const fetchResults = async () => {
  showLoading?.()
  isLoading.value = true
  try {
    // 从Pinia store获取数据
    const geneId = enrichmentStore.geneList || ''
    const genomeId = enrichmentStore.selectedGenome || ''
    const pValueThreshold = enrichmentStore.pValue || 0.05
    const qValueThreshold = enrichmentStore.qValue || 0.05
    
    console.log('从store获取的数据:', { geneId, genomeId, pValueThreshold, qValueThreshold })
    
    if (!geneId) {
      errorMessage.value = 'Missing gene_id parameter'
      hasResults.value = false
      // 如果store中没有数据，返回上一页
      router.push({ name: 'KeggEnrichment' })
      return
    }
    
    // 使用multipart/form-data格式发送请求（根据API文档）
    const formData = new FormData()
    formData.append('gene_id', geneId)
    formData.append('genome_id', genomeId)
    formData.append('p_value_threshold', String(pValueThreshold))
    formData.append('q_value_threshold', String(qValueThreshold))

    // 新参数：富集方法 / 自定义背景 / GSEA 排序分值
    const method = String(enrichmentStore.method || 'ora').toLowerCase()
    formData.append('method', method)

    const background = String(enrichmentStore.background || '').trim()
    if (background) {
      formData.append('background', background)
    }

    const rankScores = String(enrichmentStore.rankScores || '').trim()
    if (method === 'gsea' && rankScores) {
      formData.append('rank_scores', rankScores)
    }
    
    // 使用配置好的axios实例调用后端API获取结果
    const data = await axios.post('/CottonOGD_api/api/v1/annotations/kegg/enrichment/', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 180000,
    }) as unknown as any
    console.log('KEGG富集API响应:', data)
    
    // 确保data是一个对象并且有status属性
    if (typeof data === 'object' && data !== null) {
      // v1：拦截器已解包，业务字段直接在 data 上（旧版为 {status, data}）
      if (data.status === 'success' || Array.isArray(data.results)) {
        // 拦截器已解包：业务数据就在 data 上；旧版才嵌在 data.data
        const resultData = data.data || data
        // 解析description字段（如果是字符串）
        allResults.value = (resultData.results || []).map((item: any) => {
          if (typeof item.description === 'string') {
            try {
              item.description = JSON.parse(item.description)
            } catch (error) {
              console.error('解析description失败:', error)
              item.description = { name: item.description, definition: '' }
            }
          }
          return item
        })
        totalItems.value = allResults.value.length
        hasResults.value = allResults.value.length > 0
        executionTime.value = 0
        plotImage.value = resultData.plot_image || null
        
        console.log('解析后的结果数据:', allResults.value)
      } else {
        errorMessage.value = data.error || 'Failed to get results'
        hasResults.value = false
      }
    } else {
      errorMessage.value = 'Invalid API response'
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
const handleSizeChange = (size: number) => {
  perPage.value = size
  currentPage.value = 1
}

// 当前页变更（前端分页，不重新请求）
const handleCurrentChange = (page: number) => {
  currentPage.value = page
}

function renderKeggCharts(): void {
  const rows = [...allResults.value]
    .sort((a, b) => Number(a.corrected_p_value ?? a.p_value ?? 1) - Number(b.corrected_p_value ?? b.p_value ?? 1))
    .slice(0, 15).reverse()
  const rowName = (r:any)=>String(r?.description?.name ?? r?.description?.definition ?? r?.pathway_id ?? '')
  const qValue = (r:any)=>{ const q=Number(r?.corrected_p_value ?? r?.p_value ?? 1); return Number.isFinite(q)&&q>0?q:1e-300 }
  const geneRatioNum = (r:any)=>{ const [a,b]=String(r?.gene_ratio||'0/1').split('/'); return Number(a)/Math.max(1,Number(b)) }
  const names=rows.map(rowName), qvals=rows.map(qValue)
  const minQ=Math.min(...qvals,1), maxQ=Math.max(...qvals,minQ)

  if (rows.length && barChartRef.value) {
    if (!barChart) barChart = echarts.init(barChartRef.value)
    barChart.setOption({
      title: { text: 'Barplot', left: 'center', textStyle: { fontSize: 13 } },
      tooltip: { trigger:'axis', axisPointer:{type:'shadow'}, formatter:(ps:any)=>{const p=Array.isArray(ps)?ps[0]:ps; const r=rows[p.dataIndex]; return `${rowName(r)}<br/>Count: ${r.gene_count}<br/>GeneRatio: ${r.gene_ratio}<br/>p.adjust: ${qValue(r).toExponential(3)}`} },
      grid: { left: 220, right: 80, top: 32, bottom: 40 },
      xAxis: { type:'value', name:'Count', nameLocation:'middle', nameGap:28 },
      yAxis: { type:'category', data:names, axisLabel:{ fontSize:11, width:200, overflow:'truncate' } },
      visualMap: { min:minQ, max:maxQ, orient:'vertical', right:0, top:'center', text:['p.adjust',''], dimension:1, inRange:{ color:['#d73027','#fc8d59','#4575b4'] }, formatter:(v:number)=>Number(v).toExponential(1) },
      series: [{ type:'bar', data: rows.map((r)=>[Number(r.gene_count ?? 0), qValue(r)]), barMaxWidth:18 }],
    }, true)
  } else if (barChart) { barChart.clear() }

  if (rows.length && bubbleChartRef.value) {
    if (!bubbleChart) bubbleChart = echarts.init(bubbleChartRef.value)
    const counts = rows.map((r)=>Number(r.gene_count ?? r.genes?.length ?? 0))
    const minC=Math.min(...counts,1), maxC=Math.max(...counts,minC)
    const sizeFor=(c:number)=>8 + 22*(maxC===minC?0.5:(c-minC)/(maxC-minC))
    bubbleChart.setOption({
      title: { text: 'Dotplot', left: 'center', textStyle: { fontSize: 13 } },
      tooltip: { formatter:(p:any)=>{const r=rows[p.dataIndex]; return `${rowName(r)}<br/>GeneRatio: ${r.gene_ratio}<br/>Count: ${r.gene_count}<br/>p.adjust: ${qValue(r).toExponential(3)}`} },
      grid: { left: 220, right: 90, top: 32, bottom: 40 },
      xAxis: { type:'value', name:'GeneRatio', nameLocation:'middle', nameGap:28, min:0 },
      yAxis: { type:'category', data:names, axisLabel:{ fontSize:11, width:200, overflow:'truncate' } },
      visualMap: { min:minQ, max:maxQ, orient:'vertical', right:0, top:'center', text:['p.adjust',''], dimension:2, inRange:{ color:['#d73027','#fc8d59','#4575b4'] }, formatter:(v:number)=>Number(v).toExponential(1) },
      series: [{ type:'scatter', symbolSize:(v:any)=>sizeFor(Number(v[1])), data: rows.map((r)=>[geneRatioNum(r), Number(r.gene_count ?? 0), qValue(r)]) }],
    }, true)
  } else if (bubbleChart) { bubbleChart.clear() }
}
const handleResize = ()=>{ barChart?.resize(); bubbleChart?.resize() }
window.addEventListener('resize', handleResize)
onBeforeUnmount(()=>{ window.removeEventListener('resize', handleResize); barChart?.dispose(); bubbleChart?.dispose() })
watch(allResults, ()=>nextTick(renderKeggCharts), { deep:true })

onMounted(async () => {
  await fetchResults()
  nextTick(renderKeggCharts)
})
</script>

<style scoped>
/* 铺满页面：全局 .container 已限制 100% 宽度 */
/* 容器宽度移除（全局 .container 已覆盖） */

.table {
  margin-bottom: 0;
}

.pagination-container {
  display: flex;
  justify-content: center;
  margin-top: 1rem;
}

.gene-list {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.gene-tag {
  background-color: #e9ecef;
  border-radius: 4px;
  padding: 2px 6px;
  font-size: 0.8rem;
  white-space: nowrap;
}
</style>
