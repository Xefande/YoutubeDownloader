param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("Preflight", "Sign", "Verify", "SignSetup", "VerifySetup")]
    [string]$Mode,
    [string]$ReleaseDirectory,
    [Parameter(Mandatory = $true)]
    [ValidatePattern('^[0-9A-Fa-f]{40}$')]
    [string]$CertificateThumbprint,
    [string]$SignToolPath,
    [string]$TimestampServer = "http://timestamp.digicert.com"
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
# Python-launched Windows PowerShell may inherit PowerShell 7's module path.
# Load this host's security provider before accessing its Cert: drive.
Import-Module (Join-Path $PSHOME "Modules\Microsoft.PowerShell.Security\Microsoft.PowerShell.Security.psd1") -ErrorAction Stop
$CertificateThumbprint = $CertificateThumbprint.ToUpperInvariant()
. (Join-Path $PSScriptRoot "authenticode_verify.ps1")

function Get-SignTool {
    if ($SignToolPath) { return (Get-Item -LiteralPath $SignToolPath -ErrorAction Stop).FullName }
    $command = Get-Command signtool.exe -ErrorAction SilentlyContinue
    if ($command) { return $command.Source }
    $sdk = Join-Path ${env:ProgramFiles(x86)} "Windows Kits\10\bin"
    $candidates = @(Get-ChildItem -LiteralPath $sdk -Directory -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -match '^\d+\.\d+\.\d+\.\d+$' } |
        Sort-Object { [Version]$_.Name } -Descending |
        ForEach-Object { Join-Path $_.FullName "x64\signtool.exe" } |
        Where-Object { Test-Path -LiteralPath $_ -PathType Leaf })
    if (-not $candidates.Count) { throw "Windows SDK x64 SignTool is required. Pass -SignToolPath if necessary." }
    return $candidates[0]
}

function Invoke-Signing([string]$Tool, [string]$Path) {
    $ErrorActionPreference = "Continue"
    $log = & $Tool sign /fd SHA256 /sha1 $CertificateThumbprint /s My `
        /tr $TimestampServer /td SHA256 $Path 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) { throw "Signing or timestamping failed for ${Path}: $log" }
}

if ($Mode -in @("Preflight", "Sign", "SignSetup")) {
    $certificate = Get-Item -LiteralPath "Cert:\CurrentUser\My\$CertificateThumbprint"
    if (-not $certificate.HasPrivateKey -or $certificate.Subject -ne "CN=Xefande" -or
        $certificate.Issuer -ne $certificate.Subject -or $certificate.NotBefore -gt (Get-Date) -or
        $certificate.NotAfter -le (Get-Date)) {
        throw "A current self-signed Xefande code-signing certificate with a private key is required."
    }
    if (@($certificate.EnhancedKeyUsageList | Where-Object { $_.ObjectId -eq "1.3.6.1.5.5.7.3.3" }).Count -eq 0) {
        throw "The certificate is not valid for code signing."
    }
    $tool = Get-SignTool
    if ($Mode -eq "Preflight") {
        [ordered]@{ publisher = $certificate.Subject; certificate_thumbprint = $CertificateThumbprint } | ConvertTo-Json
        exit 0
    }
}

if (-not $ReleaseDirectory) { throw "A release directory is required for signing or verification." }
$folder = (Get-Item -LiteralPath $ReleaseDirectory).FullName
if ($Mode -in @("SignSetup", "VerifySetup")) {
    $setup = Join-Path $folder "YouTube-Downloader-Setup.exe"
    if ($Mode -eq "SignSetup") { Invoke-Signing -Tool $tool -Path $setup }
    Get-VerifiedAuthenticodeSignature -LiteralPath $setup -CertificateThumbprint $CertificateThumbprint | ConvertTo-Json -Depth 8
    exit 0
}
$publicCertificatePath = Join-Path $folder "publisher.cer"
$relativeFiles = @("app/YTDownloader.exe", "install.ps1", "shortcuts.ps1")
if ($Mode -eq "Sign") {
    if (Test-Path -LiteralPath $publicCertificatePath) { throw "Refusing to overwrite publisher.cer." }
    [IO.File]::WriteAllBytes($publicCertificatePath, $certificate.Export([Security.Cryptography.X509Certificates.X509ContentType]::Cert))
    foreach ($relative in $relativeFiles) {
        $path = Join-Path $folder $relative
        if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Missing signing input: $relative" }
        Invoke-Signing -Tool $tool -Path $path
    }
}

$publicCertificate = New-Object Security.Cryptography.X509Certificates.X509Certificate2($publicCertificatePath)
if ($publicCertificate.Thumbprint -ne $CertificateThumbprint -or $publicCertificate.Subject -ne "CN=Xefande" -or
    $publicCertificate.Issuer -ne $publicCertificate.Subject -or $publicCertificate.HasPrivateKey) {
    throw "Public signing certificate does not match the expected self-signed Xefande identity."
}
$files = [ordered]@{}
foreach ($relative in $relativeFiles) {
    $result = Get-VerifiedAuthenticodeSignature -LiteralPath (Join-Path $folder $relative) -CertificateThumbprint $CertificateThumbprint
    $files[$relative] = $result
}
[ordered]@{
    kind = "self-signed"
    publisher = $publicCertificate.Subject
    certificate_thumbprint = $CertificateThumbprint
    certificate_file = "publisher.cer"
    certificate_sha256 = (Get-FileHash -LiteralPath $publicCertificatePath -Algorithm SHA256).Hash.ToLowerInvariant()
    windows_trust = "not automatically trusted; no trusted root is installed"
    files = $files
} | ConvertTo-Json -Depth 8
