#!/usr/bin/env sh
# First run creates a private Python environment, later runs just start ChessBoy.
cd "$(dirname "$0")" || exit 1
if [ ! -x .venv/bin/python ]; then
    echo "Setting up ChessBoy for the first time..."
    python3 -m venv .venv && .venv/bin/python -m pip install --upgrade pip &&
        .venv/bin/python -m pip install -r requirements.txt || exit 1
fi
exec .venv/bin/python -m chessboy "$@"
