$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$server = Join-Path $root "server"
Set-Location $server

Write-Host "Only for your Bio"
Write-Host "Workdir: $server"
Write-Host "Default: http://127.0.0.1:8000/ (serves web/dist if built)"
Write-Host ""

if (-not (Test-Path "data\app.db")) {
  Write-Host "First run: database and seed data will be created automatically."
}

python run_server.py --host 127.0.0.1 --port 8000
