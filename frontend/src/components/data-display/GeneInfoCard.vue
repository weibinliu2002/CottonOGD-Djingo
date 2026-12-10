<script setup>
import { computed, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useFamilyStore } from '@/stores/modules/family'

const { t } = useI18n()
const familyStore = useFamilyStore()

const props = defineProps({
  geneData: {
    type: Object,
    required: true
  },
  title: {
    type: String,
    default: 'gene_overview'
  },
  showBasicInfoTable: {
    type: Boolean,
    default: true
  },
  // 传入该基因的所有来源注释（annotations.value 的原始对象，key=sourceType -> rows）
  extraAnnotations: {
    type: Object,
    default: () => ({})
  }
})

// 基本信息列表（已有）
const basicInfoList = computed(() => {
  if (!props.geneData) return []
  return [
    { label: 'gene_id', value: props.geneData.IDs },
    { label: 'chromosome', value: props.geneData.seqid || 'N/A' },
    { label: 'start_position', value: props.geneData.start || 'N/A' },
    { label: 'end_position', value: props.geneData.end || 'N/A' },
    { label: 'strand', value: props.geneData.strand || 'N/A' }
  ]
})

// === 基因家族（TF / TR / PK 等） ===
// 基因所属家族横跨 TF / TR / kinase 三类库，需三类都查；geneFamilyIndex 按基因组缓存三类数据
const matchedFamily = computed(() => {
  const geneId = props.geneData?.IDs || ''
  if (!geneId) return ''
  return familyStore.geneFamilyOf(geneId)
})

// 基因数据就绪后，按基因组拉取三类家族（已缓存则不再请求）
watch(
  () => props.geneData?.genome_id || '',
  (genome) => {
    if (genome) familyStore.ensureGeneFamilyIndex(genome)
  },
  { immediate: true }
)

// === 蛋白最终描述 ===
// 层级：1) InterProScan interpro_desc/dict_description
//       2) eggNOG dict_description/annotation
//       3) UniProt dict_description/annotation
const proteinDescText = computed(() => {
  const allRows = Object.values(props.extraAnnotations || {}).flat()
  if (!allRows.length) return ''
  // 同一来源可能有多行（如 InterProScan 命中多个库/区间），取第一个非空描述字段
  const pick = (source, fields) => {
    const rows = allRows.filter((r) => (r.sourceType || '').toLowerCase() === source)
    for (const row of rows) {
      for (const field of fields) {
        const value = row[field]
        if (value != null && String(value).trim()) return String(value).trim()
      }
    }
    return ''
  }
  return (
    pick('interproscan', ['interpro_desc', 'dict_description']) ||
    pick('eggnog', ['dict_description', 'Description', 'annotation']) ||
    pick('uniprot', ['dict_description', 'annotation']) ||
    ''
  )
})
</script>

<template>
  <el-card class="overview-card">
    <template #header>
      <div class="card-header">
        <h2>{{ t(title) }}</h2>
        <div class="gene-id-badge" v-if="geneData.IDs">
          <el-tag type="primary" size="large">{{ geneData.IDs }}</el-tag>
        </div>
      </div>
    </template>
    <div class="overview-content">
      <!-- 关键信息卡片 -->
      <div class="key-info-cards">
        <div class="info-card">
          <div class="info-icon">
            <i class="fas fa-chromosome"></i>
          </div>
          <div class="info-content">
            <div class="info-label">{{ t('chromosome') }}</div>
            <div class="info-value">{{ geneData.seqid || 'N/A' }}</div>
          </div>
        </div>
        <div class="info-card">
          <div class="info-icon">
            <i class="fas fa-map-marker-alt"></i>
          </div>
          <div class="info-content">
            <div class="info-label">{{ t('location') }}</div>
            <div class="info-value">{{ geneData.start }} - {{ geneData.end }}</div>
          </div>
        </div>
        <div class="info-card">
          <div class="info-icon">
            <i class="fas fa-arrows-alt-h"></i>
          </div>
          <div class="info-content">
            <div class="info-label">{{ t('strand') }}</div>
            <div class="info-value">{{ geneData.strand || 'N/A' }}</div>
          </div>
        </div>
        <div class="info-card">
          <div class="info-icon">
            <i class="fas fa-transcript"></i>
          </div>
          <div class="info-content">
            <div class="info-label">{{ t('transcripts') }}</div>
            <div class="info-value">{{ geneData.mrna_transcripts?.length || 0 }}</div>
          </div>
        </div>
      </div>

      <!-- 基因家族与蛋白描述：与上方 key-value 信息卡片一致的布局 -->
      <div class="key-info-cards extra-info-cards">
        <div class="info-card">
          <div class="info-icon">
            <i class="fas fa-sitemap"></i>
          </div>
          <div class="info-content">
            <div class="info-label">{{ t('gene_family') }}</div>
            <div class="info-value">{{ matchedFamily || '—' }}</div>
          </div>
        </div>
        <div class="info-card info-card-wide">
          <div class="info-icon">
            <i class="fas fa-file-alt"></i>
          </div>
          <div class="info-content">
            <div class="info-label">{{ t('protein_description') }}</div>
            <div class="info-value">{{ proteinDescText || '—' }}</div>
          </div>
        </div>
      </div>

      <!-- 基本信息表格 -->
      <!--<div class="basic-info-section" v-if="showBasicInfoTable">
        <h3 class="section-title">{{ t('basic_information') }}</h3>
        <el-table :data="basicInfoList" border class="basic-info-table">
          <el-table-column prop="label" label="Attribute" width="180" align="center" />
          <el-table-column prop="value" label="Value" />
        </el-table>
      </div>-->
    </div>
  </el-card>
</template>

<style scoped>
.overview-card {
  margin-bottom: 20px;
}

.card-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.card-header h2 {
  font-size: 18px;
  margin: 0;
}

.key-info-cards {
  display: flex;
  flex-wrap: wrap;
  gap: 20px;
  margin-bottom: 20px;
}

.info-card {
  display: flex;
  align-items: center;
  gap: 10px;
  background-color: #f8f9fa;
  padding: 15px;
  border-radius: 8px;
  min-width: 200px;
  flex: 1;
}

.info-icon {
  font-size: 24px;
  color: #3a6ea5;
}

.info-content {
  flex: 1;
}

.info-label {
  font-size: 14px;
  color: #6c757d;
  margin-bottom: 4px;
}

.info-value {
  font-size: 16px;
  font-weight: 500;
  color: #343a40;
}

/* 家族与描述追加在同一套 key-value 卡片网格 */
.extra-info-cards {
  margin-top: 0;
}

.info-card-wide {
  flex: 2 1 360px;
}
</style>