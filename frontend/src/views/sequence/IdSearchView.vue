<template>
  <div class="container mt-4">
    <h1>{{ t('search_by_id') }}</h1>
    <!-- 检索方式切换：基因 ID / 基因组区域 -->
    <div class="search-mode-toggle mt-4">
      <el-radio-group v-model="searchMode" class="search-mode-group">
        <el-radio-button value="gene">{{ t('id_search') }}</el-radio-button>
        <el-radio-button value="region">{{ t('id_search_mode_region') }}</el-radio-button>
      </el-radio-group>
    </div>

    <!-- 基因检索模式 -->
    <el-card v-if="searchMode === 'gene'" class="mt-4">
      <el-form @submit.prevent="handleSubmit" label-width="120px">
        <el-form-item :label="t('input_gene_ids')">
          <el-input
            type="textarea"
            :rows="6"
            :placeholder="t('please_enter_gene_ids_one_per_line')"
            v-model="geneSearchStore.searchInput"
            ref="gene_ids"
          />
          <div class="mt-2">
            <el-button type="info" @click="loadExample">{{ t('load_example') }}</el-button>
            <el-button type="default" @click="reset" class="ml-2 reset-action-btn">{{ t('reset') }}</el-button>
          </div>
          <div class="text-muted mt-1">{{ t('one_gene_id_per_line') }}</div>
        </el-form-item>

        <el-form-item :label="t('select_genome')">
          <el-tree-select
            v-model="geneSearchStore.selectedGenome"
            :data="genomeOptions"
            :props="{
              value: 'value',
              label: 'label',
              children: 'children'
            }"
            :placeholder="t('select_genome')"
            style="width: 100%"
            :loading="genomeLoading"
            multiple
          />
        </el-form-item>

        <el-form-item :label="t('select_file')">
          <el-upload
            class="upload-demo"
            action="#"
            :auto-upload="false"
            :on-change="handleFileSelect"
            :show-file-list="false"
            accept=".txt,.csv,.xls,.xlsx"
          >
            <template #default>
              <el-button type="primary">
                <el-icon><Upload /></el-icon>
                <span>{{ t('select_file') }}</span>
              </el-button>
              <span class="ml-2">{{ fileName || t('no_file_selected') }}</span>
            </template>
          </el-upload>
          <div class="text-muted mt-1">{{ t('support_txt_or_csv_file') }}</div>
        </el-form-item>

        <el-form-item>
          <el-button type="primary" native-type="submit" :loading="geneSearchStore.isLoading">{{ t('search') }}</el-button>
        </el-form-item>
      </el-form>

      <el-alert
        v-if="geneSearchStore.error"
        :title="geneSearchStore.error"
        type="error"
        show-icon
        class="mt-3"
        @close="geneSearchStore.clearError()"
      />
    </el-card>

    <!-- 基因组区域检索模式 -->
    <el-card v-else class="mt-4">
      <el-form @submit.prevent="handleSubmit" label-width="180px">
        <el-form-item :label="t('select_genome')">
          <el-tree-select
            v-model="selectedGenome"
            :data="genomeOptions"
            :props="{ value: 'value', label: 'label', children: 'children' }"
            :placeholder="t('select_genome')"
            style="width: 100%"
            :loading="genomeLoading"
          />
        </el-form-item>

        <el-form-item :label="t('genomic_region')">
          <el-input
            v-model="region"
            :placeholder="t('region_placeholder')"
          />
          <div class="text-muted mt-1">{{ t('region_format_hint') }}</div>
        </el-form-item>

        <el-form-item>
          <el-button type="info" size="small" @click="fillExample">
            {{ t('load_example') }}
          </el-button>
        </el-form-item>

        <el-form-item>
          <el-button type="primary" native-type="submit" :loading="store.regionSearchLoading">
            <el-icon><Search /></el-icon>
            {{ t('search') }}
          </el-button>
        </el-form-item>

        <el-alert
          v-if="store.regionSearchError"
          :title="store.regionSearchError"
          type="error"
          show-icon
          class="mt-3"
          @close="store.clearRegionSearch()"
        />
      </el-form>

      <el-card v-if="store.regionSearchResult" class="mt-4">
        <template #header>
          <div class="card-header d-flex justify-content-between align-items-center">
            <span>{{ t('region_search_results') }}</span>
            <el-tag type="info">
              {{ t('genome') }}: {{ store.regionSearchResult.genome }} |
              {{ t('region') }}: {{ store.regionSearchResult.region }} |
              {{ t('found') }} {{ store.regionSearchResult.count }} {{ t('genes') }}
            </el-tag>
          </div>
        </template>

        <el-table
          :data="regionTable.pagedData"
          style="width: 100%"
          @sort-change="regionTable.handleSortChange"
        >
          <el-table-column prop="geneid_id" :label="t('gene_id')" width="200" sortable="custom">
            <template #default="scope">
              <a href="javascript:void(0)" @click="navigateToGeneDetail(scope.row)">
                {{ scope.row.geneid_id }}
              </a>
            </template>
          </el-table-column>
          <el-table-column prop="seqid" :label="t('chromosome')" width="150" sortable="custom" />
          <el-table-column prop="start" :label="t('start_position')" width="150" sortable="custom" />
          <el-table-column prop="end" :label="t('end_position')" width="150" sortable="custom" />
          <el-table-column prop="strand" :label="t('strand')" width="100" sortable="custom" />
          <el-table-column prop="type" :label="t('type')" width="100" sortable="custom" />
        </el-table>

        <TableToolbar
          v-model="regionTable.keyword"
          :total="regionTable.total"
          :columns="regionExportColumns"
          :rows="regionTable.sortedRows"
          filename="region_search_results.csv"
          class="mt-3"
        />

        <div v-if="regionTable.total > regionTable.pageSize" class="pagination-container">
          <el-pagination
            v-model:current-page="regionTable.currentPage"
            v-model:page-size="regionTable.pageSize"
            :page-sizes="regionTable.pageSizes"
            layout="total, sizes, prev, pager, next, jumper"
            :total="regionTable.total"
          />
        </div>
      </el-card>
    </el-card>

    <!-- 回到顶部 -->
    <el-backtop :right="40" :bottom="40" />
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted, inject } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRouter, useRoute } from 'vue-router'
import { Search } from '@element-plus/icons-vue'
import { useGenomeSelector } from '@/composables/features/useGenomeBrowser'
import { useGeneSearchStore } from '@/stores/modules/geneSearch'
import { useEnrichmentStore } from '@/stores/modules/enrichment'
import { useNavigationStore } from '@/stores/modules/navigation'
import httpInstance from '@/utils/http.js'
import { useEnhancedTable } from '@/composables/core/useEnhancedTable'
import type { ExportColumn } from '@/utils/exportTable'
import TableToolbar from '@/components/data-display/TableToolbar.vue'

