<template>
  <div class="container mt-4">
    <h2>{{ t('kegg_pathway_enrichment_analysis') }}</h2>
    
    <el-card class="mb-4">
      <template #header>
        <div class="card-header">
          <span>{{ t('kegg_pathway_enrichment_analysis') }}</span>
        </div>
      </template>
      
      <el-form @submit.prevent="submitForm" label-width="250px">
        <el-form-item :label="t('input_gene_ids_one_per_line_or_separated_by_spaces_commas')">
          <el-input
            type="textarea"
            :rows="10"
            v-model="geneList"
            :placeholder="t('please_enter_gene_ids_here')"
            :disabled="isLoading"
          />
          <div class="mt-2">
            <el-button 
              type="info" 
              size="small" 
              @click="fillExample"
              :disabled="isLoading"
            >
              {{ t('load_example') }}
            </el-button>
          </div>
        </el-form-item>

        <el-form-item :label="t('select_genome')">
          <el-select
            v-model="selectedGenome"
            :placeholder="t('select_genome')"
            style="width: 100%"
            :loading="genomeLoading"
            filterable
          >
            <el-option
              v-for="genome in genomeOptions"
              :key="genome.value"
              :label="genome.label"
              :value="genome.value"
            />
          </el-select>
        </el-form-item>
        
        <el-form-item :label="t('enrichment_method')">
          <el-radio-group v-model="method" :disabled="isLoading">
            <el-radio-button value="ora">{{ t('method_ora') }}</el-radio-button>
            <el-radio-button value="gsea">{{ t('method_gsea') }}</el-radio-button>
          </el-radio-group>
        </el-form-item>

        <el-form-item :label="t('custom_background')">
          <el-input
            type="textarea"
            :rows="3"
            v-model="background"
            :placeholder="t('custom_background_hint')"
            :disabled="isLoading"
          />
        </el-form-item>

        <el-form-item v-if="method === 'gsea'" :label="t('rank_scores')">
          <el-input
            type="textarea"
            :rows="6"
            v-model="rankScores"
            :placeholder="t('rank_scores_hint')"
            :disabled="isLoading"
          />
        </el-form-item>

        <el-form-item>
          <el-row :gutter="20">
            <el-col :span="12">
              <el-form-item :label="t('p_value_threshold')">
                <el-input
                  type="number"
                  v-model.number="pValueThreshold"
                  :min="0"
                  :max="1"
                  :step="0.001"
                  :placeholder="t('p_value_threshold')"
                  :disabled="isLoading"
                />
              </el-form-item>
            </el-col>
            <el-col :span="12">
              <el-form-item :label="t('q_value_threshold')">
                <el-input
                  type="number"
                  v-model.number="qValueThreshold"
                  :min="0"
                  :max="1"
                  :step="0.001"
                  :placeholder="t('q_value_threshold')"
                  :disabled="isLoading"
                />
              </el-form-item>
            </el-col>
          </el-row>
        </el-form-item>
        
        <el-form-item>
          <div class="d-flex justify-content-end">
            <el-button 
              type="primary" 
              native-type="submit"
              :loading="isLoading"
            >
              {{ t('submit') }}
            </el-button>
          </div>
        </el-form-item>
      </el-form>
    </el-card>
    
    <!-- 回到顶部 -->
    <el-backtop :right="40" :bottom="40" />
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { ElMessage } from 'element-plus'
import { useEnrichmentStore } from '@/stores/modules/enrichment'
import { useGenomeSelector } from '@/composables/features/useGenomeBrowser'

const { t } = useI18n()
const geneList = ref('')
const pValueThreshold = ref(0.05)
const qValueThreshold = ref(0.05)
const method = ref<'ora' | 'gsea'>('ora')
const background = ref('')
const rankScores = ref('')
const isLoading = ref(false)
const router = useRouter()
const route = useRoute()
const enrichmentStore = useEnrichmentStore()

// 基因组选择
const { genomeOptions, genomeLoading, ensureGenomesLoaded, pickDefaultGenome, allGenomes } = useGenomeSelector()
const selectedGenome = ref('')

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

const fillExample = () => {
  const exampleIDs = `Ghir_A01G000040.1
Ghir_A01G000060
Ghir_A01G000290.1
Ghir_A01G000120.2`;
  geneList.value = exampleIDs;
}

const submitForm = async () => {
  if (!geneList.value.trim()) {
    ElMessage.error(t('please_enter_gene_ids'));
    return;
  }

  if (!selectedGenome.value) {
    ElMessage.error(t('please_select_genome'));
    return;
  }

  if (pValueThreshold.value < 0 || pValueThreshold.value > 1) {
    ElMessage.error(t('p_value_threshold_must_be_between_0_and_1'));
    return;
  }

  if (qValueThreshold.value < 0 || qValueThreshold.value > 1) {
    ElMessage.error(t('q_value_threshold_must_be_between_0_and_1'));
    return;
  }

  if (method.value === 'gsea' && !rankScores.value.trim()) {
    ElMessage.error(t('rank_scores_required'));
    return;
  }

  isLoading.value = true
  try {
    // 使用Pinia store存储数据
    enrichmentStore.geneList = geneList.value
    enrichmentStore.pValue = pValueThreshold.value
    enrichmentStore.qValue = qValueThreshold.value
    enrichmentStore.method = method.value
    enrichmentStore.background = background.value
    enrichmentStore.rankScores = rankScores.value
    enrichmentStore.selectedGenome = selectedGenome.value
    
    // 跳转到结果页面
    router.push({
      name: 'KeggEnrichmentResults'
    })
  } catch (error: any) {
    ElMessage.error(t('error') + ': ' + (error.message || 'Unknown error'));
  } finally {
    isLoading.value = false
  }
}
</script>

<style scoped>
/* 铺满页面：全局 .container 已限制 100% 宽度 */
/* 容器宽度移除（全局 .container 已覆盖） */

.mt-4 {
  margin-top: 1.5rem;
}

.mb-4 {
  margin-bottom: 1.5rem;
}

.mt-2 {
  margin-top: 0.5rem;
}

.d-flex {
  display: flex;
}

.justify-content-end {
  justify-content: flex-end;
}

.card-header {
  font-size: 16px;
  font-weight: 500;
}
</style>