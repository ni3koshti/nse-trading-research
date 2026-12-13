param(
    [int]$Port = 8501,
    [string]$StreamlitExe = "C:\Trading\.venv\Scripts\streamlit.exe"
)

$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$NseDir = Split-Path -Parent $ScriptDir
$DashboardPath = Join-Path $NseDir "app\dashboard.py"

if (-not (Test-Path $StreamlitExe)) {
    throw "Streamlit executable not found: $StreamlitExe"
}

Write-Output "Starting NSE Swing Trading Platform dashboard locally at http://localhost:$Port"
Write-Output "Press Ctrl+C to stop."

& $StreamlitExe run $DashboardPath --server.address 127.0.0.1 --server.port $Port
