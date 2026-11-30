<template>
  <div class="protein-structure-viewer">
    <!-- 工具栏 -->
    <div class="viewer-toolbar">
      <el-radio-group v-model="currentStyle" size="small" @change="updateStyle">
        <el-radio-button label="cartoon">Cartoon</el-radio-button>
        <el-radio-button label="stick">Stick</el-radio-button>
        <el-radio-button label="sphere">Sphere</el-radio-button>
        <el-radio-button label="line">Line</el-radio-button>
        <el-radio-button label="cross">Cross</el-radio-button>
      </el-radio-group>

      <el-radio-group v-model="currentColorScheme" size="small" @change="updateStyle" class="ml-2">
        <el-radio-button label="spectrum">Spectrum</el-radio-button>
        <el-radio-button label="element">Element</el-radio-button>
        <el-radio-button label="ss">Secondary</el-radio-button>
        <el-radio-button label="chain">Chain</el-radio-button>
      </el-radio-group>

      <el-button-group class="ml-2">
        <el-button size="small" :icon="Refresh" @click="resetView" title="Reset" />
        <el-button size="small" :type="spinning ? 'primary' : 'default'" @click="toggleSpin" title="Spin">
          <el-icon><RefreshRight /></el-icon>
        </el-button>
        <el-button size="small" @click="toggleBackground" title="Toggle Background">
          <el-icon><Moon /></el-icon>
        </el-button>
      </el-button-group>
    </div>

    <!-- 3D 渲染容器 -->
    <div class="viewer-container" v-loading="loading" element-loading-text="Loading structure...">
      <div ref="viewerEl" class="viewer-3d"></div>
      <div v-if="error" class="viewer-error">
        <el-alert :title="error" type="error" :closable="false" show-icon />
      </div>
    </div>

    <!-- PDB 信息 -->
    <div v-if="pdbInfo" class="viewer-info">
      <el-descriptions :column="3" border size="small">
        <el-descriptions-item label="PDB ID">{{ pdbInfo.pdb_id }}</el-descriptions-item>
        <el-descriptions-item label="Chain">{{ pdbInfo.chain || '-' }}</el-descriptions-item>
        <el-descriptions-item label="Description">{{ pdbInfo.description || '-' }}</el-descriptions-item>
        <el-descriptions-item label="Identity">{{ pdbInfo.identity ? (pdbInfo.identity * 100).toFixed(1) + '%' : '-' }}</el-descriptions-item>
        <el-descriptions-item label="E-value">{{ pdbInfo.evalue ? pdbInfo.evalue.toExponential(2) : '-' }}</el-descriptions-item>
        <el-descriptions-item label="Coverage">{{ pdbInfo.cov_q ? (pdbInfo.cov_q * 100).toFixed(1) + '%' : '-' }}</el-descriptions-item>
      </el-descriptions>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, onBeforeUnmount, watch } from 'vue'
import { Refresh, RefreshRight, Moon } from '@element-plus/icons-vue'
// 获取本地 3Dmol.js 的 URL
const local3DmolUrl = new URL('../../assets/js/3Dmol.js', import.meta.url).href

interface PdbHitInfo {
  pdb_id: string
  /** RCSB 原始 target 名（pdb_id_实体编号），用于映射实体编号 -> PDB 文件中的真实链字母 */
  raw_target?: string
  chain?: string
  description?: string
  evalue?: number
  identity?: number
  bitscore?: number
  cov_q?: number
  cov_t?: number
  rank?: number
}

/** RCSB Data API polymer_entity 端点返回的容器标识（官方文档：data.rcsb.org REST API） */
interface RcsbEntityChainInfo {
  /** 作者链（auth_asym_id） */
  auth_asym_ids?: string[]
  /** 标签链（label_asym_id） */
  label_asym_ids?: string[]
}

/** 实体编号 -> 真实链字母的映射结果（供 3Dmol 的 chain 选择使用） */
interface RcsbEntityChain {
  /** 映射得到的真实链字母（3Dmol chain 选择键） */
  chain?: string
  source?: 'auth_asym_ids' | 'label_asym_ids' | 'raw_chain'
  entry_id?: string
  entity_id?: string
}

const entityChainCache = new Map<string, RcsbEntityChain | null>()

