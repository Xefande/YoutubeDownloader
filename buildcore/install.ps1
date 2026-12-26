param(
    [ValidateSet("Install", "Uninstall")]
    [string]$Mode = "Install",
    [switch]$SkipShortcuts,
    [switch]$ConfirmRemoval
)

$ErrorActionPreference = "Stop"
$appName = "YouTube Downloader"
$appId = "Xefandez.VODDownloader"
$legacyName = "YTDownloader"
$legacyNames = @("YTDownloader", "Xefandez VOD Downloader")
if ([string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) { throw "LOCALAPPDATA is not set." }
$localRoot = [System.IO.Path]::GetFullPath($env:LOCALAPPDATA)
$target = [System.IO.Path]::GetFullPath((Join-Path $localRoot $legacyName))
if ([System.IO.Directory]::GetParent($target).FullName -ne $localRoot.TrimEnd('\')) {
    throw "Unexpected installation target: $target"
}
if ((Test-Path -LiteralPath $target) -and ((Get-Item -LiteralPath $target).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
    throw "The installation target must not be a junction or symbolic link: $target"
}

$payloadNames = @("YTDownloader.exe", "deno.exe", "ffmpeg.exe", "ffprobe.exe", "ffplay.exe", "release-info.json", "YouTube-Downloader.ico")
$configName = "vod_downloader.config.json"
$instanceName = ".installation-id"
$desktop = [Environment]::GetFolderPath("Desktop")
$programs = [Environment]::GetFolderPath("Programs")
$menu = if ($programs) { Join-Path $programs $appName } else { $null }
$legacyMenus = if ($programs) { @($legacyNames | ForEach-Object { Join-Path $programs $_ }) } else { @() }
$executable = Join-Path $target "YTDownloader.exe"
$shortcutIcon = Join-Path $target "YouTube-Downloader.ico"
$registration = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Xefandez.VODDownloader"
$maintenanceScript = Join-Path $target "support\install.ps1"
$support = [ordered]@{
    "support\install.ps1" = "install.ps1"
    "support\shortcuts.ps1" = "shortcuts.ps1"
    "docs\AGENT_INTEGRATION.md" = "docs\AGENT_INTEGRATION.md"
    "docs\AGENT_INTEGRATION_HU.md" = "docs\AGENT_INTEGRATION_HU.md"
    "docs\USER_GUIDE.md" = "docs\USER_GUIDE.md"
    "docs\USER_GUIDE_HU.md" = "docs\USER_GUIDE_HU.md"
    "docs\AI_COMMAND.md" = "docs\AI_COMMAND.md"
    "docs\TECHNICAL_GUIDE.md" = "docs\TECHNICAL_GUIDE.md"
    "examples\agent-stdio.json" = "examples\agent-stdio.json"
    "examples\client_example.py" = "examples\client_example.py"
    "examples\ClientExample.cs" = "examples\ClientExample.cs"
    "support\FFmpeg-LICENSE.txt" = "provenance\vendor\FFmpeg-LICENSE.txt"
    "support\FFmpeg-README.txt" = "provenance\vendor\FFmpeg-README.txt"
    "support\Deno-LICENSE.md" = "provenance\vendor\Deno-LICENSE.md"
    "support\sources.json" = "provenance\vendor\sources.json"
    "support\runtime-dependencies.json" = "provenance\runtime-dependencies.json"
}
$receipt = ".setup-files.json"
$ownFiles = @{}
$folders = @("support", "docs", "examples")

function Stop-SetupConflict([string]$Name) {
    # The windowed installer reads only this marker and a package-defined relative name.
    Write-Output "YTD_SETUP_CONFLICT=$Name"
    throw "A file has been edited or belongs to another application. Existing data preserved: $Name"
}

function Get-SetupFileDigest([string]$Path) {
    $stream = [IO.File]::OpenRead($Path)
    $sha = [Security.Cryptography.SHA256]::Create()
    try { return [BitConverter]::ToString($sha.ComputeHash($stream)).Replace("-", "") }
    finally { $sha.Dispose(); $stream.Dispose() }
}

function Set-ApplicationRegistration {
    $hostPath = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
    $uninstall = '"{0}" -NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "{1}" -Mode Uninstall -ConfirmRemoval' -f $hostPath, $maintenanceScript
    $values = @{
        DisplayName = $appName
        DisplayVersion = [string]$releaseInfo.version
        DisplayIcon = $executable + ",0"
        Publisher = "Xefande"
        InstallLocation = $target
        UninstallString = $uninstall
    }
    if (-not (Test-Path -LiteralPath $registration)) { New-Item -Path $registration -Force | Out-Null }
    foreach ($key in $values.Keys) {
        New-ItemProperty -LiteralPath $registration -Name $key -Value $values[$key] -PropertyType String -Force | Out-Null
    }
    foreach ($key in @("NoModify","NoRepair")) {
        New-ItemProperty -LiteralPath $registration -Name $key -Value 1 -PropertyType DWord -Force | Out-Null
    }
}

if ($ConfirmRemoval) {
    if ($Mode -ne "Uninstall" -or $PSCommandPath -ne $maintenanceScript) { throw "Incorrect removal entry point." }
}
if ($ConfirmRemoval -or ($Mode -eq "Uninstall" -and -not $SkipShortcuts)) {
    Add-Type -AssemblyName System.Windows.Forms
    $answer = [Windows.Forms.MessageBox]::Show("Remove YouTube Downloader and delete all its local profiles, saved account connections and job history? Your downloaded files and online accounts will be kept.", "Uninstall YouTube Downloader", "YesNo", "Warning", "Button2")
    if ($answer -ne "Yes") { return }
}

function Get-OverrideVersion([string]$Path) {
    $versionPath = Join-Path $Path "yt_dlp\version.py"
    if (-not (Test-Path -LiteralPath $versionPath -PathType Leaf)) { return $null }
    # Read the declared version as data. Never execute an installed Python override.
    $content = Get-Content -LiteralPath $versionPath -Raw -Encoding UTF8
    $match = [regex]::Match($content, '(?m)^__version__\s*=\s*[''"](?<version>\d+(?:\.\d+){2,3})[''"]\s*(?:#.*)?$')
    $parsed = $null
    if ($match.Success -and [Version]::TryParse($match.Groups['version'].Value, [ref]$parsed)) { return $parsed }
    return $null
}

if (-not $SkipShortcuts) { . (Join-Path $PSScriptRoot "shortcuts.ps1") }

if ($Mode -eq "Install") {
    $source = Join-Path $PSScriptRoot "app"
    foreach ($name in ($payloadNames + $configName)) {
        $path = Join-Path $source $name
        if (-not (Test-Path -LiteralPath $path -PathType Leaf) -or (Get-Item -LiteralPath $path).Length -eq 0) {
            throw "Missing or empty release file: $path"
        }
    }
    $releaseInfo = Get-Content -LiteralPath (Join-Path $source "release-info.json") -Raw -Encoding UTF8 | ConvertFrom-Json
    foreach ($name in $support.Values) {
        $extra = Get-Item -LiteralPath (Join-Path $PSScriptRoot $name)
        if ($extra.PSIsContainer -or $extra.Length -eq 0) { throw "Missing or empty setup file: $name" }
    }
    $bundledVersion = $null
    if ($releaseInfo.name -ne $appName -or $releaseInfo.app_id -ne $appId -or
            -not [Version]::TryParse([string]$releaseInfo.bundled_yt_dlp_version, [ref]$bundledVersion)) {
        throw "Invalid package identity or bundled yt-dlp version in release-info.json."
    }
}

function Enter-ProfileLease {
    $profileLock = Join-Path $target "profiles.lock"
    if (Test-Path -LiteralPath $profileLock) {
        $lockEntry = Get-Item -LiteralPath $profileLock -Force
        if ($lockEntry.PSIsContainer -or ($lockEntry.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            Stop-SetupConflict "profiles.lock"
        }
    }
    $script:profileLease = [IO.File]::Open($profileLock, "OpenOrCreate", "ReadWrite", "None")
}

function Get-LegacyRemovalFiles {
    if ($recognized -or $previousFiles -or "YTDownloader.exe" -in $replaced -or $configName -in $created) { return }
    $files = @(Get-ProfileRemovalFiles)
    if ("profiles.json" -notin $files) { return }
    if ("vault\bindings.dat" -notin $files -and -not (Test-Path -LiteralPath (Join-Path $target "profiles.lock"))) { return }
    try {
        $profiles = Get-Content -LiteralPath (Join-Path $target "profiles.json") -Raw -Encoding UTF8 | ConvertFrom-Json
        $config = Get-Content -LiteralPath (Join-Path $target $configName) -Raw -Encoding UTF8 | ConvertFrom-Json
        if (($profiles.schema_version -is [int] -or $profiles.schema_version -is [long]) -and
            $profiles.schema_version -eq 1 -and $profiles.profiles.default -is [PSCustomObject] -and
            $config.out_dir -is [string] -and $config.quality_label -is [string]) { return $files }
    } catch { }
    throw "Cannot safely identify legacy profiles. Existing files preserved."
}

function Install-Payload {
    $override = Join-Path $target "_pydeps"
    $backupOverride = $false
    if (Test-Path -LiteralPath $override) {
        $overrideItem = Get-Item -LiteralPath $override
        if (-not $overrideItem.PSIsContainer -or ($overrideItem.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw "The Python tool override must be an ordinary directory: $override"
        }
        $overrideVersion = Get-OverrideVersion $override
        # Equal/older/unknown overrides can shadow the refreshed bundled dependencies.
        # Preserve newer folders in place. Windows loads only a verified engine generation.
        $backupOverride = $null -eq $overrideVersion -or $overrideVersion -le $bundledVersion
    }
    # Stage first, then replace each managed binary with rollback on locked-file/copy failures.
    $transaction = Join-Path $target (".install-" + [Guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Path $transaction | Out-Null
    $replaced = New-Object 'System.Collections.Generic.List[string]'
    $created = New-Object 'System.Collections.Generic.List[string]'
    $safeCleanup = $false
    $overrideBackup = $null
    $retired = @{}
    $registrationStarted = $false
    try {
        $installNames = @($payloadNames)
        if (-not (Test-Path -LiteralPath (Join-Path $target $configName))) { $installNames += $configName }
        foreach ($name in $installNames) {
            Copy-Item -LiteralPath (Join-Path $source $name) -Destination (Join-Path $transaction $name)
        }
        foreach ($folder in $folders) {
            [IO.Directory]::CreateDirectory((Join-Path $target $folder)) | Out-Null
            [IO.Directory]::CreateDirectory((Join-Path $transaction $folder)) | Out-Null
        }
        $nextFiles = [ordered]@{}
        foreach ($name in $support.Keys) {
            $staged = Join-Path $transaction $name
            Copy-Item -LiteralPath (Join-Path $PSScriptRoot $support[$name]) -Destination $staged
            $nextFiles[$name] = Get-SetupFileDigest $staged
        }
        [IO.File]::WriteAllText((Join-Path $transaction $receipt), ($nextFiles | ConvertTo-Json))
        $installNames += @($support.Keys) + $receipt
        foreach ($name in $installNames) {
            $destination = Join-Path $target $name
            if (Test-Path -LiteralPath $destination) {
                Move-Item -LiteralPath $destination -Destination (Join-Path $transaction ($name + ".previous"))
                $replaced.Add($name)
            } else { $created.Add($name) }
            Move-Item -LiteralPath (Join-Path $transaction $name) -Destination $destination
        }
        if ($backupOverride) {
            $overrideBackup = Join-Path $target ("_pydeps.before-upgrade-" + [Guid]::NewGuid().ToString("N"))
            Move-Item -LiteralPath $override -Destination $overrideBackup
        }
        # A repair keeps profiles and the installation identity.
        $identity = Join-Path $target $instanceName
        if (-not (Test-Path -LiteralPath $identity)) {
            # 1.5.7 removed its payload and identity but kept private state.
            $vault = Get-Item -LiteralPath (Join-Path $target "vault") -Force -ErrorAction SilentlyContinue
            if ($vault -and (-not $vault.PSIsContainer -or ($vault.Attributes -band [IO.FileAttributes]::ReparsePoint))) {
                Stop-SetupConflict "vault"
            }
            $legacyFiles = @(Get-LegacyRemovalFiles)
            if ($legacyFiles.Count) {
                Enter-ProfileLease
                foreach ($name in (Get-LegacyRemovalFiles)) {
                    $backup = Join-Path $transaction ([Guid]::NewGuid().ToString("N"))
                    [IO.File]::Move((Join-Path $target $name), $backup)
                    $retired[$name] = $backup
                }
            } elseif (Test-Path -LiteralPath (Join-Path $target "vault\bindings.dat")) {
                throw "Cannot safely identify a previous uninstall. Existing account data preserved."
            }
            $freshIdentity = Join-Path $transaction $instanceName
            [IO.File]::WriteAllText($freshIdentity, [Guid]::NewGuid().ToString("D"))
            [IO.File]::Move($freshIdentity, $identity)
            $created.Add($instanceName)
        }
        if (-not $SkipShortcuts) {
            $registrationStarted = $true
            Set-ApplicationRegistration
        }
        $safeCleanup = $true
    } catch {
        foreach ($name in $retired.Keys) {
            [IO.File]::Move($retired[$name], (Join-Path $target $name))
        }
        if ($overrideBackup -and (Test-Path -LiteralPath $overrideBackup)) {
            Move-Item -LiteralPath $overrideBackup -Destination $override
        }
        foreach ($name in $created) {
            $path = Join-Path $target $name
            if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path -Force }
        }
        foreach ($name in $replaced) {
            $path = Join-Path $target $name
            if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path -Force }
            Move-Item -LiteralPath (Join-Path $transaction ($name + ".previous")) -Destination $path
        }
        if ($registrationStarted -and (Test-Path -LiteralPath $registration)) {
            if (-not $existing) {
                Remove-Item -LiteralPath $registration -Force
            } else {
                foreach ($key in @("DisplayName","DisplayVersion","DisplayIcon","Publisher","InstallLocation","UninstallString","NoModify","NoRepair")) {
                    if ($null -ne $existing.$key) { Set-ItemProperty -LiteralPath $registration -Name $key -Value $existing.$key }
                    else { Remove-ItemProperty -LiteralPath $registration -Name $key -ErrorAction SilentlyContinue }
                }
            }
        }
        $safeCleanup = $true
        throw
    } finally {
        # The transaction is created directly inside the checked application directory.
        $resolvedTransaction = [System.IO.Path]::GetFullPath($transaction)
        if ([System.IO.Directory]::GetParent($resolvedTransaction).FullName -ne $target) {
            throw "Unexpected transaction cleanup path."
        }
        # Keep recovery copies if rollback itself failed.
        if ($safeCleanup) {
            Remove-Item -LiteralPath $resolvedTransaction -Recurse -Force
        }
    }
    if (-not $SkipShortcuts) {
        $pinned = if ($env:APPDATA) { Join-Path $env:APPDATA "Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar" } else { $null }
        try {
            Install-AppShortcuts -Desktop $desktop -Programs $programs -PinnedDirectory $pinned -Target $executable -IconPath $shortcutIcon -AppName $appName -AppId $appId -LegacyNames $legacyNames
        } catch {
            Write-Warning "Installed the application, but could not create every shortcut. Open $executable directly."
            exit 3
        }
    }
    if ($overrideBackup) { Write-Host "Older or unrecognized Python tools preserved at $overrideBackup. The bundled yt-dlp is now active." }
    if ($retired.Count) {
        Write-Host "Removed profile data left by an earlier uninstall. Downloads were kept."
    }
    Write-Host "Installed $appName in $target. Existing global settings and downloads were preserved."
}

function Get-ProfileRemovalFiles {
    # Never follow links, recurse into arbitrary output folders or use a
    # machine-wide path. Only the installed application's own home is in scope.
    foreach ($entry in (Get-ChildItem -LiteralPath $target -Force)) {
        $name = $entry.Name
        if ($name -notin @("profiles.json", "profiles.json.bak", "profiles.delete-pending", "vault", "state")) { continue }
        $folder = $name -in @("vault", "state")
        if ($entry.PSIsContainer -ne $folder -or ($entry.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            Stop-SetupConflict $name
        }
        if (-not $folder) {
            $name
            continue
        }
        foreach ($child in (Get-ChildItem -LiteralPath $entry.FullName -Force)) {
            if ($name -eq "vault" -and $child.Name -match '^bindings(?:\.revoked-[a-f0-9]{32})?\.dat$') {
                if ($child.PSIsContainer -or ($child.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
                    Stop-SetupConflict "vault\$($child.Name)"
                }
                "vault\$($child.Name)"
            } elseif ($name -eq "state" -and $child.Name -match '^[a-f0-9]{20}$') {
                if (-not $child.PSIsContainer -or ($child.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
                    Stop-SetupConflict "state\$($child.Name)"
                }
                foreach ($db in (Get-ChildItem -LiteralPath $child.FullName -Force)) {
                    if ($db.Name -notmatch '^jobs\.sqlite3(?:-wal|-shm|-journal)?$') { continue }
                    if ($db.PSIsContainer -or ($db.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
                        Stop-SetupConflict "state\$($child.Name)\$($db.Name)"
                    }
                    "state\$($child.Name)\$($db.Name)"
                }
            }
        }
    }
}

function Uninstall-Payload {
    if (-not $recognized) {
        Write-Host "No recognized installation found. Existing data preserved."
        return
    }
    $identity = Join-Path $target $instanceName
    # A worker can be running its final cleanup after releasing the tools lease.
    # Refuse a busy payload before invalidating its user-bound installation ID.
    Enter-ProfileLease
    $removal = @(Get-ProfileRemovalFiles) + @($payloadNames) + @($ownFiles.Keys)
    if (Test-Path -LiteralPath (Join-Path $target $receipt) -PathType Leaf) { $removal += $receipt }
    foreach ($name in ($removal + $instanceName)) {
        $path = Join-Path $target $name
        if (Test-Path -LiteralPath $path -PathType Leaf) {
            $probe = [IO.File]::Open($path, "Open", "ReadWrite", "None")
            $probe.Dispose()
        }
    }
    # Explicit managed-file list: never recursively delete a user's output directory.
    foreach ($name in $removal) {
        $path = Join-Path $target $name
        if (Test-Path -LiteralPath $path -PathType Leaf) { Remove-Item -LiteralPath $path -Force }
    }
    foreach ($folder in ($folders + "vault")) {
        $path = Join-Path $target $folder
        if ((Test-Path -LiteralPath $path -PathType Container) -and @(Get-ChildItem -LiteralPath $path -Force).Count -eq 0) {
            [IO.Directory]::Delete($path, $false)
        }
    }
    if (Test-Path -LiteralPath $identity -PathType Leaf) {
        Remove-Item -LiteralPath $identity -Force
    }
    if (-not $SkipShortcuts) {
        if ((Get-ItemProperty -LiteralPath $registration -ErrorAction SilentlyContinue).InstallLocation -eq $target) {
            Remove-Item -LiteralPath $registration -Force
        }
        if ($desktop) {
            foreach ($name in (@($appName) + $legacyNames)) {
                Remove-OwnedShortcut -Path (Join-Path $desktop "$name.lnk") -Target $executable
            }
        }
        foreach ($folder in (@($menu) + $legacyMenus)) {
            if ($folder -and (Test-Path -LiteralPath $folder)) {
                foreach ($name in (@($appName) + $legacyNames)) {
                    Remove-OwnedShortcut -Path (Join-Path $folder "$name.lnk") -Target $executable
                }
                if (@(Get-ChildItem -LiteralPath $folder -Force).Count -eq 0) { Remove-Item -LiteralPath $folder }
            }
        }
    }
    $profileLease.Dispose()
    Remove-Item -LiteralPath (Join-Path $target "profiles.lock") -Force
    Write-Host "Removed $appName, local profiles, account connections and job history. Downloads were kept."
}

# FileShare.None coordinates with the app's shared download and exclusive update handles.
$lease = $null
$profileLease = $null
try {
    if ($Mode -eq "Install") {
        [IO.Directory]::CreateDirectory($target) | Out-Null
    }
    if ($Mode -eq "Install" -or (Test-Path -LiteralPath $target)) {
        if ((Get-Item -LiteralPath $target -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw "Unexpected installation directory link."
        }
        $lockPath = Join-Path $target ".yt-tools.lock"
        if ((Test-Path -LiteralPath $lockPath) -and ((Get-Item -LiteralPath $lockPath -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw "Unexpected installation lock link."
        }
        $lease = [IO.File]::Open((Join-Path $target ".yt-tools.lock"), "OpenOrCreate", "ReadWrite", "None")
        if (-not $SkipShortcuts) {
            $existing = Get-ItemProperty -LiteralPath $registration -ErrorAction SilentlyContinue
            if ($existing -and $existing.InstallLocation -ne $target) { throw "An unrelated application registration was preserved." }
        }
        foreach ($folder in $folders) {
            $dir = Get-Item -LiteralPath (Join-Path $target $folder) -Force -ErrorAction SilentlyContinue
            if ($dir -and (-not $dir.PSIsContainer -or ($dir.Attributes -band [IO.FileAttributes]::ReparsePoint))) {
                throw "Unexpected setup folder. Existing data preserved."
            }
        }
        foreach ($name in ($payloadNames + $configName + $instanceName + $receipt + @($support.Keys))) {
            $item = Get-Item -LiteralPath (Join-Path $target $name) -Force -ErrorAction SilentlyContinue
            if ($item -and ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint))) {
                Stop-SetupConflict $name
            }
        }
        $receiptPath = Join-Path $target $receipt
        $previousFiles = $null
        if (Test-Path -LiteralPath $receiptPath) {
            $previousFiles = Get-Content -LiteralPath $receiptPath -Raw -Encoding UTF8 | ConvertFrom-Json
            if (-not $previousFiles.'support\install.ps1') { throw "Unrecognized setup receipt. Existing data preserved." }
        }
        foreach ($name in $support.Keys) {
            $existingPath = Join-Path $target $name
            if (Test-Path -LiteralPath $existingPath -PathType Leaf) {
                if ($previousFiles -and $previousFiles.$name -eq (Get-SetupFileDigest $existingPath)) {
                    $ownFiles[$name] = $true
                } elseif ($Mode -eq "Install") {
                    Stop-SetupConflict $name
                }
            }
        }
        $identity = Join-Path $target $instanceName
        if ((Test-Path -LiteralPath $identity) -and
            ([IO.File]::ReadAllText($identity) -notmatch '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$')) {
            throw "Unexpected installation marker. Existing file preserved."
        }
        # A folder name alone does not establish ownership. Releases before 1.5.1
        # have release-info.json but no receipt. Repair can also restore lost metadata.
        $recognized = $ownFiles.ContainsKey("support\install.ps1") -and (Test-Path -LiteralPath $identity)
        $installedInfo = Join-Path $target "release-info.json"
        if (-not $recognized -and (Test-Path -LiteralPath $installedInfo -PathType Leaf)) {
            try {
                $prior = Get-Content -LiteralPath $installedInfo -Raw -Encoding UTF8 | ConvertFrom-Json
                $recognized = $prior.app_id -eq $appId -and $prior.name -eq $appName
            } catch { $recognized = $false }
        }
        if (-not $recognized) {
            foreach ($name in ($payloadNames + $instanceName)) {
                if (Test-Path -LiteralPath (Join-Path $target $name)) { Stop-SetupConflict $name }
            }
        }
    }
    if ($Mode -eq "Install") { Install-Payload } else { Uninstall-Payload }
} catch {
    if ($ConfirmRemoval) {
        [Windows.Forms.MessageBox]::Show("Removal did not finish. Close YouTube Downloader and its active jobs, then try again.", "YouTube Downloader", "OK", "Error") | Out-Null
    }
    throw
} finally {
    if ($profileLease) { $profileLease.Dispose() }
    if ($lease) { $lease.Dispose() }
}
