<template>
  <div class="container-fluid conversion-view">
    <div class="row">
      <!-- 左侧栏：转换方向 + 输入 + 参数 -->
      <div class="col-md-3">
        <div class="sidebar">
          <h3>{{ t('conversion_title') }}</h3>
          <p class="conversion-desc">{{ t('conversion_desc') }}</p>

          <!-- 转换方向：来源与目标分开选择，方便逐侧查找/筛选 -->
          <div class="mt-3" v-loading="pairsLoading">
            <h4 class="sidebar-title">{{ t('conversion_direction') }}</h4>
            <div class="d-flex gap-2 mt-2">
              <el-select
                v-model="selectedSource"
                class="flex-1"
                :placeholder="t('conversion_source_placeholder')"
                filterable
                @change="onSourceChange"
              >
                <el-option
                  v-for="s in sources"
                  :key="s"
                  :label="s"
                  :value="s"
                />
              </el-select>
              <el-select
                v-model="selectedTarget"
                class="flex-1"
                :placeholder="t('conversion_target_placeholder')"
                filterable
                :disabled="!targets.length"
              >
                <el-option
                  v-for="tgt in targets"
                  :key="tgt"
                  :label="tgt"
                  :value="tgt"
                />
              </el-select>
            </div>
            <el-alert
              v-if="pairsError"
              :title="t('conversion_load_pairs_failed')"
              type="warning"
              :closable="false"
              class="mt-2"
              show-icon
            />
            <el-alert
              v-else-if="pairs.length === 0 && !pairsLoading"
              :title="t('conversion_no_directions')"
              type="info"
              :closable="false"
              class="mt-2"
              show-icon
            />
          </div>

          <!-- 输入：坐标 / 基因ID 两个 Tab -->
          <el-tabs v-model="activeMode" class="mt-3">
            <el-tab-pane :label="t('conversion_tab_coord')" name="coord">
              <el-input
                v-model="regionInput"
                type="textarea"
                :rows="6"
                :placeholder="t('conversion_coord_placeholder')"
              />
              <div class="input-hint">{{ t('conversion_coord_hint') }}</div>
              <el-button size="small" class="mt-2" @click="loadRegionExample">
                {{ t('conversion_example') }}
              </el-button>
              <el-alert
                v-if="regionError"
                :title="regionError"
                type="error"
                :closable="true"
                class="mt-2"
                show-icon
                @close="regionError = ''"
              />
            </el-tab-pane>
            <el-tab-pane :label="t('conversion_tab_gene')" name="gene">
              <el-input
                v-model="geneInput"
                type="textarea"
                :rows="6"
                :placeholder="t('conversion_gene_placeholder')"
              />
              <div class="input-hint">{{ t('conversion_coord_hint') }}</div>
              <el-button size="small" class="mt-2" @click="loadGeneExample">
                {{ t('conversion_example') }}
              </el-button>
              <el-alert
                v-if="geneError"
                :title="geneError"
                type="error"
                :closable="true"
                class="mt-2"
                show-icon
                @close="geneError = ''"
              />
            </el-tab-pane>
          </el-tabs>

          <!-- 高级参数 -->
          <el-collapse class="mt-3">
            <el-collapse-item :title="t('conversion_advanced')" name="advanced">
              <div class="param-row">
                <span class="param-label">{{ t('conversion_tool') }}</span>
                <el-select v-model="tool" size="small" class="w-100">
                  <el-option label="CrossMap" value="crossmap" :disabled="!tools.crossmap" />
                  <el-option label="liftOver" value="liftover" :disabled="!tools.liftover" />
                </el-select>
                <div class="input-hint">{{ t('conversion_tool_hint') }}</div>
              </div>
              <div class="param-row">
                <span class="param-label">{{ t('conversion_min_match') }}</span>
                <el-input-number v-model="minMatch" :min="0" :max="1" :step="0.05" size="small" class="w-100" />
              </div>
              <div class="param-row">
                <span class="param-label">{{ t('conversion_min_map_ratio') }}</span>
                <el-input-number v-model="minMapRatio" :min="0" :max="1" :step="0.05" size="small" class="w-100" />
              </div>
            </el-collapse-item>
          </el-collapse>

          <el-button
            type="primary"
            class="w-100 mt-3"
            :loading="converting"
            @click="runConvert"
          >
            {{ converting ? t('conversion_converting') : t('conversion_convert') }}
          </el-button>
        </div>
      </div>

      <!-- 右侧主内容：转换结果 -->
      <div class="col-md-9">
        <div class="main-content">
          <div class="d-flex justify-content-between align-items-center mb-3 flex-wrap gap-2">
            <h2 class="mb-0">{{ t('conversion_results') }}</h2>
            <div v-if="summaryText" class="result-summary">
              <el-tag type="success" size="small">{{ summaryText }}</el-tag>
              <el-tag v-if="activePayload?.tool" type="info" size="small" class="ms-2">
                {{ activePayload.tool === 'liftover' ? t('conversion_tool_liftover') : t('conversion_tool_crossmap') }}
              </el-tag>
              <el-button
                v-if="rows.length > 0"
                type="success"
                size="small"
                class="ms-2"
                @click="exportCsv"
              >
                {{ t('conversion_export_csv') }}
              </el-button>
            </div>
          </div>

          <el-empty
            v-if="rows.length === 0 && !converting"
            :description="t('conversion_empty_hint')"
          />

          <el-table
            v-else
            :data="rows"
            v-loading="converting"
            style="width: 100%"
            stripe
            border
          >
            <el-table-column :label="t('conversion_input')" min-width="150">
              <template #default="scope">
                <span v-if="activeMode === 'coord'">
                  {{ scope.row.query?.chr }}:{{ scope.row.query?.start }}-{{ scope.row.query?.end }}
                  <span v-if="scope.row.query?.strand">({{ scope.row.query.strand }})</span>
                </span>
                <span v-else>{{ scope.row.gene_id }}</span>
              </template>
            </el-table-column>
            <el-table-column :label="t('conversion_status')" width="140" align="center">
              <template #default="scope">
                <el-tag :type="statusTagType(scope.row.status)" size="small">
                  {{ statusLabel(scope.row.status) }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column :label="t('conversion_target_intervals')" min-width="200">
              <template #default="scope">
                <div v-for="(iv, i) in scope.row.target_intervals || []" :key="i">
                  {{ iv.chr }}:{{ iv.start }}-{{ iv.end }}
                </div>
                <span v-if="!(scope.row.target_intervals || []).length">-</span>
              </template>
            </el-table-column>
            <el-table-column :label="t('conversion_target_genes')" min-width="180">
              <template #default="scope">
                <template v-if="activeMode === 'gene'">
                  <div v-for="gene in scope.row.target_genes || []" :key="gene.gene_id">
                    {{ gene.gene_id }}
                  </div>
                  <span v-if="!(scope.row.target_genes || []).length">-</span>
                </template>
                <span v-else>-</span>
              </template>
            </el-table-column>
            <el-table-column
              v-if="activeMode === 'coord'"
              :label="t('conversion_map_ratio')"
              width="110"
              align="center"
            >
              <template #default="scope">
                {{ scope.row.map_ratio != null ? scope.row.map_ratio : '-' }}
              </template>
            </el-table-column>
          </el-table>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { apiGet, apiPost } from '@/utils/api'

const { t } = useI18n()

// ==================== 后端契约（docs/backend/api/endpoints.md#conversion） ====================
// - GET  /api/v1/conversion/pairs/        -> {pairs: [{source,target,chain}], tools: {...}, default_tool}
// - POST /api/v1/conversion/coordinate/   -> 批量 {results: [{query, status, target_intervals, map_ratio}...]}
// - POST /api/v1/conversion/gene-ids/     -> {results: [{gene_id, status, source, target_genes, target_intervals}...]}
// 信封 {code,message,data} 已由 http.js 拦截器解包，apiGet/apiPost 直接返回业务数据。

interface ConversionPair {
  source: string
  target: string
  chain: string
}

interface PairsPayload {
  pairs: ConversionPair[]
  count?: number
  tools?: { crossmap?: boolean; liftover?: boolean }
  default_tool?: string
}

interface TargetInterval {
  chr: string
  start: number
  end: number
}

interface TargetGene {
  gene_id: string
  [key: string]: unknown
}

interface GeneResult {
  gene_id: string
  status: string
  source?: { chr: string; start: number; end: number; strand: string } | null
  target_genes?: TargetGene[]
  target_intervals?: TargetInterval[]
}

interface RegionResult {
  query: { genome: string; chr: string; start: number; end: number; strand?: string }
  status: string
  map_ratio?: number | null
  target_intervals?: TargetInterval[]
}

const pairsLoading = ref(false)
const pairsError = ref(false)
const pairs = ref<ConversionPair[]>([])
const tools = ref<{ crossmap?: boolean; liftover?: boolean }>({})
const sources = ref<string[]>([])
const targets = ref<string[]>([])
const selectedSource = ref('')
const selectedTarget = ref('')

const activeMode = ref<'coord' | 'gene'>('coord')
const regionInput = ref('')
const geneInput = ref('')
const converting = ref(false)
const regionError = ref('')
const geneError = ref('')

const tool = ref('liftover')
const minMatch = ref(0.5)
const minMapRatio = ref(0.5)

const genePayload = ref<{ results: GeneResult[]; count?: number; mapped?: number; tool?: string } | null>(null)
const regionPayload = ref<{ results: RegionResult[]; count?: number; tool?: string } | null>(null)

const activePayload = computed(() =>
  activeMode.value === 'coord' ? regionPayload.value : genePayload.value
)

const rows = computed<any[]>(() => activePayload.value?.results || [])

const summaryText = computed(() => {
  const payload = activePayload.value
  if (!payload || !rows.value.length) return ''
  const mapped = rows.value.filter(r => r.status === 'mapped' || r.status === 'partial' || r.status === 'split').length
  return t('conversion_mapped_summary', { mapped, count: payload.count ?? rows.value.length })
})

const onSourceChange = () => {
  if (!selectedSource.value) {
    targets.value = []
    selectedTarget.value = ''
    return
  }
  const sourceTargets = pairs.value
    .filter(p => p.source === selectedSource.value)
    .map(p => p.target)
  targets.value = Array.from(new Set(sourceTargets))
  if (!targets.value.includes(selectedTarget.value)) {
    selectedTarget.value = targets.value[0] || ''
  }
}

const statusLabel = (status: string) => {
  const map: Record<string, string> = {
    mapped: 'conversion_status_mapped',
    partial: 'conversion_status_partial',
    split: 'conversion_status_split',
    unmapped: 'conversion_status_unmapped',
    not_found: 'conversion_status_not_found',
    no_target_gene: 'conversion_status_no_target_gene',
    error: 'conversion_status_error',
  }
  return t(map[status] || 'conversion_status_error')
}

const statusTagType = (status: string) => {
  if (status === 'mapped') return 'success'
  if (status === 'partial' || status === 'split') return 'warning'
  return 'danger'
}

// "chr:start-end" -> {chr, start, end}；非法行给出中文/英文提示
const parseRegions = (text: string): Array<{ chr: string; start: number; end: number }> => {
  const out: Array<{ chr: string; start: number; end: number }> = []
  for (const rawLine of text.split(/\r?\n/)) {
    const line = rawLine.trim()
    if (!line) continue
    const match = line.match(/^(.+?):(\d+)-(\d+)$/)
    if (!match) {
      throw new Error(t('conversion_invalid_region'))
    }
    const start = Number(match[2])
    const end = Number(match[3])
    if (!Number.isFinite(start) || !Number.isFinite(end) || start < 1 || end < start) {
      throw new Error(t('conversion_invalid_region_range'))
    }
    out.push({ chr: match[1]!.trim(), start, end })
  }
  if (out.length === 0) throw new Error(t('conversion_need_region_input'))
  return out
}

const splitGeneIds = (text: string): string[] => {
  const ids = text
    .split(/[\s,;]+/)
    .map(id => id.trim())
    .filter(Boolean)
  if (ids.length === 0) throw new Error(t('conversion_need_gene_input'))
  return ids
}

const loadPairs = async () => {
  pairsLoading.value = true
  pairsError.value = false
  try {
    const data = await apiGet<PairsPayload>('/CottonOGD_api/api/v1/conversion/pairs/')
    pairs.value = data?.pairs || []
    tools.value = data?.tools || {}
    // 默认使用 liftover（后端 default_tool 为 crossmap，此处不采用）
    if (!tools.value.liftover && tools.value.crossmap) {
      tool.value = 'crossmap'
    }
    if (pairs.value.length > 0) {
      sources.value = Array.from(new Set(pairs.value.map(p => p.source)))
      selectedSource.value = sources.value[0] || ''
      // 初始化时手动触发一次，填充目标基因组下拉
      onSourceChange()
    }
  } catch (e) {
    console.error('加载转换方向失败:', e)
    pairsError.value = true
  } finally {
    pairsLoading.value = false
  }
}

const runConvert = async () => {
  if (!selectedSource.value || !selectedTarget.value) return
  regionError.value = ''
  geneError.value = ''

  let body: Record<string, unknown>
  try {
    if (activeMode.value === 'coord') {
      body = {
        source_genome: selectedSource.value,
        target_genome: selectedTarget.value,
        regions: parseRegions(regionInput.value),
        tool: tool.value,
        min_match: minMatch.value,
        min_map_ratio: minMapRatio.value,
      }
    } else {
      body = {
        source_genome: selectedSource.value,
        target_genome: selectedTarget.value,
        gene_ids: splitGeneIds(geneInput.value).join(','),
        tool: tool.value,
        min_match: minMatch.value,
        min_map_ratio: minMapRatio.value,
      }
    }
  } catch (e: any) {
    if (activeMode.value === 'coord') regionError.value = e?.message || String(e)
    else geneError.value = e?.message || String(e)
    return
  }

  converting.value = true
  try {
    const url = activeMode.value === 'coord'
      ? '/CottonOGD_api/api/v1/conversion/coordinate/'
      : '/CottonOGD_api/api/v1/conversion/gene-ids/'
    const data = await apiPost<any>(url, body)
    if (activeMode.value === 'coord') regionPayload.value = data
    else genePayload.value = data
  } catch (e: any) {
    const message = e?.response?.data?.message || e?.message || String(e)
    if (activeMode.value === 'coord') regionError.value = message
    else geneError.value = message
    console.error('转换失败:', e)
  } finally {
    converting.value = false
  }
}

/**
 * 示例数据：从后端取源基因组真实存在的基因及其坐标，
 * 避免不同基因组染色体/基因命名风格不同（如 Chr01 vs Ghir_A01）导致示例无效。
 * 链路：Meilisearch 空查询（按基因组过滤）取若干基因 ID -> genes/lookup/ 拿 gene 区间。
 */
const exampleLoading = ref(false)
const exampleCache = ref<{ geneIds: string; regions: string } | null>(null)

const loadExampleGenes = async () => {
  if (!selectedSource.value || exampleLoading.value) return
  exampleLoading.value = true
  try {
    const res = await apiPost<any>('/CottonOGD_api/api/v1/search/indexes/genemaster/search/', {
      q: '',
      limit: 4,
      filter: `genome_id = "${selectedSource.value}"`,
    })
    const geneIds: string[] = (res?.hits || res?.items || []).map((h: any) => h.geneid).filter(Boolean)
    if (!geneIds.length) return

    const lookup = await apiPost<any>('/CottonOGD_api/api/v1/genes/lookup/', {
      gene_id: geneIds.join('\n'),
      genome_id: selectedSource.value,
      mode: 'summary',
      request_id: `conversion_example_${Date.now()}`,
    })
    let geneInfo = lookup?.gene_info_result || []
    if (typeof geneInfo === 'string') {
      try { geneInfo = JSON.parse(geneInfo) } catch { geneInfo = [] }
    }
    const geneRows = geneInfo.filter((r: any) => r.type === 'gene' && r.seqid && r.start && r.end)

    const idList = geneRows.length
      ? geneRows.map((r: any) => r.geneid || r.ID)
      : geneIds
    const regionList = geneRows.slice(0, 2).map((r: any) => `${r.seqid}:${r.start}-${r.end}`)

    exampleCache.value = {
      geneIds: idList.slice(0, 2).join('\n'),
      regions: regionList.length ? regionList.join('\n') : '',
    }
  } catch (e) {
    console.error('加载示例基因失败:', e)
  } finally {
    exampleLoading.value = false
  }
}

const loadRegionExample = () => {
  if (exampleCache.value?.regions) {
    regionInput.value = exampleCache.value.regions
  } else {
    loadExampleGenes().then(() => {
      if (exampleCache.value?.regions) regionInput.value = exampleCache.value.regions
    })
  }
}

const loadGeneExample = () => {
  if (exampleCache.value?.geneIds) {
    geneInput.value = exampleCache.value.geneIds
  } else {
    loadExampleGenes().then(() => {
      if (exampleCache.value?.geneIds) geneInput.value = exampleCache.value.geneIds
    })
  }
}

const exportCsv = () => {
  const header = activeMode.value === 'coord'
    ? ['input', 'status', 'target_intervals', 'map_ratio']
    : ['input', 'status', 'target_intervals', 'target_genes']
  const lines = [header.join(',')]
  for (const row of rows.value) {
    const input = activeMode.value === 'coord'
      ? `${row.query?.chr}:${row.query?.start}-${row.query?.end}`
      : row.gene_id
    const intervals = (row.target_intervals || [])
      .map((iv: TargetInterval) => `${iv.chr}:${iv.start}-${iv.end}`)
      .join('; ')
    const genes = (row.target_genes || []).map((g: TargetGene) => g.gene_id).join('; ')
    const cols = activeMode.value === 'coord'
      ? [input, row.status, intervals, row.map_ratio ?? '']
      : [input, row.status, intervals, genes]
    lines.push(cols.map(col => `"${String(col).replace(/"/g, '""')}"`).join(','))
  }
  const blob = new Blob([new Uint8Array([0xEF, 0xBB, 0xBF]), lines.join('\n')], {
    type: 'text/csv;charset=utf-8;'
  })
  const link = document.createElement('a')
  link.href = URL.createObjectURL(blob)
  link.download = 'conversion_results.csv'
  link.click()
  URL.revokeObjectURL(link.href)
}

onMounted(loadPairs)
</script>

<style scoped>
.conversion-view {
  padding: 16px 0;
}

.sidebar {
  padding: 16px;
  background: #fff;
  border: 1px solid #e9ecef;
  border-radius: 12px;
}

.sidebar h3 {
  margin: 0 0 8px;
  font-size: 18px;
  color: #2c5282;
}

.conversion-desc {
  margin: 0;
  font-size: 13px;
  color: #6c757d;
  line-height: 1.5;
}

.sidebar-title {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  color: #343a40;
}

.input-hint {
  margin-top: 6px;
  font-size: 12px;
  color: #adb5bd;
  line-height: 1.4;
}

.param-row {
  margin-bottom: 12px;
}

.param-label {
  display: block;
  margin-bottom: 4px;
  font-size: 13px;
  color: #6c757d;
}

.main-content {
  padding: 16px;
  background: #fff;
  border: 1px solid #e9ecef;
  border-radius: 12px;
  min-height: 420px;
}

.main-content h2 {
  font-size: 18px;
  color: #2c5282;
}

.result-summary {
  display: flex;
  align-items: center;
}
</style>
