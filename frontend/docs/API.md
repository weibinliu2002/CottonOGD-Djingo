# CottonOGD 前端 API 接口文档

> 本文面向前端对接与后端实现，按「已有且已对接 / 已有但格式需微调 / 缺失需新开发」三类组织。
> 所有业务接口前缀均为 `/CottonOGD_api/`，开发环境经 Vite 代理到 `DJANGO_TARGET`，
> 生产环境由 Nginx 同源反代。
>
> 统一请求函数集中在 `src/api/index.ts`，页面不直接发请求。

---

## 0. 约定

### 0.1 统一响应格式（前端已封装，后端需对齐）

前端所有请求函数返回统一的 `ApiResult<T>`：

```ts
interface ApiResult<T = unknown> {
  /** 0 表示成功，非 0 表示失败 */
  code: number
  /** 提示信息；失败时为用户可读的错误原因 */
  message: string
  /** 业务数据 */
  data: T
}
```

- `code === 0` 视为成功，其余一律失败。
- 后端返回 Django/DRF 旧格式（如 `{status: 'success', data: {...}}` 或 `{error: '...'}`）时，
  由 `src/api/index.ts` 的适配层转换为上述格式，因此**现有旧接口无需一次性改造**即可继续工作。

### 0.2 mock 开关

后端尚未就绪的接口走 mock 分支，开关集中在 `src/api/index.ts`：

```ts
const MOCK_FLAGS = {
  news: true,               // 后端无 /CottonOGD_api/news/ 路由
  orthogroups: true,        // 后端无 orthogroup 相关路由，且 OrthoFinder 产物不存在
  geneExpression: true,     // 后端无 /CottonOGD_api/gene_expression/（GET）路由
  enrichmentResults: true,  // 后端无 go_enrichment_results / kegg_enrichment_results 路由
}
```

接口就绪后把对应开关置 `false` 即可；也可在 `.env.local` 设 `VITE_USE_MOCK=false` 一次性全部切到真实接口。
**切换时页面代码无需改动。**

### 0.3 认证

- `POST /CottonOGD_api/login/` 返回 `{uuid, token}`，并下发 7 天有效的 HttpOnly Cookie `auth_token`。
- `http.js` 请求拦截器自动带 `X-CSRFToken` 与 `Authorization: Bearer <token>`。
- 响应拦截器遇到 400/401 会自动重新登录并重放原请求（单次，防死循环）。

> 前端页面**不需要**自己处理登录/重试。

---

## 一、已有且已对接（a 类）

后端已存在路由，前端已对接，**本次未改动数据流**。

### 1.1 登录

| 项 | 值 |
| --- | --- |
| URL | `/CottonOGD_api/login/` |
| 方法 | POST |
| 请求体 | 无 |
| 响应 data | `{ uuid: string, token: string }` |

```json
{ "code": 0, "message": "", "data": { "uuid": "u-xxx", "token": "t-xxx" } }
```

对应函数：`apiLogin()`

### 1.2 物种信息

| 项 | 值 |
| --- | --- |
| URL | `/CottonOGD_api/get_species_info/` |
| 方法 | GET |
| 参数 | 无 |
| 响应 data | `SpeciesInfo[]`（含 name / alias / Genome_type / Cotton_Species / Ploidy / Busco / Genome_size / LAI_value / Article / Assembling_institution 等） |

对应函数：`getSpeciesInfo()`

### 1.3 基因家族信息

| 项 | 值 |
| --- | --- |
| URL | `/CottonOGD_api/get_family_info/` |
| 方法 | POST |
| 请求体 | `{ genome_id: string, class: string }`（`class` 取值 `TF` / `TR`） |
| 响应 data | `FamilyInfoResult`（家族列表 + 每个家族的基因数） |

对应函数：`getFamilyInfo(params)`

### 1.4 基因检索汇总 / 结果

| 项 | 值 |
| --- | --- |
| URL | `/CottonOGD_api/geneid_summary/` |
| 方法 | POST |
| 请求体 | `{ gene_id, genome_id, request_id }` |

| 项 | 值 |
| --- | --- |
| URL | `/CottonOGD_api/geneid_result/` |
| 方法 | POST |
| 请求体 | `{ db_id, request_id }` |

响应中的 `geneid_result` / `gene_info_result` / `search_map` 可能是**字符串化 JSON**，
前端已统一 `JSON.parse` 处理。

