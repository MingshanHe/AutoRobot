# Sets up AutoRobot to run from source on Windows: a Python environment and Electron.
# Both go into your user folder, not into this one, because a synced folder (OneDrive) would upload thousands of files.
# Running it again is safe. It only does what is missing or out of date.
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$venv = Join-Path $HOME '.venvs\autorobot'
$python = Join-Path $venv 'Scripts\python.exe'
$shell = Join-Path $env:LOCALAPPDATA 'autorobot-dev'

if (-not (Test-Path $python)) {
  if (-not (Get-Command py -ErrorAction SilentlyContinue)) { throw 'Python 3.12 was not found. Install it from https://www.python.org' }
  Write-Host "Creating the Python environment $venv"
  py -3.12 -m venv $venv
  if ($LASTEXITCODE) { throw 'Python 3.12 was not found. Install it from https://www.python.org' }
}
Write-Host 'Installing the Python packages'
Push-Location $root                       # the lock file for the tests names the other one
try { & $python -m pip install --disable-pip-version-check --require-hashes -q -r requirements-dev.lock } finally { Pop-Location }
if ($LASTEXITCODE) { throw 'pip could not install the packages' }

if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
  Write-Host 'Node.js was not found, so the desktop window is not set up. Without it you can use AutoRobot in a browser:'
  Write-Host "  & `"$python`" -m autorobot serve"
  exit 0
}
$lock = Join-Path $root 'app\package-lock.json'
$done = Join-Path $shell 'done.txt'
$hash = (Get-FileHash $lock).Hash
if (-not (Test-Path $done) -or (Get-Content $done -Raw).Trim() -ne $hash) {
  Write-Host "Installing Electron to $shell"
  New-Item -ItemType Directory -Force $shell | Out-Null
  Copy-Item $lock, (Join-Path $root 'app\package.json') $shell
  Push-Location $shell
  try {
    npm ci --no-fund --no-audit --loglevel error
    if ($LASTEXITCODE) { throw 'npm could not install the packages' }
    node node_modules\electron\install.js
    if ($LASTEXITCODE) { throw 'Electron could not be downloaded' }
  } finally { Pop-Location }
  $hash | Out-File -Encoding ascii $done
}
Write-Host 'Done. Open AutoRobot.cmd to start.'
