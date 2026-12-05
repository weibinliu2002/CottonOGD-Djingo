# CottonOGD 统一基因组处理流程（WorkFile）

> **完整文档已迁移到 [`../docs/workflow/README.md`](../docs/workflow/README.md)**，
> 包含：流程总览、环境、真实输入规范、rule→script 映射、已删除脚本清单、
> 简化和运行方式。本文件只保留最常用的操作提示。
>
> `input_spec.md`（输入字段）、`CLEANUP_PLAN.md`（清理记录）、
> `AUDIT_REPORT.md`（旧流程审计）为辅助材料，同样以根文档为准。

## 快速上手

```bash
cd WorkFile

# 环境
/data/web/CottonOGD/OGD/backend/venv/bin/snakemake --version   # 9.6.2
/data/web/CottonOGD/OGD/backend/venv/bin/python -V          # 流程 Python

# 全流程 DAG 预演（不执行）
snakemake -n --cores 1 --configfile config.yaml

# 单物种
snakemake --cores 32 --configfile config.yaml --config species_filter=<species_id>

# 只跑到 QC
snakemake --cores 8 --configfile config.yaml --config species_filter=<species_id> --until qc_report
```

- 输入清单：`samples.yaml`（258 个物种），每个物种只需
  `genome.fasta`、`genes.gff3`、`metadata.yaml`；可选蛋白/转录本/CDS 当前均未使用。
- `metadata.template.yaml` 可复制为新物种的 `metadata.yaml`。
- 入库默认 `upload.dry_run: true`，确认后改 `false` 并
  `--forcerun upload_to_db`。
- 从 MySQL 已有物种重建清单/输入目录：

  ```bash
  ../backend/venv/bin/python workflow/scripts/build_species_manifest.py
  ```

## 模块开关

见 `config.yaml`：`modules.functional_annotation`（eggnog/itak 开，
uniprot/interproscan 关）、`modules.jbrowse`、`modules.blast`、`modules.te`（关）、
`upload`、`orthofinder`（占位关）、`phylogeny`（关）、`meme`（开）、
`id_map`（开）、`synteny`（开）、`sv`（开）。

## 目录

```
Snakefile              # DAG 编排
config.yaml            # 全局参数与工具路径
samples.yaml           # 物种清单
metadata.template.yaml # 元数据模板
workflow/rules/*.smk   # 规则
workflow/scripts/**    # 脚本
data/species_manifest.tsv  # 物种输入/QC 汇总
```
