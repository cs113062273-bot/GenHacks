# Rerun the benchmark pipeline. Every step resumes from what is on disk under data\bench.
# Measurement steps run real testbed arms (about 25 s each): do not run training, browser tests or other load meanwhile.
# analyzeFresh and audit read existing measurements only. audit expects the frozen Dec 13 policy matrix.
param([ValidateSet('all','prepare','collect','train','test','oracle','ext','fresh','ablations','sweeps','analyze','analyzeFresh','audit')][string]$Step = 'all')
$ErrorActionPreference = 'Stop'
$Backend = $PSScriptRoot
$Repo = Split-Path $Backend -Parent
$Py = Join-Path $Repo '.venv\Scripts\python.exe'
$env:PYTHONPATH = $Backend
$env:PYTHONIOENCODING = 'utf-8'
New-Item -ItemType Directory -Force (Join-Path $Repo 'data\bench') | Out-Null

function Invoke-Bench([string]$script, [string[]]$rest) {
  Write-Host ">> bench\$script $($rest -join ' ')"
  Push-Location (Join-Path $Backend 'bench')
  try { & $Py $script @rest; if ($LASTEXITCODE -ne 0) { throw "$script failed ($LASTEXITCODE)" } } finally { Pop-Location }
}
function Test-Step([string]$name) { return ($Step -eq 'all') -or ($Step -eq $name) }

if (Test-Step 'prepare') {
  Invoke-Bench 'external.py' @((Join-Path $Repo 'data\external\AzureFunctionsInvocationTraceForTwoWeeksJan2021.txt'))
  Invoke-Bench 'manifest.py' @()        # frozen splits and seeds
}
if (Test-Step 'collect') { Invoke-Bench 'collect.py' @('dev', 'val') }
if (Test-Step 'train') {
  Invoke-Bench 'train.py' @()
  Invoke-Bench 'surrogates.py' @('--tabicl')
}
if (Test-Step 'test') {
  Invoke-Bench 'run.py' @('test', '--policies', 'main')
  Invoke-Bench 'analyze.py' @('--split', 'test') # fresh auto-selection needs this table
}
if (Test-Step 'oracle') {
  Invoke-Bench 'oracle.py' @('--budget', '3', '--reps', '3')
  Invoke-Bench 'run.py' @('oracle', '--policies', 'main', '--budget', '3')
}
if (Test-Step 'fresh') {
  Invoke-Bench 'fresh.py' @()
  Invoke-Bench 'audit.py' @()
}
if ($Step -eq 'analyzeFresh') { Invoke-Bench 'audit.py' @() }
if ($Step -eq 'audit') {
  Invoke-Bench 'check_raw.py' @()
  Invoke-Bench 'audit.py' @('--all')
  Invoke-Bench 'check_traces.py' @()
  Invoke-Bench 'check_model.py' @()
}
if (Test-Step 'ext') { Invoke-Bench 'run.py' @('ext', '--policies', 'reflow,sim_rank,greedy,stress_greedy,best_single,unchanged,retry1') }
if (Test-Step 'ablations') { Invoke-Bench 'run.py' @('test', '--policies', 'ablations') }
if (Test-Step 'sweeps') {
  $policies = 'reflow,sim_rank,greedy,best_single,unchanged'
  foreach ($t in 3, 8) { Invoke-Bench 'run.py' @('test', '--policies', $policies, '--trials', "$t") }
  foreach ($b in 1, 3, 10) { Invoke-Bench 'run.py' @('test', '--policies', $policies, '--budget', "$b") }
  foreach ($g in 90, 99) { Invoke-Bench 'run.py' @('test', '--policies', $policies, '--target', "$g") }
}
if (Test-Step 'analyze') {
  Invoke-Bench 'analyze.py' @('--split', 'test')
  Invoke-Bench 'analyze.py' @('--split', 'ext')
  Invoke-Bench 'analyze.py' @('--split', 'oracle', '--tag', 'T5-b3-t95')
  foreach ($tag in 'T3-b5-t95','T8-b5-t95','T5-b1-t95','T5-b3-t95','T5-b10-t95','T5-b5-t90','T5-b5-t99') {
    Invoke-Bench 'analyze.py' @('--split', 'test', '--tag', $tag)
  }
  if (Test-Path (Join-Path $Repo 'data\bench\fresh\reflow')) { Invoke-Bench 'audit.py' @() }
}
