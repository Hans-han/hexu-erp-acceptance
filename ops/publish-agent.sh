#!/bin/bash
# Run as the collector, with the report directory setgid to the web reader group.
set -euo pipefail
umask 077
dir=/var/lib/hexu-agent-reports
dest=$dir/daily.json
file=$(mktemp "$dir/.daily.XXXXXXXX")
trap 'unlink "$file" 2>/dev/null || true' EXIT
python3 -B agent_feed.py >"$file"
python3 -B - "$file" "$dest" <<'PY'
import json, os, sys
from pathlib import Path
new, current = map(Path, sys.argv[1:])
report = json.loads(new.read_bytes())
days = report['days']
if not days or not all(days.values()):
    sys.exit('Missing account observations')
if current.exists():
    previous = json.loads(current.read_bytes())
    if previous.get('agent_id', report['agent_id']) != report['agent_id']:
        sys.exit('Daily report agent changed')
    old = previous['days']
    if not old.keys() <= days.keys():
        sys.exit('Daily report coverage would shrink')
    if report == previous:
        print('Daily reports up to date', max(days))
        sys.exit(0)
os.chmod(new, 0o640)
os.replace(new, current)
print('Updated through', max(days), 'days', len(days), 'rows', sum(map(len, days.values())))
PY
