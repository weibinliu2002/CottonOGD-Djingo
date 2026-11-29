<template>
  <div class="container mt-6">
    <h1 class="page-title">{{ t('motif_analysis') }}</h1>
    <p class="page-subtitle">{{ t('motif_analysis_description') }}</p>

    <el-row :gutter="20">
      <!-- 左侧：输入与参数 -->
      <el-col :span="7">
        <el-card class="mb-4">
          <template #header>
            <div class="card-header">
              <h3>{{ t('sequence_input') }}</h3>
            </div>
          </template>

          <el-form label-width="140px" label-position="left">
            <!-- 输入方式 -->
            <el-form-item :label="t('sequence_input_method')">
              <el-select v-model="inputMethod" style="width: 100%">
                <el-option value="fasta" :label="t('direct_sequence_input')" />
                <el-option value="geneId" :label="t('gene_id')" />
                <el-option value="genomePosition" :label="t('genome_position')" />
              </el-select>
            </el-form-item>

            <!-- ==================== 直接输入 FASTA ==================== -->
            <div v-if="inputMethod === 'fasta'" class="form-item-spacing">
              <el-form-item :label="t('sequence_type')">
                <el-radio-group v-model="fastaMode">
                  <el-radio-button value="protein">{{ t('protein_sequence') }}</el-radio-button>
                  <el-radio-button value="dna">{{ t('nucleotide_sequence') }}</el-radio-button>
                </el-radio-group>
              </el-form-item>
              <el-form-item :label="t('fasta_sequences')">
                <el-input
                  type="textarea"
                  :rows="10"
                  v-model="fastaInput"
                  :placeholder="fastaMode === 'protein' ? t('fasta_protein_placeholder') : t('fasta_dna_placeholder')"
                />
              </el-form-item>
              <el-form-item>
                <el-button type="info" @click="loadFastaExample" style="width: 100%">
                  {{ t('load_example') }}
                </el-button>
              </el-form-item>
            </div>

            <!-- ==================== 基因 ID ==================== -->
            <div v-if="inputMethod === 'geneId'" class="form-item-spacing">
              <el-form-item :label="t('select_genome')">
                <el-select v-model="genomeAssembly" style="width: 100%" filterable
                  :placeholder="t('please_select_genome')">
                  <el-option
                    v-for="option in computedGenomeOptions"
                    :key="option.value"
                    :value="option.value"
                    :label="option.label"
                  />
                </el-select>
              </el-form-item>
              <el-form-item :label="t('gene_id')">
                <el-input
                  v-model="sequenceId"
                  :placeholder="t('enter_gene_id_or_transcript_id')"
                  clearable
                />
              </el-form-item>
              <el-form-item :label="t('sequence_type')">
                <el-select v-model="geneSeqType" style="width: 100%">
                  <el-option value="protein" :label="t('protein_sequence')" />
                  <el-option value="upstream" :label="t('upstream_2000')" />
                  <el-option value="genome" :label="t('gene_genome')" />
                </el-select>
              </el-form-item>
              <el-form-item>
                <el-button type="primary" @click="fetchGeneSequence"
                  :disabled="!sequenceId.trim() || !genomeAssembly || isFetchingSeq"
                  style="width: 100%" :loading="isFetchingSeq">
                  {{ t('fetch_sequence') }}
                </el-button>
              </el-form-item>
              <el-form-item>
                <el-button type="info" @click="loadGeneExample" style="width: 100%">
                  {{ t('load_example') }}
                </el-button>
              </el-form-item>
            </div>

            <!-- ==================== 基因组位置 ==================== -->
            <div v-if="inputMethod === 'genomePosition'" class="form-item-spacing">
              <el-form-item :label="t('select_genome')">
                <el-select v-model="genomeAssembly" style="width: 100%" filterable
                  :placeholder="t('please_select_genome')">
                  <el-option
                    v-for="option in computedGenomeOptions"
                    :key="option.value"
                    :value="option.value"
                    :label="option.label"
                  />
                </el-select>
              </el-form-item>
              <el-form-item :label="t('chromosome')">
                <el-select
                  v-model="genomePosition.chromosome"
                  :placeholder="t('select_chromosome')"
                  style="width: 100%" filterable allow-create
                  :loading="isLoadingChromosomes"
                >
                  <el-option
                    v-for="chromosome in chromosomeList"
                    :key="chromosome"
                    :value="chromosome"
                    :label="chromosome"
                  />
                </el-select>
              </el-form-item>
              <el-form-item :label="t('start_position')">
                <el-input-number v-model="genomePosition.start" :min="1" style="width: 100%"
                  :placeholder="t('start_position')" />
              </el-form-item>
              <el-form-item :label="t('end_position')">
                <el-input-number v-model="genomePosition.end" :min="1" style="width: 100%"
                  :placeholder="t('end_position')" />
              </el-form-item>
              <el-form-item :label="t('strand')">
                <el-radio-group v-model="genomePosition.strand">
                  <el-radio-button value="+">+</el-radio-button>
                  <el-radio-button value="-">-</el-radio-button>
                </el-radio-group>
              </el-form-item>
              <el-form-item>
                <el-button type="primary" @click="fetchPositionSequence"
                  :disabled="!genomeAssembly || !genomePosition.chromosome || !genomePosition.start || !genomePosition.end"
                  style="width: 100%" :loading="isFetchingSeq">
                  {{ t('fetch_sequence') }}
                </el-button>
              </el-form-item>
            </div>

            <!-- 已装载序列（基因 ID / 基因组位置输入后展示；FASTA 模式直接编辑上方文本框，不再重复展示） -->
            <el-form-item v-if="inputMethod !== 'fasta' && sequenceTemplate.trim()" :label="t('sequences_ready')">
              <el-input
                type="textarea"
                :rows="6"
                v-model="sequenceTemplate"
              />
              <div class="seq-stats">
                {{ t('records') }}: {{ stagedCount }} · {{ t('total_length') }}: {{ stagedResidues }}
              </div>
            </el-form-item>
          </el-form>
        </el-card>

        <!-- MEME 参数 -->
        <el-card class="mb-4">
          <template #header>
            <div class="card-header">
              <h3>{{ t('meme_parameters') }}</h3>
            </div>
          </template>

          <el-form label-width="150px" label-position="left" @submit.prevent>
            <el-form-item :label="t('motif_distribution')">
              <el-select v-model="params.mod" style="width: 100%">
                <el-option value="zoops" label="zoops" />
                <el-option value="oops" label="oops" />
                <el-option value="anr" label="anr" />
              </el-select>
              <div class="param-help">{{ t('mod_help') }}</div>
            </el-form-item>
            <el-form-item :label="t('number_of_motifs')">
              <el-input-number v-model="params.nmotifs" :min="1" :max="100" style="width: 100%" />
            </el-form-item>
            <el-form-item :label="t('motif_width')">
              <div class="range-row">
                <el-input-number v-model="params.minw" :min="1" :max="params.maxw" style="width: 48%" />
                <span class="range-sep">–</span>
                <el-input-number v-model="params.maxw" :min="params.minw" :max="300" style="width: 48%" />
              </div>
            </el-form-item>
            <el-form-item :label="t('sites_per_motif')">
              <div class="range-row">
                <el-input-number v-model="params.minsites" :min="1" style="width: 48%" />
                <span class="range-sep">–</span>
                <el-input-number v-model="params.maxsites" :min="0" style="width: 48%" />
              </div>
              <div class="param-help">{{ t('maxsites_help') }}</div>
            </el-form-item>

            <el-collapse class="param-collapse">
              <el-collapse-item :title="t('advanced_parameters')">
                <el-form-item :label="t('evalue_threshold')">
                  <el-input-number v-model="params.evt" :min="0" style="width: 100%" />
                  <div class="param-help">{{ t('evt_help') }}</div>
                </el-form-item>
                <el-form-item :label="t('objective_function')">
                  <el-select v-model="params.objfun" style="width: 100%">
                    <el-option v-for="v in ['classic','de','se','cd','ce']" :key="v" :value="v" :label="v" />
                  </el-select>
                </el-form-item>
                <el-form-item :label="t('markov_order')">
                  <el-input-number v-model="params.markov_order" :min="0" :max="10" style="width: 100%" />
                </el-form-item>
                <el-form-item :label="t('prior')">
                  <el-select v-model="params.prior" style="width: 100%">
                    <el-option v-for="v in ['dirichlet','dmix','mega','megap','addone']" :key="v" :value="v" :label="v" />
                  </el-select>
                </el-form-item>
                <el-form-item label="spmap">
                  <el-select v-model="params.spmap" style="width: 100%">
                    <el-option v-for="v in ['uni','pam']" :key="v" :value="v" :label="v" />
                  </el-select>
                </el-form-item>
                <el-form-item v-if="effectiveSeqMode !== 'protein'" :label="t('search_both_strands')">
                  <el-switch v-model="params.revcomp" />
                </el-form-item>
                <el-form-item :label="t('run_mast_scan')">
                  <el-switch v-model="runMast" />
                  <div class="param-help">{{ t('run_mast_help') }}</div>
                </el-form-item>
                <el-form-item :label="t('threads')">
                  <el-input-number v-model="threads" :min="1" :max="8" style="width: 100%" />
                </el-form-item>
              </el-collapse-item>
            </el-collapse>

            <el-form-item class="submit-item">
              <el-button
                type="primary"
                size="large"
                style="width: 100%"
                :disabled="isRunning || !activeSequenceText.trim()"
                @click="runMotifAnalysis"
              >
                {{ t('run_motif_analysis') }}
              </el-button>
            </el-form-item>
          </el-form>
        </el-card>
      </el-col>

      <!-- 右侧：结果 -->
      <el-col :span="17">
        <el-card class="mb-4 result-card">
          <template #header>
            <div class="card-header result-header">
              <div class="result-header-left">
                <h3>{{ t('motif_results') }}</h3>
                <el-tag v-if="resultSummary" type="info" size="small" class="ml-2">{{ resultSummary }}</el-tag>
              </div>
              <div v-if="result && motifs.length > 0" class="panel-toggle">
                <el-button-group>
                  <el-button
                    :type="activePanel === 'meme' ? 'primary' : 'default'"
                    size="small"
                    @click="activePanel = 'meme'"
                  >MEME</el-button>
                  <el-button
                    :type="activePanel === 'mast' ? 'primary' : 'default'"
                    size="small"
                    :disabled="!hasMastHtml && !mastSequences.length"
                    @click="activePanel = 'mast'"
                  >MAST</el-button>
                </el-button-group>
              </div>
            </div>
          </template>

          <el-alert
            v-if="error"
            type="error"
            :title="error"
            show-icon
            class="mb-4"
            @close="error = ''"
          />

          <div v-if="result && motifs.length > 0" class="results-container">
            <!-- MEME native HTML -->
            <div v-show="activePanel === 'meme'" class="native-panel">
              <div v-if="hasMemeHtml" class="native-frame-wrap">
                <iframe
                  ref="memeFrameRef"
                  :src="memeHtmlUrl"
                  class="native-frame"
                  title="MEME results"
                  loading="lazy"
                  @load="resizeFrame($event)"
                />
              </div>
              <div v-else class="empty-inline">
                <p>{{ t('meme_html_not_available') }}</p>
              </div>
            </div>

            <!-- MAST native HTML -->
            <div v-show="activePanel === 'mast'" class="native-panel">
              <div v-if="hasMastHtml" class="native-frame-wrap">
                <iframe
                  ref="mastFrameRef"
                  :src="mastHtmlUrl"
                  class="native-frame"
                  title="MAST results"
                  loading="lazy"
                  @load="resizeFrame($event)"
                />
              </div>
              <div v-else class="empty-inline">
                <p>{{ t('mast_html_not_available') }}</p>
              </div>
            </div>
          </div>

          <div v-else-if="!error" class="empty-container">
            <p>{{ t('motif_empty_hint') }}</p>
          </div>
        </el-card>
      </el-col>
    </el-row>

    <el-backtop :right="40" :bottom="40" />
  </div>
