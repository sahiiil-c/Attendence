#!/usr/bin/env bash
# Auto annotation - one click run for Mac / Linux:   bash run_mac_linux.sh
cd "$(dirname "$0")"
[ -d .venv ] || python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python auto_annotate.py "$@"
