---
name: annotation-index
description: 注释描述索引系统——五源注释（UniProt/InterProScan/eggNOG/UniFIRE/iTAK）的 SQLite 字典构建、发布安装、查询服务与命名空间约定
---

# 注释描述索引系统 (Annotation Index)

> 详细交接文档：`docs/backend/ANNOTATION_INDEX_HANDOFF.md`（架构、命令、陷阱、待办全在这里）。
> 本 skill 是操作速查。GO/KEGG 富集是另一套系统，见 `annotation` skill。

## 何时调用

- 构建/校验/发布/安装注释字典（annotation_* 管理命令）
- 改动 `server/annotation_index.py`、`server/annotations/dictionary.py`、`api/annotations/` 字典相关接口
- 处理 gene_annotation_v2 / annotation_entry 数据写入
- 排查注释查询 missing / INDEX_NOT_READY 问题

## 何时调用

- 构建/校验/发布/安装注释字典（annotation_* 管理命令）
- 改动 `server/annotation_index.py`、`server/annotations/dictionary.py`、`api/annotations/` 字典相关接口
- 处理 gene_annotation_v2 / annotation_entry 数据写入
- 排查注释查询 missing / INDEX_NOT_READY 问题

## 关键文件

| 文件 | 作用 |
|------|------|
| `backend/CottonOGD/server/annotation_index.py` | 版本管理 + SQLite 只读查询 + 完整性检查 |
| `backend/CottonOGD/server/annotations/dictionary.py` | Redis 缓存查询 + gene/OG 注释 + iTAK（MySQL） |
| `backend/CottonOGD/management/commands/annotation_extract_ids.py` | 提取实际使用 ID（interproscan/eggnog 走环境变量指定结果文件） |
| `backend/CottonOGD/management/commands/annotation_build_index.py` | 构建 SQLite 字典（单来源不影响其他来源） |
| `backend/CottonOGD/management/commands/annotation_index_{validate,stats,publish}.py` | 校验/统计/发布 |
| `backend/CottonOGD/management/commands/annotation_install.py` | 安装发布包 + 版本切换/回滚 |
| `backend/scripts/import/extract_full_annotation_ids.py` | 全量提取三类（uniprot/interproscan/eggnog）去重条目，输出 temp JSON |
| `backend/scripts/import/unified_annotation_import.py` | 全量导入三来源注释到 gene_annotation_v2（幂等，分基因组执行） |
| `backend/scripts/annotation/domain_extract.py`、`eggnog_extract.py` | 独立提取脚本（domain_extract.py 提取 InterProScan，输出 interproscan.json，metadata 带 interproscan:true；与命令内提取器逻辑一致） |

## 操作速查（全量三来源）

```bash
cd /data/web/CottonOGD/OGD/backend
# 1) 全量提取三类去重条目（原始数据在 data/annotation_db 下）
python scripts/import/extract_full_annotation_ids.py
# 输出: temp/annotation_index_ids/{uniprot,interproscan,eggnog}.json

# 2) 构建三个来源的 SQLite 字典（单来源构建，manifest 需手动合并三个来源）
export ANNOTATION_INTERPRO_DOMAIN_TSV=/data/web/CottonOGD/OGD/backend/data/annotation_db/intrtproscan/inspr6.tsv
export ANNOTATION_EGGNOG_ANNOTATIONS=/data/web/CottonOGD/OGD/backend/data/annotation_db/eggnog/eggnog.emapper.annotations
python manage.py annotation_build_index --source uniprot --version v1.0.0
python manage.py annotation_build_index --source interproscan --version v1.0.0
python manage.py annotation_build_index --source eggnog --version v1.0.0
# 3) 手动合并 manifest.json 与 build_report.json 的 sources（构建命令只写最近一次来源）
python manage.py annotation_index_validate --version v1.0.0   # 三来源 ok；unifire 缺属预期
python manage.py annotation_index_stats --all

eggnog 新布局：`eggnog.emapper.annotations` 为**全局合并单文件**，query 列是**内部ID**（需走 SequenceIDs 映射，与 InterProScan 同链路）；旧按基因组文件仍可作备用。

## API

- `POST /CottonOGD_api/api/v1/annotations/dictionary/{one,many}/`（source=uniprot/interproscan/eggnog/unifire）
- `GET .../annotations/gene/?db_id=<genemaster.id>`、`GET .../annotations/orthogroup/?og_id=`、`GET .../annotations/itek/`
- missing 语义：字典无此 accession → `MISSING`；字典文件/版本缺失 → `INDEX_NOT_READY`（不报错）

## 命名空间（踩坑记录，务必遵守）

- `gene_annotation_v2.gene_id` = **genemaster.id**（数字），不是 species.id
- `orthofinder_og_gene.geneid` = 基因名（带 `.1` 后缀）；genemaster.geneid 无后缀，关联用 LIKE `名.%`
- interproscan accession 保留成员库命名空间（PF00319/PTHR19836/G3DSA:x.y.z…），取 InterProScan tsv 第 5 列；metadata 带 `interproscan:true` 标志
- eggnog accession = OG id 去 `@tax`；提取必须跳过 `#query` 表头行；新布局 query 为内部ID
- emapper query = 内部ID（新全局布局）/ 原始蛋白ID（旧按基因组布局）；InterProScan query = 内部 ID（需 id_map→SequenceIDs 两步转换）

## 已知陷阱（勿复发）

- `gene_annotations` 的 SQL 列序：accession 是 `row[7]`（row[6] 是 source_id）
- Django 命令的业务 `--version` 与内置 action 冲突：需自定义 `create_parser` 移除
- 构建命令只删本次来源的 sqlite；manifest/build_report 只记录最近一次构建来源，全量三来源需手动合并
- 构建后 `annotation_index_validate --version` 会因未构建的来源（如 unifire）返回 ok=False，属预期；校验各字典 integrity 即可
- eggnog 软链改指后，仍在跑旧按基因组布局的导入会因旧路径失效报 FileNotFoundError；新脚本自动探测全局布局避免此问题
- 全量导入需连接重试：MySQL 空闲超时断连既抛 `OperationalError(2013)` 也抛 `InterfaceError(0,'')`，脚本已做重连重试+剔除已写入行，避免重复/死循环
