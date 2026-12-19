#!/bin/sh
# Creates a local environment without changing the system Python installation.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"

for candidate in python3.11 python3 python; do
    if command -v "$candidate" >/dev/null 2>&1 &&
       "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1; then
        exec "$candidate" scripts/setup.py "$@"
    fi
done

echo "Python 3.11 or newer was not found." >&2
echo "Run your Python executable with scripts/setup.py. See docs/INSTALLATION.md." >&2
exit 1
