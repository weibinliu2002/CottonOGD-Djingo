"""功能注释：eggNOG/GO/KEGG、iTAK、UniProt、InterProScan。

四个分支由 modules.functional_annotation 独立开关；主开关关闭时整体不进入 DAG。
真实数据默认只开 eggNOG 与 iTAK，UniProt/InterProScan 在流程外基于去重蛋白集运行。
"""
import os

_FA = config["modules"]["functional_annotation"]
_FA_ENABLED = bool(_FA["enabled"])


# UniProt BLASTP has also been run for part of the collection outside this
# workflow. Those results are flat `<species>_{blast,diamond}_uniprot_annotation.txt`
# files (12-column m8, no header) in one directory. `blast` is preferred because
# a number of the `diamond` files are empty. Configure under `reuse.uniprot`.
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


def itak_result(wildcards, key):
    """Resolved iTAK output for `key`: legacy file when reusable, else own output."""
    legacy = legacy_file("itak", wildcards.species, _ITAK_FILES[key], _ITAK_DIRS)
    if legacy:
        return legacy
    return os.path.join(RESULTS_DIR, wildcards.species, "annotation", "itak",
                        _ITAK_FILES[key])


def uniprot_hits(wildcards):
    """Resolved best_hits.m8: legacy file when reusable, else this run's output."""
    legacy = legacy_flat_file("uniprot", wildcards.species, _UNIPROT_LEGACY_PATTERNS)
    if legacy:
        return legacy
    return os.path.join(RESULTS_DIR, wildcards.species, "annotation", "uniprot",
                        "best_hits.m8")


def annotation_proteins(wildcards):
    """Protein FASTA used as query for all annotation tools."""
    if _FA["use_longest_proteins"]:
        return os.path.join(RESULTS_DIR, wildcards.species, "longest", "pro_longest.fasta")
    return os.path.join(RESULTS_DIR, wildcards.species, "sequences", "pro.fa")


# eggNOG-mapper has already been run for most species outside this workflow
# (legacy dir, one directory per species holding `<species>.emapper.annotations`).
# Those runs are adopted instead of recomputed: `run_eggnog` is then skipped and
# `parse_eggnog` reads the legacy file directly. Configure under `reuse.eggnog`
# in config.yaml; `reuse.exclude` forces a recompute for listed species.
def eggnog_annotations(wildcards):
    """Resolved *.emapper.annotations: legacy result when reusable, else own output."""
    legacy = legacy_file("eggnog", wildcards.species,
                         f"{wildcards.species}.emapper.annotations")
    if legacy:
        return legacy
    return os.path.join(RESULTS_DIR, wildcards.species, "annotation", "eggnog",
                        f"{wildcards.species}.emapper.annotations")


