<template>
  <section class="tf-annotation-panel" v-loading="loading">
    <div class="panel-heading">
      <div>
        <h2>{{ t('tf_annotation') }}</h2>
        <p>{{ selectedGene || t('select_tf_for_annotation') }}</p>
      </div>
      <div class="download-actions" v-if="selectedGene">
        <el-button size="small" @click="downloadDomains" :disabled="!domainHits.length">
          {{ t('download_domain_data') }}
        </el-button>
        <el-button size="small" type="primary" @click="downloadMeme('xml')" :disabled="!memeResult?.found">
          {{ t('download_meme_xml') }}
        </el-button>
        <el-button size="small" type="primary" plain @click="downloadMeme('txt')" :disabled="!memeResult?.found">
          {{ t('download_meme_txt') }}
        </el-button>
      </div>
    </div>
    <el-alert v-if="error" type="warning" :title="error" :closable="false" />
    <div v-if="selectedGene && !loading" class="annotation-grid">
      <div class="annotation-card">
        <h3>{{ t('tf_domains') }} <el-tag size="small">iTAK HMM</el-tag></h3>
        <div v-if="domainHits.length" class="domain-track">
          <div v-for="(hit, index) in domainHits" :key="`${hit.domain}-${index}`" class="domain-hit"
               :style="domainStyle(hit)" :title="`${hit.domain} · i-Evalue ${hit.i_evalue}`">
            {{ hit.domain }}
          </div>
        </div>
        <el-empty v-else :description="t('no_domain_data')" :image-size="60" />
        <div class="domain-table" v-if="domainHits.length">
          <span v-for="(hit, index) in domainHits" :key="`row-${index}`">
            {{ hit.domain }}: {{ hit.ali_from }}–{{ hit.ali_to }} ({{ hit.i_evalue }})
          </span>
        </div>
      </div>
      <div class="annotation-card">
        <h3>{{ t('meme_motifs') }} <el-tag size="small" type="success">MEME / MAST</el-tag></h3>
        <div v-if="memeResult?.motifs?.length" class="motif-list">
          <div v-for="motif in memeResult.motifs" :key="motif.id" class="motif-row">
            <span class="motif-label">{{ motif.alt || motif.id }}</span>
            <span class="motif-sequence">{{ motif.consensus || '—' }}</span>
            <span class="motif-meta">{{ motif.e_value ?? motif.evalue ?? '—' }}</span>
          </div>
        </div>
        <el-empty v-else :description="t('no_meme_data')" :image-size="60" />
      </div>
    </div>
  </section>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { apiGet } from '@/utils/api'

const props = defineProps({
  genome: { type: String, required: true },
  family: { type: String, required: true },
  gene: { type: String, required: true },
})
const { t } = useI18n()
const loading = ref(false)
const error = ref('')
const domainData = ref(null)
const memeResult = ref(null)
const domainHits = computed(() => domainData.value?.hits || [])
const selectedGene = computed(() => props.gene)

function downloadBlob(blob, filename) {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  link.click()
  URL.revokeObjectURL(url)
}
function downloadDomains() {
  const header = 'gene_id\tdomain\taccession\tali_from\tali_to\thmm_from\thmm_to\tevalue\ti_evalue\n'
  const rows = domainHits.value.map(h => [h.gene_id, h.domain, h.domain_accession, h.ali_from, h.ali_to, h.hmm_from, h.hmm_to, h.evalue, h.i_evalue].join('\t'))
  downloadBlob(new Blob([header, ...rows.map(r => `${r}\n`)], { type: 'text/tab-separated-values;charset=utf-8' }), `${props.gene}.tf-domain.tsv`)
}
function downloadMeme(format) {
  const url = `/CottonOGD_api/api/v1/meme/raw/?genome=${encodeURIComponent(props.genome)}&group_id=${encodeURIComponent(memeResult.value.group_id)}&format=${format}`
  const link = document.createElement('a')
  link.href = url
  link.download = `${memeResult.value.group_id}.${format}`
  link.click()
}
function domainStyle(hit) {
  const max = Math.max(...domainHits.value.map(h => h.target_length || h.ali_to || 1), 1)
  return { left: `${((hit.ali_from - 1) / max) * 100}%`, width: `${Math.max(((hit.ali_to - hit.ali_from + 1) / max) * 100, 1)}%` }
}
async function load() {
  if (!props.genome || !props.family || !props.gene) return
  loading.value = true; error.value = ''
  try {
    domainData.value = await apiGet('/CottonOGD_api/api/v1/tf-domains/search/', { genome: props.genome, family: props.family, gene: props.gene })
    const groups = await apiGet('/CottonOGD_api/api/v1/meme/groups/', { genome: props.genome })
    const group = (groups || []).find(g => g.family === props.family && (!g.subfamily || g.subfamily === ''))
    memeResult.value = group ? { ...(await apiGet('/CottonOGD_api/api/v1/meme/result/', { genome: props.genome, group_id: group.group_id })), group_id: group.group_id } : null
  } catch (e) { error.value = e?.message || t('annotation_load_failed') }
  finally { loading.value = false }
}
watch(() => [props.genome, props.family, props.gene], load, { immediate: true })
</script>

<style scoped>
.tf-annotation-panel { background: #f8f9fa; border: 1px solid #e9ecef; border-radius: 12px; padding: 20px; margin-top: 18px; }
.panel-heading { display: flex; justify-content: space-between; align-items: center; gap: 12px; }
h2 { margin: 0; color: #2c5282; } h3 { color: #3a6ea5; margin-top: 0; }
.panel-heading p { color: #6c757d; margin: 5px 0 0; }.annotation-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; margin-top: 16px; }
.annotation-card { background: white; border: 1px solid #e9ecef; border-radius: 10px; padding: 16px; min-height: 170px; }
.domain-track { height: 34px; position: relative; background: #e9ecef; border-radius: 17px; margin: 28px 0 14px; }.domain-hit { position: absolute; top: 4px; height: 26px; overflow: hidden; padding: 4px; border-radius: 5px; background: #3a6ea5; color: white; font-size: 11px; white-space: nowrap; }
.domain-table { display: flex; flex-wrap: wrap; gap: 7px; font-size: 12px; color: #495057; }.domain-table span { background: #eef4fa; padding: 4px 7px; border-radius: 4px; }.motif-row { display: grid; grid-template-columns: 90px 1fr 70px; gap: 8px; align-items: center; border-bottom: 1px solid #eee; padding: 8px 0; }.motif-label { color: #3a6ea5; font-weight: 600; }.motif-sequence { font-family: monospace; letter-spacing: 1px; }.motif-meta { text-align: right; color: #6c757d; font-size: 12px; }
@media (max-width: 768px) { .panel-heading { align-items: flex-start; flex-direction: column; }.annotation-grid { grid-template-columns: 1fr; }.download-actions { display: flex; flex-wrap: wrap; gap: 6px; } }
</style>
