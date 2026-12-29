[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [int]$ProcessId,
    [Parameter(Mandatory = $true)]
    [string]$ArchivePath,
    [Parameter(Mandatory = $true)]
    [string]$InstallDirectory,
    [Parameter(Mandatory = $true)]
    [string]$DatabaseBackupPath,
    [Parameter(Mandatory = $true)]
    [string]$ExpectedVersion,
    [Parameter(Mandatory = $true)]
    [string]$ExpectedBaseVersion,
    [Parameter(Mandatory = $true)]
    [string]$ExpectedChannel
)

$ErrorActionPreference = "Stop"
$dataRoot = $env:LOCALAPPDATA
if ([string]::IsNullOrWhiteSpace($dataRoot)) {
    $dataRoot = $env:TEMP
}
$logDirectory = Join-Path $dataRoot "SuperPOS\logs"
$logPath = Join-Path $logDirectory "updater.log"
$workDirectory = Join-Path $env:TEMP ("SuperPOS-update-" + [guid]::NewGuid().ToString("N"))
$changes = [System.Collections.Generic.List[object]]::new()
$appWasStopped = $false

function Write-UpdateLog([string]$Message) {
    try {
        New-Item -ItemType Directory -Path $logDirectory -Force | Out-Null
        Add-Content -LiteralPath $logPath -Value "[$(Get-Date -Format o)] $Message"
    }
    catch {
        Write-Warning "Could not write updater log: $_"
    }
}

function Show-UpdateError([string]$Message) {
    try {
        Add-Type -AssemblyName System.Windows.Forms
        [System.Windows.Forms.MessageBox]::Show(
            $Message,
            "SuperPOS Update",
            [System.Windows.Forms.MessageBoxButtons]::OK,
            [System.Windows.Forms.MessageBoxIcon]::Error
        ) | Out-Null
    }
    catch {
        Write-UpdateLog "Could not display the update error dialog: $_"
    }
}

function Is-ProtectedPath([string]$RelativePath) {
    $segments = $RelativePath -split '[\\/]'
    $leaf = $segments[-1].ToLowerInvariant()
    $protectedNames = @(
        ".env",
        "camera_config.json",
        "config.json",
        "credentials.json",
        "license.key",
        "super_pos.db",
        "token.json"
    )
    return ($protectedNames -contains $leaf) -or
        ($segments -contains "auth_info_baileys") -or
        ($segments -contains "whatsapp_auth") -or
        $leaf.EndsWith(".db") -or
        $leaf.EndsWith(".sqlite") -or
        $leaf.EndsWith(".sqlite3")
}

