"""id_map：整基因组 nf-LO Chain 生成。

直接对完整 genome FASTA 生成 chain，不再拆分 At/Dt 亚组。
prepare_genome_pairs: 输入 pairs TSV；输出 registry.tsv + liftover_tasks.tsv。
generate_chain: 输入 source/target 完整 FASTA；输出 liftover.chain + netfile.net。
validate_chain: 输入 chain/net + 两个完整 FASTA；输出 validation.tsv。
build_chain_index: 输入所有 validation；输出 chain_index.tsv。


The module reads the existing liftover pairs TSV and produces:
  - a genome registry (ploidy / genome_type / source / fasta path)
  - whole-genome nf-LO Chain files with validation
  - a unified chain index TSV

Explicitly out of scope (handled by the future web service, not here):
UCSC liftOver, CrossMap, GFF3/BED/VCF coordinate conversion.
"""
import os
import re
import yaml

idmap_cfg = config["id_map"]
ID_MAP_ENABLED = idmap_cfg["enabled"]

if ID_MAP_ENABLED:
    SAME_SPECIES_ALIGNER = idmap_cfg["same_species_aligner"]
    DIFFERENT_SPECIES_ALIGNER = idmap_cfg["different_species_aligner"]
    SAME_SPECIES_DISTANCE = idmap_cfg["same_species_distance"]
    DIFFERENT_SPECIES_DISTANCE = idmap_cfg["different_species_distance"]
    if SAME_SPECIES_ALIGNER not in {"gsalign", "mm2plus"}:
        raise ValueError("id_map.same_species_aligner must be gsalign or mm2plus")
    if DIFFERENT_SPECIES_ALIGNER not in {"gsalign", "mm2plus"}:
        raise ValueError("id_map.different_species_aligner must be gsalign or mm2plus")
    if SAME_SPECIES_DISTANCE not in {"near", "medium"}:
        raise ValueError("id_map.same_species_distance must be near or medium")
    if DIFFERENT_SPECIES_DISTANCE not in {"near", "medium"}:
        raise ValueError("id_map.different_species_distance must be near or medium")

    BASE = config["base_dir"]
    RESULTS = os.path.join(BASE, config["results_dir"])
    IDMAP_ROOT = idmap_cfg["results_dir"]

    # Inputs (static files, NOT DAG outputs)
    PAIRS_TSV = os.path.join(BASE, "metadata", "cotton_core_liftover_pairs.tsv")
    GENOME_DIR = os.path.join(config["paths"]["genome_by_type"], "genome")
    SPECIES_DIR = idmap_cfg["species_dir"]
    NCBI_BIN = idmap_cfg["datasets_bin"]
    NFLO_DIR = idmap_cfg["nflo_dir"]
    NEXTFLOW_BIN = idmap_cfg["nextflow_bin"]

    # Output roots
    CHAIN_DIR = os.path.join(IDMAP_ROOT, "chain")
    LOG_DIR = os.path.join(IDMAP_ROOT, "logs")

    REGISTRY_TSV = os.path.join(IDMAP_ROOT, "metadata", "genome_registry.tsv")
    TASKS_TSV = os.path.join(IDMAP_ROOT, "metadata", "liftover_tasks.tsv")
    CHAIN_INDEX = os.path.join(IDMAP_ROOT, "chain_index.tsv")

    ID_MAP_SCRIPTS = os.path.join(BASE, "workflow", "scripts", "id_map")
    PYTHON = config["tools"]["python"]

    # ------------------------------------------------------------------ helpers
    def _read_pairs_tsv():
        """读取 liftover pairs（静态输入，非 DAG 产物）-> 字典列表。"""
        import csv
        tasks = []
        with open(PAIRS_TSV, "r", encoding="utf-8") as fh:
            for row in csv.DictReader(fh, delimiter="\t"):
                tasks.append(row)
        return tasks

    def _read_metadata(genome_id):
        """从 metadata.yaml 读取 ploidy/genome_type（静态输入）。"""
        meta_path = os.path.join(SPECIES_DIR, genome_id, "metadata.yaml")
        if os.path.exists(meta_path):
            with open(meta_path, "r", encoding="utf-8") as fh:
                data = yaml.safe_load(fh) or {}
            return {
                "ploidy": data.get("ploidy", "unknown"),
                "genome_type": data.get("genome_type", ""),
                "species": data.get("cotton_species", ""),
            }
        return {"ploidy": "unknown", "genome_type": "", "species": ""}

    def _species_key(genome_id):
        """返回可比较的物种名，优先取显式 metadata。"""
        species = _read_metadata(genome_id)["species"].strip().casefold()
        if species:
            return " ".join(species.split())
        match = re.match(r"^([A-Za-z]+\.[A-Za-z]+)", genome_id)
        return match.group(1).casefold() if match else ""

    def _pair_settings(source_id, target_id):
        """按物种同源性返回对应的 aligner/distance 配置。"""
        same_species = bool(
            _species_key(source_id)
            and _species_key(source_id) == _species_key(target_id)
        )
        if same_species:
            return {
                "aligner": SAME_SPECIES_ALIGNER,
                "distance": SAME_SPECIES_DISTANCE,
            }
        return {
            "aligner": DIFFERENT_SPECIES_ALIGNER,
            "distance": DIFFERENT_SPECIES_DISTANCE,
        }

    def _whole_genome_fasta(genome_id, genome_dir=GENOME_DIR):
        """返回基因组完整 FASTA 路径（不做亚组拆分）。"""
        fasta = os.path.join(genome_dir, f"{genome_id}.fa")
        if os.path.exists(fasta):
            return fasta
        compressed = os.path.join(genome_dir, f"{genome_id}.genome.fa.gz")
        return compressed if os.path.exists(compressed) else fasta

    def _read_registry_accession(genome_id):
        """从已构建的 registry 中查取某基因组的 NCBI accession。"""
        if os.path.exists(REGISTRY_TSV):
            import csv
            with open(REGISTRY_TSV, "r", encoding="utf-8") as fh:
                for row in csv.DictReader(fh, delimiter="\t"):
                    if row["genome_id"] == genome_id:
                        return (row.get("ncbi_assembly_accession", "") or "").strip()
        return ""

    def _all_genome_ids():
        """返回 pairs TSV 中出现的所有基因组 id（去重排序）。"""
        gids = set()
        for p in _read_pairs_tsv():
            gids.add(p["source_id"])
            gids.add(p["target_id"])
        return sorted(gids)

    def _pairs_for_chain():
        """按 config 决定要跑 chain 生成的 pairs 列表。

        自配对（source == target）被排除：liftOver chain 只在不同基因组间有意义。
        基因组内共线性由 synteny 模块产出。
        """
        selected = idmap_cfg["pairs"]  # 'test' | 'all' | explicit list
        all_pairs = [p for p in _read_pairs_tsv()
                     if p["source_id"] != p["target_id"]]
        if selected == "all":
            return all_pairs
        if selected == "test":
            test_pairs = idmap_cfg["test_pairs"]
            result = []
            for (s, t) in test_pairs:
                for p in all_pairs:
                    if p["source_id"] == s and p["target_id"] == t:
                        result.append(p)
            return result
        # explicit list of (source,target) tuples
        result = []
        for (s, t) in selected:
            for p in all_pairs:
                if p["source_id"] == s and p["target_id"] == t:
                    result.append(p)
        return result

    def _nflo_source_fasta(wc):
        return _whole_genome_fasta(wc.source_id)

    def _nflo_target_fasta(wc):
        return _whole_genome_fasta(wc.target_id)

    # Chain-generation targets (computed before the rules: rule inputs are
    # evaluated at registration time). Whole-genome only: one "Whole" subdir
    # per pair, no At/Dt split. Whether chains are built follows id_map.pairs
    # ('test' | 'all' | explicit list).
    _chain_pairs = _pairs_for_chain()
    _chain_targets = []
    for _p in _chain_pairs:
        _chain_targets.append(os.path.join(
            CHAIN_DIR, f"{_p['source_id']}_to_{_p['target_id']}", "Whole",
            "validation.tsv"))

    # -------------------------------------------------------------------- rules

    rule prepare_genome_pairs:
        """Build genome registry + liftover task list from pairs TSV."""
        input:
            PAIRS_TSV,
        output:
            registry=REGISTRY_TSV,
            tasks=TASKS_TSV,
        params:
            species_dir=SPECIES_DIR,
            genome_dir=GENOME_DIR,
            script=os.path.join(ID_MAP_SCRIPTS, "build_registry.py"),
        shell:
            "{params.script} --pairs-tsv {input} --species-dir {params.species_dir} "
            "--genome-dir {params.genome_dir} --registry-out {output.registry} "
            "--tasks-out {output.tasks}"

    rule generate_chain:
        """Run nf-LO on one whole-genome source->target pair (no subgenome split)."""
        input:
            src_fa=lambda wc: _whole_genome_fasta(wc.source_id),
            tgt_fa=lambda wc: _whole_genome_fasta(wc.target_id),
        output:
            chain=os.path.join(CHAIN_DIR, "{source_id}_to_{target_id}", "Whole", "liftover.chain"),
            net=os.path.join(CHAIN_DIR, "{source_id}_to_{target_id}", "Whole", "netfile.net"),
        params:
            script=os.path.join(ID_MAP_SCRIPTS, "run_nflo.sh"),
            workdir=os.path.join(CHAIN_DIR, "{source_id}_to_{target_id}", "Whole", "work"),
            log=os.path.join(LOG_DIR, "{source_id}_to_{target_id}.log"),
            nflo_dir=NFLO_DIR,
            max_cpus=idmap_cfg["nflo_max_cpus"],
            max_mem=idmap_cfg["nflo_max_memory"],
            max_forks=idmap_cfg["nflo_max_forks"],
            nextflow_bin=NEXTFLOW_BIN,
            nflo_cwd=BASE,
            aligner=lambda wc: _pair_settings(wc.source_id, wc.target_id)["aligner"],
            distance=lambda wc: _pair_settings(wc.source_id, wc.target_id)["distance"],
        threads: idmap_cfg["nflo_threads"]
        resources:
            mem_mb=idmap_cfg["nflo_mem_mb"],
        wildcard_constraints:
            source_id=r"[A-Za-z0-9_.-]+",
            target_id=r"[A-Za-z0-9_.-]+",
        shell:
            """mkdir -p $(dirname {params.log});
            NFLO_DIR={params.nflo_dir} NFLO_MAX_CPUS={params.max_cpus} \
            NFLO_MAX_MEM={params.max_mem} NFLO_MAX_FORKS={params.max_forks} \
            NFLO_ALIGNER={params.aligner} NFLO_DISTANCE={params.distance} \
            NEXTFLOW_BIN={params.nextflow_bin} \
            NFLO_CWD={params.nflo_cwd} \
            bash {params.script} {params.nflo_dir} {input.src_fa} {input.tgt_fa} \
                {params.workdir} {output.chain} {output.net} {params.log}"""

    rule validate_chain:
        """Validate the generated whole-genome Chain file."""
        input:
            chain=os.path.join(CHAIN_DIR, "{source_id}_to_{target_id}", "Whole", "liftover.chain"),
            net=os.path.join(CHAIN_DIR, "{source_id}_to_{target_id}", "Whole", "netfile.net"),
            src_fa=lambda wc: _whole_genome_fasta(wc.source_id),
            tgt_fa=lambda wc: _whole_genome_fasta(wc.target_id),
        output:
            val=os.path.join(CHAIN_DIR, "{source_id}_to_{target_id}", "Whole", "validation.tsv"),
        params:
            script=os.path.join(ID_MAP_SCRIPTS, "validate_chain.py"),
            python=PYTHON,
            seqkit=idmap_cfg["seqkit_bin"],
            # per-genome seqid cache: each FASTA is scanned at most once even
            # though it appears in many pairs
            seqid_cache_dir=os.path.join(IDMAP_ROOT, "metadata", "seqids"),
        wildcard_constraints:
            source_id=r"[A-Za-z0-9_.-]+",
            target_id=r"[A-Za-z0-9_.-]+",
        shell:
            """{params.python} {params.script} --chain {input.chain} --net {input.net} \
                --source-fasta {input.src_fa} --target-fasta {input.tgt_fa} \
                --source-id {wildcards.source_id} --target-id {wildcards.target_id} \
                --subgenome Whole --seqkit {params.seqkit} \
                --seqid-cache-dir {params.seqid_cache_dir} \
                --out {output.val}"""

    rule build_chain_index:
        """Aggregate all validated whole-genome chains into the unified index TSV."""
        input:
            registry=REGISTRY_TSV,
            pairs=TASKS_TSV,
            # ordering only: the script scans CHAIN_DIR, so every configured
            # chain validation must be finished before indexing.
            chains=_chain_targets,
        output:
            index=CHAIN_INDEX,
        params:
            script=os.path.join(ID_MAP_SCRIPTS, "build_chain_index.py"),
            chain_root=CHAIN_DIR,
            nflo_version=idmap_cfg["nflo_version"],
            same_species_aligner=SAME_SPECIES_ALIGNER,
            different_species_aligner=DIFFERENT_SPECIES_ALIGNER,
        shell:
            """{params.script} --registry {input.registry} --pairs-tsv {input.pairs} \
                --chain-root {params.chain_root} \
                --out {output.index} --nflo-version {params.nflo_version} \
                --same-species-aligner {params.same_species_aligner} \
                --different-species-aligner {params.different_species_aligner}"""

    # ------------------------------------------------------------------ targets
    # _all_id_map_targets = chain index + all chain validations, i.e. everything
    # `all_id_map` needs. Defined before rule all_id_map because include executes
    # top-down.
    _all_id_map_targets = [CHAIN_INDEX]

    # Chain targets were computed above (before the rules); add them here too.
    _all_id_map_targets.extend(_chain_targets)

    rule all_id_map:
        """Final id_map target: chain index + all whole-genome chains.

        Runs the whole module end to end. Whether chains are built follows
        id_map.pairs ('test' | 'all' | explicit list).
        """
        input:
            _all_id_map_targets
        default_target: True
