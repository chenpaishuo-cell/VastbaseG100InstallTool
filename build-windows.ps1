param(
    [string]$PythonExe = "python",
    [string]$OutputZip = "vastbase-auto-install-win64.zip",
    [string]$GitHash = "",
    [switch]$SkipDependencyInstall,
    [switch]$Clean
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$scriptRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $scriptRoot

$utf8NoBom = New-Object System.Text.UTF8Encoding($false)

function Write-Step {
    param([string]$Message)
    Write-Host ""
    Write-Host "==> $Message" -ForegroundColor Cyan
}

function Remove-PathIfExists {
    param([string]$Path)
    if (Test-Path -LiteralPath $Path) {
        Remove-Item -LiteralPath $Path -Recurse -Force
    }
}

function Get-GitHash {
    param([string]$ProvidedHash)
    if ($ProvidedHash) {
        return $ProvidedHash.Substring(0, [Math]::Min(7, $ProvidedHash.Length))
    }

    try {
        $hash = (git rev-parse --short=7 HEAD 2>$null)
        if ($LASTEXITCODE -eq 0 -and $hash) {
            return $hash.Trim()
        }
    } catch {
    }

    return "local"
}

function Invoke-Python {
    param(
        [string[]]$Arguments
    )

    & $PythonExe @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Command failed: $PythonExe $($Arguments -join ' ')"
    }
}

$versionFile = Join-Path $scriptRoot "VERSION"
$webAppFile = Join-Path $scriptRoot "web_app.py"
$webAppBackupFile = Join-Path $scriptRoot "web_app.py.build-backup"
$mainDistDir = Join-Path $scriptRoot "main.dist"
$webAppDistDir = Join-Path $scriptRoot "web_app.dist"
$versionOutputFile = Join-Path $scriptRoot ".version"
$outputZipPath = Join-Path $scriptRoot $OutputZip

if (-not (Test-Path -LiteralPath $versionFile)) {
    throw "VERSION file not found."
}

if (-not (Test-Path -LiteralPath $webAppFile)) {
    throw "web_app.py not found."
}

if ($Clean) {
    Write-Step "Cleaning previous build artifacts"
    @(
        $mainDistDir,
        $webAppDistDir,
        (Join-Path $scriptRoot "main.build"),
        (Join-Path $scriptRoot "web_app.build"),
        (Join-Path $scriptRoot "main.onefile-build"),
        (Join-Path $scriptRoot "web_app.onefile-build"),
        (Join-Path $scriptRoot "main.exe"),
        (Join-Path $scriptRoot "web_app.exe"),
        (Join-Path $scriptRoot "nuitka-crash-report.xml"),
        $outputZipPath,
        $versionOutputFile,
        $webAppBackupFile
    ) | ForEach-Object { Remove-PathIfExists $_ }
}

$version = (Get-Content -LiteralPath $versionFile -Raw).Trim()
$shortGitHash = Get-GitHash -ProvidedHash $GitHash

Write-Step "Using version $version ($shortGitHash)"

if (-not $SkipDependencyInstall) {
    Write-Step "Installing build dependencies"
    Invoke-Python -Arguments @("-m", "pip", "install", "--upgrade", "pip")
    Invoke-Python -Arguments @("-m", "pip", "install", "nuitka", "paramiko", "Flask", "ordered-set", "zstandard")
}

Write-Step "Generating .version"
[System.IO.File]::WriteAllText(
    $versionOutputFile,
    "Vastbase Auto Install Python by ChowDPa02K - v${version} - $shortGitHash",
    $utf8NoBom
)

Write-Step "Patching web_app.py for compiled mode"
Copy-Item -LiteralPath $webAppFile -Destination $webAppBackupFile -Force

$webAppContent = [System.IO.File]::ReadAllText($webAppFile, $utf8NoBom)
$patchedContent = $webAppContent -replace (
    'cmd = \[\r?\n\s+sys\.executable,\r?\n\s+"-u",\r?\n\s+str\(BASE_DIR / "main\.py"\),',
    "cmd = [`r`n        str(BASE_DIR / `"main.exe`"),"
)

if ($patchedContent -eq $webAppContent) {
    throw "Failed to patch web_app.py. Source pattern was not found."
}

[System.IO.File]::WriteAllText($webAppFile, $patchedContent, $utf8NoBom)

try {
    Write-Step "Building main.exe"
    Invoke-Python -Arguments @(
        "-m", "nuitka",
        "--standalone",
        "--follow-imports",
        "--assume-yes-for-downloads",
        "--include-package=paramiko",
        "--mingw64",
        "--lto=yes",
        "--file-version=$version",
        "main.py"
    )

    Write-Step "Building web_app.exe"
    Invoke-Python -Arguments @(
        "-m", "nuitka",
        "--standalone",
        "--follow-imports",
        "--assume-yes-for-downloads",
        "--include-package=flask",
        "--include-package-data=flask",
        "--include-package=paramiko",
        "--include-package=jinja2",
        "--include-package-data=jinja2",
        "--include-data-dir=templates=templates",
        "--include-data-dir=static=static",
        "--include-data-dir=config=config",
        "--mingw64",
        "--lto=yes",
        "--file-version=$version",
        "--product-version=$version",
        "--product-name=Vastbase Auto Install",
        "web_app.py"
    )

    Write-Step "Assembling distribution"
    if (-not (Test-Path -LiteralPath (Join-Path $mainDistDir "main.exe"))) {
        throw "main.dist/main.exe not found."
    }
    if (-not (Test-Path -LiteralPath $webAppDistDir)) {
        throw "web_app.dist not found."
    }

    Copy-Item -LiteralPath (Join-Path $mainDistDir "main.exe") -Destination $webAppDistDir -Force

    $runtimeItems = @(
        "packages",
        "install.sh",
        "release.sh",
        "download_deps.sh",
        "README.md",
        "MAKE_YUM_OFFLINE_PACKAGE.md",
        "README_RELEASE.md",
        "CHANGELOG",
        "config/vb_guc_conf.sh",
        ".version"
    )
    foreach ($item in $runtimeItems) {
        $sourcePath = Join-Path $scriptRoot $item
        if (Test-Path -LiteralPath $sourcePath) {
            Copy-Item -LiteralPath $sourcePath -Destination $webAppDistDir -Recurse -Force
        }
    }

    Write-Step "Creating archive"
    Remove-PathIfExists $outputZipPath
    Compress-Archive -Path (Join-Path $webAppDistDir "*") -DestinationPath $outputZipPath

    Write-Step "Build completed"
    Write-Host "Archive: $outputZipPath" -ForegroundColor Green
} finally {
    if (Test-Path -LiteralPath $webAppBackupFile) {
        Move-Item -LiteralPath $webAppBackupFile -Destination $webAppFile -Force
    }
}
