<template>
  <div class="container mt-4">
    <el-row :gutter="20" class="mb-4">
      <el-col :span="18">
        <h2>{{ t('kegg_annotation') }} {{ t('results') }}</h2>
      </el-col>
      <el-col :span="6" class="text-right">
        <el-tag type="info" v-if="executionTime">Executed in {{ executionTime }} seconds</el-tag>
      </el-col>
    </el-row>
    
    <!-- 返回按钮 -->
    <router-link to="/tools/kegg-annotation" class="mb-4">
      <el-button type="default">{{ t('return_search') }}</el-button>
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
      :title="t('no_results') + '. Please try with different gene IDs.'"
      show-icon
      class="mb-4"
    />
    
    <!-- 结果显示 -->
    <div v-else>
      <!-- 图表区域 -->
      <el-card class="mt-5" v-if="chartData.labels && chartData.labels.length > 0">
        <template #header>
          <div class="card-header">
            <span>{{ t('kegg_pathway') }}</span>
          </div>
        </template>
        <div class="chart-container" style="height: 400px;">
          <canvas ref="chartCanvas"></canvas>
        </div>
      </el-card>
      
      <!-- 表格区域 -->
      <el-card class="mb-4">
        <template #header>
          <div class="d-flex justify-content-between align-items-center">
            <span>Annotation {{ t('results') }}</span>
            <el-tag type="primary">{{ totalItems }} results</el-tag>
          </div>
        </template>

        <!-- 关键词筛选 + 计数 + 导出（阶段 3.2 新增） -->
        <TableToolbar
          v-model="table.keyword"
          :total="table.total"
          :columns="exportColumns"
          :rows="table.sortedRows"
          filename="kegg_annotation_results.csv"
          class="mb-3"
        />

        <el-table
          :data="table.pagedData"
          style="width: 100%"
          @sort-change="table.handleSortChange"
        >
          <el-table-column prop="Chr" label="Chr" width="80" sortable="custom" />
          <el-table-column prop="Start" label="Start" width="100" sortable="custom" />
          <el-table-column prop="End" label="End" width="100" sortable="custom" />
          <el-table-column prop="ID" label="ID" width="150" sortable="custom" />
          <el-table-column prop="match" label="KO" width="120" sortable="custom" />
          <el-table-column prop="Description" :label="t('pathway_name')" sortable="custom" />
        </el-table>

        <!-- 分页（阶段 3.2 新增：原页面无分页，结果多时无法浏览） -->
        <div v-if="table.total > table.pageSize" class="pagination-container">
          <el-pagination
            v-model:current-page="table.currentPage"
            v-model:page-size="table.pageSize"
            :page-sizes="table.pageSizes"
            layout="total, sizes, prev, pager, next, jumper"
            :total="table.total"
          />
        </div>
      </el-card>
    </div>
    
    <!-- 回到顶部 -->
    <el-backtop :right="40" :bottom="40" />
  </div>
</template>

<script setup lang="ts">
import { useI18n } from 'vue-i18n'
const { t } = useI18n()
import { ref, onMounted, nextTick, inject, watch } from 'vue'
import { useRoute } from 'vue-router'
import Chart from 'chart.js/auto'
import { useEnrichmentStore } from '@/stores/modules/enrichment'

const route = useRoute()
const enrichmentStore = useEnrichmentStore()
const showLoading = inject('showLoading') as (() => void) | undefined
const hideLoading = inject('hideLoading') as (() => void) | undefined

// 使用 ref 获取 canvas 元素
const chartCanvas = ref<HTMLCanvasElement | null>(null)

// 页面数据
const results = ref<any[]>([])
const hasResults = ref(true)
const chart = ref<any>(null)
const isLoading = ref(false)
const errorMessage = ref('')
const executionTime = ref(0)
const totalItems = ref(0)
const totalGenes = ref(0)
const annotatedGenes = ref(0)
const chartData = ref<{ labels: string[], data: number[] }>({ labels: [], data: [] })

// 使用统一的axios实例
import axios from '@/utils/http.js'
import { useEnhancedTable } from '@/composables/core/useEnhancedTable'
import type { ExportColumn } from '@/utils/exportTable'

/**
 * 表格增强（阶段 3.2）
 *
 * 原页面直接把 results 全量渲染、无分页；
 * 这里在不改动取数逻辑的前提下补上筛选 / 排序 / 分页 / 导出。
 */
type KeggRow = Record<string, any>

const table = useEnhancedTable<KeggRow>(results, {
  pageSize: 10,
  pageSizes: [10, 25, 50],
  searchFields: ['ID', 'match', 'Description', 'Chr'],
})

