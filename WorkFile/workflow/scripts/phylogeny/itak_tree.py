#!/usr/bin/env python3

import argparse
import csv
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

from concurrent.futures import ThreadPoolExecutor, as_completed


# ============================================================
# Basic utilities
# ============================================================

def load_config(config_file):
    with open(config_file, "r", encoding="utf-8") as f:
        return json.load(f)


def ensure_dir(path):
    os.makedirs(path, exist_ok=True)


def run_command(command, log_file=None):
    print("\n[CMD]")
    print(command)

    if log_file:
        ensure_dir(os.path.dirname(os.path.abspath(log_file)))

        with open(log_file, "w", encoding="utf-8") as log:
            result = subprocess.run(
                command,
                shell=True,
                stdout=log,
                stderr=subprocess.STDOUT
            )
    else:
        result = subprocess.run(
            command,
            shell=True
        )

    if result.returncode != 0:
        raise RuntimeError(
            f"Command failed with exit code {result.returncode}:\n{command}"
        )


def command_exists(program):
    return shutil.which(program) is not None


def get_program_from_command(command):
    """
    Extract the first executable from a command line.
    """
    parts = shlex.split(command)

    if not parts:
        return None

    return parts[0]


def check_software(config):
    print("\n========== SOFTWARE CHECK ==========")

    commands = set()

    for section in ["msa", "trim", "tree"]:

        if section not in config:
            continue

        # A disabled section (e.g. trim when trimal is absent) contributes
        # no required programs.
        if not config[section].get("enabled", True):
            continue

        section_config = config[section]

        for key, value in section_config.items():

            if not isinstance(value, dict):
                continue

            if "cmd_line" not in value:
                continue

            program = get_program_from_command(
                value["cmd_line"]
            )

            if program:
                commands.add(program)

            if "cmd_line_fast" in value:
                program = get_program_from_command(
                    value["cmd_line_fast"]
                )

                if program:
                    commands.add(program)

    failed = False

    for program in sorted(commands):

        if command_exists(program):
            print(f"[OK] {program}")
        else:
            print(f"[MISSING] {program}")
            failed = True

    if failed:
        print(
            "\nERROR: Some required programs are missing."
        )

        sys.exit(1)

    print("====================================\n")


# ============================================================
# FASTA
# ============================================================

def read_fasta(path):

    sequences = {}

    current_id = None
    current_seq = []

    with open(path, "r", encoding="utf-8") as f:

        for line in f:

            line = line.strip()

            if not line:
                continue

            if line.startswith(">"):

                if current_id is not None:
                    sequences[current_id] = "".join(
                        current_seq
                    )

                header = line[1:].strip()

                current_id = header.split()[0]

                current_seq = []

            else:

                current_seq.append(line)

        if current_id is not None:
            sequences[current_id] = "".join(
                current_seq
            )

    return sequences


def write_fasta(sequences, output):

    ensure_dir(
        os.path.dirname(
            os.path.abspath(output)
        )
    )

    with open(output, "w", encoding="utf-8") as f:

        for seq_id, seq in sequences.items():

            f.write(f">{seq_id}\n")

            for i in range(0, len(seq), 80):
                f.write(
                    seq[i:i + 80] + "\n"
                )


def count_fasta_sequences(path):

    count = 0

    with open(path, "r", encoding="utf-8") as f:

        for line in f:

            if line.startswith(">"):
                count += 1

    return count


def get_alignment_length(path):

    sequences = read_fasta(path)

    if not sequences:
        return 0

    lengths = set(
        len(seq)
        for seq in sequences.values()
    )

    if len(lengths) != 1:
        raise RuntimeError(
            f"Alignment is not rectangular: {path}"
        )

    return lengths.pop()


# ============================================================
# Genome discovery
# ============================================================

def discover_genomes(base_dir, classification_filename):
    """List "<species>.pro" entries that have workflow iTAK results.

    Species results live at <base_dir>/results/genome/<species>/annotation/itak;
    the ".pro" suffix keeps the upstream per-genome naming convention.
    """

    genomes = []

    results_genome = os.path.join(
        base_dir,
        "results",
        "genome"
    )

    if not os.path.isdir(results_genome):
        return genomes

    for name in sorted(os.listdir(results_genome)):

        itak_dir = os.path.join(
            results_genome,
            name,
            "annotation",
            "itak"
        )

        classification = os.path.join(
            itak_dir,
            classification_filename
        )

        if os.path.isfile(classification):

            genomes.append(name + ".pro")

    return genomes


# ============================================================
# Classification
# ============================================================

