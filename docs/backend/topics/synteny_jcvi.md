# 基因组共线性（jcvi MCscan）交接文档

> 状态：后端管线 + API 已完成并跑通（测试对 `G.hirsutumAD1_TM-1_HAU_v1.1 → G.hirsutumAD1_TM-1_ZJU_v1.1T2T`）。
> 前端 ECharts 组件尚未实现，本文给出数据契约与组件选型规范。
> 2026-12-01 已按 v1 重构同步：接口前缀为 `/CottonOGD_api/api/v1/synteny/`，
> 实现位于 `server/synteny/service.py` + `api/synteny/`。

---

## 1. 目标与结论

- 用 **jcvi（Tang Haibao, Python 版）MCscan** 计算两个基因组的基因级共线性，基因组取 id_map 使用的同一套基因组对（`WorkFile/metadata/cotton_core_liftover_pairs.tsv`）。
- 采用 **Snakemake 批量预计算**：整基因组共线性图在计算阶段就画好并转成 **base64 矢量 SVG**；同时产出 **ECharts 可直接渲染的 Sankey 数据**。
- 微共线性（一个或多个基因）由 **API 按需返回 ECharts 数据**，前端负责绘图。
- **本 API 不再使用 SyRI 数据**：`genome_synteny` 已完全改为读 jcvi 预计算结果，SyRI 表 `genome_synteny` 不再被该端点查询；`genome_api.py` 中旧的 SyRI 版 `genome_synteny` 视图已删除。

---

## 2. 输入数据（复用上游规则产物，不复制大文件）

| 用途 | 文件 | 说明 |
|---|---|---|
| 蛋白序列 | `WorkFile/results/{genome}/longest/pro_longest.fasta` | Snakemake `longest_protein` 规则的**每基因最长转录本蛋白** |
| 基因结构 | `WorkFile/results/{genome}/sequences/genes.fixed.gff` | Snakemake `fix_gff` 产出的**过滤后 GFF** |
| 基因组对 | `WorkFile/metadata/cotton_core_liftover_pairs.tsv` | 与 id_map 完全相同的配对表 |

`prepare_synteny_input.py` 只生成 jcvi 需要的 `.bed`，`.pep` 用**符号链接**指向 `pro_longest.fasta`，不会复制几十 MB 的序列文件。

### 基因 ID 约定

- jcvi 的 `blastfilter` 默认会去掉转录本后缀（`Ghir_A01G000010.1 → Ghir_A01G000010`）。
- 因此 BED 统一写**基因级 ID（去掉 `.N` 后缀）**，与 jcvi 过滤后的名字一致。
- `pro_longest.fasta` 已是每基因一条最长转录本，去后缀不会产生歧义。
- 微共线性 API 两种写法都接受：`Ghir_A01G000010` 或 `Ghir_A01G000010.1`。

---

## 3. 计算管线（Snakemake）

### 3.1 开关（`WorkFile/config.yaml`）

```yaml
synteny:
  enabled: true
  results_dir: results/synteny          # 相对 base_dir
  pairs: test                           # 'test' | 'all' | 显式 [[source, target], ...]
  test_pairs:
  - [G.hirsutumAD1_TM-1_HAU_v1.1, G.hirsutumAD1_TM-1_ZJU_v1.1T2T]
  python: /data/web/CottonOGD/OGD/backend/venv/bin/python
  jcvi_python: /data/web/CottonOGD/OGD/backend/venv/bin/python
  cpus: 8
  mem_mb: 16000
```

`pairs: test` 只跑 `test_pairs`；`pairs: all` 跑 TSV 中全部方向；也可直接写列表。

### 3.2 规则（`WorkFile/workflow/rules/synteny.smk`）

1. `prepare_synteny_input`：`pro_longest.fasta` + `genes.fixed.gff` → `results/synteny/input/{genome}.pep`（软链）+ `{genome}.bed`。
2. `run_synteny`：调用 `calc_synteny_data.py`，产出
   - `results/synteny/{source}_to_{target}/synteny.json`
   - `results/synteny/{source}_to_{target}/figures/{dotplot,depth}.svg`
3. `all_synteny`：聚合所有配置的配对。

### 3.3 运行

```bash
cd /data/web/CottonOGD/OGD/WorkFile
# 先干跑确认 DAG
/data/web/CottonOGD/OGD/backend/venv/bin/python -m snakemake -n all_synteny
# 正式运行
/data/web/CottonOGD/OGD/backend/venv/bin/python -m snakemake all_synteny -j 16 --cores 16
```

