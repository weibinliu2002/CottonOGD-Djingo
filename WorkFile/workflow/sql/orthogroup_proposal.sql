-- ---------------------------------------------------------------------------
-- OrthoFinder orthogroup schema -- PROPOSAL ONLY, NOT A DJANGO MIGRATION
--
-- Status: not included in backend/CottonOGD/models.py and not executed.
-- `db_upload.py` currently has no orthogroup writer; when these tables are
-- absent it records "orthogroup mapping reserved, table missing, skipped".
--
-- Before adopting:
--   1. add equivalent models to backend/CottonOGD/models.py;
--   2. generate a real migration with `manage.py makemigrations`;
--   3. review the SQL and obtain approval before `migrate`.
--
-- Runtime for the future incremental flow:
--   core species : orthofinder -f <dir> ...
--   new species  : orthofinder --assign <new_dir> --core <core_results>
-- (`-op` only prepares input files and must not be used to append species.)
-- ---------------------------------------------------------------------------

CREATE TABLE `orthogroup` (
    `id`            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `orthogroup_id` VARCHAR(50)     NOT NULL COMMENT 'OrthoFinder OG id, e.g. OG0000001',
    `run_id`        VARCHAR(100)    NOT NULL COMMENT 'e.g. Results_Oct27 / core run name',
    `species_count` INT UNSIGNED    NOT NULL DEFAULT 0,
    `gene_count`    INT UNSIGNED    NOT NULL DEFAULT 0,
    `created_at`    DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    UNIQUE KEY `uq_orthogroup_run` (`orthogroup_id`, `run_id`),
    KEY `idx_orthogroup_run` (`run_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
  COMMENT='Cross-species orthogroups (proposal)';

CREATE TABLE `species_orthogroup` (
    `id`            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `species_id`    VARCHAR(255)    NOT NULL COMMENT 'species.name',
    `orthogroup_id` VARCHAR(50)     NOT NULL,
    `run_id`        VARCHAR(100)    NOT NULL,
    `gene_count`    INT UNSIGNED    NOT NULL DEFAULT 0,
    `created_at`    DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    UNIQUE KEY `uq_species_orthogroup` (`species_id`, `orthogroup_id`, `run_id`),
    KEY `idx_species_orthogroup_og` (`orthogroup_id`, `run_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
  COMMENT='Per-species orthogroup membership (proposal)';

CREATE TABLE `gene_orthogroup` (
    `id`            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `gene_id`       BIGINT UNSIGNED NOT NULL COMMENT 'genemaster.id (NOT transcriptmaster.id)',
    `orthogroup_id` VARCHAR(50)     NOT NULL,
    `run_id`        VARCHAR(100)    NOT NULL,
    `created_at`    DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    UNIQUE KEY `uq_gene_orthogroup` (`gene_id`, `orthogroup_id`, `run_id`),
    KEY `idx_gene_orthogroup_og` (`orthogroup_id`, `run_id`),
    KEY `idx_gene_orthogroup_gene` (`gene_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
  COMMENT='Gene-level orthogroup mapping (proposal)';

-- Notes:
-- * No hard foreign keys to genemaster/species are declared, matching the
--   existing large-table import style and avoiding long metadata locks.
-- * The uploader should resolve gene ids through genemaster.id, exactly like
--   gene_go / gene_kegg / gene_annotation.
-- * Incremental runs append with the same run_id only after the OrthoFinder
--   core results have been extended by --assign; reruns upsert by the unique
--   keys above.