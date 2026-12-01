# 基因 ID 转换（三源证据）API 交付文档

> 版本：2026-11-20（2026-12-01 同步 v1 路由与分层后的代码位置）
> 适用代码：`backend/CottonOGD/server/conversion/evidence.py`
> 路由：`POST/GET /CottonOGD_api/api/v1/conversion/gene-ids/evidence/`
> 状态：已实现、已通过单元测试、已在真实数据（258 基因组 / 130 条 chain / 675 个共线性 pair）上验证。

---

## A. 交付概述

本次交付在**原有** `conversion/gene-ids/`（单方法转换）之上新增一个**证据聚合**接口：

- 原有接口 `POST /CottonOGD_api/api/v1/conversion/gene-ids/` **保持不变**，行为、参数、响应完全兼容；
- 新接口 `/conversion/gene-ids/evidence/` 同时对同一个基因运行三种方法：
  1. **liftOver / CrossMap**（坐标映射）；
  2. **JCVI 共线性**（anchor 基因对）；
  3. **OrthoFinder 直系同源**（Orthologues 输出）；
- 三种方法各自给出候选目标基因，接口按“有多少方法支持同一个目标基因”计算置信度：
  **三源同时命中 = high**，两源命中 = medium，单源命中 = low；
- 不重写任何转换算法：坐标映射复用 `server/conversion/service.py`，共线性复用
  `server/synteny/service.py` 的预计算产物，直系同源复用 `orthofinder_files.py` 的偏移索引。

设计原则与项目既有限制一致：不新增 MySQL 表、不重新跑 jcvi/OrthoFinder、
不修改原始结果文件，只读现有产物。

---

## B. 三种方法为什么必须“共同支撑”

| 方法 | 强项 | 盲区 |
|------|------|------|
| liftOver / CrossMap | 直接给出坐标对应关系，和基因命名体系无关 | 只按区间重叠反查基因；基因密集区会带回多个候选，无法判断哪一个是同源基因 |
| JCVI 共线性 | 给出成对 anchor 基因，块内一一对应关系明确 | 只覆盖共线性块内的基因；块外基因（易位、倒位、非共线区域）没有结果 |
| OrthoFinder | 全基因组聚类 + 物种树推断，覆盖全部物种 | 只说明“同一 OG/直系同源组”，不保证坐标对应；且仅覆盖 OrthoFinder 跑过的物种 |

三者互相独立、结论互相印证：**同一对基因被三种方法同时命中时，可信度最高**；
只有一种方法命中时，只能作为低置信度参考。接口因此不返回“唯一答案”，
而是返回**按支持度排序的候选列表 + 每个候选的置信度**，由使用方决定阈值。

---

## C. 数据源与现有实现（复用清单）

### C.1 liftOver / CrossMap

- 实现：`backend/CottonOGD/server/conversion/service.py`
  - `_resolve_chain()` / `_discover_chains()`：定位 `liftover.chain`；
  - `_map_query()`：CrossMap 进程内 chain 索引（冷加载 ~26s，热查询 ~0.1ms）；
  - `_run_liftover()`：外部 liftOver 子进程（批量一次调用）；
  - `_genes_in_region()`：按目标区间反查 `gene_assembly` 中的基因。
- 数据：`WorkFile/results/id_map/chain/{source}_to_{target}/{Whole|At|Dt}/liftover.chain`
- 现状：**130 个有向 pair**，涉及 **14 个源基因组**。
- chain 是**单向**的：`source -> target` 只支持这一个方向。

### C.2 JCVI 共线性

- 实现：`backend/CottonOGD/server/synteny/service.py`
  - `_load_pair_oriented()`：正向优先，没有正向时自动用反向结果并交换两侧；
  - `_normalize_gene_id()` / `_resolve_genes()`：处理 GFF ID 与网站 geneid 的命名差异
    （`evm.TU.` 前缀、`.` 版本号、Liftoff 拷贝号等）；
  - `synteny.json` 的 `blocks[].source_genes` 与 `target_genes` 是**按 index 对齐的 anchor 对**
    （本接口依赖这一约定；已在真实数据上验证 455/455 个 block 两侧长度一致）。
- 数据：`backend/data/synteny/{source}_to_{target}/synteny.json`（当前为 `WorkFile/results/synteny/` 的软链）
- 现状：**675 个有向 pair**，涉及 **30 个源基因组**；反向请求自动复用。

### C.3 OrthoFinder 直系同源

- 实现：`backend/CottonOGD/server/orthofinder_files.py`
  - `orthologs_for_gene(species, geneid, og_codes, partner_species)`：
    读取 `Orthologues/<species>.tsv.gz` 的 OG 行块（`indexed_gzip` 随机读，不整文件扫描）；
  - `has_ortholog_index()`：判断索引是否构建。
