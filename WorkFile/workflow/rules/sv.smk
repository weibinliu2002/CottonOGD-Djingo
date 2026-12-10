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

    _pairs_cache = None

    def _pairs():
        global _pairs_cache
        if _pairs_cache is not None:
            return _pairs_cache
        with open(os.path.join(BASE, sv["pairs_tsv"])) as fh:
            rows = [p for p in csv.DictReader(fh, delimiter="\t")
                    if p["source_id"] != p["target_id"]]
        rows = filter_pairs(rows)
        if sv["pairs"] != "all":
            want = sv["test_pairs"] if sv["pairs"] == "test" else sv["pairs"]
            want = {tuple(x) for x in want}
            rows = [p for p in rows if (p["source_id"], p["target_id"]) in want]
        _pairs_cache = [p for p in rows
                        if _ploidy(p["source_id"]) == _ploidy(p["target_id"])
                        and _ploidy(p["source_id"]) in {"diploid", "allotetraploid"}]
        return _pairs_cache

    rule run_sv_pair:
        """白名单提染色体（awk 扫 header → chromosome_map.py）→ mm2plus → SyRI。

        只提染色体（二倍体恰好 13 条、四倍体恰好 26 条），seqid 保留原名；
        两边染色体数目必然相等，SyRI 按相似度自动配对。认不全染色体的
        pair 退出码 3 跳过。染色体 FASTA 在本 job 内生成并随 job 结束删除
        （trap）：243 个基因组合计约 500 GB，落盘会撑爆磁盘。
        """
        input:
            ref=lambda w: os.path.join(sv["genome_dir"], f"{w.source}.fa"),
            qry=lambda w: os.path.join(sv["genome_dir"], f"{w.target}.fa"),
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
            ref_ploidy=lambda w: _ploidy(w.source),
            qry_ploidy=lambda w: _ploidy(w.target),
            python=config["tools"]["python"],
            cmap=os.path.join(BASE, "workflow", "scripts", "sv", "chromosome_map.py"),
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
                '{params.opts}' {params.ref_ploidy} {params.qry_ploidy} \
                {params.python} {params.cmap} {params.keep} > {log} 2>&1
            """

    rule sv_jbrowse_paf:
        """把 SV 的 PAF 交换 query/target 列后放进 JBrowse 数据目录。"""
        input:
            syri=os.path.join(ROOT, "{source}_vs_{target}", "syri.out"),
        output:
            paf=os.path.join(config["paths"]["jbrowse_data"], "{source}",
                             "{source}_vs_{target}.paf.gz"),
        params:
            src_paf=os.path.join(ROOT, "{source}_vs_{target}", "alignment.paf.gz"),
            source="{source}",
            target="{target}",
            jbrowse=config["paths"]["jbrowse_data"],
            python=config["tools"]["python"],
            script=os.path.join(BASE, "workflow", "scripts", "sv", "add_sv_jbrowse.py"),
        shell:
            """
            {params.python} {params.script} --mode paf --paf {params.src_paf} \
                --source {params.source} --target {params.target} \
                --jbrowse-dir {params.jbrowse} --out {output.paf}
            """

    _genome_pairs_cache = None

    def _genome_pairs():
        """每个基因组参与的 pair（作为 source 和作为 target 的都算）。"""
        global _genome_pairs_cache
        if _genome_pairs_cache is not None:
            return _genome_pairs_cache
        d = {}
        for p in _pairs():
            d.setdefault(p["source_id"], []).append((p["source_id"], p["target_id"]))
            d.setdefault(p["target_id"], []).append((p["source_id"], p["target_id"]))
        _genome_pairs_cache = d
        return d

    rule sv_jbrowse_config:
        """把 SV 轨道注册进该基因组自己的 config.json。

        每个基因组一个 job：同一基因组的多个 pair 并发改同一个 config.json
        会互相覆盖，所以改成按基因组写。
        """
        input:
            pafs=lambda w: [
                os.path.join(config["paths"]["jbrowse_data"], s, f"{s}_vs_{t}.paf.gz")
                for s, t in _genome_pairs()[w.genome]
            ],
        output:
            done=os.path.join(ROOT, "jbrowse", "{genome}.done"),
        params:
            genome="{genome}",
            jbrowse=config["paths"]["jbrowse_data"],
            pairs=lambda w: [f"{s},{t}" for s, t in _genome_pairs()[w.genome]],
            python=config["tools"]["python"],
            script=os.path.join(BASE, "workflow", "scripts", "sv", "add_sv_jbrowse.py"),
        shell:
            """
            {params.python} {params.script} --mode config --genome {params.genome} \
                --jbrowse-dir {params.jbrowse} --pairs {params.pairs}
            mkdir -p $(dirname {output.done})
            touch {output.done}
            """

    _sv_targets = [
        os.path.join(ROOT, f"{p['source_id']}_vs_{p['target_id']}", "syri.out")
        for p in _pairs()
    ]

    _sv_jbrowse_targets = [
        os.path.join(ROOT, "jbrowse", f"{g}.done")
        for g in sorted(_genome_pairs())
    ]

    rule all_sv:
        input:
            _sv_targets,
            _sv_jbrowse_targets
        default_target: True
