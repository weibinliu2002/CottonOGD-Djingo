"""JBrowse：装配/GFF 轨道以及 GO/KEGG 注释轨道。"""

_FA_CFG = config["modules"]["functional_annotation"]
_JB = config["modules"]["jbrowse"]


def _track_inputs(wildcards):
    """仅请求本次运行实际会产出的注释文件。"""
    items = []
    if _FA_CFG["enabled"] and _FA_CFG["eggnog"]:
        base = os.path.join(RESULTS_DIR, wildcards.species, "annotation", "eggnog")
        items.append(os.path.join(base, "GOannotation.tsv"))
        items.append(os.path.join(base, "KOannotation.tsv"))
    return items


def _protein_gff_inputs(wildcards):
    """蛋白坐标的 GFF（eggNOG decorated GFF / InterProScan GFF3）。

    只有本次运行真正产出时才作为输入；legacy 复用的物种没有这些文件，
    对应轨道会被跳过。"""
    items = []
    base = os.path.join(RESULTS_DIR, wildcards.species, "annotation")
    candidates = []
    if _FA_CFG["enabled"] and _FA_CFG["eggnog"]:
        candidates.append(os.path.join(base, "eggnog",
                                       f"{wildcards.species}.emapper.decorated.gff"))
    if _FA_CFG["enabled"] and _FA_CFG["interproscan"]:
        candidates.append(os.path.join(base, "interproscan",
                                       f"{wildcards.species}.gff3"))
    for path in candidates:
        if os.path.exists(path):
            items.append(path)
    return items


if _JB["enabled"]:
    rule jbrowse:
        """添加 assembly + GFF 轨道。"""
        input:
            publish=os.path.join(RESULTS_DIR, "{species}", "publish", "publish.done"),
        output:
            done=os.path.join(RESULTS_DIR, "{species}", "jbrowse", "jbrowse.done"),
        params:
            outdir=os.path.join(PATHS["jbrowse_data"], "{species}"),
            genome=os.path.join(PATHS["genome_by_species"], "{species}", "{species}.genome.fa.gz"),
            gff=os.path.join(PATHS["genome_by_species"], "{species}", "{species}.gff.gz"),
            jbrowse=TOOLS["jbrowse"],
            python=PYTHON,
            config_script=os.path.join(BASE_DIR, "workflow", "scripts", "jbrowse",
                                       "update_jbrowse_config.py"),
            script=os.path.join(BASE_DIR, "workflow", "scripts", "jbrowse", "add_jbrowse.sh"),
        threads: 2
        resources:
            mem_mb=resource("jbrowse", "mem_mb") or 8000
        shell:
            """
            set -euo pipefail
            bash {params.script} {wildcards.species} {params.outdir} \
                {params.genome} {params.gff} {params.jbrowse} {params.python} \
                {params.config_script}
            {params.python} {params.config_script} \
                --config {params.outdir}/config.json --species {wildcards.species} --defaults
            mkdir -p "$(dirname {output.done})"
            touch {output.done}
            """

    if _JB["tracks"]:
        rule jbrowse_tracks:
            """追加 GO/KEGG（及可选 TE）注释轨道。"""
            input:
                publish=os.path.join(RESULTS_DIR, "{species}", "publish", "publish.done"),
                jbrowse=os.path.join(RESULTS_DIR, "{species}", "jbrowse", "jbrowse.done"),
                tracks=_track_inputs,
                protein_gffs=_protein_gff_inputs,
            output:
                summary=os.path.join(RESULTS_DIR, "{species}", "jbrowse", "tracks.json"),
                done=os.path.join(RESULTS_DIR, "{species}", "jbrowse", "tracks.done"),
            params:
                species="{species}",
                gff=os.path.join(PATHS["jbrowse_data"], "{species}", "{species}.gff.gz"),
                fai=os.path.join(PATHS["jbrowse_data"], "{species}", "{species}.genome.fa.gz.fai"),
                go_annotation=os.path.join(RESULTS_DIR, "{species}", "annotation", "eggnog", "GOannotation.tsv"),
                ko_annotation=os.path.join(RESULTS_DIR, "{species}", "annotation", "eggnog", "KOannotation.tsv"),
                eggnog_gff=os.path.join(RESULTS_DIR, "{species}", "annotation", "eggnog", "{species}.emapper.decorated.gff"),
                interproscan_gff=os.path.join(RESULTS_DIR, "{species}", "annotation", "interproscan", "{species}.gff3"),
                go_obo=TOOLS["go_obo"],
                kegg_desc=TOOLS["kegg_pathway_desc"],
                out_dir=PATHS["gokegg_track"],
                jbrowse_dir=os.path.join(PATHS["jbrowse_data"], "{species}"),
                bgzip=TOOLS["bgzip"],
                tabix=TOOLS["tabix"],
                python=PYTHON,
                config_script=os.path.join(BASE_DIR, "workflow", "scripts", "jbrowse",
                                           "update_jbrowse_config.py"),
                script=os.path.join(BASE_DIR, "workflow", "scripts", "jbrowse",
                                    "build_jbrowse_tracks.py"),
                # Always rebuild derived track files when this rule runs. It is
                # triggered by changed annotation/GFF inputs, so reusing an old
                # sorted GFF would silently publish stale GO/KEGG tracks.
                # `publish.overwrite` only controls canonical genome/sequence files.
                force="--force",
            threads: 2
            resources:
                mem_mb=resource("jbrowse", "mem_mb") or 8000
            shell:
                """
                set -euo pipefail
                {params.python} {params.script} --species {wildcards.species} \
                    --gff {params.gff} --fai {params.fai} \
                    --go-annotation {params.go_annotation} \
                    --ko-annotation {params.ko_annotation} \
                    --go-obo {params.go_obo} \
                    --kegg-desc {params.kegg_desc} --out-dir {params.out_dir} \
                    --jbrowse-dir {params.jbrowse_dir} --bgzip {params.bgzip} \
                    --tabix {params.tabix} {params.force} \
                    --eggnog-gff {params.eggnog_gff} \
                    --interproscan-gff {params.interproscan_gff} \
                    --summary {output.summary}
                {params.python} {params.config_script} \
                    --config {params.jbrowse_dir}/config.json --species {wildcards.species} --defaults
                touch {output.done}
                """