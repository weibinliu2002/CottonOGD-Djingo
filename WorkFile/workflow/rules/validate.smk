"""输入校验，是每个基因组 DAG 分支的根节点。"""

rule validate_input:
    """校验 genome FASTA / GFF3 / metadata。

    输入: samples.yaml 中的 genome、gff、metadata 三个真实文件。
    输出: validated/validation.json + validation.done；校验失败以非零退出码终止。
    """
    input:
        genome=lambda w: spath(w, "genome"),
        gff=lambda w: spath(w, "gff"),
        metadata=lambda w: spath(w, "metadata"),
    output:
        report=os.path.join(RESULTS_DIR, "{species}", "validated", "validation.json"),
        done=os.path.join(RESULTS_DIR, "{species}", "validated", "validation.done"),
    params:
        python=PYTHON,
        script=os.path.join(BASE_DIR, "workflow", "scripts", "validate_input.py"),
        species="{species}",
        allow_id_alias=("--allow-id-alias" if config["validate"]["allow_id_alias"] else ""),
    threads: 1
    resources:
        mem_mb=resource("validate", "mem_mb") or 2000
    shell:
        """
        set -euo pipefail
        mkdir -p "$(dirname {output.report})"
        {params.python} {params.script} \
            --species {params.species} \
            --genome {input.genome} \
            --gff {input.gff} \
            --metadata {input.metadata} \
            --out {output.report} \
            {params.allow_id_alias}
        touch {output.done}
        """