def read_classification(
    classification_file,
    protein_id_column,
    family_column,
    type_column,
    path_column,
    allowed_types,
    exclude_families
):

    result = []

    max_column = max(
        protein_id_column,
        family_column,
        type_column,
        path_column
    )

    with open(
        classification_file,
        "r",
        encoding="utf-8"
    ) as f:

        for line_number, line in enumerate(
            f,
            1
        ):

            line = line.strip()

            if not line:
                continue

            if line.startswith("#"):
                continue

            parts = re.split(
                r"\s+",
                line
            )

            if len(parts) < max_column:
                print(
                    f"[WARNING] "
                    f"{classification_file}:"
                    f"{line_number}: "
                    f"not enough columns"
                )
                continue

            protein_id = parts[
                protein_id_column - 1
            ]

            family = parts[
                family_column - 1
            ]

            gene_type = parts[
                type_column - 1
            ]

            classification_path = parts[
                path_column - 1
            ]

            if gene_type not in allowed_types:
                continue

            if family in exclude_families:
                continue

            result.append({
                "protein_id": protein_id,
                "family": family,
                "type": gene_type,
                "path": classification_path
            })

    return result


# ============================================================
# Safe names
# ============================================================

def safe_filename(name):

    name = str(name)

    name = re.sub(
        r"[^\w.\-]+",
        "_",
        name
    )

    return name


# ============================================================
# Extract family FASTA
# ============================================================

def extract_family_fastas(
    base_dir,
    genomes,
    config,
    output_dir,
    selected_genome=None,
    selected_family=None,
    selected_type=None,
    force=False
):

    input_cfg = config["input"]
    class_cfg = config["classification"]

    protein_directory = input_cfg[
        "protein_directory"
    ]

    protein_suffix = input_cfg[
        "protein_suffix"
    ]

    classification_filename = input_cfg[
        "classification_filename"
    ]

    kinase_classification_filename = input_cfg.get(
        "kinase_classification_filename",
        ""
    )

    allowed_types = set(
        class_cfg["types"]
    )

    exclude_families = set(
        class_cfg.get(
            "exclude_families",
            []
        )
    )

    protein_id_column = class_cfg[
        "protein_id_column"
    ]

    family_column = class_cfg[
        "family_column"
    ]

    type_column = class_cfg[
        "type_column"
    ]

    path_column = class_cfg[
        "path_column"
    ]

    fasta_root = os.path.join(
        output_dir,
        "fasta",
        "genome"
    )

    metadata_dir = os.path.join(
        output_dir,
        "metadata"
    )

    ensure_dir(fasta_root)
    ensure_dir(metadata_dir)

    metadata_file = os.path.join(
        metadata_dir,
        "leaf_metadata.tsv"
    )

    metadata_records = []

    family_counts = {}

    missing_ids = []

    for genome in genomes:

        if selected_genome:
            if genome != selected_genome:
                continue

        print(
            f"\n========== GENOME: {genome} =========="
        )

        # Classification lives in the workflow's own results:
        # results/genome/<species>/annotation/itak/
        species = genome[:-len(".pro")] if genome.endswith(".pro") else genome

        genome_dir = os.path.join(
            base_dir,
            protein_directory,
            species,
            "annotation",
            "itak"
        )

        classification_file = os.path.join(
            genome_dir,
            classification_filename
        )

        if not os.path.isfile(
            classification_file
        ):
            print(
                f"[WARNING] classification missing: "
                f"{classification_file}"
            )
            continue

        protein_fasta = os.path.join(
            base_dir,
            protein_directory,
            species,
            "longest",
            "pro_longest.fasta"
        )

        if not os.path.isfile(protein_fasta):

            print(
                f"[WARNING] protein FASTA missing: "
                f"{protein_fasta}"
            )

            continue

        print(
            f"[INFO] Reading protein FASTA: "
            f"{protein_fasta}"
        )

        proteins = read_fasta(
            protein_fasta
        )

        print(
            f"[INFO] Proteins: {len(proteins)}"
        )

        classifications = read_classification(
            classification_file,
            protein_id_column,
            family_column,
            type_column,
            path_column,
            allowed_types,
            exclude_families
        )

        if "kinase" in allowed_types:

            kinase_file = os.path.join(
                genome_dir,
                kinase_classification_filename
            )

            if os.path.isfile(
                kinase_file
            ):

                # shiu_classification.txt is 2-column:
                # protein_id, kinase family; synthesize a 4-column record.
                with open(
                    kinase_file,
                    "r",
                    encoding="utf-8"
                ) as f:

                    for line in f:

                        parts = line.strip().split("\t")

                        if len(parts) >= 2 and parts[0] and parts[1]:

                            classifications.append({
                                "protein_id": parts[0],
                                "family": parts[1],
                                "type": "kinase",
                                "path": parts[1]
                            })

            else:

                print(
                    f"[WARNING] kinase classification missing: "
                    f"{kinase_file}"
                )

        genome_family_sequences = {}

        for record in classifications:

            protein_id = record[
                "protein_id"
            ]

            family = record[
                "family"
            ]

            gene_type = record[
                "type"
            ]

            if selected_family:
                if family != selected_family:
                    continue

            if selected_type:
                if gene_type != selected_type:
                    continue

            if protein_id not in proteins:

                missing_ids.append({
                    "genome": genome,
                    "protein_id": protein_id,
                    "family": family,
                    "type": gene_type
                })

                continue

            # IMPORTANT:
            # genome|protein_id
            # avoids duplicate IDs between genomes
            leaf_id = (
                f"{genome}|{protein_id}"
            )

            genome_family_sequences.setdefault(
                (gene_type, family),
                {}
            )[leaf_id] = proteins[
                protein_id
            ]

            metadata_records.append({
                "leaf_id": leaf_id,
                "genome": genome,
                "protein_id": protein_id,
                "type": gene_type,
                "family": family,
                "classification": record["path"]
            })

        for (
            gene_type,
            family
        ), sequences in genome_family_sequences.items():

            family_dir = os.path.join(
                fasta_root,
                genome,
                gene_type
            )

            ensure_dir(family_dir)

            filename = (
                safe_filename(family)
                + ".fa"
            )

            output_fasta = os.path.join(
                family_dir,
                filename
            )

            if (
                os.path.exists(output_fasta)
                and not force
            ):
                print(
                    f"[SKIP] {output_fasta}"
                )

            else:

                write_fasta(
                    sequences,
                    output_fasta
                )

                print(
                    f"[FASTA] "
                    f"{gene_type}/"
                    f"{family}: "
                    f"{len(sequences)} sequences"
                )

            key = (
                genome,
                gene_type,
                family
            )

            family_counts[key] = len(
                sequences
            )

    # --------------------------------------------------------
    # Write metadata
    # --------------------------------------------------------

    metadata_records = sorted(
        {
            (
                x["leaf_id"],
                x["genome"],
                x["protein_id"],
                x["type"],
                x["family"],
                x["classification"]
            ): x
            for x in metadata_records
        }.values(),
        key=lambda x: (
            x["type"],
            x["family"],
            x["genome"],
            x["protein_id"]
        )
    )

    with open(
        metadata_file,
        "w",
        encoding="utf-8",
        newline=""
    ) as f:

        writer = csv.writer(
            f,
            delimiter="\t"
        )

        writer.writerow([
            "leaf_id",
            "genome",
            "protein_id",
            "type",
            "family",
            "classification"
        ])

        for record in metadata_records:

            writer.writerow([
                record["leaf_id"],
                record["genome"],
                record["protein_id"],
                record["type"],
                record["family"],
                record["classification"]
            ])

    # --------------------------------------------------------
    # Missing protein IDs
    # --------------------------------------------------------

    if missing_ids:

        missing_file = os.path.join(
            metadata_dir,
            "missing_protein_ids.tsv"
        )

        with open(
            missing_file,
            "w",
            encoding="utf-8",
            newline=""
        ) as f:

            writer = csv.writer(
                f,
                delimiter="\t"
            )

            writer.writerow([
                "genome",
                "protein_id",
                "family",
                "type"
            ])

            for record in missing_ids:

                writer.writerow([
                    record["genome"],
                    record["protein_id"],
                    record["family"],
                    record["type"]
                ])

        print(
            f"\n[WARNING] "
            f"{len(missing_ids)} protein IDs "
            f"were not found."
        )

        print(
            f"[WARNING] Check: "
            f"{missing_file}"
        )

    return family_counts


