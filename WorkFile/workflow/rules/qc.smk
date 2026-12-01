"""QC：基因组大小、组装连续性（assembly-stats）、LAI/LTR、BUSCO。

qc_completed（samples.yaml）里已记录的指标会跳过对应重算规则，由
aggregate_report.py 从 metadata.existing_qc 回填。
"""


def _qc_inputs(wildcards):
    """Ask only for QC branches that are enabled and not already in MySQL.

    Samples may declare ``qc_completed: [genome_size, lai, busco]`` in
    samples.yaml. For those metrics the existing value is copied from
    metadata.yaml -> existing_qc by aggregate_report.py, so the expensive rule
    is not added to the DAG at all.
    """
    done = qc_completed(wildcards)
    items = [os.path.join(RESULTS_DIR, wildcards.species, "validated", "validation.json")]
    if "genome_size" not in done:
        items.append(os.path.join(RESULTS_DIR, wildcards.species, "qc", "genome_size.json"))
    if config["qc"]["lai"]["enabled"] and "lai" not in done:
        items.append(os.path.join(RESULTS_DIR, wildcards.species, "qc", "lai.json"))
    if config["qc"]["busco"]["enabled"] and "busco" not in done:
        items.append(os.path.join(RESULTS_DIR, wildcards.species, "qc", "busco.json"))
    if module_enabled("te"):
        items.append(os.path.join(RESULTS_DIR, wildcards.species, "qc", "te.json"))
    # assembly_stats has no MySQL-backed equivalent, so it always runs and is
    # always a dependency of the QC report (never skipped via qc_completed).
    items.append(os.path.join(RESULTS_DIR, wildcards.species, "qc", "assembly_stats.json"))
    return items

rule calc_genome_size:
    """基因组大小。

    输入: qc/assembly_stats.json（calc_assembly_stats 已扫描过 FASTA）。
    输出: qc/genome_size.json（genome_size=total_length，sequence_count=number）。
    """
    input:
        stats=os.path.join(RESULTS_DIR, "{species}", "qc", "assembly_stats.json"),
    output:
        json=os.path.join(RESULTS_DIR, "{species}", "qc", "genome_size.json"),
    params:
        python=PYTHON,
        script=os.path.join(BASE_DIR, "workflow", "scripts", "qc", "calc_genome_size.py"),
    threads: 1
    resources:
        mem_mb=resource("qc", "mem_mb") or 8000
    shell:
        """
        set -euo pipefail
        mkdir -p "$(dirname {output.json})"
        {params.python} {params.script} --stats {input.stats} --out {output.json}
        """


rule calc_assembly_stats:
    """组装连续性指标。

    输入: genome FASTA。
    输出: qc/assembly_stats.json（total_length/number/N50/longest 等）。
    """
    input:
        genome=lambda w: spath(w, "genome"),
    output:
        json=os.path.join(RESULTS_DIR, "{species}", "qc", "assembly_stats.json"),
    params:
        python=PYTHON,
        script=os.path.join(BASE_DIR, "workflow", "scripts", "qc", "calc_assembly_stats.py"),
        assembly_stats=TOOLS["assembly_stats"],
    threads: 1
    resources:
        mem_mb=resource("qc", "mem_mb") or 8000
    shell:
        """
        set -euo pipefail
        mkdir -p "$(dirname {output.json})"
        {params.python} {params.script} --genome {input.genome} \
            --assembly-stats {params.assembly_stats} --out {output.json}
        """


