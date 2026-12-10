<template>
  <div class="container mt-4">
    <h2 class="mb-4">{{ t('gene_expression_analysis_results') }}</h2>
    
    <el-form @submit.prevent="handlePerPageChange" class="mb-3">
      <el-row :gutter="20" align="middle">
        <el-col :span="6">
          <el-form-item :label="t('results_per_page')" label-width="120px">
            <el-select v-model.number="perPage" class="w-32" @change="handlePerPageChange">
              <el-option value="5" label="5"></el-option>
              <el-option value="10" label="10"></el-option>
              <el-option value="25" label="25"></el-option>
              <el-option value="50" label="50"></el-option>
            </el-select>
          </el-form-item>
        </el-col>
        <el-col :span="4">
          <span class="text-gray-500">{{ t('records') }}</span>
        </el-col>
      </el-row>
    </el-form>
    
    <div v-loading="loading" element-loading-text="Loading..." class="mb-4">
      <div v-if="results.length > 0">
        <el-card class="mb-4">
          <template #header>
            <div class="card-header" style="display: flex; justify-content: space-between; align-items: center;">
              <span>{{ t('expression_data') }}</span>
              <el-button 
                type="primary" 
                size="small" 
                @click="downloadExpressionData"
                icon="el-icon-download"
              >
                {{ t('download_data') }}
              </el-button>
            </div>
          </template>
          <el-table :data="paginatedResults" style="width: 100%">
            <el-table-column :prop="'geneid'" :label="t('gene_id')" width="180"></el-table-column>
            <el-table-column 
              v-for="tissue in tissues" 
              :key="tissue.value"
              :label="tissue.label"
              min-width="100"
            >
              <template #default="scope">
                <div v-if="scope.row[tissue.value] !== undefined">
                  {{ scope.row[tissue.value].toFixed(4) }}
                </div>
                <div v-else>-</div>
              </template>
            </el-table-column>
          </el-table>
          <el-pagination
          v-if="total > perPage"
          v-model:current-page="currentPage"
          v-model:page-size="perPage"
          :page-sizes="[5, 10, 25, 50]"
          layout="total, sizes, prev, pager, next, jumper"
          :total="total"
          @size-change="handlePerPageChange"
          @current-change="changePage"
          class="mt-4"
        />
        </el-card>
        

                <el-card class="mb-4">
          <template #header>
            <div class="card-header">
              <span>{{ t('expression_level_visualization') }}</span>
            </div>
          </template>

          <!-- 图表控制栏：设置项与操作按钮横向排列，始终可见 -->
          <div class="heatmap-toolbar">
            <div class="heatmap-toolbar__group">
              <span class="heatmap-toolbar__label">{{ t('low_color') }}</span>
              <el-color-picker v-model="heatmapConfig.lowColor" size="small" />
            </div>
            <div class="heatmap-toolbar__group">
              <span class="heatmap-toolbar__label">{{ t('mid_color') }}</span>
              <el-color-picker v-model="heatmapConfig.midColor" size="small" />
            </div>
            <div class="heatmap-toolbar__group">
              <span class="heatmap-toolbar__label">{{ t('high_color') }}</span>
              <el-color-picker v-model="heatmapConfig.highColor" size="small" />
            </div>
            <div class="heatmap-toolbar__group heatmap-toolbar__group--slider">
              <span class="heatmap-toolbar__label">{{ t('font_size') }}</span>
              <el-slider v-model="heatmapConfig.fontSize" :min="8" :max="24" :step="1" show-stops class="font-slider" />
            </div>
            <div class="heatmap-toolbar__group">
              <span class="heatmap-toolbar__label">{{ t('use_log2') }}</span>
              <el-switch v-model="heatmapConfig.useLog2" />
            </div>
            <div class="heatmap-toolbar__group">
              <span class="heatmap-toolbar__label">Show Values</span>
              <el-switch v-model="heatmapConfig.showValues" />
            </div>
            <div v-if="heatmapConfig.useLog2 && heatmapConfig.showValues" class="heatmap-toolbar__group">
              <span class="heatmap-toolbar__label">Value Type</span>
              <el-select v-model="heatmapConfig.valueType" size="small" class="value-type-select">
                <el-option label="Original FPKM" value="original" />
                <el-option label="Log2(FPKM+1)" value="log2" />
              </el-select>
            </div>
            <div class="heatmap-toolbar__actions">
              <el-button type="primary" size="small" @click="renderHeatmap">
                <el-icon><Refresh /></el-icon> {{ t('regenerate') }}
              </el-button>
              <el-button type="primary" size="small" @click="downloadHeatmap" :disabled="!hasHeatmapData">
                <el-icon><Download /></el-icon> {{ t('download_image') }}
              </el-button>
            </div>
          </div>

          <div v-if="hasHeatmapData" class="heatmap-container">
            <div ref="heatmapChartRef" class="heatmap-echarts" />
          </div>
          <div v-else-if="heatmapImage" class="heatmap-container mt-3" style="overflow:auto;width:100%;max-height:600px;border:1px solid #e4e7ed;border-radius:4px;">
            <div style="min-width:800px;min-height:500px;display:flex;justify-content:center;align-items:center;">
              <el-image :src="`data:image/png;base64,${heatmapImage}`" :alt="t('gene_expression_heatmap')" fit="contain" style="max-width:none;max-height:none;" />
            </div>
          </div>
          <el-alert v-else type="info" :title="t('no_heatmap_image_available')" show-icon class="mt-3" />
        </el-card>

        
      </div>
      
      <el-alert
        v-else
        type="info"
        :title="t('no_expression_data_available')"
        show-icon
        class="mb-4"
      />
    </div>
    
    <div class="mt-3">
      <router-link to="/tools/gene-expression">
        <el-button type="default">{{ t('back') }}</el-button>
      </router-link>
    </div>
    
    <!-- 回到顶部 -->
    <el-backtop :right="40" :bottom="40" />
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted, computed, watch, onBeforeUnmount, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { Download, Refresh } from '@element-plus/icons-vue'
import echarts from '@/utils/echarts'
import { useGeneExpressionStore } from '@/stores/modules/expression'

