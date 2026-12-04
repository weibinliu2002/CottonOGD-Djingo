<template>
  <div class="container mt-4">
    <h2 class="mb-4">{{ t('go_enrichment_analysis') }}</h2>
    
    <el-card class="mb-4">
      <template #header>
        <div class="card-header">
          <span>{{ t('go_enrichment_analysis') }}</span>
        </div>
      </template>
      
      <el-form @submit.prevent="handleSubmit" label-width="250px">
        <el-form-item label="Input gene list (one gene per line or space-separated)">
          <el-input
            type="textarea"
            :rows="10"
            v-model="geneList"
            placeholder="Please enter gene list"
          />
          <div class="mt-2">
            <el-button type="info" size="small" @click="fillExample">
              Load example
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
          <el-radio-group v-model="method">
            <el-radio-button value="ora">{{ t('method_ora') }}</el-radio-button>
            <el-radio-button value="gsea">{{ t('method_gsea') }}</el-radio-button>
          </el-radio-group>
        </el-form-item>

        <el-form-item :label="t('go_category')">
          <el-checkbox-group v-model="goCategory">
            <el-checkbox value="BP">{{ t('biological_process') }}</el-checkbox>
            <el-checkbox value="MF">{{ t('molecular_function') }}</el-checkbox>
            <el-checkbox value="CC">{{ t('cellular_component') }}</el-checkbox>
          </el-checkbox-group>
        </el-form-item>

        <el-form-item :label="t('custom_background')">
          <el-input
            type="textarea"
            :rows="3"
            v-model="background"
            :placeholder="t('custom_background_hint')"
          />
        </el-form-item>

        <el-form-item v-if="method === 'gsea'" :label="t('rank_scores')">
          <el-input
            type="textarea"
            :rows="6"
            v-model="rankScores"
            :placeholder="t('rank_scores_hint')"
          />
        </el-form-item>

        <el-form-item>
          <el-row :gutter="20">
            <el-col :span="12">
              <el-form-item label="P-value Threshold">
                <el-input
                  type="number"
                  v-model.number="pValue"
                  :min="0.0001"
                  :max="1"
                  :step="0.0001"
                  placeholder="P-value threshold"
                />
              </el-form-item>
            </el-col>
            <el-col :span="12">
              <el-form-item label="Q-value Threshold">
                <el-input
                  type="number"
                  v-model.number="qValue"
                  :min="0.0001"
                  :max="1"
                  :step="0.0001"
                  placeholder="Q-value threshold"
                />
              </el-form-item>
            </el-col>
          </el-row>
        </el-form-item>
        
        <el-form-item label="Results per page">
          <el-select
            v-model="perPage"
            placeholder="Results per page"
            style="width: 120px"
          >
            <el-option value="5" label="5" />
            <el-option value="10" label="10" />
            <el-option value="25" label="25" />
            <el-option value="50" label="50" />
          </el-select>
        </el-form-item>
        
        <el-form-item>
          <el-button type="primary" native-type="submit">
            <el-icon><Search /></el-icon>
            Submit Analysis
          </el-button>
        </el-form-item>
        
        <el-form-item>
          <el-alert
            v-if="error"
            type="error"
            :title="error"
            show-icon
          />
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
import { Search } from '@element-plus/icons-vue'
import { useEnrichmentStore } from '@/stores/modules/enrichment'
import { useGenomeSelector } from '@/composables/features/useGenomeBrowser'

const router = useRouter()
const route = useRoute()
const { t } = useI18n()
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

// 表单数据
const geneList = ref('')
const pValue = ref(0.05)
const qValue = ref(0.05)
const method = ref<'ora' | 'gsea'>('ora')
const goCategory = ref<string[]>(['BP', 'MF', 'CC'])
const background = ref('')
const rankScores = ref('')
const perPage = ref(10)
const error = ref('')

// 填充示例数据
const fillExample = () => {
  const exampleIDs = `Ghir_A01G000040.1
Ghir_A01G000060
Ghir_A01G000290.1
Ghir_A01G000120.2`
  geneList.value = exampleIDs
}

// 提交表单
const handleSubmit = async () => {
  error.value = ''
  
  // 验证表单
  if (!geneList.value.trim()) {
    error.value = 'Please enter gene list'
    return
  }
  
  if (!selectedGenome.value) {
    error.value = 'Please select genome'
    return
  }

  if (method.value === 'gsea' && !rankScores.value.trim()) {
    error.value = t('rank_scores_required')
    return
  }

  try {
    // 使用Pinia store存储数据
    enrichmentStore.geneList = geneList.value
    enrichmentStore.pValue = pValue.value
    enrichmentStore.qValue = qValue.value
    enrichmentStore.method = method.value
    enrichmentStore.goCategory = goCategory.value
    enrichmentStore.background = background.value
    enrichmentStore.rankScores = rankScores.value
    enrichmentStore.selectedGenome = selectedGenome.value
    
    // 跳转到结果页面
    router.push({
      name: 'goEnrichmentResults'
    })
  } catch (err) {
    error.value = 'Submission failed, please try again'
    console.error('Submission failed:', err)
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

.card-header {
  font-size: 16px;
  font-weight: 500;
}
</style>