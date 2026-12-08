# CottonOGD JBrowse 2 多基因组浏览与比较平台 —— 第一阶段：现状分析与改造方案

> 编写日期：2026-12-08
> 范围：`backend/static/jbrowse/`、`backend/CottonOGD/api|server/*`、`frontend/src/views/genome/*`、相关脚本与数据目录。
> 本文只做**检查与设计**，尚未改动任何现有配置或代码。

---

## 0. 结论摘要

现有系统已经具备大部分基础件，**不是从零开始**：

| 能力 | 现状 | 结论 |
|------|------|------|
| JBrowse 版本 | jbrowse-web **3.6.5**（自编译，含 `comparative-adapters`、`dotplot-view`、`linear-comparative-view` 等插件） | 可直接复用 |
| 单基因组浏览 | 260 个 `data/<genome>/config.json`，iframe + `?config=&assembly=&tracks=&loc=` | 保留不动 |
| GO/KEGG 轨道 | 231/260 基因组已有 eggNOG 派生的 4 条 GFF 轨道 | 复用 |
| 两两共线性 | 675 份 `pairs/<A>__<B>.json`（`MCScanSimpleAnchorsAdapter` + DotplotView） | 可复用/修正 |
| 最小二乘 PAF | 95 个 `*.paf.gz`，8 份 config 已配 `PAFAdapter` | 复用 |
| Chain 坐标转换 | 已有 `v1/conversion/*` API + 346/394 对 `liftover.chain` | 复用 |
| 多基因组（3+） | **不支持**：无统一 Assembly 注册、无动态组合、无 MultiAssemblyView 插件 | 需新建 |
| eggNOG/InterProScan 独立轨道 | GO/KEGG 已是 eggNOG 派生；InterProScan **没有可用的逐基因组 GFF，也无完整原始结果** | eggNOG 复用；InterProScan 存在数据缺口（见 §7） |
| BAM | 177 个 BAM / 62 个 `.bai`，仅 Jin668、TM-1 两个参考；TM-1 的 BAM **无索引** | 需补索引后才可展示 |
| 配置一致性 | 8 份单基因组 config 混入跨基因组轨道，其中 2 份引用未注册 Assembly | 有 bug，需修正 |

**核心判断**：不要让 254 个 config 合并成巨型文件，也不要为全部组合预生成 N² 配置。应采用
**「生成侧维护一个统一注册表 + 检索侧按需动态拼装 config」**，沿用项目既有的
「生成与检索分离」原则（与 GO/KEGG 富集升级一致）。

---

## 1. 现有实现检查

### 1.1 部署与前端加载方式

- JBrowse 静态构建位于 `backend/static/jbrowse/`，通过 Django `STATIC_URL=/assets/` 暴露为
  `/assets/jbrowse/index.html`；`mysite/urls.py` 另有 `static/jbrowse/` 直出。
- 前端 **iframe 嵌入**，不是 React 组件：
  - 单基因组：`frontend/src/views/genome/JbrowseView.vue`
    `iframe.src = /assets/jbrowse/index.html?config=data/<genome>/config.json&assembly=<g>&tracks=GFF,biological_process_annotation,...,kegg_annotation&loc=<chr>:<start>-<end>`
  - 共线性：`frontend/src/views/genome/GenomeSyntenyView.vue`
    另有一段 `?config=none&session=spec-<json>` 的**内联 session**（见 §2.3，当前写法无效）。
- 路由：`/genome/jbrowse`（`JbrowseView`）、`/genome/synteny`（`GenomeSyntenyView`）。
- `/jbrowse/large/<genome>/<file>` → `serve_large_file` → `static/jbrowse/data/<genome>/<file>`，
  支持单段 HTTP Range；`/synteny/<pair>/work/<file>` → `serve_synteny_file`。
- nginx 生产片段 `backend/scripts/nginx_api_v1.snippet` 对 `/jbrowse/large/`、`/synteny/` 设
  `add_header Accept-Ranges bytes;`。

### 1.2 config.json 结构

单基因组 `config.json`：
```
assemblies[1]  -> ReferenceSequenceTrack + BgzipFastaAdapter (/jbrowse/large/<g>/<g>.genome.fa.gz)
tracks[]       -> FeatureTrack + Gff3TabixAdapter
                  GFF / GO BP / GO CC / GO MF / KEGG（部分还有 PAF SyntenyTrack、sv_ 前缀）
defaultSession -> LinearGenomeView + 上述 FeatureTrack
```