if config["qc"]["lai"]["enabled"]:
    rule prepare_lai_genome:
        """把 genome 的 seqid 重命名为 seq1..seqN。

        输入: genome FASTA。
        输出: lai/genome.renamed.fa + lai/id_map.tsv。
        """
        input:
            genome=lambda w: spath(w, "genome"),
        output:
            fasta=os.path.join(RESULTS_DIR, "{species}", "lai", "genome.renamed.fa"),
            map=os.path.join(RESULTS_DIR, "{species}", "lai", "id_map.tsv"),
        params:
            python=PYTHON,
            script=os.path.join(BASE_DIR, "workflow", "scripts", "qc", "prepare_lai_genome.py"),
        threads: 1
        resources:
            mem_mb=resource("qc", "mem_mb") or 8000
        shell:
            """
            set -euo pipefail
            mkdir -p "$(dirname {output.fasta})"
            {params.python} {params.script} --genome {input.genome} \
                --out-fasta {output.fasta} --out-map {output.map}
            """

    rule ltr_annotation:
        """LTR 注释（LTR_FINDER_parallel + gt + LTR_retriever）。

        输入: lai/genome.renamed.fa。
        输出: lai/ 下的 rawLTR.scn / pass.list / .out。
        """
        input:
            genome=os.path.join(RESULTS_DIR, "{species}", "lai", "genome.renamed.fa"),
        output:
            raw=os.path.join(RESULTS_DIR, "{species}", "lai", "{species}.rawLTR.scn"),
            pass_list=os.path.join(RESULTS_DIR, "{species}", "lai", "genome.renamed.fa.pass.list"),
            out=os.path.join(RESULTS_DIR, "{species}", "lai", "genome.renamed.fa.out"),
        params:
            outdir=os.path.join(RESULTS_DIR, "{species}", "lai"),
            prefix="{species}",
            ltr_finder_threads=config["qc"]["lai"]["ltr_finder_threads"],
            ltr_retriever_threads=config["qc"]["lai"]["ltr_retriever_threads"],
            size=config["qc"]["lai"]["ltr_finder_size"],
            time=config["qc"]["lai"]["ltr_finder_time"],
            ltr_finder=TOOLS["ltr_finder_parallel"],
            gt=TOOLS["gt"],
            ltr_retriever=TOOLS["ltr_retriever"],
            script=os.path.join(BASE_DIR, "workflow", "scripts", "qc", "run_ltr.sh"),
        threads: config["qc"]["lai"]["ltr_finder_threads"]
        resources:
            mem_mb=resource("ltr", "mem_mb") or 32000
        shell:
            """
            set -euo pipefail
            bash {params.script} {input.genome} {params.outdir} {params.prefix} \
                {params.ltr_finder_threads} {params.ltr_retriever_threads} \
                {params.size} {params.time} {params.ltr_finder} {params.gt} \
                {params.ltr_retriever}
            """

    rule run_lai:
        """计算 LAI 指数。

        输入: LTR 产物（pass.list、.out）。
        输出: lai/{species}.out.LAI。
        """
        input:
            pass_list=os.path.join(RESULTS_DIR, "{species}", "lai", "genome.renamed.fa.pass.list"),
            out=os.path.join(RESULTS_DIR, "{species}", "lai", "genome.renamed.fa.out"),
        output:
            lai=os.path.join(RESULTS_DIR, "{species}", "lai", "{species}.out.LAI"),
        params:
            outdir=os.path.join(RESULTS_DIR, "{species}", "lai"),
            prefix="{species}",
            genome=os.path.join(RESULTS_DIR, "{species}", "lai", "genome.renamed.fa"),
            threads=config["qc"]["lai"]["lai_threads"],
            lai=TOOLS["lai"],
            script=os.path.join(BASE_DIR, "workflow", "scripts", "qc", "run_lai.sh"),
        threads: config["qc"]["lai"]["lai_threads"]
        resources:
            mem_mb=resource("lai", "mem_mb") or 32000
        shell:
            """
            set -euo pipefail
            bash {params.script} {params.genome} {params.outdir} {params.prefix} \
                {params.threads} {params.lai}
            """

    rule parse_lai:
        """解析 LAI 输出。

        输入: lai/{species}.out.LAI。
        输出: qc/lai.json。
        """
        input:
            lai=os.path.join(RESULTS_DIR, "{species}", "lai", "{species}.out.LAI"),
        output:
            json=os.path.join(RESULTS_DIR, "{species}", "qc", "lai.json"),
        params:
            python=PYTHON,
            script=os.path.join(BASE_DIR, "workflow", "scripts", "qc", "parse_lai.py"),
        threads: 1
        resources:
            mem_mb=resource("qc", "mem_mb") or 8000
        shell:
            """
            set -euo pipefail
            {params.python} {params.script} --input {input.lai} --out {output.json}
            """


