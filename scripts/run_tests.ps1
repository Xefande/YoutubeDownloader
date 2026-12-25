param(
    [switch]$SkipCompile,
    [string]$PythonExecutable
)

$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$pythonArgs = @()
if ([string]::IsNullOrWhiteSpace($PythonExecutable)) {
    $releasePython = Join-Path $root ".venv-release\Scripts\python.exe"
    if ($env:VIRTUAL_ENV -and (Test-Path -LiteralPath (Join-Path $env:VIRTUAL_ENV "Scripts\python.exe"))) {
        $PythonExecutable = Join-Path $env:VIRTUAL_ENV "Scripts\python.exe"
    } elseif (Test-Path -LiteralPath $releasePython) {
        $PythonExecutable = $releasePython
    } else {
        $PythonExecutable = "py"
        $pythonArgs = @("-3")
    }
}
$oldDontWriteBytecode = $env:PYTHONDONTWRITEBYTECODE
Push-Location $root
try {
    $env:PYTHONDONTWRITEBYTECODE = "1"
    if (-not $SkipCompile) {
        & $PythonExecutable @pythonArgs -B -c "from pathlib import Path; paths = [Path('vod_downloader.py'), *Path('yt_downloader').rglob('*.py'), *Path('scripts').rglob('*.py')]; [compile(p.read_text(encoding='utf-8-sig'), str(p), 'exec') for p in paths]"
        if ($LASTEXITCODE -ne 0) { throw "Python syntax validation failed (exit $LASTEXITCODE)." }
    }
    & $PythonExecutable @pythonArgs -B -m unittest discover -s tests
    if ($LASTEXITCODE -ne 0) { throw "Unit tests failed (exit $LASTEXITCODE)." }
} finally {
    $env:PYTHONDONTWRITEBYTECODE = $oldDontWriteBytecode
    Pop-Location
}
