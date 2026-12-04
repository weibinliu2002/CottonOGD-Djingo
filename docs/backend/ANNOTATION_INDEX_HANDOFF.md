# 注释描述索引系统交接文档（Annotation Index）

> 状态：全量完成（uniprot/interproscan/eggnog 三本字典 + gene_annotation_v2 全量导入，247 基因组；UniFIRE 暂未构建）。
> 本文档面向后续接手的开发/运维，说明架构、操作命令、命名空间约定、已知陷阱与待办。

## 0. 全量现状（2026-11-27 完成）

- MySQL `gene_annotation_v2` 全量导入完成（247 基因组，幂等，0 traceback），各来源计数：
  - uniprot(source_id=1)：264,014 行 / `annotation_entry` 15,490 条
  - eggnog(source_id=4)：34,595,851 行 / `annotation_entry` 58,170 条
  - interproscan(source_id=17)：18,438,068 行 / `annotation_entry` 27,434 条
- SQLite 字典 v1.0.0（`index/v1.0.0/`）：uniprot.sqlite 25,886 条、interproscan.sqlite 29,359 条、eggnog.sqlite 2,525,652 条（均完整性 ok；unifire 暂缺，校验时 ok=False 属预期）
- 字典提取与构建命令：`scripts/import/extract_full_annotation_ids.py`（全量提取 uniprot/interproscan/eggnog 三类去重条目）+ `annotation_build_index --source <src>`（单来源构建，manifest/build_report 需合并三来源）

### InterProScan 来源命名与标志说明

- 各成员库内容（PF/Pfam/SM/CDD/PANTHER/CATH-Gene3D/PROSITE/PRINTS/COILS/PIRSF/HAMAP/SFLD/AntiFam… 共 17 个成员库）仍**单独存放**在 `interproscan.sqlite` 的 accession 命名空间（accession 保留成员库命名空间，如 PF00319、PTHR19836、G3DSA:2.60.40.790）。
- 所有 InterProScan 注释在 metadata 带 `interproscan: true` 标志，可据此识别为 InterProScan 来源（区别于仅按成员库聚合的原 domain 语义）。
- MySQL 侧改为**每个成员库一行 `annotation_source`**（Pfam/SMART/CDD/…，L1 的 IPR 用 `interproscan`），级别写在 `annotation_source.level`；旧单源 `interproscan`（第 17 行）与 `domain` 语义已变，`domain`/`unifire`/`interpro_l1`-`interpro_l3` 已退役。

### InterProScan 三级存储方案（2026-12 起，取代旧 single-source + `annotation_entry.level`）

| 项 | 现状 |
|---|---|
| `annotation_source` | 每个 InterProScan 6 成员库一行，名称用 IPS6 官方成员库名（`Pfam`/`SMART`/`CDD`/`PANTHER`/`PROSITE patterns`/`PROSITE profiles`/`PRINTS`/`PIRSF`/`PIRSR`/`NCBIFAM`/`HAMAP`/`SFLD`/`FunFam`/`CATH-Gene3D`/`SUPERFAMILY`/`MobiDB-lite`/`COILS`/`SignalP`/`TMHMM`/`AntiFam`/`Phobius`）；级别写 `annotation_source.level` = `L1`/`L2`/`L3`。L1（IPR）统一用 source `interproscan`（level=`L1`） |
| 级别定义 | L1=基因整体功能（InterPro IPR）；L2=结构域/蛋白家族/保守位点/指纹；L3=结构分类与辅助预测（SignalP/TMHMM/AntiFam/COILS/Phobius 等） |
| `annotation_entry` | 全表只有 `id` + `accession` + `source_id`（唯一键 `source_id+accession`）；`name`/`description`/`category`/`metadata`/`level` 列已在迁移 `0076_annotation_entry_drop_desc_columns` 物理删除，**所有来源**的描述一律走 SQLite 字典 |
| `gene_annotation_v2` | `gene_id` + `annotation_entry_id` + `source_id` + `extra`；`extra` 仅存 `{"ipr":"IPRxxxxxx"}`（L2/L3 关联到同基因的 L1），不存坐标/Score/E-value/GO/Pathway |
| 迁移 | `migrate_interproscan_tiers`（把 legacy `domain` 行重建到各成员库 source，键集分页流式扫描，规避 read_timeout=60s）→ `0077_interproscan_source_normalize`（删除 `interpro_l1`/`l2`/`l3` 行、IPS5→6 改名 `tigrfams`→`ncbifam`、`gene3d`→`CATH-Gene3D`、补齐成员库行并标 level）→ `set_interproscan_source_levels`（幂等保障行存在与官方描述） |
| 代码入口 | `server/annotations/interproscan/`：`config.py`（成员库↔level 映射，唯一真源）、`parser.py`（15 列 TSV 解析，只留 6 个功能字段）、`pipeline.py`（建三级→去重→关联→入库） |

