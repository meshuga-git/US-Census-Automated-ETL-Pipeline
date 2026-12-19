#!/bin/sh
# Opens CensusETL's interactive menu in the local environment.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"

if [ ! -x .venv/bin/python ]; then
    echo "The project environment is missing. Run sh setup.sh first." >&2
    exit 1
fi

exec .venv/bin/python -m census_etl menu