对应函数：`getGeneidSummary(payload)` / `getGeneidResult(payload)`

### 1.5 表达量提取

| 项 | 值 |
| --- | --- |
| URL | `/CottonOGD_api/extract_expression/tissues/` |
| 方法 | GET |
| 参数 | `genome_id?`（可选） |
| 响应 data | `string[]`（组织列表） |

| 项 | 值 |
| --- | --- |
| URL | `/CottonOGD_api/extract_expression/genomes/` |
| 方法 | GET |
| 响应 data | `string[]`（含组织数据的基因组列表） |

| 项 | 值 |
| --- | --- |
| URL | `/CottonOGD_api/extract_expression/` |
| 方法 | POST |
| 请求体 | `{ gene_id, genome_id, tissues[], ... }` |

对应函数：`getTissues(genomeId?)` / `getGenomesWithTissue()` / `extractExpression(payload)`

### 1.6 热图重绘

| 项 | 值 |
| --- | --- |
| URL | `/CottonOGD_api/regenerate_heatmap/` |
| 方法 | POST |
| 请求体 | 与 `extract_expression/` 相同 |

对应函数：`regenerateHeatmap(payload)`

### 1.7 序列提取

| 项 | 值 |
| --- | --- |
| URL | `/CottonOGD_api/extract_seq/` |
| 方法 | POST |
| 请求体 | `{ gene_id, genome_id, ... }` |
| 响应 data | `{ sequence: string }` |

| 项 | 值 |
| --- | --- |
| URL | `/CottonOGD_api/extract_seq_gff/` |
| 方法 | POST |
| 请求体 | `{ gene_id, genome_id, ... }` |

对应函数：`extractSeq(payload)` / `extractSeqGff(payload)`

### 1.8 统一检索（经后端代理 Meilisearch）

| 项 | 值 |
| --- | --- |
| URL | `/CottonOGD_api/search/` |
| 方法 | POST |
| 请求体 | `{ q, index, offset, limit, withFacets }` |
| 响应 data | `{ hits[], estimatedTotalHits, processingTimeMs }` |

| 项 | 值 |
| --- | --- |
| URL | `/CottonOGD_api/get_search_indexes/` |
| 方法 | GET |
| 响应 data | `SearchIndexInfo[]`（uid / label / available） |

前端**不直连** Meilisearch，密钥只在后端。

对应函数：`searchGenes(params)` / `getSearchIndexes()`

### 1.9 AI 对话

| 项 | 值 |
| --- | --- |
| URL | `/CottonOGD_api/ai/chat/` |
| 方法 | POST |
| 请求体 | `{ message: string, clear_history?: boolean }` |
| 响应 data | `{ success, answer, tool_calls, history_turns }` |
| 超时 | 120s（LLM 较慢，前端单独放宽） |

历史会话保存在服务端 Redis。

对应函数：`postAiChat(payload)`

### 1.10 坐标 / 基因ID转换

后端契约详见 `docs/坐标与基因ID转换_前端对接文档.md`（v1，2026-11-18）。
2026-11-18 已用 `curl --noproxy '*'` 实测三个接口均返回真实数据。

| 项 | 值 |
| --- | --- |
| URL | `/CottonOGD_api/conversion/pairs/` |
| 方法 | GET |
| 响应 data | `{ pairs: [{source, target, chain}], count, tools: {liftover, crossmap}, default_tool }` |

| 项 | 值 |
| --- | --- |
| URL | `/CottonOGD_api/conversion/coordinate/` |
| 方法 | GET / POST |
| 请求体 | `{ source_genome, target_genome, tool?, min_match?, min_map_ratio?, chrom?, start?, end?, regions? }` |
| 响应 data | 单条 `CoordinateConversionResult`；传 `regions` 时为 `{ tool, count, results[] }` |
| 超时 | 120s（CrossMap 冷启动需建索引） |

| 项 | 值 |
| --- | --- |
| URL | `/CottonOGD_api/conversion/geneid/` |
| 方法 | GET / POST |
| 请求体 | `{ source_genome, target_genome, tool?, min_match?, min_map_ratio?, gene_ids }` |
| 响应 data | `{ source_genome, target_genome, tool, count, mapped, results[] }` |
| 超时 | 120s |

约定：

