"""每个基因组的 TF/TR/激酶系统发育树（iTAK tree runner）。

itak_phylogeny: 输入 validated 标记、pro.fa、iTAK 分类表；
                输出 phylogeny/phylogeny.done。
"""

_PHYLO = config.get("phylogeny", {}) or {}

if _PHYLO.get("enabled", False):
    rule itak_phylogeny:
        input:
            validation=os.path.join(RESULTS_DIR, "{species}", "validated", "validation.done"),
            proteins=os.path.join(RESULTS_DIR, "{species}", "sequences", "pro.fa"),
            tf=os.path.join(RESULTS_DIR, "{species}", "annotation", "itak", "tf_classification.txt"),
            combined=os.path.join(RESULTS_DIR, "{species}", "annotation", "itak", "tf_tr_kinase_with_uniprot.txt"),
        output:
            done=os.path.join(RESULTS_DIR, "{species}", "phylogeny", "phylogeny.done"),
        params:
            script=_PHYLO.get("script", "workflow/scripts/phylogeny/run_itak_phylogeny.sh"),
            threads=_PHYLO.get("threads", 8),
            jobs=_PHYLO.get("jobs", 4),
            sentinel=os.path.join(RESULTS_DIR, "{species}", "phylogeny", "phylogeny.done"),
        threads: 1
        resources:
            mem_mb=resource("phylogeny", "mem_mb") or 16000
        shell:
            """
            set -euo pipefail
            PHYLOGENY_SENTINEL={params.sentinel} THREADS={params.threads} JOBS={params.jobs} \\
                bash {params.script} --genome {wildcards.species}.pro
            """