</template>

<script setup lang="ts">
import { ref, reactive, computed, inject, onMounted, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute } from 'vue-router'
import { apiPost } from '@/utils/api'
import { useGenomeSelector, buildGenomeDataPaths } from '@/composables/features/useGenomeBrowser'

const { t } = useI18n()
const route = useRoute()
const { genomeOptions, genomeLoading, ensureGenomesLoaded, pickDefaultGenome, allGenomes } = useGenomeSelector()
const showLoading = inject<(() => void) | undefined>('showLoading', undefined)
const hideLoading = inject<(() => void) | undefined>('hideLoading', undefined)

// ---------------------------------------------------------------------------
// 输入方式
// ---------------------------------------------------------------------------
const inputMethod = ref<'fasta' | 'geneId' | 'genomePosition'>('fasta')
const fastaMode = ref<'protein' | 'dna'>('protein')
const fastaInput = ref('')
const sequenceId = ref('')
const geneSeqType = ref<'protein' | 'upstream' | 'genome'>('protein')
const genomeAssembly = ref('')
const isFetchingSeq = ref(false)
const isLoadingChromosomes = ref(false)
const chromosomeList = ref<string[]>([])
const genomePosition = reactive({ chromosome: '', start: null as number | null, end: null as number | null, strand: '+' })