const { t } = useI18n()

const route = useRoute()
const router = useRouter()
const geneExpressionStore = useGeneExpressionStore()

// 页面数据
const perPage = ref(10)
const geneList = ref('')
const selectedTissue = ref('')
const currentPage = ref(1)
const total = ref(0)
const heatmapChartRef = ref<HTMLElement | null>(null)
let heatmapChart: ReturnType<typeof echarts.init> | null = null
const heatmapLoading = ref(false)

// 热图配置（保留原有字段：useLog2 / showValues / valueType / 颜色）
const heatmapConfig = ref({
  lowColor: '#0000FF',
  midColor: '#00FF00',
  highColor: '#FF0000',
  fontFamily: 'Arial',
  fontSize: 12,
  useLog2: false,
  showValues: false,
  valueType: 'original' as 'original' | 'log2',
})

// 从 store 获取响应式数据
const results = computed(() => {
  const storeResults = geneExpressionStore.results
  // 如果结果是对象且包含expression字段，返回expression数组
  if (typeof storeResults === 'object' && !Array.isArray(storeResults) && storeResults.expression) {
    return storeResults.expression
  }
  // 否则返回原始结果
  return storeResults
})
const loading = computed(() => geneExpressionStore.loading)
const heatmapImage = computed(() => geneExpressionStore.heatmapImage)

// 分页后的数据
const paginatedResults = computed(() => {
  if (!Array.isArray(results.value)) return []
  
  const start = (currentPage.value - 1) * perPage.value
  const end = start + perPage.value
  return results.value.slice(start, end)
})

