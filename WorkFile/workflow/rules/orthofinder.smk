"""OrthoFinder 占位流程（默认关闭）。

prepare_orthofinder_inputs: 输入各 genome 的 longest/pro_longest.fasta；
                            输出 results/orthofinder/input/。
orthofinder: 输入上述目录；输出 results/orthofinder/{results,orthofinder.done}。


The I/O contract is fixed now so enabling this branch later needs no changes
elsewhere:

    input : directory of one longest-protein FASTA per species
    output: OrthoFinder results directory

Future incremental strategy (see README):
  1. run a full analysis once on the core species set;
  2. add all remaining species with `orthofinder --assign ... --core ...`;
  3. for new species use the same `--assign`/`--core` flow instead of a full
     rerun. Note: OrthoFinder 3.x `-op` only prepares input files; it does not
     append species, so it must not be used for incremental updates.
"""

rule prepare_orthofinder_inputs:
    output:
        # OrthoFinder 聚合目录是跨基因组的产物，留在 results/ 根（RESULTS_ROOT）。
        directory(os.path.join(RESULTS_ROOT, "orthofinder", "input")),
    params:
        longest=lambda w: [
            os.path.join(RESULTS_DIR, s["id"], "longest", "pro_longest.fasta")
            for s in SAMPLES
        ],
    threads: 1
    resources:
        mem_mb=resource("qc", "mem_mb") or 8000
    shell:
        """
        set -euo pipefail
        mkdir -p {output}
        for f in {params.longest}; do
            ln -sf "$(readlink -f "$f")" "{output}/$(basename "$(dirname "$(dirname "$f")")").pro.fa"
        done
        """


rule orthofinder:
    input:
        proteins=os.path.join(RESULTS_ROOT, "orthofinder", "input"),
    output:
        done=os.path.join(RESULTS_ROOT, "orthofinder", "orthofinder.done"),
    params:
        outdir=os.path.join(RESULTS_ROOT, "orthofinder", "results"),
        orthofinder=TOOLS["orthofinder"],
        threads=module_opt("orthofinder", "threads", 32),
        search=module_opt("orthofinder", "search", "diamond"),
    threads: module_opt("orthofinder", "threads", 32)
    resources:
        mem_mb=resource("orthofinder", "mem_mb") or 64000
    shell:
        """
        set -euo pipefail
        mkdir -p {params.outdir}
        {params.orthofinder} -f {input.proteins} -t {params.threads} \
            -a {params.threads} -S {params.search} -o {params.outdir}
        touch {output.done}
        """