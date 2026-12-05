# CottonOGD 统一基因组处理流程（WorkFile）

本目录是 `WorkFile/` 流程的**唯一最新文档来源**。`WorkFile/` 下的
`README.md` / `input_spec.md` 仅保留指针与快速上手，细节以本文档为准。

- 流程目录：`WorkFile/`
- 根编排：`WorkFile/Snakefile`
- 规则：`WorkFile/workflow/rules/*.smk`
- 脚本：`WorkFile/workflow/scripts/**`
- 配置：`WorkFile/config.yaml`、`WorkFile/samples.yaml`、`metadata.template.yaml`
- 物种清单：`WorkFile/data/species_manifest.tsv`
- 旧流程参考：`Script/`（不改动、不删除，仅作对照）

---

## 1. 流程总览

根 `Snakefile` 只负责 DAG 编排，所有命令/解析都在 `workflow/scripts/`，参数集中在
`config.yaml` / `samples.yaml` / 每个物种的 `metadata.yaml`。

默认目标（`rule all`）为每个启用物种产出：

```
results/genome/{species}/
├── validated/validation.json         # 输入校验
├── sequences/genes.fixed.gff(.gz/.tbi)  # 规范化 GFF
├── sequences/{mrna,cdna,cds,pro,gene_genome,span20000}.fa
├── sequences/{upstream20000,downstream20000}.fa
├── longest/{pro,cds,mrna}_longest.fasta + *.stats.json
├── qc/{assembly_stats,genome_size,lai,busco}.json + qc_report.yaml/json
├── annotation/{eggnog,itak,uniprot,interproscan}/...   # 四个分支都逐基因组跑
├── publish/manifest.json
├── jbrowse/{jbrowse.done,tracks.json,tracks.done}
├── blast/blast.done
├── meme/{groups.tsv,results/**,meme.done}
└── upload/upload_report.json
results/summary.tsv / summary.html    # 跨物种汇总

# 成对结构变异（sv 模块，与 id_map 同一套 pairs，仅同倍性比较）
results/sv/
├── input/{genome}.chrom.fa           # 染色体级、自然排序后的 FASTA
├── {source}_vs_{target}/{syri.out,syri.summary,syri.vcf,alignment.paf.gz}
└── logs/
```

模块开关（`config.yaml`）：

| 模块 | 开关 | 默认 |
|---|---|---|
| 功能注释 | `modules.functional_annotation.{eggnog,itak,uniprot,interproscan}` | 全开，均逐基因组跑 |
| JBrowse | `modules.jbrowse.enabled` | 开 |
| BLAST | `modules.blast.enabled` | 开 |
| 入库 | `upload.enabled` | 开（`dry_run: true`） |
| OrthoFinder | `config.orthofinder.enabled`/`modules.orthofinder` | 关（占位） |
| 系统发育 | `config.phylogeny.enabled` | 关 |
| MEME | `config.meme.enabled` | 开 |
| id_map | `config.id_map.enabled` | 开 |
| synteny | `config.synteny.enabled` | 开 |
| sv | `config.sv.enabled` | 开 |

`rule all` 中的 meme / phylogeny / orthofinder 目标按开关条件追加，未启用时其规则文件
不会被 `include`，聚合目标（`meme_species_all` / `itak_phylogeny_all`）也不会定义。

---

## 2. 环境与工具

```bash
# Snakemake（本机 9.6.2）
/data/wbliu/soft/home/.conda/envs/snakemake/bin/snakemake --version

# 后端 Python（PyYAML/pandas/Biopython/pyfaidx/pysam/redis/Django 等）
/data/web/CottonOGD/OGD/backend/venv/bin/python -V
```

`config.yaml -> tools` 配置全部外部工具路径（gffread、samtools、BUSCO、LTR/LAI、
eggNOG-mapper、iTAK、InterProScan、BLAST+、jbrowse、mmseqs 等）。
数据库/Redis 凭据只从环境变量或 `backend/.env` 读取，不写入 `config.yaml`。

---

## 3. 输入规范（以真实数据为准）

`samples.yaml` 中 258 个物种实际字段只使用：

