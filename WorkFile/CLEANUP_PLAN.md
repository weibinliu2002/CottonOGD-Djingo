# 清理与合并记录

> 完整文档见 [`../docs/workflow/README.md`](../docs/workflow/README.md)。
> 本文件记录本轮的清理决定；历史方案已被执行结果取代。

## 1. 本轮实际删除

| 文件 | 原因 | 引用说明 |
|---|---|---|
| `workflow/rules/meme.smk` | 池化分组旧版 MEME 规则，未被 `Snakefile` include | `Snakefile` 只 include `meme_species.smk` |
| `workflow/scripts/meme/aggregate_meme.py` | 仅被已删除的 `meme.smk` 引用 | 全仓唯一引用即 `meme.smk` |
| `workflow/scripts/meme/regen_itak_tf_fa.sh` | 一次性修复 legacy `tf.fa`，无任何引用 | 全仓无引用 |

## 2. 本轮修复的孤儿/断链

- `annotation/split_itak_sequences.py` 原本无人调用，但 `meme_species` 依赖其
  产物 `tf/tr/kinase_sequence.fasta`。现已接入 `run_itak.sh`，fresh 与 legacy
  两条路径都会生成三份 FASTA，DAG 依赖补齐。

## 3. 本轮简化（按真实数据结构）

- `qc/calc_genome_size.py` 只读 `assembly_stats.json`，删除 FASTA 扫描兜底；
  `calc_genome_size` 规则去掉 genome 输入。
- `annotation/parse_itak.py` 按真实列数解析（tf 4 列、shiu 2 列），删除猜测分支。
- `sequences/extract_sequences.py` 去掉 pyfaidx/samtools 的 try/except 静默降级。
- `Snakefile` 的 `meme_species_all` / `itak_phylogeny_all` 改为按开关条件定义。

## 4. 保留项

- `Script/` 全部保留，仅作旧流程对照，不删除、不改动。
- `workflow/scripts/build_species_manifest.py`、
  `workflow/scripts/meme/{prepare_meme_groups.py,run_meme.py}` 可独立命令行使用。
- `workflow/scripts/vendor/` 下第三方解析器保持原样（被 `parse_eggnog.py` 调用）。
- `db_upload.py`、`itak_tree.py`、`prepare_meme_groups.py`、
  `build_species_manifest.py` 体量大、与现表结构/产物一致，本轮未重写。

## 5. 仍可后续处理

- `id_map.use_subgenomes` 分支（默认 false，按完整 genome 出 chain）。
- OrthoFinder 仍为占位（默认关闭）。
- 已删除脚本的残留 `.pyc`（`meme/__pycache__/aggregate_meme.*.pyc`）已一并清理。
