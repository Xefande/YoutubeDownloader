param(
    [string]$ReleaseDirectory,
    [string]$PythonExecutable
)

$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$pythonArgs = @()
if (-not $PythonExecutable) {
    $buildPython = Join-Path $root ".venv-release\Scripts\python.exe"
    if (Test-Path -LiteralPath $buildPython) { $PythonExecutable = $buildPython }
    else { $PythonExecutable = "py"; $pythonArgs = @("-3") }
}
$validateArgs = @("-B", (Join-Path $PSScriptRoot "release_tools.py"), "validate")
if ($ReleaseDirectory) { $validateArgs += @("--release", $ReleaseDirectory) }
& $PythonExecutable @pythonArgs @validateArgs
if ($LASTEXITCODE -ne 0) { throw "Release validation failed (exit $LASTEXITCODE)." }