# ============================================================
# Build all-genome FASTA
# ============================================================

def build_all_genome_fastas(
    output_dir,
    force=False
):

    genome_root = os.path.join(
        output_dir,
        "fasta",
        "genome"
    )

    all_root = os.path.join(
        output_dir,
        "fasta",
        "all"
    )

    ensure_dir(all_root)

    # --------------------------------------------------------
    # IMPORTANT:
    # Rebuild from genome files.
    #
    # This avoids the duplicate-append bug:
    # repeatedly running the script will NOT duplicate
    # sequences in all/*.fa
    # --------------------------------------------------------

    family_sequences = {}

    if not os.path.isdir(
        genome_root
    ):
        return

    for genome in sorted(
        os.listdir(genome_root)
    ):

        genome_dir = os.path.join(
            genome_root,
            genome
        )

        if not os.path.isdir(
            genome_dir
        ):
            continue

        for gene_type in sorted(
            os.listdir(genome_dir)
        ):

            type_dir = os.path.join(
                genome_dir,
                gene_type
            )

            if not os.path.isdir(
                type_dir
            ):
                continue

            for filename in sorted(
                os.listdir(type_dir)
            ):

                if not filename.endswith(
                    ".fa"
                ):
                    continue

                family = filename[
                    :-3
                ]

                input_fasta = os.path.join(
                    type_dir,
                    filename
                )

                sequences = read_fasta(
                    input_fasta
                )

                key = (
                    gene_type,
                    family
                )

                family_sequences.setdefault(
                    key,
                    {}
                ).update(
                    sequences
                )

    for (
        gene_type,
        family
    ), sequences in sorted(
        family_sequences.items()
    ):

        output_fasta = os.path.join(
            all_root,
            f"{gene_type}__"
            f"{safe_filename(family)}.fa"
        )

        write_fasta(
            sequences,
            output_fasta
        )

        print(
            f"[ALL] "
            f"{gene_type}/"
            f"{family}: "
            f"{len(sequences)} sequences"
        )


# ============================================================
# Automatic method selection
# ============================================================

