"""GMT (Gene Matrix Transpose) generation for GO and KEGG enrichment analysis.

Generates GMT files from MySQL annotation data, cached per genome.
Format: GO_KEGG_ID\tDescription\tGene1,Gene2,...
Used by gseapy for ORA and GSEA enrichment analysis.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections import defaultdict
from datetime import datetime
from typing import Any, Dict, List, Optional, Set, Tuple

from django.db import connection

from CottonOGD.models import GeneMaster, GoTerm, gene_go, KOTerm, gene_kegg, MetabolicPathway, Category


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(
    __file__.replace('CottonOGD', 'CottonOGD')  # noqa
)))

# Data directory for cached GMT files
GMT_DIR = os.path.join(BASE_DIR, 'data', 'gmt')
GMT_VERSION_FILE = os.path.join(GMT_DIR, '.version.json')

# Ensure GMT directory exists
os.makedirs(GMT_DIR, exist_ok=True)


# ---------------------------------------------------------------------------
# GMT Core Data Structures
# ---------------------------------------------------------------------------

GMTLine = Tuple[str, str, str]  # (go_id/ko_id, description, gene_list_as_string)


# ---------------------------------------------------------------------------
# GMT Generation from MySQL
# ---------------------------------------------------------------------------

def generate_go_gmt(genome: Optional[str] = None) -> Dict[str, List[GMTLine]]:
    """Generate GMT lines for GO terms (BP, MF, CC).

    Args:
        genome: Optional genome name. If None, generates for all genomes.

    Returns:
        Dict mapping namespace ('BP', 'MF', 'CC') to list of (id, name, genes) tuples.
    """
    namespace_to_short = {
        'biological_process': 'BP',
        'molecular_function': 'MF',
        'cellular_component': 'CC',
    }

    result = {'BP': [], 'MF': [], 'CC': []}

    # Build genome filter
    genome_filter = ''
    if genome:
        # Find genome ID by name
        try:
            species = GeneMaster.objects.using(connection.alias or 'default') \
                .filter(genome__name=genome) \
                .values_list('genome_id', flat=True)[:1]
            if species:
                genome_filter = f"AND gg.id_id IN (SELECT id FROM genemaster WHERE genome_id IN ({','.join(['%s']*len(species))}))"
                # Simpler: just filter by genome name in the query
        except Exception:
            pass

    # Query gene_go joined with GoTerm for each namespace
    for ns_key, ns_short in namespace_to_short.items():
        go_ids = GoTerm.objects.using(connection.alias or 'default') \
            .filter(namespace=ns_key, is_obsolete=False) \
            .values_list('id', flat=True)

        if not go_ids:
            continue

        # Get all gene associations for these GO terms
        # gene_go: id_id -> GeneMaster, go_id_id -> GoTerm
        go_gene_map = defaultdict(set)  # go_id -> set of geneids

        with connection.cursor() as cursor:
            # Build query to get gene -> GO term mappings
            placeholders = ','.join(['%s'] * len(go_ids)) if go_ids else '0'
            cursor.execute(f"""
                SELECT gg.id_id, ga.geneid
                FROM gene_go gg
                JOIN genemaster ga ON gg.id_id = ga.id
                WHERE gg.go_id_id IN ({placeholders})
                  AND gg.go_id_id IS NOT NULL
            """, list(go_ids) if go_ids else [])

            for row in cursor.fetchall():
                gene_db_id, geneid = row
                if geneid:
                    go_gene_map[gene_db_id].add(str(geneid))

        # Actually, we need go_id -> gene mapping, let me redo this
        # Get go_id -> geneid mapping
        go_to_genes = defaultdict(set)

        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT gg.go_id_id, gg.id_id
                FROM gene_go gg
                WHERE gg.go_id_id IN ({placeholders})
                  AND gg.go_id_id IS NOT NULL
            """.format(placeholders=placeholders if go_ids else '0'),
                list(go_ids) if go_ids else [])

            for row in cursor.fetchall():
                go_id_db, gene_db_id = row
                if go_id_db and gene_db_id:
                    # Get the actual GO ID
                    try:
                        go_term = GoTerm.objects.using(connection.alias or 'default') \
                            .get(id=go_id_db)
                        go_to_genes[str(go_term.id)].add(str(gene_db_id))
                    except Exception:
                        go_to_genes[str(go_id_db)].add(str(gene_db_id))

        # Now build GMT lines: for each GO term, list all genes associated
        # But we want: GO_ID -> Name -> all genes that have this GO term
        # We need reverse: for each GO term, which genes have it

        # Get all gene IDs that appear in the associations
        all_gene_ids = set()
        for gene_set in go_to_genes.values():
            all_gene_ids.update(gene_set)

        # Get geneid -> geneid mapping
        gene_id_map = {}
        if all_gene_ids:
            with connection.cursor() as cursor:
                cursor.execute("""
                    SELECT id, geneid FROM genemaster
                    WHERE id IN ({placeholders})
                """.format(placeholders=','.join(['%s'] * len(all_gene_ids))),
                    list(all_gene_ids))
                for row in cursor.fetchall():
                    gene_id_map[row[0]] = row[1]

        # Build GMT lines: each GO term -> (GO_ID, Name, comma-separated genes)
        for go_id in go_ids:
            try:
                go_term = GoTerm.objects.using(connection.alias or 'default') \
                    .get(id=go_id)
                go_ns_short = namespace_to_short.get(go_term.namespace, 'Unknown')
                go_name = go_term.name

                # Get genes with this GO term
                genes_with_go = go_to_genes.get(str(go_id), set())

                # Convert gene DB IDs to gene symbols
                gene_symbols = []
                for db_id in genes_with_go:
                    if db_id in gene_id_map:
                        gene_symbols.append(gene_id_map[db_id])

                # Only add if there are genes associated
                if gene_symbols:
                    genes_str = ','.join(sorted(set(gene_symbols)))
                    result[go_ns_short].append((str(go_id), go_name, genes_str))
            except Exception:
                # GO term might be obsolete or not found
                continue

    return result


