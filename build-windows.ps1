param(
    [string]$PythonExe = "python",
    [string]$OutputZip = "vastbase-auto-install-win64.zip",
    [string]$GitHash = "",
    # 可选：覆盖 .version 文本（用于打"测试标识包"）。不影响 exe 元数据版本（--file-version 仍用 VERSION 数字）。
    # 例: -VersionLabel "v1.0.8-test (7a63232)"
    [string]$VersionLabel = "",
    [switch]$SkipDependencyInstall,
    [switch]$Clean,
    # 关闭 Nuitka LTO。LTO 在多核机器上并行 ltrans 易吃爆内存/临时空间导致
    # "lto-wrapper failed / ld returned 1"（web_app.exe 这步尤其易挂）。
    # 关 LTO 损失少量体积/启动速度，换编译可靠性。
    [switch]$NoLto,
    # 限制 Nuitka/scons 并行编译进程数（--jobs=N）。默认 0 = 不限制（用满 CPU 核）。
    # 内存紧张或编译到 cryptography 等大模块时报 "cc1.exe: out of memory" 时，
    # 设为 2~4 可显著降低内存峰值。16GB 建议 4，8GB 建议 2。
    [int]$Jobs = 0,
    # 打 Win7 兼容包：把 api-ms-win-core-path-l1-1-0.dll（基于 Wine 的魔改实现）拷进 dist，
    # 解决 Python 3.9+ 在 Win7 缺该 API set 无法启动的问题。
    # ⚠️ 该 dll 仅 Win7 需要，绝不能进 Win10/11 包（会因 DLL 搜索顺序覆盖系统正版 DLL 导致异常）。
    # 开启此开关时 OutputZip 自动加 -win7 后缀以区分。
    [switch]$Win7Compat
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$scriptRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $scriptRoot

# Win7 兼容：定位魔改 dll，并给产物名加 -win7 后缀区分（避免与 Win10/11 包混淆）
$win7CompatDll = Join-Path $scriptRoot "packages\api-ms-win-core-path-l1-1-0.dll"
if ($Win7Compat) {
    if (-not (Test-Path -LiteralPath $win7CompatDll)) {
        throw "Win7Compat 开启但未找到 $win7CompatDll。请下载 nalexandru/api-ms-win-core-path-HACK 的 x64 dll 放到 packages\ 下。"
    }
    # 产物名自动加 -win7 后缀（除非用户显式指定了 OutputZip）
    if ($PSBoundParameters.ContainsKey('OutputZip') -eq $false) {
        $OutputZip = "vastbase-auto-install-win64-win7.zip"
    }
    Write-Host "[Win7Compat] 已启用，将把 api-ms-win-core-path-l1-1-0.dll 打进包" -ForegroundColor Yellow
    Write-Host "[Win7Compat] 产物: $OutputZip" -ForegroundColor Yellow
}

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
        (Join-Path $scriptRoot "web_app.py.build-backup")
    ) | ForEach-Object { Remove-PathIfExists $_ }
}

$version = (Get-Content -LiteralPath $versionFile -Raw).Trim()
$shortGitHash = Get-GitHash -ProvidedHash $GitHash

# LTO 开关：默认开（--lto=yes），-NoLto 时关闭以规避并行 LTO 内存爆炸
$ltoFlag = if ($NoLto) { "--lto=no" } else { "--lto=yes" }

# 并行度：-Jobs N 时注入 "--jobs=N"，否则不限制（Nuitka 默认用满核）
if ($Jobs -gt 0) {
    $jobsArg = "--jobs=$Jobs"
} else {
    $jobsArg = $null
}

# 额外编译开关（LTO + 可选 jobs），用数组拼接传入 Nuitka，避免 splatting 语法问题
$extraFlags = @($ltoFlag)
if ($jobsArg) { $extraFlags += $jobsArg }

