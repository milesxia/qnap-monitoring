#!/usr/bin/env python3
from __future__ import annotations

import ast
import json
import pathlib
import subprocess
import sys
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
REQUIRED = [
    'docker-compose.yml', '.env.example',
    'exporters/qnap-exporter/Dockerfile',
    'exporters/qnap-host-exporter/Dockerfile',
    'exporters/qnap-realtime-exporter/Dockerfile',
    'exporters/qnap-process-exporter/Dockerfile',
    'exporters/qnap-pcie-exporter/Dockerfile',
    'exporters/qnap-fan-exporter/Dockerfile',
    'exporters/qnap-dashboard-builder/Dockerfile',
    'prometheus/Dockerfile', 'grafana/Dockerfile',
]

errors = []
for rel in REQUIRED:
    if not (ROOT / rel).is_file():
        errors.append(f'Missing required file: {rel}')

try:
    compose = yaml.safe_load((ROOT / 'docker-compose.yml').read_text(encoding='utf-8'))
    expected_services = {
        'grafana-postgres', 'qnap-exporter', 'qnap-host-exporter',
        'qnap-realtime-exporter', 'qnap-process-exporter',
        'qnap-pcie-exporter', 'qnap-fan-exporter', 'prometheus',
        'qnap-dashboard-builder', 'grafana',
    }
    missing = expected_services - set(compose.get('services', {}))
    if missing:
        errors.append('Missing services: ' + ', '.join(sorted(missing)))
except Exception as exc:
    errors.append(f'Invalid docker-compose.yml: {exc}')

try:
    dashboard = json.loads((ROOT / 'exporters/qnap-dashboard-builder/qnap-cn-base.json').read_text(encoding='utf-8'))
    if not dashboard.get('title'):
        errors.append('Dashboard title is empty')
    dashboard_text = json.dumps(dashboard, ensure_ascii=False)
    if '$__range' not in dashboard_text:
        errors.append('Grafana $__range variable is missing from dashboard JSON')
except Exception as exc:
    errors.append(f'Invalid dashboard JSON: {exc}')

for path in ROOT.rglob('*.py'):
    if path.name == 'validate_project.py':
        continue
    try:
        ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
    except Exception as exc:
        errors.append(f'Invalid Python file {path.relative_to(ROOT)}: {exc}')

for path in ROOT.rglob('*.sh'):
    proc = subprocess.run(['sh', '-n', str(path)], capture_output=True, text=True)
    if proc.returncode:
        errors.append(f'Invalid shell file {path.relative_to(ROOT)}: {proc.stderr.strip()}')

if errors:
    print('\n'.join(f'ERROR: {item}' for item in errors), file=sys.stderr)
    raise SystemExit(1)

print('Validation passed: compose, dashboard JSON, Python and shell files are valid.')
