# v1 端点全集

前缀：`/CottonOGD_api/api/v1/`。未特别标注的端点返回统一信封（见
[README.md](README.md)），参数既可用 query string（GET）也可用 JSON/Form
body（POST）；下表的「参数」是业务参数，认证头不在其中。

认证列：

- **公开**：匿名可访问；仍会解析有效 Bearer。
- **登录**：必须 JWT（`Authorization: Bearer <access>`）或有效的 `auth_token`
  Cookie，否则 `40101`。
- **会话**：需要匿名会话或登录会话（`POST /v1/auth/session/` 或登录创建）。

## 系统

| 方法 | 路径 | 认证 | 说明 |
|---|---|---|---|
| GET | `health/` | 公开 | 存活检查，返回 `{status:'ok'}` |
| GET | `schema/` | 公开 | OpenAPI 3（YAML 默认，`?format=json` 得 JSON） |
| GET | `docs/` | 公开 | Swagger UI |

## meta

| 方法 | 路径 | 认证 | 参数 | 返回 `data` |
|---|---|---|---|---|
| GET | `meta/species/` | 公开 | — | `{species_info}` |
| GET/POST | `meta/families/` | 公开 | `selectedGenome`/`selected_genome`、`Class`/`class`/`tf_class` | 家族信息 + TF 计数 |
| GET | `meta/orthofinder/statistics/` | 公开 | `sections`（逗号分隔）、`kind` | OrthoFinder 统计汇总 |

## search

| 方法 | 路径 | 认证 | 参数 | 返回 `data` |
|---|---|---|---|---|
| GET/POST | `search/genes/` | 公开 | 关键词：`q`、`genome_id`、`limit`(≤100)、`offset`；区间：`region=chr:start-end` 或 `chrom`/`chr`/`chromosome`+`start`+`end` | `items` + `pagination` + `query`/`region`/`match_type`/`processing_time` |
| GET | `search/indexes/` | 公开 | — | `{indexes}` |
| POST | `search/indexes/<index>/search/` | 公开 | Meilisearch 原始查询体（`q`、`filter`、`limit`…） | 索引原始响应透传 |

## genes

| 方法 | 路径 | 认证 | 参数 | 返回 `data` |
|---|---|---|---|---|
| POST | `genes/lookup/` | 公开 | `ids`（单值/分隔串/数组；兼容 `id`/`gene_id`/`db_id`）、`genome_id`、`mode=ids|summary|detail` | 解析结果 + 按 mode 附 `geneid_result`/`detail` 等 |

`genes/lookup/` 统一了旧 `geneid_result` / `geneid_summary` / `Id_map` 三个入口。

## annotations

四个端点同构，方法均为 GET/POST；`gene_id`/`gene_ids`（分隔串或数组）与
`genome_id`/`genome` 必填。

富集端点公共可选参数：`p_value_threshold`（默认 0.05）、`background`（自定义背景
基因，逗号/空白分隔）、`method`（`ora` 默认 / `gsea`）、`rank_scores`（GSEA 排序
分值，`"gene:score,..."` 或 JSON dict）。

GO 富集额外支持 `category`/`go_type`/`namespace`（`BP`/`MF`/`CC`，可逗号组合；
不传则三类一起）。富集使用本地 GMT（`data/annotation_db/enrichment/`），由
`scripts/build_enrichment_gmt.py` 预生成，按基因组缓存，支持 254+ 物种。

富集结果字段：`go_id`/`pathway_id`、`name`、`description`、`gene_ratio`、
`p_value`、`corrected_p_value`、`gene_count`、`genes`；GSEA 另含 `es`/`nes`/`fdr`。
KEGG 结果另含 `category_id`/`category_name`。返回体含 `genome`、`method`、
`input_gene_count`、`background_gene_count`、`gmt_version`、`gmt_ready`。

| 路径 | 说明 |
|---|---|
| `annotations/go/annotation/` | GO 注释 |
| `annotations/go/enrichment/` | GO 富集（BP/MF/CC 可选，ORA/GSEA） |
| `annotations/kegg/annotation/` | KEGG 注释 |
| `annotations/kegg/enrichment/` | KEGG 通路富集（ORA/GSEA） |

