# 基因组坐标 / 基因 ID 转换 —— 前端对接文档

> **归档说明（2026-12-01）**：`/conversion/geneid/` 已更名为
> `/CottonOGD_api/api/v1/conversion/gene-ids/`（证据接口为 `gene-ids/evidence/`）。
> 当前契约见 `docs/backend/api/endpoints.md`，三源证据语义见
> `docs/backend/handoffs/ID_CONVERSION_API_HANDOFF.md`；本文不再作为对接依据。


> 后端已就绪：路由、视图、chain 索引缓存均已完成，并已用真实数据端到端验证。
> 所有接口挂在 `/CottonOGD_api/` 前缀下（与既有反代一致）。
> `GET` / `POST` 均可：参数既可放 query string，也可放 body（JSON / form）。
> 文档版本：v1（2026-11-18）。

---

## 1. 这个功能是干什么的

`id_map` 流程用 nf-LO 对两套基因组做全基因组比对，产出 **chain 文件**（UCSC Chain 格式）。
后端消费 chain，把用户输入的

- **基因组区间**（如 `Ghjin_A01:18209-20827`），或
- **基因 ID**（如 `Ghjin_A01g000010`）

从 **source 基因组** 转换到 **target 基因组**。

转换由成熟工具执行，用户可选：

| `tool` 取值 | 后端实际执行 | 单次耗时（实测 14MB chain） |
|---|---|---|
| `crossmap`（默认） | CrossMap 0.7.3（进程内，索引常驻缓存） | 冷启动 ~19s，热请求 **<0.01s** |
| `liftover` | UCSC liftOver 可执行文件 | ~0.4s |

> **重要：chain 是单向的。** 一个 chain 只支持它自身的 `source -> target` 方向。
> 反向转换需要后端另外挂一条反向 chain；前端只能使用 `/conversion/pairs/` 里列出的方向。

---

## 2. 坐标系约定

**对外接口统一 1-based inclusive**（闭区间），与 GFF3、网站 `chr:start-end`、JBrowse 显示一致。
前端**不需要**做 0-based 转换；BED/chain 内部的 0-based half-open 由后端处理。

校验规则：`start >= 1` 且 `start <= end`，否则该条返回参数错误。

---

## 3. 接口总表

| 方法 | 路径 | 功能 | 必需参数 |
|---|---|---|---|
| GET | `/conversion/pairs/` | 列出可用转换方向 + 可用工具 | 无 |
| GET/POST | `/conversion/coordinate/` | 区间转换（单个或批量） | `source_genome` `target_genome` + (`chrom`,`start`,`end`) 或 `regions` |
| GET/POST | `/conversion/geneid/` | 基因 ID 转换（单个或批量） | `source_genome` `target_genome` `gene_ids` |

通用可选参数：

| 参数 | 适用 | 默认 | 说明 |
|---|---|---|---|
| `tool` | 两个接口 | `crossmap` | `crossmap` 或 `liftover` |
| `min_match` | `liftover` | `0.95` | liftOver `-minMatch`，低于该比例视为未映射 |
| `min_map_ratio` | `crossmap` | `0` | CrossMap `-r`，低于该比例的区间视为未映射 |

`source_genome` / `target_genome` 的取值**必须与 `/conversion/pairs/` 返回的完全一致**（基因组全名）。
也可以用别名 `source` / `target` 传。

---

## 4. 接口详细定义

### 4.1 `GET /conversion/pairs/`

用于页面初始化时渲染「源基因组 / 目标基因组 / 工具」下拉框。

```json
{
  "pairs": [
    {
      "source": "G.hirsutumAD1_Jin668_HAU_v1T2T",
      "target": "G.hirsutumAD1_TM-1_HAU_v1.1",
      "chain": "/data/web/CottonOGD/OGD/WorkFile/test/TM-1_JIN668/chainnet/liftover.chain"
    }
  ],
  "count": 1,
  "tools": {
    "liftover": "/home/web/bin/liftOver",
    "crossmap": "cmmodule"
  },
  "default_tool": "crossmap"
}
```

说明：

- `pairs[].source` 是输入侧，`pairs[].target` 是输出侧；前端可据此生成「从 A 转到 B」的选项。
- `tools` 中值为 `null` 表示该工具当前不可用，前端应禁用对应选项。
- `chain` 是后端内部路径，**不要展示给用户**（仅调试用）。
- `count` 目前为 1（测试链）；正式链跑完后会自动出现更多方向，前端无需改代码。