两两 `pairs/<A>__<B>.json`：
```
assemblies[2]  -> A、B
tracks[]       -> GFF::A、GFF::B（+ 各自 GO/KEGG，理论上）+ synteny::A::B
                  adapter MCScanSimpleAnchorsAdapter（anchors + bed1 + bed2）
defaultSession -> LinearGenomeView + DotplotView(assemblyNames=[A,B], SyntenyTrack)
```
`pairs/index.json` 列出 675 个有向 pair 及首条染色体、长度、bed 名、config 路径。

### 1.3 已注册的 JBrowse 2 适配器（从 bundle sourcemap 核实）

`comparative-adapters` 插件完整可用：`MCScanSimpleAnchorsAdapter`、`MCScanAnchorsAdapter`、
`PAFAdapter`、`PairwiseIndexedPAFAdapter`、`ChainAdapter`。
其余：`BgzipFastaAdapter`、`Gff3TabixAdapter`、`BamAdapter`（alignments 插件）、`BigWigAdapter`、
`VcfTabixAdapter`（variants 插件）、`DotplotView`、`LinearSyntenyView`。
**没有 `MultiAssemblyView`**（该插件未打包）——这是「3+ 基因组同屏」的唯一硬限制，需用
「一个 session 多个 LinearGenomeView / LinearSyntenyView」实现，不能指望 MultiAssemblyView。

### 1.4 共线性 / PAF / Chain / BAM 资源实况

- **MCScan Anchor Simple**：`backend/static/synteny/<A>_to_<B>/work/` 已发布 **675** 个有向 pair；
  实时结果 `backend/data/synteny`（→ `WorkFile/results/synteny`）有 **916** 个 pair。
  文件：`<src>.<tgt>.anchors`（3 列 qName/tName/score，`###` 分块）、`.anchors.simple`
  （6 列 block 首末基因/score/strand）、`<genome>.bed`（chrom/start/end/gene/0/strand）、`synteny.json`。
- **PAF**：95 个 `static/jbrowse/data/<src>/<src>_vs_<tgt>.paf.gz`，**普通 gzip 非 BGZF**、无
  `.tbi`/`.gzi`；无表头，12+ 列标准 minimap2 PAF（`query/qlen/qstart/qend/strand/target/tlen/tstart/tend/nmatch/blocklen/mapq`，附 `cg:Z:`）。
  列 1 已被 `add_sv_jbrowse.py::swap_paf()` 交换为文件名中的 source，故 `PAFAdapter` 用
  `queryAssembly=source, targetAssembly=target`。`PAFAdapter` 通过 `fetchAndMaybeUnzip` 支持 gzip。
- **Chain**：`backend/data/Conversion/chain/<A>_to_<B>/Whole/liftover.chain`，394 对目录、**346** 对有成链；
  UCSC 12 列，**tName=source、qName=target**，同一文件含 `qStrand +/-` 链；反向需独立 run。
  现有 `v1/conversion/{pairs,coordinate,gene-ids}` API 已封装（`server/conversion/service.py`）。
  JBrowse 的 `ChainAdapter` 只能做比较轨道，**不能做坐标转换**，符合需求「Chain 不当作共线性 Track」。
- **BAM/CRAM**：无 CRAM；177 `.bam`、62 `.bai`、0 `.csi`。仅两个参考：
  `G.hirsutumAD1_Jin668_HAU_v1T2T`（110+4，55+4 有索引）、`G.hirsutumAD1_TM-1_HAU_v1.1`（52，**0 索引**）。
  均为 STAR `Aligned.sortedByCoord.out.bam`。TM-1 需补 `.bai` 才能展示。
- **VCF**：仅 GWAS 的 2 个 bgzip+tbi（`gwas_snp_890.vcf.gz`、`gwas_cnv_419.vcf.gz`），非逐基因组。
- **BigWig**：0。

### 1.5 eggNOG / InterProScan 实况

- **eggNOG 原始结果**：`/data/wbliu/data/CottonOGD/eggnog_annoation/result/`（~2071 文件，346 套），
  导出为 `*.emapper.annotations.GO.txt / KEGG_Knum.txt / KEGG_Pathway.txt / description.txt` 等。