def choose_msa_method(
    n_sequences,
    config
):

    rules = config[
        "automatic"
    ]["msa"]

    for rule in rules:

        if n_sequences <= rule[
            "max_sequences"
        ]:

            return (
                rule["method"],
                rule.get(
                    "mode",
                    None
                )
            )

    return (
        rules[-1]["method"],
        rules[-1].get("mode")
    )


def choose_tree_method(
    n_sequences,
    config
):

    rules = config[
        "automatic"
    ]["tree"]

    for rule in rules:

        if n_sequences <= rule[
            "max_sequences"
        ]:

            return rule["method"]

    return rules[-1]["method"]


# ============================================================
# MSA
# ============================================================

def run_msa(
    input_fasta,
    output_alignment,
    method,
    mode,
    config,
    threads,
    log_file
):

    n_sequences = count_fasta_sequences(
        input_fasta
    )

    msa_cfg = config[
        "msa"
    ][method]

    if (
        method == "mafft"
        and mode == "fast"
    ):

        command_template = msa_cfg[
            "cmd_line_fast"
        ]

    else:

        command_template = msa_cfg[
            "cmd_line"
        ]

    command = command_template

    command = command.replace(
        "INPUT",
        shlex.quote(input_fasta)
    )

    command = command.replace(
        "OUTPUT",
        shlex.quote(output_alignment)
    )

    command = command.replace(
        "METHODTHREAD",
        str(threads)
    )

    run_command(
        command,
        log_file
    )

    if not os.path.isfile(
        output_alignment
    ):
        raise RuntimeError(
            f"MSA output missing: "
            f"{output_alignment}"
        )

    alignment_length = get_alignment_length(
        output_alignment
    )

    print(
        f"[MSA DONE] "
        f"{os.path.basename(input_fasta)} "
        f"{n_sequences} seqs "
        f"{alignment_length} sites "
        f"method={method}"
    )

    return {
        "sequences": n_sequences,
        "sites": alignment_length,
        "method": method
    }


# ============================================================
# Trimming
# ============================================================

def run_trim(
    input_alignment,
    output_trimmed,
    method,
    config,
    log_file
):

    trim_cfg = config[
        "trim"
    ][method]

    command = trim_cfg[
        "cmd_line"
    ]

    command = command.replace(
        "INPUT",
        shlex.quote(input_alignment)
    )

    command = command.replace(
        "OUTPUT",
        shlex.quote(output_trimmed)
    )

    run_command(
        command,
        log_file
    )

    if not os.path.isfile(
        output_trimmed
    ):
        raise RuntimeError(
            f"Trimmed alignment missing: "
            f"{output_trimmed}"
        )

    original_sites = get_alignment_length(
        input_alignment
    )

    trimmed_sites = get_alignment_length(
        output_trimmed
    )

    n_sequences = count_fasta_sequences(
        output_trimmed
    )

    retention = (
        trimmed_sites /
        original_sites
        if original_sites > 0
        else 0
    )

    print(
        f"[TRIM DONE] "
        f"{os.path.basename(input_alignment)} "
        f"{original_sites} -> "
        f"{trimmed_sites} sites "
        f"retention={retention:.3f}"
    )

    return {
        "sequences": n_sequences,
        "original_sites": original_sites,
        "trimmed_sites": trimmed_sites,
        "retention": retention,
        "method": method
    }


# ============================================================
# Tree
# ============================================================

def run_tree(
    input_alignment,
    tree_output,
    method,
    config,
    threads,
    log_file
):

    tree_cfg = config[
        "tree"
    ][method]

    command = tree_cfg[
        "cmd_line"
    ]

    identifier = os.path.splitext(
        os.path.basename(
            tree_output
        )
    )[0]

    prefix_dir = os.path.dirname(
        os.path.abspath(
            tree_output
        )
    )

    ensure_dir(prefix_dir)

    command = command.replace(
        "INPUT",
        shlex.quote(input_alignment)
    )

    command = command.replace(
        "OUTPUT",
        shlex.quote(tree_output)
    )

    command = command.replace(
        "PATH",
        shlex.quote(prefix_dir)
    )

    command = command.replace(
        "IDENTIFIER",
        shlex.quote(identifier)
    )

    command = command.replace(
        "METHODTHREAD",
        str(threads)
    )

    run_command(
        command,
        log_file
    )

    expected_output = tree_output

    if method == "iqtree3":

        configured_output = tree_cfg.get(
            "output_filename"
        )

        if configured_output:

            configured_output = (
                configured_output
                .replace(
                    "PATH",
                    prefix_dir
                )
                .replace(
                    "IDENTIFIER",
                    identifier
                )
            )

            expected_output = (
                configured_output
            )

    if not os.path.isfile(
        expected_output
    ):
        raise RuntimeError(
            f"Tree output missing: "
            f"{expected_output}"
        )

    print(
        f"[TREE DONE] "
        f"{os.path.basename(expected_output)} "
        f"method={method}"
    )

    return expected_output


# ============================================================
# One phylogeny task
# ============================================================

