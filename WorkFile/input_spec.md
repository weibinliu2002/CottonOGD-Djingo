# 输入数据规范（摘要）

> 完整说明以 [`../docs/workflow/README.md`](../docs/workflow/README.md) 第 3 节为准。
> 本文只列字段与校验要点。

## 1. 每个物种的目录

```
data/species/{species_id}/
├── genome.fasta    # 必需（当前 258 个物种均为 .fasta）
├── genes.gff3      # 必需（当前均为 .gff3；也接受 GTF，经 gffread 转 GFF3）
└── metadata.yaml   # 必需
```

`species_id` 只允许 `[A-Za-z0-9_.-]`，且 `samples.yaml` 中唯一。

`samples.yaml` 每条记录实际使用的字段：

```yaml
samples:
  - id: G.herbaceumA1a_HAU_v1
    enabled: true
    genome: data/species/G.herbaceumA1a_HAU_v1/genome.fasta
    gff: data/species/G.herbaceumA1a_HAU_v1/genes.gff3
    metadata: data/species/G.herbaceumA1a_HAU_v1/metadata.yaml
    qc_completed: [genome_size, lai, busco]   # 已有 QC，跳过重算
```

- 可选字段 `protein` / `transcripts` / `cds` 流程仍支持，但当前**无物种使用**；
  缺失时由 `gffread` 从 genome + GFF 提取。
- `qc_completed` 的值来自 `metadata.yaml -> existing_qc`，由 `aggregate_report.py`
  写入 `qc_report`；未列出的指标照常运行。最长蛋白/CDS/mRNA 始终重新提取。

单物种临时运行（不改 `samples.yaml`）：

```bash
snakemake --cores 8 --configfile config.yaml \
  --config genome=data/new/genome.fasta gff=data/new/genes.gff3 \
           metadata=data/new/metadata.yaml species=new_species
```

`species` 缺省时取 metadata 的 `species_name`，否则取 genome 文件名。

从 MySQL 已有物种生成清单与输入软链：

```bash
../backend/venv/bin/python workflow/scripts/build_species_manifest.py
```

## 2. metadata.yaml 必填字段

```yaml
species_name: Gossypium_hirsutum     # 必填
common_name: Upland cotton           # 必填
ploidy: allotetraploid               # 必填
assembly_version: "UTX-T2T-v1.0"     # 必填
annotation_version: "CottON-v1.0"    # 必填，入库幂等键
literature: []                       # 必填，可为空列表
submitter: "..."                     # 必填
description: "..."                   # 必填
```

`genome_size` / `LAI` / `BUSCO` 由流程计算，不要手填；填写仅作对照并告警。
模板见 `metadata.template.yaml`。

## 3. 校验要点

- `validate_input` 是 DAG 首节点，失败以退出码 2 终止。
- FASTA：≥1 条序列；第一个空白前 token 唯一；序列非空且只含 `ACGTN`
  （`U` 仅告警）；总长 > 0。
- GFF3：≥9 列；seqid 必须在 genome 中（或能唯一别名匹配）；坐标合法；
  gene 至少一个转录本，转录本至少一个 CDS/exon；ID 唯一。
- 预处理产物：`results/genome/{species}/sequences/genes.fixed.gff(.gz/.tbi)`，
  后续序列提取、最长序列、JBrowse、入库统一使用该文件。

## 4. GFF 实际形态与处理

- seqid 命名不一致（如 `At_01` vs `At_01_Bar32`、`A01` vs
  `At01_HAU-AD2_v1.0`）：`seqid_alias.SeqidResolver` 仅在**唯一**匹配时建立别名。
- 部分注释无 `Parent`，层级只在 ID 拼写中（`Chr01000010` /
  `Chr01000010.1` / `Chr01000010.1_cds_14`）：按 ID 规则补 `Parent=`。
- GTF / 仅转录本行的 GFF3：按转录本区间补 `gene` 行，ID 保持不变。
- 无法唯一匹配的 contig 丢弃并告警；若所有基因都失配则报错退出。