if config["qc"]["busco"]["enabled"]:
    rule run_busco:
        """BUSCO 蛋白模式评估。

        输入: longest/pro_longest.fasta。
        输出: busco/{species}/（BUSCO 结果目录）。
        """
        input:
            proteins=os.path.join(RESULTS_DIR, "{species}", "longest", "pro_longest.fasta"),
        output:
            outdir=directory(os.path.join(RESULTS_DIR, "{species}", "busco", "{species}")),
        params:
            busco=TOOLS["busco"],
            lineage=os.path.join(
                TOOLS["busco_lineage_dir"],
                config["qc"]["busco"]["lineage"],
            ),
            augustus=config["qc"]["busco"]["augustus_species"],
            prefix="{species}",
            script=os.path.join(BASE_DIR, "workflow", "scripts", "qc", "run_busco.sh"),
        threads: config["qc"]["busco"]["threads"]
        resources:
            mem_mb=resource("busco", "mem_mb") or 16000
        shell:
            """
            set -euo pipefail
            bash {params.script} {input.proteins} {output.outdir} {params.prefix} \
                {params.lineage} {params.augustus} {threads} {params.busco}
            """

    rule parse_busco:
        """解析 BUSCO short_summary。

        输入: busco/{species}/ 结果目录。
        输出: qc/busco.json。
        """
        input:
            outdir=os.path.join(RESULTS_DIR, "{species}", "busco", "{species}"),
        output:
            json=os.path.join(RESULTS_DIR, "{species}", "qc", "busco.json"),
        params:
            python=PYTHON,
            script=os.path.join(BASE_DIR, "workflow", "scripts", "qc", "parse_busco.py"),
            lineage=config["qc"]["busco"]["lineage"],
        threads: 1
        resources:
            mem_mb=resource("qc", "mem_mb") or 8000
        shell:
            """
            set -euo pipefail
            {params.python} {params.script} --input {input.outdir} --out {output.json} \
                --lineage {params.lineage}
            """

rule qc_report:
    """汇总 QC。

    输入: 实际存在的各 qc/*.json（_qc_inputs 按 qc_completed 过滤）+ metadata.yaml。
    输出: qc/qc_report.yaml + qc_report.json。
    """
    input:
        qc_files=_qc_inputs,
        metadata=lambda w: spath(w, "metadata"),
    output:
        yaml=os.path.join(RESULTS_DIR, "{species}", "qc", "qc_report.yaml"),
        json=os.path.join(RESULTS_DIR, "{species}", "qc", "qc_report.json"),
    params:
        python=PYTHON,
        script=os.path.join(BASE_DIR, "workflow", "scripts", "aggregate_report.py"),
        validation=os.path.join(RESULTS_DIR, "{species}", "validated", "validation.json"),
        genome_size=os.path.join(RESULTS_DIR, "{species}", "qc", "genome_size.json"),
        assembly_stats=os.path.join(RESULTS_DIR, "{species}", "qc", "assembly_stats.json"),
        lai=os.path.join(RESULTS_DIR, "{species}", "qc", "lai.json"),
        busco=os.path.join(RESULTS_DIR, "{species}", "qc", "busco.json"),
        te=os.path.join(RESULTS_DIR, "{species}", "qc", "te.json"),
    threads: 1
    resources:
        mem_mb=resource("qc", "mem_mb") or 8000
    shell:
        """
        set -euo pipefail
        {params.python} {params.script} --mode qc --species {wildcards.species} \
            --metadata {input.metadata} --validation {params.validation} \
            --genome-size {params.genome_size} --assembly-stats {params.assembly_stats} \
            --lai {params.lai} --busco {params.busco} --te {params.te} \
            --out-yaml {output.yaml} --out-json {output.json}
        """