一级描述来源：字典额外输出 IPR 级条目（`accession=IPRxxxxxx`，name/description=IPR 描述），
供 L1 从 SQLite 字典解析 InterPro 描述。

## 1. 系统架构

三层数据分工（GO/KEGG 不在此系统内，见 `annotation` skill）：

| 层 | 存储 | 内容 |
|----|------|------|
| 公共实体 + 基因关联 | MySQL | `AnnotationEntry`（**只有 `accession` + `source_id`**，唯一键 `source_id+accession`）、`GeneAnnotation`（`gene_annotation_v2` 表，InterProScan 行 evalue/score/hit_rank 为空、`extra` 仅存 IPR 关联）、iTAK 直接用 `Family` 表（无 SQLite 字典） |
| 描述字典 | SQLite（只读） | 4 本：`uniprot.sqlite` / `interproscan.sqlite` / `eggnog.sqlite` / `unifire.sqlite` |
| 查询缓存 | Redis | key 含索引版本号；Redis 不可用自动回退 SQLite 直查 |

**存储分离原则**：`AnnotationEntry` 只存公共实体（跨基因复用，**不含任何描述列**），
`GeneAnnotation` 只存基因-实体关系。**所有来源（uniprot/eggnog/interproscan）的 name/description/
category/metadata 一律只存 SQLite 字典**，MySQL 侧不冗余：查描述必须走
`annotations/dictionary/{one,many}/`（或服务层 `server/annotations/dictionary.py`）。
不复制 GO/KEGG，不把 eggNOG OG 当 OrthoFinder OG，不修改既有 OrthoFinder 结果表。

### 目录结构（路径集中在 settings，禁止绝对路径入库）

```
backend/data/annotation_db/
├── index/                    # ANNOTATION_INDEX_DIR（settings.py）
│   ├── current -> v1.0.0     # 版本符号链接
│   └── v1.0.0/
│       ├── uniprot.sqlite    # 各来源字典，schema: dictionary(id, accession, name, description, category, metadata)
│       ├── interproscan.sqlite  # InterProScan 来源字典（含全部成员库，metadata 带 interproscan:true）
│       ├── eggnog.sqlite
│       ├── unifire.sqlite    # （试点中暂缺）
│       ├── manifest.json     # 版本清单（三来源）
│       └── build_report.json # 构建报告（三来源）
├── eggnog/ -> /data/wbliu/data/CottonOGD/Function2/eggnog/eggnog_result/   # 原始结果（只读，新全局 eggnog.emapper.annotations）
├── intrtproscan/ -> .../unifire/work/<hash>/results/                    # InterProScan 结果（只读）
├── uniprot/    -> .../Function2/uniprot/result/                         # UniProt 结果（只读）
└── id_cov/     # unique.id_map.tsv（列式 id 映射）等
```

## 2. 操作命令（backend 目录下执行，全量三来源）

