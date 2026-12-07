# Pornește brokerul de dev, backend, simulatoare și dashboard (Windows PowerShell, fără Docker).
#   .\run_all.ps1              # broker anonim pe 1883
#   .\run_all.ps1 -Secure      # TLS (8883) + parole + ACL
# NETESTAT pe Windows (dezvoltat pe macOS): vezi README, secțiunea "Limitări".
param([switch]$Secure, [int]$Spots = 5)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$py = if (Test-Path ".venv\Scripts\python.exe") { ".venv\Scripts\python.exe" } else { "python" }
if (-not (Test-Path "secrets\app.env")) { & $py tools\gen_security.py }
if (-not (Test-Path "models\occupancy.joblib")) { & $py -m ml.train --model-only }

function Import-EnvFile($path) {
    Get-Content $path | Where-Object { $_ -match "=" } | ForEach-Object {
        $k, $v = $_ -split "=", 2; [Environment]::SetEnvironmentVariable($k.Trim(), $v.Trim(), "Process") }
}
"app", "provisioning", "demo", "mqtt_users" | ForEach-Object { Import-EnvFile "secrets\$_.env" }

$procs = @()
function Start-Node($role, $argList) {
    # variabilele de mediu se moștenesc la Start-Process: le setăm per nod, apoi le curățăm
    if ($Secure) {
        $env:MQTT_USER = $role
        $env:MQTT_PASSWORD = [Environment]::GetEnvironmentVariable("MQTT_PASSWORD_" + $role.ToUpper())
    } else { Remove-Item Env:MQTT_USER, Env:MQTT_PASSWORD -ErrorAction SilentlyContinue }
    $script:procs += Start-Process -FilePath $py -ArgumentList $argList -PassThru -NoNewWindow
}
try {
    if ($Secure) { $env:SECURE = "1"; $env:MQTT_PORT = "8883"; $env:MQTT_CA = "secrets\ca.crt" }
    Remove-Item Env:MQTT_USER -ErrorAction SilentlyContinue
    $procs += Start-Process -FilePath $py -ArgumentList "tools/dev_broker.py" -PassThru -NoNewWindow; Start-Sleep 2
    Start-Node "backend" "-m uvicorn backend.app:app --port 8000";   Start-Sleep 3
    Start-Node "sensor"  "-m simulator.spot_simulator --spots $Spots"
    Start-Node "gate"    "-m simulator.gate_simulator"
    Remove-Item Env:MQTT_USER, Env:MQTT_PASSWORD -ErrorAction SilentlyContinue
    & $py tools\seed.py
    Write-Host "Dashboard: http://localhost:8501 (ana/bob = proprietari; dan/eva = soferi; parola in secrets\demo.env)"
    & $py -m streamlit run dashboard/dashboard.py --server.headless true
} finally {
    $procs | ForEach-Object { if (-not $_.HasExited) { Stop-Process -Id $_.Id -Force } }
}
