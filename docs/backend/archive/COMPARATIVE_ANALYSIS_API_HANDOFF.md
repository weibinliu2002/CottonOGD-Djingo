# CottonOGD 比较基因组学（Orthogroup / Ortholog / HOG）API 交接文档

> **归档说明（2026-12-01）**：本文的端点名称与代码位置对应旧版
> `/CottonOGD_api/orthofinder/` 接口，v1 重构后已失效。当前契约以
> [`docs/backend/api/endpoints.md`](../api/endpoints.md) 为准；本文仅保留
> 领域语义（OG ≠ Ortholog）与真实数据性能记录，不再作为对接依据。

- 版本：v1.1（2026-11-20）
  - v1.1：`tandem` 明细分页（`limit/offset/include_events/total_events/has_more`）；
    `tree` 无解析树时改为 JSON 404；`genome_pair` 计数/分页改写为
    `IN + DISTINCT`（54 s → 0.2 s）；补充真实数据回归结果。
- 后端：Django 5.2 + DRF，路由前缀 `/CottonOGD_api/orthofinder/`
- 适用数据：`backend/data/Orthofinder`（OrthoFinder 3.2，258 个物种）
- 本文档面向**前端**，描述现有接口、扩展接口、字段、错误语义与交互约定。

> **最重要的一条语义**
> **“同一个 OG”不等于“互为 Ortholog”。** 同一 OG 只是同源基因簇；真实的直系同源/旁系同源关系只来自 OrthoFinder 的 `Orthologues/` 输出。
> 因此：
> - 展示“共同出现的 OG / 同组基因”时使用 `orthogroups_by_species`、`og_members`、`genome_pair`；
> - 展示“直系同源”时**只能**使用 `gene_orthologs`。

---

## A. 现有接口兼容性

原有 8 个接口的 URL、HTTP 方法、必填参数和主要响应字段全部保持不变，可直接继续使用：

| # | 方法 | 路径 | 说明 |
|---|------|------|------|
| 1 | POST | `/orthofinder/ortholog_gene/` | 基因 → 所属 OG → 跨物种成员 |
| 2 | POST | `/orthofinder/orthogroup_detail/` | OG → 全部跨物种成员 |
| 3 | POST | `/orthofinder/orthogroups_by_species/` | 按物种筛选 OG（交集/并集） |
| 4 | GET | `/orthofinder/meta/` | 物种列表 |
| 5 | GET | `/orthofinder/sequence/<og_code>` | OG 的蛋白/CDS 序列 FASTA |
| 6 | GET | `/orthofinder/tree/<og_code>` | OG 的基因树（Newick 文本） |
| 7 | GET | `/orthofinder/msa/<og_code>` | OG 的多序列比对 FASTA |
| 8 | GET | `/orthofinder/tandem/<og_code>` | 基因复制事件汇总 |

**仅有的变化都是向后兼容的增量：**

- `orthogroups_by_species`：
  - `species` 变为**可选**；不传时按 OG 元数据浏览（新增能力）。
  - 新增可选筛选参数（见 C.3），不传时行为与旧版一致（默认 `mode=all`，按所选物种覆盖数降序）。
  - 响应新增 `filters`、`has_more`，以及每行的 `selected_species_count`；旧字段不变。
- `orthogroup_detail`：
  - 新增可选 `species`（只返回这些物种的成员）与 `include_genes=0`（只要物种与计数）。
  - 响应新增 `selected_species_count`；旧字段不变。
- `orthofinder_meta`：改为 Redis 缓存（1 小时），响应结构不变。
- `tree`：优先仍然读取旧版单文件 `.treefile`；否则使用持久化偏移索引读取合并文件。
  该 OG 确实没有解析基因树时返回 **JSON 404**（`{"error": ..., "og_code": ...}`），便于前端区分“未生成”与“服务异常”。