- 坐标统一 **1-based inclusive**，前端不做 0-based 转换。
- `source_genome` / `target_genome` 必须与 `pairs` 返回值完全一致；chain 是单向的，只能使用 `pairs` 列出的方向。
- 单次批量上限 5000 条；批量 `results` 与输入顺序一一对应，单条非法会返回带 `error` 的条目而不使整个请求失败。
- `tool=liftover` 时 `map_ratio` 恒为 `null`；`partial` 状态仅 CrossMap 可能返回。
- 前端页面：`src/views/tools/ConversionView.vue`，路由 `/tools/conversion`，导航「工具」下拉。

对应函数：`getConversionPairs()` / `convertCoordinate(payload)` / `convertGeneIds(payload)`

---

## 二、已有但格式需微调（b 类）

后端**有路由、也在被前端调用**，但响应格式与统一约定不一致，需要适配。
目前这些不一致已由 `src/api/index.ts` 的适配层兜住，**功能正常**；后续建议后端逐步对齐。

### 2.1 GO / KEGG 注释

| 项 | 值 |
| --- | --- |
| URL | `/CottonOGD_api/go_annotation/`、`/CottonOGD_api/kegg_annotation/` |
| 方法 | GET |
| 参数 | `gene_id`（多个用逗号/换行分隔）、`genome_id` |

**现状**：后端返回 `{status: 'success', data: {results, chart_data}}`，
非 `{code, message, data}`；且 `results[].description` 可能是**字符串化 JSON**
（也可能是纯文本，需 try/catch 兜底）。

**建议**：改为统一响应，并把 `description` 固定为对象 `{name, definition}`。

对应函数：`getGoAnnotation(params)` / `getKeggAnnotation(params)`

### 2.2 GO / KEGG 富集

| 项 | 值 |
| --- | --- |
| URL | `/CottonOGD_api/go_enrichment/`、`/CottonOGD_api/kegg_enrichment/` |
| 方法 | POST（当前为 `multipart/form-data`） |
| 请求体 | `gene_id`、`genome_id`、`p_value_threshold`、`q_value_threshold` |

**现状**：后端为**同步**接口，直接返回 `{status: 'success', data: {results, plot_images}}`。
前端 `GoEnrichmentResultView.vue` / `KeggEnrichmentResultView.vue` 直接调用并渲染。

**注意**：`src/utils/` 下 `enrichment.ts` 中残留约 90 行**异步轮询死代码**，
引用了两个不存在的端点 `go_enrichment_results/:taskId/` 与 `kegg_enrichment_results/:taskId/`
（对应 `MOCK_FLAGS.enrichmentResults`）。这部分代码当前未被任何页面调用，
若后续富集改为异步，需后端新增这两个端点；否则建议清理死代码。

对应函数：`runGoEnrichment(payload)` / `runKeggEnrichment(payload)`

### 2.3 基因组文件下载

| 项 | 值 |
| --- | --- |
| URL | `/download_genome/<genome_id>/<file_type>`（根级路由，非 `/CottonOGD_api/` 下） |
| 方法 | GET |
| 响应 | 文件流（`Content-Disposition: attachment`） |

`file_type` 与后缀映射（见 `backend/CottonOGD/views/DownloadGenome.py`）：

| file_type | 后缀 |
| --- | --- |
| `genome` | `.genome.fa.gz` |
| `gene` | `.gene_genome.fa.gz` |
| `cds` | `.cds.fa.gz` |
| `protein` | `.pro.fa.gz` |
| `upstream2000` | `.upstream.fa.gz` |
| `gff3` | `.gff.gz` |

> 前端下载页已新增文件类型说明表，文案与上述映射保持一致。

### 2.4 BLAST

| 项 | 值 |
| --- | --- |
| URL | `/CottonOGD_api/blast_cmd/` |
| 方法 | POST |
| 请求体 | `{ sequence, type, selected_genomes, data_type, evalue, max_hits, ... }` |
| 响应 | `{ results: { <基因组名>: "<字符串化 JSON 或 XML>" } }` |

**现状**：后端返回 `results` 的**值是字符串**（成功时为 JSON 串，解析失败时回落为 XML 文本）。
`src/api/index.ts` 的 `submitBlast()` 已统一解析：能解析成对象的放入 `results`，
解析失败的原文保留在 `rawResults`，页面不会崩。

