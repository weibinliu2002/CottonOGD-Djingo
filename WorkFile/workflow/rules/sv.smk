"""成对基因组结构变异：mm2plus + SyRI。

配对沿用 id_map 的 pairs TSV、方向独立；只比较同倍性
（diploid×diploid、allotetraploid×allotetraploid），四倍体×二倍体跳过。
"""
import csv
import os
import yaml

sv = config["sv"]

if sv["enabled"]:
    BASE = config["base_dir"]
    ROOT = sv["results_dir"]
    INPUT = os.path.join(ROOT, "input")
    SCRIPT = os.path.join(BASE, "workflow", "scripts", "sv", "run_sv.sh")

    def _ploidy(gid):
        path = os.path.join(sv["species_dir"], gid, "metadata.yaml")
        if not os.path.exists(path):
            return "unknown"
        with open(path) as fh:
            return (yaml.safe_load(fh) or {}).get("ploidy", "unknown")

    def _pairs():
        with open(os.path.join(BASE, sv["pairs_tsv"])) as fh:
            rows = [p for p in csv.DictReader(fh, delimiter="\t")
                    if p["source_id"] != p["target_id"]]
        if sv["pairs"] != "all":
            want = sv["test_pairs"] if sv["pairs"] == "test" else sv["pairs"]
            want = {tuple(x) for x in want}
            rows = [p for p in rows if (p["source_id"], p["target_id"]) in want]
        return [p for p in rows
                if _ploidy(p["source_id"]) == _ploidy(p["target_id"])
                and _ploidy(p["source_id"]) in {"diploid", "allotetraploid"}]

    rule prepare_sv_genome:
        """seqkit 过滤 scaffold/contig 并自然排序（等价旧 pre_fasta.R）。"""
        input:
            lambda w: os.path.join(sv["genome_dir"], f"{w.genome}.fa")
        output:
            os.path.join(INPUT, "{genome}.chrom.fa")
        params:
            seqkit=sv["seqkit_bin"],
            exclude=sv["exclude_pattern"],
        shell:
            """
            mkdir -p $(dirname {output})
            {params.seqkit} grep -v -n -r -i -p '{params.exclude}' {input} | \
                {params.seqkit} sort -n -N - | \
                sed -E 's/^>([^[:space:]]+).*/>\\1/' > {output}
            """

    rule run_sv_pair:
        """mm2plus 生成 PAF，SyRI 识别结构变异。"""
        input:
            ref=os.path.join(INPUT, "{source}.chrom.fa"),
            qry=os.path.join(INPUT, "{target}.chrom.fa"),
        output:
            out=os.path.join(ROOT, "{source}_vs_{target}", "syri.out"),
            summary=os.path.join(ROOT, "{source}_vs_{target}", "syri.summary"),
            vcf=os.path.join(ROOT, "{source}_vs_{target}", "syri.vcf"),
        params:
            outdir=os.path.join(ROOT, "{source}_vs_{target}"),
            script=SCRIPT,
            mm2plus=sv["mm2plus_bin"],
            syri=sv["syri_bin"],
            nc=sv["syri_nc"],
            opts=sv["mm2plus_opts"],
            keep="--keep-paf" if sv["keep_paf"] else "",
        log:
            os.path.join(ROOT, "logs", "{source}_vs_{target}.log"),
        threads: sv["mm2plus_threads"]
        resources:
            mem_mb=sv["mem_mb"],
        shell:
            """
            mkdir -p $(dirname {log}) $(dirname {output.out})
            bash {params.script} {input.ref} {input.qry} {params.outdir} \
                {params.mm2plus} {params.syri} {threads} {params.nc} \
                '{params.opts}' {params.keep} > {log} 2>&1
            """

    _sv_targets = [
        os.path.join(ROOT, f"{p['source_id']}_vs_{p['target_id']}", "syri.out")
        for p in _pairs()
    ]

    rule all_sv:
        input:
            _sv_targets
        default_target: True
