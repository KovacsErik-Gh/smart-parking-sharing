# Demo (Windows PowerShell, NETESTAT): pornește sistemul și parcurge fluxul listare -> rezervare -> deschidere -> ack.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$py = if (Test-Path ".venv\Scripts\python.exe") { ".venv\Scripts\python.exe" } else { "python" }
if (-not (Test-Path "secrets\app.env")) { & $py tools\gen_security.py }
if (-not (Test-Path "models\occupancy.joblib")) { & $py -m ml.train --model-only }
$pw = ((Get-Content secrets\demo.env | Select-Object -First 1) -split "=", 2)[1]
$run = Start-Process powershell -ArgumentList "-NoProfile -File run_all.ps1" -PassThru
try {
    1..30 | ForEach-Object { try { Invoke-RestMethod http://localhost:8000/health | Out-Null; break } catch { Start-Sleep 1 } }
    Start-Sleep 6
    function Login($u) { (Invoke-RestMethod -Method Post http://localhost:8000/auth/login -ContentType "application/json" `
        -Body (@{username=$u; password=$pw} | ConvertTo-Json)).access_token }
    $dan = @{Authorization = "Bearer $(Login 'dan')"}; $eva = @{Authorization = "Bearer $(Login 'eva')"}; $ana = @{Authorization = "Bearer $(Login 'ana')"}
    "== 1. ana vede doar locurile ei:";  Invoke-RestMethod http://localhost:8000/spots -Headers $ana | Select-Object id, state | Format-Table
    "== 2. dan deschide bariera:";       Invoke-RestMethod -Method Post http://localhost:8000/reservations/1/open -Headers $dan; Start-Sleep 1
    Invoke-RestMethod http://localhost:8000/commands -Headers $dan | Select-Object status, latency_ms | Format-Table
    "== 3. eva incearca rezervarea lui dan (asteptat 403):"
    try { Invoke-RestMethod -Method Post http://localhost:8000/reservations/1/open -Headers $eva } catch { $_.Exception.Response.StatusCode.value__ }
    "== 4. statistici:"; Invoke-RestMethod http://localhost:8000/stats -Headers $ana | ConvertTo-Json -Depth 5
    "Dashboard: http://localhost:8501 (ana / parola din secrets\demo.env). Enter pentru oprire."; Read-Host | Out-Null
} finally { Get-CimInstance Win32_Process | Where-Object { $_.ParentProcessId -eq $run.Id } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }; Stop-Process -Id $run.Id -Force }
