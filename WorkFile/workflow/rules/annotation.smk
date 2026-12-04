"""功能注释：eggNOG/GO/KEGG、iTAK、UniProt、InterProScan。

四个分支由 modules.functional_annotation 独立开关；主开关关闭时整体不进入 DAG。
eggNOG、iTAK、UniProt、InterProScan 都是逐基因组跑（per-genome），已有 legacy
结果的物种直接复用。"""
import os

_FA = config["modules"]["functional_annotation"]
_FA_ENABLED = bool(_FA["enabled"])


# UniProt BLASTP has also been run for part of the collection outside this
# workflow. Those results are flat `<species>_{blast,diamond}_uniprot_annotation.txt`
# files (12-column m8, no header) in one directory. `blast` is preferred because
# a number of the `diamond` files are empty. Species without such a file get
# their own BLASTP run from the workflow. Configure under `reuse.uniprot`.
_UNIPROT_LEGACY_PATTERNS = [
    "{species}_blast_uniprot_annotation.txt",
    "{species}_diamond_uniprot_annotation.txt",
]


# iTAK has been run for most species outside this workflow. Its results live in
# `<species>.pro` directories holding the same three filenames this rule emits,
# so they can be adopted directly. Configure under `reuse.itak`.
_ITAK_DIRS = ["{species}.pro", "{species}"]
_ITAK_FILES = {
    "tf": "tf_classification.txt",
    "shiu": "shiu_classification.txt",
    "combined": "tf_tr_kinase_with_uniprot.txt",
}


def uniprot_hits(wildcards):
    """解析 best_hits.m8：优先本工作流逐基因组产出，没有才回退 legacy。"""
    own = os.path.join(RESULTS_DIR, wildcards.species, "annotation", "uniprot",
                       "best_hits.m8")
    if os.path.exists(own):
        return own
    return legacy_flat_file("uniprot", wildcards.species,
                             _UNIPROT_LEGACY_PATTERNS) or own


def annotation_proteins(wildcards):
    """所有注释工具共用的查询蛋白 FASTA。"""
    if _FA["use_longest_proteins"]:
        return os.path.join(RESULTS_DIR, wildcards.species, "longest", "pro_longest.fasta")
    return os.path.join(RESULTS_DIR, wildcards.species, "sequences", "pro.fa")


# eggNOG-mapper has already been run for most species outside this workflow
# (legacy dir, one directory per species holding `<species>.emapper.annotations`).
# 优先用本工作流逐基因组跑出的结果；没有才回退 legacy 文件（此时 `run_eggnog`
# 会被跳过，`parse_eggnog` 直接读 legacy）。配置在 `reuse.eggnog`；
# `reuse.exclude` 里的物种强制重算。
def eggnog_annotations(wildcards):
    """解析 *.emapper.annotations：优先本次运行产出，否则回退 legacy。"""
    own = os.path.join(RESULTS_DIR, wildcards.species, "annotation", "eggnog",
                       f"{wildcards.species}.emapper.annotations")
    if os.path.exists(own):
        return own
    return legacy_file("eggnog", wildcards.species,
                       f"{wildcards.species}.emapper.annotations") or own