---

### 4.2 `POST /conversion/coordinate/` —— 单个区间

请求：

```json
{
  "source_genome": "G.hirsutumAD1_Jin668_HAU_v1T2T",
  "target_genome": "G.hirsutumAD1_TM-1_HAU_v1.1",
  "tool": "crossmap",
  "chrom": "Ghjin_A01",
  "start": 18209,
  "end": 20827
}
```

响应 200（`tool=crossmap`）：

```json
{
  "query": {
    "genome": "G.hirsutumAD1_Jin668_HAU_v1T2T",
    "chr": "Ghjin_A01",
    "start": 18209,
    "end": 20827,
    "strand": "+"
  },
  "target_genome": "G.hirsutumAD1_TM-1_HAU_v1.1",
  "tool": "crossmap",
  "status": "mapped",
  "found": true,
  "map_ratio": 1.0,
  "target_interval": { "chr": "Ghir_A01", "start": 11640, "end": 14258 },
  "target_intervals": [
    { "chr": "Ghir_A01", "start": 11640, "end": 14258 }
  ],
  "segments": [
    { "target_chr": "Ghir_A01", "target_start": 11640, "target_end": 14258 }
  ],
  "chain": "/data/web/CottonOGD/OGD/WorkFile/test/TM-1_JIN668/chainnet/liftover.chain"
}
```

响应 200（`tool=liftover`）：字段完全相同，但 **`map_ratio` 恒为 `null`**（liftOver 不返回映射比例），
且不会出现 `partial` 状态（低于 `min_match` 直接落到 `unmapped`）。

未映射示例（区间在 chain 中无覆盖）：

```json
{
  "query": { "genome": "...", "chr": "Ghjin_A01", "start": 1, "end": 100, "strand": "+" },
  "target_genome": "...",
  "tool": "crossmap",
  "status": "unmapped",
  "found": false,
  "map_ratio": 0.0,
  "target_interval": null,
  "target_intervals": [],
  "segments": [],
  "chain": "..."
}
```

也支持 `?chrom=...&start=...&end=...` 的 GET 查询，响应结构相同。

#### `status` 枚举

| 值 | 含义 | 前端建议 |
|---|---|---|
| `mapped` | 完整映射到目标基因组的一个区间 | 正常展示 |
| `partial` | 只映射了一部分（`map_ratio < 1`，仅 crossmap 可能出现） | 黄色提示「部分映射」并展示比例 |
| `split` | 映射到目标基因组的多个区间/染色体 | 列出全部 `target_intervals` |
| `unmapped` | 没有映射上 | 显示「未映射」空状态 |

#### `target_interval` vs `target_intervals`

- `target_intervals` 永远是数组，**优先使用它**。
- `target_interval` 仅在恰好只有一个区间时非 `null`，是给简单场景的便捷字段。
- `segments` 是 `target_intervals` 的同构冗余字段，仅为兼容旧约定保留；新代码可忽略。

---

### 4.3 `POST /conversion/coordinate/` —— 批量区间

请求把 `chrom/start/end` 换成 `regions` 数组（最多 5000 条）：

```json
{
  "source_genome": "G.hirsutumAD1_Jin668_HAU_v1T2T",
  "target_genome": "G.hirsutumAD1_TM-1_HAU_v1.1",
  "tool": "crossmap",
  "regions": [
    { "chr": "Ghjin_A01", "start": 1, "end": 100 },
    { "chr": "Ghjin_AXX", "start": 1, "end": 100 },
    { "chr": "Ghjin_A01", "start": 18209, "end": 20827 },
    { "chr": "Ghjin_A01", "start": 12659, "end": 26788, "strand": "-" }
  ]
}
```

响应 200：

```json
{
  "chain": "...",
  "tool": "crossmap",
  "count": 4,
  "results": [
    { "query": {"chr": "Ghjin_A01", "start": 1, "end": 100, "...": "..."},
      "status": "unmapped", "found": false, "map_ratio": 0.0,
      "target_intervals": [], "...": "..." },
    { "query": {"chr": "Ghjin_AXX", "start": 1, "end": 100, "...": "..."},
      "status": "unmapped", "found": false, "map_ratio": 0.0,
      "target_intervals": [], "...": "..." },
    { "status": "mapped", "target_intervals": [{"chr": "Ghir_A01", "start": 11640, "end": 14258}], "...": "..." },
    { "status": "mapped", "target_intervals": [{"chr": "Ghir_A01", "start": 6085, "end": 20220}], "...": "..." }
  ]
}
```