- `tandem`：请求参数与汇总字段不变；`events` 明细改为**分页**（默认 `limit=2000`），
  并新增 `total_events` / `limit` / `offset` / `has_more` / `include_events`。
  对于复制事件极多的 OG（实测最多 9,846 条），旧版一次性返回 186 MB，
  只能整包等待；现在汇总照常一次返回、明细按页取，首屏响应从 186 MB 降到 589 KB。
  若前端依赖“一次拿全 `events`”，传 `include_events=0` 先取汇总与 `total_events`，
  再按页循环即可。
- `sequence`、`msa`：行为不变；文件不存在时仍返回**裸 404**。

前端如果当前只使用旧参数，无需修改。

---

## B. 数据来源与实体关系

### B.1 MySQL（仅保留必要的成员关系）

| 表 | 内容 | 当前规模 |
|----|------|----------|
| `orthofinder_orthogroup` | OG 元数据：`gene_count`、`species_count`、`is_single_copy` | 121,061 |
| `orthofinder_og_gene` | OG ↔ 物种 ↔ 基因（核心成员表） | 17,156,178 |
| `orthofinder_duplication` | 基因复制事件（`tandem` 接口） | 457,326 |

- 物种列已与 `Species_info.name` 100% 对齐（258/258）。
- `geneid` 即 `TranscriptMaster.transcriptid`；接口按需映射到 `GeneMaster.geneid`（未命中为 `null`）。
- `is_single_copy` 使用**严格**定义：OG 覆盖全部 258 个物种，且每个物种恰好 1 个基因。当前数据为 **0**，统计接口会如实返回 0，不做任何修正。

### B.2 磁盘派生索引（不入 MySQL）

以下数据体量过大，不适合入库，只建立小型偏移索引；原始结果目录始终**只读**：

| 数据 | 原始文件 | 索引 | 用途 |
|------|----------|------|------|
| Ortholog | `Orthologs/<species>.tsv.gz`（258 个，28 GB） | `orthologs/<species>.idx.json` + `.idx.gzi` | 单基因直系同源查询 |
| HOG | `Phylogenetic_Hierarchical_Orthogroups/N*.tsv`（256 个，18 GB） | `hog/offsets/<node>.npy`、`hog/genes/<species>.json` | HOG 详情、基因 → 最深 HOG |
| 基因树 | `Resolved_Gene_Trees/Resolved_Gene_Trees.txt`（856 MB） | `tree/tree_offsets.json` | 按 OG 抽取 Newick |

索引目录：`settings.ORTHOFINDER_INDEX_DIR`（默认 `backend/data/Orthofinder_index`，可用同名环境变量覆盖）。
所有文件路径都经 `resolve()` + 相对路径校验，接口不返回服务器绝对路径。

### B.3 直接读取的统计与树

- `Comparative_Genomics_Statistics/*.tsv` → `statistics` 接口。
- `Species_Tree/SpeciesTree_rooted_node_labels.txt` → `species_tree` 接口。
- MSA：`MultipleSequenceAlignments/<og>.fa`；序列：`Orthogroup_Sequences/<og>.fa`。

---

## C. 完整 API 列表

统一约定：

- 所有响应均为**裸 JSON**（无 `code/data` 包装），与现有项目一致。
- 分页参数：`limit`（默认 50，最大 500）、`offset`（默认 0）。
- POST 请求体为 JSON；GET 参数也可用于对应 POST 接口（便于调试）。
- 参数缺失/非法 → `400`，`{"error": "..."}`。
- 结果为空但请求合法 → `200`，`found: false` 或空数组。
- 资源/索引缺失 → `404`；文件类接口返回**空响应体的 404**（前端按“模块未就绪”静默降级）。

### C.1 基因 → 所属 OG 与成员（原有）

`POST /CottonOGD_api/orthofinder/ortholog_gene/`

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `geneid` | string | 是 | 基因/转录本 ID，支持带或不带版本号 |