Write-Step "Using version $version ($shortGitHash), LTO=$(-not $NoLto), Jobs=$(if ($Jobs -gt 0) { $Jobs } else { 'unlimited' })"

if (-not $SkipDependencyInstall) {
    Write-Step "Installing build dependencies"
    Invoke-Python -Arguments @("-m", "pip", "install", "--upgrade", "pip")
    Invoke-Python -Arguments @("-m", "pip", "install", "cryptography<39", "nuitka", "paramiko", "Flask", "ordered-set", "zstandard")
}

Write-Step "Generating .version"
if ($VersionLabel) {
    $versionLine = "Vastbase Auto Install Python by ChowDPa02K - $VersionLabel"
} else {
    $versionLine = "Vastbase Auto Install Python by ChowDPa02K - v${version} - $shortGitHash"
}
[System.IO.File]::WriteAllText(
    $versionOutputFile,
    $versionLine,
    $utf8NoBom
)

Write-Step "Verifying web_app.py entry auto-detection"
# 不再就地 patch web_app.py（v2.0.2 曾因构建中断 patch 未还原被 commit，
# 导致 2.0.2~2.0.9 Linux 包 WebUI 启动 main.exe 失败）。web_app.py 现为
# 运行时自动探测：dist 里有 main.exe 用之，否则 sys.executable -u main.py。
# 此处仅校验源码包含自动探测逻辑，防止回归。
$webAppContent = [System.IO.File]::ReadAllText($webAppFile, $utf8NoBom)
if ($webAppContent -notmatch 'main_entry = BASE_DIR / "main\.exe"') {
    throw "web_app.py 缺少入口自动探测逻辑（main_entry），请检查源码。"
}
Write-Host "  入口自动探测逻辑就绪，无需 patch" -ForegroundColor Green

