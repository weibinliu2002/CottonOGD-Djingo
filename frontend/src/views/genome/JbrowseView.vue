<template>
  <div class="container-fluid">
    <div class="row">
      <!-- 左侧边栏 - 选择基因组与轨道 -->
      <div class="col-md-3">
        <div class="sidebar">
          <h3>{{ t('jbrowse_views') }} <el-icon class="info-icon"><QuestionFilled /></el-icon></h3>

          <div class="mt-4">
            <h4 class="sidebar-title">
              <el-icon class="play-icon"><VideoPlay /></el-icon>
              {{ t('jbrowse_select_genomes') }}
            </h4>
            <el-select
              v-model="selectedGenomes"
              multiple
              filterable
              collapse-tags
              collapse-tags-tooltip
              :placeholder="t('select_genome')"
              class="w-100 mt-2"
              :loading="genomeLoading"
            >
              <el-option
                v-for="name in allGenomes"
                :key="name"
                :label="name"
                :value="name"
              />
            </el-select>
            <div class="text-muted mt-1">
              {{ t('jbrowse_multi_genome_hint') }}
            </div>
          </div>

          <div class="mt-3">
            <h4 class="sidebar-title">{{ t('jbrowse_tracks') }}</h4>
            <el-checkbox-group v-model="selectedTracks" class="track-group">
              <el-checkbox v-for="opt in trackOptions" :key="opt.value" :label="opt.value">
                {{ opt.label }}
              </el-checkbox>
            </el-checkbox-group>
          </div>

          <div class="mt-3">
            <h4 class="sidebar-title">{{ t('jbrowse_compare') }}</h4>
            <el-radio-group v-model="compareType" :disabled="selectedGenomes.length !== 2">
              <el-radio label="none">{{ t('jbrowse_compare_none') }}</el-radio>
              <el-radio label="mcscan" :disabled="!hasComparison('mcscan')">MCScan</el-radio>
              <el-radio label="paf" :disabled="!hasComparison('paf')">PAF</el-radio>
            </el-radio-group>
            <div v-if="selectedGenomes.length !== 2" class="text-muted mt-1">
              {{ t('jbrowse_compare_two_only') }}
            </div>
          </div>

          <div class="mt-3">
            <el-checkbox v-model="loadBam" :disabled="!bamAvailable">
              {{ t('jbrowse_load_bam') }}
            </el-checkbox>
          </div>

          <div class="mt-3">
            <h4 class="sidebar-title">{{ t('jbrowse_locus') }}</h4>
            <el-input
              v-model="locus"
              :placeholder="t('jbrowse_locus_placeholder')"
              clearable
            />
          </div>

          <div class="mt-4">
            <div class="d-grid gap-2">
              <button class="btn btn-primary" @click="loadView">
                {{ t('jbrowse_load_view') }}
              </button>
              <button class="btn btn-secondary" @click="refreshIframe">
                {{ t('refresh_view') }}
              </button>
            </div>
          </div>
        </div>
      </div>

      <!-- 主内容区 - 展示 JBrowse -->
      <div class="col-md-9">
        <div class="main-content">
          <h2>{{ t('jbrowse_visualization') }}</h2>
          <div v-if="selectedGenomes.length" class="genome-info">
            <p><strong>{{ t('genome') }}:</strong> {{ selectedGenomes.join(' + ') }}</p>
          </div>
          <div class="embed-container">
            <iframe :key="iframeKey" :src="currentIframeUrl" class="jbrowse-iframe" frameborder="0"></iframe>
          </div>
        </div>
      </div>
    </div>

    <!-- 回到顶部 -->
    <el-backtop :right="40" :bottom="40" />
  </div>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { QuestionFilled, VideoPlay } from '@element-plus/icons-vue'
import { useI18n } from 'vue-i18n'
import { apiGet } from '@/utils/api'
import { useGenomeSelector } from '@/composables/features/useGenomeBrowser'

const { t } = useI18n()
const {
  genomeOptions,
  genomeLoading,
  ensureGenomesLoaded,
  pickDefaultGenome,
  setSelectedGenome
} = useGenomeSelector()

const trackOptions = [
  { value: 'GFF', label: 'GFF' },
  { value: 'GO_BP', label: 'GO: Biological Process' },
  { value: 'GO_CC', label: 'GO: Cellular Component' },
  { value: 'GO_MF', label: 'GO: Molecular Function' },
  { value: 'KEGG', label: 'KEGG' },
  { value: 'INTERPRO', label: 'InterProScan' }
]

const selectedGenomes = ref([])
const selectedTracks = ref(['GFF', 'GO_BP', 'GO_CC', 'GO_MF', 'KEGG'])
const compareType = ref('none')
const loadBam = ref(false)
const locus = ref('')
const currentIframeUrl = ref('')
const iframeKey = ref(0)
const comparisonPairs = ref([])
const bamGenomes = ref([])