def process_phylogeny(
    input_fasta,
    alignment_output,
    trimmed_output,
    tree_output,
    method_msa,
    msa_mode,
    method_trim,
    method_tree,
    config,
    threads,
    log_dir,
    force=False
):

    ensure_dir(
        os.path.dirname(
            alignment_output
        )
    )

    ensure_dir(
        os.path.dirname(
            trimmed_output
        )
    )

    ensure_dir(
        os.path.dirname(
            tree_output
        )
    )

    ensure_dir(log_dir)

    base_name = os.path.splitext(
        os.path.basename(
            input_fasta
        )
    )[0]

    msa_log = os.path.join(
        log_dir,
        base_name + ".msa.log"
    )

    trim_log = os.path.join(
        log_dir,
        base_name + ".trim.log"
    )

    tree_log = os.path.join(
        log_dir,
        base_name + ".tree.log"
    )

    # --------------------------------------------------------
    # MSA
    # --------------------------------------------------------

    if (
        os.path.exists(
            alignment_output
        )
        and not force
    ):

        print(
            f"[SKIP MSA] "
            f"{alignment_output}"
        )

    else:

        run_msa(
            input_fasta,
            alignment_output,
            method_msa,
            msa_mode,
            config,
            threads,
            msa_log
        )

    # --------------------------------------------------------
    # Trim
    # --------------------------------------------------------

    trim_cfg = config.get(
        "trim",
        {}
    )

    trim_enabled = trim_cfg.get(
        "enabled",
        True
    )

    use_alignment_for_tree = (
        alignment_output
    )

    trim_result = None

    if trim_enabled:

        if (
            os.path.exists(
                trimmed_output
            )
            and not force
        ):

            print(
                f"[SKIP TRIM] "
                f"{trimmed_output}"
            )

            original_sites = get_alignment_length(
                alignment_output
            )

            trimmed_sites = get_alignment_length(
                trimmed_output
            )

            trim_result = {
                "sequences": count_fasta_sequences(
                    trimmed_output
                ),
                "original_sites": original_sites,
                "trimmed_sites": trimmed_sites,
                "retention": (
                    trimmed_sites /
                    original_sites
                    if original_sites
                    else 0
                ),
                "method": method_trim
            }

        else:

            trim_result = run_trim(
                alignment_output,
                trimmed_output,
                method_trim,
                config,
                trim_log
            )

        runtime_cfg = config[
            "runtime"
        ]

        min_sites = runtime_cfg.get(
            "min_trimmed_sites",
            50
        )

        min_retention = runtime_cfg.get(
            "min_trimmed_retention",
            0.20
        )

        fail_on_overtrim = runtime_cfg.get(
            "fail_on_overtrim",
            False
        )

        fallback_to_untrimmed = runtime_cfg.get(
            "fallback_to_untrimmed",
            False
        )

        overtrim = (
            trim_result["trimmed_sites"]
            < min_sites
            or
            trim_result["retention"]
            < min_retention
        )

        if overtrim:

            message = (
                f"[WARNING] Possible over-trimming: "
                f"{base_name}: "
                f"{trim_result['original_sites']} -> "
                f"{trim_result['trimmed_sites']} sites "
                f"({trim_result['retention']:.2%})"
            )

            print(message)

            if fail_on_overtrim:

                raise RuntimeError(
                    message
                )

            if fallback_to_untrimmed:

                print(
                    "[WARNING] "
                    "Using untrimmed alignment "
                    "for tree."
                )

                use_alignment_for_tree = (
                    alignment_output
                )

            else:

                use_alignment_for_tree = (
                    trimmed_output
                )

        else:

            use_alignment_for_tree = (
                trimmed_output
            )

    # --------------------------------------------------------
    # Tree
    # --------------------------------------------------------

    if (
        os.path.exists(
            tree_output
        )
        and not force
    ):

        print(
            f"[SKIP TREE] "
            f"{tree_output}"
        )

    else:

        run_tree(
            use_alignment_for_tree,
            tree_output,
            method_tree,
            config,
            threads,
            tree_log
        )

    return {
        "msa_method": method_msa,
        "trim_method": (
            method_trim
            if trim_enabled
            else "none"
        ),
        "tree_method": method_tree,
        "original_sites": (
            trim_result["original_sites"]
            if trim_result
            else get_alignment_length(
                alignment_output
            )
        ),
        "trimmed_sites": (
            trim_result["trimmed_sites"]
            if trim_result
            else get_alignment_length(
                alignment_output
            )
        ),
        "retention": (
            trim_result["retention"]
            if trim_result
            else 1.0
        )
    }


# ============================================================
# Build task list
# ============================================================