if _FA_ENABLED:
    if _FA["eggnog"]:
        rule run_eggnog:
            """运行 eggNOG-mapper。

            输入: 蛋白 FASTA + validated 标记。
            输出: eggnog/{species}.emapper.{annotations,hits,seed_orthologs}。
            """
            input:
                proteins=annotation_proteins,
                validation=os.path.join(RESULTS_DIR, "{species}", "validated", "validation.done"),
            output:
                annotations=os.path.join(RESULTS_DIR, "{species}", "annotation", "eggnog", "{species}.emapper.annotations"),
                hits=os.path.join(RESULTS_DIR, "{species}", "annotation", "eggnog", "{species}.emapper.hits"),
                orthologs=os.path.join(RESULTS_DIR, "{species}", "annotation", "eggnog", "{species}.emapper.seed_orthologs"),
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
            """解析 eggNOG 注释。

            输入: .emapper.annotations（legacy 或本次产物）。
            输出: GOannotation.tsv、KOannotation.tsv、eggnog.tsv。
            """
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
        # `run_itak` emits three files, but only tf/shiu feed `parse_itak`; the
        # combined table is kept for reference. Snakemake still has to produce
        # it, so reuse must cover all three or the rule is not skipped at all.
        def itak_reusable(wildcards):
            """True when all three legacy iTAK outputs exist for this species."""
            return all(
                legacy_file("itak", wildcards.species, _ITAK_FILES[k], _ITAK_DIRS)
                for k in ("tf", "shiu", "combined")
            )

        rule run_itak:
            """iTAK 分类。

            输入: 蛋白 FASTA（annotation_proteins）、validate 完成标记。
            输出: itak/ 下的 TF/kinase 分类表与 tf/tr/kinase 三个序列 FASTA。
            若 legacy 结果齐全则直接复制分类表（只读，不移动/删除），跳过 iTAK 计算。
            """
            input:
                proteins=annotation_proteins,
                validation=os.path.join(RESULTS_DIR, "{species}", "validated", "validation.done"),
            output:
                tf=os.path.join(RESULTS_DIR, "{species}", "annotation", "itak", "tf_classification.txt"),
                shiu=os.path.join(RESULTS_DIR, "{species}", "annotation", "itak", "shiu_classification.txt"),
                combined=os.path.join(RESULTS_DIR, "{species}", "annotation", "itak", "tf_tr_kinase_with_uniprot.txt"),
                tf_seq=os.path.join(RESULTS_DIR, "{species}", "annotation", "itak", "tf_sequence.fasta"),
                tr_seq=os.path.join(RESULTS_DIR, "{species}", "annotation", "itak", "tr_sequence.fasta"),
                kinase_seq=os.path.join(RESULTS_DIR, "{species}", "annotation", "itak", "kinase_sequence.fasta"),
            params:
                outdir=os.path.join(RESULTS_DIR, "{species}", "annotation", "itak"),
                prefix="{species}",
                python=TOOLS["itak_python"],
                itak=TOOLS["itak"],
                script=os.path.join(BASE_DIR, "workflow", "scripts", "annotation", "run_itak.sh"),
                # 复用 legacy iTAK 结果时只复制三张分类表。
                legacy_tf=lambda w: legacy_file("itak", w.species, _ITAK_FILES["tf"], _ITAK_DIRS),
                legacy_shiu=lambda w: legacy_file("itak", w.species, _ITAK_FILES["shiu"], _ITAK_DIRS),
                legacy_combined=lambda w: legacy_file("itak", w.species, _ITAK_FILES["combined"], _ITAK_DIRS),
            threads: _FA["itak_threads"]
            resources:
                mem_mb=resource("itak", "mem_mb") or 8000
            shell:
                """
                set -euo pipefail
                mkdir -p {params.outdir}
                skip=0
                if [ -n "{params.legacy_tf}" ] && [ -n "{params.legacy_shiu}" ] && [ -n "{params.legacy_combined}" ]; then
                    echo "[INFO] 复用 legacy iTAK 结果: {params.prefix}"
                    cp -f "{params.legacy_tf}" {output.tf}
                    cp -f "{params.legacy_shiu}" {output.shiu}
                    cp -f "{params.legacy_combined}" {output.combined}
                    skip=1
                fi
                bash {params.script} {input.proteins} {params.outdir} {params.prefix} \
                    {threads} {params.python} {params.itak} "$skip"
                """

        rule parse_itak:
            """整理 iTAK 分类表。

            输入: itak/tf_classification.txt、shiu_classification.txt。
            输出: itak/itak.tsv。
            """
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
            """UniProt BLASTP（默认关闭）。

            输入: 蛋白 FASTA + validated 标记。
            输出: uniprot/best_hits.m8。
            """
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
            """解析 BLASTP 命中。

            输入: best_hits.m8（legacy 或本次产物）。
            输出: uniprot/Final_Annotation.tsv。
            """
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
            """InterProScan（默认关闭）。

            输入: 蛋白 FASTA + validated 标记。
            输出: interproscan/{species}.tsv。
            """
            input:
                proteins=annotation_proteins,
                validation=os.path.join(RESULTS_DIR, "{species}", "validated", "validation.done"),
            output:
                tsv=os.path.join(RESULTS_DIR, "{species}", "annotation", "interproscan", "{species}.tsv"),
            params:
                outdir=os.path.join(RESULTS_DIR, "{species}", "annotation", "interproscan"),
                prefix="{species}",
                interproscan=TOOLS["interproscan"],
                script=os.path.join(BASE_DIR, "workflow", "scripts", "annotation", "run_interproscan.sh"),
            threads: _FA["interproscan_threads"]
            resources:
                mem_mb=resource("interpro", "mem_mb") or 16000
            shell:
                """
                set -euo pipefail
                bash {params.script} {input.proteins} {params.outdir} {params.prefix} \
                    {threads} {params.interproscan}
                """

        rule parse_interproscan:
            """整理 InterProScan 结果。

            输入: interproscan/{species}.tsv。
            输出: interproscan/interproscan.tsv。
            """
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