### 功能注释（eggNOG / InterProScan）

GET/POST；定位键 `protein_id` / `gene_id` / `db_id`（`query` 兼容）。
关系存 `gene_annotation_v2`；**所有来源的描述（name/description/category/metadata）一律来自 SQLite 字典**
（`data/annotation_db/index/<version>/<source>.sqlite`），MySQL 侧不冗余存储。

`annotation_entry` 表只存 `accession` + `source_id`（唯一键 `source_id+accession`），
描述类列已在迁移 `0076_annotation_entry_drop_desc_columns` 物理删除：
查条目描述必须走字典接口 `annotations/dictionary/{one,many}/`。

InterProScan 每个成员库各有一行 `annotation_source`（`Pfam`/`SMART`/`CDD`/...），级别写入 `annotation_source.level`（L1/L2/L3）；L1（IPR）统一用 source `interproscan`（level='L1'）、L2=Pfam/SMART/CDD/PANTHER/PROSITE/PRINTS 等结构域、家族、位点、指纹、L3=CATH-Gene3D/SUPERFAMILY/MobiDB-lite/COILS/AntiFam 等结构分类与辅助预测。不存储 Start/End/Score/E-value/GO/Pathway；L2/L3 仅通过 `extra.ipr` 关联到同一基因的 L1，不把同基因全部证据挂到所有 IPR。已退役来源 `domain`/`unifire`/`interpro_l1`-`interpro_l3` 不再作为来源读写。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET/POST | `annotations/eggnog/` | eggNOG 注释；支持批量 `protein_id` 数组 |
| GET/POST | `annotations/interproscan/annotation/` | 三级结构：`level1`/`level2`/`level3`/`ipr_evidence` |
| GET/POST | `annotations/interproscan/matches/` | 扁平化分页；`analysis` 过滤，`level=L1|L2|L3` 过滤 |
| GET/POST | `annotations/interproscan/matches/gene/<gene_id>/` | 基因级三级注释（兼容旧 `matches` 字段） |
| GET/POST | `annotations/interproscan/protein/` | 仅返回存在性（`protein: null` + `missing_reason`）；MD5/序列长度/坐标不再存储 |
| GET/POST | `annotations/functional/analyses/` | 分析来源清单（18 种成员库）与 L1/L2/L3 级别 |
| GET/POST | `annotations/functional/status/` | 各 source/级别条目数、字典可用性 |

## expression

| 方法 | 路径 | 认证 | 参数 |
|---|---|---|---|
| GET | `expression/tissues/` | 公开 | `genome_id` |
| GET | `expression/genomes/` | 公开 | — |
| POST | `expression/heatmap/` | 公开 | `db_id` 或 `gene_id`+`genome_id`，`tissue` |
| POST | `expression/heatmap/regenerate/` | 公开 | `genes`、`tissues`、`config` |
| POST | `expression/efp/` | 公开 | `gene_id`+`genome_id`，`low_color`/`mid_color`/`high_color` |

## sequences

| 方法 | 路径 | 认证 | 参数 |
|---|---|---|---|
| POST | `sequences/genes/` | 公开 | `db_id` 或 `gene_id`+`genome_id` |
| POST | `sequences/region/` | 公开 | `genome_id`、`seqid`、`start`、`end`、`strand`(默认 `+`) |

## blast

| 方法 | 路径 | 认证 | 参数 |
|---|---|---|---|
| POST | `blast/search/` | 公开 | `sequence`、`blast_type`（兼容 `type`）、`selected_genomes`、`data_type=genome|cds|mrna|protein`、`evalue`、`max_hits`（兼容 `max_target_seqs`） |

## structure

| 方法 | 路径 | 认证 | 参数 |
|---|---|---|---|
| POST | `structure/search/` | 公开 | `sequence`、`method=rcsb_api|hmmer|mmseqs2|blast`、`top_n`、`evalue`、`identity_cutoff`、`use_cache` |
| GET | `structure/methods/` | 公开 | — |

## primer