// 从后端返回的数据中动态获取组织列表
const allTissues = computed(() => {
  // 从 store 获取结果
  const storeResults = geneExpressionStore.results
  
  // 如果结果为空，返回空数组
  if (!storeResults) {
    return []
  }
  
  // 处理对象格式的结果
  if (typeof storeResults === 'object' && !Array.isArray(storeResults)) {
    // 如果对象包含tissues字段，直接使用
    if (storeResults.tissues && Array.isArray(storeResults.tissues)) {
      return storeResults.tissues.map((tissue: string) => ({
        value: tissue,
        label: tissue
      }))
    }
    // 如果对象包含expression字段，从expression中提取
    if (storeResults.expression && Array.isArray(storeResults.expression) && storeResults.expression.length > 0) {
      const firstResult = storeResults.expression[0]
      if (firstResult) {
        // 提取所有非 ID 列名
        const tissueColumns = Object.keys(firstResult).filter(key => 
          key !== 'id_id' && key !== 'geneid' && typeof firstResult[key] === 'number'
        )
        // 转换为组织列表格式
        return tissueColumns.map(col => ({
          value: col,
          label: col
        }))
      }
    }
    return []
  }
  
  // 处理数组格式的结果
  if (Array.isArray(storeResults) && storeResults.length > 0) {
    // 从第一个结果对象中提取列名，排除 id_id 和 geneid
    const firstResult = storeResults[0]
    if (!firstResult) {
      return []
    }
    
    // 提取所有非 ID 列名
    const tissueColumns = Object.keys(firstResult).filter(key => 
      key !== 'id_id' && key !== 'geneid' && typeof firstResult[key] === 'number'
    )
    
    // 转换为组织列表格式
    return tissueColumns.map(col => ({
      value: col,
      label: col
    }))
  }
  
  return []
})

// 使用用户检索指定的组织
const tissues = computed(() => {
  // 从路由参数获取指定的组织
  const tissueParam = route.query.tissue as string || ''
  
  if (tissueParam) {
    // 如果指定了特定组织，返回该组织
    const selectedTissue = allTissues.value.find((t: { value: string; label: string }) => t.value === tissueParam)
    return selectedTissue ? [selectedTissue] : allTissues.value
  } else {
    // 如果没有指定，返回所有组织
    return allTissues.value
  }
})

// 总页数
const totalPages = computed(() => Math.ceil(total.value / perPage.value))

const handlePerPageChange = () => { currentPage.value = 1 }
const changePage = (page: number) => { currentPage.value = page }

const hasHeatmapData = computed(() => Array.isArray(results.value) && results.value.length > 0 && tissues.value.length > 0)

function heatmapRawValue(row: any, tissue: string): number | null {
  const v = row?.[tissue]
  if (v === null || v === undefined || v === '' || v === 'NA') return null
  const n = Number(v)
  return Number.isFinite(n) ? n : null
}

