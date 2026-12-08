# One-time setup for JobQuest.
#   powershell -ExecutionPolicy Bypass -File install.ps1

$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

Write-Host "Creating virtual environment..." -ForegroundColor Cyan
if (-not (Test-Path ".venv")) { python -m venv .venv }

Write-Host "Installing dependencies..." -ForegroundColor Cyan
& ".venv\Scripts\python.exe" -m pip install --quiet --upgrade pip
& ".venv\Scripts\python.exe" -m pip install --quiet -r requirements.txt

Write-Host ""
Write-Host "Done." -ForegroundColor Green
Write-Host "Start it with:  .\start.bat" -ForegroundColor Green
Write-Host ""
Write-Host "AI reports use your existing Claude subscription via the Claude Code CLI." -ForegroundColor Yellow
$claude = Get-Command claude -ErrorAction SilentlyContinue
if ($claude) {
  Write-Host "  claude CLI found: $($claude.Source)" -ForegroundColor Green
} else {
  Write-Host "  claude CLI not found. Install it, then run 'claude' once to sign in." -ForegroundColor Yellow
  Write-Host "  (Optional - JobQuest falls back to rule-based reports without it.)"
}