/**
 * RCSB 原始 target 形如 "1CF7_4"：实体编号需映射为 PDB 文件中的真实链字母。
 * 后端 searcher 返回的 chain 字段是 polymer ENTITY 编号（如 "4"），直接传给 3Dmol 的
 * chain 选择无法命中任何原子，会导致显示全部链而不是该链。按 RCSB Data API 官方文档
 * （polymer_entity 端点返回 rcsb_polymer_entity_container_identifiers 的
 * auth_asym_ids / label_asym_ids）按 entry+entity 完成映射。
 * 映射失败或未就绪时回退使用原始 chain 值（此时 3Dmol 可能不命中，回退显示全部链）。
 */
function entityChainKey(pdbId: string, rawTarget?: string): string {
  return `${pdbId}|${rawTarget ?? ''}`
}

async function resolveEntityChain(pdbId: string, rawTarget?: string): Promise<RcsbEntityChain | null> {
  const key = entityChainKey(pdbId, rawTarget)
  const cached = entityChainCache.get(key)
  if (cached) return cached

  let chain: string | undefined
  let source: NonNullable<RcsbEntityChain['source']> = 'raw_chain'
  const entityId = (rawTarget ?? '').split('_').pop()?.trim() || ''
  // RCSB polymer_entity 端点的 URL 要求 entry id（即 PDB id），entity id 是第 2 段（polymer entity 编号）
  const entryId = pdbId.trim().toUpperCase()
  try {
    const url = `https://data.rcsb.org/rest/v1/core/polymer_entity/${encodeURIComponent(entryId)}/${entityId}`
    const resp = await fetch(url)
    if (resp.ok) {
      const body = (await resp.json()) as {
        rcsb_polymer_entity_container_identifiers?: RcsbEntityChainInfo
      } | null
      const identifiers = body?.rcsb_polymer_entity_container_identifiers
      if (identifiers?.auth_asym_ids?.length) {
        chain = identifiers.auth_asym_ids[0]
        source = 'auth_asym_ids'
      } else if (identifiers?.label_asym_ids?.length) {
        chain = identifiers.label_asym_ids[0]
        source = 'label_asym_ids'
      } else if (entityId) {
        chain = entityId
        source = 'raw_chain'
      }
    }
  } catch (e) {
    console.warn(
      'RCSB entity -> chain mapping failed, fallback to raw chain:',
      pdbId,
      rawTarget,
      e,
    )
  }

  const result: RcsbEntityChain | null = {
    chain: chain ?? undefined,
    source,
    entry_id: entryId,
    entity_id: entityId || undefined,
  }
  entityChainCache.set(key, result)
  return result
}

/** 从 RCSB 原始 target（pdb_id_实体编号）中取出实体编号 */
function entityIdFromRawTarget(rawTarget?: string): string {
  if (!rawTarget) return ''
  const parts = rawTarget.split('_')
  return parts[parts.length - 1]?.trim() || ''
}

/** 把调用方给出的链（polymer ENTITY 编号或真实链字母）解析为 3Dmol 可用的真实链字母 */
async function resolveTargetChain(): Promise<string | undefined | null> {
  // 优先按 RCSB Data API 官方文档映射实体编号 -> 真实链（auth_asym_ids / label_asym_ids）
  const entityId = entityIdFromRawTarget(props.entityTarget)
  if (entityId && entityId !== props.chain?.trim()) {
    const mapped = await resolveEntityChain(props.pdbId, props.entityTarget)
    if (mapped?.chain) {
      resolvedTargetChain.value = mapped.chain.toUpperCase()
      return mapped.chain.toUpperCase()
    }
  }
  // 未做映射（或映射失败）时使用调用方给出的原始链值
  const rawChain = props.chain?.trim() || (props.hitInfo?.raw_target ? props.hitInfo.chain?.trim() : undefined)
  if (rawChain) {
    resolvedTargetChain.value = rawChain.toUpperCase()
    return rawChain.toUpperCase()
  }
  resolvedTargetChain.value = undefined
  return undefined
}

const props = defineProps<{
  pdbId: string
  /** 调用方给出的链（原始值，通常是 RCSB polymer ENTITY 编号）；缺失时由 entityTarget 映射得到 */
  chain?: string
  /** RCSB 原始 target（pdb_id_实体编号），用于映射实体编号 -> PDB 文件中的真实链字母 */
  entityTarget?: string
  hitInfo?: PdbHitInfo
}>()