**建议**：后端直接返回对象，去掉这层字符串包装。

> 现有 BLAST 页面（`BlastpView.vue` + `stores/modules/blast.ts`）已是完整可用的
> 表单 + 轮询 + 结果页链路，因此**未做 UI 占位**；api 层的 `submitBlast()` 作为
> 统一契约保留，供后续切换使用。

### 2.5 引物设计

| 项 | 值 |
| --- | --- |
| URL | `/CottonOGD_api/primer_design/` |
| 方法 | POST |
| 请求体 | `{ sequence, ... }` |
| 响应 data | `PrimerPair[]` |

对应函数：`designPrimers(payload)`

### 2.6 蛋白结构相似性搜索

| 项 | 值 |
| --- | --- |
| URL | `/CottonOGD_api/search_similar_structure/` |
| 方法 | POST |
| 请求体 | `{ ... }` |

| 项 | 值 |
| --- | --- |
| URL | `/CottonOGD_api/get_search_methods/` |
| 方法 | GET |
| 响应 data | `Record<string, unknown>[]` |

对应函数：`searchSimilarStructure(payload)` / `getSearchMethods()`

### 2.7 EFP 表达图

| 项 | 值 |
| --- | --- |
| URL | `/CottonOGD_api/expression_EFP_image/` |
| 方法 | POST |
| 请求体 | `{ genome_id, gene_id, ... }` |

对应函数：`getExpressionEfpImage(payload)`

---

## 三、缺失需新开发（c 类）

前端已写好请求函数并**暂时走 mock**，后端需新增对应路由。
接口就绪后把 `src/api/index.ts` 里对应的 `MOCK_FLAGS` 置 `false` 即可切换，页面无需改动。

### 3.1 新闻/动态列表

| 项 | 值 |
| --- | --- |
| URL | `/CottonOGD_api/news/` |
| 方法 | GET |
| 参数 | 无 |
| 状态 | **缺失**。目前前端 `NewsBox` 静默回退到 mock |

**响应 data**：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | number | 主键 |
| `title` | string | 标题 |
| `content` | string | 正文（可含简单 HTML） |
| `date` | string | 发布日期，建议 `YYYY-MM-DD` |
| `link` | string \| null | 外链，可为空 |

```json
{
  "code": 0,
  "message": "",
  "data": [
    {
      "id": 1,
      "title": "CottonOGD 数据库正式上线",
      "content": "集成了基因组、转录组与表型数据……",
      "date": "2026-01-15",
      "link": null
    }
  ]
}
```

对应函数：`getNews()`，mock 开关 `MOCK_FLAGS.news`

### 3.2 基因表达量（GET）

| 项 | 值 |
| --- | --- |
| URL | `/CottonOGD_api/gene_expression/` |
| 方法 | GET |
| 状态 | **缺失**。前端仅定义了函数，暂无页面调用 |

**参数**：

| 参数 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `gene_id` | string | 是 | 基因 ID，多个用逗号分隔 |
| `genome_id` | string | 是 | 基因组 ID |
| `tissues` | string | 否 | 组织名，多个用逗号分隔 |

**响应 data**：

```json
{
  "code": 0,
  "message": "",
  "data": {
    "gene_id": "Ghir_A01G000010",
    "genome_id": "G.hirsutumAD1_TM-1_HAU_v1.1",
    "tissues": ["root", "stem", "leaf"],
    "values": [[1.2, 3.4, 5.6]]
  }
}
```

对应函数：`getGeneExpression(params)`，mock 开关 `MOCK_FLAGS.geneExpression`

### 3.3 同源分析 Orthogroup（已对接 v1，非 mock）

> **对接状态（2026-11-22 经 dev 代理实测）**：`/tools/orthogroup` 与
> `/tools/orthogroup/:og_code` 已全部使用服务器 v1 接口，**无 mock**。
> 前缀：`/CottonOGD_api/api/v1/orthofinder/`；响应统一为 `{code, message, data}` 信封，
> 由 `src/utils/http.js` 拦截器解包，页面只拿 `data`。
>
> 注意：本文 3.3 旧版的 mock 接口（`/orthogroups/`、`/orthogroups/<id>/`、
> `/orthogroups/single_copy/`）与 `getOrthogroups/getOrthogroupDetail/getSingleCopyGenes`
> 函数仍保留在 `src/api/index.ts`（兼容旧代码），但**当前 Orthogroup 页面不再调用**。
>
> 语义红线：**同一 OG 的成员不等于互为 Ortholog**。共享 OG 用
> `orthogroups/search`、`orthogroups/members`、`genome-pairs`；真实直系同源只用
> `genes/orthologs`。

