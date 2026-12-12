# Runs scripts/sandbox.py on Sean's Windows computer with an environment Windows won't block.
#   scripts\sandbox.ps1 doctor
#   scripts\sandbox.ps1 run S02 S07 --by agent --keep
# It finds an installed Python 3.12+ whose folder has a real python3.exe (not the Microsoft Store
# stub), puts that folder first on PATH for this one process, and runs the runner with it. The
# runner then points uv at that same Python. Nothing is changed outside this process.
# Smart App Control blocks the Pythons uv downloads itself; this never uses those. If a block
# popup appears anyway, stop and read .claude/skills/run-live-tests-on-seans-windows/SKILL.md.
$ErrorActionPreference = 'Stop'
$candidates = @()
$candidates += ($env:PATH -split ';' | Where-Object { $_ -and $_ -notmatch 'WindowsApps' })
$candidates += (Join-Path $env:LOCALAPPDATA 'Python\bin')
$bin = $candidates | Where-Object { (Test-Path (Join-Path $_ 'python3.exe')) -and (Test-Path (Join-Path $_ 'python.exe')) } |
    Where-Object { $_ -notmatch '\\uv\\python\\|\\\.venv\\' } | Select-Object -First 1
if (-not $bin) {
    Write-Error 'No installed Python with a real python3.exe found (not WindowsApps, not uv-downloaded). Install Python 3.12+ from python.org or the Python install manager, then retry.'
}
$saved = @{ PATH = $env:PATH; UV_PYTHON = $env:UV_PYTHON; UV_PYTHON_PREFERENCE = $env:UV_PYTHON_PREFERENCE; UV_PYTHON_DOWNLOADS = $env:UV_PYTHON_DOWNLOADS }
try {
    $env:PATH = "$bin;$env:PATH"
    $env:UV_PYTHON = Join-Path $bin 'python.exe'
    $env:UV_PYTHON_PREFERENCE = 'only-system'
    $env:UV_PYTHON_DOWNLOADS = 'never'
    $root = Split-Path -Parent $PSScriptRoot
    Push-Location $root
    try {
        # The runner writes progress to stderr. With 'Stop', PowerShell 5.1 would turn the first
        # such line into a terminating error and abort the run, so relax it for this one call.
        $ErrorActionPreference = 'Continue'
        & (Join-Path $bin 'python3.exe') (Join-Path $PSScriptRoot 'sandbox.py') @args 2>&1 | ForEach-Object { "$_" }
        $code = $LASTEXITCODE
        $ErrorActionPreference = 'Stop'
        exit $code
    } finally { Pop-Location }
} finally {
    foreach ($k in $saved.Keys) { if ($null -eq $saved[$k]) { Remove-Item "Env:$k" -ErrorAction SilentlyContinue } else { Set-Item "Env:$k" $saved[$k] } }
}