def find_family_fastas(
    output_dir,
    scope,
    selected_genome=None,
    selected_family=None,
    selected_type=None
):

    tasks = []

    if scope == "all":

        root = os.path.join(
            output_dir,
            "fasta",
            "all"
        )

        if not os.path.isdir(root):
            return tasks

        for filename in sorted(
            os.listdir(root)
        ):

            if not filename.endswith(
                ".fa"
            ):
                continue

            # all FASTA naming:
            # TYPE__FAMILY.fa

            basename = filename[:-3]

            if "__" not in basename:
                continue

            gene_type, family = (
                basename.split(
                    "__",
                    1
                )
            )

            if selected_type:
                if gene_type != selected_type:
                    continue

            if selected_family:
                if family != selected_family:
                    continue

            tasks.append({
                "scope": "all",
                "genome": None,
                "type": gene_type,
                "family": family,
                "input": os.path.join(
                    root,
                    filename
                )
            })

    elif scope == "genome":

        root = os.path.join(
            output_dir,
            "fasta",
            "genome"
        )

        genomes = []

        if selected_genome:
            genomes = [
                selected_genome
            ]

        else:

            if os.path.isdir(root):

                genomes = sorted(
                    os.listdir(root)
                )

        for genome in genomes:

            genome_root = os.path.join(
                root,
                genome
            )

            if not os.path.isdir(
                genome_root
            ):
                continue

            for gene_type in sorted(
                os.listdir(genome_root)
            ):

                if selected_type:
                    if gene_type != selected_type:
                        continue

                type_root = os.path.join(
                    genome_root,
                    gene_type
                )

                if not os.path.isdir(
                    type_root
                ):
                    continue

                for filename in sorted(
                    os.listdir(type_root)
                ):

                    if not filename.endswith(
                        ".fa"
                    ):
                        continue

                    family = filename[:-3]

                    if selected_family:

                        if family != selected_family:
                            continue

                    tasks.append({
                        "scope": "genome",
                        "genome": genome,
                        "type": gene_type,
                        "family": family,
                        "input": os.path.join(
                            type_root,
                            filename
                        )
                    })

    return tasks


# ============================================================
# Run tasks
# ============================================================

def run_tasks(
    output_dir,
    tasks,
    config,
    threads,
    jobs,
    force=False
):

    alignment_root = os.path.join(
        output_dir,
        "alignment"
    )

    trimmed_root = os.path.join(
        output_dir,
        "trimmed"
    )

    tree_root = os.path.join(
        output_dir,
        "tree"
    )

    log_root = os.path.join(
        output_dir,
        "logs"
    )

    ensure_dir(alignment_root)
    ensure_dir(trimmed_root)
    ensure_dir(tree_root)
    ensure_dir(log_root)

    runtime_cfg = config[
        "runtime"
    ]

    min_alignment_sequences = runtime_cfg.get(
        "min_sequences_for_alignment",
        2
    )

    min_tree_sequences = runtime_cfg.get(
        "min_sequences_for_tree",
        4
    )

    prepared_tasks = []

    for task in tasks:

        input_fasta = task[
            "input"
        ]

        n_sequences = count_fasta_sequences(
            input_fasta
        )

        if n_sequences < min_alignment_sequences:

            print(
                f"[SKIP] "
                f"{task['type']}/"
                f"{task['family']} "
                f"has only "
                f"{n_sequences} sequence(s)"
            )

            continue

        msa_method, msa_mode = (
            choose_msa_method(
                n_sequences,
                config
            )
        )

        tree_method = (
            choose_tree_method(
                n_sequences,
                config
            )
        )

        if n_sequences < min_tree_sequences:

            print(
                f"[SKIP TREE] "
                f"{task['type']}/"
                f"{task['family']} "
                f"has "
                f"{n_sequences} sequences "
                f"(< {min_tree_sequences})"
            )

            continue

        if task["scope"] == "all":

            alignment_dir = os.path.join(
                alignment_root,
                "all"
            )

            trimmed_dir = os.path.join(
                trimmed_root,
                "all"
            )

            tree_dir = os.path.join(
                tree_root,
                "all"
            )

            prefix = (
                f"{task['type']}__"
                f"{safe_filename(task['family'])}"
            )

        else:

            genome = task[
                "genome"
            ]

            alignment_dir = os.path.join(
                alignment_root,
                "genome",
                genome,
                task["type"]
            )

            trimmed_dir = os.path.join(
                trimmed_root,
                "genome",
                genome,
                task["type"]
            )

            tree_dir = os.path.join(
                tree_root,
                "genome",
                genome,
                task["type"]
            )

            prefix = safe_filename(
                task["family"]
            )

        alignment_output = os.path.join(
            alignment_dir,
            prefix + ".aln.fa"
        )

        trimmed_output = os.path.join(
            trimmed_dir,
            prefix + ".trim.fa"
        )

        tree_output = os.path.join(
            tree_dir,
            prefix + ".treefile"
        )

        log_dir = os.path.join(
            log_root,
            task["scope"],
            task.get(
                "genome",
                "all"
            ),
            task["type"]
        )

        prepared_tasks.append({
            **task,
            "n_sequences": n_sequences,
            "msa_method": msa_method,
            "msa_mode": msa_mode,
            "tree_method": tree_method,
            "alignment_output": alignment_output,
            "trimmed_output": trimmed_output,
            "tree_output": tree_output,
            "log_dir": log_dir
        })

    print(
        f"\n[INFO] Total phylogeny tasks: "
        f"{len(prepared_tasks)}"
    )

    if not prepared_tasks:
        return []

    # --------------------------------------------------------
    # ThreadPool
    #
    # jobs = number of families processed simultaneously
    #
    # threads = threads assigned to each program
    #
    # CPU consumption can therefore approach:
    #
    # jobs × threads
    #
    # Keep this in mind on shared servers.
    # --------------------------------------------------------

    results = []

    def worker(task):

        result = process_phylogeny(
            task["input"],
            task["alignment_output"],
            task["trimmed_output"],
            task["tree_output"],
            task["msa_method"],
            task["msa_mode"],
            config["trim"]["default"],
            task["tree_method"],
            config,
            threads,
            task["log_dir"],
            force=force
        )

        return {
            **task,
            **result
        }

    with ThreadPoolExecutor(
        max_workers=jobs
    ) as executor:

        future_map = {
            executor.submit(
                worker,
                task
            ): task
            for task in prepared_tasks
        }

        for future in as_completed(
            future_map
        ):

            task = future_map[
                future
            ]

            try:

                result = future.result()

                results.append(
                    result
                )

                print(
                    f"\n[DONE] "
                    f"{task['scope']} "
                    f"{task.get('genome', 'ALL')} "
                    f"{task['type']}/"
                    f"{task['family']}"
                )

            except Exception as e:

                print(
                    f"\n[FAILED] "
                    f"{task['scope']} "
                    f"{task.get('genome', 'ALL')} "
                    f"{task['type']}/"
                    f"{task['family']}"
                )

                print(
                    f"[ERROR] {e}"
                )

    return results


