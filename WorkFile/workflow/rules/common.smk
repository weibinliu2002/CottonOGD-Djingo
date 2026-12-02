"""workflow 的共享辅助函数。

由根 Snakefile 在任何规则文件前 include；仅包含只读的
路径/样本解析工具，真正的工作都在 workflow/scripts 里。
"""
import os
import re
import yaml

BASE_DIR = os.path.abspath(config["base_dir"])
# 结果根目录（即 results/）。跨基因组产物（summary 报表、OrthoFinder 聚合目录等）
# 仍放在此根目录；各基因组产物统一放在 RESULTS_DIR（results/genome/）下。
RESULTS_ROOT = os.path.join(BASE_DIR, config["results_dir"])
# 单个基因组的结果目录：所有按物种拆分的产物（qc/longest/sequences/annotation/
# publish/jbrowse/blast/upload 等）都落在这个子目录下，按功能与基因组两级归类。
RESULTS_DIR = os.path.join(RESULTS_ROOT, "genome")


def genome_dir(species):
    """返回单个基因组结果目录（RESULTS_DIR/{species}）。"""
    return os.path.join(RESULTS_DIR, species)
TOOLS = config["tools"]
PATHS = config["paths"]
PYTHON = TOOLS["python"]
try:
    CONFIG_FILE = os.path.abspath(workflow.configfiles[0])
except (AttributeError, IndexError, TypeError):
    CONFIG_FILE = os.path.join(BASE_DIR, "config.yaml")
SAMPLES_FILE = os.path.join(BASE_DIR, config["samples_file"])


def _abspath(path):
    """把用户路径相对 base_dir 解析为绝对路径（无需文件存在）。"""
    if not path:
        return path
    path = os.path.expanduser(str(path))
    return path if os.path.isabs(path) else os.path.join(BASE_DIR, path)