function renderHeatmap(): void {
  if (!heatmapChartRef.value || !hasHeatmapData.value) return
  if (!heatmapChart) heatmapChart = echarts.init(heatmapChartRef.value)
  const genes = (results.value || []).map((r: any) => String(r.geneid || r.gene_id || ''))
  const tissueNames = tissues.value.map((t: { value: string; label: string }) => t.label || t.value)
  const tissueKeys = tissues.value.map((t: { value: string; label: string }) => t.value)
  const data: Array<[number, number, number | null, number | null]> = []
  let min = Infinity, max = -Infinity
  results.value.forEach((row: any, yi: number) => {
    tissueKeys.forEach((tk: string, xi: number) => {
      const raw = heatmapRawValue(row, tk)
      const plot = raw == null ? null : (heatmapConfig.value.useLog2 ? Math.log2(raw + 1) : raw)
      if (plot != null) { if (plot < min) min = plot; if (plot > max) max = plot }
      data.push([xi, yi, plot, raw])
    })
  })
  if (!Number.isFinite(min)) { min = 0; max = 1 }
  if (min === max) max = min + 1
  const showValues = heatmapConfig.value.showValues
  const valueType = heatmapConfig.value.valueType
  heatmapChart.setOption({
    tooltip: {
      formatter: (p: any) => {
        const [xi, yi, , raw] = p.value as [number, number, number | null, number | null]
        const g = genes[yi] ?? ''; const ti = tissueNames[xi] ?? ''
        const rawTxt = raw == null ? 'NA' : Number(raw).toFixed(4)
        const logTxt = raw == null ? 'NA' : Math.log2(Number(raw) + 1).toFixed(4)
        return `${g}<br/>${ti}<br/>FPKM: ${rawTxt}<br/>log2(FPKM+1): ${logTxt}`
      },
    },
    grid: { left: 130, right: 50, top: 70, bottom: 90 },
    xAxis: { type: 'category', data: tissueNames, axisLabel: { rotate: 45, fontSize: heatmapConfig.value.fontSize } },
    yAxis: { type: 'category', data: genes, axisLabel: { fontSize: heatmapConfig.value.fontSize } },
    visualMap: {
      min, max, calculable: true, orient: 'horizontal', left: 'center', bottom: 10,
      inRange: { color: [heatmapConfig.value.lowColor, heatmapConfig.value.midColor, heatmapConfig.value.highColor] },
    },
    series: [{
      type: 'heatmap',
      data: data.map(([x, y, plot, raw]) => [x, y, plot == null ? '-' : plot, raw]),
      label: {
        show: showValues,
        fontSize: Math.max(8, heatmapConfig.value.fontSize - 2),
        formatter: (p: any) => {
          const raw = p.value?.[3]
          if (raw == null) return ''
          const v = valueType === 'log2' ? Math.log2(Number(raw) + 1) : Number(raw)
          return Number(v).toFixed(2)
        },
      },
      emphasis: { itemStyle: { shadowBlur: 8, shadowColor: 'rgba(0,0,0,0.35)' } },
    }],
  }, true)
}

const downloadHeatmap = () => {
  if (heatmapChart) {
    const url = heatmapChart.getDataURL({ type: 'png', pixelRatio: 2, backgroundColor: '#ffffff' })
    const a = document.createElement('a'); a.href = url; a.download = 'gene_expression_heatmap.png'; a.click(); return
  }
  if (heatmapImage.value) {
    const a = document.createElement('a'); a.href = `data:image/png;base64,${heatmapImage.value}`; a.download = 'gene_expression_heatmap.png'; a.click()
  }
}

// 下载表达量数据
const downloadExpressionData = () => {
  if (!Array.isArray(results.value) || results.value.length === 0) {
    alert(t('no_expression_data_available_for_download'))
    return
  }

  // 获取所有组织列名
  const tissueColumns = tissues.value.map((t: { value: string; label: string }) => t.value)
  
  // 构建CSV表头
  const headers = ['Gene ID', ...tissueColumns]
  
  // 构建CSV行
  const rows = results.value.map((item: { geneid: string; [key: string]: any }) => {
    const row = [item.geneid]
    tissueColumns.forEach((col: string) => {
      row.push(item[col] !== undefined ? item[col] : '-')
    })
    return row
  })
  
  // 组合表头和行
  const csvContent = [
    headers.join(','),
    ...rows.map(row => row.join(','))
  ].join('\n')
  
  const bom = new Uint8Array([0xEF, 0xBB, 0xBF])
  const blob = new Blob([bom, csvContent], { type: 'text/csv;charset=utf-8;' })
  const link = document.createElement('a')
  
  if (link.download !== undefined) {
    const url = URL.createObjectURL(blob)
    link.setAttribute('href', url)
    link.setAttribute('download', 'gene_expression_data.csv')
    link.style.visibility = 'hidden'
    document.body.appendChild(link)
    link.click()
    document.body.removeChild(link)
  }
}

watch([results, tissues, heatmapConfig], () => {
  nextTick(renderHeatmap)
}, { deep: true })