# ============================================================
# Summary
# ============================================================

def write_summary(
    output_dir,
    family_counts,
    results
):

    metadata_dir = os.path.join(
        output_dir,
        "metadata"
    )

    ensure_dir(metadata_dir)

    # --------------------------------------------------------
    # Family summary
    # --------------------------------------------------------

    family_summary = os.path.join(
        metadata_dir,
        "family_summary.tsv"
    )

    with open(
        family_summary,
        "w",
        encoding="utf-8",
        newline=""
    ) as f:

        writer = csv.writer(
            f,
            delimiter="\t"
        )

        writer.writerow([
            "genome",
            "type",
            "family",
            "n_sequences"
        ])

        for key in sorted(
            family_counts
        ):

            genome, gene_type, family = key

            writer.writerow([
                genome,
                gene_type,
                family,
                family_counts[key]
            ])

    # --------------------------------------------------------
    # Tree / trim summary
    # --------------------------------------------------------

    trim_summary = os.path.join(
        metadata_dir,
        "trim_summary.tsv"
    )

    with open(
        trim_summary,
        "w",
        encoding="utf-8",
        newline=""
    ) as f:

        writer = csv.writer(
            f,
            delimiter="\t"
        )

        writer.writerow([
            "scope",
            "genome",
            "type",
            "family",
            "n_sequences",
            "msa_method",
            "trim_method",
            "tree_method",
            "original_sites",
            "trimmed_sites",
            "retention"
        ])

        for result in sorted(
            results,
            key=lambda x: (
                x["scope"],
                x.get("genome") or "",
                x["type"],
                x["family"]
            )
        ):

            writer.writerow([
                result["scope"],
                result.get(
                    "genome",
                    "ALL"
                ),
                result["type"],
                result["family"],
                result["n_sequences"],
                result["msa_method"],
                result["trim_method"],
                result["tree_method"],
                result["original_sites"],
                result["trimmed_sites"],
                f"{result['retention']:.6f}"
            ])

    print(
        f"\n[SUMMARY] "
        f"{family_summary}"
    )

    print(
        f"[SUMMARY] "
        f"{trim_summary}"
    )


# ============================================================
# CLI
# ============================================================

def parse_args():

    parser = argparse.ArgumentParser(
        description=(
            "Phylogenetic pipeline for "
            "TF/TR families"
        )
    )

    parser.add_argument(
        "-c",
        "--config",
        default="config.json",
        help="configuration JSON"
    )

    parser.add_argument(
        "--genome",
        help=(
            "process one genome"
        )
    )

    parser.add_argument(
        "--family",
        help=(
            "process one TF/TR family"
        )
    )

    parser.add_argument(
        "--type",
        choices=[
            "TF",
            "TR",
            "kinase"
        ],
        help=(
            "process only TF or TR"
        )
    )

    parser.add_argument(
        "--all",
        action="store_true",
        help=(
            "build and process "
            "all-genome family trees"
        )
    )

    parser.add_argument(
        "--genome-trees",
        action="store_true",
        help=(
            "process genome-specific trees"
        )
    )

    parser.add_argument(
        "--extract-only",
        action="store_true",
        help=(
            "only extract FASTA; "
            "do not run MSA/tree"
        )
    )

    parser.add_argument(
        "--no-trim",
        action="store_true",
        help=(
            "disable trimming "
            "for this run"
        )
    )

    parser.add_argument(
        "--threads",
        type=int,
        help="threads per task"
    )

    parser.add_argument(
        "--jobs",
        type=int,
        help="number of parallel tasks"
    )

    parser.add_argument(
        "--force",
        action="store_true",
        help=(
            "overwrite existing "
            "intermediate/output files"
        )
    )

    parser.add_argument(
        "--check",
        action="store_true",
        help=(
            "only check software"
        )
    )

    return parser.parse_args()