```json
{
  "query_gene": "Gano_05G007880.1",
  "found": true,
  "orthogroups": [{
    "og_code": "OG0000000",
    "species_count": 258,
    "gene_count": 1450,
    "is_single_copy": false,
    "relation_type": "many_to_many",
    "species_members": [{
      "species": "G.anomalumB1_HAU_v1",
      "display_name": "G.anomalumB1_HAU_v1",
      "n": 2,
      "genes": [{"ortho_gene": "Gano_05G007880.1", "genemaster_geneid": null}]
    }]
  }]
}
```

> `relation_type` 只是根据“每个物种成员数”做的**概览判断**，不是真实 Ortholog 关系；真实关系用 C.10。

### C.2 OG 详情（原有，扩展）

`POST /CottonOGD_api/orthofinder/orthogroup_detail/`

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `og_code` | string | 是 | 如 `OG0000000` |
| `species` | string[] | 否 | 只返回这些物种的成员 |
| `include_genes` | 0/1 | 否 | 默认 1；为 0 时不返回 `genes`（大 OG 推荐） |

响应在旧字段基础上增加 `selected_species_count`（未筛选时为 `null`）。

### C.3 按物种/条件筛选 OG（原有，扩展）

`POST /CottonOGD_api/orthofinder/orthogroups_by_species/`

| 参数 | 类型 | 默认 | 说明 |
|------|------|------|------|
| `species` | string[] | 空 | 物种名列表；**为空时按元数据浏览 OG** |
| `mode` | `all` / `any` | `all` | `all`=所选物种**全部**出现（交集）；`any`=并集 |
| `og_code` | string | - | OG 精确匹配 |
| `og_code_like` | string | - | OG 子串模糊匹配（不区分大小写） |
| `min_genes` / `max_genes` | int | - | OG 总基因数范围 |
| `min_species` / `max_species` | int | - | OG 覆盖物种总数范围 |
| `min_selected_species` | int | - | 所选物种内覆盖数下限 |
| `max_selected_species` | int | - | 所选物种内覆盖数上限 |
| `sort` | enum | `selected_species`（有物种）/ `og_code` | `selected_species`、`gene_count`、`species_count`、`og_code` |
| `limit` / `offset` | int | 50 / 0 | 分页 |

```json
{
  "found": true,
  "mode": "all",
  "species": ["G.anomalumB1_HAU_v1", "G.arboreumA2_DC053_HAU_v1"],
  "filters": {"og_code": null, "og_code_like": null, "min_genes": 2,
              "max_genes": null, "min_species": null, "max_species": null,
              "min_selected_species": null, "max_selected_species": null,
              "sort": "selected_species"},
  "total": 1,
  "limit": 50,
  "offset": 0,
  "has_more": false,
  "orthogroups": [{
    "og_code": "OG0000000",
    "species_count": 258,
    "selected_species_count": 2,
    "gene_count": 1450,
    "is_single_copy": false
  }]
}
```

### C.4 物种列表（原有）

`GET /CottonOGD_api/orthofinder/meta/`

```json
{"species": [{"name": "G.anomalumB1_HAU_v1", "alias": "...",
              "Cotton_Species": "...", "Genome_type": "...", "Category": "..."}]}
```

### C.5 / C.6 / C.7 序列 / 基因树 / MSA（原有）

| 方法 | 路径 | 成功响应 | 失败 |
|------|------|----------|------|
| GET | `/orthofinder/sequence/<og_code>` | `text/plain` FASTA | 404（空体） |
| GET | `/orthofinder/tree/<og_code>` | `text/plain` Newick | 404 JSON（无解析树） |
| GET | `/orthofinder/msa/<og_code>` | `text/plain` FASTA | 404（空体） |

说明：
- 基因树优先读取 `Resolved_Gene_Trees/<og>.treefile`；不存在时从合并文件按偏移读取并去掉 `OGxxxx:` 前缀。
- MSA 只对已生成比对的 OG 可用（当前 100,453 / 121,061）；不存在时返回 404，前端显示“暂未生成”。
- 三者均为流式文件响应，适合直接 `<iframe>`/`fetch().text()` 渲染；不会一次性加载整个结果目录。

### C.8 基因复制事件（原有，明细新增分页）

`GET /CottonOGD_api/orthofinder/tandem/<og_code>`