#### 3.3.1 端点与前端函数映射

| 方法 | v1 路径（`/CottonOGD_api/api/v1/orthofinder/` 之后） | 前端函数 | 用途 |
| --- | --- | --- | --- |
| GET | `meta/` | `getOrthologMeta` | 物种列表（基因组树） |
| POST | `orthogroups/search/` | `getOrthogroupsBySpecies` | OG 列表/筛选/分页 |
| POST | `orthogroups/detail/` | `getOrthogroupDetailV2` | OG 概览、基因组分布 |
| POST | `orthogroups/members/` | `getOgMembers` | 成员平铺分页 |
| POST | `genes/orthogroups/` | `getOrthologByGene` | 基因 → 所属 OG |
| POST | `genes/orthologs/` | `getGeneOrthologs` | 基因 → 真实直系同源 |
| POST | `genes/hogs/` | `getGeneHog` | 基因 → 最深 HOG |
| POST | `hogs/detail/` | `getHogDetail` | HOG 成员详情 |
| POST | `genome-pairs/` | `getGenomePair` | 两基因组共享 OG |
| GET | `species/tree/` | `getSpeciesTree` | 物种树（`fmt=newick`） |
| GET | `statistics/` | `getOrthofinderStatistics` | 总体/每物种/Ortholog/复制/重叠 |
| GET | `og/<og>/sequences/` | `getOrthogroupSequence` | OG 序列 FASTA |
| GET | `og/<og>/msa/` | `getOrthogroupMsa` | MSA FASTA |
| GET | `og/<og>/tree/` | `getOrthogroupTree` | 基因树 Newick |
| GET | `og/<og>/tandem/` | `getOrthofinderTandem` | 复制事件（汇总+分页明细） |

#### 3.3.2 OG 列表 `POST orthogroups/search/`

| 参数 | 类型 | 说明 |
| --- | --- | --- |
| `species` | string[] | 物种名；为空时按 OG 元数据浏览 |
| `mode` | `all` / `any` | `all`=交集（默认），`any`=并集 |
| `og_code` / `og_code_like` | string | 精确 / 子串模糊（不区分大小写） |
| `min_genes` / `max_genes` | int | OG 总基因数范围 |
| `min_species` / `max_species` | int | OG 覆盖物种总数范围 |
| `min_selected_species` / `max_selected_species` | int | 所选物种内覆盖数范围 |
| `sort` | `selected_species` / `gene_count` / `species_count` / `og_code` | 字段排序（无方向参数） |
| `limit` / `offset` | int | 默认 50 / 0，`limit` 最大 500 |

响应 `data`：`{found, mode, species, filters, total, limit, offset, has_more, orthogroups[]}`；
每行 `{og_code, species_count, selected_species_count, gene_count, is_single_copy}`。

**单拷贝的严格定义**：覆盖全部物种且每个物种恰好 1 个基因
（`species_count == gene_count == 物种总数`）。当前数据该值为 **0**，页面按实际值展示。
前端勾选“仅单拷贝”时用 `min_species=max_species=min_genes=max_genes=物种总数` 表达该定义
（后端无 `is_single_copy` 筛选参数）。

#### 3.3.3 OG 详情与成员分页

- `POST orthogroups/detail/`：`{og_code, species?, include_genes?}`。
  返回 `{found, og_code, species_count, selected_species_count, gene_count,[...], species_members[]}`；
  `include_genes=0` 时不返回 `genes`。
  **性能实测（2026-11-22）**：未按物种筛选时，超大 OG 的全量汇总需 90–120 s
  （3,328 基因的 `OG0000100` 约 96 s；40,973 基因的 OG 约 115 s）；
  按 `species` 筛选时 <1 s。前端对大 OG（>1,000 基因）改为手动加载分布并放宽超时到 180 s。
- `POST orthogroups/members/`：`{og_code, species?, limit?, offset?}`，
  返回 `{found, og_code, members[], total, limit, offset, has_more}`，
  每行 `{species, display_name, ortho_gene, genemaster_geneid}`，排序固定 `species, geneid`。