const handleResize = () => heatmapChart?.resize()
window.addEventListener('resize', handleResize)
onBeforeUnmount(() => {
  window.removeEventListener('resize', handleResize)
  heatmapChart?.dispose(); heatmapChart = null
})

// 加载结果数据
const loadResults = async () => {
  // 从 store 获取查询参数和结果
  const queryParams = geneExpressionStore.queryParams
  const storeResults = geneExpressionStore.results
  
  geneList.value = queryParams.geneList
  selectedTissue.value = queryParams.tissue
  
  // 解析用户输入的基因ID
  const userGeneIds = queryParams.geneList.trim().split(/[\s,]+/).filter(gene => gene.trim())
  
  if (userGeneIds.length === 0) {
    total.value = 0
    return
  }
  
  console.log('用户输入的基因ID:', userGeneIds)
  console.log('从 store 获取的结果:', storeResults)
  console.log('storeResults 是否为数组:', Array.isArray(storeResults))
  
  // 处理结果数据
  if (Array.isArray(storeResults) && storeResults.length > 0) {
    // 假设 storeResults 已经是正确的格式
    total.value = storeResults.length
    console.log('处理后的结果数据:', storeResults)
    console.log('total数据:', total)
  } else if (storeResults && typeof storeResults === 'object') {
    // 如果 storeResults 是一个对象，检查是否包含expression字段
    try {
      if (storeResults.expression && Array.isArray(storeResults.expression)) {
        // 使用expression数组作为结果
        total.value = storeResults.expression.length
        console.log('使用expression数组作为结果:', storeResults.expression)
      } else if (storeResults.genes && Array.isArray(storeResults.genes)) {
        // 使用genes数组作为结果
        total.value = storeResults.genes.length
        console.log('使用genes数组作为结果:', storeResults.genes)
      } else {
        console.error('无效的结果数据格式:', storeResults)
        total.value = 0
      }
    } catch (error) {
      console.error('解析结果数据失败:', error)
      total.value = 0
    }
  } else {
    console.error('没有可用的结果数据')
    total.value = 0
  }
}

// 检查是否有结果数据，如果没有则重定向回输入页面
const checkResults = () => {
  const results = geneExpressionStore.results
  if (!results) {
    console.warn('没有结果数据，重定向回输入页面')
    router.push({
      path: '/tools/gene-expression'
    })
  } else if (Array.isArray(results) && results.length === 0) {
    console.warn('结果数组为空，重定向回输入页面')
    router.push({
      path: '/tools/gene-expression'
    })
  } else if (typeof results === 'object') {
    // 检查对象是否包含有效的数据
    if (!results.expression && !results.genes) {
      console.warn('结果对象不包含有效数据，重定向回输入页面')
      router.push({
        path: '/tools/gene-expression'
      })
    }
  }
}

// 组件挂载时加载数据
onMounted(() => {
  checkResults()
  loadResults()
  nextTick(() => renderHeatmap())
})

watch(heatmapChartRef, (el) => {
  if (el) nextTick(() => { renderHeatmap(); setTimeout(() => heatmapChart?.resize(), 120) })
})

watch(hasHeatmapData, (v) => {
  if (v) nextTick(() => { renderHeatmap(); setTimeout(() => heatmapChart?.resize(), 120) })
})
</script>

<style scoped>
.pagination {
  margin-top: 1rem;
}

.btn-secondary {
  background-color: #6c757d;
  border-color: #6c757d;
}

.btn-secondary:hover {
  background-color: #5a6268;
  border-color: #545b62;
}

.spinner-border {
  width: 3rem;
  height: 3rem;
}

/* 图表控制栏：横向排列，超宽自动换行 */
.heatmap-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px 22px;
  padding: 10px 14px;
  margin-bottom: 12px;
  background-color: #f8f9fa;
  border: 1px solid #e9ecef;
  border-radius: 8px;
}

.heatmap-toolbar__group {
  display: flex;
  align-items: center;
  gap: 8px;
}