| 参数 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|
| `limit` | int | 否 | 2000 | `events` 每页条数，1–5000 |
| `offset` | int | 否 | 0 | 明细起始位置 |
| `include_events` | 0/1 | 否 | 1 | 传 `0` 时只返回汇总（`events` 为空且不做明细查询） |

无事件时返回 `{}`；有事件时：

```json
{
  "og_code": "OG0000000",
  "by_type": {"Terminal": 3388, "Non-Terminal": 6458},
  "species": {"G.anomalumB1_HAU_v1": [{"geneid": "Gano_07G007520.1", "n": 2}]},
  "total_events": 9846,
  "limit": 2000,
  "offset": 0,
  "has_more": true,
  "events": [{"species": "G.anomalumB1_HAU_v1", "type": "Terminal",
              "support": 1.0, "gene_tree_node": "n1022",
              "genes1": ["Gano_07G007520.1"], "genes2": ["Gano_10G014660.1"]}]
}
```

说明：

- `by_type`、`species`、`total_events` 始终是**全量汇总**，与分页无关；
- `species` 只含叶物种；内部节点事件只在 `events` 中；
- `events` 固定按 `id` 升序，翻页稳定；
- 极端 OG（9,846 条事件）汇总响应约 589 KB、约 1 s；旧版未分页时同一响应 186 MB / 数分钟。
- `has_more` 为 `true` 时前端继续带 `offset` 翻页；传 `include_events=0` 时 `has_more` 恒为 `false`。

### C.9 OG 成员平铺分页（新增）

`POST /CottonOGD_api/orthofinder/og_members/`

用于大 OG（几百到几千个基因）的表格/虚拟滚动。

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `og_code` | string | 是 | |
| `species` | string[] | 否 | 只看这些物种 |
| `limit` / `offset` | int | 否 | 默认 50 / 0 |

```json
{
  "found": true,
  "og_code": "OG0000000",
  "members": [{"species": "G.anomalumB1_HAU_v1", "display_name": "...",
               "ortho_gene": "Gano_05G007880.1", "genemaster_geneid": null}],
  "total": 1450, "limit": 50, "offset": 0, "has_more": true
}
```

排序固定为 `species, geneid`，翻页稳定。

### C.10 基因 → 真实直系同源（新增）

`POST /CottonOGD_api/orthofinder/gene_orthologs/`

**这是唯一可信的 Ortholog 查询接口**，数据直接来自 `Orthologs/<species>.tsv.gz`。

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `geneid` | string | 是 | |
| `species` | string | 否 | 基因名在多个物种重复时限定来源物种 |
| `partner_species` | string | 否 | 只看某个配对物种 |
| `og_code` | string | 否 | 只看某个 OG |

```json
{
  "query_gene": "Gano_05G007880.1",
  "found": true,
  "partner_species": null,
  "results": [{
    "species": "G.anomalumB1_HAU_v1",
    "orthogroups": [{
      "og_code": "OG0000000",
      "partners": [{
        "species": "G.anomalumB1_NCF_v1",
        "genes": ["Goano.003G135100-1"],
        "query_gene_count": 1,
        "partner_gene_count": 1,
        "relation_type": "one_to_one"
      }]
    }]
  }],
  "note": "数据来自 OrthoFinder Orthologues 输出；relation_type 依据该行两侧基因集合大小判定，不是“同 OG 即同源”的推断。"
}
```

`relation_type` 由该行两侧基因集合大小决定：`one_to_one` / `one_to_many` / `many_to_one` / `many_to_many`。

### C.11 两个 Genome 的共享 OG（新增）

`POST /CottonOGD_api/orthofinder/genome_pair/`

明确返回“同属一个 OG 的成员”，**不是** Ortholog 对。

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `genome_a` / `genome_b` | string | 是 | 物种名 |
| `og_code` | string | 否 | 只看某个 OG |
| `limit` / `offset` | int | 否 | 默认 50 / 0 |