> Snakemake 安装在 backend venv（9.21.1）；系统里的 `snakemake` 命令指向的 Python 环境没有该包，必须用上面的 `python -m snakemake`。

### 3.4 jcvi 实际调用顺序

```text
# 准备（prepare_synteny_input.py，复用 jcvi 自带工具）
python -m jcvi.formats.gff bed --type=mRNA --key=ID --primary_only <gff> -o <bed>.raw
  # 再把第 4 列 isoform 后缀 (.N) 去掉，得到基因级 BED
python -m jcvi.formats.fasta format <pro_longest.fasta> <pep>.fmt  # 干净表头
  # 软链 <genome>.pep -> <pep>.fmt（不复制序列）

# 共线性（calc_synteny_data.py）
jcvi.compara.catalog ortholog --dbtype prot --cpus N <safe_source> <safe_target>
  → {s}.{t}.last / .last.filtered / .anchors / .lifted.anchors
jcvi.compara.synteny screen {s}.{t}.anchors {s}.{t}.anchors.new \
    --minspan 30 --simple --qbed={s}.bed --sbed={t}.bed
  → {s}.{t}.anchors.new      （### 分块 + 基因对，供解析）
  → {s}.{t}.anchors.simple   （6 列块文件，备用）

# 图（render_figures，写入 {pair}/figures/，只画 dotplot + depth 两张）
jcvi.graphics.dotplot {s}.{t}.anchors.new --qbed {s}.bed --sbed {t}.bed \
    --format svg --figsize 12x12 --nochpf --outfile figures/dotplot.svg
  # --nochpf：默认 jcvi 会把染色体名截断成 "C01" 这类简称，加该参数后
  # 坐标轴显示 bed 里的真实染色体 ID（如 Chr01）。
  # --format svg：jcvi 原生支持矢量输出（GRAPHIC_FORMATS 含 svg）。
depth（进程内调用 jcvi.compara.synteny.depth）--histogram \
    --qbed source.bed --sbed target.bed {s}.{t}.anchors
  # depth 用 bed 文件名当基因组名（标题与坐标轴），故传 source.bed / target.bed
  # 两个软链别名，图上显示 source / target 而不是基因组全名。
  # depth 把输出写到 anchorfile 旁边（{pep_dir}/{s}.{t}.depth.*），文件名取自
  # anchorfile 干名并去掉 .anchors。jcvi 硬编码 ".pdf"，但其 savefig 按扩展名
  # 选 matplotlib 格式，所以脚本在进程内替换 jcvi.graphics.base.savefig，
  # 把扩展名改成 .svg —— matplotlib 直接写矢量 SVG，无需再转 PDF。
```

### 3.5 踩过的坑（重要）

| 问题 | 原因 | 处理 |
|---|---|---|
| `FileNotFoundError: 'G.bed'` | jcvi 用 `.` 切分文件名，基因组 ID 带 `.`（`..._v1.1`）会截断 | `safe()` 把 `.` 换成 `_`，在运行目录建同名软链给 jcvi 用；JSON 里仍保留真实 ID |
| `A total of 0 anchor was found` | `blastfilter` 去掉了 `.1` 后缀，而 BED 里仍是 `.1`，名字全部对不上 | BED 写基因级 ID（去后缀） |
| `mcscan` 打印帮助后退出 | `synteny mcscan` 需要 `bed + anchors` 两个参数，不是生成 blocks 的命令 | 改用 `synteny screen` 生成 `.anchors.new/.simple` |
| dotplot 染色体名显示成 "C01" | jcvi 默认 `chpf` 会把 seqid 截断成首字母+数字 | 加 `--nochpf`，显示 bed 里的真实染色体 ID |
| depth 图标题是基因组全名 | jcvi 用 bed 文件名作为基因组名 | 传 `source.bed` / `target.bed` 别名软链 |
| 输出写到了 `input/results/...` | 脚本中途 `chdir(pep_dir)`，Snakemake 传的是相对路径 | 进 `main()` 先把 `--out-json/--image-out` 转绝对路径 |

---

## 4. 产物数据契约（`synteny.json`）

