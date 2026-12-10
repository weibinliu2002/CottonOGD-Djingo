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
     append species, so it must not be used for incremental updates."""

rule prepare_orthofinder_inputs:
    """汇总各基因组的最长蛋白序列到 OrthoFinder 聚合输入目录。


    I/O 契约固定后，以后启用本分支无需他处改动：
      input : 一个最长蛋白 FASTA 目录（每物种一个）
      output: OrthoFinder 结果目录

    未来增量策略（见 README）：
      1. 先在核心物种集上跑一次全量分析；
      2. 其余物种用 `orthofinder --assign ... --core ...` 加入；
      3. 新物种同理用 `--assign`/`--core`，不做全量 rerun。注意 OrthoFinder 3.x
         的 `-op` 只准备输入文件，不追加物种，不可用于增量更新。"""
    input:
        # 必须作为 input 声明，否则本规则不会被排在 longest_protein 之后。
        # 用净化后的蛋白（internal stop 已替换为 X）：与 InterProScan 使用同一
        # 份 <prefix>.sanitized.fasta，保证跨工具输入一致。若某物种尚未跑过
        # InterProScan（无 sanitized 文件），回退到原始 pro_longest.fasta。
        longest=lambda w: [
            os.path.join(RESULTS_DIR, s["id"], "annotation", "interproscan",
                         f"{s['id']}.sanitized.fasta")
            if os.path.exists(os.path.join(RESULTS_DIR, s["id"], "annotation",
                                           "interproscan", f"{s['id']}.sanitized.fasta"))
            else os.path.join(RESULTS_DIR, s["id"], "longest", "pro_longest.fasta")
            for s in SAMPLES
        ],
    output:
        # OrthoFinder 聚合目录是跨基因组的产物，留在 results 根（RESULTS_ROOT）。
        directory(os.path.join(RESULTS_ROOT, "orthofinder", "input")),
    threads: 1
    resources:
        mem_mb=resource("qc", "mem_mb") or 8000
    shell:
        """
        set -euo pipefail
        mkdir -p {output}
        for f in {input.longest}; do
            ln -sf "$(readlink -f "$f")" "{output}/$(basename "$(dirname "$(dirname "$f")")").fa"
        done
        """


rule orthofinder:
    """运行 OrthoFinder 计算直系同源基因组。"""
    input:
        proteins=os.path.join(RESULTS_ROOT, "orthofinder", "input"),
    output:
        done=os.path.join(RESULTS_ROOT, "orthofinder", "orthofinder.done"),
    params:
        outdir=os.path.join(RESULTS_ROOT, "orthofinder", "results"),
        orthofinder=TOOLS["orthofinder"],
        threads=module_opt("orthofinder", "threads", 32),
        search=module_opt("orthofinder", "search", "diamond"),
        coreresult=module_opt("orthofinder", "coreresult",
                              "/data/web/CottonOGD/OGD/backend/data/Orthofinder")
    threads: module_opt("orthofinder", "threads", 32)
    resources:
        mem_mb=resource("orthofinder", "mem_mb") or 64000
    shell:
        """
        set -euo pipefail
        mkdir -p {params.outdir}
        {params.orthofinder} -assign {input.proteins} -core {params.coreresult} -t {params.threads} \
            -a {params.threads} -S {params.search} -o {params.outdir}
        touch {output.done}
        """