```json
{
  "found": true,
  "genome_a": "G.anomalumB1_HAU_v1",
  "genome_b": "G.arboreumA2_DC053_HAU_v1",
  "relationship": "shared_orthogroup_members",
  "note": "同一 OG 的成员不自动互为 Ortholog；真实 Ortholog 请查询 /orthofinder/gene_orthologs/。",
  "orthogroups": [{
    "og_code": "OG0000000",
    "gene_count": 1450, "species_count": 258,
    "genes_a": ["Gano_05G007880.1"], "genes_b": ["..." ]
  }],
  "total": 1, "limit": 50, "offset": 0, "has_more": false
}
```

**性能**：共享 OG 数量（实测最多 18,547）在 SQL 层用
`species = B AND og_code IN (SELECT og_code FROM ... WHERE species = A)` + `DISTINCT`
计算并分页，不把全部 OG 拉进内存。该写法的 `EXPLAIN` 使用 `(species, og_code)`
索引，17M 行成员表上计数约 0.1 s、整页响应约 0.2 s；请勿改回
`GROUP BY og_code HAVING COUNT(DISTINCT species)=2`（同一数据实测 54 s）。
`genes_a` / `genes_b` 只包含该页 OG 的成员，不做全量展开。

### C.12 基因 → 最具体 HOG（新增）

`POST /CottonOGD_api/orthofinder/gene_hog/`

| 参数 | 类型 | 必填 |
|------|------|------|
| `geneid` | string | 是 |
| `species` | string | 否 |

```json
{
  "query_gene": "Gano_05G007880.1",
  "found": true,
  "hogs": [{
    "species": "G.anomalumB1_HAU_v1",
    "hog_id": "N4.HOG0000123",
    "node": "N4",
    "og_code": "OG0000000",
    "parent_clade": "N2",
    "species_count": 2,
    "gene_count": 3
  }]
}
```

“最深”指物种叶节点父节点对应的 HOG；一个基因在多个物种重复出现时返回多条。

### C.13 HOG 详情（新增）

`POST /CottonOGD_api/orthofinder/hog_detail/`

| 参数 | 类型 | 必填 |
|------|------|------|
| `hog_id` | string | 是（如 `N4.HOG0000123`） |

```json
{
  "found": true,
  "hog_id": "N4.HOG0000123",
  "node": "N4",
  "og_code": "OG0000000",
  "parent_clade": "N2",
  "species_count": 2,
  "gene_count": 3,
  "members": [{"species": "G.anomalumB1_HAU_v1",
               "genes": ["Gano_05G007880.1", "Gano_05G007890.1"], "n": 2}]
}
```

不存在 → `404 {"found": false, "error": "..."}`。

### C.14 物种树（新增）

`GET /CottonOGD_api/orthofinder/species_tree/`

| 参数 | 说明 |
|------|------|
| `fmt=newick` | 直接返回 Newick 文本；**不要用 `format`**（DRF 保留参数） |
| `include_nodes=0` | 省略 `nodes` 大数组 |

```json
{
  "newick": "((G.armourianumD2-1_ISU_v1:0.002133,...)N1:0.0047415,...);",
  "root": "N1",
  "leaf_count": 258,
  "leaves": ["G.armourianumD2-1_ISU_v1", "..."],
  "leaf_parent": {"G.armourianumD2-1_ISU_v1": "N1"},
  "nodes": [{"id": "N1", "parent": null, "is_leaf": false,
             "branch_length": "", "ancestors": []}]
}
```

### C.15 统计（新增）

`GET /CottonOGD_api/orthofinder/statistics/`

| 参数 | 取值 | 说明 |
|------|------|------|
| `type` | `overall`（默认）/ `per_species` / `orthologs` / `duplications` / `species_overlaps` | |
| `kind` | `one-to-one` / `one-to-many` / `many-to-one` / `many-to-many` / `totals` | `type=orthologs` 时使用 |
| `species_a` / `species_b` | 物种名 | 指定时额外返回 `value` |
| `scope` | `orthogroup` / `species_node` | `type=duplications` 时使用 |
| `og_code` | OG | `scope=orthogroup` 时可查单个 OG |