| 方法 | 路径 | 认证 | 参数 |
|---|---|---|---|
| POST | `primer/design/` | 公开 | `sequence` 或 `db_id` 或 `gene_id`+`genome_id`；`sequence_id`；`parameters`（JSON 对象或 JSON 字符串） |

## genome

| 方法 | 路径 | 认证 | 参数 |
|---|---|---|---|
| POST | `genome/location/` | 公开 | `region` 或 `seqid`/`chromosome`/`chr`+`start`+`end`；`genome` |
| POST | `genome/distribution/` | 公开 | `genome`、`gene_ids` |

## synteny

| 方法 | 路径 | 认证 | 参数 | 说明 |
|---|---|---|---|---|
| GET/POST | `synteny/genome/` | 公开 | `source`/`reference_genome`、`target`/`query_genome`、`chromosome`、`include_blocks` | 预计算 jcvi 结果；未预计算 `40401` 且 `data.pairs` 给候选 |
| GET/POST | `synteny/micro/` | 公开 | `gene_ids`、`source`/`reference_genome`、`target`/`query_genome` | 微共线性图 + 双侧轨道 |
| GET/POST | `synteny/block/` | 公开 | `source_genes`、`target_genes`、`source`、`target` | 定位共线性块 |
| GET | `synteny/pairs/` | 公开 | — | 已有预计算结果的基因组对 |

## variants

| 方法 | 路径 | 认证 | 参数 |
|---|---|---|---|
| GET/POST | `variants/syri/pairs/` | 公开 | —（返回已入库组合 `{ref_genome_id, query_genome_id, count}`） |
| GET/POST | `variants/syri/structural/` | 公开 | `ref_genome_id`+`query_genome_id`（必填，缺一 `40001`）、`chrom`、`start`、`end`、`son_type`（可逗号分隔多值）、`limit` |
| GET/POST | `variants/syri/sequence/` | 公开 | 同上（son_type 集合限定为 SEQ 类型） |
| GET/POST | `variants/sets/` | 公开 | — |
| GET/POST | `variants/region/` | 公开 | `set_id`、`chrom`、`start`、`end`、`svtype`、`limit` |
| GET/POST | `variants/detail/` | 公开 | `id` |
| GET/POST | `variants/density/` | 公开 | `set_id`、`chrom`、`start`、`end`、`bins` |
| GET/POST | `variants/genotype/` | 公开 | `set_id`、`chrom`、`pos` 或 `start`+`end`、`samples`、`format` |

## gwas

| 方法 | 路径 | 认证 | 参数 |
|---|---|---|---|
| GET/POST | `gwas/traits/` | 公开 | — |
| GET/POST | `gwas/accessions/` | 公开 | `species` |
| GET/POST | `gwas/phenotype/` | 公开 | `trait_code`、`accession` |
| GET/POST | `gwas/markers/` | 公开 | `set_id`、`chrom`、`start`、`end`、`limit` |
| GET/POST | `gwas/associations/` | 公开 | `trait_code`、`chrom`、`start`、`end`、`threshold`、`top_n` |

## conversion

| 方法 | 路径 | 认证 | 参数 |
|---|---|---|---|
| GET | `conversion/pairs/` | 公开 | — |
| GET/POST | `conversion/example/` | 公开 | `source_genome`/`source`、`target_genome`/`target`（可选）、`limit`；返回源基因组真实基因与坐标（有 chain 时经映射校验） |
| GET/POST | `conversion/coordinate/` | 公开 | `source_genome`/`source`、`target_genome`/`target`、`regions`、`tool`、`min_match`、`min_map_ratio` |
| GET/POST | `conversion/gene-ids/` | 公开 | 同上，改用 `gene_ids`/`gene_id` |
| GET/POST | `conversion/gene-ids/evidence/` | 公开 | 同上 + `methods`/`method` |

## orthofinder

