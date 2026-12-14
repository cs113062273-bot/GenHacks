# Build the Online Boutique checkout stack for the external closed loop. Everything goes under
# backend\.tools: no system PATH, global Python or global npm change. Run backend\setup.ps1 first
# (it provides the Go toolchain in backend\.tools\go). Needs git, Python 3.13 and Node.js 24.
#
#   powershell -ExecutionPolicy Bypass -File backend\ob\setup.ps1
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$root = Resolve-Path (Join-Path $PSScriptRoot '..\..')
$t = Join-Path $root 'backend\.tools'
$ob = Join-Path $t 'ob'
$bin = Join-Path $t 'obbin'
$commit = 'd2e4dbdd50def1eb3afd8a73e0900628fd95fa53'
New-Item -ItemType Directory -Force $bin | Out-Null

# Native commands do not throw on failure: stop on any nonzero exit code.
function Invoke-Checked([string]$what, [scriptblock]$cmd) {
  & $cmd
  if ($LASTEXITCODE -ne 0) { throw "$what failed with exit code $LASTEXITCODE" }
}

# 1. Upstream source at a pinned commit, plus the one Windows build patch (productcatalogservice
#    signal handler moved to build-tagged files; no behaviour change on Unix).
if (-not (Test-Path $ob)) {
  Invoke-Checked 'git init' { git init -q $ob }
  Invoke-Checked 'git remote' { git -C $ob remote add origin https://github.com/GoogleCloudPlatform/microservices-demo.git }
  Invoke-Checked 'git fetch' { git -C $ob fetch -q --depth 1 origin $commit }
  Invoke-Checked 'git checkout' { git -C $ob checkout -q FETCH_HEAD }
  Invoke-Checked 'git apply' { git -C $ob apply (Join-Path $PSScriptRoot 'productcatalog-windows.patch') }
}
if ((git -C $ob rev-parse HEAD) -ne $commit) { throw "backend\.tools\ob is not at $commit" }

# 2. .NET 10 SDK from Microsoft's release feed, SHA-512 checked against releases.json.
$dotnet = Join-Path $t 'dotnet\dotnet.exe'
if (-not (Test-Path $dotnet)) {
  $meta = Invoke-RestMethod https://builds.dotnet.microsoft.com/dotnet/release-metadata/10.0/releases.json
  $rel = $meta.releases | Where-Object { $_.sdk.version -eq $meta.'latest-sdk' } | Select-Object -First 1
  $f = $rel.sdk.files | Where-Object { $_.rid -eq 'win-x64' -and $_.name -like '*.zip' }
  $zip = Join-Path $t 'dotnet-sdk.zip'
  Invoke-WebRequest $f.url -OutFile $zip
  if ((Get-FileHash $zip -Algorithm SHA512).Hash.ToLower() -ne $f.hash.ToLower()) { Remove-Item $zip; throw 'SHA-512 mismatch' }
  Expand-Archive $zip -DestinationPath (Join-Path $t 'dotnet') -Force
  Remove-Item $zip
}

# 3. Go services (checkout, catalog, shipping) and Reflow's mesh and load generator.
$env:GOROOT = Join-Path $t 'go'; $env:GOPATH = Join-Path $t 'gopath'; $env:GOCACHE = Join-Path $t 'gocache'
$env:GOTOOLCHAIN = 'local'; $env:GOFLAGS = '-mod=mod'
$go = Join-Path $t 'go\bin\go.exe'
foreach ($s in 'checkoutservice', 'productcatalogservice', 'shippingservice') {
  Push-Location (Join-Path $ob "src\$s")
  try { Invoke-Checked "go build $s" { & $go build -o (Join-Path $bin "$s.exe") . } } finally { Pop-Location }
}
Push-Location $PSScriptRoot
try {
  Invoke-Checked 'go test obmesh' { & $go test ./cmd/obmesh }
  Invoke-Checked 'go build obmesh' { & $go build -o (Join-Path $bin 'obmesh.exe') ./cmd/obmesh }
  Invoke-Checked 'go build obload' { & $go build -o (Join-Path $bin 'obload.exe') ./cmd/obload }
} finally { Pop-Location }

# 4. cartservice (C#, in-memory store), currency and payment (Node.js), email (Python venv).
$env:DOTNET_CLI_HOME = Join-Path $t 'dotnethome'; $env:NUGET_PACKAGES = Join-Path $t 'nuget'
$env:DOTNET_CLI_TELEMETRY_OPTOUT = '1'; $env:DOTNET_NOLOGO = '1'
Invoke-Checked 'dotnet publish cartservice' { & $dotnet publish (Join-Path $ob 'src\cartservice\src\cartservice.csproj') -c Release -o (Join-Path $bin 'cart') }
$env:npm_config_cache = Join-Path $t 'npmcache'
foreach ($s in 'currencyservice', 'paymentservice') {
  Push-Location (Join-Path $ob "src\$s")
  try { Invoke-Checked "npm ci $s" { npm.cmd ci --ignore-scripts --no-audit --no-fund } } finally { Pop-Location }
}
$py = Join-Path $t 'pyemail\Scripts\python.exe'
if (-not (Test-Path $py)) { Invoke-Checked 'python venv' { python -m venv (Join-Path $t 'pyemail') } }
Invoke-Checked 'pip install emailservice' { & $py -m pip install -q --disable-pip-version-check -r (Join-Path $ob 'src\emailservice\requirements.txt') }

# 5. Rebuilt means it runs: start all seven services and the mesh, complete fault-free
#    checkouts through the whole path (stack.py checks this), then stop cleanly.
Invoke-Checked 'stack start and test orders' { python (Join-Path $PSScriptRoot 'stack.py') start }
Invoke-Checked 'stack stop' { python (Join-Path $PSScriptRoot 'stack.py') stop }
'Online Boutique stack built and checked: seven services answered real checkouts and stopped. Start it with: python backend\ob\stack.py start'