- `POST genes/orthogroups/`：基因 → 所属 OG（保留原有能力）。

#### 3.3.4 直系同源 / HOG / 共享 OG

- `POST genes/orthologs/`：`{geneid, species?, partner_species?, og_code?}`。
  返回 `{query_gene, found, partner_species, results:[{species, orthogroups:[{og_code, partners:[{species, genes, query_gene_count, partner_gene_count, relation_type}]}]}]}`。
  **这是唯一可信的 Ortholog 接口**，数据来自 OrthoFinder `Orthologues/` 输出。
- `POST genes/hogs/`：`{geneid, species?}` → `{query_gene, found, hogs:[{species, hog_id, node, og_code, parent_clade, species_count, gene_count}]}`。
- `POST hogs/detail/`：`{hog_id}` → `{found, hog_id, node, og_code, parent_clade, species_count, gene_count, members[]}`。
  **实测差异**：服务器文档写 `hog_code`，实现读取 `hog_id`；前端按 `hog_id` 传参。
- `POST genome-pairs/`：`{genome_a, genome_b, og_code?, limit?, offset?}`，
  返回“同属一个 OG 的成员”（`relationship: shared_orthogroup_members`），**不是 Ortholog 对**；
  响应含 `note` 说明，UI 必须按“共享 OG”文案展示。

#### 3.3.5 序列 / MSA / 基因树 / 复制事件

| 端点 | 成功 | 失败与前端处理 |
| --- | --- | --- |
| `GET og/<og>/sequences/` | `text/plain` FASTA | 404 空体 → “暂未就绪” |
| `GET og/<og>/msa/` | `text/plain` FASTA | 404 空体 → “暂未就绪”；大 OG 手动加载/下载 |
| `GET og/<og>/tree/` | `text/plain` Newick | 404 JSON → “该 OG 暂无基因树” |
| `GET og/<og>/tandem/` | JSON 汇总 + `events` 分页 | 无事件返回 `{}` |

`tandem` 参数：`limit`（默认 2000，1–5000）、`offset`、`include_events=0/1`；
汇总字段 `by_type`、`species`、`total_events` 始终全量，`events` 明细按页取。

基因树/MAS 复用 `PhylocanvasViewer` / `MsaViewer`，未更换组件；基因树支持搜索高亮、
缩放/平移/适配、SVG/PNG/Newick 导出。

#### 3.3.6 统计 `GET statistics/`

| 参数 | 取值 | 说明 |
| --- | --- | --- |
| `type` | `overall`（默认）/ `per_species` / `orthologs` / `duplications` / `species_overlaps` | |
| `kind` | `one-to-one` / `one-to-many` / `many-to-one` / `many-to-many` / `totals` | `type=orthologs` |
| `species_a` / `species_b` | 物种名 | 指定时只返回 `value`，不返回 258×258 矩阵 |
| `scope` | `orthogroup` / `species_node` | `type=duplications` |
| `og_code` | OG | `scope=orthogroup` 时可用 |

- 统计直接读取 `Comparative_Genomics_Statistics/*.tsv`，前端不重算；
- `Number of single-copy orthogroups` 为 **0**，原样展示；
- `species_overlaps` 当前运行未生成文件，返回 `available: false`，前端明确提示不可用；
- 复制事件全量 `rows` 无分页，前端只展开前 200 行并提示总数。

#### 3.3.7 已确认的后端待完善项

1. `hogs/detail/` 文档参数名 `hog_code` 与实现 `hog_id` 不一致。
2. `orthogroups/detail/` 未按物种筛选时对大 OG 极慢（90–120 s），建议后端优化或提供分布聚合接口。
3. 基因级接口只认带转录本后缀的 OrthoFinder ID（如 `.1`），前端已用 `resolveOrthoGeneId` 归一；
   建议后端文档明确该规则。
4. `duplications` 全量 `rows`（8 万余 OG）无分页。
5. `species_overlaps` 文件未生成。
6. 统计错误码不一致（未知 `type` 40002、未知 `kind` 40401、未知 `scope` 静默回退）。

### 3.4 变异与 GWAS（Variome）

