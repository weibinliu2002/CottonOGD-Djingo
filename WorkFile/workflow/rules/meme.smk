"""Per-group MEME motif discovery (iTAK families/subfamilies + OrthoFinder OGs).

Groups are discovered at runtime by ``prepare_meme_groups`` (a checkpoint)
because iTAK family names and the OG list cannot be enumerated at DAG-build
time.  Each group is analysed independently; a failed group is recorded in its
metrics.json and does not abort the rest of the batch.
"""

MEME_CFG = config.get("meme", {})
MEME_ROOT = os.path.join(RESULTS_ROOT, MEME_CFG.get("results_dir", "meme"))
MEME_GROUPS = os.path.join(MEME_ROOT, "groups")
MEME_OUT = os.path.join(MEME_ROOT, "out")
MEME_SUMMARY = os.path.join(MEME_ROOT, "summary")

MEME_TOOLS = config.get("tools", {})
MEME_BIN = MEME_CFG.get("meme_bin") or MEME_TOOLS.get("meme", "meme")
MAST_BIN = MEME_CFG.get("mast_bin") or MEME_TOOLS.get("mast", "mast")
MEME_DATA_DIR = MEME_CFG.get("meme_data_dir", "")
MEME_RUN_MAST = bool(MEME_CFG.get("run_mast", True))
MEME_TIMEOUT = int(MEME_CFG.get("timeout", 15000))


def _meme_key(wildcards):
    """'itak_subfamily_...' / 'itak_family_...' / 'og_...' -> config key."""
    return "orthofinder" if wildcards.group_id.startswith("og_") else "itak"


def _meme_profile(wildcards):
    """Return the parameter dict for a group (subfamily uses its own profile)."""
    cfg = MEME_CFG.get(_meme_key(wildcards), {}) or {}
    if _meme_key(wildcards) == "itak" and wildcards.group_id.startswith(
            "itak_subfamily_"):
        return cfg.get("subfamily_params") or cfg.get("params") or {}
    return cfg.get("params") or {}


def _meme_opts(wildcards):
    p = _meme_profile(wildcards)
    pairs = [
        ("mod", p.get("mod", "zoops")),
        ("nmotifs", p.get("nmotifs", 20)),
        ("minw", p.get("minw", 6)),
        ("maxw", p.get("maxw", 30)),
        ("minsites", p.get("minsites", 5)),
        ("maxsites", p.get("maxsites", 500)),
        ("evt", p.get("evt", 1)),
        ("objfun", p.get("objfun", "classic")),
        ("markov-order", p.get("markov_order", 0)),
        ("prior", p.get("prior", "dmix")),
        ("spmap", p.get("spmap", "pam")),
        ("time", p.get("time", 14400)),
    ]
    return " ".join(f"--{name} {value}" for name, value in pairs)


def _meme_manifest(wildcards):
    """Path of the checkpoint manifest, triggering it when not yet built."""
    ck = checkpoints.prepare_meme_groups.get(**wildcards)
    return ck.output.manifest


def _meme_group_ids(wildcards):
    import csv
    with open(_meme_manifest(wildcards), "r", encoding="utf-8") as fh:
        return [row["group_id"] for row in csv.DictReader(fh, delimiter="\t")]


def _meme_group_targets(wildcards):
    return expand(
        os.path.join(MEME_OUT, "{group_id}", "meme.done"),
        group_id=_meme_group_ids(wildcards),
    )


def _meme_threads(wildcards):
    if wildcards.group_id.startswith("og_"):
        return (MEME_CFG.get("orthofinder", {}) or {}).get("threads", 2)
    return (MEME_CFG.get("itak", {}) or {}).get("threads", 4)


