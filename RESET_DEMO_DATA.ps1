param(
    [switch]$WithOptimize
)

$ErrorActionPreference = "Stop"
$RepoRoot = $PSScriptRoot
$PyExe = Join-Path $RepoRoot "backend\.venv\Scripts\python.exe"

if (-not (Test-Path $PyExe)) {
    Write-Error "Backend virtualenv not found at $PyExe. Create it and install backend/requirements.txt first."
}

$Env:PYTHONUNBUFFERED = "1"
Push-Location (Join-Path $RepoRoot "backend")
try {
    $ArgsList = @((Join-Path $RepoRoot "scripts\reset_demo_data.py"))
    if ($WithOptimize) {
        $ArgsList += "--with-optimize"
    }
    & $PyExe @ArgsList
    if ($LASTEXITCODE -ne 0) {
        exit $LASTEXITCODE
    }
}
finally {
    Pop-Location
}
