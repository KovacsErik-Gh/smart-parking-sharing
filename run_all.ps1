# Pornește broker de dev, backend, simulatoare și dashboard (Windows PowerShell). Ctrl+C / închide ferestrele pentru oprire.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$py = if (Test-Path ".venv\Scripts\python.exe") { ".venv\Scripts\python.exe" } else { "python" }
$procs = @()
function Start-Node($argList) { $script:procs += Start-Process -FilePath $py -ArgumentList $argList -PassThru -NoNewWindow }
try {
    Start-Node "tools/dev_broker.py";                          Start-Sleep 2
    Start-Node "-m uvicorn backend.app:app --port 8000";       Start-Sleep 2
    Start-Node "-m simulator.spot_simulator --spots 5"
    Start-Node "-m simulator.gate_simulator"
    & $py -m streamlit run dashboard/dashboard.py --server.headless true
} finally {
    $procs | ForEach-Object { if (-not $_.HasExited) { Stop-Process -Id $_.Id -Force } }
}
