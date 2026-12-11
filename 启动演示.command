#!/bin/sh
# macOS / Linux local demonstration, isolated from production.
set -eu
cd "$(dirname "$0")"
export ERP_DEMO=1
export ERP_SECURE_COOKIE=0
export ERP_DB="$PWD/data/demo.sqlite3"
export PYTHONDONTWRITEBYTECODE=1
unset ERP_FEED_DIR ERP_FEISHU_WEBHOOK ERP_FEISHU_SECRET ERP_ADMIN_PASSWORD
exec python3 demo.py