// 共享序列暂存区（FASTA 文本）
const sequenceTemplate = ref('')

const computedGenomeOptions = computed(() =>
  genomeOptions.value.flatMap((option) =>
    option.children?.map((child) => ({ value: child.value, label: child.label })) || []
  )
)

// MEME 实际使用的序列模态：FASTA 输入由用户选择；基因/位置输入按类型推断
const effectiveSeqMode = computed<'protein' | 'dna' | 'rna'>(() => {
  if (inputMethod.value === 'fasta') return fastaMode.value
  return geneSeqType.value === 'protein' ? 'protein' : 'dna'
})

// 实际提交的序列文本：FASTA 模式取上方输入框，其余模式取已装载序列
const activeSequenceText = computed(() =>
  inputMethod.value === 'fasta' ? fastaInput.value : sequenceTemplate.value
)

const stagedRecords = computed(() => parseFasta(activeSequenceText.value))
const stagedCount = computed(() => stagedRecords.value.length)
const stagedResidues = computed(() =>
  stagedRecords.value.reduce((sum, r) => sum + r.seq.length, 0)
)

// ---------------------------------------------------------------------------
// MEME 参数
// ---------------------------------------------------------------------------
const params = reactive({
  mod: 'zoops',
  nmotifs: 5,
  minw: 6,
  maxw: 50,
  minsites: 2,
  maxsites: 0,
  evt: 0,
  objfun: 'classic',
  markov_order: 0,
  prior: 'dmix',
  spmap: 'pam',
  revcomp: true,
})
const runMast = ref(true)
const threads = ref(1)

