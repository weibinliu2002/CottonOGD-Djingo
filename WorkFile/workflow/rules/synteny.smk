"""基因组共线性（jcvi gene-level MCscan）。

prepare_synteny_input: 输入 longest/pro_longest.fasta + genes.fixed.gff；
                       输出 synteny/input/{genome}.{pep,bed}。
run_synteny: 输入两个基因组的 pep/bed；输出 {source}_to_{target}/synteny.json + 图。


For each id_map genome pair this module:

  1. prepares ``{genome}.pep`` + ``{genome}.bed`` (jcvi inputs) from the
     per-genome protein FASTA and GFF;
  2. runs jcvi ``catalog ortholog`` (protein LAST) + ``synteny screen`` to
     build collinearity blocks;
  3. converts the result into a single JSON consumed by the API:
     Sankey (chromosome flow), blocks, a base64 jcvi figure, and a gene index
     for the microsynteny lookup.

All compute is offline (jcvi lives in the backend venv). The output JSON is the
single contract between this module and the Django ``genome_synteny`` API; the
API only reads it.

Inputs (produced by the upstream Snakemake rules; we reuse them, never copy):
  - longest protein per gene: ``results/{genome}/longest/pro_longest.fasta``
  - filtered gene GFF:        ``results/{genome}/sequences/genes.fixed.gff``
  - id_map pairs TSV (``metadata/cotton_core_liftover_pairs.tsv``)

``pro_longest.fasta`` holds one protein per gene, so gene ids in the BED and
the protein FASTA line up (isoform suffix stripped by prepare_synteny_input).
"""
import os

synteny_cfg = config["synteny"]
SYNTENY_ENABLED = synteny_cfg["enabled"]

if SYNTENY_ENABLED:
    BASE = config["base_dir"]
    RESULTS = os.path.join(BASE, config["results_dir"])
    SYNTENY_ROOT = synteny_cfg["results_dir"]
    GENOME_DIR = config["paths"]["genome_by_species"]
    PAIRS_TSV = os.path.join(BASE, "metadata", "cotton_core_liftover_pairs.tsv")
    SYN_SCRIPTS = os.path.join(BASE, "workflow", "scripts", "synteny")
    PYTHON = synteny_cfg["python"]
    JCVI_PYTHON = synteny_cfg["jcvi_python"]
    CPUS = synteny_cfg["cpus"]

    def _read_pairs():
        import csv
        with open(PAIRS_TSV, "r", encoding="utf-8") as fh:
            return list(csv.DictReader(fh, delimiter="\t"))

    def _pair_dir(p):
        return os.path.join(SYNTENY_ROOT,
                            f"{p['source_id']}_to_{p['target_id']}")

    def _synteny_targets():
        which = synteny_cfg["pairs"]  # 'test' | 'all' | list
        allp = _read_pairs()
        if which == "all":
            return allp
        if which == "test":
            test = synteny_cfg["test_pairs"]
            res = []
            for (s, t) in test:
                for p in allp:
                    if p["source_id"] == s and p["target_id"] == t:
                        res.append(p)
            return res
        # explicit list of (source, target)
        res = []
        for (s, t) in which:
            for p in allp:
                if p["source_id"] == s and p["target_id"] == t:
                    res.append(p)
        return res

    # ------------------------------------------------------------------ rules
    rule prepare_synteny_input:
        """从蛋白 FASTA + GFF 构建 jcvi 所需的 {genome}.pep + {genome}.bed。"""
        input:
            pro=os.path.join(RESULTS_DIR, "{genome}", "longest", "pro_longest.fasta"),
            gff=os.path.join(RESULTS_DIR, "{genome}", "sequences", "genes.fixed.gff"),
        output:
            pep=os.path.join(SYNTENY_ROOT, "input", "{genome}.pep"),
            bed=os.path.join(SYNTENY_ROOT, "input", "{genome}.bed"),
        params:
            script=os.path.join(SYN_SCRIPTS, "prepare_synteny_input.py"),
            python=PYTHON,
        threads: 1
        resources:
            mem_mb=2000
        shell:
            """
            set -euo pipefail
            mkdir -p "$(dirname {output.pep})"
            {params.python} {params.script} --pro {input.pro} --gff {input.gff} \
                --out-pep {output.pep} --out-bed {output.bed}
            """


    rule run_synteny:
        """通过 jcvi 计算 MCscan 共线性块 + Sankey + 图（base64），输出 JSON。

        jcvi 的 ``catalog ortholog <a> <b>`` 期望在运行目录下扁平查找
        ``{a}.pep/.bed`` 和 ``{b}.pep/.bed``，因此两个基因组的 .pep/.bed
        必须共享同一目录（即 ``--pep-dir``）。jcvi 图（核型图、点图、深度图）
        写入 ``{pair}/figures/`` 并 base64 编码进 ``synteny.json``。
        """
        input:
            s_pep=os.path.join(SYNTENY_ROOT, "input", "{source_id}.pep"),
            s_bed=os.path.join(SYNTENY_ROOT, "input", "{source_id}.bed"),
            t_pep=os.path.join(SYNTENY_ROOT, "input", "{target_id}.pep"),
            t_bed=os.path.join(SYNTENY_ROOT, "input", "{target_id}.bed"),
        output:
            json=os.path.join(SYNTENY_ROOT, "{source_id}_to_{target_id}",
                              "synteny.json"),
            figures=os.path.join(SYNTENY_ROOT, "{source_id}_to_{target_id}",
                                 "figures", "karyotype.png"),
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
    # 不命名为 `_targets` —— 会与 Snakefile 的默认目标列表冲突（两者在 include 后
    # 共享同一全局命名空间）。
    _synteny_json_targets = []
    for _p in _synteny_targets():
        _synteny_json_targets.append(os.path.join(_pair_dir(_p), "synteny.json"))

    # 自配对：每个基因组与自身比较，以便复制/微共线性查询有预计算的 jcvi 结果。
    # 复用同一条 run_synteny 规则，source_id == target_id，输出为
    # <genome>_to_<genome>/synteny.json。
    _self_genomes = sorted(
        {gid for p in _read_pairs() for gid in (p["source_id"], p["target_id"])}
    )
    for _gid in _self_genomes:
        _synteny_json_targets.append(
            os.path.join(_pair_dir({"source_id": _gid, "target_id": _gid}),
                         "synteny.json")
        )

    # 去重并保留顺序（一个基因组可出现在多对中）。
    _synteny_json_targets = list(dict.fromkeys(_synteny_json_targets))

    if _synteny_json_targets:
        rule all_synteny:
            """计算所有配置好的 synteny 对（jcvi MCscan -> JSON），
            包含每个基因组与自身的比较。"""
            input:
                _synteny_json_targets
