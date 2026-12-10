<template>
  <div class="container mt-4">
    <el-row :gutter="20" class="mb-4">
      <el-col :span="18">
        <h2>{{ t('interproscan_annotation') }}</h2>
      </el-col>
      <el-col :span="6" class="text-right">
        <el-tag type="info" v-if="analysesLoaded">已加载 {{ analysesCount }} 个分析来源</el-tag>
      </el-col>
    </el-row>

    <!-- 返回按钮 -->
    <router-link to="/annotation/eggnog" class="mb-4">
      <el-button type="default">{{ t('return_eggnog') }}</el-button>
    </router-link>

    <el-card class="mb-4">
      <template #header>
        <div class="card-header">
          <span>{{ t('interproscan_query') }}</span>
        </div>
      </template>

      <el-form @submit.prevent="handleQuery" label-width="160px">
        <el-form-item :label="t('interproscan_protein_id')" required>
          <el-input
            v-model="proteinId"
            placeholder="请输入蛋白质 ID（query 或蛋白 ID）"
            @keyup.enter="handleQuery"
          />
        </el-form-item>

        <el-form-item v-if="analysesOptions.length > 0">
          <el-select
            v-model="analysisFilter"
            :placeholder="t('interproscan_analysis_filter')"
            style="width: 220px"
            filterable
          >
            <el-option
              v-for="item in analysesOptions"
              :key="item.analysis"
              :label="item.analysis"
              :value="item.analysis"
            />
          </el-select>
        </el-form-item>

        <el-form-item>
          <el-button type="primary" native-type="submit">
            <el-icon><Search /></el-icon>
            {{ t('interproscan_query_action') }}
          </el-button>
        </el-form-item>

        <el-form-item>
          <el-alert
            v-if="errorMessage"
            type="error"
            :title="errorMessage"
            show-icon
          />
        </el-form-item>
      </el-form>
    </el-card>

    <!-- 查询结果 -->
    <el-card v-if="result">
      <template #header>
        <div class="card-header">
          <span>{{ t('interproscan_results') }}</span>
          <el-tag v-if="result.found" type="success" size="small">
            {{ t('records') }} {{ (result.total ?? 0) }}
          </el-tag>
          <el-tag v-else type="warning" size="small">
            {{ result.missing_reason || 'NO_INTERPROSCAN_MATCH' }}
          </el-tag>
        </div>
      </template>

      <!-- 无匹配状态 -->
      <el-alert
        v-if="!result.found"
        type="warning"
        :title="t('interproscan_no_annotation')"
        show-icon
        class="mb-4"
      />

      <!-- 匹配列表（逐行保留原始记录，按 Analysis 过滤 + 分页） -->
      <div v-else-if="result.items && result.items.length" class="mb-4">
        <TableToolbar
          v-model="table.keyword"
          :total="result.total"
          :columns="exportColumns"
          :rows="table.sortedRows"
          filename="interproscan_matches.csv"
          class="mb-3"
        />

        <el-table
          :data="table.pagedData"
          style="width: 100%"
          @sort-change="table.handleSortChange"
        >
          <el-table-column prop="analysis" label="Analysis（来源）" width="150" sortable="custom" />
          <el-table-column prop="signature_accession" label="Signature accession（签名）" width="150" sortable="custom" />
          <el-table-column prop="signature_description" label="Signature description（签名描述）" min-width="200" />
          <el-table-column prop="start" label="Start（起始位置）" width="100" sortable="custom" />
          <el-table-column prop="stop" label="Stop（结束位置）" width="100" sortable="custom" />
          <el-table-column prop="score" label="Score（打分）" width="120" sortable="custom" />
          <el-table-column prop="interpro_accession" label="InterPro accession（InterPro）" width="120" sortable="custom" />
          <el-table-column prop="interpro_description" label="InterPro description（描述）" min-width="240" />
          <el-table-column prop="go_annotations" label="GO annotations（GO注释）" width="180" />
          <el-table-column prop="pathway_annotations" label="Pathways annotations（通路注释）" min-width="180" />
          <el-table-column prop="match_evalue" label="match_evalue（匹配E-value）" width="140" />
          <el-table-column prop="match_score" label="match_score（匹配打分）" width="120" />
        </el-table>

        <div v-if="table.total > table.pageSize" class="pagination-container">
          <el-pagination
            v-model:current-page="table.currentPage"
            v-model:page-size="table.pageSize"
            :page-sizes="table.pageSizes"
            layout="total, sizes, prev, pager, next, jumper"
            :total="result.total"
          />
        </div>
      </div>
    </el-card>

    <!-- 分析来源清单 -->
    <el-card v-if="analysesOptions.length > 0">
      <template #header>
        <div class="card-header">
          <span>{{ t('interproscan_analyses') }}</span>
        </div>
      </template>
      <el-table :data="analysesOptions" style="width: 100%">
        <el-table-column prop="analysis" label="Analysis（来源）" width="180" />
        <el-table-column prop="class" label="分类" width="180" />
        <el-table-column prop="sources" label="支持的来源" min-width="400">
          <template #default="{ row }">
            <el-tag
              v-for="s in row.sources"
              :key="s"
              size="small"
              class="mr-2"
            >{{ s }}</el-tag>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <!-- 回到顶部 -->
    <el-backtop :right="40" :bottom="40" />
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { useI18n } from 'vue-i18n'
import { Search } from '@element-plus/icons-vue'
import {
  getInterproscanProtein,
  getInterproscanMatches,
  getInterproscanAnalyses,
} from '@/api'
import { useEnhancedTable } from '@/composables/core/useEnhancedTable'
import type { ExportColumn } from '@/utils/exportTable'

