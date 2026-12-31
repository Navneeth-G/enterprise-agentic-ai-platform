#!/usr/bin/env bash
# One-Command Automated Project Health & Verification Script (Linux / macOS / WSL)
# Usage: bash verify_project.sh

set -euo pipefail

echo "=============================================================="
echo " Agentic AI Knowledge Base - Automated Verification Scorecard "
echo "=============================================================="

if ! docker info >/dev/null 2>&1; then
  echo "[STOP] Docker is not running. Start Docker Desktop/Engine and re-run: bash verify_project.sh"
  exit 1
fi
echo "[PASS] 0/4 Docker Daemon is running"

docker compose build
docker compose run --rm agentic-kb pytest -v tests
echo "[PASS] 1/4 All 11 automated pytest verification tests passed"

docker compose up -d
sleep 5

curl -fsS http://localhost:8095/healthz | grep -q '"healthy"'
echo "[PASS] 2/4 Live HTTP Server healthy on http://localhost:8095"

curl -fsS http://localhost:8095/api/v1/mcp/tools | grep -q '"MCP-1.0"'
echo "[PASS] 3/4 Downstream MCP Server tools verified"

curl -fsS http://localhost:8095/api/v1/catalog/export/sqlserver_trades | grep -q '"dbo.TRADES"'
echo "[PASS] 4/4 Universal Safe Query Catalog Bridge verified"

echo "=============================================================="
echo " ALL CHECKS PASSED! Open http://localhost:8095 in your browser"
echo "=============================================================="