注意：

- `results` 的顺序**与输入 `regions` 一一对应**。
- 单条参数非法时不会让整个请求失败；该条会变成
  `{"error": "区间非法：需要 1 <= start <= end", "input": {...原输入...}}`，
  前端据此逐行标红即可。
- 整个请求本身失败（如 chain 不存在、工具执行异常）才返回非 200，见第 6 节。

---

### 4.4 `POST /conversion/geneid/` —— 基因 ID 转换

请求：

```json
{
  "source_genome": "G.hirsutumAD1_Jin668_HAU_v1T2T",
  "target_genome": "G.hirsutumAD1_TM-1_HAU_v1.1",
  "tool": "crossmap",
  "gene_ids": ["Ghjin_A01g000010", "Ghjin_D01g000010", "Ghjin_A01g999999"]
}
```

`gene_ids` 也可传逗号/空格/换行分隔的字符串（如 `"A,B,C"`），最多 5000 个。

响应 200：

```json
{
  "source_genome": "G.hirsutumAD1_Jin668_HAU_v1T2T",
  "target_genome": "G.hirsutumAD1_TM-1_HAU_v1.1",
  "chain": "...",
  "tool": "crossmap",
  "count": 3,
  "mapped": 2,
  "results": [
    {
      "gene_id": "Ghjin_A01g000010",
      "status": "mapped",
      "source": { "chr": "Ghjin_A01", "start": 18209, "end": 20827, "strand": "-" },
      "target_genes": [
        { "gene_id": "Ghir_A01G000010", "chr": "Ghir_A01", "start": 13137, "end": 15599, "strand": "-" }
      ],
      "target_intervals": [
        { "chr": "Ghir_A01", "start": 11640, "end": 14258 }
      ]
    },
    {
      "gene_id": "Ghjin_D01g000010",
      "status": "mapped",
      "source": { "chr": "Ghjin_D01", "start": 15907, "end": 20255, "strand": "-" },
      "target_genes": [
        { "gene_id": "Ghir_D01G000010", "chr": "Ghir_D01", "start": 11223, "end": 14018, "strand": "+" }
      ],
      "target_intervals": [
        { "chr": "Ghir_D01", "start": 10428, "end": 14771 }
      ]
    },
    {
      "gene_id": "Ghjin_A01g999999",
      "status": "not_found",
      "source": null,
      "target_genes": [],
      "target_intervals": []
    }
  ]
}
```

#### `status` 枚举

| 值 | 含义 |
|---|---|
| `mapped` | 转换成功，`target_genes` 非空 |
| `no_target_gene` | 区间映射成功，但目标基因组该位置没有注释基因 |
| `unmapped` | 区间没有映射上 |
| `not_found` | 源基因组里找不到该 gene ID（或没有坐标） |

`results` 顺序与输入 `gene_ids` 一一对应；`mapped` 是成功条数，可直接用于「成功 N / 共 M」的汇总展示。

一个源基因可能对应多个目标基因（重复区/多拷贝），`target_genes` 是数组，前端应支持多值展示。

---

## 5. 前端的典型接入方式

建议在 `src/api/` 里加三个函数（命名与现有风格保持一致）：

```ts
// 转换方向
export function getConversionPairs() {
  return request.get('/conversion/pairs/')
}

// 区间转换：单个或批量
export function convertCoordinate(params: {
  source_genome: string
  target_genome: string
  tool?: 'crossmap' | 'liftover'
  chrom?: string
  start?: number
  end?: number
  strand?: '+' | '-'
  regions?: Array<{ chr: string; start: number; end: number; strand?: '+' | '-' }>
}) {
  return request.post('/conversion/coordinate/', params)
}

// 基因 ID 转换
export function convertGeneIds(params: {
  source_genome: string
  target_genome: string
  tool?: 'crossmap' | 'liftover'
  gene_ids: string[] | string
}) {
  return request.post('/conversion/geneid/', params)
}
```

交互建议：