> **对接状态（已验证）**：以下 13 个接口**已在真实后端 `https://iCotton.henau.edu.cn` 逐一 curl 验证**
> （GET→200，POST 缺 body→400，带 body→200 真实数据）。本地 `backend/CottonOGD/urls.py`
> 仍不含这些路由（CLAUDE.md 注明后端部署在远程、本地不含运行时文件），故本地仓库是旧版本；
> 但前端 `src/api/index.ts` 的「十七、变异与 GWAS（Variome）」段**已按真实响应重写**，无 mock，
> 直接 `npm run dev` 连远程即可出数。
> 新增 4 个前端页面：`/variome/sv`、`/variome/variant`、`/variome/genotype`、`/variome/gwas`，导航新增「变异组」下拉。
>
> **契约要点（实测偏差，已据此修正前端）**：
> - 主键一律用 `int`：`variant/*` 用 `set_id` 而非 `dataset`；`gwas/*` 用性状 `code` 而非 `trait`。
> - `syri/pairs/` 返回已入库组合（`ref_genome_id`/`query_genome_id`/`count`），**无批次主键**（2026-12-08 后端四表合一为 `syri` 单表）。
> - `syri/structural`、`syri/sequence` 行含 `ref_genome_chr / ref_start / ref_end / query_genome_chr / son_type / sv_length / event_id` 等字段；类型统计键为 `son_type`（非 `type`）。
> - `variant/region/` 行含 `chrom / pos / end_pos / svtype / ref / alt / filter`；类型统计键为 `svtype`。
> - `variant/genotype/` 返回 `{ samples:[...], records:[{chrom,pos,ref,alt,id?,genotypes:{sample:gt}}] }` —— 样本列表在**顶层**，而非每行 `genotypes` 字典。
> - `variant/density/` 返回 `{ histogram:[{bin,start,end,count}] }`（非 `{chromosome,start,end,count}[]`）。
> - `gwas/phenotype/` 返回 `{ count, rows:[{accession,trait,value}] }`（扁平行，非 `{labels,values}`）。
> - `gwas/associations/` 实测当前为空（`count:0, rows:[]`），前端已做空态提示不报错。

#### 3.4.1 SyRI 结构变异（A 域）

| 项 | 值 |
| --- | --- |
| URL | `/CottonOGD_api/api/v1/variants/syri/pairs/`、`.../syri/structural/`、`.../syri/sequence/` |
| 方法 | GET / POST / POST |
| 说明 | pairs 取已入库的成对比较组合（`syri` 单表 GROUP BY 去重，无批次表）；structural 按 `ref_genome_id`+`query_genome_id`+区间+类型查结构变异；sequence 查序列级注释（SEQ 类型子集） |

**`/syri/pairs/` 响应 data**：`SyriPair[]`（`ref_genome_id` / `query_genome_id` / `count`）

**`/syri/structural/` 请求体**：`{ ref_genome_id:number, query_genome_id:number, chrom?, start?, end?, son_type?（可逗号分隔多值）, limit? }`

**`/syri/structural/` 响应 data**（已验证）：
```json
{ "ref_genome_id": 67, "query_genome_id": 84, "count": 5,
  "type_stat": [{ "son_type": "DUP", "count": 43 }, { "son_type": "SYN", "count": 56 }],
  "rows": [{ "id": 1, "ref_genome_id": 67, "query_genome_id": 84,
             "ref_genome_chr": "Ghir_A01", "ref_start": 1, "ref_end": 5392,
             "query_genome_chr": "Ghjin_A01", "query_start": 119653645, "query_end": 119659034,
             "event_id": "DUP100", "parent_event": null, "son_type": "DUP", "copygain": "copygain", "sv_length": 5392 }] }
```

对应函数：`getSyriPairs()` / `getSyriStructural(payload)` / `getSyriSequence(payload)`

#### 3.4.2 群体变异位点（B 域）

| 项 | 值 |
| --- | --- |
| URL | `/CottonOGD_api/variant/sets/`、`/CottonOGD_api/variant/region/`、`/CottonOGD_api/variant/id/<id>/`、`/CottonOGD_api/variant/density/` |
| 方法 | GET / POST / GET / POST |

**`/variant/sets/` 响应 data**（已验证）：`VariantSet[]`（`id` / `name` / `reference_genome` / `caller` / `sample_count`）

**`/variant/region/` 请求体**：`{ set_id:number, chrom:string, start:number, end:number, svtype?, limit? }`

