-- ---------------------------------------------------------------------------
-- 0055_add_interproscan_source
--
-- Django generates this migration as a RunPython data migration, so
-- `sqlmigrate` can only print "Raw Python operation". The equivalent SQL is
-- spelled out below for review. Do NOT execute until migrations are approved.
--
-- The operation is idempotent and mirrors:
--   AnnotationSource.objects.get_or_create(
--       name="interproscan",
--       defaults={"description": "InterProScan signatures without a mapped "
--                                "member database"})
-- ---------------------------------------------------------------------------

INSERT INTO `annotation_source` (`name`, `description`)
SELECT 'interproscan',
       'InterProScan signatures without a mapped member database'
FROM DUAL
WHERE NOT EXISTS (
    SELECT 1 FROM `annotation_source` WHERE `name` = 'interproscan'
);

-- Reverse migration intentionally keeps the row because existing
-- `annotation_detail.source_id` values may reference it.