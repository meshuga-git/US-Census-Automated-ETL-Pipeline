#!/bin/sh
# Runs offline acceptance and returns its actual process exit status.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"

if [ ! -x .venv/bin/python ]; then
    echo 'The private environment is missing. Run sh setup.sh first.' >&2
    exit 1
fi

printf '%s\n' 'CensusETL M3 - offline acceptance check' \
    'This check uses synthetic fixtures and original bundled Census data.' \
    'It does not contact Census services or download packages.'
.venv/bin/python -m census_etl accept --output output/acceptance
printf '%s\n' 'Offline acceptance passed. Read output/acceptance/acceptance-report.md.' \
    'Live API and target selection checks have separate reported statuses.'
