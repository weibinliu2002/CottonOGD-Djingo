"""Run MEME independently for each genome from pre-split iTAK FASTA files."""

_MEME_CFG = config.get("meme", {}) or {}
_MEME_ITAK = _MEME_CFG.get("itak", {}) or {}

if _MEME_CFG.get("enabled", False) and _MEME_ITAK.get("enabled", True):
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
            samples=os.path.join(BASE_DIR, config.get("samples_file", "samples.yaml")),
            output=RESULTS_DIR,
            python=PYTHON,
            meme=_MEME_CFG.get("meme_bin", "meme"),
            mast=_MEME_CFG.get("mast_bin", "mast"),
            data_dir=_MEME_CFG.get("meme_data_dir", ""),
            min_seq=_MEME_ITAK.get("min_sequences", 3),
            group_min=_MEME_ITAK.get("min_sequences", 3),
            timeout=_MEME_CFG.get("timeout", 15000),
            categories=",".join(_MEME_ITAK.get("categories", ["TF", "TR", "kinase"])),
        threads: _MEME_ITAK.get("threads", 4)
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
