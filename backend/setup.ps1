# Reflow backend setup (Windows, PowerShell 5.1+). Run from anywhere:
#   powershell -ExecutionPolicy Bypass -File backend\setup.ps1
# Installs nothing globally: Go goes to backend\.tools, Python packages to .venv, the testbed to backend\.tools\bin.
param([switch]$SkipNpm, [switch]$Cpu)
$ErrorActionPreference = 'Stop'
$Backend = $PSScriptRoot
$Repo = Split-Path $Backend -Parent
$Tools = Join-Path $Backend '.tools'
$GoVersion = '1.27.5'
$GoSha256 = 'd32fac0b088b92c35df5c230fd5e8a71f3b68c5196c5c53dd349cbcb989e1847'
New-Item -ItemType Directory -Force $Tools | Out-Null

# 1. Go toolchain (official windows-amd64 archive, checksum pinned).
$GoExe = Join-Path $Tools 'go\bin\go.exe'
$have = if (Test-Path $GoExe) { & $GoExe env GOVERSION } else { '' }
if ($have -ne "go$GoVersion") {
  $zip = Join-Path $Tools "go$GoVersion.windows-amd64.zip"
  Write-Host "Downloading Go $GoVersion ..."
  [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
  Invoke-WebRequest -UseBasicParsing "https://go.dev/dl/go$GoVersion.windows-amd64.zip" -OutFile $zip
  $sum = (Get-FileHash $zip -Algorithm SHA256).Hash.ToLower()
  if ($sum -ne $GoSha256) { Remove-Item $zip; throw "Go archive checksum mismatch: $sum" }
  if (Test-Path (Join-Path $Tools 'go')) { Remove-Item -Recurse -Force (Join-Path $Tools 'go') }
  Expand-Archive $zip -DestinationPath $Tools
  Remove-Item $zip
}

# 2. Python environment (.venv at the repository root, Python 3.13).
$Py = Join-Path $Repo '.venv\Scripts\python.exe'
if (-not (Test-Path $Py)) {
  $base = (Get-Command py -ErrorAction SilentlyContinue)
  if ($base) { & py -3.13 -m venv (Join-Path $Repo '.venv') } else { & python -m venv (Join-Path $Repo '.venv') }
}
$ver = & $Py -c "import sys; print('%d.%d' % sys.version_info[:2])"
if ($ver -ne '3.13') { throw "Python 3.13 is required in .venv, found $ver" }
$lock = Join-Path $Backend 'requirements.lock'
$index = if ($Cpu) { 'https://download.pytorch.org/whl/cpu' } else { 'https://download.pytorch.org/whl/cu124' }
$torchBuild = if ($Cpu) { 'torch==2.6.0+cpu' } else { 'torch==2.6.0+cu124' }
& $Py -m pip install --disable-pip-version-check -q --extra-index-url $index -r $lock $torchBuild
if ($LASTEXITCODE -ne 0) { throw 'pip install failed' }

# 3. Build the testbed once, so nothing compiles during measurements.
$env:PATH = (Join-Path $Tools 'go\bin') + ';' + $env:PATH
$env:GOTOOLCHAIN = 'local'
$env:GOPATH = Join-Path $Tools 'gopath'
$env:GOCACHE = Join-Path $Tools 'gocache'
$env:GOFLAGS = '-mod=readonly'
Push-Location $Backend
try {
  & go build -trimpath -o (Join-Path $Tools 'bin\lab.exe') ./cmd/lab
  if ($LASTEXITCODE -ne 0) { throw 'go build failed' }
  & go vet ./...
  if ($LASTEXITCODE -ne 0) { throw 'go vet failed' }
} finally { Pop-Location }

# 4. Front end (Node 24, locked by package-lock.json).
if (-not $SkipNpm) {
  Push-Location $Repo
  try {
    & npm.cmd ci
    if ($LASTEXITCODE -ne 0) { throw 'npm ci failed' }
    & npm.cmd run build
    if ($LASTEXITCODE -ne 0) { throw 'npm run build failed' }
  } finally { Pop-Location }
}

& (Join-Path $Tools 'bin\lab.exe') version
if ($LASTEXITCODE -ne 0) { throw 'lab.exe version failed' }
Push-Location $Backend
try {
  & $Py -c "import reflow.runner as r; ok, m = r.health(); print(m); raise SystemExit(0 if ok else 1)"
  if ($LASTEXITCODE -ne 0) { throw 'Runner health check failed' }
} finally { Pop-Location }
Write-Host 'Setup complete. Start with: powershell -ExecutionPolicy Bypass -File backend\start.ps1'
