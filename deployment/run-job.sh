#!/bin/sh
# Runs a configured, noninteractive ETL job using the project's private Python.
set -eu
project_dir=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$project_dir"

if [ ! -x .venv/bin/python ]; then
    echo 'The private environment is missing. Run sh setup.sh first.' >&2
    exit 1
fi
if [ "$#" -lt 1 ]; then
    echo 'Usage: sh deployment/run-job.sh CONFIGURATION [--refresh]' >&2
    exit 2
fi
configuration=$1
shift
exec .venv/bin/python -m census_etl job --config "$configuration" "$@"