const { t } = useI18n()
const router = useRouter()
const route = useRoute()

const showLoading = inject('showLoading') as (() => void) | undefined
const hideLoading = inject('hideLoading') as (() => void) | undefined

const { genomeOptions, genomeLoading, ensureGenomesLoaded, pickDefaultGenome, allGenomes } = useGenomeSelector()
const geneSearchStore = useGeneSearchStore()
const store = useEnrichmentStore()
const navigationStore = useNavigationStore()

const searchMode = ref<'gene' | 'region'>('gene')

const fileName = ref('')

// 区域检索表格（复用 enhance table：筛选/排序/分页/导出）
type RegionRow = Record<string, any>
const regionTable = useEnhancedTable<RegionRow>(
  () => (store.regionSearchResult?.genes ?? []) as RegionRow[],
  {
    pageSize: 10,
    pageSizes: [10, 20, 50, 100],
    searchFields: ['geneid_id', 'seqid', 'type', 'strand'],
  },
)

const regionExportColumns: ExportColumn<RegionRow>[] = [
  { key: 'geneid_id', label: 'Gene ID' },
  { key: 'seqid', label: 'Chromosome' },
  { key: 'start', label: 'Start' },
  { key: 'end', label: 'End' },
  { key: 'strand', label: 'Strand' },
  { key: 'type', label: 'Type' },
]

onMounted(async () => {
  await ensureGenomesLoaded()
  const queryGenome = typeof route.query.genome === 'string' ? route.query.genome : ''
  const defaultGenome = queryGenome && allGenomes.value.includes(queryGenome)
    ? queryGenome
    : pickDefaultGenome()
  if (defaultGenome) {
    selectedGenome.value = defaultGenome
  }
})

const loadExample = () => {
  geneSearchStore.searchInput = `Ghir_A01G000040.1
Ghir_A01G000060
Ghir_A01G000290.1
Ghir_A01G000120.2`
  geneSearchStore.clearError()
}

const fillExample = () => {
  selectedGenome.value = 'G.hirsutumAD1_TM-1_HAU_v1.1'
  region.value = 'Ghir_A01:20260371-20686979'
}

const reset = () => {
  geneSearchStore.clearState()
  fileName.value = ''
}

const handleFileSelect = (file: { raw?: File }) => {
  const selectedFile = file.raw
  if (selectedFile) {
    const reader = new FileReader()
    reader.onload = (e) => {
      try {
        const result = (e.target as FileReader | null)?.result
        if (typeof result !== 'string') throw new Error('unexpected file content')
        geneSearchStore.searchInput = result.trim()
        fileName.value = selectedFile.name
      } catch (error) {
        geneSearchStore.setError(`${t('file_read_failed')}: ${(error as Error).message}`)
      }
    }
    reader.onerror = () => {
      geneSearchStore.setError('File read error')
    }
    reader.readAsText(selectedFile)
  } else {
    fileName.value = ''
  }
}

const selectedGenome = ref('')
const region = ref('')

