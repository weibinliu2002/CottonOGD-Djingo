--
-- Add field annotation_version to species_info
--
ALTER TABLE `species` ADD COLUMN `annotation_version` varchar(100) NULL;
--
-- Add field assembly_version to species_info
--
ALTER TABLE `species` ADD COLUMN `assembly_version` varchar(100) NULL;
--
-- Add field common_name to species_info
--
ALTER TABLE `species` ADD COLUMN `common_name` varchar(255) NULL;
--
-- Add field submitter to species_info
--
ALTER TABLE `species` ADD COLUMN `submitter` varchar(255) NULL;
--
-- Create model SpeciesLiterature
--
CREATE TABLE `species_literature` (`id` bigint AUTO_INCREMENT NOT NULL PRIMARY KEY, `title` longtext NOT NULL, `authors` longtext NULL, `journal` varchar(255) NULL, `year` integer NULL, `doi` varchar(255) NULL, `url` longtext NULL, `order` integer NOT NULL, `created_at` datetime(6) NOT NULL, `species_id` varchar(255) NOT NULL);
--
-- Create model SpeciesQC
--
CREATE TABLE `species_qc` (`id` bigint AUTO_INCREMENT NOT NULL PRIMARY KEY, `annotation_version` varchar(100) NOT NULL, `genome_size` bigint NULL, `lai` numeric(8, 4) NULL, `busco_complete` integer NULL, `busco_single` integer NULL, `busco_duplicated` integer NULL, `busco_fragmented` integer NULL, `busco_missing` integer NULL, `busco_total` integer NULL, `busco_lineage` varchar(100) NULL, `busco_fraction` double precision NULL, `te_content_pct` double precision NULL, `ltr_count` integer NULL, `intact_ltr_count` integer NULL, `qc_json` json NULL, `created_at` datetime(6) NOT NULL, `species_id` varchar(255) NOT NULL, CONSTRAINT `species_qc_version` UNIQUE (`species_id`, `annotation_version`));
--
-- Create model SpeciesUploadState
--
CREATE TABLE `species_upload_state` (`id` bigint AUTO_INCREMENT NOT NULL PRIMARY KEY, `annotation_version` varchar(100) NOT NULL, `genome_sha256` varchar(64) NULL, `gff_sha256` varchar(64) NULL, `status` varchar(20) NOT NULL, `conflict_policy` varchar(20) NOT NULL, `upload_report` json NULL, `uploader` varchar(100) NULL, `uploaded_at` datetime(6) NULL, `updated_at` datetime(6) NOT NULL, `species_id` varchar(255) NOT NULL, CONSTRAINT `species_upload_version` UNIQUE (`species_id`, `annotation_version`));
ALTER TABLE `species_literature` ADD CONSTRAINT `species_literature_species_id_6a21e1b2_fk_species_name` FOREIGN KEY (`species_id`) REFERENCES `species` (`name`);
CREATE INDEX `species_lit_species_637961_idx` ON `species_literature` (`species_id`);
ALTER TABLE `species_qc` ADD CONSTRAINT `species_qc_species_id_3cdeb261_fk_species_name` FOREIGN KEY (`species_id`) REFERENCES `species` (`name`);
CREATE INDEX `species_qc_species_6c2998_idx` ON `species_qc` (`species_id`);
ALTER TABLE `species_upload_state` ADD CONSTRAINT `species_upload_state_species_id_030b7339_fk_species_name` FOREIGN KEY (`species_id`) REFERENCES `species` (`name`);
CREATE INDEX `species_upl_species_f33945_idx` ON `species_upload_state` (`species_id`);
