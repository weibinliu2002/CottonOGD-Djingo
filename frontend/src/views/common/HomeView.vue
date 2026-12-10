<script setup lang="ts">
import { useI18n } from 'vue-i18n'
const { t } = useI18n()
import { ref, computed, onMounted, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { Search, Loading } from '@element-plus/icons-vue'
import httpInstance from '@/utils/http.js'
import { useNavigationStore } from '@/stores/modules/navigation'
import {
  searchGenes,
  getSearchIndexes,
  MeiliSearchError,
  sanitizeHighlight,
  escapeHtml,
  MEILI_INDEX,
  MEILI_MAX_WINDOW,
  type SearchIndexInfo,
} from '@/utils/meiliSearchApi'
import { useGenomeStore } from '@/stores/modules/genome'
import { getOrthofinderStatistics } from '@/api/index'
import { apiGet } from '@/utils/api'
import ModuleCard from '@/components/home/ModuleCard.vue'
import NewsBox from '@/components/home/NewsBox.vue'

const genomeStore = useGenomeStore()
const router = useRouter()
const navigationStore = useNavigationStore()

// 英雄区浅色背景轮播（浅蓝 → 浅绿 → 浅黄 → 浅紫）：用 el-carousel 实现
// 与图片轮播一致的滑动切换效果，暂用颜色渐变占位，后续可换浅色图片
const heroBackgrounds = [
  'linear-gradient(135deg, #dbeafe 0%, #eff6ff 55%, #e0f2fe 100%)',
  'linear-gradient(135deg, #dcfce7 0%, #f0fdf4 55%, #d1fae5 100%)',
  'linear-gradient(135deg, #fef3c7 0%, #fffbeb 55%, #fde68a 100%)',
  'linear-gradient(135deg, #ede9fe 0%, #f5f3ff 55%, #e9d5ff 100%)',
]

// 统计条目（来自 Orthogenerator Statistics 总体统计）
const genomeCount = ref('...')
const geneCount = ref('...')
const orthogroupCount = ref('...')
const speciesCount = ref('...')
const familyCount = ref('...')
const familyGeneCount = ref('...')

onMounted(() => {
  genomeStore.fetchGenomes()
  loadDatabaseStats()
})

/** 首页模块入口（对应现有 genome / expression / synteny / enrichment / homology / TF 模块） */
function parseOverallKv(res: Record<string, any> | null | undefined): Record<string, string> {
  const raw = res?.raw ?? res?.data?.raw
  if (Array.isArray(raw)) {
    const kv: Record<string, string> = {}
    for (const row of raw) {
      if (Array.isArray(row) && row.length >= 2 && row[0] !== '' && row[0] != null) {
        kv[String(row[0])] = String(row[1])
      }
    }
    return kv
  }
  const fallback = (res?.overall_kv || res?.data || res) as Record<string, any> | undefined
  return fallback && typeof fallback === 'object' && !Array.isArray(fallback) ? fallback : {}
}

/** 数字千分位展示，非数字原样返回 */
function formatCount(v: string | undefined, fallback: string): string {
  if (v == null || v === '') return fallback
  const n = Number(v.replace(/,/g, ''))
  return Number.isFinite(n) ? n.toLocaleString() : v
}

/** 从 Orthogenerator Statistics（总体）或 meta/database-stats 加载关键统计值 */
let statsLoading = false
async function loadDatabaseStats() {
  if (statsLoading) return
  statsLoading = true
  try {
    // 并行拉取两接口：Orthogenerator overall + meta 统计条
    const [overallRes, metaRes] = await Promise.all([
      getOrthofinderStatistics({ type: 'overall' }),
      apiGet<{ genome_count?: string; family_count?: string; gene_count?: string; family_gene_count?: string }>(
        '/CottonOGD_api/api/v1/meta/database-stats/'
      )
    ])
    const overallKv = parseOverallKv(overallRes)
    speciesCount.value = formatCount(overallKv['Number of species'],
                                    String(genomeStore.speciesData.length || 0))
    genomeCount.value = formatCount(overallKv['Number of species'],
                                    String(genomeStore.speciesData.length || 0))
    geneCount.value = formatCount(overallKv['Number of genes'], '...')
    orthogroupCount.value = formatCount(overallKv['Number of orthogroups'], '...')
    // meta/database-stats 可能更可靠（避免 GeneMaster.count 17s+），优先使用
    // apiGet 返回已解包的业务 data
    const meta = metaRes?.data ?? metaRes
    if (meta?.gene_count !== undefined) geneCount.value = formatCount(String(meta.gene_count), geneCount.value)
    if (meta?.genome_count !== undefined) genomeCount.value = formatCount(String(meta.genome_count), genomeCount.value)
    if (meta?.family_count !== undefined) familyCount.value = formatCount(String(meta.family_count), '...')
    if (meta?.family_gene_count !== undefined) familyGeneCount.value = formatCount(String(meta.family_gene_count), '...')
  } catch (e) {
    console.warn('Failed to load database statistics:', e)
    // 退回到原有的回 fallback（仅 covered 字段不受影响）
    const local = String(genomeStore.speciesData.length || 0)
    genomeCount.value = local
    speciesCount.value = local
    geneCount.value = '...'
    orthogroupCount.value = '...'
    familyCount.value = '...'
    familyGeneCount.value = '...'
  } finally {
    statsLoading = false
  }
}

/** 首页模块入口（对应现有 genome / expression / synteny / enrichment / homology / TF 模块） */
const moduleEntries = [
  {
    titleKey: 'module_genome',
    descKey: 'module_genome_desc',
    icon: 'fas fa-dna',
    color: '#3a6ea5',
    links: [
      { labelKey: 'genome', to: '/genome/browse' },
      { labelKey: 'species', to: '/species' },
      { labelKey: 'jbrowse', to: '/genome/jbrowse' },
    ],
  },
  {
    titleKey: 'module_expression',
    descKey: 'module_expression_desc',
    icon: 'fas fa-chart-line',
    color: '#2f9e8f',
    links: [
      { labelKey: 'gene_expression', to: '/expression/gene' },
      { labelKey: 'efp', to: '/expression/efp' },
    ],
  },
  {
    titleKey: 'module_synteny',
    descKey: 'module_synteny_desc',
    icon: 'fas fa-project-diagram',
    color: '#6f5bb8',
    links: [{ labelKey: 'genome_synteny', to: '/genome/synteny' }],
  },
  {
    titleKey: 'module_enrichment',
    descKey: 'module_enrichment_desc',
    icon: 'fas fa-filter',
    color: '#d9822b',
    links: [
      { labelKey: 'go_enrichment', to: '/enrichment/go' },
      { labelKey: 'kegg_enrichment', to: '/enrichment/kegg' },
    ],
  },
  {
    titleKey: 'module_homology',
    descKey: 'module_homology_desc',
    icon: 'fas fa-sitemap',
    color: '#3a86a5',
    links: [{ labelKey: 'orthogroup', to: '/homology' }],
  },
  {
    titleKey: 'module_tf_tr',
    descKey: 'module_tf_tr_desc',
    icon: 'fas fa-user-tie',
    color: '#c0567a',
    links: [
      { labelKey: 'tf', to: '/browse/tf' },
      { labelKey: 'tr', to: '/browse/tr' },
      { labelKey: 'pk', to: '/browse/pk' },
    ],
  },
]

// 统一检索（经后端代理 Meilisearch）
const PAGE_SIZE = 20
const searchQuery = ref('')
// 可检索的信息类型（基因、转录因子家族等），来自后端索引清单
const searchIndexes = ref<SearchIndexInfo[]>([])
const selectedIndex = ref<string>(MEILI_INDEX)
const searchHits = ref<Record<string, any>[]>([])
const totalHits = ref(0)
const processingTimeMs = ref(0)
const isSearching = ref(false)
const searchError = ref('')
const currentPage = ref(1)

/** 检索库下拉选项：仅展示已建好可检索的索引 */
const indexOptions = computed(() =>
  searchIndexes.value
    .filter((i) => i.available)
    .map((i) => ({ label: i.label, value: i.uid })),
)

/** 当前选中索引的展示名 */
const currentIndexLabel = computed(
  () => searchIndexes.value.find((i) => i.uid === selectedIndex.value)?.label || selectedIndex.value,
)

/** 当前页起始 offset */
const currentOffset = computed(() => (currentPage.value - 1) * PAGE_SIZE)
/** offset + limit 不能超过 Meilisearch 的分页窗口上限（默认 1000） */
const reachWindowLimit = computed(() => currentOffset.value + PAGE_SIZE >= MEILI_MAX_WINDOW)
const hasPrevPage = computed(() => currentPage.value > 1)
const hasNextPage = computed(
  () => !reachWindowLimit.value && currentOffset.value + searchHits.value.length < totalHits.value,
)
const pageInfo = computed(() => {
  if (totalHits.value === 0) return ''
  const from = currentOffset.value + 1
  const to = currentOffset.value + searchHits.value.length
  return `${from}-${to} / ~${totalHits.value.toLocaleString()}`
})

/** 请求序号：仅采纳最后一次请求的结果，防止竞态覆盖 */
let searchSeq = 0
let debounceTimer: ReturnType<typeof setTimeout> | null = null
let abortController: AbortController | null = null

async function doSearch(): Promise<void> {
  const seq = ++searchSeq
  const q = searchQuery.value.trim()

  // 空关键词：清空结果面板
  if (!q) {
    searchHits.value = []
    totalHits.value = 0
    processingTimeMs.value = 0
    searchError.value = ''
    isSearching.value = false
    return
  }

  abortController?.abort()
  abortController = new AbortController()
  isSearching.value = true
  searchError.value = ''

  try {
    const data = await searchGenes({
      q,
      index: selectedIndex.value,
      offset: currentOffset.value,
      limit: PAGE_SIZE,
      withFacets: false,
      signal: abortController.signal,
    })
    if (seq !== searchSeq) return // 已有更新的请求，丢弃过期结果
    searchHits.value = data.hits
    totalHits.value = data.estimatedTotalHits
    processingTimeMs.value = data.processingTimeMs
  } catch (e: any) {
    // 主动取消（fetch: AbortError / axios: CanceledError）不算错误
    if (e?.name === 'AbortError' || e?.name === 'CanceledError' || e?.code === 'ERR_CANCELED') return
    if (seq !== searchSeq) return
    searchHits.value = []
    totalHits.value = 0
    searchError.value = e instanceof MeiliSearchError ? e.message : '搜索失败，请稍后重试'
  } finally {
    if (seq === searchSeq) isSearching.value = false
  }
}

// 输入 / 检索库变更：重置到第 1 页并防抖 300ms 后搜索
watch([searchQuery, selectedIndex], () => {
  currentPage.value = 1
  if (debounceTimer) clearTimeout(debounceTimer)
  debounceTimer = setTimeout(doSearch, 300)
})

function searchNow(): void {
  if (debounceTimer) clearTimeout(debounceTimer)
  currentPage.value = 1
  doSearch()
}

function goPrevPage(): void {
  if (hasPrevPage.value) {
    currentPage.value--
    doSearch()
  }
}

function goNextPage(): void {
  if (hasNextPage.value) {
    currentPage.value++
    doSearch()
  }
}

/** 渲染高亮字段：优先用 Meilisearch 返回的 _formatted（仅保留 <em> 标签），否则转义原文 */
function renderHitField(hit: Record<string, any>, field: string): string {
  const formatted = hit._formatted?.[field]
  return formatted ? sanitizeHighlight(formatted) : escapeHtml(hit[field] || '')
}

/** 提取命中中除主字段外可展示的附加字段（如 family 索引的 TF_name / class_name / TF_class） */
const HIT_CORE_FIELDS = new Set(['id', 'geneid', 'alias', 'genome_id', '_formatted'])
function extraHitFields(hit: Record<string, any>): string[] {
  return Object.keys(hit).filter(
    (k) => !HIT_CORE_FIELDS.has(k) && hit[k] !== null && hit[k] !== '' && typeof hit[k] !== 'object',
  )
}

/**
 * 点击结果 → 基因详情页。
 * 复用项目既有的 geneid_summary 流程（与 RegionSearchView 一致）：
 * 拉取基因摘要写入 navigation store，再跳转到 idSearchSummary 详情页。
 */
async function goToGeneDetail(hit: Record<string, any>): Promise<void> {
  if (!hit.geneid) return // 非基因类索引命中暂不支持跳转
  const requestId = `meili_home_${Date.now()}`
  try {
    const response = await httpInstance.post('/CottonOGD_api/geneid_summary/', {
      gene_id: hit.geneid,
      genome_id: hit.genome_id,
      request_id: requestId,
    }) as any

    if (response && response.geneid_result) {
      const searchResults = {
        geneid_result:
          typeof response.geneid_result === 'string'
            ? JSON.parse(response.geneid_result)
            : response.geneid_result,
        gene_info_result:
          typeof response.gene_info_result === 'string'
            ? JSON.parse(response.gene_info_result)
            : response.gene_info_result,
        search_map:
          typeof response.search_map === 'string'
            ? JSON.parse(response.search_map)
            : response.search_map,
        gene_go_result: response.gene_go_result || [],
        gene_kegg_result: response.gene_kegg_result || [],
      }
      const dbIds = searchResults.search_map
        ? Object.values(searchResults.search_map)
            .map((item: any) => item.db_id)
            .filter(Boolean)
        : []

      navigationStore.setNavigationData('geneSearch', {
        results: searchResults,
        dbIds: dbIds,
        requestId: requestId,
      })
      router.push({ name: 'idSearchSummary' })
    } else {
      ElMessage.error('未找到该基因的详细信息')
    }
  } catch (e) {
    console.error('Failed to open gene detail:', e)
    ElMessage.error('打开基因详情失败，请稍后重试')
  }
}

const fillExample = (example: string) => {
  searchQuery.value = example
  searchNow()
}
</script>

<template>
  <div class="home">
    <!-- 英雄区域 -->
    <section class="hero-section">
      <!-- 浅色背景轮播：与图片轮播同款滑动切换，暂用颜色渐变占位 -->
      <el-carousel
        class="hero-bg-carousel"
        :interval="3000"
        arrow="never"
        indicator-position="none"
        height="100%"
      >
        <el-carousel-item v-for="(bg, i) in heroBackgrounds" :key="i">
          <div class="hero-bg-slide" :style="{ background: bg }"></div>
        </el-carousel-item>
      </el-carousel>
      <div class="container">
        <div class="hero-content">
          <h1>{{ t('welcome_to_cottonogd') }}</h1>
          <p class="hero-subtitle">{{ t('a_comprehensive_cotton_orthogroups_database') }}</p>
          <p class="hero-description">{{ t('cottonogd_description') }}</p>
         
          
          <!-- 水平布局搜索框 -->
          <div class="search-box-container">
            <!-- 水平排列：物种过滤 + 输入框 + 搜索按钮 -->
            <div class="search-row">
              <el-select
                v-model="selectedIndex"
                class="database-select"
                size="large"
                placeholder="Search in"
              >
                <el-option
                  v-for="option in indexOptions"
                  :key="option.value"
                  :label="option.label"
                  :value="option.value"
                />
              </el-select>

              <el-input
                v-model="searchQuery"
                :placeholder="`Search in ${currentIndexLabel}...`"
                clearable
                size="large"
                class="search-input"
                :suffix-icon="isSearching ? Loading : Search"
                @keyup.enter="searchNow"
              />

              <el-button
                type="primary"
                size="large"
                :loading="isSearching"
                class="search-btn"
                @click="searchNow"
              >
                <el-icon v-if="!isSearching"><Search /></el-icon>
                {{ t('search') }}
              </el-button>
            </div>

            <!-- 即时搜索结果面板 -->
            <el-collapse-transition>
              <div v-if="searchQuery.trim()" class="search-results-panel">
                <!-- 加载中 -->
                <div v-if="isSearching && searchHits.length === 0" class="results-state">
                  <el-icon class="is-loading" :size="20"><Loading /></el-icon>
                  <span>Searching...</span>
                </div>

                <!-- 错误提示 -->
                <el-alert
                  v-else-if="searchError"
                  :title="searchError"
                  type="error"
                  show-icon
                  :closable="false"
                />

                <!-- 空状态 -->
                <div v-else-if="searchHits.length === 0" class="results-state empty">
                  <el-icon :size="20"><Search /></el-icon>
                  <span>
                    No results for "{{ searchQuery.trim() }}" in {{ currentIndexLabel }}. Try a
                    shorter keyword.
                  </span>
                </div>

                <!-- 结果列表 -->
                <template v-else>
                  <div class="results-meta">
                    <span>About {{ totalHits.toLocaleString() }} hits</span>
                    <el-tag size="small" type="info" effect="plain">{{ processingTimeMs }} ms</el-tag>
                  </div>

                  <!-- 深分页提示：Meilisearch 默认 offset+limit 上限 1000 -->
                  <el-alert
                    v-if="reachWindowLimit"
                    type="warning"
                    :closable="false"
                    class="window-limit-alert"
                    title="Too many hits: only the first 1000 results are browsable. Refine your keyword."
                  />

                  <ul class="results-list">
                    <li
                      v-for="hit in searchHits"
                      :key="hit.id"
                      class="result-item"
                      :class="{ 'is-clickable': !!hit.geneid }"
                      @click="goToGeneDetail(hit)"
                    >
                      <div class="result-main">
                        <!-- 主标识：优先 geneid（高亮），否则用 id -->
                        <span
                          v-if="hit.geneid"
                          class="result-geneid"
                          v-html="renderHitField(hit, 'geneid')"
                        ></span>
                        <span v-else class="result-geneid">{{ hit.id }}</span>
                        <!-- alias（高亮） -->
                        <span
                          v-if="hit.alias"
                          class="result-alias"
                          v-html="renderHitField(hit, 'alias')"
                        ></span>
                      </div>
                      <!-- 附加信息标签：genome_id 及该索引的其他字段（TF_name / class_name 等） -->
                      <div class="result-tags">
                        <el-tag
                          v-if="hit.genome_id"
                          size="small"
                          type="success"
                          effect="light"
                          class="result-genome"
                        >
                          {{ hit.genome_id }}
                        </el-tag>
                        <el-tag
                          v-for="field in extraHitFields(hit)"
                          :key="field"
                          size="small"
                          type="info"
                          effect="plain"
                        >
                          {{ field }}: {{ hit[field] }}
                        </el-tag>
                      </div>
                    </li>
                  </ul>

                  <div class="results-pagination">
                    <el-button
                      size="small"
                      :disabled="!hasPrevPage || isSearching"
                      @click="goPrevPage"
                    >
                      Prev
                    </el-button>
                    <span class="page-info">{{ pageInfo }}</span>
                    <el-button
                      size="small"
                      :disabled="!hasNextPage || isSearching"
                      @click="goNextPage"
                    >
                      Next
                    </el-button>
                  </div>
                </template>
              </div>
            </el-collapse-transition>
            
            <!-- 搜索提示 -->
            <div class="search-tips">
              <span class="tip-label">{{ t('example') }}:</span>
              <el-tag size="small" class="tip-tag" @click="fillExample('Ghir_A01G000100')">Ghir_A01G000100</el-tag>
              <el-tag size="small" class="tip-tag" @click="fillExample('Transcription Factor')">Transcription Factor</el-tag>
              <el-tag size="small" class="tip-tag" @click="fillExample('ABC transporter')">ABC transporter</el-tag>
            </div>
          </div>
        </div>
      </div>
    </section>
    <!-- 数据库统计条：紧凑展示，只占页面很小一部分（数据来自 Orthogenerator Statistics 总体统计） -->
    <section class="stats-strip-section">
      <div class="container">
        <div class="stats-strip">
          <div class="stats-strip__item">
            <i class="fas fa-dna"></i>
            <div class="stats-strip__text">
              <span class="stats-strip__value">{{ genomeCount }}</span>
              <span class="stats-strip__label">{{ t('home_genome_count') }}</span>
            </div>
          </div>
          <div class="stats-strip__item">
            <i class="fas fa-gene"></i>
            <div class="stats-strip__text">
              <span class="stats-strip__value">{{ geneCount }}</span>
              <span class="stats-strip__label">{{ t('home_annotated_gene_count') }}</span>
            </div>
          </div>
          <div class="stats-strip__item">
            <i class="fas fa-layer-group"></i>
            <div class="stats-strip__text">
              <span class="stats-strip__value">{{ orthogroupCount }}</span>
              <span class="stats-strip__label">{{ t('home_orthogroup_count') }}</span>
            </div>
          </div>
          <div class="stats-strip__item">
            <i class="fas fa-users"></i>
            <div class="stats-strip__text">
              <span class="stats-strip__value">{{ speciesCount }}</span>
              <span class="stats-strip__label">{{ t('home_species_count') }}</span>
            </div>
          </div>
          <div class="stats-strip__item">
            <i class="fas fa-folder-tree"></i>
            <div class="stats-strip__text">
              <span class="stats-strip__value">{{ familyCount }}</span>
              <span class="stats-strip__label">{{ t('home_family_count') }}</span>
            </div>
          </div>
          <div class="stats-strip__item">
            <i class="fas fa-dna"></i>
            <div class="stats-strip__text">
              <span class="stats-strip__value">{{ familyGeneCount }}</span>
              <span class="stats-strip__label">{{ t('home_family_gene_count') }}</span>
            </div>
          </div>
        </div>
      </div>
    </section>

    <!-- 数据模块入口（复用 ModuleCard，对应现有 genome / expression / synteny / enrichment 等模块） -->
    <section class="modules-section">
      <div class="container">
        <h2 class="section-title">{{ t('module_entries') }}</h2>
        <el-row :gutter="24">
          <!-- 左侧：数据模块入口 -->
          <el-col :xs="24" :md="18">
            <el-row :gutter="24">
              <el-col
                v-for="entry in moduleEntries"
                :key="entry.titleKey"
                :xs="24"
                :sm="12"
                :md="8"
                class="module-col"
              >
                <ModuleCard
                  :title-key="entry.titleKey"
                  :desc-key="entry.descKey"
                  :icon="entry.icon"
                  :color="entry.color"
                  :links="entry.links"
                />
              </el-col>
            </el-row>
          </el-col>

          <!-- 右侧：新闻公告（窄栏，占很小空间） -->
          <el-col :xs="24" :md="6" class="news-col">
            <NewsBox />
          </el-col>
        </el-row>
      </div>
    </section>

    <!-- 快速访问区域 -->
    <!--<section class="quick-access-section">
      <div class="container">
        <h2 class="section-title">{{ t('quick_access') }}</h2>
        <el-row :gutter="24">
          <el-col :span="6">
            <router-link to="/jbrowse" class="quick-link">
              <el-card shadow="hover" class="quick-link-card">
                <div class="quick-link-icon">
                  <i class="fas fa-chromosome"></i>
                </div>
                <h4 class="quick-link-title">{{ t('genome') }} Browser</h4>
                <p class="quick-link-description">Interactive genome visualization with {{ t('jbrowse') }}</p>
              </el-card>
            </router-link>
          </el-col>
          <el-col :span="6">
            <router-link to="/tools/blastp" class="quick-link">
              <el-card shadow="hover" class="quick-link-card">
                <div class="quick-link-icon">
                  <i class="fas fa-search"></i>
                </div>
                <h4 class="quick-link-title">{{ t('blast_search') }}</h4>
                <p class="quick-link-description">{{ t('sequence') }} similarity search across genomes</p>
              </el-card>
            </router-link>
          </el-col>
          <el-col :span="6">
            <router-link to="/tools/go-enrichment" class="quick-link">
              <el-card shadow="hover" class="quick-link-card">
                <div class="quick-link-icon">
                  <i class="fas fa-project-diagram"></i>
                </div>
                <h4 class="quick-link-title">{{ t('go_enrichment') }}</h4>
                <p class="quick-link-description">Gene ontology enrichment analysis</p>
              </el-card>
            </router-link>
          </el-col>
          <el-col :span="6">
            <router-link to="/tools/gene-expression" class="quick-link">
              <el-card shadow="hover" class="quick-link-card">
                <div class="quick-link-icon">
                  <i class="fas fa-chart-line"></i>
                </div>
                <h4 class="quick-link-title">{{ t('gene_expression') }}</h4>
                <p class="quick-link-description">Explore gene expression patterns</p>
              </el-card>
            </router-link>
          </el-col>
          <el-col :span="6">
            <router-link to="/download" class="quick-link">
              <el-card shadow="hover" class="quick-link-card">
                <div class="quick-link-icon">
                  <i class="fas fa-download"></i>
                </div>
                <h4 class="quick-link-title">Data {{ t('download') }}</h4>
                <p class="quick-link-description">{{ t('download') }} genome assemblies and annotations</p>
              </el-card>
            </router-link>
          </el-col>
          <el-col :span="6">
            <router-link to="/tools/primer-design" class="quick-link">
              <el-card shadow="hover" class="quick-link-card">
                <div class="quick-link-icon">
                  <i class="fas fa-dna"></i>
                </div>
                <h4 class="quick-link-title">{{ t('primer_design') }}</h4>
                <p class="quick-link-description">Design PCR primers for gene amplification</p>
              </el-card>
            </router-link>
          </el-col>
          <el-col :span="6">
            <router-link to="/browse/tf" class="quick-link">
              <el-card shadow="hover" class="quick-link-card">
                <div class="quick-link-icon">
                  <i class="fas fa-user-tie"></i>
                </div>
                <h4 class="quick-link-title">TF Database</h4>
                <p class="quick-link-description">Transcription factor families and functions</p>
              </el-card>
            </router-link>
          </el-col>
          <el-col :span="6">
            <router-link to="/tools/id-search" class="quick-link">
              <el-card shadow="hover" class="quick-link-card">
                <div class="quick-link-icon">
                  <i class="fas fa-id-card"></i>
                </div>
                <h4 class="quick-link-title">ID {{ t('search') }}</h4>
                <p class="quick-link-description">{{ t('search') }} genes by ID or symbol</p>
              </el-card>
            </router-link>
          </el-col>
        </el-row>
      </div>
    </section>-->
    
    <!-- 回到顶部 -->
    <el-backtop :right="40" :bottom="40" />
  </div>
</template>

<style scoped>
.home {
  padding-bottom: 0;
}

/* 新闻占位列（散点图右侧） */
.news-aside-col {
  margin-bottom: 24px;
}

/* 图表区域 */
.charts-section {
  padding: 60px 0;
  background-color: #f8f9fa;
}

.chart-container {
  width: 100%;
  height: 400px;
  cursor: pointer;
}

.chart-container-wide {
  height: 460px;
}

.mt-3 {
  margin-top: 20px;
}

/* 英雄区域：浅色背景轮换 */
.hero-section {
  background: linear-gradient(135deg, #dbeafe 0%, #eff6ff 55%, #e0f2fe 100%);
  padding: 6px 0;
  text-align: center;
  position: relative;
  overflow: hidden;
}

/* 背景轮播层：铺满英雄区，滑动切换 */
.hero-bg-carousel {
  position: absolute;
  top: 0;
  left: 0;
  width: 100%;
  height: 100%;
  z-index: 0;
}

.hero-bg-slide {
  width: 100%;
  height: 100%;
}

.hero-section::before {
  content: '';
  position: absolute;
  top: 0;
  left: 0;
  right: 0;
  bottom: 0;
  background-image: url('data:image/svg+xml;charset=utf-8,%3Csvg xmlns=%22http://www.w3.org/2000/svg%22 width=%22100%25%22 height=%22100%25%22%3E%3Cdefs%3E%3Cpattern id=%22grid%22 width=%2240%22 height=%2240%22 patternUnits=%22userSpaceOnUse%22%3E%3Cpath d=%22M 40 0 L 0 0 0 40%22 fill=%22none%22 stroke=%22rgba(58,110,165,0.10)%22 stroke-width=%221%22/%3E%3C/pattern%3E%3C/defs%3E%3Crect width=%22100%25%22 height=%22100%25%22 fill=%22url(%23grid)%22/%3E%3C/svg%3E');
  opacity: 0.6;
  pointer-events: none;
  z-index: 1;
}

.hero-content {
  position: relative;
  z-index: 2;
  max-width: 900px;
  margin: 0 auto;
}

/* 浅色背景上使用深色文字保证对比度 */
.hero-section h1 {
  font-size: 48px;
  font-weight: 700;
  margin-bottom: 16px;
  color: #2c5282;
}

.hero-subtitle {
  font-size: 24px;
  font-weight: 500;
  margin-bottom: 24px;
  color: rgba(44, 82, 130, 0.9);
}

.hero-description {
  font-size: 16px;
  line-height: 1.6;
  margin-bottom: 32px;
  color: rgba(60, 72, 88, 0.75);
}

/* 水平布局搜索框 */
.search-box-container {
  max-width: 800px;
  margin: 0 auto;
  background-color: rgba(255, 255, 255, 0.95);
  padding: 20px;
  border-radius: 12px;
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.15);
}

/* 水平排列的搜索行 */
.search-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 12px;
}