const viewerEl = ref<HTMLElement>()
const loading = ref(false)
const error = ref('')
const currentStyle = ref('cartoon')
const currentColorScheme = ref('chain')
const spinning = ref(false)
const darkBackground = ref(false)
const pdbInfo = ref<PdbHitInfo | null>(null)
/** 已映射得到的真实链字母（实体编号 -> 3Dmol 可用的链键） */
const resolvedTargetChain = ref<string | undefined>(undefined)

let viewer: any = null
let $3Dmol: any = null
let scriptLoaded = false

/** 动态加载 3Dmol.js（优先本地，其次 CDN） */
async function load3DmolScript(): Promise<void> {
  if (scriptLoaded && (window as any).$3Dmol) {
    $3Dmol = (window as any).$3Dmol
    return
  }

  // 1. 优先从本地 assets 加载（用 script 标签方式，避免 UMD 兼容问题）
  try {
    await loadScript(local3DmolUrl, 'local-3dmol')
    if ((window as any).$3Dmol) {
      $3Dmol = (window as any).$3Dmol
      scriptLoaded = true
      return
    }
  } catch (e) {
    console.warn('Local 3Dmol.js load failed, trying CDN:', e)
  }

  // 2. 从 CDN 加载
  try {
    await loadScript('https://3Dmol.org/build/3Dmol-min.js', 'cdn-3dmol')
    if ((window as any).$3Dmol) {
      $3Dmol = (window as any).$3Dmol
      scriptLoaded = true
      return
    }
  } catch (e) {
    throw new Error('Failed to load 3Dmol.js from both local and CDN')
  }
}

/** 通过 script 标签加载 JS */
function loadScript(src: string, id: string): Promise<void> {
  return new Promise((resolve, reject) => {
    if (document.getElementById(id)) {
      resolve()
      return
    }
    const script = document.createElement('script')
    script.id = id
    script.src = src
    script.async = true
    script.onload = () => resolve()
    script.onerror = () => reject(new Error(`Failed to load script: ${src}`))
    document.head.appendChild(script)
  })
}

/** 从 RCSB 获取 PDB 数据 */
async function fetchPdbData(pdbId: string): Promise<string> {
  const url = `https://files.rcsb.org/download/${pdbId.toUpperCase()}.pdb`
  const resp = await fetch(url)
  if (!resp.ok) {
    throw new Error(`PDB ${pdbId} not found (HTTP ${resp.status})`)
  }
  return resp.text()
}

/** 构建 3Dmol 样式对象 */
function buildStyleObject(): any {
  const style = currentStyle.value
  const scheme = currentColorScheme.value

  if (style === 'cartoon') {
    if (scheme === 'spectrum') return { cartoon: { color: 'spectrum' } }
    if (scheme === 'element') return { cartoon: { colorscheme: 'greenCarbon' } }
    if (scheme === 'ss') return { cartoon: { color: 'secondaryStructure' } }
    if (scheme === 'chain') return { cartoon: { colorscheme: 'chain' } }
  }
  if (style === 'stick') {
    if (scheme === 'spectrum') return { stick: { colorscheme: 'redCarbon' } }
    if (scheme === 'element') return { stick: {} }
    if (scheme === 'ss') return { stick: { color: 'secondaryStructure' } }
    if (scheme === 'chain') return { stick: { colorscheme: 'chain' } }
  }
  if (style === 'sphere') {
    if (scheme === 'spectrum') return { sphere: { colorscheme: 'redCarbon' } }
    if (scheme === 'element') return { sphere: {} }
    if (scheme === 'ss') return { sphere: { color: 'secondaryStructure' } }
    if (scheme === 'chain') return { sphere: { colorscheme: 'chain' } }
  }
  if (style === 'line') {
    return { line: {} }
  }
  if (style === 'cross') {
    return { cross: {} }
  }
  return { cartoon: { color: 'spectrum' } }
}

/** 应用链筛选（如果指定了链） */
function getSelectionObject(): any {
  if (resolvedTargetChain.value) {
    return { chain: resolvedTargetChain.value.toUpperCase() }
  }
  return {}
}

/**
 * 应用样式：命中 chain 时只显示该链，其余链隐藏，
 * 避免整条 PDB 的所有链叠在一起看不出分离效果。
 */
