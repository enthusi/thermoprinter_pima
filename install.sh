#!/bin/sh
set -eu
cd "$(dirname "$0")"
python=${PYTHON:-python3.12}
"$python" -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
chmod +x pima.py kanji.py misfin.py woche.py
