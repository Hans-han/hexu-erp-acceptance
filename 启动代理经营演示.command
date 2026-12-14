#!/bin/sh
set -eu
cd "$(dirname "$0")"
exec python3 -B qa/agency_demo.py --port 0 --open