// ---------------------------------------------------------------------------
// 状态
// ---------------------------------------------------------------------------
const isRunning = ref(false)
const error = ref('')
const result = ref<MemeResult | null>(null)
const activePanel = ref<'meme' | 'mast'>('meme')
const memeFrameRef = ref<HTMLIFrameElement | null>(null)
const mastFrameRef = ref<HTMLIFrameElement | null>(null)

function resizeFrame(event: Event) {
  const frame = event.target as HTMLIFrameElement | null
  if (!frame) return
  try {
    const doc = frame.contentDocument || frame.contentWindow?.document
    if (!doc) return
    const h = Math.max(
      doc.body?.scrollHeight || 0,
      doc.documentElement?.scrollHeight || 0,
      600
    )
    frame.style.height = `${h + 24}px`
  } catch {
    // 跨域或访问失败时保留默认高度
  }
}

watch(activePanel, async (panel) => {
  await Promise.resolve()
  const frame = panel === 'meme' ? memeFrameRef.value : mastFrameRef.value
  if (frame) resizeFrame({ target: frame } as unknown as Event)
})

interface MemeMotif {
  id: string
  alt: string
  consensus: string
  width: number
  sites: number
  e_value: number | null
}
interface MastSequence {
  name: string
  length: number
  combined_pvalue: number | null
  evalue: number | null
  hits: unknown[]
}
interface MemeResult {
  output_id?: string | null
  output_files?: string[]
  sequences: number
  residues: number
  seq_mode: string
  parameters: Record<string, unknown>
  motifs: MemeMotif[]
  mast: { sequences: MastSequence[]; hits_total: number } | null
  meme: { version?: string; motif_count?: number; exit_code?: number }
}

// ---------------------------------------------------------------------------
// FASTA 解析 / 校验
// ---------------------------------------------------------------------------
interface FastaRecord { name: string; seq: string }