- **eggNOG → GFF 已有**：`scripts/build_gokegg_tracks.py` 生成
  `<genome>_{biological_process,cellular_component,molecular_function}.sorted.gff.gz` 与
  `<genome>KO.sorted.gff.gz`，已软链到 `static/jbrowse/data/<genome>/` 并写入 config（231/260）。
  即「GO/KEGG 轨道」本质就是 eggNOG 注释，**不重复生成**。
- **InterProScan**：**没有逐基因组可用 GFF**（全库 0 个 interpro GFF）。逐基因组
  `WorkFile/results/genome/<g>/annotation/interproscan/output.tsv` 仅是 Nextflow 分块，
  抽样不含任何 `IPR####/PF#####`，不能直接成轨。唯一成体系的是
  `backend/data/annotation_db/index/v1.0.0/interproscan.sqlite`（6.4MB）。
  → **接入前必须先确认可用数据源**（见 §7 待决问题）。

### 1.6 基因组规模与一致性

- `backend/data/genome/`：255 个 `G.*` 基因组 + 少量支持目录。
- `backend/static/jbrowse/data/`：260 个目录，其中 255 个 `G.*` 与 data/genome 完全对齐；
  另有 4 个 `K.*`/`Ghirsutum_genome_HAU_v1.0` 两边都有；1 个只有 JBrowse 目录且无 fasta：
  `Gossypium.anomalum.V1.2.fa`。
- 实际「可比较基因组」= **255 个 `G.*`**（其余为历史/特例，保留但不纳入统一注册）。

---

## 2. 现有配置问题（需修复）

### 2.1 单基因组 config 混入跨基因组轨道，其中 2 份引用未注册 Assembly

扫描 260 份 `data/*/config.json`，8 份含多 Assembly 或跨基因组 `SyntenyTrack`（`PAFAdapter` 或
`MCScanSimpleAnchorsAdapter`），其中 **2 份是坏的**：

- `data/G.hirsutumAD1_TM-1_HAU_v1.1/config.json`：`assemblies` 只有自己，但 `SyntenyTrack` 的
  `assemblyNames=[self, G.hirsutumAD1_TM-1_ZJU_v1.1T2T]`，后者未注册。
- `data/G.hirsutumAD1_TM-1_ZJU_v1.1T2T/config.json` 同理引用 `G.hirsutumAD1_TM-1_HAU_v1.1`。

JBrowse 在解析该 track 时会因找不到 Assembly 报错/静默失败。**根因**：这些跨基因组轨道由一次性
脚本/手工写入单基因组 config，没有统一注册与校验。其余 6 份（N233/N294/N301/TM-1_WHU/Jin668/
mustelinum）虽然同时注册了双方 Assembly，但与「单基因组配置只应有一个 Assembly」的语义冲突。

**处理**：单基因组 config 回归「仅自身 Assembly + 自身轨道」；跨基因组比较统一走新的动态配置。
不采用「批量覆盖原始 config」的粗暴做法（需求明确禁止），改为**幂等脚本修正 + 校验报告**。

### 2.2 pair config 缺少 GO/KEGG 轨道（脚本 bug）

`scripts/build_jbrowse_pair_configs.py::annotation_tracks()` 用
`ANNOTATION_SUFFIXES = [('biological_process_annotation', '_biological_process.sorted.gff.gz', ...)]`
去 `os.path.exists(genome_dir/<name>)`，但真实文件名是 `<genome>_biological_process.sorted.gff.gz`
（带基因组前缀）。于是 675 份 pair config **全部只含 GFF + synteny，没有 GO/KEGG**（实测：track
种类计数为 `GFF 1350 / synteny 675`）。参数 `label` 也未使用。

**处理**：修正文件名为 `f'{genome}{suffix}'`（或直接复用单基因组 config 的 track 列表），重生成。

### 2.3 GenomeSyntenyView 的内联 session 写法无效（需实测确认）

`buildSyntenySession()` 生成 `?config=none&session=spec-{sessionAssemblies:[...], tracks:[...], views:[{type:'LinearSyntenyView', assembly:[A,B], tracks:[...]}]}`。

对照打包代码：

- `SessionLoader.loadSessionSpec()` 只消费 `{views, sessionTracks}`，**`sessionAssemblies` 被丢弃**；
  而 `config=none` 又产生空 config，因此 A/B 两个 Assembly 从未注册。
