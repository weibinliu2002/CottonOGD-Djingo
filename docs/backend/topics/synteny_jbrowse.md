# 棉花组学数据库：共线性页面 JBrowse2 联动与块/基因表格实现（功能交接文档）

> 2026-12-01 状态：文中 `/synteny/<pair>/work/<file>` 静态文件路由已实现
> （`backend/CottonOGD/api/files/static_views.py`，nginx 片段见
> `backend/scripts/nginx_synteny_location.snippet`）；表格数据接口的 v1 路径见
> `docs/backend/api/endpoints.md` 的 synteny 段。

## 1. 目标概述
- 在共线性分析页面集成 JBrowse2 浏览器，支持两个基因组或指定区间的共线性可视化（Synteny Anchors）。
- 实现区间、基因检索与 JBrowse2、共线性块/基因表格的联动展示。
- 坚持“优先复用项目现有 JBrowse2 组件，参数驱动响应式更新”，保证升级通用性和可维护性。

---

## 2. JBrowse2 后端文件/接口对接说明
- 数据根目录示例：`/synteny/<source_id_to_target_id>/work/`
  - 主要文件：`*.anchors` / `*.anchors.simple` / `*.anchors.new` / `*.bed` / `*.gff`
  - figures/ 下为三张 base64 PNG 图片，可在页面展示
- **JBrowse2 Track 配置**
  - anchors 数据为全量，一次加载全部，由 JBrowse2/前端自动根据 region/区间动态渲染，不做服务端精裁。
  - 配置示例：
    ```js
    {
      type: 'SyntenyTrack',
      name: `Synteny ${sourceGenome}→${targetGenome}`,
      url: `/synteny/${sourceGenome}_to_${targetGenome}/work/${sourceGenome.replace(/\./g, '_')}.${targetGenome.replace(/\./g, '_')}.anchors.simple`,
      // format 或其他 config 按需设置
    }
    ```
  - 注意：后端文件路由为 `GET /synteny/<source_id_to_target_id>/work/<filename>`，**文件名中源/目标 id 里的点必须替换为下划线**（例如 `G_hirsutumAD1_TM-1_ZJU_v1_1T2T.G_hirsutumAD1_N206_CRI_v1.anchors.simple`），pair 目录名为 `{source_id}_to_{target_id}`。vite 已配置 `^/synteny` 代理到后端。

---

## 3. 前端整体实现策略
- 页面数据流：检索/切换 source/target/区间/基因 → 计算 activeRegion → JBrowse2 Track/props → 动态自动联动
- 表格部分用 `el-table` 展示 synteny.json.blocks 或 microsynteny 块，支持前端筛选
- 区间参数变化时无需重拉 anchors，直接 props 更新触发 JBrowse2 前端视图刷新
- 若数据量极大影响体验，未来可升级为后端裁片/分页，但现阶段已满足主流需求、性能足够

---

## 4. 关键代码片段

### (A) JBrowse2 区块动态嵌入（Vue3 setup，复用现有组件）
```vue
<JBrowse2
  :assembly="sourceGenome"
  :secondary-assembly="targetGenome"
  :region="activeRegion"
  :tracks="jbrowseTracks"
  :key="jbrowseSessionKey"
  style="height:520px"
/>
```
```ts
const jbrowseTracks = computed(() => [
  {
    type: 'SyntenyTrack',
    name: 'JCVI Anchors',
    url: `/synteny/${sourceGenome.value}_to_${targetGenome.value}/work/${sourceGenome.value}.${targetGenome.value}.anchors.simple`,
  }
  // 可补其他track，如ref、gff、bed
])
const activeRegion = computed(() => /* 用户筛选区间/基因切换时自动变化 */)
const jbrowseSessionKey = computed(() => `${sourceGenome.value}_${targetGenome.value}_${activeRegion.value}`)
```

### (B) 共线性块/基因表格联动
```vue
<el-table :data="filteredBlocks" stripe>
  <el-table-column prop="block_id" label="Block" width="120"/>
  <el-table-column prop="source_genes" label="Source Genes" />
  <el-table-column prop="target_genes" label="Target Genes" />
  <!-- 其他字段可补全 -->
</el-table>
```
```ts
const filteredBlocks = computed(() => {
  // 按 activeRegion 或 geneId 前端筛选 blocks
  return blocks.value.filter(b => matchesActiveRegionOrGene(b, ...))
})
```

---

## 5. 工作流说明与维护建议
- 任何“区间/基因检索、切换”都只需更新状态绑定变量
  - JBrowse2 用 region/track/assembly props 响应式驱动，无需手动刷新/销毁
  - 块/基因表格直接对 blocks 做前端切片显示
- 后端如未来支持 anchors/block 按区间接口，可将 track url 切换为区间裁剪文件，但主流场景无须提前优化
- 表结构支持自动分页/筛选，可用 Element Plus 默认配置

---

## 6. 重要约束说明
- JBrowse2 anchors/simple/blocks 文件为全量，前端负责渲染区间，无需向后端申请分段，仅需路径、参数规范
- 若 anchors 体积增长致页面卡顿，再评估后端分割/裁片/分页导出；当前架构支撑百兆级别体验无明显瓶颈

---

**本交接文档随项目代码一并交付。如需界面样式美化、参数适配二次开发，请同步约定需求。**

作者：Claude Code 自动生成
归档时间：2026-11-15