| 方法 | 路径 | 认证 | 参数 | 返回 |
|---|---|---|---|---|
| GET | `orthofinder/meta/` | 公开 | — | 物种列表 |
| POST | `orthofinder/genes/orthogroups/` | 公开 | `geneid` | 基因所属 OG + 跨物种成员 |
| POST | `orthofinder/genes/orthologs/` | 公开 | `geneid`、`species`、`partner_species`、`og_code` | 真实直系同源 |
| POST | `orthofinder/genes/hogs/` | 公开 | `geneid`、`species` | 最深 HOG |
| POST | `orthofinder/orthogroups/search/` | 公开 | `species`（数组或重复参数）、`mode`、`og_code`、`og_code_like`、`min_genes`/`max_genes`、`min_species`/`max_species`、`min_selected_species`/`max_selected_species`、`sort`、`limit`、`offset` | OG 列表 |
| POST | `orthofinder/orthogroups/detail/` | 公开 | `og_code`、`include_genes` | OG 成员（按物种） |
| POST | `orthofinder/orthogroups/members/` | 公开 | `og_code`、`limit`、`offset` | 成员平铺分页 |
| POST | `orthofinder/hogs/detail/` | 公开 | `hog_code` | HOG 成员 |
| POST | `orthofinder/genome-pairs/` | 公开 | `genome_a`、`genome_b`、`og_code`、`limit`、`offset` | 两基因组共享 OG 成员 |
| GET | `orthofinder/species/tree/` | 公开 | `fmt=newick`（纯文本）或 `include_nodes` | 物种树 |
| GET | `orthofinder/statistics/` | 公开 | `type`、`kind`、`species_a`、`species_b`、`scope`、`og_code` | 统计 |
| GET | `orthofinder/og/<og>/sequences/` | 公开 | — | **FASTA 原始字节流**（非信封） |
| GET | `orthofinder/og/<og>/msa/` | 公开 | — | **MSA FASTA 原始字节流**（非信封） |
| GET | `orthofinder/og/<og>/tree/` | 公开 | — | **Newick 原始文本**（非信封） |
| GET | `orthofinder/og/<og>/tandem/` | 公开 | `limit`、`offset`、`include_events` | 串联重复/复制事件 |

## meme

蛋白序列 MEME motif 分析（本地 MEME Suite 5.5.9，zoops 模式）。请求体
`sequences` 接受 FASTA 文本（多条记录）或单条裸序列（自动补 `>query`
标题）；序列长度 10–100,000 残基，默认最多 5000 条。重复标题自动去重
（`seq` → `seq_1`）。

| 方法 | 路径 | 认证 | 参数 | 返回 |
|---|---|---|---|---|
| POST | `meme/search/` | 公开 | `sequences`（必填）、`run_mast`(默认 true)、`threads`(1-8)、`timeout`(秒) + MEME 参数：`mod`(oops/zoops/anr)、`nmotifs`(默认 5)、`minw`/`maxw`(默认 6/50)、`minsites`/`maxsites`(0=不限)、`evt`(0=不过滤)、`objfun`(classic/de/se/cd/ce)、`markov_order`、`prior`(dirichlet/dmix/mega/megap/addone)、`spmap`(uni/pam) | `data`: `{sequences, residues, parameters, motifs:[{id, alt, consensus, width, sites, ic, llr, p_value, e_value, sites_detail:[{sequence_name, position, strand, pvalue, site, left_flank, right_flank}], sites_detail_truncated}], meme:{version, motif_count, sites_total, exit_code}, mast:{version, motif_count, hits_total, sequences:[{name, combined_pvalue, evalue, hits:[{motif_id, position, pvalue, match}]}]} 或 null}` |
| GET | `meme/params/` | 公开 | — | 参数 schema（默认值/取值范围/可选枚举） |

`sites_detail` 每个 motif 最多返回 200 条（超出部分计数于
`sites_detail_truncated`）。MAST 结果结构为每序列一段（`combined_pvalue` +
逐 hit 命中位置）。binaries/超时通过环境变量 `MEME_BIN`/`MAST_BIN`/
`MEME_DATA_DIR`/`MEME_TIMEOUT` 配置（见 `.env.example`）。

## ppi

| 方法 | 路径 | 认证 | 参数 |
|---|---|---|---|
| POST | `ppi/string/` | 公开 | `gene_ids`（数组，≤300）、`genome_id`、`score_threshold`(0-1000，默认 400) |

返回 `{elements:{nodes,edges}, note, stats}`；部分基因无法映射时仍在 `note`
说明，全部无法映射返回 `40401`。