function parseFasta(text: string): FastaRecord[] {
  const records: FastaRecord[] = []
  let name = ''
  let chunks: string[] = []
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.trim()
    if (!line) continue
    if (line.startsWith('>')) {
      if (name) records.push({ name, seq: chunks.join('') })
      name = line.slice(1).trim() || 'seq'
      chunks = []
    } else {
      chunks.push(line)
    }
  }
  if (name) records.push({ name, seq: chunks.join('') })
  return records
}

const PROTEIN_ALPHABET = new Set('ACDEFGHIKLMNPQRSTVWY'.split(''))
const DNA_ALPHABET = new Set('ACGTN'.split(''))
const RNA_ALPHABET = new Set('ACGUN'.split(''))

function validateStaged(mode: 'protein' | 'dna' | 'rna'): string {
  const records = stagedRecords.value
  if (!records.length) return t('no_fasta_records')
  const alphabet = mode === 'protein' ? PROTEIN_ALPHABET : (mode === 'dna' ? DNA_ALPHABET : RNA_ALPHABET)
  for (const r of records) {
    const seq = r.seq.toUpperCase()
    if (seq.length < 10) return t('sequence_too_short', { name: r.name })
    if (![...seq].every((ch) => alphabet.has(ch))) {
      return t('sequence_alphabet_mismatch', { name: r.name })
    }
  }
  return ''
}

// ---------------------------------------------------------------------------
// 序列装载
// ---------------------------------------------------------------------------
const loadFastaExample = () => {
  fastaInput.value = fastaMode.value === 'protein'
    ? '>actin_1\nMKAMKLAAAAMKAMGGGAACMKAMKLAAAAMKAMGGGAACMKAMKLAAAAMKAMGGGAAC\n>actin_2\nMKAMKLAAAAMKAMGGGAACGGGMKAMKLAAAAMKAMGGGAACMKAMKLAAAAMKAMGGG\n>actin_3\nGGGMKAMKLAAAAMKAMGGGAACMKAMKLAAAAMKAMGGGAACMKAMKLAAAAMKAMGGGAAC'
    : '>promoter_1\nACGTACGTAAAAAACGTACGTAAAAAACGTACGTAAAAAACGT\n>promoter_2\nACGTAAAAAAACGTACGTAAAAAACGTACGTAAAAAACGTAAA\n>promoter_3\nAAAAAACGTACGTACGTAAAAAACGTACGTAAAAAACGTACGT'
}

const loadGeneExample = () => {
  genomeAssembly.value = 'G.hirsutumAD1_TM-1_HAU_v1.1'
  sequenceId.value = 'Ghir_A01G000120'
  geneSeqType.value = 'protein'
}

const V1 = '/CottonOGD_api/api/v1'

const fetchGeneSequence = async () => {
  error.value = ''
  if (!sequenceId.value.trim()) { error.value = t('please_enter_sequence_id'); return }
  if (!genomeAssembly.value) { error.value = t('please_select_genome'); return }
  isFetchingSeq.value = true
  try {
    // v1 信封 {code,message,data} 已由 http.js 拦截器解包，这里直接拿业务数据
    const data = await apiPost<{ seq: Record<string, Array<{ seq: string; mrna_id?: string; gene_type?: string }>> }>(
      `${V1}/sequences/genes/`,
      { gene_id: sequenceId.value.trim(), genome_id: genomeAssembly.value }
    )
    const field = geneSeqType.value === 'protein' ? 'protein_seq'
      : geneSeqType.value === 'upstream' ? 'upstream_seq' : 'genome_seq'
    const rows = data?.seq?.[field] || []
    if (!rows.length) {
      error.value = t('sequence_not_found_or_empty')
      return
    }
    // 多转录本时全部纳入分析（FASTA 多记录）
    sequenceTemplate.value = rows
      .map((row, i) => `>${row.mrna_id || `${sequenceId.value.trim()}_${i + 1}`}\n${row.seq}`)
      .join('\n')
  } catch (e: any) {
    error.value = t('failed_to_fetch_sequence') + ': ' + (e?.message || t('unknown_error'))
  } finally {
    isFetchingSeq.value = false
  }
}