try {
    if ($ProcessId -le 0 -or
        -not (Test-Path -LiteralPath $ArchivePath -PathType Leaf) -or
        -not (Test-Path -LiteralPath $InstallDirectory -PathType Container) -or
        -not (Test-Path -LiteralPath $DatabaseBackupPath -PathType Leaf)) {
        throw "The updater archive, install directory, or verified database backup is missing."
    }
    if ((Get-Item -LiteralPath $DatabaseBackupPath).Length -le 0) {
        throw "The database backup is empty; refusing to apply the update."
    }

    $waitUntil = (Get-Date).AddMinutes(10)
    while ($runningProcess = Get-Process -Id $ProcessId -ErrorAction SilentlyContinue) {
        if ($runningProcess.ProcessName -ne "Super_POS") {
            break
        }
        if ((Get-Date) -ge $waitUntil) {
            throw "SuperPOS did not exit within 10 minutes; no files were changed."
        }
        Start-Sleep -Seconds 1
    }
    $appWasStopped = $true

    New-Item -ItemType Directory -Path $workDirectory -Force | Out-Null
    $stageDirectory = Join-Path $workDirectory "stage"
    $rollbackDirectory = Join-Path $workDirectory "rollback"

    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $zip = [System.IO.Compression.ZipFile]::OpenRead($ArchivePath)
    try {
        $stageRoot = [System.IO.Path]::GetFullPath($stageDirectory).TrimEnd('\') + '\'
        $archivePaths = [System.Collections.Generic.HashSet[string]]::new(
            [System.StringComparer]::OrdinalIgnoreCase
        )
        foreach ($entry in $zip.Entries) {
            $candidate = [System.IO.Path]::GetFullPath(
                [System.IO.Path]::Combine($stageDirectory, $entry.FullName)
            )
            if (-not $candidate.StartsWith(
                $stageRoot,
                [System.StringComparison]::OrdinalIgnoreCase
            )) {
                throw "The update archive contains an unsafe path."
            }
            if (-not [string]::IsNullOrEmpty($entry.Name) -and
                -not $archivePaths.Add(($entry.FullName -replace '\\', '/'))) {
                throw "The update archive contains duplicate or case-conflicting paths."
            }
        }
        $versionEntry = $zip.GetEntry("_internal/app_version.json")
        if ($null -eq $versionEntry) {
            $versionEntry = $zip.GetEntry("app_version.json")
        }
        if ($null -eq $versionEntry -or $versionEntry.Length -gt 16384) {
            throw "The update archive is missing valid channel version metadata."
        }
        $reader = [System.IO.StreamReader]::new($versionEntry.Open())
        try {
            $versionMetadata = $reader.ReadToEnd() | ConvertFrom-Json
        }
        finally {
            $reader.Dispose()
        }
        if ($versionMetadata.channel -cne $ExpectedChannel -or
            $versionMetadata.version -cne $ExpectedVersion) {
            throw "The update archive does not match the selected release channel and version."
        }

        $patchEntry = $zip.GetEntry("_superpos_patch.json")
        if ($null -ne $patchEntry) {
            if ($patchEntry.Length -gt 1048576) {
                throw "The patch manifest is larger than the allowed limit."
            }
            $reader = [System.IO.StreamReader]::new($patchEntry.Open())
            try {
                $patchManifest = $reader.ReadToEnd() | ConvertFrom-Json
            }
            finally {
                $reader.Dispose()
            }
            if ($patchManifest.format -cne "superpos-patch" -or
                $patchManifest.schema -ne 1 -or
                $patchManifest.channel -cne $ExpectedChannel -or
                $patchManifest.version -cne $ExpectedVersion -or
                $patchManifest.base_version -cne $ExpectedBaseVersion -or
                [string]::IsNullOrWhiteSpace($ExpectedBaseVersion)) {
                throw "The patch manifest does not match this installation and release."
            }
            $patchFiles = @($patchManifest.files)
            $patchDeletes = @($patchManifest.delete)
            if ($patchFiles.Count -eq 0 -or
                @($patchFiles | Where-Object { $_ -isnot [string] }).Count -gt 0 -or
                @($patchDeletes | Where-Object { $_ -isnot [string] }).Count -gt 0) {
                throw "The patch manifest file lists are invalid."
            }
            $actualFiles = @(
                $zip.Entries |
                    Where-Object { -not [string]::IsNullOrEmpty($_.Name) } |
                    ForEach-Object { $_.FullName -replace '\\', '/' } |
                    Where-Object { $_ -cne "_superpos_patch.json" } |
                    Sort-Object -Unique
            )
            $actualEntryCount = @(
                $zip.Entries |
                    Where-Object {
                        -not [string]::IsNullOrEmpty($_.Name) -and
                        $_.FullName -cne "_superpos_patch.json"
                    }
            ).Count
            $listedFiles = @($patchFiles | ForEach-Object { $_ -replace '\\', '/' } | Sort-Object -Unique)
            if ($actualEntryCount -ne $actualFiles.Count -or
                $patchFiles.Count -ne $listedFiles.Count -or
                $actualFiles.Count -ne $listedFiles.Count -or
                (Compare-Object $actualFiles $listedFiles -CaseSensitive)) {
                throw "Patch archive contents do not match its manifest."
            }
            foreach ($relativePath in @($patchFiles) + @($patchDeletes)) {
                if ([string]::IsNullOrWhiteSpace($relativePath) -or
                    [System.IO.Path]::IsPathRooted($relativePath) -or
                    ($relativePath -split '[\\/]') -contains '..' -or
                    (Is-ProtectedPath $relativePath)) {
                    throw "The patch manifest contains an unsafe or protected path."
                }
            }
            $installedMetadataPath = Join-Path $InstallDirectory "_internal\app_version.json"
            if (-not (Test-Path -LiteralPath $installedMetadataPath -PathType Leaf)) {
                $installedMetadataPath = Join-Path $InstallDirectory "app_version.json"
            }
            if (-not (Test-Path -LiteralPath $installedMetadataPath -PathType Leaf)) {
                throw "Could not read the installed app version for this patch."
            }
            $installedMetadata = Get-Content -LiteralPath $installedMetadataPath -Raw |
                ConvertFrom-Json
            if ($installedMetadata.channel -cne $ExpectedChannel -or
                $installedMetadata.version -cne $ExpectedBaseVersion) {
                throw "This patch requires installed version $ExpectedBaseVersion."
            }
        }
        elseif (-not [string]::IsNullOrWhiteSpace($ExpectedBaseVersion)) {
            throw "A patch was selected, but the downloaded archive is a full release."
        }
    }
    finally {
        $zip.Dispose()
    }

    Expand-Archive -LiteralPath $ArchivePath -DestinationPath $stageDirectory -Force
    $isPatch = Test-Path -LiteralPath (Join-Path $stageDirectory "_superpos_patch.json") -PathType Leaf
    if (-not $isPatch -and
        -not (Test-Path -LiteralPath (Join-Path $stageDirectory "Super_POS.exe") -PathType Leaf)) {
        throw "The archive does not contain a Super_POS.exe application."
    }

    $installRoot = [System.IO.Path]::GetFullPath($InstallDirectory).TrimEnd('\') + '\'
    $stagePrefix = [System.IO.Path]::GetFullPath($stageDirectory).TrimEnd('\') + '\'
    if ($isPatch) {
        $patchManifest = Get-Content -LiteralPath (Join-Path $stageDirectory "_superpos_patch.json") -Raw |
            ConvertFrom-Json
        $files = @($patchManifest.files | ForEach-Object {
            Join-Path $stageDirectory ($_ -replace '/', '\')
        })
    }
    else {
        $files = Get-ChildItem -LiteralPath $stageDirectory -File -Recurse -Force
    }
    foreach ($file in $files) {
        if ($isPatch) {
            $relativePath = ([string]$file).Substring($stagePrefix.Length)
            $sourceFile = [string]$file
        }
        else {
            $relativePath = $file.FullName.Substring($stagePrefix.Length)
            $sourceFile = $file.FullName
        }
        if (Is-ProtectedPath $relativePath) {
            continue
        }

        $destination = [System.IO.Path]::GetFullPath(
            [System.IO.Path]::Combine($InstallDirectory, $relativePath)
        )
        if (-not $destination.StartsWith(
            $installRoot,
            [System.StringComparison]::OrdinalIgnoreCase
        )) {
            throw "The update archive contains a path outside the installation directory."
        }

        $destinationDirectory = Split-Path -Parent $destination
        New-Item -ItemType Directory -Path $destinationDirectory -Force | Out-Null
        $existed = Test-Path -LiteralPath $destination -PathType Leaf
        $backupFile = Join-Path $rollbackDirectory $relativePath
        if ($existed) {
            $backupDirectory = Split-Path -Parent $backupFile
            New-Item -ItemType Directory -Path $backupDirectory -Force | Out-Null
            Copy-Item -LiteralPath $destination -Destination $backupFile -Force
        }
        $changes.Add([pscustomobject]@{
            Destination = $destination
            BackupFile = $backupFile
            Existed = $existed
        })
        Copy-Item -LiteralPath $sourceFile -Destination $destination -Force
    }

    if ($isPatch) {
        foreach ($relativePath in $patchManifest.delete) {
            if (Is-ProtectedPath $relativePath) {
                throw "The patch attempted to delete protected user data."
            }
            $destination = [System.IO.Path]::GetFullPath(
                [System.IO.Path]::Combine($InstallDirectory, $relativePath)
            )
            if (-not $destination.StartsWith(
                $installRoot,
                [System.StringComparison]::OrdinalIgnoreCase
            )) {
                throw "The patch contains a deletion outside the installation directory."
            }
            if (Test-Path -LiteralPath $destination -PathType Leaf) {
                $backupFile = Join-Path $rollbackDirectory $relativePath
                $backupDirectory = Split-Path -Parent $backupFile
                New-Item -ItemType Directory -Path $backupDirectory -Force | Out-Null
                Copy-Item -LiteralPath $destination -Destination $backupFile -Force
                $changes.Add([pscustomobject]@{
                    Destination = $destination
                    BackupFile = $backupFile
                    Existed = $true
                })
                Remove-Item -LiteralPath $destination -Force
            }
        }
    }

    $updatedExecutable = Join-Path $InstallDirectory "Super_POS.exe"
    if (-not (Test-Path -LiteralPath $updatedExecutable -PathType Leaf)) {
        throw "The updated executable is missing after extraction."
    }

    Start-Process -FilePath $updatedExecutable -WorkingDirectory $InstallDirectory
    Write-UpdateLog "Garments update installed successfully from $ArchivePath."
}
catch {
    $failure = $_.Exception.Message
    for ($index = $changes.Count - 1; $index -ge 0; $index--) {
        $change = $changes[$index]
        try {
            if ($change.Existed -and (Test-Path -LiteralPath $change.BackupFile -PathType Leaf)) {
                $parent = Split-Path -Parent $change.Destination
                New-Item -ItemType Directory -Path $parent -Force | Out-Null
                Copy-Item -LiteralPath $change.BackupFile -Destination $change.Destination -Force
            }
            elseif (-not $change.Existed -and
                (Test-Path -LiteralPath $change.Destination -PathType Leaf)) {
                Remove-Item -LiteralPath $change.Destination -Force
            }
        }
        catch {
            Write-UpdateLog "Rollback failed for $($change.Destination): $_"
        }
    }
    if ($appWasStopped) {
        try {
            $previousExecutable = Join-Path $InstallDirectory "Super_POS.exe"
            if (Test-Path -LiteralPath $previousExecutable -PathType Leaf) {
                Start-Process -FilePath $previousExecutable -WorkingDirectory $InstallDirectory
            }
        }
        catch {
            Write-UpdateLog "Could not relaunch the previous app after rollback: $_"
        }
    }
    Write-UpdateLog "Update failed: $failure"
    Show-UpdateError "The update could not be completed. Your database and settings were preserved.`r`n`r`n$failure"
    exit 1
}
finally {
    if (Test-Path -LiteralPath $workDirectory) {
        Remove-Item -LiteralPath $workDirectory -Recurse -Force -ErrorAction SilentlyContinue
    }
}

exit 0