- `LaunchView-LinearSyntenyView` 期望 view spec 里有 `views: [{loc, assembly, tracks}]` 数组，
  而这里传的是 `assembly: [A, B]`，`views` 为 `undefined` → `views.map` 抛错。
- `DotplotView` 的内联写法同理要求 `views:[{assembly},{assembly}]`。

结论：该内联 session 目前**不可用**（需要运行时截图确认）。正确做法见 §3，不再依赖被丢弃的
`sessionAssemblies`，而是**用 `config=` 指向服务端动态生成的完整 config（含 assemblies +
defaultSession）**——这是 bundle 明确支持且已在单基因组/pairs 场景验证的路径。

### 2.4 pair 数据快照不一致

pair configs 由 `static/synteny`（675，11-21 快照）生成，而实时共线性服务读
`data/synteny`（916）。`pairs/index.json` 与实时能力不一致。应以**实时目录**为准重建索引。

---

## 3. 改造方案

### 3.1 总体架构（生成 / 检索分离）

```
生成侧（scripts，可重复运行，幂等）
  build_jbrowse_registry.py
    ├─ 扫描 static/jbrowse/data/<g>/ 的 fasta/fai/gzi/gff/GO/KEGG 等
    ├─ 扫描 data/synteny（MCScan）、static/jbrowse/data/*/*.paf.gz（PAF）、
    │   data/Conversion/chain（Chain）、BAM 目录
    └─ 输出 backend/data/jbrowse/registry.json
          assemblies[]: {name, fasta, fai, gzi, refs[], tracks[]}
          comparisons[{type: mcscan|paf|chain, source, target, files...}]
          bam[{genome, sample, path, index}]

检索侧（server，只读）
  server/jbrowse/registry.py     读 registry.json（带 mtime 缓存）
  server/jbrowse/config_builder.py  按 genomes[]/tracks[]/compare 拼装 config dict
  api/jbrowse/views.py           GET /v1/jbrowse/config/  返回 config JSON（非信封）
                                 GET /v1/jbrowse/registry/ 供前端列举可选 Assembly/Track/Pair
```

- **不为 254 个 Assembly 预生成组合**；`config` 端点按请求动态组合，天然支持 1..N 个基因组。
- 每个 Assembly/Track 的 ID 全局唯一：`<trackKind>::<genome>`（与 pairs 命名一致）。
- 保留现有 `data/<genome>/config.json` 与 `pairs/*.json` 作为兼容路径，不回写覆盖。

### 3.2 统一 Assembly 管理

- 注册表以 `static/jbrowse/data/<genome>/` 为真源（fasta 已软链、fai/gzi 齐全），
  不复制/移动任何 FASTA。
- 仅纳入 255 个 `G.*`；`K.*`/`Gossypium.anomalum.V1.2.fa` 标记 `legacy:true`，默认不在选择器出现。
- 记录染色体列表（读 `.fai` 的首列），供前端初始定位与校验。

### 3.3 统一 Track 管理

Track 类型与生成方式（**全部复用现有文件，不重跑分析**）：

| Track | Adapter | 来源文件 | 生成 |
|-------|---------|----------|------|
| GFF | `Gff3TabixAdapter` | `<g>.gff.gz(+tbi)` | 复用 |
| GO BP/CC/MF | `Gff3TabixAdapter` | `<g>_biological_process/...sorted.gff.gz` | 复用（eggNOG 派生） |
| KEGG | `Gff3TabixAdapter` | `<g>KO.sorted.gff.gz` | 复用（eggNOG 派生） |
| eggNOG 独立轨 | — | 与 GO/KEGG 同源，**不再单独成轨**，避免重复展示 | — |
| InterProScan | `Gff3TabixAdapter` | 需先产出逐基因组 GFF（§7） | **待数据确认** |
| BAM | `BamAdapter`（alignments 插件） | `data/RNA-seq/Bam/...` | 复用；需 `.bai` |
| VCF | `VcfTabixAdapter` | GWAS 2 个 vcf.gz | 可选，非逐基因组 |
| PAF 比较 | `PAFAdapter` | `*.paf.gz` | 复用 |
| MCScan 共线性 | `MCScanSimpleAnchorsAdapter` | `synteny/<pair>/work/*` | 复用 |
| Chain | **不进 JBrowse 轨道**；坐标转换走 `v1/conversion/coordinate/` | `liftover.chain` | 复用 |

