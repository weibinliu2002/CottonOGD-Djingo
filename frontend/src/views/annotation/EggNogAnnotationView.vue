<template>
  <div class="container mt-4">
    <h2 class="mb-4">{{ t('eggnog_annotation') }}</h2>

    <el-card class="mb-4">
      <template #header>
        <div class="card-header">
          <span>{{ t('eggnog_query') }}</span>
        </div>
      </template>

      <el-form @submit.prevent="handleQuery" label-width="160px">
        <el-form-item :label="t('eggnog_protein_id')" required>
          <el-input
            v-model="proteinId"
            placeholder="请输入蛋白质 ID（query 或蛋白 ID）"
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

      <!-- 无注释状态 -->
      <el-alert
        v-if="!result.found"
        type="warning"
        :title="t('eggnog_no_annotation')"
        show-icon
        class="mb-4"
      />

      <!-- 21 列结果表（多值字段按拆分列表展示，原始连接串保留在 extra_lists） -->
      <div v-else-if="result.annotations && result.annotations.length" class="mb-4">
        <el-table
          :data="result.annotations"
          style="width: 100%"
          :row-class-name="(row: any) => 'eggnog-row'"
        >
          <el-table-column
            v-for="col in eggnogColumns"
            :key="col.key"
            :prop="col.key"
            :label="col.label"
            :width="col.width ?? undefined"
          >
            <template #default="{ row }">
              <div
                v-if="isMulti(row, col.key) || col.multiline"
                class="multiline-cell"
              >
                <div v-if="row[col.key]" class="cell-text">{{ row[col.key] }}</div>
                <div v-else class="cell-empty">{{ t('value_empty') }}</div>
              </div>
              <div v-else>
                <div v-if="row[col.key]" class="cell-text">{{ row[col.key] }}</div>
                <div v-else class="cell-empty">{{ t('value_empty') }}</div>
              </div>
            </template>
          </el-table-column>
        </el-table>
      </div>

      <!-- 原始多值连接串（extra_lists，保留原始数据） -->
      <div v-if="result.annotations && result.annotations.length" class="mt-4">
        <el-alert
          type="info"
          :title="t('eggnog_extra_lists')"
          show-icon
          class="mb-4"
        >
          <template #default>
            <pre class="raw-lists">{{ (result.annotations[0].extra_lists ?? {}) as Record<string, unknown> }}</pre>
          </template>
        </el-alert>
      </div>
    </el-card>

    <!-- 回到顶部 -->
    <el-backtop :right="40" :bottom="40" />
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { Search } from '@element-plus/icons-vue'
import { getEggnogAnnotation } from '@/api'

const { t } = useI18n()

// 查询参数
const proteinId = ref('')
const result = ref<Record<string, unknown> | null>(null)
const errorMessage = ref('')
const isLoading = ref(false)

/**
 * eggNOG 注释 21 列展示定义（对应后端 21 列原始字段 + 拆分列表字段）
 * multiline：多值字段拆分为列表展示时换行
 */
const eggnogColumns = [
  { key: 'protein_id', label: 'protein_id', width: 150 },
  { key: 'query', label: 'query（输入蛋白ID）', width: 180 },
  { key: 'seed_ortholog', label: 'seed_ortholog（种子直系同源）', width: 180 },
  { key: 'evalue', label: 'evalue（E-value）', width: 120, numeric: true },
  { key: 'score', label: 'score（打分）', width: 120, numeric: true },
  { key: 'eggnog_ogs', label: 'eggNOG_OGs（eggNOG OG）', width: 200 },
  { key: 'max_annot_lvl', label: 'max_annot_lvl', width: 140 },
  { key: 'COG_category', label: 'COG_category（COG分类）', width: 200 },
  { key: 'Description', label: 'Description（描述）', width: 320, multiline: true },
  { key: 'Preferred_name', label: 'Preferred_name（首选名）', width: 220, multiline: true },
  { key: 'GOs', label: 'GOs（GO注释，拆分列表）', width: 260, multiline: true },
  { key: 'EC', label: 'EC（EC注释，拆分列表）', width: 220, multiline: true },
  { key: 'KEGG_ko', label: 'KEGG_ko（KEGG KO，拆分列表）', width: 260, multiline: true },
  { key: 'KEGG_Pathway', label: 'KEGG_Pathway（KEGG通路，拆分列表）', width: 260, multiline: true },
  { key: 'KEGG_Module', label: 'KEGG_Module（KEGG模块，拆分列表）', width: 220, multiline: true },
  { key: 'KEGG_Reaction', label: 'KEGG_Reaction（KEGG反应，拆分列表）', width: 260, multiline: true },
  { key: 'KEGG_rclass', label: 'KEGG_rclass（KEGG rclass，拆分列表）', width: 220, multiline: true },
  { key: 'BRITE', label: 'BRITE（BRITE，拆分列表）', width: 160, multiline: true },
  { key: 'KEGG_TC', label: 'KEGG_TC（KEGG TC，拆分列表）', width: 160, multiline: true },
  { key: 'CAZy', label: 'CAZy（CAZy，拆分列表）', width: 160, multiline: true },
  { key: 'BiGG_Reaction', label: 'BiGG_Reaction（BiGG反应，拆分列表）', width: 220, multiline: true },
  { key: 'PFAMs', label: 'PFAMs（PFAM，拆分列表）', width: 220, multiline: true },
]

/** 多值字段（列表类型，拆分为拆分列表展示） */
function isMulti(row: Record<string, unknown>, key: string): boolean {
  if (!row || !row.extra_lists) return false
  const lists = row.extra_lists as Record<string, unknown>
  return !!lists[`${key}_list`]
}

/** 查询 eggNOG 注释 */
const handleQuery = async () => {
  errorMessage.value = ''
  if (!proteinId.value.trim()) {
    errorMessage.value = t('protein_id_required')
    return
  }
  isLoading.value = true
  try {
    result.value = await getEggnogAnnotation({
      protein_id: proteinId.value.trim(),
    })
  } catch (e) {
    errorMessage.value = t('eggnog_query_failed') + '：' + (e as Error)?.message || '查询失败'
    result.value = null
  } finally {
    isLoading.value = false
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

.cell-text {
  font-size: 13px;
  word-break: break-all;
}

.cell-empty {
  color: #9ca3af;
  font-size: 13px;
}

.multiline-cell {
  font-size: 12px;
  line-height: 1.6;
  max-height: 120px;
  overflow-y: auto;
  white-space: pre-wrap;
  background-color: #f9fafb;
  border-radius: 4px;
  padding: 4px 8px;
  margin: 2px 0;
}

.raw-lists {
  margin: 0;
  font-size: 12px;
  color: #4b5563;
  white-space: pre-wrap;
  word-break: break-all;
}

.eggnog-row {
  background-color: #fbfcfe;
}
</style>
