# Representative processed data

This directory contains a complete portable output from the M2 live bulk
verification. It contains **52 authentic ACS observations** for Houston and
Los Angeles across the 2023 and 2024 ACS 1-year products. The selected fields
cover population, households, income, age, education, and housing.

The sources are the 24 official tables listed in
`../bulk-six-topics.toml`, with matching group metadata and geographic labels.
Original bytes, request history, source manifests, transformation journals,
database generations, and exports are preserved together. Source responses
were retrieved on December 19, 2026. Read the source references for each exact
URL, retrieval timestamp, content hash, and local byte revision.

## Verify the saved output

From the project root, use the project environment's Python executable:

```sh
python -m census_etl verify --output examples/processed
python -m census_etl verify-analytics --output examples/processed
python -m census_etl query --output examples/processed --sql "SELECT geography_name, release_year, variable_id, estimate, moe FROM observations ORDER BY release_year, geoid, variable_id"
```

`analytics/current.json` identifies the current complete generation. Its
directory contains `census.duckdb`, `observations.parquet`, `observations.csv`,
`quality.json`, `schema.json`, `source-manifest.json`, and the file manifest.
Paths inside the saved run configurations and original verification reports
describe the environment in which they were created. Use the relative current
pointer and the commands above after moving the package.

The first successful generation contains 26 observations for 2023. The second
adds 26 observations for 2024 while retaining the first year's 26 unchanged
records. A repeated complete acquisition reused the second generation.
All 104 estimate/MOE scalars in the current generation were independently
compared with the original downloaded fields; CSV, Parquet, and DuckDB values
and types also matched exactly.

An earlier transformation attempt requested Alameda's 2023 B15003 rows, which
were absent from that detailed table. That failed attempt is retained in the
journal as failure evidence. It published no incomplete snapshot. The complete
selection was then configured for Houston and Los Angeles. The separate
three-city bundled population sample includes Alameda because its population
row is present.

## Reproduce the live example

Run the supplied configuration to acquire a separate output:

```sh
python -m census_etl run --config examples/bulk-six-topics.toml
python -m census_etl verify-analytics --output output/bulk-six-topics
```

This requests public official files and needs network access but no Census API
key. Use a separate output folder when running the opt-in verification script,
which checks the expected initial load, extension, and unchanged repeat.
The default Pytest suite remains offline.

See [Verification](../../docs/VERIFICATION.md) and
[Normalization](../../docs/NORMALIZATION.md) for statistical and verification
limits. These source years are explicit reproducible examples; they are not a
claim that 2024 is the latest available release.