按需加载：动态 config 只为请求的 genome/track 输出条目；不预载全部。

### 3.4 动态 config 端点

`GET /CottonOGD_api/api/v1/jbrowse/config/?genomes=A,B[,C]&tracks=GFF,GO_BP,KEGG&compare=mcscan|paf&bam=<sample>`

返回标准 JBrowse config：

```
{
  formatVersion: 1,
  assemblies: [ {name:A, sequence:{...}}, ... ],
  tracks: [ 各 genome 的注释轨 +（可选）比较轨 ],
  defaultSession: {
    name, views: [
      // 每个 genome 一个 LinearGenomeView（3+ 同屏的关键）
      {type:'LinearGenomeView', assembly:A, tracks:[...], displayedRegions:[{assemblyName:A,refName,start,end}]},
      ...
      // 两两比较：DotplotView（已由 pairs 验证）
      {type:'DotplotView', assemblyNames:[A,B], hview/vview:{...}, tracks:[syntenyId]}
    ]
  }
}
```

前端 iframe：`/assets/jbrowse/index.html?config=<encoded endpoint>&loc=...`
（单基因组仍可继续用现有 `data/<g>/config.json` 路径，零回归）。

- 端点只读 registry，**不扫目录、不写文件**，单次拼装 O(选中基因组数)。
- 对 `genomes/tracks/compare` 做白名单与存在性校验（防路径注入、防悬空 Assembly）。

### 3.5 比较数据接入

- **MCScan**：`MCScanSimpleAnchorsAdapter`，用 `<src>.<tgt>.anchors.simple` + 两个 `.bed`
  （或沿用现有 anchors 三列 + bed）。pair 存在性来自 registry（以实时 `data/synteny` 为准）。
- **PAF**：`PAFAdapter`，`queryAssembly=source,targetAssembly=target`，gzip 原生支持，无需索引/转换。
- **Chain**：不做轨道；`v1/conversion/coordinate/` 已支持区间/基因坐标转换（0-based half-open），
  前端在比较页提供「坐标转换」入口。反向转换需目标方向 chain 存在（registry 标注方向）。
- **多基因组**：DotplotView 仅支持 2 个；3+ 用多个 LinearGenomeView；线性共线性用
  `LinearSyntenyView`（defaultSession 里给正确的 `views` 结构）。

### 3.6 BAM

- 仅注册**有 `.bai`** 的 BAM（Jin668）。TM-1 的 52 个需先 `samtools index`（不改比对结果，
  仅生成索引）；是否允许补索引见 §7。
- 每条 BAM 轨关联其参考 Assembly（从 SAM header 已核实：Jin668→`Ghjin_*`，TM-1→`Ghir_*`）。
- 静态服务已支持 Range。

### 3.7 前端

- 保留 `JbrowseView`（单基因组）与 `GenomeSyntenyView`（共线性）现有页面。
- 新增/改造统一比较入口：多选基因组（1..N）→ 选择注释轨/比较数据/BAM → 生成动态 config URL →
  iframe 加载。复用现有 `useGenomeSelector`/`genomeStore`。
- 前端开发须先遵循 `frontend/CLAUDE.md` 的 `cottonogd-frontend` skill；
  构建只跑 `npm run build-only`。

---

## 4. 测试计划（对应需求第十章）

1. TM-1 单基因组浏览（现有路径回归）
2. Jin668 单基因组浏览
3. TM-1 × Jin668 双基因组（Dotplot + MCScan）
4. TM-1 + Jin668 + N206 三基因组（多 LGV 同 session）
5. GFF/GO/KEGG 正常显示
6. eggNOG 注释（即 GO/KEGG 轨）正常
7. InterProScan 轨（**依赖 §7 数据确认**）
8. BAM（Jin668；TM-1 视索引决定）
9. MCScan Anchor Simple 共线性
10. Minimap2 PAF 比对关系（PAFAdapter）
11. Chain 坐标转换（`v1/conversion/coordinate/`）
12. 不同 Assembly 的 Track 关联正确（无悬空引用）
13. 原有单基因组功能不回退

---

## 5. 修改文件清单（预计）