# ============================================================
# Main
# ============================================================

def main():

    args = parse_args()

    config = load_config(
        args.config
    )

    # The config lives in workflow/scripts/phylogeny; the workflow root
    # (holding results/genome) is three levels up.
    base_dir = os.path.abspath(
        os.path.join(
            os.path.dirname(args.config),
            "..",
            "..",
            ".."
        )
    )

    output_dir = config[
        "output"
    ]["directory"]

    if not os.path.isabs(
        output_dir
    ):

        output_dir = os.path.join(
            base_dir,
            output_dir
        )

    ensure_dir(output_dir)

    # --------------------------------------------------------
    # Runtime parameters
    # --------------------------------------------------------

    runtime_cfg = config[
        "runtime"
    ]

    threads = (
        args.threads
        if args.threads
        else runtime_cfg["threads"]
    )

    jobs = (
        args.jobs
        if args.jobs
        else runtime_cfg["jobs"]
    )

    force = (
        args.force
        or runtime_cfg.get(
            "force",
            False
        )
    )

    # --------------------------------------------------------
    # Check software
    # --------------------------------------------------------

    check_software(
        config
    )

    if args.check:
        return

    # --------------------------------------------------------
    # Discover genomes
    # --------------------------------------------------------

    classification_filename = config[
        "input"
    ]["classification_filename"]

    genomes = discover_genomes(
        base_dir,
        classification_filename
    )

    print(
        f"[INFO] Discovered genomes: "
        f"{len(genomes)}"
    )

    if not genomes:

        raise RuntimeError(
            "No genome directories found."
        )

    if args.genome:

        if args.genome not in genomes:

            raise RuntimeError(
                f"Genome not found: "
                f"{args.genome}"
            )

        selected_genomes = [
            args.genome
        ]

    else:

        selected_genomes = genomes

    # --------------------------------------------------------
    # Extraction
    # --------------------------------------------------------

    family_counts = extract_family_fastas(
        base_dir,
        selected_genomes,
        config,
        output_dir,
        selected_genome=args.genome,
        selected_family=args.family,
        selected_type=args.type,
        force=force
    )

    # --------------------------------------------------------
    # Build all-genome FASTA
    #
    # We build all-genome FASTA from ALL genomes, not just
    # selected_genome, because an all-genome tree must contain
    # every genome.
    # --------------------------------------------------------

    if args.all:

        print(
            "\n========== "
            "BUILD ALL-GENOME FASTA "
            "=========="
        )

        # If a specific genome was requested together with
        # --all, we need to extract all genomes first.
        if args.genome:

            print(
                "[INFO] --all + --genome detected."
            )

            print(
                "[INFO] Re-extracting selected "
                "family from all genomes."
            )

            family_counts = extract_family_fastas(
                base_dir,
                genomes,
                config,
                output_dir,
                selected_genome=None,
                selected_family=args.family,
                selected_type=args.type,
                force=force
            )

        build_all_genome_fastas(
            output_dir,
            force=force
        )

    # --------------------------------------------------------
    # Extract only
    # --------------------------------------------------------

    if args.extract_only:

        print(
            "\n[INFO] "
            "Extraction finished."
        )

        return

    # --------------------------------------------------------
    # All-genome trees
    # --------------------------------------------------------

    all_results = []

    if args.all:

        print(
            "\n========== "
            "ALL-GENOME PHYLOGENY "
            "=========="
        )

        tasks = find_family_fastas(
            output_dir,
            "all",
            selected_family=args.family,
            selected_type=args.type
        )

        all_results = run_tasks(
            output_dir,
            tasks,
            config,
            threads,
            jobs,
            force=force
        )

    # --------------------------------------------------------
    # Genome-specific trees
    # --------------------------------------------------------

    genome_results = []

    if args.genome_trees:

        print(
            "\n========== "
            "GENOME-SPECIFIC PHYLOGENY "
            "=========="
        )

        tasks = find_family_fastas(
            output_dir,
            "genome",
            selected_genome=args.genome,
            selected_family=args.family,
            selected_type=args.type
        )

        genome_results = run_tasks(
            output_dir,
            tasks,
            config,
            threads,
            jobs,
            force=force
        )

    # --------------------------------------------------------
    # Summary
    # --------------------------------------------------------

    results = (
        all_results
        + genome_results
    )

    write_summary(
        output_dir,
        family_counts,
        results
    )

    print(
        "\n=========================================="
    )

    print(
        "TF/TR phylogeny pipeline finished."
    )

    print(
        f"Output: {output_dir}"
    )

    print(
        "=========================================="
    )


if __name__ == "__main__":
    main()
