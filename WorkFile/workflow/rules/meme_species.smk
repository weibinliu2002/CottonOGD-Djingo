"""对每个基因组独立运行 MEME（输入为 iTAK 切分好的 TF/TR/激酶 FASTA）。

meme_species: 输入 itak/{tf,tr,kinase}_sequence.fasta + tf_classification.txt；
              输出 meme/meme.done（分组清单与每组 metrics 在 meme/ 下）。
"""

_MEME_CFG = config["meme"] or {}
_MEME_ITAK = _MEME_CFG["itak"] or {}

if _MEME_CFG["enabled"] and _MEME_ITAK["enabled"]:
    rule meme_species:
        input:
            itak=os.path.join(RESULTS_DIR, "{species}", "annotation", "itak", "tf_sequence.fasta"),
            tr=os.path.join(RESULTS_DIR, "{species}", "annotation", "itak", "tr_sequence.fasta"),
            kinase=os.path.join(RESULTS_DIR, "{species}", "annotation", "itak", "kinase_sequence.fasta"),
            classification=os.path.join(RESULTS_DIR, "{species}", "annotation", "itak", "tf_classification.txt"),
        output:
            done=os.path.join(RESULTS_DIR, "{species}", "meme", "meme.done"),
        params:
            script=os.path.join(BASE_DIR, "workflow", "scripts", "meme", "run_species_meme.sh"),
            prepare=os.path.join(BASE_DIR, "workflow", "scripts", "meme", "prepare_meme_groups.py"),
            run_meme=os.path.join(BASE_DIR, "workflow", "scripts", "meme", "run_meme.py"),
            base_dir=BASE_DIR,
            samples=os.path.join(BASE_DIR, config["samples_file"]),
            output=RESULTS_DIR,
            python=PYTHON,
            meme=_MEME_CFG["meme_bin"],
            mast=_MEME_CFG["mast_bin"],
            data_dir=_MEME_CFG["meme_data_dir"],
            min_seq=_MEME_ITAK["min_sequences"],
            group_min=_MEME_ITAK["min_sequences"],
            timeout=_MEME_CFG["timeout"],
            categories=",".join(_MEME_ITAK["categories"]),
        threads: _MEME_ITAK["threads"]
        resources:
            mem_mb=resource("meme", "mem_mb") or 8000
        shell:
            """
            bash {params.script} {wildcards.species} {RESULTS_ROOT}/genome {params.output} \\
                {params.python} {params.prepare} {params.run_meme} \\
                {params.meme} {params.mast} {params.data_dir} {params.min_seq} \\
                {params.timeout} {params.group_min} {params.base_dir} {params.samples} \\
                {params.categories}
            """