- 数据库：`orthofinder_og_gene`（121,061 OG / 17,156,178 成员 / 258 物种）。
- 数据：`WorkFile/results/Orthofinder/.../Orthologs/<species>.tsv.gz`（258 个物种）
- 现状：**258 个物种全部有 Orthologs 偏移索引**，理论覆盖全部 66,306 个有向物种对。
- 注意：OG 成员是**转录本 ID**（如 `Gano_05G007880.1`），网站 geneid 是基因级 ID
  （`Gano_05G007880`）。本接口用 `_geneid_candidates()` 生成 `.1`~`.9` 候选，
  再通过 `TranscriptMaster` 反查，避免对 17M 行的 `transcriptmaster.id_id` 做无索引扫描。

### C.4 覆盖矩阵

| 来源 | 有向 pair 数 | 源基因组数 | 说明 |
|------|-------------|-----------|------|
| liftOver / CrossMap | 130 | 14 | 单向 |
| JCVI 共线性 | 675 | 30 | 正向/反向自动切换 |
| OrthoFinder | 66,306 | 258 | 全部物种两两组合 |
| **三源齐全** | **130** | 14 | chain 的 130 个方向均在 jcvi 与 OrthoFinder 覆盖内 |

> 结论：**不是所有基因组对都能拿到三源证据**。接口会在 `sources` 中逐项返回
> `available/ reason`，前端应据此展示“该 pair 支持几种证据”，而不是把缺失来源当成“未命中”。

---

## D. 接口参考

### D.1 基本信息

```
POST /CottonOGD_api/api/v1/conversion/gene-ids/evidence/
GET  /CottonOGD_api/api/v1/conversion/gene-ids/evidence/
Content-Type: application/json（POST）
```

GET 与 POST 参数一致；POST 支持 JSON body，GET 使用 query string。

### D.2 请求参数

| 参数 | 必填 | 默认 | 说明 |
|------|------|------|------|
| `source_genome` | 是 | — | 源基因组（与 `Species_info.name` 一致） |
| `target_genome` | 是 | — | 目标基因组，不能与源相同 |
| `gene_ids` | 是 | — | 基因 ID 数组，或逗号/空格/换行分隔字符串；**最多 500 个** |
| `methods` | 否 | 全部 | `liftover,jcvi,orthofinder` 的任意子集，逗号分隔 |
| `tool` | 否 | `crossmap` | 坐标来源使用 `crossmap` 或 `liftover` |
| `min_match` | 否 | `0.95` | liftOver 的 `-minMatch` |
| `min_map_ratio` | 否 | `0` | CrossMap 的最小区间映射比例 |

输入基因既可以是网站**基因级 ID**（`Gano_05G007880`），也可以是**转录本 ID**
（`Gano_05G007880.1`）；接口会先解析到 `GeneMaster`，再取坐标与转录本候选。

### D.3 响应结构

```jsonc
{
  "source_genome": "G.arboreumA2_DC053_HAU_v1",
  "target_genome": "G.arboreumA2_DC113_HAU_v1",
  "tool": "crossmap",
  "methods": ["liftover", "jcvi", "orthofinder"],   // 实际可用的来源
  "sources": {
    "liftover":   {"available": true,  "reason": "", "chain": "liftover.chain"},
    "jcvi":       {"available": true,  "reason": ""},
    "orthofinder":{"available": true,  "reason": ""}
  },
  "confidence_rule": {
    "high": "3/3 来源命中，或可用来源（2 个）全部命中",
    "medium": "3 个可用来源中 2 个命中同一目标基因",
    "low": "仅 1 个来源命中",
    "none": "无命中"
  },
  "results": [
    {
      "gene_id": "Chr01000030",
      "status": "mapped",              // mapped | unmapped | not_found
      "confidence": "high",
      "source_gene": {
        "geneid": "Chr01000030",
        "transcripts_used": ["Chr01000030", "Chr01000030.1", "Chr01000030.2"],
        "coords": {"chr": "Chr01", "start": 68439, "end": 74309, "strand": "-"}
      },
      "candidates": [
        {
          "gene_id": "Chr01000060",     // 归一化后的网站基因级 ID
          "supporting_methods": ["jcvi", "liftover", "orthofinder"],
          "support_count": 3,
          "confidence": "high",
          "aliases": {                   // 各来源给出的原始 ID
            "liftover": ["Chr01000060"],
            "jcvi": ["Chr01000060"],
            "orthofinder": ["Chr01000060.1"]
          },
          "block_ids": ["blk1"],         // jcvi 共线性块
          "og_codes": ["OG0002268"]      // OrthoFinder OG
        }
      ],
      "methods": {
        "liftover":    {"available": true, "hit": true,
                        "target_genes": ["Chr01000060"]},
        "jcvi":        {"available": true, "hit": true,
                        "candidates": [{"gene_id": "Chr01000060", "block_id": "blk1",
                                        "chr": "Chr01", "start": 64357, "end": 70227,
                                        "strand": "-"}]},
        "orthofinder": {"available": true, "hit": true,
                        "og_codes": ["OG0002268"],
                        "candidates": [{"gene_id": "Chr01000060.1",
                                        "og_code": "OG0002268",
                                        "relation_type": "one_to_one",
                                        "query_gene_count": 1,
                                        "partner_gene_count": 1}]}
      }
    }
  ],
  "summary": {"total": 1, "mapped": 1, "high": 1, "medium": 0, "low": 0, "none": 0}
}
```

