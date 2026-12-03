# Script/_archive 归档说明

归档时间：2026-12-03

归档原则：这些脚本属于早期一次性导入流程，功能已被
`backend/scripts/import/` 下的正式导入脚本和 `backend/CottonOGD/server/`
服务层取代，不再使用；为避免误执行移入本目录，未删除，可随时找回。

## root_old/（原 Script/ 根目录）

- `gene_seq.sh` / `run.R` — 旧版基因序列批量提取（依赖 gene_seq.sh + R 并行），
  已由 backend 的 sequences 模块和 `Script/snakemake/` 流程取代。
- `update_db.sh` — 仅转调 `script/update_EBI-PDB.sh` 的空壳包装。

## script_old/（原 Script/script/）

一次性导入类 R/Python 脚本，写入的是旧表结构（如 gene_annotation）：

- `add_annoation.R` — 旧注释导入（写 gene_annotation 旧表，已被 gene_annotation_v2 + 字典架构取代）
- `GO_KEGG.R` / `add_go_kegg_from_cottongen.R` — 旧 GO/KEGG 导入
  （已被 `backend/scripts/build_ontology_dictionaries.py` + 统一注释导入取代）
- `genemaster.R` / `info.R` / `longest.R` / `TF.R` / `extract_seq.R` — 旧版
  基因/信息表构建与序列提取
- `merge_uniprot_itak.py` — 旧 uniprot+iTAK 合并导入
- `batch_import_transcripts.py` / `import_transcripts_from_gff.py` /
  `import_gff_to_assembly_batch.py` / `import_itak_to_genefamily.py` /
  `process_fasta_gff.py` — 旧版 GFF/转录本/iTAK 批量导入
- `updata_db.py` / `updata_GO_basio.db.py` / `updata_KEGG_KO.py` — 旧库更新脚本
  （拼写 updata 为历史原样）
- `.RData` / `.Rhistory` — R 会话残留

## snakemake_old/（原 Script/snakemake/）

- `config2.yaml`、`test.txt`、`merge.txt` — 旧配置与临时文件
  （正式配置为 `config.yaml`，说明见 `snakemake/README.md`）

## 保留未动的（仍可运行）

- `push_code_to_github.sh` — git 自动提交（cron 在用）
- `script/add_blast_db.sh`、`add_jbrowes.sh`、`update_EBI-PDB.sh`、
  `update_uniprot_db.py`、`update_config_paths.py`、`script/SV/` — 数据更新类，仍在使用
- `snakemake/` 主流程（Snakefile + config.yaml + 导入脚本）— 物种入库流程仍在使用
- `data/`（iTAK 相关参考数据）— `script/TF.R` 等虽归档，数据暂留以防回查
