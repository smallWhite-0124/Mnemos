$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

$electron = Join-Path $root "desktop\node_modules\electron\dist\electron.exe"
if (Test-Path -LiteralPath $electron) {
    Start-Process -FilePath $electron -ArgumentList @("`"$(Join-Path $root 'desktop')`"") -WorkingDirectory $root
    exit 0
}

$python = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    py -3 -m venv .venv
    & $python -m pip install -e .
}
& $python -m mnemos @args