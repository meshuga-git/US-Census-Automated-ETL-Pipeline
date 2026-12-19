-- Execute each SELECT separately with census-etl query --output ... --sql ... .
-- Inspect product, reporting period, status, and geography vintage before
-- comparing values. Codes alone do not establish constant geographic boundaries.

-- Inspect published observations and their precision/status fields.
SELECT
    geography_name,
    geoid,
    dataset,
    release_year,
    period_start_year,
    period_end_year,
    variable_id,
    estimate,
    moe,
    estimate_status,
    moe_status
FROM observations
ORDER BY geography_name, dataset, release_year, variable_id;

-- Inspect ACS five-year population releases, preserving overlapping periods.
SELECT
    geography_name,
    geography_reference_year,
    period_start_year,
    period_end_year,
    estimate,
    moe,
    moe_confidence_level
FROM observations
WHERE dataset = 'acs/acs5'
  AND variable_id = 'B01003_001E'
ORDER BY geoid, release_year;

-- Find values that need status-aware interpretation.
SELECT
    geography_name,
    dataset,
    release_year,
    variable_id,
    estimate_status,
    moe_status,
    raw_estimate,
    raw_moe,
    bound_value,
    bound_direction,
    quality_flags_json
FROM observations
WHERE estimate_status <> 'valid' OR moe_status <> 'valid'
ORDER BY dataset, release_year, geoid, variable_id;

-- Audit semantic versions and deletion events for all observation identities.
SELECT
    geoid,
    dataset,
    release_year,
    variable_id,
    revision,
    change_type,
    estimate,
    moe,
    generation_id,
    changed_at
FROM observation_history
ORDER BY observation_id, revision;

-- Review successful generations and the size of each snapshot change.
SELECT
    generation_id,
    source_run_id,
    published_at,
    row_count,
    inserted_count,
    updated_count,
    deleted_count,
    unchanged_count
FROM etl_runs
ORDER BY published_at, generation_id;