if _FA_ENABLED:
    if _FA["eggnog"]:
        rule run_eggnog:
            """运行 eggNOG-mapper。"""
            input:
                proteins=annotation_proteins,
                validation=os.path.join(RESULTS_DIR, "{species}", "validated", "validation.done"),
            output:
                annotations=os.path.join(RESULTS_DIR, "{species}", "annotation", "eggnog", "{species}.emapper.annotations"),
                hits=os.path.join(RESULTS_DIR, "{species}", "annotation", "eggnog", "{species}.emapper.hits"),
                orthologs=os.path.join(RESULTS_DIR, "{species}", "annotation", "eggnog", "{species}.emapper.seed_orthologs"),
                # 蛋白坐标的 GFF（JBrowse eggNOG 轨道的输入）。
                decorated=os.path.join(RESULTS_DIR, "{species}", "annotation", "eggnog", "{species}.emapper.decorated.gff"),
            params:
                outdir=os.path.join(RESULTS_DIR, "{species}", "annotation", "eggnog"),
                prefix="{species}",
                mapper=TOOLS["eggnog_mapper"],
                data_dir=TOOLS["eggnog_data_dir"],
                temp_dir=os.path.join(RESULTS_DIR, "{species}", "annotation", "eggnog", "tmp"),
                python=PYTHON,
                script=os.path.join(BASE_DIR, "workflow", "scripts", "annotation", "run_eggnog.sh"),
            threads: _FA["eggnog_threads"]
            resources:
                mem_mb=resource("eggnog", "mem_mb") or 32000
            shell:
                """
                set -euo pipefail
                bash {params.script} {input.proteins} {params.outdir} {params.prefix} \
                    {threads} {params.mapper} {params.data_dir} {params.temp_dir} \
                    {params.python}
                """

        rule parse_eggnog:
            """解析 eggNOG 注释。"""
            input:
                # Either the legacy result (run_eggnog skipped) or this run's output.
                annotations=eggnog_annotations,
            output:
                go=os.path.join(RESULTS_DIR, "{species}", "annotation", "eggnog", "GOannotation.tsv"),
                ko=os.path.join(RESULTS_DIR, "{species}", "annotation", "eggnog", "KOannotation.tsv"),
                detail=os.path.join(RESULTS_DIR, "{species}", "annotation", "eggnog", "eggnog.tsv"),
            params:
                python=PYTHON,
                script=os.path.join(BASE_DIR, "workflow", "scripts", "annotation", "parse_eggnog.py"),
                vendor=os.path.join(BASE_DIR, "workflow", "scripts", "vendor", "parse_eggNOG.py"),
                go_obo=TOOLS["go_obo"],
                kegg_desc=TOOLS["kegg_pathway_desc"],
                cache_dir=os.path.join(BASE_DIR, "workflow", "cache", "kegg"),
                orgs=",".join(_FA["eggnog_kegg_orgs"]),
                offline="--offline" if _FA["eggnog_offline"] else "",
            threads: 1
            resources:
                mem_mb=resource("qc", "mem_mb") or 8000
            shell:
                """
                set -euo pipefail
                {params.python} {params.script} \
                    --input {input.annotations} --outdir "$(dirname {output.go})" \
                    --vendor {params.vendor} --go-obo {params.go_obo} \
                    --kegg-desc {params.kegg_desc} --cache-dir {params.cache_dir} \
                    --orgs {params.orgs} {params.offline}
                """

    if _FA["itak"]:
        rule run_itak:
            """iTAK 分类。

            若 legacy 结果齐全则直接复制分类表（只读，不移动/删除），跳过 iTAK 计算。"""
            input:
                proteins=annotation_proteins,
                validation=os.path.join(RESULTS_DIR, "{species}", "validated", "validation.done"),
            output:
                tf=os.path.join(RESULTS_DIR, "{species}", "annotation", "itak", "tf_classification.txt"),
                shiu=os.path.join(RESULTS_DIR, "{species}", "annotation", "itak", "shiu_classification.txt"),
                tf_seq=os.path.join(RESULTS_DIR, "{species}", "annotation", "itak", "tf_sequence.fasta"),
                tr_seq=os.path.join(RESULTS_DIR, "{species}", "annotation", "itak", "tr_sequence.fasta"),
                kinase_seq=os.path.join(RESULTS_DIR, "{species}", "annotation", "itak", "kinase_sequence.fasta"),
            params:
                outdir=os.path.join(RESULTS_DIR, "{species}", "annotation", "itak"),
                prefix="{species}",
                python=TOOLS["itak_python"],
                itak=TOOLS["itak"],
                script=os.path.join(BASE_DIR, "workflow", "scripts", "annotation", "run_itak.sh"),
                # 复用 legacy iTAK 结果时只链接两张分类表。
                legacy_tf=lambda w: legacy_file("itak", w.species, _ITAK_FILES["tf"], _ITAK_DIRS),
                legacy_shiu=lambda w: legacy_file("itak", w.species, _ITAK_FILES["shiu"], _ITAK_DIRS),
            threads: _FA["itak_threads"]
            resources:
                mem_mb=resource("itak", "mem_mb") or 8000
            shell:
                """
                set -euo pipefail
                mkdir -p {params.outdir}
                skip=0
                if [ -n "{params.legacy_tf}" ] && [ -n "{params.legacy_shiu}" ]; then
                    echo "[INFO] 复用 legacy iTAK 结果: {params.prefix}"
                    # 已有的本次运行结果不覆盖，缺失的分类表直接软链 legacy 文件（不复制）。
                    [ -e {output.tf} ] || ln -sfn "{params.legacy_tf}" {output.tf}
                    [ -e {output.shiu} ] || ln -sfn "{params.legacy_shiu}" {output.shiu}
                    skip=1
                fi
                bash {params.script} {input.proteins} {params.outdir} {params.prefix} \
                    {threads} {params.python} {params.itak} "$skip"
                """

        rule parse_itak:
            """整理 iTAK 分类表。"""
            input:
                tf=os.path.join(RESULTS_DIR, "{species}", "annotation", "itak", "tf_classification.txt"),
                shiu=os.path.join(RESULTS_DIR, "{species}", "annotation", "itak", "shiu_classification.txt"),
            output:
                tsv=os.path.join(RESULTS_DIR, "{species}", "annotation", "itak", "itak.tsv"),
            params:
                python=PYTHON,
                script=os.path.join(BASE_DIR, "workflow", "scripts", "annotation", "parse_itak.py"),
            threads: 1
            resources:
                mem_mb=resource("qc", "mem_mb") or 8000
            shell:
                """
                set -euo pipefail
                {params.python} {params.script} --tf {input.tf} --shiu {input.shiu} \
                    --out {output.tsv}
                """

    if _FA["uniprot"]:
        rule run_uniprot:
            """UniProt BLASTP（逐基因组）。"""
            input:
                proteins=annotation_proteins,
                validation=os.path.join(RESULTS_DIR, "{species}", "validated", "validation.done"),
            output:
                m8=os.path.join(RESULTS_DIR, "{species}", "annotation", "uniprot", "best_hits.m8"),
            params:
                outdir=os.path.join(RESULTS_DIR, "{species}", "annotation", "uniprot"),
                tmp=os.path.join(RESULTS_DIR, "{species}", "annotation", "uniprot", "tmp"),
                db=TOOLS["uniprot_db"],
                blastp=TOOLS["blastp"],
                evalue=_FA["uniprot_evalue"],
                script=os.path.join(BASE_DIR, "workflow", "scripts", "annotation", "run_uniprot.sh"),
            threads: _FA["uniprot_threads"]
            resources:
                mem_mb=resource("uniprot", "mem_mb") or 16000
            shell:
                """
                set -euo pipefail
                bash {params.script} {input.proteins} {params.db} {output.m8} \
                    {params.tmp} {threads} {params.evalue} {params.blastp}
                """

        rule parse_uniprot:
            """解析 BLASTP 命中。"""
            input:
                # Either the legacy hit table (run_uniprot skipped) or this run's output.
                m8=uniprot_hits,
            output:
                tsv=os.path.join(RESULTS_DIR, "{species}", "annotation", "uniprot", "Final_Annotation.tsv"),
            params:
                python=PYTHON,
                script=os.path.join(BASE_DIR, "workflow", "scripts", "annotation", "parse_uniprot.py"),
                fasta=TOOLS["uniprot_fasta"],
            threads: 1
            resources:
                mem_mb=resource("qc", "mem_mb") or 16000
            shell:
                """
                set -euo pipefail
                {params.python} {params.script} --m8 {input.m8} \
                    --uniprot-fasta {params.fasta} --out {output.tsv}
                """

    if _FA["interproscan"]:
        rule run_interproscan:
            """InterProScan（逐基因组）。"""
            input:
                proteins=annotation_proteins,
                validation=os.path.join(RESULTS_DIR, "{species}", "validated", "validation.done"),
            output:
                tsv=os.path.join(RESULTS_DIR, "{species}", "annotation", "interproscan", "{species}.tsv"),
                # 蛋白坐标的 GFF3（JBrowse InterProScan 轨道的输入）。
                gff=os.path.join(RESULTS_DIR, "{species}", "annotation", "interproscan", "{species}.gff3"),
            params:
                outdir=os.path.join(RESULTS_DIR, "{species}", "annotation", "interproscan"),
                prefix="{species}",
                interproscan=TOOLS["interproscan"],
                datadir=TOOLS["interproscan_datadir"],
                script=os.path.join(BASE_DIR, "workflow", "scripts", "annotation", "run_interproscan.sh"),
            threads: _FA["interproscan_threads"]
            resources:
                mem_mb=resource("interpro", "mem_mb") or 16000
            shell:
                """
                set -euo pipefail
                bash {params.script} {input.proteins} {params.outdir} {params.prefix} \
                    {threads} {params.datadir}
                # 清理 nextflow 临时目录（脚本成功后产物已在 outdir 顶层）。
                rm -rf {params.outdir}/work {params.outdir}/.nextflow \\
                       {params.outdir}/.nextflow.log
                """

        rule parse_interproscan:
            """整理 InterProScan 结果。"""
            input:
                tsv=os.path.join(RESULTS_DIR, "{species}", "annotation", "interproscan", "{species}.tsv"),
            output:
                tsv=os.path.join(RESULTS_DIR, "{species}", "annotation", "interproscan", "interproscan.tsv"),
            params:
                python=PYTHON,
                script=os.path.join(BASE_DIR, "workflow", "scripts", "annotation", "parse_interproscan.py"),
            threads: 1
            resources:
                mem_mb=resource("qc", "mem_mb") or 8000
            shell:
                """
                set -euo pipefail
                {params.python} {params.script} --input {input.tsv} --out {output.tsv}
                """


