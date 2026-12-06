-- Upgrade an existing Genshin Build Advisor v2 database to the actual GenshinDB file schema.
-- Safe to run more than once. No catalog rows are deleted.

ALTER TABLE characters ADD COLUMN IF NOT EXISTS source_id BIGINT;
ALTER TABLE characters ADD COLUMN IF NOT EXISTS source_file TEXT;
ALTER TABLE characters ADD COLUMN IF NOT EXISTS title TEXT;
ALTER TABLE characters ADD COLUMN IF NOT EXISTS element_code TEXT;
ALTER TABLE characters ADD COLUMN IF NOT EXISTS weapon_type_code TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS uq_characters_source_id ON characters (source_id) WHERE source_id IS NOT NULL;

ALTER TABLE artifacts ADD COLUMN IF NOT EXISTS source_id BIGINT;
ALTER TABLE artifacts ADD COLUMN IF NOT EXISTS source_file TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS uq_artifacts_source_id ON artifacts (source_id) WHERE source_id IS NOT NULL;

ALTER TABLE artifact_rarities DROP CONSTRAINT IF EXISTS artifact_rarities_rarity_check;
ALTER TABLE artifact_rarities DROP CONSTRAINT IF EXISTS ck_artifact_rarities_1_5;
ALTER TABLE artifact_rarities ADD CONSTRAINT ck_artifact_rarities_1_5 CHECK (rarity BETWEEN 1 AND 5);

ALTER TABLE weapons ADD COLUMN IF NOT EXISTS source_id BIGINT;
ALTER TABLE weapons ADD COLUMN IF NOT EXISTS source_file TEXT;
ALTER TABLE weapons ADD COLUMN IF NOT EXISTS weapon_type_code TEXT;
ALTER TABLE weapons ADD COLUMN IF NOT EXISTS effect_template_raw TEXT;
ALTER TABLE weapons ADD COLUMN IF NOT EXISTS description TEXT;
ALTER TABLE weapons ADD COLUMN IF NOT EXISTS description_raw TEXT;
ALTER TABLE weapons ADD COLUMN IF NOT EXISTS base_attack_value DOUBLE PRECISION;
ALTER TABLE weapons ADD COLUMN IF NOT EXISTS main_stat_type TEXT;
ALTER TABLE weapons ADD COLUMN IF NOT EXISTS base_stat_text TEXT;
ALTER TABLE weapons ADD COLUMN IF NOT EXISTS refinements JSONB NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE weapons DROP CONSTRAINT IF EXISTS uq_weapons_name;
DROP INDEX IF EXISTS uq_weapons_name_ci;
CREATE UNIQUE INDEX IF NOT EXISTS uq_weapons_source_id ON weapons (source_id) WHERE source_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_weapons_name_alias_ci
    ON weapons (LOWER(name), COALESCE(LOWER(dupe_alias), ''));