`type=overall` 返回 `{raw: [[...]], kv: {"Number of species": "258", ...}}`；
`per_species` 返回 `{species: [...], metrics: [{metric, values}]}`；
`orthologs` 返回 `{kind, species, matrix}`；
`duplications` 返回 `{scope, rows|value}`；
`species_overlaps` 当前运行未生成该文件，返回 `available: false`（不报 500）。

**当前关键统计（2026-11-14 运行）：**

| 指标 | 值 |
|------|----|
| Number of species | 258 |
| Number of genes | 17,412,359 |
| Number of genes in orthogroups | 17,156,178 |
| Number of orthogroups | 121,061 |
| Number of orthogroups with all species present | 10 |
| **Number of single-copy orthogroups** | **0** |

严格单拷贝 OG 为 0 是数据事实：没有任何 OG 在 258 个物种中都恰好只有 1 个基因。前端应如实展示，不要用“全物种出现”替代“单拷贝”。

---

## D. 字段字典

| 字段 | 类型 | 说明 |
|------|------|------|
| `og_code` | string | 直系同源组 ID，如 `OG0000000` |
| `species` | string | 物种名，与 `Species_info.name` 一致 |
| `display_name` | string | `Species_info.alias`，缺失时回退为 `species` |
| `ortho_gene` | string | OrthoFinder 原始基因 ID（= `TranscriptMaster.transcriptid`） |
| `genemaster_geneid` | string \| null | 映射到 `GeneMaster.geneid`；未命中为 `null` |
| `species_count` | int | 该 OG 覆盖的物种总数 |
| `selected_species_count` | int \| null | 所选物种中出现的物种数 |
| `gene_count` | int | 该 OG 的基因总数 |
| `is_single_copy` | bool | 严格单拷贝（全物种 × 每物种 1 个） |
| `relation_type` | enum | 概览关系或真实 Ortholog 关系（见对应接口） |
| `hog_id` | string | 形如 `N4.HOG0000123`；`N4` 为物种树内部节点 |
| `node` | string | HOG 节点编号（`N1`–`N256`） |
| `parent_clade` | string | HOG 的父节点 |
| `support` | float \| null | 复制事件支持度 |
| `n` | int | 当前分组内的基因数/出现次数 |
| `total` / `limit` / `offset` / `has_more` | int/bool | 分页元信息 |

---

## E. MSA 与基因树

- **基因树**：Newick 文本，单行，已去掉 `OGxxxx:` 前缀。可直接交给 ECharts tree / d3 / phylotree 渲染。
  - 当前 `Resolved_Gene_Trees.txt` 覆盖 **84,829 / 121,061** 个 OG；其余 OG 返回 404（OrthoFinder 未为该 OG 解析基因树）。
- **MSA**：FASTA 文本（未做前端配色）。
  - 当前 `MultipleSequenceAlignments/` 有 **100,453** 个文件（约 83% 的 OG）；不存在返回 404。
- **序列**：`Orthogroup_Sequences/<og>.fa`，FASTA。
  - 注意：该目录文件数（377,242）多于当前 OG 数（121,061），包含历史运行遗留文件；同名文件内容可能来自旧运行。接口只按文件名读取，不做内容校验。前端遇到 404 或内容异常时按“数据未就绪”处理。
- 三者都按需读取单个文件，不扫描目录；大 OG 也不会拖慢其他接口（但单个 OG 的 MSA/树可能很大，例如 `OG0000000` 的 MSA 约 122 MB、树约 3.9 MB，前端应避免一次性全量渲染）。
- 前端不要缓存 404（可能是数据尚未生成），建议 404 时展示“暂未就绪”并提供重试。

---

## F. 统计口径

