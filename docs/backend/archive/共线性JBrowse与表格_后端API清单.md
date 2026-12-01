# 共线性 JBrowse + 块/基因表格 · 后端 API 清单

> **归档说明（2026-12-01）**：文中 `/CottonOGD_api/genome_synteny/`、`/microsynteny/`
> 等旧端点已迁移为 v1 `/CottonOGD_api/api/v1/synteny/{genome,micro,block,pairs}/`。
> 当前接口以 `docs/backend/api/endpoints.md` 的 synteny 段为准；本文仅供历史对照。


> 面向后端对接开发，前端仅负责调用已提供能力，本清单列出前端需求对应的后端文件/接口、必要参数与验收点。
> 编写时间：2026-11-15；状态：前端已实现调用，缺项需后端补齐。

---

## 1. 需求范围（前端侧）

1. **JBrowse 共线性展示**：在共线性分析页内嵌 JBrowse2，展示两个基因组的共线性 anchors（默认全基因组，区间/基因检索时按 loc 自动定位）。
2. **区间/基因检索的块与基因表格**：按区间/基因检索，展示命中的共线性块（block）及其两侧基因列表。

---

## 2. JBrowse 数据与接口要求（核心）

### 2.1 JBrowse 静态数据文件
前端通过 URL 加载 JBrowse2 静态页与数据，`vite.config.js` 已配置 `^/assets/jbrowse` 代理到后端、`^/jbrowse` 代理到后端。要求后端提供：

| 数据/路径 | 说明 | 前端用法 |
|---|---|---|
| `/assets/jbrowse/index.html` | JBrowse2 主入口静态页 | 页面直接加载 |
| `/assets/jbrowse/data/<genome>/config.json` | 单个基因组的 JBrowse config（含 assemblies、tracks 配置） | 共线性页同时加载源/目标两个基因组的 config |
| `/data/genome/<genome>/<genome>.genome.fa.gz` + `.fai` | 基因组序列与索引，供 JBrowse 加载 | 已由现有 `buildGenomeDataPaths` 使用 |
| `/jbrowse/large/<genome>/<genome>.gff.gz` + `.tbi` | 基因注释 GFF 与索引 | JBrowse tracks 中 GFF track 引用 |
| `/synteny/<source_id_to_target_id>/work/*.anchors(.simple)` | 共线性 anchors 文件（JCVI 标准格式），文件名中源/目标 id 的点需替换为下划线（如 `G_hirsutumAD1_TM-1_ZJU_v1_1T2T.G_hirsutumAD1_N206_CRI_v1.anchors.simple`） | JBrowse SyntenyTrack 数据源 |
| `/synteny/<source_id_to_target_id>/work/synteny.json` | 共线性预计算结果（含 blocks 与 sankey） | 表格展示块/基因数据源 |

**验收点**：
- 每个基因组对都能找到同名 config.json，且 config 中 assemblies 包含该基因组、tracks 可正常加载。
- anchors 文件路径 `work/` 下的 `*.anchors`、`*.anchors.simple` 可直接被 JBrowse 读取（文件格式符合 JBrowse MCScan 适配器要求）。

### 2.2 JBrowse 2 配置/Track 要求
JBrowse2 的 SyntenyTrack 需要一个适配器读取 anchors 数据，要求后端在 config.json 中提供对应的 track 配置，或后端可输出对应 synteny track 配置：

```jsonc
// config.json 中 track 示例（格式按 JBrowse2 官方 SyntenyTrack + MCScan 适配器要求）
"tracks": {
  "pairwiseSynteny": {
    "type": "SyntenyTrack",
    "trackId": "synteny",
    "name": "JCVI Anchors",
    "assemblyNames": ["<source_genome>", "<target_genome>"],
    "adapter": {
      "type": "MCScanSimpleAnchorsAdapter",
      // 或 PairwiseIndexedPAFAdapter，按 anchors 实际格式选择
      "uri": "<source>_<target>.anchors.simple"
    }
  }
}
```