function hasTargetChain(): boolean {
  if (!viewer) return false
  // 未指定任何链（既没有调用方 chain，也没有解析得到真实链）时不做单链筛选
  if (!props.chain && !resolvedTargetChain.value) return false
  return viewer.selectedAtoms(getSelectionObject()).length > 0
}

function applyStyles() {
  if (!viewer) return
  const styleObj = buildStyleObject()
  if (hasTargetChain()) {
    viewer.setStyle({}, { hidden: true })
    viewer.setStyle(getSelectionObject(), styleObj)
  } else {
    // 未指定 chain 或该 PDB 中不存在该链时，回退为显示全部链
    viewer.setStyle({}, styleObj)
  }
  viewer.render()
}

/** 缩放到当前链（没有 chain 时缩放到整个结构） */
function zoomToSelection() {
  if (!viewer) return
  if (hasTargetChain()) {
    viewer.zoomTo(getSelectionObject())
  } else {
    viewer.zoomTo()
  }
  viewer.render()
}

/** 初始化 viewer 并加载 PDB */
async function initViewer() {
  if (!viewerEl.value || !props.pdbId) return

  loading.value = true
  error.value = ''

  try {
    await load3DmolScript()

    // 清理旧 viewer
    if (viewer) {
      viewer.clear()
      viewer = null
    }
    if (viewerEl.value) {
      viewerEl.value.innerHTML = ''
    }

    // 创建 viewer
    const config = {
      backgroundColor: darkBackground.value ? '#1a1a2e' : '#f5f5f5',
      antialias: true,
    }
    viewer = $3Dmol.createViewer(viewerEl.value, config)

    // 解析实体编号 -> 真实链（RCSB Data API 映射），得到 3Dmol 可直接使用的 chain 键
    await resolveTargetChain()

    // 获取 PDB 数据
    const pdbData = await fetchPdbData(props.pdbId)

    // 添加模型
    viewer.addModel(pdbData, 'pdb')

    // 应用样式（命中链时只显示该链）
    applyStyles()
    zoomToSelection()

    // 更新信息
    pdbInfo.value = props.hitInfo || { pdb_id: props.pdbId, chain: props.chain }
  } catch (e: any) {
    error.value = e.message || 'Failed to load structure'
    console.error('3Dmol error:', e)
  } finally {
    loading.value = false
  }
}

/** 更新样式（不重新加载 PDB 数据） */
function updateStyle() {
  console.log('updateStyle called:', currentStyle.value, currentColorScheme.value)
  if (!viewer) return
  applyStyles()
}

/** 重置视图 */
function resetView() {
  if (!viewer) return
  zoomToSelection()
}

/** 切换旋转 */
function toggleSpin() {
  if (!viewer) return
  spinning.value = !spinning.value
  if (spinning.value) {
    viewer.spin('y', 1)
  } else {
    viewer.spin(false)
  }
}

/** 切换背景色 */
function toggleBackground() {
  darkBackground.value = !darkBackground.value
  if (viewer) {
    viewer.setBackgroundColor(darkBackground.value ? '#1a1a2e' : '#f5f5f5')
    viewer.render()
  }
}

/** 销毁 viewer */
function destroyViewer() {
  if (viewer) {
    viewer.spin(false)
    viewer.clear()
    viewer = null
  }
}

watch(() => props.pdbId, (newId) => {
  if (newId) {
    initViewer()
  }
})

watch(() => props.chain, async () => {
  if (viewer && props.pdbId) {
    // 链可能是 RCSB 实体编号，切换后需要重新解析并应用样式
    await resolveTargetChain()
    applyStyles()
    zoomToSelection()
  }
})

onMounted(() => {
  if (props.pdbId) {
    initViewer()
  }
})

onBeforeUnmount(() => {
  destroyViewer()
})
</script>

<style scoped>
.protein-structure-viewer {
  width: 100%;
}

.viewer-toolbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding: 8px 0;
}

.ml-2 {
  margin-left: 8px;
}

.viewer-container {
  position: relative;
  width: 100%;
  height: 500px;
  border: 1px solid var(--el-border-color);
  border-radius: 4px;
  overflow: hidden;
}

.viewer-3d {
  width: 100%;
  height: 100%;
}

.viewer-error {
  position: absolute;
  top: 50%;
  left: 50%;
  transform: translate(-50%, -50%);
  width: 80%;
  text-align: center;
}

.viewer-info {
  margin-top: 12px;
}
</style>