/* 物种过滤选择器 */
.database-select {
  width: 210px;
  flex-shrink: 0;
}

.database-select :deep(.el-input__wrapper) {
  background-color: #f5f7fa;
  border-radius: 6px;
}

/* 搜索输入框 */
.search-input {
  flex: 1;
}

.search-input :deep(.el-input__wrapper) {
  border-radius: 6px;
}

/* 搜索按钮 */
.search-btn {
  flex-shrink: 0;
  background-color: #3a6ea5;
  border-color: #3a6ea5;
  border-radius: 6px;
  padding: 0 24px;
}

.search-btn:hover {
  background-color: #2c5282;
  border-color: #2c5282;
}

/* 即时搜索结果面板 */
.search-results-panel {
  text-align: left;
  margin-top: 4px;
}

.results-state {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 24px 12px;
  color: #6c757d;
  font-size: 14px;
}

.results-state.empty {
  flex-direction: column;
}

.results-meta {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 13px;
  color: #495057;
  padding: 8px 4px;
}

.window-limit-alert {
  margin: 8px 0;
}

.results-list {
  list-style: none;
  margin: 0;
  padding: 0;
  max-height: 420px;
  overflow-y: auto;
  border-top: 1px solid #e9ecef;
}

.result-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 12px;
  border-bottom: 1px solid #f1f3f5;
  transition: background-color 0.15s ease;
}