- `assemblyNames` 的顺序必须与后端 anchors 文件列顺序一致（源在前、目标在后），否则 JBrowse 会画反。
- 若 anchors 是 tabix 索引的 PAF，可配置 `PairwiseIndexedPAFAdapter`（uri 自动解析 .tbi 索引）；普通 MCScan simple anchors 用 `MCScanSimpleAnchorsAdapter`。

**验收点**：
- 以 `G.hirsutumAD1_TM-1_HAU_v1.1 → G.hirsutumAD1_TM-1_ZJU_v1.1T2T` 为例，配置示例的 track 能正常启动 Linear Synteny view。
- config.json 中已部署的 track 与前端 `tracks` 参数一致，无需额外接口。

---

## 3. 区间定位能力（前端已用 URL loc 参数实现）

前端通过 `?loc=<chr>:<start>-<end>` 参数让 JBrowse 定位到指定区间，`loc` 支持：
- 整染色体：`<chr>`
- 区间：`<chr>:<start>-<end>`（支持千分位逗号、单位后缀 k/M/G）

**验收点**：
- 后端 JBrowse 静态页能正确解析 `loc` 参数并跳转/定位视图，无需后端额外区间接口。

---

## 4. 块/基因表格数据源（优先复用现有接口，无需新增）

前端块与基因表格的数据已由现有共线性 API 提供，可直接使用：

| 用途 | 接口 | 参数 | 前端消费字段 |
|---|---|---|---|
| 染色体级共线性 blocks（含全量 blocks） | `POST /CottonOGD_api/genome_synteny/` | `source`、`target`、`include_blocks=true` | `data.blocks`：`block_id`、`source_genes`、`target_genes` |
| 基因级微共线性块/基因 | `POST /CottonOGD_api/microsynteny/` | `source`、`target`、`gene_ids` | `data.tracks.source/target`：`block_id`、`chr`、`start/end`、`order` |

### 4.1 已满足、无需后端改动
- 全量 blocks 可通过 `include_blocks=true` 获取，前端按区间筛选并渲染表格（前端已实现）。
- 基因级块与基因已通过 `microsynteny` 返回，前端聚合为表格行（前端已实现）。

---

## 5. 可选增强（仅当大区间/数据量过大导致性能不足时考虑新增）

以下为**可选**需求，当前实现不依赖，若实测性能不达标再由后端补充：

1. **区间内 block 精裁接口**
   - 输入：`source`、`target`、`chr`、`start`、`end`
   - 输出：该区间内涉及的 `block_id` + 两侧基因列表
   - 原因：当前全量 blocks（约 4.3 MiB）需前端拉取后本地筛选，大区间或多次切换时响应慢
   - 建议格式：`{ source, target, chr, start, end }` → `{ blocks: [{ block_id, source_genes, target_genes }] }`

2. **块/基因表格分页接口**
   - 输入：`source`、`target`、`chr`、`start`、`end`、`page`、`pageSize`
   - 输出：分页的块与基因列表
   - 原因：全量块数量大时表格可加载过久

---

## 6. 不改动项（范围边界）

- 不修改 `synteny.json` 生成管线（已有 jcvi 预计算产出，符合 JBrowse/表格数据要求）。
- 不新增基因组数据文件（仅复用已存在的 genome/synteny 文件）。
- 不修改现有 genome_synteny / microsynteny / geneid_summary 接口（现有契约已满足前端表格与 JBrowse 展示需求）。

---

## 7. 验收清单（后端侧）

- [ ] `/assets/jbrowse/index.html`、各 genome `config.json`、`/data/genome/*`、`/jbrowse/large/*`、`/data/synteny/*` 路径均可用。
- [ ] synteny track（SyntenyTrack + MCScan adapter）配置可启动 Linear Synteny view。
- [ ] `loc` 参数（整染色体/区间）可被 JBrowse 解析定位。
- [ ] `genome_synteny(include_blocks=true)`、`microsynteny` 返回的块与基因字段可用于前端表格。
- [ ] （可选）按需补充区间精裁/分页接口（当前非必需）。
