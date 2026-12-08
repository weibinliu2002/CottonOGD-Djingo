"""每个基因取最长序列，调用用户脚本 longest_protein_by_gene.py。

三个 rule 分别处理 pro / cds / mrna：
可选 check_longest 汇总三者 ID 一致性。"""

_LONGEST_TOOL = TOOLS["longest_protein_by_gene"]


# Snakemake parses real rule blocks; the three runs are kept explicit so the DAG
# and linting stay straightforward.

rule longest_protein:
    input:
        fa=os.path.join(RESULTS_DIR, "{species}", "sequences", "pro.fa"),
    output:
        fasta=os.path.join(RESULTS_DIR, "{species}", "longest", "pro_longest.fasta"),
        unmapped_tsv=os.path.join(RESULTS_DIR, "{species}", "longest", "pro_longest.unmapped.tsv"),
        unmapped_fa=os.path.join(RESULTS_DIR, "{species}", "longest", "pro_longest.unmapped.fa"),
        stats=os.path.join(RESULTS_DIR, "{species}", "longest", "pro_longest.stats.json"),
    params:
        python=PYTHON,
        script=os.path.join(BASE_DIR, "workflow", "scripts", "longest", "run_longest.py"),
        tool=_LONGEST_TOOL,
        # genes.fixed.gff 是 fa 的上游（extract_sequences 已声明），只作为路径参数。
        gff=os.path.join(RESULTS_DIR, "{species}", "sequences", "genes.fixed.gff"),
        min_rate=config["longest"]["min_mapping_rate"],
    threads: 1
    resources:
        mem_mb=resource("default", "mem_mb") or 2000
    shell:
        """
        set -euo pipefail
        mkdir -p "$(dirname {output.fasta})"
        {params.python} {params.script} \
            --input {input.fa} \
            --gff {params.gff} \
            --out {output.fasta} \
            --unmapped-tsv {output.unmapped_tsv} \
            --unmapped-fasta {output.unmapped_fa} \
            --stats {output.stats} \
            --tool {params.tool} \
            --min-mapping-rate {params.min_rate}
        """


rule longest_cds:
    input:
        fa=os.path.join(RESULTS_DIR, "{species}", "sequences", "cds.fa"),
    output:
        fasta=os.path.join(RESULTS_DIR, "{species}", "longest", "cds_longest.fasta"),
        unmapped_tsv=os.path.join(RESULTS_DIR, "{species}", "longest", "cds_longest.unmapped.tsv"),
        unmapped_fa=os.path.join(RESULTS_DIR, "{species}", "longest", "cds_longest.unmapped.fa"),
        stats=os.path.join(RESULTS_DIR, "{species}", "longest", "cds_longest.stats.json"),
    params:
        python=PYTHON,
        script=os.path.join(BASE_DIR, "workflow", "scripts", "longest", "run_longest.py"),
        tool=_LONGEST_TOOL,
        # genes.fixed.gff 是 fa 的上游（extract_sequences 已声明），只作为路径参数。
        gff=os.path.join(RESULTS_DIR, "{species}", "sequences", "genes.fixed.gff"),
    threads: 1
    resources:
        mem_mb=resource("default", "mem_mb") or 2000
    shell:
        """
        set -euo pipefail
        mkdir -p "$(dirname {output.fasta})"
        {params.python} {params.script} \
            --input {input.fa} --gff {params.gff} --out {output.fasta} \
            --unmapped-tsv {output.unmapped_tsv} \
            --unmapped-fasta {output.unmapped_fa} \
            --stats {output.stats} --tool {params.tool}
        """


rule longest_mrna:
    input:
        fa=os.path.join(RESULTS_DIR, "{species}", "sequences", "mrna.fa"),
    output:
        fasta=os.path.join(RESULTS_DIR, "{species}", "longest", "mrna_longest.fasta"),
        unmapped_tsv=os.path.join(RESULTS_DIR, "{species}", "longest", "mrna_longest.unmapped.tsv"),
        unmapped_fa=os.path.join(RESULTS_DIR, "{species}", "longest", "mrna_longest.unmapped.fa"),
        stats=os.path.join(RESULTS_DIR, "{species}", "longest", "mrna_longest.stats.json"),
    params:
        python=PYTHON,
        script=os.path.join(BASE_DIR, "workflow", "scripts", "longest", "run_longest.py"),
        tool=_LONGEST_TOOL,
        # genes.fixed.gff 是 fa 的上游（extract_sequences 已声明），只作为路径参数。
        gff=os.path.join(RESULTS_DIR, "{species}", "sequences", "genes.fixed.gff"),
    threads: 1
    resources:
        mem_mb=resource("default", "mem_mb") or 2000
    shell:
        """
        set -euo pipefail
        mkdir -p "$(dirname {output.fasta})"
        {params.python} {params.script} \
            --input {input.fa} --gff {params.gff} --out {output.fasta} \
            --unmapped-tsv {output.unmapped_tsv} \
            --unmapped-fasta {output.unmapped_fa} \
            --stats {output.stats} --tool {params.tool}
        """


if config["longest"]["consistency_check"]:
    rule check_longest:
        input:
            pro=os.path.join(RESULTS_DIR, "{species}", "longest", "pro_longest.fasta"),
            cds=os.path.join(RESULTS_DIR, "{species}", "longest", "cds_longest.fasta"),
            mrna=os.path.join(RESULTS_DIR, "{species}", "longest", "mrna_longest.fasta"),
        output:
            report=os.path.join(RESULTS_DIR, "{species}", "longest", "longest_check.json"),
        params:
            python=PYTHON,
            script=os.path.join(BASE_DIR, "workflow", "scripts", "longest", "check_longest_consistency.py"),
        threads: 1
        resources:
            mem_mb=resource("default", "mem_mb") or 2000
        shell:
            """
            set -euo pipefail
            {params.python} {params.script} \
                --pro {input.pro} --cds {input.cds} --mrna {input.mrna} \
                --out {output.report}
            """