字段说明：

| 字段 | 说明 |
|------|------|
| `status` | `not_found`：源基因不在 GeneMaster/TranscriptMaster；`unmapped`：源基因存在但三源均无目标；`mapped`：至少一个候选 |
| `confidence` | 该基因**最高**候选的置信度（`high`/`medium`/`low`/`none`） |
| `candidates[]` | 按 `support_count` 降序；同一目标基因的不同 ID 写法已合并 |
| `aliases` | 每个来源给出的原始 ID，便于展示“证据来源” |
| `methods.*.hit` | 该来源是否给出了结果；`available=false` 时恒为 false |
| `summary` | 与 `results` 一一对应的计数，便于前端做统计卡片 |

### D.4 置信度规则（实现即文档）

设 `k` = 支持该目标基因的**可用**来源数，`n` = 该 pair 实际可用的来源数：

| k / n | 置信度 | 含义 |
|-------|--------|------|
| 3 / 3 | `high` | 三源同时命中 |
| 2 / 2 | `high` | 可用的两个来源全部一致 |
| 2 / 3 | `medium` | 三源中两源一致 |
| 1 / 任意 | `low` | 只有单一来源 |
| 0 | `none` | 未映射 |

> 为什么 `2/2` 也算 high：该 pair 只有两种证据可用时，“所有可用证据一致”
> 已经是可达到的最高证据强度；同时 `sources` 会明确告诉前端实际只有 2 种来源，
> 前端可据此降级展示。若业务上要求“必须三源齐全才算 high”，把
> `_confidence()` 中 `2 / n<=2` 的分支改为 `medium` 即可（单点修改）。

### D.5 错误响应

| 状态码 | 场景 | 响应 |
|--------|------|------|
| 400 | 缺少基因组 / 源=目标 / gene_ids 为空或超 500 / methods 非法 / 数值参数非法 | `{"error": "..."}` |
| 404 | 该 pair **没有任何可用来源** | `{"error": "...", "sources": {...}}` |
| 503 | 来源声明可用但全部执行失败（极少见） | `{"error": "...", "sources": {...}}` |

单来源执行异常**不会**导致整个请求失败：该来源会被标记为
`available=false` 并写入 `reason`（例如 `坐标转换失败: ...`），其余来源继续返回结果。

### D.6 调用示例

```bash
# 单基因，三源齐全的 pair
curl -s -X POST http://127.0.0.1:8000/CottonOGD_api/api/v1/conversion/gene-ids/evidence/ \
  -H 'Content-Type: application/json' \
  -d '{
        "source_genome": "G.arboreumA2_DC053_HAU_v1",
        "target_genome": "G.arboreumA2_DC113_HAU_v1",
        "gene_ids": ["Chr01000030"]
      }'

# 只查共线性 + OrthoFinder（不加载 chain，避免 CrossMap 冷启动）
curl -s -X POST http://127.0.0.1:8000/CottonOGD_api/api/v1/conversion/gene-ids/evidence/ \
  -H 'Content-Type: application/json' \
  -d '{
        "source_genome": "G.anomalumB1_HAU_v1",
        "target_genome": "G.anomalumB1_JAAS_v1.2",
        "gene_ids": "Gano_01G000030,Gano_01G000040",
        "methods": "jcvi,orthofinder"
      }'
```

---

## E. 真实数据验证结果

测试 pair：`G.arboreumA2_DC053_HAU_v1 -> G.arboreumA2_DC113_HAU_v1`（三源齐全）。

单基因 `Chr01000030`：