新增：
- `backend/scripts/build_jbrowse_registry.py`（生成注册表）
- `backend/data/jbrowse/registry.json`（生成物）
- `backend/CottonOGD/server/jbrowse/{__init__,registry,config_builder}.py`（只读检索）
- `backend/CottonOGD/api/jbrowse/{__init__,urls,views}.py` + 注册到 `api/urls.py`
- 前端：比较入口视图/组件 + `api` 封装
- `docs/backend/topics/jbrowse_multigenome_plan.md`（本文）

修改（幂等、不粗暴覆盖）：
- `backend/scripts/build_jbrowse_pair_configs.py`（修 GO/KEGG 文件名 bug；可选改为读 registry）
- 8 份多 Assembly 单基因组 config（脚本修正，保留备份）
- `backend/scripts/nginx_api_v1.snippet`（若新增动态 config 端点无需改；确认 Range 已覆盖）

不改：
- 全部 FASTA/FAI/GZI/GFF/BAM/PAF/anchor/chain 原始文件与软链
- 现有 `data/<genome>/config.json` 的路径与字段含义（除上述 8 份修正）
- 生信分析流程与参数

---

## 6. 实施顺序

1. 修 pair 脚本 bug + 校验脚本报告现有 config 异常（不覆盖）
2. `build_jbrowse_registry.py` + registry.json
3. server/jbrowse + `v1/jbrowse/config` 端点（先 curl 验证返回的 config 能被 JBrowse 加载）
4. 用 TM-1/Jin668/N206 做 §4 的 1–12 项验证
5. 前端比较入口接入
6. 推广到全部 255 基因组（脚本全量生成 registry）

---

## 7. 待决问题（需用户确认后实施）

1. **InterProScan 数据源**：全库无逐基因组 InterProScan GFF，逐基因组 `output.tsv` 分块不含
   IPR/PF 命中，唯一成体系的是 `annotation_db/index/v1.0.0/interproscan.sqlite`。
   需要用该 SQLite + 基因坐标重新生成逐基因组 GFF 轨道吗？还是暂缓 InterProScan 轨道？
2. **TM-1 的 BAM 无 `.bai`**：是否允许对 TM-1 的 52 个 BAM 执行 `samtools index`（仅建索引，
   不重跑比对）？否则 TM-1 的 BAM 轨道不可用。
3. **比较轨道默认数据源**：共线性以实时 `data/synteny`（916 pair）为准重建，还是固定使用已发布
   `static/synteny`（675 pair）快照？

---

## 8. 第二阶段实施结果（2026-12-08）

### 8.1 已落地的后端组件

| 文件 | 作用 |
|------|------|
| `backend/scripts/build_jbrowse_registry.py` | 扫描磁盘生成 `backend/data/jbrowse/registry.json`（259 Assembly、1186 注释轨、mcscan 916 / paf 99 / chain 347、BAM 仅索引齐全的基因组） |
| `backend/scripts/fix_jbrowse_single_genome_configs.py` | 幂等修正单基因组 config 中的跨基因组轨道；首次改动前备份到 `backend/data/jbrowse/backups/`（本次修正 10 份，二次运行 0 改动） |
| `backend/scripts/build_jbrowse_pair_configs.py` | 修正两个 bug：① GO/KEGG 文件名补基因组前缀；② MCScan 改用 6 列 `.anchors.simple`（bundle 中 `MCScanSimpleAnchorsAdapter` 确认按 6 列解析）。改为读实时 `data/synteny`，重新生成 675 份 pair config |
| `backend/scripts/build_interproscan_tracks.py` | 读取**逐基因组** `WorkFile/results/genome/<g>/annotation/interproscan/<g>.tsv`，用 GFF 的 mRNA/gene 坐标生成 GFF3 + tabix，软链为 `<g>_interproscan.sorted.gff.gz` |
| `backend/CottonOGD/server/jbrowse/registry.py` | 只读加载 registry（mtime 缓存） |
| `backend/CottonOGD/server/jbrowse/config_builder.py` | 按 `genomes/tracks/compare/bam/loc` 动态拼装 config |
| `backend/CottonOGD/api/jbrowse/views.py` + `urls.py` | `GET v1/jbrowse/config/`（非信封原始 JSON）与 `GET v1/jbrowse/registry/`（信封） |

### 8.2 动态 config 契约

