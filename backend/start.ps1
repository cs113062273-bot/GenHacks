# Start the local runner and the built UI on http://127.0.0.1:8787 (one process, loopback only).
#   powershell -ExecutionPolicy Bypass -File backend\start.ps1            # foreground, Ctrl+C stops
#   powershell -ExecutionPolicy Bypass -File backend\start.ps1 -Background
#   powershell -ExecutionPolicy Bypass -File backend\start.ps1 -Stop      # stops only the process this script started
# For live UI editing keep this running and use `npm.cmd run dev`: Vite proxies /api to 127.0.0.1:8787.
param([switch]$Background, [switch]$Stop)
$ErrorActionPreference = 'Stop'
$Backend = $PSScriptRoot
$Repo = Split-Path $Backend -Parent
$Py = Join-Path $Repo '.venv\Scripts\python.exe'
$PidFile = Join-Path $Backend '.tools\server.pid'

function Stop-Own {
  if (-not (Test-Path $PidFile)) { Write-Host 'No server started by this script.'; return }
  $id = [int](Get-Content $PidFile)
  $p = Get-Process -Id $id -ErrorAction SilentlyContinue
  if ($p -and $p.Path -eq (Resolve-Path $Py).Path) {
    # The tree contains only the server and testbed arms it launched.
    & taskkill.exe /PID $id /T /F | Out-Null
    Write-Host "Stopped server $id."
  } else { Write-Host 'Recorded server is no longer running.' }
  Remove-Item $PidFile
}

if ($Stop) { Stop-Own; return }
if (-not (Test-Path $Py)) { throw 'Run backend\setup.ps1 first (.venv missing).' }
if (-not (Test-Path (Join-Path $Backend '.tools\bin\lab.exe'))) { throw 'Run backend\setup.ps1 first (testbed not built).' }
if (-not (Test-Path (Join-Path $Repo 'dist\index.html'))) {
  Push-Location $Repo; try { & npm.cmd run build; if ($LASTEXITCODE -ne 0) { throw 'npm run build failed' } } finally { Pop-Location }
}
$busy = Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort 8787 -State Listen -ErrorAction SilentlyContinue
if ($busy) { throw 'Port 8787 is already in use. Stop that process first (backend\start.ps1 -Stop if it is ours).' }

$env:PYTHONPATH = $Backend
if ($Background) {
  $p = Start-Process -FilePath $Py -ArgumentList '-m', 'reflow', 'serve', '--dist' -WorkingDirectory $Backend -WindowStyle Hidden -PassThru
  Set-Content -Path $PidFile -Value $p.Id -Encoding ascii
  for ($i = 0; $i -lt 60; $i++) {
    try { $h = Invoke-RestMethod http://127.0.0.1:8787/api/v1/health -TimeoutSec 2; break } catch { Start-Sleep -Milliseconds 500 }
  }
  if (-not $h) { Stop-Own; throw 'Server did not become healthy.' }
  Write-Host "Reflow running at http://127.0.0.1:8787/  (runner ready: $($h.ready)). Stop with backend\start.ps1 -Stop"
} else {
  Write-Host 'Reflow at http://127.0.0.1:8787/  (Ctrl+C stops)'
  Push-Location $Backend
  try { & $Py -m reflow serve --dist } finally { Pop-Location }
}