try {
    Write-Step "Building main.exe"
    Invoke-Python -Arguments (@(
        "-m", "nuitka",
        "--standalone",
        "--follow-imports",
        "--assume-yes-for-downloads",
        "--include-package=paramiko",
        "--include-package=cryptography",
        "--mingw64",
        "--file-version=$version",
        "main.py"
    ) + $extraFlags)

    Write-Step "Building web_app.exe"
    Invoke-Python -Arguments (@(
        "-m", "nuitka",
        "--standalone",
        "--follow-imports",
        "--assume-yes-for-downloads",
        "--include-package=flask",
        "--include-package-data=flask",
        "--include-package=paramiko",
        "--include-package=cryptography",
        "--include-package=jinja2",
        "--include-package-data=jinja2",
        "--include-data-dir=templates=templates",
        "--include-data-dir=static=static",
        "--include-data-dir=config=config",
        "--mingw64",
        "--file-version=$version",
        "--product-version=$version",
        "--product-name=Vastbase Auto Install",
        "web_app.py"
    ) + $extraFlags)

    Write-Step "Assembling distribution"
    if (-not (Test-Path -LiteralPath (Join-Path $mainDistDir "main.exe"))) {
        throw "main.dist/main.exe not found."
    }
    if (-not (Test-Path -LiteralPath $webAppDistDir)) {
        throw "web_app.dist not found."
    }

    Copy-Item -LiteralPath (Join-Path $mainDistDir "main.exe") -Destination $webAppDistDir -Force

    $runtimeItems = @(
        "install.sh",
        "release.sh",
        "download_deps.sh",
        "README.md",
        "MAKE_YUM_OFFLINE_PACKAGE.md",
        "README_RELEASE.md",
        "COUPLED_TESTING.md",   # v2.0.13：耦合测试指南（流程固化）
        "CHANGELOG",
        "config/vb_guc_conf.sh",
        "scripts/vb_check.sh",            # v2.0.13 r9：运维健康检查（与 Linux 包对齐）
        "scripts/vb_install_check.sh",    # v2.0.13 r9：装后验收检查（11 大项）
        ".version"
    )
    foreach ($item in $runtimeItems) {
        $sourcePath = Join-Path $scriptRoot $item
        if (Test-Path -LiteralPath $sourcePath) {
            # v2.0.13 r9：带子目录的条目（scripts/xxx.sh）须先建父目录——
            # Copy-Item 对文件条目默认拷到目标根（r9 首打包实锤平铺缺陷）
            $parent = Split-Path $item -Parent
            if ($parent -and $parent -ne ".") {
                $destDir = Join-Path $webAppDistDir $parent
                New-Item -ItemType Directory -Force -Path $destDir | Out-Null
            } else {
                $destDir = $webAppDistDir
            }
            Copy-Item -LiteralPath $sourcePath -Destination $destDir -Recurse -Force
        }
    }

    # packages 目录：只打包工具自带的小文件（vb_tool/precheck/oswbb/Win7 dll 等），
    # 排除现场上传的大文件安装包（Vastbase 主包/HAS 包/license/yum 源）——
    # 这些按设计由用户在现场通过 WebUI 上传，不该进 exe 分发包。
    $pkgSrc = Join-Path $scriptRoot "packages"
    $pkgDst = Join-Path $webAppDistDir "packages"
    if (Test-Path -LiteralPath $pkgSrc) {
        New-Item -ItemType Directory -Force -Path $pkgDst | Out-Null
        # 排除模式：Vastbase/HAS 主包、license、yum 离线源（均为现场上传资产）
        $excludePatterns = @(
            "Vastbase-G100-*",      # Vastbase 主包
            "HAS-G100-*",           # HAS 包
            "*license*",            # license 文件
            "*.rpm",                # yum 离线源 rpm
            "*.repo.tar*",          # yum 源包
            "*yum*"                 # yum 相关
        )
        Get-ChildItem -LiteralPath $pkgSrc -File | Where-Object {
            $name = $_.Name
            -not ($excludePatterns | Where-Object { $name -like $_ })
        } | ForEach-Object {
            Copy-Item -LiteralPath $_.FullName -Destination $pkgDst -Force
        }
    }

    # Win7 兼容：把魔改 dll 放进 dist（与 main.exe/web_app.exe 同级）。
    # Win7 加载时 exe 目录优先于系统目录，补上缺失的 api-ms-win-core-path API set。
    if ($Win7Compat) {
        $dllDest = Join-Path $webAppDistDir "api-ms-win-core-path-l1-1-0.dll"
        Copy-Item -LiteralPath $win7CompatDll -Destination $dllDest -Force
        Write-Step "Win7Compat: 已打包 api-ms-win-core-path-l1-1-0.dll"
    }

    # 打包卫生：config/ 目录下测试配置 json（test_*.json / config_*.json /
    # vector_*.json）含明文测试密码，运行时完全用不到（web_app 只读
    # install_config.json + vb_guc_conf*.sh + whats_new.json），却随
    # --include-data-dir=config=config 整体打进 exe 分发。此处 post-clean：
    # 白名单保留 .sh / install_config.json / whats_new.json / .gitkeep，其余 json 全删。
    $cfgDist = Join-Path $webAppDistDir "config"
    if (Test-Path -LiteralPath $cfgDist) {
        Get-ChildItem -LiteralPath $cfgDist -File | Where-Object {
            $n = $_.Name
            $_.Extension -eq ".json" -and
            $n -ne "install_config.json" -and
            $n -ne "whats_new.json"
        } | Remove-Item -Force
        Write-Host "  已清理 config/ 测试 json（保留 .sh / install_config.json / whats_new.json）" -ForegroundColor Green
    }

    Write-Step "Creating archive"
    Remove-PathIfExists $outputZipPath
    Compress-Archive -Path (Join-Path $webAppDistDir "*") -DestinationPath $outputZipPath

    Write-Step "Build completed"
    Write-Host "Archive: $outputZipPath" -ForegroundColor Green
} finally {
    # web_app.py 不再被就地 patch（入口自动探测），无需还原备份
}