1. 所有统计**直接读取** `Comparative_Genomics_Statistics/*.tsv`，不在代码里重算、不修改原始文件。
2. `Number of single-copy orthogroups = 0` 原样返回。
3. `per_species` 的 `metric` 行保持 TSV 原始顺序与列数；`values` 与 `species` 一一对应。
4. `orthologs` 的 `matrix[species_a][species_b]` 为 TSV 单元格字符串；指定 `species_a/species_b` 时**只返回** `{type, kind, species_a, species_b, value}`，不再返回 258×258 矩阵（该矩阵约 2.5 MB）。
5. `duplications` 的 `all` / `support_50` 为原始列值（字符串）。
6. `species_overlaps` 文件缺失时返回 `available: false`，前端隐藏该图即可。

---

## G. 前端交互约定

1. **筛选流程**
   - `meta` 获取物种下拉 → `orthogroups_by_species`（`mode=all/any` + 计数筛选）→ 点击行进入 `orthogroup_detail` 或 `og_members`。
   - OG 搜索框支持 `og_code`（精确）与 `og_code_like`（模糊）。
2. **“共享 OG”与“直系同源”必须分开呈现**
   - `genome_pair` / `orthogroups_by_species` 的标题写“共享 OG / 同组基因”。
   - 只有 `gene_orthologs` 的结果可以标注“Ortholog”。
   - 建议在 UI 上对 `genome_pair` 结果加一句提示（接口已返回 `note`）。
3. **分页**
   - `limit` 最大 500；大 OG 用 `og_members` 分页，不要一次拉全量。
   - 使用 `has_more` 判断是否还能继续加载。
4. **错误处理**
   - `400`：展示后端 `error` 文案（参数问题）。
   - `404`：文件/索引未就绪，静默降级为“暂未生成”。
   - `5xx`：通用错误提示，不要自动无限重试。
5. **缓存**
   - `meta` 可在前端缓存到会话结束。
   - `gene_orthologs`、`gene_hog`、`hog_detail` 后端缓存 10 分钟；前端不必重复请求同一基因。
6. **大字段**
   - `orthogroup_detail` 默认返回全部成员；大 OG 建议传 `include_genes=0` 先看物种计数，再用 `og_members` 翻页。
7. **空状态**
   - 交集筛选（`mode=all`）在物种很多时通常为空，这是正常结果；不要提示“加载失败”。

---

## H. 测试数据与调用示例

真实可用的示例（当前数据）：

| 用途 | 值 |
|------|----|
| OG | `OG0000000` |
| 基因 | `Gano_05G007880.1`（`G.anomalumB1_HAU_v1`） |
| 配对物种 | `G.anomalumB1_NCF_v1` |

```bash
BASE=http://localhost:8000/CottonOGD_api/orthofinder

# OG 元数据 + 分页
curl -s -X POST $BASE/orthogroups_by_species/ \
  -H 'Content-Type: application/json' \
  -d '{"og_code_like":"OG0000000","limit":10}'

# 物种交集
curl -s -X POST $BASE/orthogroups_by_species/ \
  -H 'Content-Type: application/json' \
  -d '{"species":["G.anomalumB1_HAU_v1","G.arboreumA2_DC053_HAU_v1"],"mode":"all"}'

# OG 成员（分页）
curl -s -X POST $BASE/og_members/ \
  -H 'Content-Type: application/json' \
  -d '{"og_code":"OG0000000","limit":20,"offset":0}'

# 真实 Ortholog
curl -s -X POST $BASE/gene_orthologs/ \
  -H 'Content-Type: application/json' \
  -d '{"geneid":"Gano_05G007880.1","partner_species":"G.anomalumB1_NCF_v1"}'

# 基因 → 最深 HOG
curl -s -X POST $BASE/gene_hog/ \
  -H 'Content-Type: application/json' \
  -d '{"geneid":"Gano_05G007880.1","species":"G.anomalumB1_HAU_v1"}'

# 统计
curl -s "$BASE/statistics/?type=overall"
curl -s "$BASE/statistics/?type=orthologs&kind=one-to-one&species_a=G.anomalumB1_HAU_v1&species_b=G.anomalumB1_NCF_v1"

# 物种树
curl -s "$BASE/species_tree/?fmt=newick"
```