.heatmap-toolbar__group--slider {
  min-width: 220px;
  flex: 1 1 220px;
  max-width: 360px;
}

.heatmap-toolbar__label {
  font-size: 13px;
  color: #495057;
  white-space: nowrap;
}

.font-slider {
  flex: 1;
}

.value-type-select {
  width: 150px;
}

.heatmap-toolbar__actions {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-left: auto;
}

@media (max-width: 768px) {
  .heatmap-toolbar__actions {
    margin-left: 0;
    width: 100%;
    justify-content: flex-end;
  }
}

/* 热图容器样式 */
.heatmap-container {
  margin-top: 1rem;
  border: 1px solid #dee2e6;
  border-radius: 0.375rem;
  padding: 1rem;
  background-color: #f8f9fa;
  width: 100%;
}
.heatmap-echarts {
  width: 100%;
  height: 560px;
  min-height: 360px;
}

.heatmap-wrapper {
  display: flex;
  width: 100%;
  overflow-x: auto;
}

.heatmap-wrapper > div {
  display: flex;
  flex-direction: column;
  margin: 0;
  padding: 0;
}

/* 基因标签样式 */
.gene-labels {
  margin-right: 10px;
  white-space: nowrap;
  min-width: 150px;
}

.gene-label {
  height: 25px; /* 每个基因固定高度 */
  line-height: 25px;
  font-size: 11px;
  text-align: right;
  padding-right: 8px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  width: 100%;
}

/* 热图内容样式 */
.heatmap-content {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

/* 组织标签样式 */
.tissue-labels {
  display: flex;
  margin-bottom: 5px;
  transform-origin: left top;
  overflow: visible;
  padding-bottom: 50px; /* 为倾斜标签预留空间 */
}

.tissue-label {
  width: 60px; /* 增加宽度以容纳倾斜文本 */
  height: 25px;
  line-height: 25px;
  font-size: 11px;
  text-align: center;
  margin-right: 0;
  white-space: nowrap;
  overflow: visible;
  transform: rotate(-45deg); /* 倾斜45度 */
  transform-origin: left bottom;
  position: relative;
  left: 0;
  top: 0;
  box-sizing: border-box;
  padding: 0 5px;
}

/* 热图样式 */
.heatmap {
  display: flex;
  flex-direction: column;
  border: 1px solid #dee2e6;
  background-color: white;
  position: relative;
  overflow: hidden;
  padding: 0;
  margin: 0;
  width: auto;
  min-width: 0;
  min-height: 200px;
}

/* 确保热图表格和单元格正确显示 */
.heatmap table {
  border-collapse: collapse;
  width: auto;
  height: auto;
  margin: 0;
  padding: 0;
  display: block;
}

.heatmap td {
  width: 25px !important; /* 固定每个单元格宽度 */
  height: 25px !important; /* 固定每个单元格高度，与基因标签高度一致 */
  padding: 0 !important;
  border: 1px solid #eee !important;
  cursor: pointer !important;
  box-sizing: border-box !important;
  background-color: #f0f0f0 !important;
  font-size: 0; /* 隐藏单元格内容，只显示颜色 */
}

.heatmap tr {
  height: 25px !important; /* 固定每行高度，与基因标签高度一致 */
  display: table-row !important;
  box-sizing: border-box !important;
}

/* 颜色刻度样式 */
.color-scale {
  margin-top: 10px;
  display: flex;
  align-items: center;
}

.color-scale-label {
  font-size: 12px;
  margin-right: 10px;
  white-space: nowrap;
}

.color-scale-gradient {
  flex: 1;
  height: 20px;
  background: linear-gradient(to right, #0000ff, #00ffff, #00ff00, #ffff00, #ff8800, #ff0000);
  border: 1px solid #dee2e6;
}

.color-scale-values {
  display: flex;
  justify-content: space-between;
  margin-top: 5px;
  width: 100%;
}

.color-scale-values span {
  font-size: 10px;
  min-width: 30px;
  text-align: center;
}
</style>