/** 导出列定义 */
const exportColumns: ExportColumn<KeggRow>[] = [
  { key: 'Chr', label: 'Chr' },
  { key: 'Start', label: 'Start' },
  { key: 'End', label: 'End' },
  { key: 'ID', label: 'ID' },
  { key: 'match', label: 'KO' },
  { key: 'Description', label: 'Description' },
]

const fetchResults = async () => {
  showLoading?.()
  isLoading.value = true
  try {
    // 从URL参数获取gene_id
    const geneId = route.query.gene_id as string || ''
    // 从Pinia store获取基因组信息
    const genomeId = enrichmentStore.selectedGenome || ''
    
    if (!geneId) {
      errorMessage.value = '缺少基因ID'
      hasResults.value = false
      return
    }
    
    // 使用配置好的axios实例调用后端API获取结果
    const responseData = await axios.get('/CottonOGD_api/api/v1/annotations/kegg/annotation/', {
      params: {
        gene_id: geneId,
        genome_id: genomeId
      }
    }) as any
    
    console.log('KEGG注释API响应:', responseData)
    
    // v1：拦截器已解包，业务字段直接在 responseData 上（旧版为 {status, data}）
    if (responseData && (responseData.status === 'success' || Array.isArray(responseData.results))) {
        // 拦截器已解包：业务数据在 responseData 上；旧版才嵌在 responseData.data
        const payload = responseData.data || responseData
        results.value = payload.results || []
        totalItems.value = results.value.length
        totalGenes.value = payload.gene_list ? payload.gene_list.length : 0
        annotatedGenes.value = results.value.length
        
        // 确保chart_data是正确的格式
        if (payload.chart_data) {
          chartData.value = {
            labels: payload.chart_data.labels || [],
            data: payload.chart_data.data || []
          }
        } else {
          chartData.value = { labels: [], data: [] }
        }
        
        hasResults.value = results.value.length > 0
        
        console.log('KEGG注释结果:', results.value)
        console.log('图表数据:', chartData.value)
        console.log('图表标签数量:', chartData.value.labels.length)
        console.log('图表数据数量:', chartData.value.data.length)
        
        // 在DOM更新后再渲染图表
        await nextTick()
        renderChart()
    } else {
      errorMessage.value = responseData.error || '获取结果失败'
      hasResults.value = false
    }
  } catch (error: any) {
    errorMessage.value = '获取结果失败: ' + (error.message || error)
    console.error(t('error') + ' fetching results:', error)
    hasResults.value = false
  } finally {
    isLoading.value = false
    hideLoading?.()
  }
}

const renderChart = () => {
  console.log('渲染KEGG通路分布图表...')
  console.log('图表数据:', chartData.value)
  
  // 获取canvas元素（使用ref）
  const canvas = chartCanvas.value
  if (!canvas) {
    console.error('没有找到chartCanvas元素')
    return
  }
  
  // 销毁现有图表（如果存在）
  if (chart.value) {
    chart.value.destroy()
    chart.value = null
  }
  
  // 如果没有图表数据，不渲染
  if (!chartData.value.labels || chartData.value.labels.length === 0) {
    console.log('没有图表数据，不渲染图表')
    return
  }
  
  // 创建新图表
  chart.value = new Chart(canvas, {
    type: 'bar',
    data: {
      labels: chartData.value.labels,
      datasets: [{
        label: '',
        data: chartData.value.data,
        backgroundColor: 'rgba(54, 162, 235, 0.5)',
        borderColor: 'rgba(54, 162, 235, 1)',
        borderWidth: 1
      }]
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: {
        legend: {
          display: false
        }
      },
      scales: {
        y: {
          beginAtZero: true,
          title: {
            display: true,
            text: 'Count'
          }
        },
        x: {
          title: {
            display: true,
            text: ''
          }
        }
      }
    }
  })
}

// 监听chartData变化，确保DOM更新后再渲染图表
watch(
  () => chartData.value,
  async (newData) => {
    if (newData && newData.labels && newData.labels.length > 0) {
      await nextTick() // 等待DOM更新
      renderChart()
    }
  },
  { deep: true }
)

// 生命周期
onMounted(async () => {
  await fetchResults()
})
</script>

<style scoped>
/* 铺满页面：全局 .container 已限制 100% 宽度 */
/* 容器宽度移除（全局 .container 已覆盖） */

.card {
  box-shadow: 0 2px 4px rgba(0,0,0,0.1);
}

.card-header {
  background-color: #f8f9fa;
  font-weight: bold;
}

.table {
  margin-bottom: 0;
}

.form-group {
  display: flex;
  align-items: center;
}

.pagination {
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

/* 图表容器样式 */
.chart-container {
  position: relative;
  height: 400px;
  width: 100%;
}

canvas {
  height: 100% !important;
  width: 100% !important;
}
</style>
