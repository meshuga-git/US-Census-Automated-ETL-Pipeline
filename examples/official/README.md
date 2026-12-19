# Official source snapshots

This directory contains original Census response bytes retrieved during the
M1 and M2 verification work. `PROVENANCE.json` records each source URL, retrieval
time, byte count, SHA-256, and available response headers. These files contain
public official data or metadata; they are not synthetic fixtures.

The M2 offline `sample` command uses the 2024 ACS 1-year B01003 table, the
matching ACS 1-year group metadata, and `Geos20241YR.txt`. Those three files and
their provenance are also packaged under `src/census_etl/resources/official`
so the example works after a conventional wheel installation.

The separate 2024 ACS 5-year group metadata and 2009 ACS 5-year B15002 metadata
support historical metadata tests. They are not used as definitions for the
2024 ACS 1-year sample.

The original bulk table contains all its published geographies. M2 preserves
that file and filters Alameda, Los Angeles, and Houston into the three-row
population example. Other bundled tests use the national total to verify the
controlled-MOE sentinel. The six-topic, two-year representative processed
selection is documented separately under `examples/processed`.

Run the sample with:

```sh
python -m census_etl sample --output output/official-sample
python -m census_etl verify-analytics --output output/official-sample
```

Use the project's Python executable. This replay requires installed runtime
dependencies but does not need a Census key or network access. Its provenance
uses `evidence_type = live` for authentic data and
`source_mode = bundled_official` for local replay. Original retrieval times are
retained; a replay does not check whether the live source has since changed.