.result-item.is-clickable {
  cursor: pointer;
}

.result-item.is-clickable:hover {
  background-color: #f0f6ff;
}

.result-tags {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 4px;
}

.result-main {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.result-geneid {
  font-weight: 600;
  color: #2c3e50;
  font-size: 14px;
}

.result-geneid :deep(em),
.result-alias :deep(em) {
  font-style: normal;
  color: #e6a23c;
  font-weight: 700;
}

.result-alias {
  font-size: 12px;
  color: #6c757d;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.result-genome {
  flex-shrink: 0;
}

.results-pagination {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 12px;
  padding-top: 12px;
}

.page-info {
  font-size: 13px;
  color: #495057;
}

/* 搜索提示 */
.search-tips {
  margin-top: 12px;
  text-align: left;
  font-size: 14px;
  color: #666;
}

.tip-label {
  font-weight: 500;
  margin-right: 10px;
}

.tip-tag {
  cursor: pointer;
  margin-right: 8px;
  transition: all 0.3s ease;
}

.tip-tag:hover {
  transform: translateY(-2px);
  box-shadow: 0 4px 8px rgba(0, 0, 0, 0.1);
}

/* 通用 section 样式 */
.modules-section,
.quick-access-section,
.partners-section {
  padding: 48px 0;
  background-color: #ffffff;
}

.news-section,
.news-research-section {
  padding: 48px 0;
  background-color: #f8f9fa;
}

/* 紧凑统计条：只占页面很小一部分 */
.stats-strip-section {
  padding: 14px 0;
  background-color: #f8f9fa;
  border-top: 1px solid #e9ecef;
  border-bottom: 1px solid #e9ecef;
}

.stats-strip {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: center;
  gap: 12px 48px;
}

.stats-strip__item {
  display: flex;
  align-items: center;
  gap: 10px;
}

.stats-strip__item i {
  font-size: 20px;
  color: #3a6ea5;
}

.stats-strip__text {
  display: flex;
  align-items: baseline;
  gap: 6px;
}

.stats-strip__value {
  font-size: 18px;
  font-weight: 700;
  color: #2c5282;
}

.stats-strip__label {
  font-size: 13px;
  color: #6c757d;
}

/* 模块入口卡片间距 */
.module-col {
  margin-bottom: 24px;
}

/* 右侧新闻栏：窄栏，占据很小空间 */
.news-col {
  margin-bottom: 24px;
}

@media (max-width: 768px) {
  .news-col {
    margin-top: 8px;
  }
}

.section-title {
  font-size: 32px;
  font-weight: 600;
  color: #3a6ea5;
  margin-bottom: 40px;
  text-align: center;
  position: relative;
  padding-bottom: 16px;
}

.section-title::after {
  content: '';
  position: absolute;
  bottom: 0;
  left: 50%;
  transform: translateX(-50%);
  width: 80px;
  height: 3px;
  background-color: #3a6ea5;
  border-radius: 2px;
}

/* 功能卡片 */
.feature-card {
  text-align: center;
  padding: 30px 20px;
  border-radius: 12px;
  transition: all 0.3s ease;
  border: 1px solid #e9ecef;
}

.feature-card:hover {
  transform: translateY(-5px);
  box-shadow: 0 12px 24px rgba(0, 0, 0, 0.1);
  border-color: #3a6ea5;
}

.feature-icon {
  margin-bottom: 20px;
  display: flex;
  justify-content: center;
  align-items: center;
  height: 60px;
}

.feature-icon i {
  font-size: 48px;
  color: #3a6ea5;
}

.feature-title {
  font-size: 20px;
  font-weight: 600;
  color: #333;
  margin-bottom: 12px;
}

.feature-description {
  font-size: 14px;
  color: #666;
  line-height: 1.6;
  margin-bottom: 24px;
  min-height: 80px;
}

.feature-actions {
  display: flex;
  justify-content: center;
  gap: 10px;
  flex-wrap: wrap;
}

/* 统计卡片 */
.stats-card {
  background-color: #ffffff;
  padding: 30px;
  border-radius: 12px;
  box-shadow: 0 4px 12px rgba(0, 0, 0, 0.08);
  transition: all 0.3s ease;
  text-align: center;
  border: 1px solid #e9ecef;
}

.stats-card:hover {
  transform: translateY(-5px);
  box-shadow: 0 12px 24px rgba(0, 0, 0, 0.12);
}

.stats-icon {
  font-size: 48px;
  color: #3a6ea5;
  margin-bottom: 16px;
}

.stats-value {
  font-size: 32px;
  font-weight: 700;
  color: #3a6ea5;
  margin-bottom: 8px;
}

.stats-label {
  font-size: 14px;
  color: #666;
  text-transform: uppercase;
  letter-spacing: 1px;
}

/* 快速访问卡片 */
.quick-link {
  text-decoration: none;
  display: block;
}

.quick-link-card {
  text-align: center;
  padding: 24px 16px;
  border-radius: 12px;
  transition: all 0.3s ease;
  border: 1px solid #e9ecef;
  height: 100%;
}

.quick-link-card:hover {
  transform: translateY(-5px);
  box-shadow: 0 12px 24px rgba(0, 0, 0, 0.1);
  border-color: #3a6ea5;
}

.quick-link-icon {
  font-size: 40px;
  color: #3a6ea5;
  margin-bottom: 16px;
}

.quick-link-title {
  font-size: 16px;
  font-weight: 600;
  color: #333;
  margin-bottom: 8px;
}

.quick-link-description {
  font-size: 13px;
  color: #666;
  line-height: 1.5;
  margin: 0;
}

/* 响应式调整 */
@media (max-width: 768px) {
  .hero-section h1 {
    font-size: 32px;
  }
  
  .hero-subtitle {
    font-size: 18px;
  }
  
  /* 移动端垂直布局 */
  .search-row {
    flex-direction: column;
    gap: 12px;
  }
  
  .database-select {
    width: 100%;
  }
  
  .search-btn {
    width: 100%;
  }
  
  .search-box-container {
    padding: 16px;
  }

  .results-list {
    max-height: 320px;
  }
}
</style>
