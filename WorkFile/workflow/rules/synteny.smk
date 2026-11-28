"""Genome synteny (gene-level MCscan via jcvi) rule module.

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

synteny_cfg = config.get("synteny", {})
SYNTENY_ENABLED = synteny_cfg.get("enabled", False)

if SYNTENY_ENABLED:
    BASE = config["base_dir"]
    RESULTS = os.path.join(BASE, config.get("results_dir", "results"))
    SYNTENY_ROOT = synteny_cfg.get("results_dir",
                                   os.path.join(RESULTS, "synteny"))
    GENOME_DIR = config["paths"]["genome_by_species"]
    PAIRS_TSV = os.path.join(BASE, "metadata", "cotton_core_liftover_pairs.tsv")
    SYN_SCRIPTS = os.path.join(BASE, "workflow", "scripts", "synteny")
    PYTHON = synteny_cfg.get("python",
                             "/data/web/CottonOGD/OGD/backend/venv/bin/python")
    JCVI_PYTHON = synteny_cfg.get(
        "jcvi_python", "/data/web/CottonOGD/OGD/backend/venv/bin/python")
    CPUS = synteny_cfg.get("cpus", 8)

    def _read_pairs():
        import csv
        with open(PAIRS_TSV, "r", encoding="utf-8") as fh:
            return list(csv.DictReader(fh, delimiter="\t"))

    def _pair_dir(p):
        return os.path.join(SYNTENY_ROOT,
                            f"{p['source_id']}_to_{p['target_id']}")

    def _synteny_targets():
        which = synteny_cfg.get("pairs", "test")  # 'test' | 'all' | list
        allp = _read_pairs()
        if which == "all":
            return allp
        if which == "test":
            test = synteny_cfg.get("test_pairs",
                                   [("G.hirsutumAD1_TM-1_HAU_v1.1",
                                     "G.hirsutumAD1_TM-1_HAU_v1")])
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
        """Build {genome}.pep + {genome}.bed for jcvi from protein FASTA + GFF."""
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
        """Compute MCscan blocks + Sankey + jcvi figures (base64) via jcvi, emit JSON.

        jcvi's ``catalog ortholog <a> <b>`` looks for ``{a}.pep/.bed`` and
        ``{b}.pep/.bed`` *flat* in the directory it runs from, so both genomes'
        .pep/.bed must share one directory (``input/``), which is ``--pep-dir``.
        The jcvi figures (karyotype, dotplot, depth) are written as PNGs into
        ``{pair}/figures/`` and embedded base64 in ``synteny.json``.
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
            mem_mb=synteny_cfg.get("mem_mb", 16000)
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
    # NOTE: not named `_targets` -- that would clobber the Snakefile's default
    # target list (both live in the same global namespace after include).
    _synteny_json_targets = []
    for _p in _synteny_targets():
        _synteny_json_targets.append(os.path.join(_pair_dir(_p), "synteny.json"))

    # Self-pairs: compare each genome against itself so within-genome
    # (duplication / microsynteny) lookups have a precomputed jcvi result.
    # These reuse the same run_synteny rule with source_id == target_id, so the
    # output is <genome>_to_<genome>/synteny.json.
    _self_genomes = sorted(
        {gid for p in _read_pairs() for gid in (p["source_id"], p["target_id"])}
    )
    for _gid in _self_genomes:
        _synteny_json_targets.append(
            os.path.join(_pair_dir({"source_id": _gid, "target_id": _gid}),
                         "synteny.json")
        )

    # Drop duplicates while preserving order (a genome can appear in many pairs).
    _synteny_json_targets = list(dict.fromkeys(_synteny_json_targets))

    if _synteny_json_targets:
        rule all_synteny:
            """Compute every configured synteny pair (jcvi MCscan -> JSON),
            including each genome compared against itself."""
            input:
                _synteny_json_targets
