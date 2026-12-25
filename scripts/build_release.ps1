param(
    [string]$OutputDirectory,
    [string]$ToolsDirectory,
    [Parameter(Mandatory = $true)]
    [string]$SigningCertificateThumbprint,
    [string]$SignToolPath,
    [string]$TimestampServer = "http://timestamp.digicert.com"
)

$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$buildPython = Join-Path $root ".venv-release\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $buildPython)) {
    py -3.12 -m venv (Join-Path $root ".venv-release")
    if ($LASTEXITCODE -ne 0) { throw "Could not create Python 3.12 release environment." }
}
& $buildPython -m pip --isolated install --disable-pip-version-check --require-hashes --only-binary=:all: --index-url https://pypi.org/simple -r (Join-Path $root "buildcore\provenance\windows.lock")
if ($LASTEXITCODE -ne 0) { throw "Release dependency installation failed (exit $LASTEXITCODE)." }
& $buildPython -m pip check
if ($LASTEXITCODE -ne 0) { throw "Incompatible build dependencies." }
& (Join-Path $PSScriptRoot "run_tests.ps1") -PythonExecutable $buildPython
$buildArgs = @("-B", (Join-Path $PSScriptRoot "release_tools.py"), "build")
if ($OutputDirectory) { $buildArgs += @("--output", $OutputDirectory) }
if ($ToolsDirectory) { $buildArgs += @("--tools", $ToolsDirectory) }
$buildArgs += @("--signing-certificate-thumbprint", $SigningCertificateThumbprint,
                "--timestamp-server", $TimestampServer)
if ($SignToolPath) { $buildArgs += @("--signtool", $SignToolPath) }
& $buildPython @buildArgs
if ($LASTEXITCODE -ne 0) { throw "Release build failed (exit $LASTEXITCODE)." }