```jsonc
{
  "source_id": "G.hirsutumAD1_TM-1_HAU_v1.1",
  "target_id": "G.hirsutumAD1_TM-1_ZJU_v1.1T2T",
  "block_count": 1677,
  "gene_count": 111547,

  "sankey": {
    "nodes": [
      { "name": "Ghir_A01", "genome": "source", "chr": "Ghir_A01" },
      { "name": "GhChrA01",  "genome": "target", "chr": "GhChrA01" }
    ],
    "links": [
      { "source": "Ghir_A01", "target": "GhChrA01", "value": 2034, "block_id": "Ghir_A01->GhChrA01" }
    ]
  },

  "blocks": [
    { "block_id": "blk1", "score": null,
      "source_genes": ["Ghir_A01G000030", "..."],
      "target_genes": ["GhChrA01G000020", "..."] }
  ],

  "figures": {
    "dotplot":   "data:image/svg+xml;base64,PHN2ZyB4bWxucz0i...",
    "depth":     "data:image/svg+xml;base64,PHN2ZyB4bWxucz0i..."
  },

  "gene_index": {
    "Ghir_A01G000030": {
      "genome": "source", "chr": "Ghir_A01", "start": 23155, "end": 23362,
      "strand": "+", "block_id": "blk1", "order": 0
    }
  }
}
```

- `sankey`：染色体级流向；`value` 为该染色体对上的共线性基因数（取块内两侧基因数的较小值）。
- `blocks`：基因级共线性块（`.anchors.new` 解析结果）。
- `figures`：两张 jcvi 图，均为 base64 **矢量 SVG**（data URI）：
  - `dotplot`：锚点散点图（anchor dot plot，source × target），坐标轴为真实染色体 ID；
  - `depth`：共线性深度直方图，图中基因组名显示为 source / target。
  SVG 内文字以字形路径（glyph path）内嵌，不依赖外部字体；前端 `<img>` / `el-image`
  放大不糊。同时对应文件也写入 `results/synteny/{source}_to_{target}/figures/{dotplot,depth}.svg`。
- `gene_index`：基因 → 位置 + 所属块 + 块内顺序；微共线性 API 全靠它做 O(1) 查询。

本测试对实测：`blocks=1677`、`gene_index=111547`、sankey `nodes=53`、`links=472`。各张 `figures` 体积（base64 前）：dotplot ≈ 1.3 MB，depth ≈ 45 KB。各段 JSON 体积：sankey ≈ 41 KiB，blocks ≈ 4.3 MiB，gene_index ≈ 15.6 MiB。

---

## 5. API 契约（`backend/CottonOGD/api/synteny/` + `server/synteny/service.py`）

路由注册在 `backend/CottonOGD/api/synteny/urls.py`，前缀 `/CottonOGD_api/api/v1/`。

### 5.1 `GET|POST /CottonOGD_api/api/v1/synteny/genome/`（接管旧端点）

参数：

| 参数 | 必填 | 说明 |
|---|---|---|
| `source` / `target` | 是 | 基因组 ID（与管线目录名一致） |
| `reference_genome` / `query_genome` | 别名 | 兼容旧前端字段名 |
| `chromosome` | 否 | 只看锚定在该 source 染色体上的块（此时一定返回 `blocks`） |
| `include_blocks` | 否 | `true` 时返回完整 `blocks`（约 4.3 MiB，默认不返回） |

返回：`source_id, target_id, chromosome, block_count, gene_count, sankey, figures`（两张图的 base64 data URI），按需带 `blocks`。

- 该端点**不再查询 SyRI 的 `genome_synteny` 表**，也不再使用 `Variation_type`。
- 未预计算时返回 `404`，并附带当前可用配对的 `pairs` 列表。

### 5.2 `GET|POST /CottonOGD_api/api/v1/synteny/micro/`

参数：

| 参数 | 必填 | 说明 |
|---|---|---|
| `gene_ids` | 是 | 逗号分隔或 JSON 数组；支持带/不带 `.N` 后缀 |
| `source` / `target` | 否 | 不传则自动在所有已预计算配对中查找包含该基因的配对 |

返回：

```jsonc
{
  "source_id": "...", "target_id": "...",
  "query_genes": ["Ghir_A01G000030"],

  "graph": {
    "nodes": [
      { "id": "Ghir_A01G000030", "genome": "source", "chr": "Ghir_A01",
        "start": 23155, "end": 23362, "strand": "+",
        "block_id": "blk1", "order": 0 }
    ],
    "links": [
      { "source": "Ghir_A01G000030", "target": "Ghir_A01G000040", "block_id": "blk1" }
    ]
  },

  "tracks": {
    "source": [
      { "id": "...", "chr": "...", "start": 0, "end": 0, "strand": "+",
        "block_id": "blk1", "order": 0, "query": true }
    ],
    "target": [ ... ]
  }
}
```

