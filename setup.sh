#!/bin/bash
set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null; then
    echo "autopublish needs Python 3.9 or newer. You can get it from https://www.python.org/downloads/" >&2
    exit 1
fi

if [ ! -d "venv" ]; then
    echo "Creating virtual environment..."
    python3 -m venv venv
fi

echo "Installing dependencies..."
venv/bin/pip install -q --disable-pip-version-check -r requirements.txt

echo "Done. Next:"
echo "  source venv/bin/activate"
if [ -f config.yaml ]; then
    echo "  python -m autopublish check"
else
    echo "  python -m autopublish init"
fi