def generate_kegg_gmt(genome: Optional[str] = None) -> Dict[str, List[GMTLine]]:
    """Generate GMT lines for KEGG pathways and KO terms.

    Args:
        genome: Optional genome name. If None, generates for all genomes.

    Returns:
        Dict mapping pathway type to list of (ko_id, pathway_name, genes) tuples.
    """
    result = {
        'pathway': [],  # KEGG pathway entries
        'ko': [],  # KO term entries
    }

    # Get all KO terms
    ko_terms = KOTerm.objects.using(connection.alias or 'default').all()

    # Build KO -> gene mapping from gene_kegg
    ko_to_genes = defaultdict(set)

    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT gk.id_id, k.ko_id
            FROM gene_kegg gk
            JOIN ko_term k ON gk.kegg_id_id = k.ko_id
            WHERE gk.kegg_id_id IS NOT NULL
        """)

        for row in cursor.fetchall():
            gene_db_id, ko_id = row
            if gene_db_id and ko_id:
                ko_to_genes[str(ko_id)].add(str(gene_db_id))

    # Get gene ID mapping
    gene_id_map = {}
    with connection.cursor() as cursor:
        cursor.execute("SELECT id, geneid FROM genemaster")
        for row in cursor.fetchall():
            gene_id_map[row[0]] = row[1]

    # Build KO GMT lines
    for ko_term in ko_terms:
        ko_id = ko_term.ko_id
        ko_name = ko_term.name or ko_id

        genes_with_ko = ko_to_genes.get(ko_id, set())
        gene_symbols = []
        for db_id in genes_with_ko:
            if db_id in gene_id_map:
                gene_symbols.append(gene_id_map[db_id])

        if gene_symbols:
            genes_str = ','.join(sorted(set(gene_symbols)))
            result['ko'].append((ko_id, ko_name, genes_str))

    # Build pathway GMT lines from MetabolicPathway + PathwayEnzyme
    # Get all pathways
    pathways = MetabolicPathway.objects.using(connection.alias or 'default').all()

    # Get KO -> pathway mapping from PathwayEnzyme
    ko_to_pathways = defaultdict(set)  # ko_id -> set of pathway_ids
    pathway_to_genes = defaultdict(set)  # pathway_id -> set of gene IDs

    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT pe.pathway_id, pe.enzyme_id
            FROM pathway_enzyme pe
        """)

        for row in cursor.fetchall():
            pathway_id, enzyme_id = row
            if pathway_id and enzyme_id:
                ko_to_pathways[str(enzyme_id)].add(str(pathway_id))

    # Now get genes per pathway via KO
    for pathway in pathways:
        pathway_id = pathway.pathway_id
        pathway_name = pathway.name or pathway_id

        # Get all KO IDs for this pathway via PathwayEnzyme
        # Then get genes for those KOs
        genes_in_pathway = set()

        # Get pathway KO IDs
        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT DISTINCT pe.enzyme_id
                FROM pathway_enzyme pe
                WHERE pe.pathway_id = %s
            """, [pathway_id])

            pathway_ko_ids = [row[0] for row in cursor.fetchall()]

        for ko_id in pathway_ko_ids:
            genes_with_ko = ko_to_genes.get(ko_id, set())
            for db_id in genes_with_ko:
                if db_id in gene_id_map:
                    genes_in_pathway.add(gene_id_map[db_id])

        if genes_in_pathway:
            gene_symbols = sorted(set(
                gene_id_map.get(db_id, str(db_id)) for db_id in genes_in_pathway
            ))
            genes_str = ','.join(gene_symbols)
            result['pathway'].append((pathway_id, pathway_name, genes_str))

    return result


# ---------------------------------------------------------------------------
# GMT Caching and Versioning
# ---------------------------------------------------------------------------

def get_gmt_version() -> Dict[str, any]:
    """Get GMT cache version information.

    Returns:
        Dict with version hash and timestamp.
    """
    if os.path.exists(GMT_VERSION_FILE):
        try:
            with open(GMT_VERSION_FILE, 'r') as f:
                return json.load(f)
        except (json.JSONDecodeError, IOError):
            pass
    return {'hash': '', 'timestamp': None, 'generated': None}


def save_gmt_version(version_data: Dict[str, any]) -> None:
    """Save GMT cache version information.

    Args:
        version_data: Dict with version hash and timestamp.
    """
    with open(GMT_VERSION_FILE, 'w') as f:
        json.dump(version_data, f, indent=2)


def get_gmt_for_genome(genome: str, force_regenerate: bool = False) -> Optional[Dict[str, Any]]:
    """Get cached GMT data for a specific genome.

    Args:
        genome: Genome name.
        force_regenerate: If True, regenerate even if cache exists.

    Returns:
        Dict with GO and KEGG GMT data, or None if not available.
    """
    # Check cache
    cache_file = os.path.join(GMT_DIR, f'{genome}.json')
    version = get_gmt_version()

    if not force_regenerate and os.path.exists(cache_file):
        try:
            with open(cache_file, 'r') as f:
                cache_data = json.load(f)
            # Verify version is still valid
            if cache_data.get('version_hash') == version.get('hash'):
                return cache_data
        except (json.JSONDecodeError, IOError):
            pass

    # Generate fresh data
    from CottonOGD.server.annotations.go import generate_go_gmt
    from CottonOGD.server.annotations.kegg import generate_kegg_gmt

    go_data = generate_go_gmt(genome)
    kegg_data = generate_kegg_gmt(genome)

    cache_data = {
        'go_bp': go_data.get('BP', []),
        'go_mf': go_data.get('MF', []),
        'go_cc': go_data.get('CC', []),
        'kegg_pathway': kegg_data.get('pathway', []),
        'kegg_ko': kegg_data.get('ko', []),
        'genome': genome,
        'generated_at': datetime.now().isoformat(),
        'version_hash': version.get('hash', ''),
    }

    # Save to cache
    try:
        with open(cache_file, 'w') as f:
            json.dump(cache_data, f, indent=2)
    except IOError:
        pass

    return cache_data


def list_available_genomes() -> List[str]:
    """List genomes that have cached GMT data.

    Returns:
        List of genome names.
    """
    genomes = []
    if os.path.exists(GMT_DIR):
        for fname in os.listdir(GMT_DIR):
            if fname.endswith('.json') and fname != '.version.json':
                genomes.append(fname.replace('.json', ''))
    return sorted(genomes)


# ---------------------------------------------------------------------------
# GMT to Gene Sets Conversion (for gseapy)
# ---------------------------------------------------------------------------

def gmt_to_gene_sets(gmt_data: Dict[str, Any]) -> Dict[str, Set[str]]:
    """Convert cached GMT data to gene sets dict for gseapy.

    Args:
        gmt_data: GMT data dict from get_gmt_for_genome().

    Returns:
        Dict mapping term ID to set of gene symbols.
    """
    gene_sets = {}

    # GO terms
    for namespace in ['BP', 'MF', 'CC']:
        gmt_key = f'go_{namespace}'
        if gmt_key in gmt_data:
            for go_id, go_name, genes_str in gmt_data[gmt_key]:
                if genes_str:
                    gene_sets[go_id] = set(gene_str.split(',') for gene_str in [genes_str])[0]

    # KEGG pathways
    for gmt_key in ['kegg_pathway', 'kegg_ko']:
        if gmt_key in gmt_data:
            for ko_id, ko_name, genes_str in gmt_data[gmt_key]:
                if genes_str:
                    # Use KO ID or pathway ID as the key
                    gene_sets[ko_id] = set(gene_str.split(','))

    return gene_sets


def gmt_to_gene_sets_ranked(gmt_data: Dict[str, Any],
                           ranked_genes: Dict[str, float]) -> Dict[str, Set[str]]:
    """Convert GMT data and ranked genes to gene sets for GSEA.

    Args:
        gmt_data: GMT data dict.
        ranked_genes: Dict mapping gene symbol to ranking score (e.g., log2FC).

    Returns:
        Dict mapping term ID to set of gene symbols found in ranked list.
    """
    gene_sets = gmt_to_gene_sets(gmt_data)

    # Filter to only genes that appear in the ranked list
    filtered_sets = {}
    for term_id, genes in gene_sets.items():
        # Only keep genes that are in the ranked list
        intersected = genes.intersection(set(ranked_genes.keys()))
        if intersected:
            filtered_sets[term_id] = intersected

    return filtered_sets


# ---------------------------------------------------------------------------
# Enrichment Result Processing
# ---------------------------------------------------------------------------

def process_gseapy_results(results_df, gene_sets: Dict[str, Set[str]]) -> List[Dict[str, any]]:
    """Process gseapy results DataFrame into standardized output format.

    Args:
        results_df: gseapy results DataFrame.
        gene_sets: Original gene sets dict for gene lookup.

    Returns:
        List of enrichment result dicts with standardized fields.
    """
    if results_df is None or results_df.empty:
        return []

    results = []
    for _, row in results_df.iterrows():
        term_id = str(row.get('Term', '')).strip()
        if not term_id:
            continue

        # Get p-value and adjusted p-value
        p_value = float(row.get('P-value', 1.0))
        adj_p_value = float(row.get('Adjusted P-value', p_value))

        # Get overlap
        overlap_str = str(row.get('Overlap', '0/0'))
        overlap_genes = []
        # Parse gene list from overlap string or Genes column
        genes_col = str(row.get('Genes', '')).strip()
        if genes_col:
            overlap_genes = [g.strip() for g in genes_col.split(';') if g.strip()]

        # Get gene ratio
        gene_ratio = overlap_str  # 'k/N' format

        # Get fold enrichment / rich factor
        rich_factor = float(row.get('Odds Ratio', 0) or 0)
        fold_enrichment = rich_factor

        # Determine GO type or pathway category
        go_type = ''
        if term_id.startswith('GO:'):
            go_type = term_id[3:]  # Remove GO: prefix

        # Get description
        description = term_id
        # Try to get name from gene sets
        if term_id in gene_sets:
            # Could look up description, but we'll use the term ID
            pass

        result = {
            'go_id' if term_id.startswith('GO:') else 'pathway_id': term_id,
            'description': {
                'name': description,
                'definition': '',
            },
            'gene_ratio': gene_ratio,
            'bg_ratio': '',
            'rich_factor': rich_factor,
            'fold_enrichment': fold_enrichment,
            'p_value': p_value,
            'corrected_p_value': adj_p_value,
            'gene_count': len(overlap_genes),
            'genes': overlap_genes,
        }

        # Add GSEA-specific fields if applicable
        if 'NES' in row:
            result['nes'] = float(row.get('NES', 0))
        if 'ES' in row:
            result['es'] = float(row.get('ES', 0))
        if 'FDR' in row:
            result['fdr'] = float(row.get('FDR', 1.0))

        results.append(result)

    return results


# ---------------------------------------------------------------------------
# Main exports
# ---------------------------------------------------------------------------

__all__ = [
    'generate_go_gmt',
    'generate_kegg_gmt',
    'get_gmt_for_genome',
    'list_available_genomes',
    'get_gmt_version',
    'save_gmt_version',
    'gmt_to_gene_sets',
    'gmt_to_gene_sets_ranked',
    'process_gseapy_results',
]