```bash
cd /data/web/CottonOGD/OGD/backend

# 1) 全量提取三类去重条目（原始数据在 data/annotation_db 下）
#    uniprot: Function2/uniprot/best_hits.m8 + unique_proteins_map.txt
#    interproscan: intrtproscan/inspr6.tsv（覆盖全部成员库，metadata 带 interproscan:true）
#    eggnog:  eggnog/eggnog.emapper.annotations（全局单文件，query=内部ID）
python scripts/import/extract_full_annotation_ids.py
# 输出: temp/annotation_index_ids/{uniprot,interproscan,eggnog}.json

# 2) 构建三个来源的 SQLite 字典（单来源构建不影响其他来源文件）
python manage.py annotation_build_index --source uniprot --version v1.0.0 [--batch-size 20000]
python manage.py annotation_build_index --source interproscan --version v1.0.0 [--batch-size 20000]
python manage.py annotation_build_index --source eggnog --version v1.0.0 [--batch-size 20000]
# interproscan 额外：追加 IPR 级描述条目（accession=IPRxxxxxx，三级体系 L1 用）
python manage.py annotation_build_index --source interproscan --version v1.0.0 \
    --merge-json temp/interproscan_ipr_terms.json
# 注意：构建命令只写最近一次构建的来源，需手动合并 manifest.json / build_report.json 的 sources

# 3) 校验 / 统计（unifire 未构建时 validate ok=False 属预期，各字典 integrity ok 即可用）
python manage.py annotation_index_validate --version v1.0.0
python manage.py annotation_index_stats --all

# 4) 发布（tar.zst 包 + SHA256 + manifest）
python manage.py annotation_index_publish --version v1.0.0 --output <输出目录>

# 5) 安装（校验→解压→integrity→版本目录+current 切换；失败不影响现有索引；--rollback 回滚）
python manage.py annotation_install --archive CottonOGD_annotation_v1.0.0.tar.zst

# 6) InterProScan 三级迁移（生产库：每成员库一行 source + annotation_source.level）
python manage.py migrate_interproscan_tiers --batch-size 5000   # 默认，按 gene_id 键集分页，避开 read_timeout=60s
python manage.py migrate_interproscan_tiers --dry-run           # 只统计，不写库
python manage.py migrate_interproscan_tiers --force             # 清空目标 source 后全量重建
python manage.py migrate_interproscan_tiers --max-genes 1000    # 冒烟测试

# 7) InterProScan 成员库 source 行保障（幂等；确保行存在并标 level/官方描述）
python manage.py set_interproscan_source_levels --dry-run
```

eggnog 新布局注意：`eggnog.emapper.annotations` 为**全局合并单文件**（约 1.44GB、252 万条、覆盖 256 个基因组内部ID），query 列是**内部ID**（需走 SequenceIDs 映射，与 InterProScan 同链路）；旧按基因组文件 `eggnog_annoation/eggnog/<genome>/*.emapper.annotations`（query=原始蛋白ID）仍可作备用。

注意：
- `--source` 大小写不敏感；有效值 `uniprot/interproscan/eggnog/unifire`（`domain` 已统一重命名为 `interproscan`）。
- 构建只删除**本次来源**的旧 sqlite，再写入；manifest/build_report 只反映**最近一次构建**的来源集合，全量三来源需手动合并。
- 完整性检查要求四本字典齐全——试点期/UniFIRE 未构建时 `validate` 返回 False 属预期，各已构建字典 integrity 均 ok 即可用。
- 提取结果缓存在 `backend/temp/annotation_index_ids/<source>.json`（JSON，含 details），供构建/统计复用。
- 全量导入（unified_annotation_import.py）幂等，连接断连已做重试；软链改指后旧布局导入会 FileNotFoundError，新脚本自动探测全局 eggnog 布局避免。
- InterProScan 字典提取脚本：`scripts/annotation/domain_extract.py`（流式提取单来源结果文件，输出 interproscan.json，metadata 带 `interproscan:true`）；全量提取用 `extract_full_annotation_ids.py`（合并三类）。

## 3. 查询服务

### 服务层