```yaml
samples:
  - id: G.herbaceumA1a_HAU_v1          # 物种 ID，仅 [A-Za-z0-9_.-]
    enabled: true
    genome: data/species/<id>/genome.fasta
    gff:    data/species/<id>/genes.gff3   # 全部为 .gff3
    metadata: data/species/<id>/metadata.yaml
    qc_completed: [genome_size, lai, busco]  # 已有 QC，跳过重算
```

- `genome` 实际均为 `*.fasta`，`gff` 实际均为 `*.gff3`。
- 可选字段 `protein` / `transcripts` / `cds` 目前**没有任何样本使用**；缺失时
  一律由 `gffread` 从 genome+GFF 提取。
- `qc_completed` 中指标的值来自 `metadata.yaml -> existing_qc`，由
  `aggregate_report.py` 回填到 `qc_report`，因此对应重算规则不进入 DAG。

`metadata.yaml` 必填字段（`validate_input.py` 校验）：

```
species_name, common_name, ploidy, assembly_version,
annotation_version, literature（可为空列表）, submitter, description
```

`genome_size/LAI/BUSCO` 由流程计算；若 metadata 中填写仅作对照并告警。
`metadata.template.yaml` 可直接复制修改。

GFF3 在实际数据中的已知形态（`prepare_gff.py` 按此处理）：

- seqid 与 genome 命名可能不一致（`At_01` vs `At_01_Bar32`、`A01` vs
  `At01_HAU-AD2_v1.0`、`GhirP_A01` vs `CM045499.1 ... chromosome A01`）：
  `seqid_alias.SeqidResolver` 只在**唯一**匹配时建立别名。
- 部分注释（如 `G.arboreumA2_DC001_HAU_v1`）没有 `Parent`，层级只体现在 ID
  拼写（`Chr01000010` / `Chr01000010.1` / `Chr01000010.1_cds_14`）：
  `add_missing_parent_links` 按 ID 规则补 `Parent=`。
- GTF / 仅转录本行的 GFF3：`add_missing_gene_records` 按转录本区间补 `gene` 行。

---

## 4. rule → script 映射