- liftOver/CrossMap → `Chr01000060`
- JCVI → `Chr01000060`（block `blk1`）
- OrthoFinder → `Chr01000060.1`（OG `OG0002268`，one-to-one）
- 归一化后三源指向同一基因 → **`confidence=high`, `support_count=3`**

20 个基因批量（`Chr01` 上连续共线性块）：

```
summary = {"total": 20, "mapped": 20, "high": 18, "medium": 2, "low": 0, "none": 0}
```

- 18 个基因三源一致；
- 2 个基因只有两源命中（链映射落在边界/重叠区），按规则为 `medium`；
- 没有出现“三源互相矛盾”的情况（若出现，会在 `candidates` 中并列展示，由前端按置信度选择）。

两源 pair（无 chain）：`G.anomalumB1_HAU_v1 -> G.anomalumB1_JAAS_v1.2`

```
sources = {"liftover": {"available": false, "reason": "该基因组对没有 chain 文件"},
           "jcvi": {"available": true}, "orthofinder": {"available": true}}
summary = {"total": 5, "mapped": 5, "high": 5, "medium": 0, "low": 0, "none": 0}
```

- JCVI 与 OrthoFinder 全部一致 → 按规则 `2/2 = high`；
- JCVI 原始 ID `evm.TU.Goano01G2990` 已归一为网站 geneid `Goano01G2990`；
- 请求耗时约 4s（未加载 chain），说明缺失来源会被正确跳过而不是报错。

---

## F. 性能与缓存

| 环节 | 成本 | 缓存策略 |
|------|------|----------|
| CrossMap chain 解析 | 冷 ~26s（14MB/180 万 block），热 ~0.1ms | 进程内 LRU，按 `(路径, mtime, size)` 失效；`ID_MAP_CHAIN_CACHE_SIZE` 控制条数（默认 2） |
| liftOver 子进程 | ~0.3s / 批 | 无（批量一次调用，500 个基因也只起一个进程） |
| `synteny.json` 读取 | 数 MB ~ 数十 MB / pair | 进程内 LRU（`maxsize=6`），anchor map 只构建一次 |
| Orthologues 随机读 | 单 OG 行块，KB 级 | `indexed_gzip` + 偏移索引；OG 索引 JSON 进程内 LRU 48 条 |
| 来源可用性 | 2 次索引查询 | Redis 缓存 1 小时（键 `idconv:of_available:{genome}`） |
| 目标基因 ID 归一 | 3 次批量 `IN` 查询 | 无（单请求内一次完成，不做跨请求缓存） |

批量上限 `MAX_BATCH = 500`。实测 20 基因（冷 chain）约 30s；chain 预热后
同进程后续请求主要耗时在 Orthologues seek 与区间反查，通常在秒级。

**建议**：前端/调用方对同一 pair 的批量转换复用同一个长驻进程（Daphne worker），
或在服务启动时设置 `ID_MAP_PRELOAD_CHAINS=all` 预热热点 chain。

---

## G. 文件安全

1. 所有文件访问都走 `server/conversion/service.py` / `server/synteny/service.py` / `orthofinder_files.py` 既有的
   `safe_join()` + `resolve()` + `relative_to()` 校验，**不接受用户拼接路径**；
2. 接口只接受 `source_genome` / `target_genome` / `gene_ids`，基因组名只用于匹配
   目录名与数据库字段，不直接拼进文件路径；
3. `orthofinder_files` 的 `results_dir()` / `index_dir()` 来自 settings，原始结果目录只读；
4. 响应中不返回服务器绝对路径：`sources.liftover.chain` 只返回文件名；
5. 三种来源全部只读，不写原始结果；索引构建命令是独立的管理命令。

---

## H. 前端对接建议（仅接口约定，前端不在本次范围）

1. **来源可用性先展示**：`sources` 决定 UI 上显示几个证据徽标；
   `available=false` 展示为“该来源未覆盖”，不要与“未命中”混为一谈。
2. **置信度颜色**：`high` 绿 / `medium` 橙 / `low` 灰 / `none` 红；
   基因级 `confidence` 直接用于列表排序与筛选。
3. **候选基因列表**：优先展示 `candidates[0]`，展开后显示
   `supporting_methods` + `aliases` + `block_ids` / `og_codes`，
   让用户看到“为什么是这个基因”。
4. **批量结果**：`summary` 可直接渲染统计卡片（总数 / 已映射 / 高 / 中 / 低 / 无）。
5. **输入**：支持粘贴多行基因 ID；前端按 `MAX_BATCH=500` 分批。

---

## I. 部署与运维

### I.1 依赖

- `indexed_gzip==1.10.3`（已在 `requirements.txt`）；
- CrossMap（Python 库或 CLI）、`liftOver` 可执行文件（坐标来源需要）；
- Redis（来源可用性缓存；不可用时自动降级为不缓存）。

