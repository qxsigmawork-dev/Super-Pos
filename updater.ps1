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
        ($segments -contains "auth_info_baileys")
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
    }
    finally {
        $zip.Dispose()
    }

    Expand-Archive -LiteralPath $ArchivePath -DestinationPath $stageDirectory -Force
    if (-not (Test-Path -LiteralPath (Join-Path $stageDirectory "Super_POS.exe") -PathType Leaf)) {
        throw "The archive does not contain a Super_POS.exe application."
    }

    $installRoot = [System.IO.Path]::GetFullPath($InstallDirectory).TrimEnd('\') + '\'
    $stagePrefix = [System.IO.Path]::GetFullPath($stageDirectory).TrimEnd('\') + '\'
    $files = Get-ChildItem -LiteralPath $stageDirectory -File -Recurse -Force
    foreach ($file in $files) {
        $relativePath = $file.FullName.Substring($stagePrefix.Length)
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
        Copy-Item -LiteralPath $file.FullName -Destination $destination -Force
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
