# Starts JobQuest on fictional demo data at http://127.0.0.1:8790 (never touches data/).
$root = Split-Path -Parent $PSScriptRoot
$py = if (Test-Path "$root\.venv\Scripts\python.exe") { "$root\.venv\Scripts\python.exe" } else { "python" }
if (-not (Test-Path "$root\demo_data\jobquest.db")) { & $py "$root\tools\make_demo_data.py" }
$env:JOBQUEST_DATA_DIR = "$root\demo_data"
$env:JOBQUEST_RADAR    = "$root\demo_data\radar.yaml"
$env:JOBQUEST_SECRETS  = "$root\demo_data\demo-overlay.json"
& $py "$root\run.py" --no-watch --host 127.0.0.1 --port 8790