def _read_yaml(path):
    """读取 YAML 文件，为空则返回空 dict。"""
    with open(path, "r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def _infer_species_id(genome, metadata, explicit=None):
    """推断物种 id：优先 explicit，其次 metadata.species_name，再从文件名推断。"""
    if explicit:
        return str(explicit)
    if metadata and os.path.exists(metadata):
        data = _read_yaml(metadata)
        if data.get("species_name"):
            return str(data["species_name"])
    name = os.path.basename(str(genome))
    for suffix in (".fasta.gz", ".fa.gz", ".fna.gz", ".fasta", ".fa", ".fna"):
        if name.lower().endswith(suffix):
            return name[: -len(suffix)]
    return name


def _normalise_sample(raw):
    """标准化单条 samples 条目：校验 id、补充 enabled/qc_completed、把相对路径变绝对路径。"""
    sid = str(raw.get("id", "")).strip()
    if not sid:
        raise ValueError("samples.yaml entry is missing a non-empty 'id'")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", sid):
        raise ValueError(f"invalid species id {sid!r}: only [A-Za-z0-9_.-] is allowed")
    if len(sid) > 255:
        raise ValueError(f"species id {sid!r} exceeds the 255-character database limit")
    out = dict(raw)
    out["id"] = sid
    out["enabled"] = bool(raw.get("enabled", True))
    # QC metrics that already exist in MySQL can be listed here so the
    # corresponding heavy rule is not added to the DAG. Values themselves live
    # in metadata.yaml -> existing_qc and are copied into qc_report.yaml.
    out["qc_completed"] = [str(x) for x in (raw.get("qc_completed") or [])]
    for key in ("genome", "gff", "protein", "transcripts", "cds", "metadata"):
        if raw.get(key):
            out[key] = _abspath(raw[key])
    return out


def _load_samples():
    """加载样本清单；--config genome= 时构造单条样本，否则从 samples.yaml 读取。"""
    if config.get("genome"):
        genome = _abspath(config["genome"])
        gff = _abspath(config.get("gff"))
        metadata = _abspath(config.get("metadata"))
        sid = _infer_species_id(genome, metadata, config.get("species") or config.get("species_id"))
        raw = {
            "id": sid,
            "enabled": True,
            "genome": genome,
            "gff": gff,
            "metadata": metadata,
        }
        for key in ("protein", "transcripts", "cds"):
            if config.get(key):
                raw[key] = _abspath(config[key])
        return [_normalise_sample(raw)]

    samples_file = _abspath(config["samples_file"])
    if not os.path.exists(samples_file):
        raise FileNotFoundError(f"samples file not found: {samples_file}")
    data = _read_yaml(samples_file)
    if "samples" not in data:
        raise ValueError(f"{samples_file}: 缺少 samples 列表")
    entries = data["samples"]
    samples = [_normalise_sample(item) for item in (entries or [])]
    samples = [s for s in samples if s.get("enabled", True)]

    # Optional CLI filter: --config species_filter=species_A,species_B
    requested = config.get("species_filter") or config.get("species")
    if requested and not config.get("genome"):
        allowed = [x.strip() for x in str(requested).split(",") if x.strip()]
        selected = [s for s in samples if s["id"] in allowed]
        missing = sorted(set(allowed) - {s["id"] for s in selected})
        if missing:
            raise ValueError(
                "species_filter ids not present/enabled in samples.yaml: "
                + ", ".join(missing)
            )
        samples = selected

    seen = set()
    for sample in samples:
        if sample["id"] in seen:
            raise ValueError(f"duplicate species id in samples.yaml: {sample['id']}")
        seen.add(sample["id"])
        for key in ("genome", "gff", "metadata"):
            if not sample.get(key):
                raise ValueError(f"{sample['id']}: required field {key!r} is missing")
            if not os.path.exists(sample[key]):
                raise FileNotFoundError(f"{sample['id']}: {key} not found: {sample[key]}")
    return samples


SAMPLES = _load_samples()
SAMPLE_MAP = {s["id"]: s for s in SAMPLES}


def get_sample(wildcards):
    """按 species  wildcard 取样本，未知物种抛 KeyError。"""
    sid = wildcards.species
    if sid not in SAMPLE_MAP:
        raise KeyError(f"unknown species wildcard: {sid}")
    return SAMPLE_MAP[sid]


def spath(wildcards, key, default=None):
    """取当前样本在 samples.yaml 中的字段（如 genome/gff/metadata）。"""
    return get_sample(wildcards).get(key, default)


def qc_completed(wildcards):
    """返回 MySQL 中已记录、可跳过重算的 QC 指标名集合。"""
    return set(get_sample(wildcards).get("qc_completed") or [])


def sdir(wildcards, *parts):
    """拼接单基因组结果子目录：RESULTS_DIR/{species}/parts...。"""
    return os.path.join(RESULTS_DIR, wildcards.species, *parts)


def module_enabled(name):
    """模块开关；config.yaml 中必须存在该模块。"""
    return bool(config["modules"][name]["enabled"])


def module_opt(name, key, default=None):
    """读取模块配置项，缺失返回 default。"""
    return config["modules"][name].get(key, default)


def resource(name, key):
    """读取资源项（threads/mem_mb 等），config.yaml 的 resources 必须包含该名称。"""
    return config["resources"][name][key]


# ---------------------------------------------------------------------------
# Legacy 结果复用
# ---------------------------------------------------------------------------
# eggNOG-mapper、iTAK 等重型步骤对大多数物种已在工作流外运行完成，结果保存在
# legacy 目录下，可直接采用而无需重复计算。一条 legacy 命中需同时满足：
#   1. 文件在 legacy 目录中存在
#   2. 物种不在 config.yaml 的 `reuse.exclude` 列表中
# 当 legacy 结果被采用时，对应的 run_* 规则根本不会加入 DAG，就像 qc_completed
# 跳过昂贵的 QC 规则一样。

_REUSE = config["reuse"]
_REUSE_EXCLUDE = {str(x) for x in (_REUSE.get("exclude") or [])}


def legacy_dir(name):
    """返回一个 step 的 legacy 根目录，未配置则返回 "". """
    return str(_REUSE.get(name, {}).get("dir", "") or "")


def legacy_file(name, species, filename, dirnames=None):
    """返回 legacy 结果文件的绝对路径，不可复用则返回 ""。

    `dirnames` 提供候选物种目录名（按顺序尝试），用于布局如 iTAK 的
    `<species>.pro` 这种在物种名后加后缀的情况。
    """
    root = legacy_dir(name)
    if not root or species in _REUSE_EXCLUDE:
        return ""
    root = os.path.expanduser(root)
    for dirname in (dirnames or [str(species)]):
        path = os.path.join(root, dirname.format(species=species), filename)
        if os.path.exists(path) and os.path.getsize(path) > 0:
            return path
    return ""


def has_legacy(name, species, filename):
    """当该物种的 legacy 结果存在且可复用时返回 True。"""
    return bool(legacy_file(name, species, filename))


def legacy_flat_file(name, species, filenames):
    """返回以 flat 文件（非 per-species 子目录）存储的 legacy 结果路径。

    `filenames` 按顺序尝试（最可信者优先），以便一个用不同工具重跑的步骤
    可优先选一种变体。找不到可用文件时返回 ""，此时该步骤不复用、直接运行。
    """
    root = legacy_dir(name)
    if not root or species in _REUSE_EXCLUDE:
        return ""
    root = os.path.expanduser(root)
    for name_ in filenames:
        candidate = name_.format(species=species)
        path = os.path.join(root, candidate)
        # 零字节命中文件意味着 legacy 运行未产出任何内容，视为缺失，以免
        # 解析空结果而让规则反而不运行。
        if os.path.exists(path) and os.path.getsize(path) > 0:
            return path
    return ""


# 所有物种 id 必须能用作路径组件和 Snakemake wildcard。
wildcard_constraints:
    species=r"[A-Za-z0-9_.-]+"