const { t } = useI18n()

// 查询参数
const proteinId = ref('')
const analysisFilter = ref('')
const result = ref<Record<string, unknown> | null>(null)
const errorMessage = ref('')
const isLoading = ref(false)
const analysesOptions = ref<Record<string, unknown>[]>([])
const analysesCount = ref(0)

/**
 * 表格增强（筛选/排序/分页/导出）
 * 与 KeggAnnotationResultView 用法一致
 */
type InterproscanRow = Record<string, any>

/** 匹配列表（表格数据源，请求后赋值，useEnhancedTable 只初始化一次） */
const matchItems = ref<InterproscanRow[]>([])

let table = useEnhancedTable<InterproscanRow>(matchItems, {
  pageSize: 10,
  pageSizes: [10, 25, 50],
  searchFields: ['analysis', 'signature_accession', 'signature_description',
    'interpro_accession', 'interpro_description', 'start', 'stop', 'score'],
})

/** 导出列定义 */
const exportColumns: ExportColumn<InterproscanRow>[] = [
  { key: 'analysis', label: 'Analysis' },
  { key: 'signature_accession', label: 'Signature accession' },
  { key: 'signature_description', label: 'Signature description' },
  { key: 'start', label: 'Start' },
  { key: 'stop', label: 'Stop' },
  { key: 'score', label: 'Score' },
  { key: 'interpro_accession', label: 'InterPro accession' },
  { key: 'interpro_description', label: 'InterPro description' },
  { key: 'go_annotations', label: 'GO annotations' },
  { key: 'pathway_annotations', label: 'Pathways annotations' },
  { key: 'match_evalue', label: 'match_evalue' },
  { key: 'match_score', label: 'match_score' },
]

/** 加载分析来源清单（用于筛选下拉） */
const loadAnalyses = async () => {
  try {
    const res = await getInterproscanAnalyses()
    if (res && res.code === 0 && res.data) {
      analysesOptions.value = res.data.analyses ?? []
      analysesCount.value = (res.data.analyses ?? []).length
    } else {
      analysesOptions.value = []
      analysesCount.value = 0
    }
  } catch {
    analysesOptions.value = []
    analysesCount.value = 0
  }
}

/** 查询 InterProScan 匹配 */
const handleQuery = async () => {
  errorMessage.value = ''
  if (!proteinId.value.trim()) {
    errorMessage.value = t('protein_id_required')
    return
  }
  const input = proteinId.value.trim()
  const params: Record<string, string> = input.includes('.')
    ? { protein_id: input }
    : { gene_id: input }
  if (analysisFilter.value) {
    params.analysis = analysisFilter.value
  }
  isLoading.value = true
  try {
    result.value = await getInterproscanMatches({
      ...params,
      limit: table.pageSize,
      offset: (table.currentPage - 1) * table.pageSize,
    })
    // 表格数据对齐为当前筛选后的全量（筛选+排序）数据
    const items = result.value?.items as InterproscanRow[] | undefined
    matchItems.value = Array.isArray(items) ? items : []
    table = useEnhancedTable<InterproscanRow>(matchItems, {
      pageSize: table.pageSize,
      pageSizes: table.pageSizes,
      searchFields: ['analysis', 'signature_accession', 'signature_description',
        'interpro_accession', 'interpro_description', 'start', 'stop', 'score'],
    })
  } catch (e) {
    errorMessage.value = t('interproscan_query_failed') + '：' + (e as Error)?.message || '查询失败'
    result.value = null
  } finally {
    isLoading.value = false
  }
}

onMounted(async () => {
  await loadAnalyses()
})
</script>

<style scoped>
.card-header {
  font-size: 16px;
  font-weight: 500;
  display: flex;
  align-items: center;
  gap: 12px;
}

.mr-2 {
  margin-right: 6px;
}
</style>