单元测试：`backend/CottonOGD/tests/test_orthofinder_api.py`（23 个用例，SQLite 测试库）。

真实数据回归（2026-11-20，MySQL 17,156,178 成员 / 121,061 OG / 258 物种）：
22 个接口调用全部返回 `200`，关键耗时如下。

| 接口 | 耗时 | 备注 |
|------|------|------|
| `meta` | 2.5 s | 首次；Redis 缓存命中后 <10 ms |
| `orthogroups_by_species`（`mode=all`） | 3.0 s | `total=18,547` |
| `orthogroups_by_species`（`mode=any`） | 2.9 s | `total=38,060` |
| `genome_pair` | 0.23 s | `total=18,547`（修复前 54 s） |
| `tandem/<极多事件 OG>` | 1.0 s / 589 KB | 修复前 186 MB |
| `tree/<大 OG>` | 38 ms / 3.9 MB | Newick 流式 |
| `sequence` / `msa` | 流式 | 85 MB / 122 MB FASTA |
| `gene_orthologs` / `gene_hog` / `hog_detail` | 1–5 ms | Redis 缓存 |

回归测试：`test_orthofinder_api`(23) + `test_conversion_evidence`(15) + `test_synteny_api`(7)
共 **45 个用例全部通过**。

---

## I. 版本、部署与兼容性

### I.1 环境变量

| 变量 | 默认 | 说明 |
|------|------|------|
| `ORTHOFINDER_RESULTS_DIR` | `backend/data/Orthofinder` | 原始结果目录（只读） |
| `ORTHOFINDER_INDEX_DIR` | `backend/data/Orthofinder_index` | 派生索引目录（可写） |

依赖新增：`indexed_gzip==1.10.3`（已加入 `requirements.txt`）。

### I.2 索引构建顺序

```bash
cd backend
# 1) OG 成员（MySQL）。MySQL 下自动使用 LOAD DATA LOCAL INFILE，约数分钟
python manage.py build_orthofinder_index

# 2) 基因复制事件（MySQL）
python manage.py build_orthofinder_duplications

# 3) Ortholog 偏移索引（258 个文件，建议后台执行）
python manage.py build_orthofinder_ortholog_index --workers 8

# 4) HOG 行偏移 + gene→HOG（256 个文件，建议后台执行）
python manage.py build_orthofinder_hog_index --workers 8

# 5) 基因树偏移索引
python manage.py build_orthofinder_tree_index
```

修复历史问题：旧版 `TRUNCATE` / ORM DELETE 曾因 60s `read_timeout` 与锁等待失败；现在：
- OG/复制表使用 `TRUNCATE`；
- MySQL 导入使用独立连接 + `LOAD DATA LOCAL INFILE`（长超时）；
- 非 MySQL（测试）自动回退 `bulk_create`。

### I.3 索引未构建时的行为

| 接口 | 行为 |
|------|------|
| `gene_orthologs` | 该物种无索引时在 `results[].error` 中说明，需运行构建命令 |
| `gene_hog` / `hog_detail` | 返回 `404`/`error`，提示运行 `build_orthofinder_hog_index` |
| `tree` | 首次请求会在进程内构建偏移索引；建议提前运行命令持久化 |
| 其余 | 正常工作 |

### I.4 缓存失效

MySQL 重建后需清理物种集合缓存（旧值会保留 1 小时）：

```bash
python manage.py shell -c "from django.core.cache import cache; cache.delete_many(['orthofinder:species_set:v1','orthofinder:meta:v1','orthofinder:leaf_species:v1'])"
```

进程内 `lru_cache`（统计、物种树、HOG 偏移）在结果文件更新后需重启 Daphne 进程。

### I.5 兼容性结论

- 旧接口：URL、方法、必填参数、核心字段全部保持；旧前端无需改动。
- 新接口：纯增量，统一 `found`/`total`/`limit`/`offset`/`has_more` 风格。
- 数据真相：Ortholog 只来自 `Orthologues/`；严格单拷贝 OG 数量为 0；不修改原始结果。
