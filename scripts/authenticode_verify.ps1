# Dot-source this helper. Verification does not add or trust any certificate.
if (-not ('YTDownloader.Release.AuthenticodeVerification' -as [type])) {
    Add-Type -AssemblyName System.Security -ErrorAction Stop
    $authenticodeReferences = @('System.Security')
    if ($PSVersionTable.PSEdition -eq 'Core') {
        Add-Type -AssemblyName System.Security.Cryptography.Pkcs -ErrorAction Stop
        $authenticodeReferences = @(
            [System.Security.Cryptography.Pkcs.SignedCms].Assembly.Location,
            [System.Security.Cryptography.SHA256].Assembly.Location,
            [System.Security.Cryptography.X509Certificates.X509Certificate2].Assembly.Location
        ) | Select-Object -Unique
    }
    Add-Type -Path (Join-Path $PSScriptRoot 'AuthenticodeVerification.cs') -ReferencedAssemblies $authenticodeReferences -ErrorAction Stop
}

function Get-VerifiedAuthenticodeSignature {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)]
        [string]$LiteralPath,
        [Parameter(Mandatory = $true)]
        [ValidatePattern('^[0-9A-Fa-f]{40}$')]
        [string]$CertificateThumbprint
    )

    $ErrorActionPreference = 'Stop'
    $resolvedPath = (Resolve-Path -LiteralPath $LiteralPath -ErrorAction Stop).Path
    $verified = [YTDownloader.Release.AuthenticodeVerification]::Verify($resolvedPath, $CertificateThumbprint)
    $windows = Get-AuthenticodeSignature -LiteralPath $resolvedPath -ErrorAction Stop
    if (-not $windows.SignerCertificate -or $windows.SignerCertificate.Thumbprint -ne $CertificateThumbprint) {
        throw "Windows reports a different or missing signer for $resolvedPath."
    }
    $timestampCertificate = $null
    if ($windows.TimeStamperCertificate) {
        $timestampCertificate = [pscustomobject]@{
            Subject = $windows.TimeStamperCertificate.Subject
            Thumbprint = $windows.TimeStamperCertificate.Thumbprint
        }
    }
    [pscustomobject]@{
        Subject = $verified.Subject
        Thumbprint = $verified.Thumbprint
        FileSha256 = $verified.FileSha256
        DigestAlgorithm = $verified.DigestAlgorithm
        FileDigestVerified = $verified.FileDigestVerified
        CmsSignatureVerified = $verified.CmsSignatureVerified
        WindowsTrustStatus = [string]$windows.Status
        WindowsTrustStatusMessage = $windows.StatusMessage
        TimestampCertificate = $timestampCertificate
        TimestampVerified = $false
    }
}