| 文件 | 职责 |
|------|------|
| `backend/CottonOGD/server/annotation_index.py` | 版本管理（current 符号链接/最新版本回退）、SQLite 只读查询（`mode=ro` URI）、批量 IN 查询（CHUNK=900 防变量上限）、完整性检查 |
| `backend/CottonOGD/server/annotations/dictionary.py` | Redis 版本化缓存 + 回退；`lookup_one/lookup_many`；`gene_annotations`（MySQL 关联→批量 SQLite 补描述）；`orthogroup_annotations`；`itak_classification`（直接 MySQL Family 表） |

### API（信封见 docs/backend/api/）

| 路径 | 说明 |
|------|------|
| `POST /CottonOGD_api/api/v1/annotations/dictionary/one/` | `source` + `accession`，返回 found/entry/missing |
| `POST /CottonOGD_api/api/v1/annotations/dictionary/many/` | `source` + 逗号分隔 `accessions`，缺生成 missing 列表 |
| `GET /CottonOGD_api/api/v1/annotations/gene/` | `db_id`（genemaster.id）+可选 `source` |
| `GET /CottonOGD_api/api/v1/annotations/orthogroup/` | `og_id` |
| `GET /CottonOGD_api/api/v1/annotations/itek/` | `db_id`/`gene_id`/`genome`/`family`/`category` |

**缺失语义**：字典里无此 accession → `missing="MISSING"`；字典文件缺失/版本不可用 → `missing="INDEX_NOT_READY"`。未构建的源不报错，返回 INDEX_NOT_READY。

### 测试

`python manage.py test CottonOGD.tests.test_annotation_index -v2`（用 `mysite.test_settings` + LocMemCache 避免 Redis 污染）。

## 4. 命名空间约定（重要，踩过坑）

| 数据 | 命名空间 |
|------|---------|
| `gene_annotation_v2.gene_id` | **genemaster.id**（数字主键），不是 species.id |
| `orthofinder_og_gene.geneid` | 基因名字符串（带版本后缀如 `Ghir_A01G013020.1`），经 genemaster.geneid 关联时**不带后缀**，需 LIKE `基因名.%` |
| `annotation_entry.accession`（uniprot） | UniProt accession（如 Q9M1K3） |
| `interproscan.sqlite` accession | **保留成员库命名空间**：PF00319 / SM00432 / PTHR19836 / G3DSA:2.60.40.790 / MF_00537 等，直接取 InterProScan tsv 第 5 列；metadata 带 `interproscan: true` 标志；额外输出 IPR 级条目（accession=IPRxxxxxx，name/description=IPR 描述，metadata `interproscan:true`），供三级体系 L1 从字典解析 InterPro 描述 |
| `eggnog.sqlite` accession | eggNOG OG id（去 `@tax` 后缀，如 2E4EA）；metadata 保留 query/seed_ortholog/eggNOG_OGs/evalue/score |
| eggNOG emapper query 列 | 原始蛋白 ID（可直接入 OG）；InterProScan query 列是**内部 ID**，需经 id_map → SequenceIDs 两步转换 |

### TM-1 试点数据现状

- `annotation_entry` uniprot 12,824 条；`gene_annotation_v2` 46,383 行（TM-1 v1 旧表 `gene_annotation` 迁写，genome_id=67 的 uniprot 命中；早前 14 条 gene_id=67 的错误试点残留已清理）。
- OG×v2 交集目前为空（OG 成员表 geneid 与 v2 的 genemaster.id 未打通），OG 注释接口返回 total=0 属预期，全量阶段做映射。

## 5. 已修复的 bug（历史，防复发）

