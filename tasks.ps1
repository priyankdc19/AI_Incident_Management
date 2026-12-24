# Project task runner (Windows). Usage: .\tasks.ps1 <task>
#   sync       install/update the uv environment from uv.lock
#   lint       ruff lint
#   format     ruff auto-format
#   typecheck  mypy (strict)
#   test       pytest
#   check      lint + format check + typecheck + test (run before every commit)
#   fault-check  inject-fix-recover check of every fault against the running stack (about 2 h)
#   mcp-check    MCP servers and Qdrant against the running stack: tools live, live = replay, no eval run indexed
#   agent-check  the workflow with the real model on 3 dev bundles (replay) and a kill-and-resume run (about 5 min, $0.05)
#   api        start the IncidentPilot API on 127.0.0.1:8000 (Phase 5.3)
#   up / down  start / stop the Docker stack (from Phase 0.4)
param([Parameter(Mandatory = $true)][string]$Task)

$ErrorActionPreference = "Stop"
$compose = "infra/docker-compose.yml"

function Invoke-Step([string]$Label, [scriptblock]$Block) {
    Write-Host "==> $Label" -ForegroundColor Cyan
    & $Block
    if ($LASTEXITCODE -ne 0) { Write-Host "FAILED: $Label" -ForegroundColor Red; exit $LASTEXITCODE }
}

switch ($Task) {
    "sync"      { Invoke-Step "uv sync" { uv sync } }
    "lint"      { Invoke-Step "ruff check" { uv run ruff check . } }
    "format"    { Invoke-Step "ruff format" { uv run ruff format . } }
    "typecheck" { Invoke-Step "mypy" { uv run mypy services scripts datasets } }
    "test"      { Invoke-Step "pytest" { uv run pytest } }
    "check" {
        Invoke-Step "ruff check"   { uv run ruff check . }
        Invoke-Step "ruff format"  { uv run ruff format --check . }
        Invoke-Step "mypy"         { uv run mypy services scripts datasets }
        Invoke-Step "pytest"       { uv run pytest }
        Write-Host "All checks passed." -ForegroundColor Green
    }
    "fault-check" { Invoke-Step "fault check" { uv run pytest -m live -s services/fault_controller/tests/live } }
    "mcp-check" { Invoke-Step "mcp check" { uv run pytest -m stack services/mcp_servers/tests services/incidentpilot/tests } }
    "agent-check" { Invoke-Step "agent check" { uv run pytest -m agents -s services/incidentpilot/tests } }
    "api"  { Invoke-Step "IncidentPilot API" { uv run python -m incidentpilot.api } }
    "up"   { Invoke-Step "docker compose up"   { $ErrorActionPreference = "Continue"; docker compose -f $compose --env-file .env up -d --build } }
    "down" { Invoke-Step "docker compose down" { $ErrorActionPreference = "Continue"; docker compose -f $compose --env-file .env down } }
    default { Write-Host "Unknown task '$Task'. See the header of tasks.ps1." -ForegroundColor Yellow; exit 1 }
}