const handleSubmit = async () => {
  if (searchMode.value === 'gene') {
    showLoading?.()
    try {
      await geneSearchStore.performSearch(geneSearchStore.searchInput, geneSearchStore.selectedGenome)
    } catch (error) {
      console.error('Search submission failed in component:', error)
    } finally {
      hideLoading?.()
    }
    return
  }

  // 区域检索模式：与基因 ID 检索一致，检索成功后跳转 summary 页面
  if (!selectedGenome.value) {
    store.regionSearchError = t('please_select_genome')
    return
  }
  if (!region.value.trim()) {
    store.regionSearchError = t('please_enter_region')
    return
  }

  showLoading?.()
  try {
    await store.searchByRegion(selectedGenome.value, region.value)
    // 检索成功且有基因时，跳转 summary 页面展示基因列表
    if (store.regionSearchResult?.genes?.length) {
      await navigateToRegionSummary()
    }
  } finally {
    hideLoading?.()
  }
}

/**
 * 区域检索成功后构建 summary 页所需数据并跳转：
 * 1. 将区间内基因 ID 批量调 genes/lookup/（mode=summary）
 * 2. 组装与 ID 检索相同的 navigation 数据（search_map + geneid_result + gene_info_result）
 * 3. 跳转 idSearchSummary，复用其表格 + 序列展示逻辑
 */
const navigateToRegionSummary = async () => {
  const regionResult = store.regionSearchResult
  if (!regionResult?.genes?.length) return

  const genomeId = regionResult.genome || selectedGenome.value
  const requestId = `region_${Date.now()}`

  try {
    const params = {
      gene_id: regionResult.genes.map((g) => g.geneid_id).join('\n'),
      genome_id: genomeId,
      // v1 统一入口：mode=summary 才返回 geneid_result 等旧字段
      mode: 'summary',
      request_id: requestId
    }

    const response = await httpInstance.post('/CottonOGD_api/api/v1/genes/lookup/', params) as any

    if (response && response.geneid_result) {
      const searchResults = {
        geneid_result: typeof response.geneid_result === 'string' ? JSON.parse(response.geneid_result) : response.geneid_result,
        gene_info_result: typeof response.gene_info_result === 'string' ? JSON.parse(response.gene_info_result) : response.gene_info_result,
        search_map: typeof response.search_map === 'string' ? JSON.parse(response.search_map) : (response.search_map || {}),
        gene_go_result: response.gene_go_result || [],
        gene_kegg_result: response.gene_kegg_result || []
      }

      const dbIds = searchResults.search_map
        ? Object.values(searchResults.search_map).map((item: any) => item.db_id).filter(Boolean)
        : []

      navigationStore.setNavigationData('geneSearch', {
        results: searchResults,
        dbIds: dbIds,
        requestId: requestId
      })

      router.push({ name: 'idSearchSummary' })
    }
  } catch (e: any) {
    console.error('Navigation to region summary failed:', e)
    store.regionSearchError = e?.message || 'Navigation failed'
  }
}

const navigateToGeneDetail = async (gene: any) => {
  showLoading?.()
  try {
    const geneId = gene.geneid_id
    const genomeId = store.regionSearchResult?.genome || selectedGenome.value
    const requestId = 'region_search'

    const params = {
      gene_id: geneId,
      genome_id: genomeId,
      // v1 统一入口：mode=summary 才返回 geneid_result 等旧字段
      mode: 'summary',
      request_id: requestId
    }

    const response = await httpInstance.post('/CottonOGD_api/api/v1/genes/lookup/', params) as any

    if (response && response.geneid_result) {
      const searchResults = {
        geneid_result: typeof response.geneid_result === 'string' ? JSON.parse(response.geneid_result) : response.geneid_result,
        gene_info_result: typeof response.gene_info_result === 'string' ? JSON.parse(response.gene_info_result) : response.gene_info_result,
        search_map: typeof response.search_map === 'string' ? JSON.parse(response.search_map) : response.search_map,
        gene_go_result: response.gene_go_result || [],
        gene_kegg_result: response.gene_kegg_result || []
      }

      const dbIds = searchResults.search_map
        ? Object.values(searchResults.search_map).map((item: any) => item.db_id).filter(Boolean)
        : []

      navigationStore.setNavigationData('geneSearch', {
        results: searchResults,
        dbIds: dbIds,
        requestId: requestId
      })

      router.push({ name: 'idSearchSummary' })
    }
  } catch (e: any) {
    console.error('Navigation to gene detail failed:', e)
  } finally {
    hideLoading?.()
  }
}
</script>

<style scoped>
/* 铺满页面：不设固定最大宽度（全局 .container 已覆盖 100% 宽度） */

/* 检索方式切换 */
.search-mode-toggle {
  margin-bottom: 16px;
  display: flex;
  justify-content: space-between;
  align-items: center;
  background: #f8f9fa;
  border: 1px solid #e9ecef;
  border-radius: 10px;
  padding: 12px 16px;
}

.search-mode-group {
  display: inline-flex;
  gap: 8px;
}

.text-muted {
  color: #6c757d;
  font-size: 0.85rem;
  margin-top: 4px;
}

.card-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-weight: 500;
  font-size: 1rem;
}

.pagination-container {
  display: flex;
  justify-content: center;
  margin-top: 1rem;
}
</style>