| Bug | 修复 |
|-----|------|
| `api/annotations/views.py` iTAK 接口调用 `iak_classification`（拼写错误）→ 500 | 改为 `itak_classification` |
| `gene_annotations` SQL 列序取错：`row[6]` 是 source_id，accession 应为 `row[7]` → 查询结果 accession=1、全部 missing | 统一改用 row[7]，并在代码处标注列序注释 |
| `annotation_build_index` 构建时清空整个版本目录 → 单来源构建误删其他来源字典 | 只删除本次来源对应的 sqlite 文件 |
| eggNOG 提取把 `#query` 表头行当数据写进字典 | 提取时跳过首列为 `#query`/`query` 的行 |
| Django 命令内置 `--version` action 与业务 `--version` 冲突 | 三个命令用自定义 `create_parser` 移除内置 action |
| 构建后字典 name/description 为空（uniprot/interproscan/eggnog 快照全空） | 提取脚本改为从源回填字段：uniprot 从 sprot FASTA（`sp|ACC|ENTRYNAME+desc`，`|` 分隔三段）回填（25,886 条 100% 补全）；interproscan name 缺失用 IPR 描述回填、IPR 描述也缺失时 description 回退用 name；另新增 `scripts/import/interproscan_member_names.py` 解析成员库本地名称（CDD cddid.tbl、SMART smart.HMMs、PRINTS prints.kdat、PIRSR sr_uru.json+PIRSF/pirsf.dat+interpro entries.json 链接回填），把成员库可覆盖的空值全部补进 interproscan.json 后重建（双空 3,619→786）。曾尝试从 UnifyFire output.xml 回填，但其对未整合签名输出的 name 就是 accession 本身（自命名，零信息量），已在脚本加守卫剔除并回退这 20 条。2026-11-30 起经官方源补全：新增 `scripts/import/online_fill_gaps.py`（PTHR 走 EBI PANTHER API `interpro/api/entry/panther/<acc>/`，G3DSA 走 EBI CATH-Gene3D API `interpro/api/entry/cathgene3d/<acc>/`，均返回 null 时回退本地 entries.json 的 SF 子条目 description 派生；PIRSR 修复 pirsf.dat 的 `child:` 头行兼容后由成员库解析覆盖）。补全后 interproscan 双空 786→193（= 144 G3DSA + 49 PTHR），剩余 193 条经穷尽核查：本地 tsv/jsonl/output.xml/entries.json、gene3d_main.hmm、EBI 官方 API 均无名称（G3DSA 条目 tsv name='-'、ipr='-'，EBI 返回 name=null；本地 G3DSA/PTHR 父条目 name/desc 多为 null，gene3d_main.hmm NAME 行是模型 ID 非 G3DSA 编码），属源固有缺口。eggnog 缺失用 `eggnog.db` 的 `og.description` 补全（key 用去 `@` 前缀的 OG code；双空去重后仅 1,919 OG，源固有）。三字典均已重建并合并 manifest/build_report |

## 6. 待办（按优先级，当前状态 2026-11-27）

已完成的项（TM-1 v2、TM-1 试点报告、全量构建 Phase 3）已落实，不再列入：
- gene_annotation_v2 全量导入 247 基因组、uniprot/domain/eggnog 三本 SQLite 字典 v1.0.0 构建完成（见第 0 节）。

剩余待办：
1. **UniFIRE 字典**：引擎结果就绪后按 `unifire.sqlite` 构建（提取器 `_extract_unifire` 现从旧表 annotation_detail 取 UR%/PIRSR%，全量时改为读 UniFIRE 结果文件）；构建后需补进 manifest/build_report 三来源。
2. **旧表 `gene_annotation` 已删除**：通过 Django 迁移 `0064_drop_old_gene_annotation_table`（依赖 `0062_add_annotation_entry_v2`，合并节点 `0065_merge_0063_0064`）`DROP TABLE gene_annotation`；不再保留旧表，所有查询走新表 `gene_annotation_v2` + `annotation_entry`。
3. **网站集成**（Phase 4）与**迁移演练**（Phase 5）；最终验收：网站不依赖原始注释库和大 TSV 即可展示三源注释。

## 7. 硬约束（原任务要求，持续有效）

- 不未经确认删除或迁移旧表；先出审计/方案再改。
- 所有文件路径集中 Django settings（`ANNOTATION_INDEX_DIR` 等环境变量可覆盖），禁止服务器绝对路径写库。
- 某一来源构建失败不影响其他来源；构建后做 SQLite integrity check；不修改原始注释文件。
- UniProt 保留多命中；InterProScan 保留 accession 命名空间；eggNOG 区分 query/seed_ortholog/eggNOG_OGs；UniFIRE 提取规则 ID + 标准化注释 ID + name/description。
