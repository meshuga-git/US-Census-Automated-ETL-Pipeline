#!/bin/sh
# Starts explicit live acceptance; the Python helper prompts locally for inputs.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"

if [ ! -x .venv/bin/python ]; then
    echo 'The private environment is missing. Run sh setup.sh first.' >&2
    exit 1
fi

exec .venv/bin/python deployment/accept_live.py "$@"
