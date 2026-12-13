[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidatePattern('^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$')]
    [string]$Version,
    [string]$Channel
)

$ErrorActionPreference = "Stop"
$repositoryRoot = (Resolve-Path $PSScriptRoot).Path
$branch = (& git -C $repositoryRoot branch --show-current).Trim()
if ($LASTEXITCODE -ne 0) {
    throw "Could not determine the current Git branch."
}
if ([string]::IsNullOrWhiteSpace($Channel)) {
    if ([string]::IsNullOrWhiteSpace($branch)) {
        throw "Specify -Channel when building from a detached HEAD."
    }
    $Channel = $branch.ToLowerInvariant() -replace '[^a-z0-9]+', '-'
    $Channel = $Channel.Trim('-')
}
$Channel = $Channel.ToLowerInvariant()
if ($Channel -notmatch '^[a-z0-9]+(?:-[a-z0-9]+)*$') {
    throw "Channel must contain lowercase letters, digits, or single hyphens."
}
$buildRoot = Join-Path $repositoryRoot "build\$Channel-release"
$bridgeSource = Join-Path $repositoryRoot "whatsapp_bridge"
$bridgeStage = Join-Path $buildRoot "whatsapp_bridge"
$distributionRoot = Join-Path $repositoryRoot "dist"
$releaseRoot = Join-Path $distributionRoot "$Channel-release"
$applicationOutput = Join-Path $releaseRoot "Super_POS"
$releaseOutput = Join-Path $releaseRoot "releases"
$archivePath = Join-Path $releaseOutput "SuperPOS_${Channel}_v$Version.zip"
$versionFile = Join-Path $buildRoot "app_version.json"

$projectPython = Join-Path $repositoryRoot ".venv\Scripts\python.exe"
if (Test-Path -LiteralPath $projectPython -PathType Leaf) {
    $pythonExecutable = $projectPython
}
else {
    $pythonCommand = Get-Command python.exe -CommandType Application -ErrorAction Stop
    $pythonExecutable = $pythonCommand.Source
}
$nodeCommand = Get-Command node.exe -CommandType Application -ErrorAction Stop
$nodeExecutable = $nodeCommand.Source

if (Test-Path -LiteralPath $buildRoot) {
    Remove-Item -LiteralPath $buildRoot -Recurse -Force
}
New-Item -ItemType Directory -Path $buildRoot -Force | Out-Null
New-Item -ItemType Directory -Path $releaseRoot -Force | Out-Null
New-Item -ItemType Directory -Path $releaseOutput -Force | Out-Null

$versionPayload = @{
    version = $Version
    channel = $Channel
} | ConvertTo-Json -Compress
Set-Content -LiteralPath $versionFile -Value $versionPayload -Encoding UTF8

$robocopy = Join-Path $env:SystemRoot "System32\robocopy.exe"
& $robocopy $bridgeSource $bridgeStage /E /XD (Join-Path $bridgeSource "auth_info_baileys") /R:1 /W:1 /NFL /NDL /NJH /NJS
if ($LASTEXITCODE -ge 8) {
    throw "Could not stage WhatsApp bridge files (robocopy exit code $LASTEXITCODE)."
}

if (Test-Path -LiteralPath $applicationOutput) {
    $resolvedOutput = [System.IO.Path]::GetFullPath($applicationOutput)
    $expectedParent = [System.IO.Path]::GetFullPath($releaseRoot).TrimEnd('\') + '\'
    if (-not $resolvedOutput.StartsWith(
        $expectedParent,
        [System.StringComparison]::OrdinalIgnoreCase
    )) {
        throw "Refusing to remove an unexpected PyInstaller output path."
    }
    Remove-Item -LiteralPath $applicationOutput -Recurse -Force
}

$arguments = @(
    "-m", "PyInstaller",
    "--noconfirm",
    "--clean",
    "--onedir",
    "--windowed",
    "--name", "Super_POS",
    "--icon", (Join-Path $repositoryRoot "app_logo.ico"),
    "--distpath", $releaseRoot,
    "--workpath", (Join-Path $buildRoot "pyinstaller-work"),
    "--specpath", $buildRoot,
    "--add-data", "$(Join-Path $repositoryRoot 'assets');assets",
    "--add-data", "$(Join-Path $repositoryRoot 'app_logo.ico');.",
    "--add-data", "$versionFile;.",
    "--add-data", "$(Join-Path $repositoryRoot 'updater.bat');.",
    "--add-data", "$(Join-Path $repositoryRoot 'updater.ps1');.",
    "--add-data", "$bridgeStage;whatsapp_bridge",
    "--add-binary", "$nodeExecutable;node_runtime",
    "--hidden-import", "PySide6.QtPrintSupport",
    "--hidden-import", "googleapiclient.discovery",
    "--hidden-import", "google_auth_oauthlib.flow",
    "--hidden-import", "google.oauth2.credentials",
    "--exclude-module", "PyQt5",
    "--exclude-module", "PyQt6",
    (Join-Path $repositoryRoot "main.py")
)

Push-Location $repositoryRoot
try {
    & $pythonExecutable @arguments
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller failed with exit code $LASTEXITCODE."
    }
}
finally {
    Pop-Location
}

$executablePath = Join-Path $applicationOutput "Super_POS.exe"
if (-not (Test-Path -LiteralPath $executablePath -PathType Leaf)) {
    throw "PyInstaller completed without producing $executablePath."
}

if (Test-Path -LiteralPath $archivePath) {
    Remove-Item -LiteralPath $archivePath -Force
}
Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem
$archive = [System.IO.Compression.ZipFile]::Open(
    $archivePath,
    [System.IO.Compression.ZipArchiveMode]::Create
)
$excludedNames = @(
    ".env",
    "camera_config.json",
    "config.json",
    "credentials.json",
    "license.key",
    "token.json"
)
$excludedDirectories = @(
    "auth_info_baileys",
    "whatsapp_auth",
    "__pycache__",
    "__tests__",
    "test",
    "tests",
    "test-data",
    "test_data",
    "testdata",
    "logs"
)
try {
    $applicationRoot = [System.IO.Path]::GetFullPath($applicationOutput).TrimEnd('\') + '\'
    $files = Get-ChildItem -LiteralPath $applicationOutput -File -Recurse -Force
    foreach ($file in $files) {
        $relativePath = $file.FullName.Substring($applicationRoot.Length)
        $segments = $relativePath -split '[\\/]'
        $leafName = $segments[-1].ToLowerInvariant()
        if ($excludedNames -contains $leafName -or
            $leafName.EndsWith(".db") -or
            $leafName.EndsWith(".sqlite") -or
            $leafName.EndsWith(".sqlite3") -or
            $leafName.EndsWith(".log") -or
            $leafName.EndsWith(".pyc") -or
            $leafName.EndsWith(".pyo") -or
            (@($segments | Where-Object { $excludedDirectories -contains $_ }).Count -gt 0)) {
            continue
        }
        $entryName = $relativePath -replace '\\', '/'
        [System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
            $archive,
            $file.FullName,
            $entryName,
            [System.IO.Compression.CompressionLevel]::Optimal
        ) | Out-Null
    }
}
finally {
    $archive.Dispose()
}

Write-Host "Release package created: $archivePath"
Write-Host "Release tag to create: $Channel-v$Version"