| rule | 脚本 | 输入 → 输出 |
|---|---|---|
| `validate_input` | `validate_input.py`（+`seqid_alias.py`） | genome/gff/metadata → validation.json |
| `prepare_gff` | `sequences/prepare_gff.py` | genome+gff → genes.fixed.gff(.gz/.tbi) |
| `extract_sequences` | `sequences/extract_sequences.py` | genome+GFF → 6 类序列 |
| `split_flanks` | `sequences/split_flanks.py` | span20000.fa → upstream/downstream |
| `longest_protein/cds/mrna` | `longest/run_longest.py`（调用外部 `tools.longest_protein_by_gene`，默认 `/home/web/bin/longest_protein_by_gene.py`） | {pro,cds,mrna}.fa → *_longest + stats |
| `check_longest` | `longest/check_longest_consistency.py` | 三份最长序列 → longest_check.json |
| `calc_assembly_stats` | `qc/calc_assembly_stats.py` | genome → assembly_stats.json（含 genome_size，assembly-stats 自算，无独立 genome_size.json） |
| `prepare_lai_genome` | `qc/prepare_lai_genome.py` | genome → genome.renamed.fa + id_map.tsv |
| `ltr_annotation` | `qc/run_ltr.sh` | renamed.fa → rawLTR.scn/pass.list/.out |
| `run_lai` | `qc/run_lai.sh` | LTR 产物 → *.out.LAI |
| `parse_lai` | `qc/parse_lai.py` | *.out.LAI → lai.json |
| `run_busco` | `qc/run_busco.sh` | pro_longest → busco/{species}/ |
| `parse_busco` | `qc/parse_busco.py` | busco 结果目录 → busco.json |
| `qc_report` | `aggregate_report.py --mode qc` | qc/*.json + metadata → qc_report.yaml/json |
| `run_eggnog` | `annotation/run_eggnog.sh` | proteins → emapper.annotations/hits |
| `parse_eggnog` | `annotation/parse_eggnog.py`（+ vendor `parse_eggNOG.py`/`parse_go_obofile.py`） | annotations → GO/KO/eggnog.tsv |
| `run_itak` | `annotation/run_itak.sh`（+ `split_itak_sequences.py`） | proteins（或 legacy 分类表）→ 分类表 + tf/tr/kinase FASTA |
| `parse_itak` | `annotation/parse_itak.py` | tf/shiu 分类表 → itak.tsv |
| `run_uniprot` | `annotation/run_uniprot.sh` | proteins → best_hits.m8 |
| `parse_uniprot` | `annotation/parse_uniprot.py` | m8 → Final_Annotation.tsv |
| `run_interproscan` | `annotation/run_interproscan.sh` | proteins → {species}.tsv |
| `parse_interproscan` | `annotation/parse_interproscan.py` | {species}.tsv → interproscan.tsv |
| `publish` | `publish/publish.py`（+`make_symlinks.py`） | 序列产物 → manifest.json + 后端软链 |
| `jbrowse` | `jbrowse/add_jbrowse.sh`（+`update_jbrowse_config.py`） | publish → jbrowse.done |
| `jbrowse_tracks` | `jbrowse/build_jbrowse_tracks.py`（+`update_jbrowse_config.py`、`protein_gff_to_genomic.py`） | GO/KO（来自 eggnog 的 GOannotation/KOannotation 转 GFF）+ eggNOG decorated GFF / InterProScan GFF3（蛋白坐标→基因组坐标投影）→ tracks.json/done |
| `collect_annotation_links` | `annotation/collect_annotation_links.py` | 三类注释 TSV → `results/annotation/{eggnog,uniprot,interproscan}/<species>/` 软链树 |
| `build_blast_db` | `blast/build_blast_db.sh` | 最长序列 → 4 套 BLAST 库 |
| `upload_to_db` | `db_upload.py` | 全部产物 → upload_report.json |
| `aggregate_report` | `aggregate_report.py --mode summary` | 各物种产物 → summary.tsv/html |
| `itak_phylogeny` | `phylogeny/run_itak_phylogeny.sh`（+`itak_tree.py`） | pro/分类表 → phylogeny.done |
| `meme_species` | `meme/run_species_meme.sh`（+`prepare_meme_groups.py`,`run_meme.py`） | itak 三份 FASTA → meme.done |
| `prepare_orthofinder_inputs` | 内联 shell | 各物种 pro_longest → orthofinder/input |
| `orthofinder` | 外部 OrthoFinder | input → orthofinder/results |
| `prepare_genome_pairs` | `id_map/build_registry.py` | pairs TSV → registry/tasks |
| `assign_subgenome` | `id_map/assign_subgenome.py` | genome → 亚组映射 |
| `fetch_ncbi_metadata` | `id_map/fetch_ncbi.sh` | accession → NCBI report |
| `map_fasta_to_ncbi` | `id_map/map_fasta_to_ncbi.py` | FASTA+report → seqid 映射 |
| `split_subgenome_fasta` | `id_map/split_subgenome_fasta.py` | genome → At/Dt/Whole |
| `generate_chain` | `id_map/run_nflo.sh` | 两个 FASTA → chain + net |
| `validate_chain` | `id_map/validate_chain.py` | chain/net → validation.tsv |
| `build_chain_index` | `id_map/build_chain_index.py` | 全部 validation → chain_index.tsv |
| `prepare_synteny_input` | `synteny/prepare_synteny_input.py` | pro_longest+gff → pep/bed |
| `run_synteny` | `synteny/calc_synteny_data.py` | pep/bed → synteny.json + 图 |
| `prepare_sv_genome` | `seqkit grep/sort` | genome → 染色体级自然排序 FASTA（替代旧 pre_fasta.R） |
| `run_sv_pair` | `sv/run_sv.sh` | 两染色体级 FASTA → syri.out/summary/vcf（+ alignment.paf.gz） |

独立工具（不被 rule 调用）：

| 脚本 | 用途 |
|---|---|
| `build_species_manifest.py` | 从 MySQL + 旧 QC 汇总生成 `samples.yaml`、物种输入目录与 `data/species_manifest.tsv` |
| `meme/prepare_meme_groups.py` / `meme/run_meme.py` | 也可单独命令行运行，便于调参 |

---

## 5. 已删除脚本清单与理由

本轮清理删除了确认无引用（或仅被已删除文件引用）的冗余文件：

| 文件 | 原因 | 引用证明 |
|---|---|---|
| `workflow/rules/meme.smk` | 池化分组旧版 MEME 规则，Snakefile 只 `include` `meme_species.smk` | `grep include Snakefile` 无该文件 |
| `workflow/scripts/meme/aggregate_meme.py` | 仅被 `meme.smk` 引用；现行按物种输出无汇总步骤 | `grep -r aggregate_meme` 唯一命中 `meme.smk`（已删） |
| `workflow/scripts/meme/regen_itak_tf_fa.sh` | 一次性修复 legacy `tf.fa` 的补救脚本，无任何引用 | 全仓 `*.smk/*.sh/*.py/*.yaml` 无引用 |

同时：

- `annotation/split_itak_sequences.py` 原先无人调用但 MEME 规则确实需要其产物
  （`tf/tr/kinase_sequence.fasta`），本轮将其**接入 `run_itak.sh`**，消除孤儿脚本，
  并让 legacy 复用路径同样生成三份 FASTA。

---

## 6. 本轮简化点（按真实数据结构）

- `qc/calc_genome_size.py`：删掉“stats 缺失时二次扫描 FASTA”的兜底，直接读取
  `assembly_stats.json` 的 `total_length`/`number`；`calc_genome_size` 规则相应去掉
  genome 输入。
- `annotation/parse_itak.py`：按真实列数解析（tf 固定 4 列、shiu 固定 2 列），删除
  3 列/2 列等猜测分支。
- `annotation/split_itak_sequences.py`：改为从 `pro.fa` + 两张分类表派生 TF/TR/激酶
  三份 FASTA，ID 精确匹配（必要时去掉 `_cds_N`/`.N` 后缀），供 MEME 直接使用。
- `sequences/extract_sequences.py`：直接 `from pyfaidx import Fasta`，不再用
  `try/except` 静默降级；`.fai` 缺失时直接 `samtools faidx`（失败即报错）。
- 规则文件补齐中文“输入/输出”注释；`Snakefile` 的 `meme_species_all` /
  `itak_phylogeny_all` 改为按开关条件定义。
- `config.yaml` 补充 `qc.busco.threads`、`sequences.flank_length`，并修正 MEME 过时注释。

---

## 7. 如何运行 / 干跑

```bash
cd WorkFile

# 全流程 DAG 预演（不执行）
/data/wbliu/soft/home/.conda/envs/snakemake/bin/snakemake -n --cores 1 --configfile config.yaml

# 单物种预演 / 运行
snakemake -n --cores 1 --configfile config.yaml --config species_filter=G.herbaceumA1a_HAU_v1
snakemake --cores 32 --configfile config.yaml --config species_filter=G.herbaceumA1a_HAU_v1

# 批量
snakemake --cores 32 --configfile config.yaml

# 只跑到 QC
snakemake --cores 8 --configfile config.yaml --config species_filter=<sp> --until qc_report

# 语法检查
backend/venv/bin/python -m py_compile $(find workflow/scripts -name '*.py')
while IFS= read -r f; do bash -n "$f"; done < <(find workflow/scripts -name '*.sh')
```

入库默认 dry-run；确认真写时把 `upload.dry_run` 改为 `false` 并强制重跑：

```bash
snakemake --cores 8 --configfile config.yaml --forcerun upload_to_db --config species_filter=<sp>
```

---

## 8. 未处理项 / 风险

- `id_map` 仍保留 `use_subgenomes` 分支（默认 false，实际按完整 genome 出 chain）；
  如确认永不拆分，可后续删除 `run_prep`/`assign_subgenome`/`split_subgenome_fasta`
  分支。
- `OrthoFinder` 仍为占位（默认关闭），未纳入默认 DAG。
- `UniProt` / `InterProScan` 注释在流程外基于跨物种去重蛋白集运行，流程内开关关闭。
- `db_upload.py` / `build_species_manifest.py` 体量较大、逻辑分支多，本轮未重写，
  仅确认与当前产物/表结构一致。
- MEME 大分组运行时间长；`meme.timeout`/`maxsites` 控制开销。
