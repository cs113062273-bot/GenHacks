# Test via a Go overlay, leaving the measured backend source and binaries untouched.
param([switch]$Candidate)
$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$t = Join-Path $root 'backend\.tools'
$env:GOROOT = Join-Path $t 'go'
$env:GOPATH = Join-Path $t 'gopath'
$env:GOCACHE = Join-Path $t 'gocache'
$env:GOTOOLCHAIN = 'local'
$env:GOPROXY = 'off'
$mapping = @{}
$mapping[(Join-Path $root 'backend\ob\cmd\obmesh\audit_retry_test.go')] = Join-Path $PSScriptRoot 'ob_retry_test.go'
$f = [IO.Path]::GetTempFileName()
$candidateFile = $null
Push-Location (Join-Path $root 'backend\ob')
try {
  if ($Candidate) {
    $original = Join-Path $root 'backend\ob\cmd\obmesh\main.go'
    $source = [IO.File]::ReadAllText($original)
    $old = 'if res.err == nil || status.Code(res.err) != codes.Unavailable || ctx.Err() != nil {'
    if (-not $source.Contains($old)) { throw 'The measured retry loop changed. Test the current source without -Candidate.' }
    $candidateFile = [IO.Path]::GetTempFileName()
    [IO.File]::WriteAllText($candidateFile, $source.Replace($old, 'if !res.aborted || ctx.Err() != nil {'))
    $mapping[$original] = $candidateFile
  }
  [IO.File]::WriteAllText($f, (ConvertTo-Json @{Replace=$mapping}))
  & (Join-Path $env:GOROOT 'bin\go.exe') test -overlay $f -run '^TestAudit' -count=1 -v ./cmd/obmesh
  $code = $LASTEXITCODE
} finally {
  Pop-Location
  Remove-Item -LiteralPath $f
  if ($candidateFile) { Remove-Item -LiteralPath $candidateFile }
}
exit $code