// 扁平化基因组列表（store 的 cascader 结构）
const allGenomes = computed(() =>
  genomeOptions.value.flatMap((group) => (group.children || []).map((item) => item.value))
)

const selectedPair = computed(() => {
  if (selectedGenomes.value.length !== 2) return null
  const [a, b] = selectedGenomes.value
  return { a, b }
})

const hasComparison = (type) => {
  const pair = selectedPair.value
  if (!pair) return false
  return comparisonPairs.value.some(
    (c) => c.type === type &&
      ((c.source === pair.a && c.target === pair.b) ||
       (c.source === pair.b && c.target === pair.a))
  )
}

const bamAvailable = computed(() =>
  selectedGenomes.value.some((g) => bamGenomes.value.includes(g))
)

// 选择变化时，自动修正不合法的比较方式
watch(selectedGenomes, () => {
  if (selectedGenomes.value.length !== 2) compareType.value = 'none'
  else if (compareType.value !== 'none' && !hasComparison(compareType.value)) {
    compareType.value = 'none'
  }
})

const buildConfigUrl = () => {
  const params = new URLSearchParams()
  params.set('genomes', selectedGenomes.value.join(','))
  if (selectedTracks.value.length) {
    params.set('tracks', selectedTracks.value.join(','))
  }
  if (selectedGenomes.value.length === 2 && compareType.value !== 'none') {
    params.set('compare', compareType.value)
  }
  if (loadBam.value && bamAvailable.value) {
    params.set('bam', 'all')
  }
  if (locus.value.trim()) {
    params.set('loc', locus.value.trim())
  }
  return `/CottonOGD_api/api/v1/jbrowse/config/?${params.toString()}`
}

const loadView = () => {
  if (!selectedGenomes.value.length) return
  const configUrl = buildConfigUrl()
  currentIframeUrl.value =
    `/assets/jbrowse/index.html?config=${encodeURIComponent(configUrl)}`
  refreshIframe()
}

const refreshIframe = () => {
  iframeKey.value++
}

const loadRegistry = async () => {
  try {
    const data = await apiGet('/CottonOGD_api/api/v1/jbrowse/registry/')
    comparisonPairs.value = data?.comparisons || []
    bamGenomes.value = (data?.genomes || [])
      .filter((g) => (g.bam || []).length)
      .map((g) => g.name)
  } catch (e) {
    // 注册表不可用时静默回退：不提供比较/BAM 选项
    comparisonPairs.value = []
    bamGenomes.value = []
  }
}

onMounted(async () => {
  await ensureGenomesLoaded()
  await loadRegistry()

  const defaultGenome = pickDefaultGenome()
  if (!defaultGenome) return

  setSelectedGenome(defaultGenome)
  selectedGenomes.value = [defaultGenome]
  loadView()
})
</script>

<style scoped>
.container-fluid {
  padding: 12px;
  background-color: #f5f5f5;
  min-height: 100vh;
}

.sidebar {
  background-color: white;
  padding: 20px;
  border-radius: 8px;
  box-shadow: 0 2px 4px rgba(0, 0, 0, 0.1);
  height: fit-content;
}

.sidebar h3 {
  font-size: 1.2rem;
  font-weight: bold;
  color: #333;
}

.info-icon {
  font-size: 1rem;
  margin-left: 5px;
  color: #409eff;
  cursor: pointer;
}

.sidebar-title {
  font-size: 1rem;
  font-weight: bold;
  color: #333;
  margin-bottom: 0;
}

.play-icon {
  font-size: 0.8rem;
  margin-right: 5px;
  color: #e6a23c;
}

.track-group {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin-top: 8px;
}

.genome-info {
  background-color: #f9f9f9;
  padding: 15px;
  border-radius: 6px;
  font-size: 0.9rem;
}

.main-content {
  background-color: white;
  padding: 20px;
  border-radius: 8px;
  box-shadow: 0 2px 4px rgba(0, 0, 0, 0.1);
}

.main-content h2 {
  font-size: 1.5rem;
  font-weight: bold;
  color: #333;
}

.embed-container {
  border: 1px solid #e0e0e0;
  border-radius: 6px;
  overflow: auto;
  margin-top: 10px;
}

.jbrowse-iframe {
  width: 100%;
  height: calc(100vh - 160px);
  min-height: 600px;
  border: none;
}

.btn-primary {
  background-color: #3a6ea5;
  border-color: #3a6ea5;
}

.btn-primary:hover {
  background-color: #2c5282;
  border-color: #2c5282;
}

@media (max-width: 768px) {
  .container-fluid {
    padding: 10px;
  }

  .sidebar,
  .main-content {
    padding: 15px;
    margin-bottom: 20px;
  }
}
</style>