## files

| 方法 | 路径 | 认证 | 参数 | 说明 |
|---|---|---|---|---|
| GET | `files/public/tree/` | 公开 | `path` | 仅 `is_public=True` 的文件树 |
| GET | `files/public/<uuid>/download/` | 公开 | — | 公开文件下载（X-Accel/流式） |
| GET | `files/my/tree/` | 登录 | `path` | 个人文件树（owner 隔离） |
| POST | `files/my/upload/` | 登录 | multipart：`file`、`path`、`replace` | 同名冲突 `40901`；`replace=true` 覆盖并复用存储名 |
| DELETE | `files/my/<uuid>/` | 登录 | — | 删除记录 + 物理文件；返回 `{deleted:true,id}` |
| POST | `files/my/<uuid>/move/` | 登录 | `new_path`、`new_name` | 移动/重命名；冲突 `40901` |
| GET | `files/genome/<genome_id>/<file_type>/` | 公开 | 路径参数 | 基因组数据下载 |

`file_type` ∈ `genome`、`gene`、`cds`、`protein`、`upstream2000`、`gff3`。

详情见 [files.md](files.md)。

## auth

| 方法 | 路径 | 认证 | 参数 |
|---|---|---|---|
| POST/DELETE | `auth/session/` | 公开 | 无（创建匿名会话 / 注销当前会话） |
| POST | `auth/register/` | 公开 | `email`、`username`、`password`、`confirm_password` |
| POST | `auth/verify-email/` | 公开 | `key` |
| POST | `auth/login/` | 公开 | `email` 或 `username` + `password` |
| POST | `auth/refresh/` | 公开 | `refresh` |
| POST | `auth/token/` | 公开 | `username`/`email` + `password`（SimpleJWT 兼容） |
| POST | `auth/token/refresh/` | 公开 | `refresh` |
| POST | `auth/resend-verification/` | 公开 | `email`（60s 冷却，`42901`） |
| POST | `auth/forgot-password/` | 公开 | `email` |
| POST | `auth/reset-password/` | 公开 | `uidb36`、`key`、`new_password` |
| GET/DELETE | `auth/me/` | 登录 | GET 当前用户；DELETE 注销账号 |
| POST | `auth/password/change/` | 登录 | `new_password`（需已有密码） |
| POST | `auth/set-password/` | 登录 | `new_password`（第三方注册用户首次设密） |
| GET | `auth/methods/` | 登录 | — |
| POST | `auth/bind-third-party/` | 登录 | `provider`、`uid` |
| POST | `auth/unbind-third-party/` | 登录 | `provider`、`uid` |

详见 [auth.md](auth.md)。

## ai

| 方法 | 路径 | 认证 | 参数 |
|---|---|---|---|
| POST | `ai/chat/` | 会话 | `message`（必填）、`clear_history` |
| GET | `ai/tools/` | 公开 | — |

`ai/chat/` 返回 `{answer, tool_calls, history_turns}`；未配置模型返回 `50301`，
模型服务异常 `50201`。

## 非信封端点（字节流 / 重定向）

这些 URL 保持稳定，供浏览器、JBrowse、nginx 直接使用；不返回 JSON 信封。

| 路径 | 说明 |
|---|---|
| `GET /jbrowse/large/<genome>/<file>` | JBrowse 大文件；支持单段 Range/206 |
| `GET /static/jbrowse/data/<genome>/<file>` | 同上（JBrowse 配置绝对路径） |
| `GET /synteny/<source>_to_<target>/work/<file>` | SyntenyTrack 锚点/BED/GFF/`synteny.json` |
| `GET /download_genome/<genome_id>/<file_type>` | 旧下载别名，等价于 `files/genome/...` |
| `GET /CottonOGD_api/tf_tree/tree/genome/<genome>/{TF,TR}/<name>.treefile` | Newick 文本 |
| `GET /accounts/...` | allauth（邮箱验证链接等） |
| `GET /accounts/{google,orcid}/login/callback/` | 第三方登录回调，302 到前端并携带 token |
| `GET /admin/` | Django admin |