# 三类注释（eggnog / uniprot / interproscan）的结果按来源软链到
# results/annotation/<source>/<species>/，便于集中浏览；itak 不在其中。
def _annotation_link_inputs(wildcards):
    """各物种已解析的注释结果文件（作为链接收集的依赖）。"""
    items = []
    for sample in SAMPLES:
        sid = sample["id"]
        base = os.path.join(RESULTS_DIR, sid, "annotation")
        if _FA["eggnog"]:
            for name in ("GOannotation.tsv", "KOannotation.tsv", "eggnog.tsv"):
                items.append(os.path.join(base, "eggnog", name))
        if _FA["uniprot"]:
            items.append(os.path.join(base, "uniprot", "Final_Annotation.tsv"))
        if _FA["interproscan"]:
            items.append(os.path.join(base, "interproscan", "interproscan.tsv"))
    return items


rule collect_annotation_links:
    """把逐基因组注释结果软链到 results/annotation/（按三类分目录）。"""
    input:
        files=_annotation_link_inputs,
    output:
        done=os.path.join(RESULTS_ROOT, "annotation", "links.done"),
    params:
        python=PYTHON,
        script=os.path.join(BASE_DIR, "workflow", "scripts", "annotation",
                            "collect_annotation_links.py"),
        results_dir=RESULTS_DIR,
        out_dir=os.path.join(RESULTS_ROOT, "annotation"),
    threads: 1
    resources:
        mem_mb=resource("qc", "mem_mb") or 8000
    shell:
        """
        set -euo pipefail
        mkdir -p {params.out_dir}
        {params.python} {params.script} --results-dir {params.results_dir} \
            --out-dir {params.out_dir}
        touch {output.done}
        """