1. 页面加载时调 `/conversion/pairs/`，用 `pairs` 生成方向下拉、用 `tools` 控制工具下拉的可用项。
2. 输入框直接让用户填 `chr:start-end`，前端拆成 `chrom/start/end`；坐标按 1-based 原样传。
3. **`tool` 默认用 `liftover`**：单次 ~0.4s，交互体验最好。`crossmap` 精度信息更全（`map_ratio`/`partial`），但**服务刚启动后的第一次调用要等 ~20s** 建索引（见第 7 节），适合用户能接受等待或由后端预热后的场景。
4. 结果表格建议列：输入、状态、目标区间（多区间时用「+N」展开）、`map_ratio`（crossmap 时展示百分比）。
5. 批量结果里带 `error` 的行单独标红，不影响其他行。
6. `status=unmapped` 不等价于「接口出错」，不要弹全局错误提示。

---

## 6. 返回码与错误格式

| HTTP | 场景 | 响应 |
|---|---|---|
| 200 | 成功（含单条 `unmapped`） | 见上文 |
| 400 | 缺 `source_genome`/`target_genome`、`chrom` 为空、`start/end` 非法、`gene_ids` 为空、`tool` 非法、`regions` 不是数组、超过 5000 条 | `{"error": "具体原因"}` |
| 404 | 没有该方向的 chain | `{"error": "没有 A -> B 的 chain 文件", "available": ["X -> Y", ...]}` |
| 500 | 工具执行失败 / chain 损坏 | `{"error": "转换工具执行失败: ..."}` |

错误响应统一是 `{"error": "..."}`，前端直接展示 `error` 字段即可。

常见 400 文案：

- `source_genome 和 target_genome 必填`
- `chrom 必填`
- `start 必须是整数`
- `区间非法：需要 1 <= start <= end`
- `tool 必须是 liftover 或 crossmap`
- `gene_ids 不能为空`

---

## 7. 性能与部署注意

1. **crossmap 索引是进程内缓存**：服务启动后第一次 `tool=crossmap` 请求会解析 chain（14MB 约 19s），之后同一进程内都是毫秒级。后端可用环境变量 `ID_MAP_PRELOAD_CHAINS=1` 在启动时后台预热，前端无需感知。
2. **多进程部署时每个进程各预热一次**；如果前端发现首个 crossmap 请求超时，先改用 `liftover` 或联系后端开启预热。
3. **批量请求请合并**：一次 request 传 `regions`/`gene_ids` 数组，比循环单条快得多（尤其 liftover，每次调用有进程启动成本）。
4. 单次批量上限 **5000** 条。
5. 反向转换（TM-1 → Jin668）当前不可用，`pairs` 里没有就不会出现；等后端生成反向 chain 后自动出现。

---

## 8. 联调自测命令

```bash
# 1) 看有哪些方向/工具
curl -s http://<host>/CottonOGD_api/conversion/pairs/ | jq

# 2) 单区间（liftover，最快）
curl -s -X POST http://<host>/CottonOGD_api/conversion/coordinate/ \
  -H 'Content-Type: application/json' \
  -d '{"source_genome":"G.hirsutumAD1_Jin668_HAU_v1T2T",
       "target_genome":"G.hirsutumAD1_TM-1_HAU_v1.1",
       "tool":"liftover","chrom":"Ghjin_A01","start":18209,"end":20827}' | jq

# 3) 基因 ID
curl -s -X POST http://<host>/CottonOGD_api/conversion/geneid/ \
  -H 'Content-Type: application/json' \
  -d '{"source_genome":"G.hirsutumAD1_Jin668_HAU_v1T2T",
       "target_genome":"G.hirsutumAD1_TM-1_HAU_v1.1",
       "tool":"crossmap","gene_ids":["Ghjin_A01g000010"]}' | jq
```

预期：`Ghjin_A01:18209-20827 → Ghir_A01:11640-14258`；
`Ghjin_A01g000010 → Ghir_A01G000010`、`Ghjin_D01g000010 → Ghir_D01G000010`。

---

## 9. 已知限制

- 只支持 chain 的原生单方向；反向需等后端补反向 chain。
- `map_ratio` 仅 `tool=crossmap` 提供；`tool=liftover` 时恒为 `null`。
- liftOver 的 `mapped` 结果可能包含 chain 间隙（工具会合并输出），精度信息不如 crossmap；需要精确比例时请用 `crossmap`。
- 测试阶段数据来自 `WorkFile/test/TM-1_JIN668`；正式链落地后路径切换由后端完成，接口不变。