- `graph.links` 为**同一块内相邻基因**的共线关系（只返回与查询基因同块的边）。
- `tracks` 返回该块在两侧基因组的完整有序基因列表，`query=true` 标记用户输入的基因，用于画基因轨道。
- 轨道已按 `(chr, start)` 排序。

### 5.3 `GET|POST /CottonOGD_api/api/v1/synteny/block/`（双/单基因组基因→块查询）

用途：前端传入**两个基因组各自的若干基因 ID**（也可只传一侧），找出命中这些基因的共线性 block。

参数：

| 参数 | 必填 | 说明 |
|---|---|---|
| `source_genes` | 至少一侧 | source 基因组基因 ID（逗号分隔或 JSON 列表） |
| `target_genes` | 至少一侧 | target 基因组基因 ID |
| `source` / `target` | 否 | 不传则自动在所有已预计算配对中查找命中的配对 |

返回：

```jsonc
{
  "source_id": "...", "target_id": "...",
  "source_genes": [...], "target_genes": [...],
  "resolved_source": ["Ghir_A01G000030", ...],   // 实际命中的 canonical id（去 .N）
  "resolved_target": [...],
  "missing_source": ["Ghir_ZZZ999999"],           // 未在 index 中找到的
  "missing_target": [],
  "block_count": 1,
  "blocks": [
    {
      "block_id": "blk1", "score": null,
      "source_genes": ["Ghir_A01G000030", ...],   // 整块基因
      "target_genes": ["GhChrA01G0002", ...],
      "matched_source_genes": [...],              // 命中该块的 source 侧子集
      "matched_target_genes": [...]               // 命中该块的 target 侧子集（单传一侧时为空）
    }
  ]
}
```

- 命中条件：block 在**调用方实际提供的每一侧**都至少含一个查询基因。
- **允许只传一侧**：如只传 `source_genes`，返回所有含这些 source 基因的块（此时 `matched_target_genes` 为空，但块内 target 基因仍随 `target_genes` 一并返回供前端展示）。
- 不要求一对一同源；只要两侧（或单侧）各有基因落在该 block 即返回。
- 自动识别配对时，要求该配对 `gene_index` 中对所传每侧都至少命中一个基因。

### 5.4 `GET /CottonOGD_api/api/v1/synteny/pairs/`

返回已预计算的配对：`{"pairs": [{"source": "...", "target": "..."}]}`。

### 5.4 冒烟验证（已通过）

```bash
cd /data/web/CottonOGD/OGD/backend
venv/bin/python -c "
import os,django; os.environ.setdefault('DJANGO_SETTINGS_MODULE','mysite.settings'); django.setup()
from django.conf import settings; settings.ALLOWED_HOSTS.append('testserver')
from django.test import Client
c=Client()
print(c.get('/CottonOGD_api/api/v1/synteny/pairs/').json())
print(c.get('/CottonOGD_api/api/v1/synteny/genome/?source=G.hirsutumAD1_TM-1_HAU_v1.1&target=G.hirsutumAD1_TM-1_ZJU_v1.1T2T').json()['block_count'])
print(c.get('/CottonOGD_api/api/v1/synteny/micro/?gene_ids=Ghir_A01G000030.1').json()['query_genes'])
"
```

`manage.py check` 通过，三个端点均返回 200。

---

## 6. 前端可视化规范（ECharts）

全局配色使用 dataviz 技能的分类色板（固定顺序，不循环）：

| 用途 | Light | Dark |
|---|---|---|
| source 基因组 | `#2a78d6` | `#3987e5` |
| target 基因组 | `#eb6834` | `#d95926` |
| 高亮/查询基因 | `#eda100` | `#c98500` |
| 其余强调色（依次） | `#1baf7a` `#e87ba4` `#008300` `#6250d6` `#e34948` | 对应深色档 |

- 颜色跟随“实体”（source/target 基因组），不随排序或筛选变化。
- 文本一律用文字色（主/次/弱），不要用系列色写标签；≥2 个系列必须有图例。
- 浅色背景 `#fcfcfb`，深色背景 `#1a1a19`。

### 6.1 整基因组共线性

**组件：`series.type = 'sankey'`**

- `nodes = sankey.nodes`，按 `genome` 上色（source/target 两色）。
- `links = sankey.links`，`value` 控制带宽；`lineStyle.color = 'gradient'`。
- 建议加：
  - `emphasis.focus = 'adjacency'`，悬停高亮相邻流；
  - `tooltip` 显示 `source → target : value 个共线基因`；
  - 染色体节点按自然顺序排序（A01…A13，D01…D13）。
