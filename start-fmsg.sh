#!/bin/sh
set -eu
APP_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
cd "$APP_DIR"
PYTHON="$APP_DIR/.venv/bin/python"

if [ ! -x "$PYTHON" ]; then
    if ! command -v python3 >/dev/null 2>&1 || ! python3 -c 'import sys; assert sys.version_info >= (3, 9)' >/dev/null 2>&1; then
        echo 'Python 3.9 or newer is required. Install it and run this script again.' >&2
        exit 1
    fi
    echo 'Creating a local Python environment...'
    if ! python3 -m venv "$APP_DIR/.venv"; then
        echo 'Could not create .venv. Install Python venv support and try again.' >&2
        exit 1
    fi
fi

if ! "$PYTHON" -c "import sys; from importlib.metadata import version; assert sys.version_info >= (3, 9) and version('textual') == '8.2.8'" >/dev/null 2>&1; then
    echo 'Installing the terminal UI dependencies in .venv...'
    if ! "$PYTHON" -m pip install -r "$APP_DIR/requirements.txt"; then
        echo 'Dependency installation failed. Check your internet connection and that .venv has pip, then try again.' >&2
        exit 1
    fi
fi
exec "$PYTHON" "$APP_DIR/fmsg_client.py" "$@"