### I.2 相关环境变量

| 变量 | 作用 |
|------|------|
| `ID_MAP_CHAIN_ROOTS` | chain 根目录，`:` 分隔 |
| `ID_MAP_CHAIN_INDEX` | `chain_index.tsv` 路径（可选，目录扫描兜底） |
| `LIFTOVER_BIN` / `CROSSMAP_BIN` | 外部工具路径 |
| `ID_MAP_CHAIN_CACHE_SIZE` | 进程内 chain 索引条数（默认 2） |
| `ID_MAP_CONVERSION_TIMEOUT` | liftOver 子进程超时（默认 300s） |
| `ID_MAP_PRELOAD_CHAINS` | `1`/`all` 预热 chain |

### I.3 索引构建（本接口只强依赖 Orthologs 偏移索引）

```bash
cd /data/web/CottonOGD/OGD/backend
source venv/bin/activate

# 1) OG 成员表（已重建完成：121,061 OG / 17,156,178 成员）
python manage.py build_orthofinder_index

# 2) Orthologs 随机访问索引（三源证据的 OrthoFinder 来源）
python manage.py build_orthofinder_ortholog_index --workers 8

# 3) 可选：HOG / 基因树索引（供 Orthogroup 接口使用，本接口不需要）
python manage.py build_orthofinder_hog_index --workers 8
python manage.py build_orthofinder_tree_index
```

索引重建后，`orthofinder_files.invalidate_caches()` 会清理进程内 LRU 与
Redis 视图缓存；**跨进程部署时**需重启 Daphne worker（或等待 1 小时 TTL）。

### I.4 与原有接口的关系

| 接口 | 状态 |
|------|------|
| `POST /conversion/gene-ids/` | 不变 |
| `GET /conversion/pairs/` | 不变 |
| `POST /conversion/coordinate/` | 不变 |
| `POST /conversion/gene-ids/evidence/` | **新增** |
| `GET/POST /microsynteny/`、`/genome_synteny/` | 不变，证据接口复用其数据 |

---

## J. 已知限制

1. **chain 单向**：反向转换需要 workflow 生成反向 chain，或改用 JCVI/OrthoFinder
   （二者反向自动处理）。接口不会“猜测”反向 chain。
2. **JCVI 只覆盖共线性块**：块外基因 `jcvi.hit=false` 属正常现象，
   最终置信度会由其他来源决定。
3. **OrthoFinder 只覆盖同一批物种**：不在该次 OrthoFinder 运行中的基因组
   `orthofinder.available=false`。
4. **基因级 → 转录本的候选假设**：为了不对 1700 万行的 `transcriptmaster.id_id`
   做无索引扫描，接口用 `geneid.1` ~ `geneid.9` 候选 + `TranscriptMaster` 反查。
   若某基因组的主转录本编号超出该范围，OrthoFinder 证据可能缺失；
   这是可接受的降级，不影响另外两源。
5. **CrossMap 冷启动**：首次请求可能 20~30s；建议预热或优先使用 `tool=liftover`。
6. **同源不等于同坐标**：OrthoFinder 命中的基因不一定在 liftOver 区间内；
   本接口如实并列展示，不做“强行一致”。

---

## K. 测试

```bash
cd /data/web/CottonOGD/OGD/backend
DJANGO_SETTINGS_MODULE=mysite.test_settings \
  ./venv/bin/python manage.py test CottonOGD.tests.test_conversion_evidence
```

覆盖 15 个用例：

- 置信度规则（3/3、2/2、2/3、1/1、0）；
- 多源候选合并与排序、aliases / block_ids / og_codes；
- 目标 ID 归一（精确 / 去版本号 / 转录本反查 / 兜底）；
- 转录本输入解析；
- 单来源执行失败降级、全部来源不可用 404；
- 参数校验（源=目标、空列表、非法 methods、超批量）；
- 未知基因 → `not_found`。

回归：`test_conversion_evidence` / `test_conversion_orthofinder` / `test_synteny_*` 相关用例全部通过。

---

## L. 本次变更文件

| 文件 | 变更 |
|------|------|
| `backend/CottonOGD/server/conversion/evidence.py` | 新增（三源证据聚合 + 置信度） |
| `backend/CottonOGD/api/conversion/urls.py` | 新增路由 `conversion/gene-ids/evidence/` |
| `backend/CottonOGD/tests/test_conversion_evidence.py` | 新增（15 个用例） |
| `docs/backend/handoffs/ID_CONVERSION_API_HANDOFF.md` | 本交付文档 |
