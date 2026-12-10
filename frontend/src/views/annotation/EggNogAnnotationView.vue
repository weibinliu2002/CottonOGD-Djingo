<template>
  <div class="container mt-4">
    <h2 class="mb-4">{{ t('eggnog_annotation') }}</h2>

    <el-card class="mb-4">
      <template #header>
        <div class="card-header">
          <span>{{ t('eggnog_query') }}</span>
        </div>
      </template>

      <el-form @submit.prevent="handleQuery" label-width="180px">
        <el-form-item :label="t('eggnog_protein_id')" required>
          <el-input
            v-model="proteinId"
            placeholder="请输入蛋白 ID / 基因 ID（如 Ghir_A01G000100.1 或 Ghir_A01G000100）"
            @keyup.enter="handleQuery"
          />
        </el-form-item>

        <el-form-item>
          <el-button type="primary" native-type="submit">
            <el-icon><Search /></el-icon>
            {{ t('eggnog_query_action') }}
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
          <span>{{ t('eggnog_results') }}</span>
          <el-tag v-if="result.found" type="success" size="small">
            {{ t('records') }} {{ (result.annotations?.length ?? 0) }}
          </el-tag>
          <el-tag v-else type="warning" size="small">
            {{ result.missing_reason || 'NO_EGGNOG_ANNOTATION' }}
          </el-tag>
        </div>
      </template>

      <el-alert
        v-if="!result.found"
        type="warning"
        :title="t('eggnog_no_annotation')"
        show-icon
        class="mb-4"
      />

      <div v-else-if="result.annotations && result.annotations.length">
        <div class="meta-row mb-3">
          <el-tag size="small" type="info">gene_id: {{ result.gene_id || '-' }}</el-tag>
          <el-tag size="small" type="info" class="ml-2">db_id: {{ result.db_id ?? '-' }}</el-tag>
        </div>

        <!-- 每个 eggNOG OG 一行：id 来自 gene_annotation_v2，描述来自 SQLite 字典；可展开查看原始 extra -->
        <el-table :data="result.annotations" style="width: 100%">
          <el-table-column type="expand">
            <template #default="{ row }">
              <div class="extra-block">
                <div class="extra-title">{{ t('eggnog_extra_lists') }}</div>
                <pre class="raw-json">{{ pretty(row.extra) }}</pre>
              </div>
            </template>
          </el-table-column>
          <el-table-column prop="accession" label="eggNOG OG（accession）" width="180" />
          <el-table-column prop="name" label="Name（字典）" min-width="200">
            <template #default="{ row }">
              <span v-if="row.name">{{ row.name }}</span>
              <span v-else class="cell-empty">{{ t('value_empty') }}</span>
            </template>
          </el-table-column>
          <el-table-column prop="description" label="Description（字典）" min-width="320">
            <template #default="{ row }">
              <span v-if="row.description">{{ row.description }}</span>
              <span v-else class="cell-empty">{{ t('value_empty') }}</span>
            </template>
          </el-table-column>
          <el-table-column prop="evalue" label="evalue" width="140" sortable />
          <el-table-column prop="score" label="score" width="120" sortable />
        </el-table>
      </div>
    </el-card>

    <el-backtop :right="40" :bottom="40" />
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { Search } from '@element-plus/icons-vue'
import { getEggnogAnnotation } from '@/api'

const { t } = useI18n()

const proteinId = ref('')
const result = ref<Record<string, any> | null>(null)
const errorMessage = ref('')

function pretty(value: unknown): string {
  try {
    return JSON.stringify(value ?? {}, null, 2)
  } catch {
    return String(value ?? '')
  }
}

/** 查询 eggNOG 注释（id/证据来自 gene_annotation_v2，描述来自字典） */
const handleQuery = async () => {
  errorMessage.value = ''
  const input = proteinId.value.trim()
  if (!input) {
    errorMessage.value = t('protein_id_required')
    return
  }
  try {
    // 含 '.' 视为蛋白 ID（去版本后缀定位基因），否则视为基因 ID
    const params = input.includes('.') ? { protein_id: input } : { gene_id: input }
    result.value = await getEggnogAnnotation(params) as Record<string, any>
  } catch (e) {
    errorMessage.value = `${t('eggnog_query_failed')}：${(e as Error)?.message || ''}`
    result.value = null
  }
}
</script>

<style scoped>
.card-header {
  font-size: 16px;
  font-weight: 500;
  display: flex;
  align-items: center;
  gap: 12px;
}

.meta-row {
  display: flex;
  align-items: center;
}

.ml-2 {
  margin-left: 8px;
}

.cell-empty {
  color: #9ca3af;
  font-size: 13px;
}

.extra-block {
  padding: 8px 16px;
  background-color: #f9fafb;
  border-radius: 4px;
}

.extra-title {
  font-size: 13px;
  color: #4b5563;
  margin-bottom: 6px;
}

.raw-json {
  margin: 0;
  font-size: 12px;
  color: #4b5563;
  white-space: pre-wrap;
  word-break: break-all;
}
</style>