const fetchPositionSequence = async () => {
  error.value = ''
  if (!genomeAssembly.value || !genomePosition.chromosome || !genomePosition.start || !genomePosition.end) {
    error.value = t('please_fill_in_complete_genome_position_information')
    return
  }
  isFetchingSeq.value = true
  try {
    // v1 信封 {code,message,data} 已由 http.js 拦截器解包，这里直接拿业务数据
    const data = await apiPost<{ sequence: string }>(
      `${V1}/sequences/region/`,
      {
        genome_id: genomeAssembly.value,
        seqid: genomePosition.chromosome,
        start: genomePosition.start,
        end: genomePosition.end,
        strand: genomePosition.strand,
      }
    )
    if (!data?.sequence) {
      error.value = t('sequence_not_found_or_empty')
      return
    }
    const label = `${genomePosition.chromosome}:${genomePosition.start}-${genomePosition.end}(${genomePosition.strand})`
    sequenceTemplate.value = `>${label}\n${data.sequence}`
  } catch (e: any) {
    error.value = t('failed_to_fetch_sequence') + ': ' + (e?.message || t('unknown_error'))
  } finally {
    isFetchingSeq.value = false
  }
}

// 染色体列表（fai 索引，与 PrimerView 一致）
const fetchChromosomes = async (genome: string) => {
  if (!genome) { chromosomeList.value = []; return }
  isLoadingChromosomes.value = true
  try {
    const { faiURL } = buildGenomeDataPaths(genome)
    const response = await fetch(faiURL)
    if (!response.ok) throw new Error(String(response.status))
    const text = await response.text()
    if (text.includes('<html')) throw new Error('html')
    chromosomeList.value = text.trim().split('\n')
      .map((line) => line.split('\t')[0])
      .filter((name): name is string => Boolean(name && !name.includes('<')))
  } catch {
    chromosomeList.value = []
  } finally {
    isLoadingChromosomes.value = false
  }
}

watch(genomeAssembly, async (genome) => {
  genomePosition.chromosome = ''
  if (inputMethod.value === 'genomePosition') await fetchChromosomes(genome)
})

watch(inputMethod, (method) => {
  if (method === 'genomePosition' && genomeAssembly.value && !chromosomeList.value.length) {
    fetchChromosomes(genomeAssembly.value)
  }
})

// ---------------------------------------------------------------------------
// 提交分析
// ---------------------------------------------------------------------------
const runMotifAnalysis = async () => {
  error.value = ''
  const mode = effectiveSeqMode.value
  const problem = validateStaged(mode)
  if (problem) { error.value = problem; return }

  isRunning.value = true
  showLoading?.()
  result.value = null
  activePanel.value = 'meme'
  try {
    const body: Record<string, unknown> = {
      sequences: activeSequenceText.value,
      seq_mode: mode,
      run_mast: runMast.value,
      threads: threads.value,
      mod: params.mod,
      nmotifs: params.nmotifs,
      minw: params.minw,
      maxw: params.maxw,
      minsites: params.minsites,
      maxsites: params.maxsites,
      evt: params.evt,
      objfun: params.objfun,
      markov_order: params.markov_order,
      prior: params.prior,
      spmap: params.spmap,
      revcomp: params.revcomp,
    }
    // v1 信封 {code,message,data} 已由 http.js 拦截器解包，这里直接拿业务数据
    const data = await apiPost<MemeResult>(
      `${V1}/meme/search/`, body, { timeout: 660000 })
    result.value = data
    if (!data?.motifs?.length) {
      error.value = t('no_motifs_found')
    }
  } catch (e: any) {
    const code = e?.response?.data?.code
    const message = e?.response?.data?.message || e?.message
    if (code === 50401) {
      error.value = t('meme_timeout_hint')
    } else {
      error.value = `${t('api_request_failed')}: ${message || t('unknown_error')}`
    }
  } finally {
    isRunning.value = false
    hideLoading?.()
  }
}