checkpoint prepare_meme_groups:
    """Extract pooled iTAK family/subfamily FASTA and select OG FASTA."""
    output:
        manifest=os.path.join(MEME_GROUPS, "groups.tsv"),
        meta=os.path.join(MEME_GROUPS, "groups.meta.json"),
        done=os.path.join(MEME_GROUPS, "groups.done"),
    params:
        python=PYTHON,
        script=os.path.join(BASE_DIR, "workflow", "scripts", "meme",
                            "prepare_meme_groups.py"),
        base_dir=BASE_DIR,
        samples=os.path.join(BASE_DIR, config.get("samples_file", "samples.yaml")),
        results_genome=RESULTS_DIR,
        out=MEME_GROUPS,
        itak_flag="--itak" if (MEME_CFG.get("itak", {}) or {}).get("enabled", True)
        else "--no-itak",
        itak_family="--itak-family"
        if (MEME_CFG.get("itak", {}) or {}).get("include_family", True)
        else "--no-itak-family",
        itak_subfamily="--itak-subfamily"
        if (MEME_CFG.get("itak", {}) or {}).get("include_subfamily", True)
        else "--no-itak-subfamily",
        itak_legacy_dir=(MEME_CFG.get("itak", {}) or {}).get(
            "legacy_dir", ""),
        # lambda: literal braces would be parsed as wildcards in params.
        itak_legacy_dirname=lambda w: (MEME_CFG.get("itak", {}) or {}).get(
            "legacy_dirname", "{species}.pro"),
        itak_min_sequences=(MEME_CFG.get("itak", {}) or {}).get(
            "min_sequences", 3),
        # Only pass the flag+dir together, so the dir is not left dangling
        # as an unrecognized positional argument when orthofinder is off.
        orthofinder_args="--orthofinder --orthofinder-dir \"{}\"".format(
            (MEME_CFG.get("orthofinder", {}) or {}).get("dir", ""))
        if (MEME_CFG.get("orthofinder", {}) or {}).get("enabled", False)
        else "",
        orthofinder_min_sequences=(MEME_CFG.get("orthofinder", {}) or {}).get(
            "min_sequences", 3),
        orthofinder_max_sequences=(MEME_CFG.get("orthofinder", {}) or {}).get(
            "max_sequences", 0),
        orthofinder_max_groups=(MEME_CFG.get("orthofinder", {}) or {}).get(
            "max_groups", 0),
        orthofinder_shard_index=(MEME_CFG.get("orthofinder", {}) or {}).get(
            "shard_index", 0),
        orthofinder_shard_count=(MEME_CFG.get("orthofinder", {}) or {}).get(
            "shard_count", 1),
    threads: 1
    resources:
        mem_mb=resource("meme", "mem_mb") or 8000
    shell:
        """
        set -euo pipefail
        {params.python} {params.script} \
            --base-dir {params.base_dir} \
            --samples {params.samples} \
            --results-genome {params.results_genome} \
            --out {params.out} \
            --itak-legacy-dir "{params.itak_legacy_dir}" \
            --itak-legacy-dirname "{params.itak_legacy_dirname}" \
            --itak-min-sequences {params.itak_min_sequences} \
            --orthofinder-min-sequences {params.orthofinder_min_sequences} \
            --orthofinder-max-sequences {params.orthofinder_max_sequences} \
            --orthofinder-max-groups {params.orthofinder_max_groups} \
            --orthofinder-shard-index {params.orthofinder_shard_index} \
            --orthofinder-shard-count {params.orthofinder_shard_count} \
            {params.itak_flag} {params.itak_family} {params.itak_subfamily} \
            {params.orthofinder_args}
        """


rule meme_group:
    """Run MEME (+MAST) for one family/subfamily/orthogroup."""
    input:
        fasta=os.path.join(MEME_GROUPS, "groups", "{group_id}",
                           "sequences.fa"),
        manifest=os.path.join(MEME_GROUPS, "groups.tsv"),
    output:
        metrics=os.path.join(MEME_OUT, "{group_id}", "metrics.json"),
        done=os.path.join(MEME_OUT, "{group_id}", "meme.done"),
    params:
        python=PYTHON,
        script=os.path.join(BASE_DIR, "workflow", "scripts", "meme",
                            "run_meme.py"),
        outdir=lambda w: os.path.join(MEME_OUT, w.group_id),
        meme=MEME_BIN,
        mast=MAST_BIN,
        meme_data_dir=MEME_DATA_DIR,
        opts=_meme_opts,
        timeout=MEME_TIMEOUT,
        mast_flag="--run-mast" if MEME_RUN_MAST else "--no-mast",
        min_sequences=lambda w: (
            MEME_CFG.get(_meme_key(w), {}) or {}).get("min_sequences", 3),
        max_sequences=lambda w: (
            MEME_CFG.get(_meme_key(w), {}) or {}).get("max_sequences", 0),
    threads: _meme_threads
    resources:
        mem_mb=resource("meme", "mem_mb") or 8000
    shell:
        """
        set -euo pipefail
        mkdir -p {params.outdir}
        {params.python} {params.script} \
            --fasta {input.fasta} \
            --outdir {params.outdir} \
            --group-id {wildcards.group_id} \
            --meme {params.meme} \
            --mast {params.mast} \
            --meme-data-dir "{params.meme_data_dir}" \
            --p {threads} \
            --timeout {params.timeout} \
            --min-sequences {params.min_sequences} \
            --max-sequences {params.max_sequences} \
            {params.opts} {params.mast_flag}
        """


rule meme_summary:
    """Collect per-group status and motif statistics."""
    input:
        done=_meme_group_targets,
        manifest=os.path.join(MEME_GROUPS, "groups.tsv"),
        meta=os.path.join(MEME_GROUPS, "groups.meta.json"),
    output:
        members=os.path.join(MEME_SUMMARY, "members.tsv"),
        summary=os.path.join(MEME_SUMMARY, "summary.json"),
    params:
        python=PYTHON,
        script=os.path.join(BASE_DIR, "workflow", "scripts", "meme",
                            "aggregate_meme.py"),
        results=MEME_OUT,
        out=MEME_SUMMARY,
    threads: 1
    resources:
        mem_mb=2000
    shell:
        """
        set -euo pipefail
        {params.python} {params.script} \
            --results {params.results} --out {params.out}
        """