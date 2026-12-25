param()

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
Import-Module (Join-Path $PSHOME "Modules\Microsoft.PowerShell.Security\Microsoft.PowerShell.Security.psd1") -ErrorAction Stop
$subject = "CN=Xefande"
$friendlyName = "YouTube Downloader self-signing (Xefande)"
$existing = @(Get-ChildItem Cert:\CurrentUser\My -CodeSigningCert | Where-Object {
    $_.Subject -eq $subject -and $_.FriendlyName -eq $friendlyName -and
    $_.HasPrivateKey -and $_.NotAfter -gt (Get-Date).AddDays(30)
})
if ($existing.Count -gt 1) {
    throw "Multiple matching certificates exist. Select the intended thumbprint explicitly for the build."
}
if ($existing.Count -eq 1) {
    $certificate = $existing[0]
} else {
    # The key stays in the current user's personal store. No root/publisher trust is added.
    $certificate = New-SelfSignedCertificate -Type CodeSigningCert -Subject $subject `
        -FriendlyName $friendlyName -CertStoreLocation Cert:\CurrentUser\My `
        -KeyAlgorithm RSA -KeyLength 3072 -HashAlgorithm SHA256 -KeyUsage DigitalSignature `
        -KeyExportPolicy NonExportable -NotAfter (Get-Date).AddYears(5)
}
$privateRsa = [Security.Cryptography.X509Certificates.RSACertificateExtensions]::GetRSAPrivateKey($certificate)
try {
    if (-not ($privateRsa -is [Security.Cryptography.RSACng]) -or
        $privateRsa.Key.ExportPolicy -ne [Security.Cryptography.CngExportPolicies]::None) {
        throw "The matching certificate does not have the expected non-exportable CNG key."
    }
} finally {
    if ($privateRsa) { $privateRsa.Dispose() }
}
[ordered]@{
    subject = $certificate.Subject
    thumbprint = $certificate.Thumbprint
    not_after_utc = $certificate.NotAfter.ToUniversalTime().ToString("o")
    store = "CurrentUser/My"
    trust = "self-signed; not automatically trusted by Windows"
} | ConvertTo-Json