// ---------------------------------------------------------------------------
// 结果展示
// ---------------------------------------------------------------------------
const motifs = computed(() => result.value?.motifs || [])
const mastSequences = computed(() => result.value?.mast?.sequences || [])
const outputId = computed(() => result.value?.output_id || '')
const outputFiles = computed(() => result.value?.output_files || [])
const hasMemeHtml = computed(() => outputFiles.value.includes('meme.html'))
const hasMastHtml = computed(() => outputFiles.value.includes('mast.html'))
const memeHtmlUrl = computed(() =>
  outputId.value ? `${V1}/meme/output/${outputId.value}/meme.html` : ''
)
const mastHtmlUrl = computed(() =>
  outputId.value ? `${V1}/meme/output/${outputId.value}/mast.html` : ''
)

const resultSummary = computed(() => {
  if (!result.value) return ''
  const mode = result.value.seq_mode
    ? result.value.seq_mode.toUpperCase()
    : (effectiveSeqMode.value === 'protein' ? 'PROTEIN' : 'DNA')
  return `${t('motif_results')}: ${motifs.value.length} · ${result.value.sequences} ${t('sequences')} · ${result.value.residues} ${mode === 'PROTEIN' ? 'aa' : 'nt'}`
})

// ---------------------------------------------------------------------------
// 初始化
// ---------------------------------------------------------------------------
onMounted(async () => {
  await ensureGenomesLoaded()
  const queryGenome = typeof route.query.genome === 'string' ? route.query.genome : ''
  genomeAssembly.value = queryGenome && allGenomes.value.includes(queryGenome)
    ? queryGenome
    : pickDefaultGenome()
})
</script>

<style scoped>
/* 铺满页面：全局 .container 已限制 100% 宽度 */
/* 容器宽度移除（全局 .container 已覆盖） */
.mt-6 { margin-top: 2.5rem; }
.mb-4 { margin-bottom: 1.5rem; }
.mt-2 { margin-top: 0.75rem; }
.mt-3 { margin-top: 1rem; }

.page-title {
  font-size: 32px;
  font-weight: 600;
  color: #3a6ea5;
  margin-bottom: 10px;
  padding-bottom: 15px;
  border-bottom: 2px solid #e9ecef;
}

.page-subtitle {
  color: #6c757d;
  margin-bottom: 24px;
  font-size: 14px;
}

.card-header {
  font-size: 18px;
  font-weight: 600;
  color: #333;
}

.card-header h3 {
  margin: 0;
  font-size: 18px;
}

.form-item-spacing { margin-bottom: 8px; }

.seq-stats {
  width: 100%;
  color: #6c757d;
  font-size: 12px;
  margin-top: 4px;
}

.param-help {
  width: 100%;
  color: #999;
  font-size: 12px;
  line-height: 1.4;
}

.param-collapse {
  border: none;
  margin: 8px 0;
}

.range-row {
  display: flex;
  align-items: center;
  width: 100%;
}

.range-sep {
  padding: 0 4px;
  color: #999;
}

.submit-item { margin-top: 16px; }

.result-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
}

.result-header-left {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.ml-2 { margin-left: 8px; }

.panel-toggle :deep(.el-button) {
  min-width: 76px;
  font-weight: 600;
}

/* 结果区铺满剩余页面高度 */
.result-card {
  min-height: calc(100vh - 220px);
  display: flex;
  flex-direction: column;
}

.result-card :deep(.el-card__body) {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-height: 0;
}

.results-container {
  padding: 0;
  flex: 1;
  min-height: 0;
}

.native-panel {
  width: 100%;
}

.native-frame-wrap {
  width: 100%;
  border: 1px solid #e9ecef;
  border-radius: 8px;
  overflow: visible;
  background: #fff;
}

.native-frame {
  width: 100%;
  min-height: 900px;
  border: 0;
  display: block;
  background: #fff;
}

.empty-inline {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 240px;
  color: #6c757d;
  background: #f8f9fa;
  border: 1px dashed #dee2e6;
  border-radius: 8px;
}

.empty-container {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 80px 20px;
  flex: 1;
  min-height: 300px;
  background-color: #f8f9fa;
  border-radius: 8px;
  border: 1px dashed #dee2e6;
}

.empty-container p {
  font-size: 15px;
  color: #666;
  text-align: center;
  max-width: 500px;
}

/* 768px 断点 */
@media (max-width: 768px) {
  .page-title { font-size: 24px; }
  .card-header { font-size: 16px; }
  .result-header { flex-direction: column; align-items: flex-start; }
  .native-frame { min-height: 600px; }
}
</style>
