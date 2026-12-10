# id_map 模块

## 概述

基因组配对管理与 nf-LO Chain 文件生成模块。默认直接使用完整基因组进行比对；
At/Dt 亚基因组分配与 FASTA 拆分脚本继续保留，可通过配置重新启用。

**核心流程：**
1. 读取 liftover pairs TSV → 构建基因组注册表（ploidy / genome_type / source）
2. 对需要拆分的四倍体基因组：获取 NCBI Assembly 元数据
3. 映射本地 FASTA 序列 ID → NCBI Sequence Report（优先级匹配，绝不单独用长度匹配）
4. 默认运行完整基因组 FASTA 的 nf-LO 比对；`use_subgenomes: true` 时才做 At/Dt 拆分
5. 同种使用 GSAlign + `near`，异种使用 MM2plus + `medium`（不使用 BLAT/LastZ）
6. 验证 Chain 文件（存在性、非空、tName/qName 方向；拆分模式下检查跨亚基因组）
7. 构建统一 `chain_index.tsv` 供 Web 服务查询

**明确不在范围内：**
UCSC liftOver、CrossMap、GFF3/BED/VCF 坐标转换 — 这些由未来的 CottonOGD Web 服务使用 Chain 文件处理。

## 目录结构

```
results/id_map/
├── metadata/
│   ├── genome_registry.tsv          # 所有基因组注册信息
│   ├── liftover_tasks.tsv           # 所有方向性任务
│   ├── ncbi/{genome_id}/            # NCBI 元数据缓存
│   │   ├── sequence_report.jsonl
│   │   └── genome_report.jsonl
│   ├── chromosome_mapping/          # FASTA→NCBI 映射
│   │   ├── {genome_id}.tsv
│   │   ├── {genome_id}.unmapped.tsv
│   │   └── {genome_id}.ambiguous.tsv
│   └── subgenome_mapping/           # At/Dt 分配
│       ├── {genome_id}.tsv
│       ├── {genome_id}.summary.tsv
│       └── {genome_id}.unmapped.tsv
├── intermediate/{genome_id}/        # 拆分后的 FASTA
│   ├── {genome_id}.At.fa
│   ├── {genome_id}.Dt.fa
│   ├── {genome_id}.Whole.fa
│   ├── split_stats.tsv
│   ├── sequence_id_mapping.tsv
│   ├── at_list.tsv / dt_list.tsv / unassigned_list.tsv
├── chain/{source}_to_{target}/{subgenome}/
│   ├── liftover.chain               # Chain 文件
│   ├── netfile.net                  # Net 文件
│   ├── validation.tsv               # 可用性判断（OK / FAIL:原因）
│   └── work/                        # nf-LO 工作目录
├── logs/                            # 运行日志
└── chain_index.tsv                  # 统一 Chain 索引
```

## 配置 (config.yaml)

```yaml
id_map:
  enabled: true
  results_dir: results/id_map
  genome_dir: /data/web/CottonOGD/OGD/backend/data/Genome/genome
  species_dir: /data/web/CottonOGD/OGD/WorkFile/data/species
  pairs_tsv: metadata/cotton_core_liftover_pairs.tsv
  datasets_bin: /home/web/bin/datasets      # NCBI Datasets CLI
  nflo_dir: /data/wbliu/soft/nf-LO           # nf-LO 安装目录
  nextflow_bin: /data/web/CottonOGD/OGD/WorkFile/.bin/nextflow  # 自包含 nextflow
  nflo_version: "1.8.8"
  use_subgenomes: false
  same_species_aligner: gsalign
  different_species_aligner: mm2plus
  same_species_distance: near
  different_species_distance: medium
  pairs: test                                # test | all | 显式列表
  test_pairs:
  - [G.hirsutumAD1_TM-1_HAU_v1.1, G.hirsutumAD1_TM-1_HAU_v1]
  nflo_max_cpus: 16
  nflo_max_memory: "64.GB"
  # 手动 At/Dt 映射（优先级最高）
  # subgenome_mapping:
  #   G.hirsutumAD1_TM-1_HAU_v1:
  #     At: [Ghir_A01, Ghir_A02]
  #     Dt: [Ghir_D01, Ghir_D02]
```

## 运行

### 小规模测试（推荐先执行）

```bash
cd /data/web/CottonOGD/OGD/WorkFile
snakemake -j4 all_id_map   # pairs: test 时只跑 test_pairs
```

将 `use_subgenomes` 设为 `true` 后，原有 At/Dt 拆分规则和相应 chain targets
仍可用于亚组分析。

### 全量 Dry-run（不实际执行）

```bash
# 临时将 config.yaml 中 pairs 改为 all，然后：
snakemake -n all_id_map
```

### 完整运行

```bash
# 将 pairs 改为 all 后（单任务 20 核 / 64G，总计 200 核 / 450G）：
snakemake all_id_map --cores 200 --resources mem_mb=460800 --keep-going
```

## 关键设计决策

1. **绝不单独用序列长度匹配** — 长度只作为辅助验证，永不作为主匹配条件
2. **绝不 Primary Assembly=At / Alternate=Dt** — 必须用 NCBI 元数据或验证的命名规则
3. **四倍体 Chain 只跑 At→At 和 Dt→Dt** — 绝不跑 At↔Dt 跨亚基因组比对
4. **方向独立** — A→B 和 B→A 是两个独立任务
5. **NCBI 元数据缓存** — 每个 Assembly Accession 只下载一次，后续复用
6. **未映射/歧义报告** — 无法映射的序列和有歧义的匹配都单独输出，绝不静默丢弃

## 脚本列表

| 脚本 | 功能 |
|------|------|
| `build_registry.py` | 从 pairs TSV 构建基因组注册表和任务列表 |
| `fetch_ncbi.sh` | 获取并缓存 NCBI Sequence/Genome Report |
| `map_fasta_to_ncbi.py` | 映射本地 FASTA seqid → NCBI 条目（优先级匹配） |
| `assign_subgenome.py` | At/Dt 亚基因组分配（NCBI > 命名规则 > 未指定） |
| `split_subgenome_fasta.py` | 拆分 FASTA 为 At.fa/Dt.fa/Whole.fa |
| `run_nflo.sh` | 运行 nf-LO 生成 Chain 文件 |
| `validate_chain.py` | 验证 Chain 文件（方向、跨亚基因组检查等） |
| `build_chain_index.py` | 构建统一 chain_index.tsv |

## Nextflow / conda 环境说明

- nextflow 使用自包含 dist launcher（`WorkFile/.bin/nextflow`），无需网络下载 framework jar
- nf-LO conda 环境缓存在 `WorkFile/work/conda/`（符号链接到 wbliu 的已有环境）
- 运行时设置 `NXF_OFFLINE=true` 确保不尝试联网
- `NFLO_CWD` 环境变量指向 WorkFile 根目录，确保 conda env 缓存路径正确

## 测试结果

### 历史记录：G.hirsutumAD1_TM-1_HAU_v1.1 → G.hirsutumAD1_TM-1_HAU_v1（At 亚组 / LASTZ）

- 以下是切换为 whole-genome 默认模式之前的拆分模式测试记录，不代表当前 aligner 配置。
- **注册表**: 243 基因组 (53 diploid, 190 tetraploid, 2 NCBI-source), 681 tasks
- **亚基因组分配**: 13 At + 13 Dt + 2164 unassigned (scaffold/contig)
- **FASTA 拆分**: At.fa = 1.4 GB, Dt.fa = 830 MB
- **Chain 生成**: 运行中 (nf-LO LASTZ)