**`/variant/region/` 响应 data**（已验证）：
```json
{ "set_id": 1, "count": 3, "type_stat": [{ "svtype": "SNP", "count": 33475391 }],
  "rows": [{ "id": 17591949, "chrom": "A01", "pos": 6178, "end_pos": 6178, "svtype": "SNP", "ref": "T", "alt": "C", "filter": "PASS" }] }
```

**`/variant/density/` 请求体**：`{ set_id:number, chrom:string, start?, end?, bins? }`
响应 data（已验证）：`{ set_id, chrom, start, end, bins, bin_size, total, histogram: VariantDensityBin[] }`
（`VariantDensityBin`：`bin` / `start` / `end` / `count`）

对应函数：`getVariantSets()` / `getVariantRegion(payload)` / `getVariantById(id)` / `getVariantDensity(payload)`

#### 3.4.3 逐样本基因型（C 域）

| 项 | 值 |
| --- | --- |
| URL | `/CottonOGD_api/variant/genotype/` |
| 方法 | POST |
| 请求体 | `{ set_id:number, chrom:string, start:number, end:number, samples?:string[], format? }` |
| 响应 data（已验证） | `{ set_id, chrom, start, end, samples: string[], records: VariantGenotypeRow[] }` |

`VariantGenotypeRow`：`{ chrom, pos, ref, alt, id?, genotypes: Record<string, string> }`
样本列表在**顶层 `samples`**；每行 `genotypes` 为「样本名 → 基因型」字典，前端展开为位点×样本矩阵表。
区间上限建议 ≤ 1 Mb。

对应函数：`getVariantGenotype(payload)`

#### 3.4.4 GWAS（D 域）

| 项 | 值 |
| --- | --- |
| URL | `/CottonOGD_api/gwas/traits/`、`/CottonOGD_api/gwas/accessions/`、`/CottonOGD_api/gwas/phenotype/`、`/CottonOGD_api/gwas/markers/`、`/CottonOGD_api/gwas/associations/` |
| 方法 | GET / POST / POST / POST / POST |

**`/gwas/traits/` 响应 data**（已验证）：`GwasTrait[]`（`id` / `code` / `name` / `unit` / `description`）

**`/gwas/markers/` 请求体**：`{ set_id:number, code:string, chrom?, start?, end?, limit? }`
响应 data（已验证）：`{ set_id, count, rows: GwasMarker[] }`
（`GwasMarker`：`id` / `chrom` / `pos` / `svtype` / `ref` / `alt`）

**`/gwas/associations/` 请求体**：`{ code:string, chrom?, start?, end? }`
响应 data（已验证，当前为空）：`{ count: number, rows: GwasMarker[] }` —— 曼哈顿图数据源，前端已做空态提示

**`/gwas/phenotype/` 请求体**：`{ code:string }`
响应 data（已验证）：`{ count: number, rows: GwasPhenotypeRow[] }`
（`GwasPhenotypeRow`：`accession` / `trait` / `value` —— 扁平行，前端转为柱状图）

对应函数：`getGwasTraits()` / `getVariantSets()+getGwasMarkers()`（页面用 set_id 选集合）/ `getGwasPhenotype(payload)` / `getGwasMarkers(payload)` / `getGwasAssociations(payload)`

---

## 四、后端不可用但已有路由的接口（数据陷阱）

以下接口**有路由但不可用**，对接时请绕开，避免误以为能直接调用。

| 接口 | 问题 |
| --- | --- |
| `/CottonOGD_api/search_genes/` | 视图内部按 4 个参数调用，与 URL 签名不匹配，实际无法正常工作。统一检索请改用 `search/` |
| `/CottonOGD_api/Id_map/` | `@api_view` 装饰器被注释掉，DRF 无法处理请求 |
| `/CottonOGD_api/search_by_genome_location/` | 视图引用了已删除的模型字段 `geneid_id`（见 migration `0044` 与 `models.py`），调用必然报错 |

**其他注意**：

- `Id_map/` 的别名分隔符存在 `_` 与 `::` 两种写法，调用时**建议直接传 `db_id`**，不要用别名拼接。
- 前端有两套 Meilisearch 调用实现：`utils/meiliSearchApi.ts`（走 `search/`）与
  `utils/meilisearch.js`（走 `search_genes_meilisearch/`）。新代码统一用前者。