```
GET /CottonOGD_api/api/v1/jbrowse/config/?genomes=A[,B[,C...]]
    &tracks=GFF,GO_BP,GO_CC,GO_MF,KEGG,INTERPRO
    &compare=mcscan|paf
    &bam=all|<sample1,sample2>
    &loc=ref:start-end
```

- `genomes` 必填，1..N；每个基因组一个 `LinearGenomeView`，天然支持 3+ 同屏。
- `compare` 仅在恰好 2 个基因组时生效，输出 `DotplotView`；MCScan 使用
  `MCScanSimpleAnchorsAdapter`（`.anchors.simple` + 两侧 bed），PAF 使用 `PAFAdapter`。
- `bam` 缺省不加载（避免初始化即拉取大量 BAM）；`all` 表示该基因组全部有索引的 BAM。
- `loc` 只应用于首个基因组视图。
- 返回结构为 `{formatVersion, assemblies, tracks, defaultSession}`，JBrowse 通过
  `?config=<encoded endpoint>` 直接加载，不依赖已被打包版丢弃的 `sessionAssemblies`。

### 8.3 数据源口径（按用户确认）

- **eggNOG**：GO/KEGG 轨道由逐基因组 emapper 结果生成（`eggnog_annoation/result` 下按
  `<genome>.<method>.emapper.annotations.{GO,KEGG_Knum,KEGG_Pathway}.txt` 命名，每个物种一套），
  不重跑 eggNOG，也不额外生成独立的 eggNOG track（与 GO/KEGG 同源，避免重复）。
- **InterProScan**：读取逐基因组 `WorkFile/results/genome/<g>/annotation/interproscan/<g>.tsv`；
  蛋白 ID 的 `.`/`-` 在 InterProScan 中被替换为 `X`，脚本用同一规则规范化 GFF 的 mRNA/gene ID
  建立映射。目前有完整结果的 4 个物种已生成轨道（TM-1_HAU、arboreum Shixiya1、
  gossypioidesD6、laxumD9），其余物种待 InterProScan 结果产出后重跑脚本即可自动纳入。
- **BAM**：本轮不补建 TM-1 索引，仅注册索引齐全的基因组；注册表用「索引数 ≥ 一半」过滤，
  避免出现只有零星几条的轨道。

### 8.4 前端入口

- `frontend/src/views/genome/JbrowseView.vue` 改造为统一入口：
  多选基因组（1..N）、注释轨道复选、比较方式（MCScan/PAF，仅 2 个基因组可用）、
  BAM 开关、`loc` 定位；生成动态 config URL 后交给 iframe。
- `frontend/src/views/genome/GenomeSyntenyView.vue` 的 `buildSyntenySession()` 改为调用动态
  config 端点，废弃无效的 `config=none&session=spec-...` 写法。
- 新增中英文 i18n 键（`jbrowse_select_genomes` 等 10 个），两文件同步。

### 8.5 新增基因组 / 注释 / 比较的操作方式

1. **新增基因组**：把 `<genome>.genome.fa.gz(+.fai/.gzi)`、`<genome>.gff.gz(+.tbi)` 放入
   `backend/static/jbrowse/data/<genome>/`（软链亦可），然后运行
   `python scripts/build_jbrowse_registry.py`。前端无需改代码。
2. **新增 GO/KEGG**：对已有 emapper 结果的物种运行 `python scripts/build_gokegg_tracks.py --genome <g>`，
   再重跑注册表脚本。
3. **新增 InterProScan**：确认 `WorkFile/results/genome/<g>/annotation/interproscan/<g>.tsv` 存在，
   运行 `python scripts/build_interproscan_tracks.py --genome <g>`，再重跑注册表脚本。
4. **新增共线性**：在 `backend/data/synteny/<A>_to_<B>/work/` 放入 jcvi 产物
   （`<A>.<B>.anchors.simple`、`<A>.bed`、`<B>.bed`），重跑注册表脚本；如需发布 pair 配置，
   再运行 `python scripts/build_jbrowse_pair_configs.py --pair <A>_to_<B> --force`。
5. **新增 PAF**：把 `<src>_vs_<tgt>.paf.gz` 放入 `static/jbrowse/data/<src>/`，重跑注册表脚本。
6. **新增 BAM**：BAM 与 `.bai` 放入 `backend/data/RNA-seq/Bam/<genome>/` 且命名含
   `Aligned.sortedByCoord`，重跑注册表脚本（会自动建立 static 软链）。