- 若同时展示 jcvi 原图：dotplot 用 `<img :src="figures.dotplot">`，depth 直方图用 `figures.depth`（后端已生成两张图，无需前端绘图），配合 `el-image` 缩放预览。

### 6.2 微共线性

推荐**两个联动图表**：

1. **基因关系图：`series.type = 'graph'`**
   - `nodes = graph.nodes`（`symbolSize` 按是否 `query` 区分）；
   - `links = graph.links`；
   - `layout: 'none'` 时用 `tracks` 的 `order` 计算 x（左 source / 右 target 两列），共线边水平连接；或 `layout: 'force'` 做探索式展示。
2. **基因轨道：`series.type = 'custom'` + `xAxis/yAxis`（直角坐标系）**
   - x = 基因在块内的 `order`（或基因组坐标 `start`）；
   - y = 固定两行（source=1，target=0）；
   - 每个基因画一个矩形（`renderItem`），箭头表示 `strand`；
   - `query=true` 的基因用高亮色，上下两行之间的共线关系用 `series.type='line'` 逐段连接（或复用 graph 的边）。
   - 这样同一组件可同时兼容“按块内顺序”与“按基因组坐标”两种视图。

不建议用桑基图表现微共线性（基因对是 1:1 或 1:n 的局部关系，Graph/轨道图信息量更高）。

---

## 7. 改动文件清单

| 文件 | 改动 |
|---|---|
| `WorkFile/workflow/scripts/synteny/prepare_synteny_input.py` | 新增：GFF + 最长转录本蛋白 → jcvi `.bed` + `.pep`（软链）；BED 用基因级 ID |
| `WorkFile/workflow/scripts/synteny/calc_synteny_data.py` | 新增：jcvi 计算 + Sankey/blocks/gene_index/base64 图 |
| `WorkFile/workflow/rules/synteny.smk` | 新增：`prepare_synteny_input` / `run_synteny` / `all_synteny` |
| `WorkFile/Snakefile` | 按 `synteny.enabled` 引入规则 |
| `WorkFile/config.yaml` | 新增 `synteny:` 段；`nflo_max_forks` 仍保留在 id_map 段 |
| `backend/CottonOGD/server/synteny/service.py` + `api/synteny/` | v1 重构后：服务层实现 + 视图/路由（原 `views/synteny_api.py`） |
| `backend/CottonOGD/views/genome_api.py` | 删除旧的 SyRI 版 `genome_synteny`，移除 `Genome_Synteny` 导入 |
| `backend/CottonOGD/api/synteny/urls.py` | 注册 `genome/`、`micro/`、`block/`、`pairs/` 到 v1 路由 |

---

## 8. 已完成 / 待办

### 已完成

- [x] jcvi 1.6.9（backend venv）离线跑通蛋白级 MCscan。
- [x] 复用 `pro_longest.fasta` + `genes.fixed.gff`，无大文件复制。
- [x] Snakemake 预计算产出 `synteny.json`（Sankey + blocks + gene_index + base64 图）。
- [x] 图形：dotplot（锚点散点图，真实染色体 ID）+ depth 深度直方图（矢量 SVG，图上显示 source/target），均写 `figures/` 并 base64 内嵌。
- [x] `genome_synteny` 完全切换为 jcvi 数据，移除 SyRI 分支。
- [x] `microsynteny`、`synteny_block`、`synteny_pairs` API；`manage.py check` 与冒烟测试通过。

### 待办

- [ ] **前端组件**：`GenomeSyntenyView.vue` 改接新契约；新增微共线性 ECharts 组件（Sankey + Graph/Custom 轨道）。
- [ ] 前端 store `searchGenomeSynteny` 不再传 `Variation_type`，改传 `source/target`；处理 `include_blocks`。
- [ ] 批量计算：`pairs: all` 运行时间较长（每对约数分钟，LAST 为主），建议按需分批。
- [ ] 如需按染色体展示，可在前端用 `chromosome` 参数取子集。
- [ ] `gene_index` 15.6 MiB/对，若配对很多，建议后续拆分（如按染色体分文件）或加缓存层。

---

## 9. 注意事项

- 计算全程离线，不访问网络；jcvi 位于 `backend/venv`。
- 基因组 ID 里的 `.` 会破坏 jcvi 文件名推导，新增配对不用改代码（`safe()` 自动处理）。
- 图中小于 100 个基因的 scaffold 不画（避免几十条 scaffold 挤占版面），但 `sankey`/`blocks` 数据仍包含它们。
- `variation_type`/`chromosome` 等旧 SyRI 参数不再参与查询；传了也会被忽略（`chromosome` 保留为块过滤）。
