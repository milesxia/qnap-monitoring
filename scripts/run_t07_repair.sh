#!/usr/bin/env bash
# Run this as a child process: bash scripts/run_t07_repair.sh
# It never resets or cleans the existing worktree.
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT" || exit 2
LOG_DIR="$ROOT/.qnap-monitoring-logs/T07-repair"
mkdir -p "$LOG_DIR"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
LOG="$LOG_DIR/run-$STAMP.log"
exec > >(tee -a "$LOG") 2>&1

FAILED=0
SKIPPED=0

run_stage() {
  local label="$1"
  shift
  echo
  echo "========== START: $label =========="
  if "$@"; then
    echo "PASS: $label"
  else
    local rc=$?
    echo "FAIL: $label (exit=$rc)"
    FAILED=1
  fi
}

frontend_build() {
  if [ ! -d "$ROOT/frontend" ] || [ ! -f "$ROOT/frontend/package.json" ]; then
    echo "SKIP: frontend project not found"
    SKIPPED=$((SKIPPED + 1))
    return 0
  fi
  (
    cd "$ROOT/frontend" || exit 1
    if [ -f package-lock.json ]; then
      npm ci --no-audit --no-fund
    else
      npm install --no-audit --no-fund --package-lock=false
    fi
    npm run build
  )
}

docker_build() {
  if ! command -v docker >/dev/null 2>&1 || ! docker info >/dev/null 2>&1; then
    echo "SKIP: Docker daemon is unavailable in this Codespaces environment"
    SKIPPED=$((SKIPPED + 1))
    return 0
  fi
  (cd "$ROOT" && docker build -t qnap-monitoring:v11-t07-repair-check .)
}

pytest_prepare() {
  if python -m pytest --version >/dev/null 2>&1; then
    return 0
  fi
  python -m pip install pytest
}

project_preflight() {
  grep -q 'QNAP_MONITORING_T071_INTEGRATIONS' app/main.py || return 1
  grep -q 'QNAP_MONITORING_T072_SECURITY_CENTER' app/main.py || return 1
  grep -q 'QNAP_MONITORING_T07_REPAIR_REMOTE_NODES' app/main.py || return 1
  test -f app/services/remote_nodes/manager.py || return 1
  test -f app/api/remote_nodes.py || return 1
  test -f remote-agent/agent.py || return 1
  find .qnap-monitoring-backups/T07.1 -name INSTALL_RECORD.json -type f -print -quit | grep -q . || return 1
  find .qnap-monitoring-backups/T07.2 -name journal.json -type f -print -quit | grep -q . || return 1
}

run_stage "T07 installation preflight" project_preflight
run_stage "Python dependency installation" python -m pip install -r requirements.txt
run_stage "Python source compilation" python -m compileall -q app
run_stage "pytest availability" pytest_prepare
run_stage "T07 repair focused tests" python -m pytest -q tests/test_t07_repair.py
run_stage "full Python regression suite" python -m pytest -q
run_stage "Vue frontend production build" frontend_build
run_stage "Docker image build (local architecture, no push)" docker_build

echo
echo "========== FINAL SUMMARY =========="
echo "Failed stages: $FAILED"
echo "Skipped stages: $SKIPPED"
echo "Log file: $LOG"
echo "Git status:"
git status --short --branch || true

if [ "$FAILED" -eq 0 ]; then
  echo "T07 REPAIR EXECUTION: NO FAILURES REPORTED"
  exit 0
fi
echo "T07 REPAIR EXECUTION: FAILURES DETECTED; inspect the first FAIL/Traceback in the log"
exit 1
