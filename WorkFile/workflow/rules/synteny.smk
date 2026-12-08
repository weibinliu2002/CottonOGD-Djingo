"""基因组共线性（jcvi gene-level MCscan）。

每个基因组对跑一遍 jcvi（catalog ortholog -> synteny screen），产出
``{source}_to_{target}/synteny.json``：Sankey、blocks、base64 矢量图、gene_index。
JSON 是与 Django API 的唯一契约，API 只读。

上游产物直接复用，不复制：
  - ``results/{genome}/longest/pro_longest.fasta``（每基因最长蛋白）
  - ``results/{genome}/sequences/genes.fixed.gff``（过滤后 GFF）
  - ``metadata/cotton_core_liftover_pairs.tsv``（配对表）"""
import os

synteny_cfg = config["synteny"]
SYNTENY_ENABLED = synteny_cfg["enabled"]

if SYNTENY_ENABLED:
    BASE = config["base_dir"]
    SYNTENY_ROOT = synteny_cfg["results_dir"]
    PAIRS_TSV = os.path.join(BASE, "metadata", "cotton_core_liftover_pairs.tsv")
    SYN_SCRIPTS = os.path.join(BASE, "workflow", "scripts", "synteny")
    PYTHON = synteny_cfg["python"]
    JCVI_PYTHON = synteny_cfg["jcvi_python"]
    CPUS = synteny_cfg["cpus"]


    def _read_pairs():
        import csv
        with open(PAIRS_TSV, "r", encoding="utf-8") as fh:
            return list(csv.DictReader(fh, delimiter="\t"))


    def _synteny_targets():
        """配置要算的配对：'all' | 'test' | [(source, target), ...]。"""
        which = synteny_cfg["pairs"]
        allp = filter_pairs(_read_pairs())
        if which == "all":
            return allp
        wanted = synteny_cfg["test_pairs"] if which == "test" else which
        return [p for p in allp
                if (p["source_id"], p["target_id"]) in wanted]


    # ------------------------------------------------------------------ rules
    rule prepare_synteny_input:
        """从蛋白 FASTA + GFF 构建 jcvi 所需的 {genome}.pep + {genome}.bed。"""
        input:
            # genes.fixed.gff 是 pro_longest 的上游，只作为路径参数传入。
            pro=os.path.join(RESULTS_DIR, "{genome}", "longest", "pro_longest.fasta"),
        output:
            pep=os.path.join(SYNTENY_ROOT, "input", "{genome}.pep"),
            bed=os.path.join(SYNTENY_ROOT, "input", "{genome}.bed"),
        params:
            script=os.path.join(SYN_SCRIPTS, "prepare_synteny_input.py"),
            python=PYTHON,
            gff=os.path.join(RESULTS_DIR, "{genome}", "sequences", "genes.fixed.gff"),
        threads: 1
        resources:
            mem_mb=2000
        shell:
            """
            set -euo pipefail
            mkdir -p "$(dirname {output.pep})"
            {params.python} {params.script} --pro {input.pro} --gff {params.gff} \
                --out-pep {output.pep} --out-bed {output.bed}
            """


    rule run_synteny:
        """jcvi 计算 MCscan 共线性块 + Sankey + 图（base64 SVG），输出 JSON。

        两个基因组的 .pep/.bed 必须同目录（--pep-dir），jcvi 在其中扁平查找。"""
        input:
            s_pep=os.path.join(SYNTENY_ROOT, "input", "{source_id}.pep"),
            s_bed=os.path.join(SYNTENY_ROOT, "input", "{source_id}.bed"),
            t_pep=os.path.join(SYNTENY_ROOT, "input", "{target_id}.pep"),
            t_bed=os.path.join(SYNTENY_ROOT, "input", "{target_id}.bed"),
        output:
            json=os.path.join(SYNTENY_ROOT, "{source_id}_to_{target_id}",
                              "synteny.json"),
        params:
            script=os.path.join(SYN_SCRIPTS, "calc_synteny_data.py"),
            pep_dir=os.path.join(SYNTENY_ROOT, "input"),
            figure_dir=os.path.join(SYNTENY_ROOT, "{source_id}_to_{target_id}",
                                    "figures"),
            python=PYTHON,
            jcvi_python=JCVI_PYTHON,
            cpus=CPUS,
        threads: CPUS
        resources:
            mem_mb=synteny_cfg["mem_mb"]
        shell:
            """
            set -euo pipefail
            JCVI_PYTHON={params.jcvi_python} {params.python} {params.script} \
                --source-id {wildcards.source_id} \
                --target-id {wildcards.target_id} \
                --pep-dir {params.pep_dir} \
                --out-json {output.json} --image-dir {params.figure_dir} \
                --cpus {params.cpus}
            """

    # ------------------------------------------------------------------ targets
    # 不命名为 `_targets` —— 会与 Snakefile 的默认目标列表冲突（include 后共享
    # 同一全局命名空间）。
    _synteny_json_targets = [
        os.path.join(SYNTENY_ROOT, f"{p['source_id']}_to_{p['target_id']}",
                     "synteny.json")
        for p in _synteny_targets()
    ]

    # 自配对：每个基因组与自身比较，供复制/微共线性查询复用预计算结果。
    # 自配对只依赖该基因组自己的产物，所以限定物种时按 SAMPLE_MAP 收敛，
    # 而不是要求配对两端都被选中（否则单物种运行会连自配对一起丢掉）。
    _genomes = sorted({g for p in _read_pairs()
                       for g in (p["source_id"], p["target_id"])})
    if SPECIES_FILTER_ACTIVE:
        _genomes = [g for g in _genomes if g in SAMPLE_MAP]
    _synteny_json_targets += [
        os.path.join(SYNTENY_ROOT, f"{g}_to_{g}", "synteny.json")
        for g in _genomes
    ]

    _synteny_json_targets = list(dict.fromkeys(_synteny_json_targets))

    if _synteny_json_targets:
        rule all_synteny:
            """计算所有配置好的 synteny 对（jcvi MCscan -> JSON）。"""
            input:
                _synteny_json_targets
