<#
.SYNOPSIS
    Publish a Mesh2STEP GitHub Release with exactly two assets: Windows .7z and Linux .tar.gz.
.DESCRIPTION
    发布规范（强制）：每个 GitHub Release 恰好包含两个附件 —— Windows 与 Linux 免安装包：
      - Windows: Mesh2STEP_v<version>_win64.7z
      - Linux:   Mesh2STEP_v<version>_linux64.tar.gz

    本脚本按规范完成一次发布：
      1. 校验两个平台附件均存在、命名合规，并计算各自 SHA256；
      2. 确认 tag 存在（缺省要求远端已有 tag；-CreateTag 可在当前 HEAD 打 tag 并推送）；
      3. 创建或更新 Release（标题 / 说明）；
      4. 只上传白名单内的两个附件，并清理历史遗留/多余附件；
      5. 复核附件列表，确保 Release 上恰好只剩这两个附件。

    完整规范见 docs/RELEASE_PROCESS.md。
.EXAMPLE
    # 发布已构建好的 v4.2.0（dist 下同时存在 win64.7z 与 linux64.tar.gz）
    .\release.ps1 -Version 4.2.0

    # 预览将要执行的动作（不改动远端）
    .\release.ps1 -Version 4.2.0 -DryRun

    # 版本尚未打 tag 时，在当前 HEAD 打 tag 并推送后发布
    .\release.ps1 -Version 4.2.0 -CreateTag
#>
param(
    [Parameter(Mandatory = $true)]
    [string]$Version,

    [string]$ArchivePath = "",
    [string]$LinuxArchivePath = "",
    [string]$Repo = "zly258/mesh2step",
    [string]$Title = "",
    [string]$NotesFile = "",
    [string]$TagCommit = "",
    [switch]$CreateTag,
    [switch]$NotLatest,
    [switch]$MakeLatest,
    [switch]$KeepExtraAssets,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectRoot

# --- 0. Normalize version / tag -------------------------------------------------
$Version = $Version.Trim().TrimStart('v', 'V')
if ($Version -notmatch '^\d+\.\d+\.\d+$') {
    throw "版本号格式非法：$Version（应形如 4.2.0）"
}
$Tag = "v$Version"
$ExpectedWinAssetName = "Mesh2STEP_v${Version}_win64.7z"
$ExpectedLinuxAssetName = "Mesh2STEP_v${Version}_linux64.tar.gz"
$AllowedAssets = @($ExpectedWinAssetName, $ExpectedLinuxAssetName)

if ([string]::IsNullOrWhiteSpace($Title)) {
    $Title = "Mesh2STEP v$Version"
}

# --- 1. Resolve and validate the two platform assets -----------------------------
if ([string]::IsNullOrWhiteSpace($ArchivePath)) {
    $ArchivePath = Join-Path $ProjectRoot "dist\Mesh2STEP_v${Version}_win64.7z"
}
if ([string]::IsNullOrWhiteSpace($LinuxArchivePath)) {
    $LinuxArchivePath = Join-Path $ProjectRoot "dist\Mesh2STEP_v${Version}_linux64.tar.gz"
}
if (-not (Test-Path $ArchivePath)) {
    throw "未找到 Windows 7z 附件：$ArchivePath`n请先执行 .\package.ps1 生成 $ExpectedWinAssetName"
}
if (-not (Test-Path $LinuxArchivePath)) {
    throw "未找到 Linux 附件：$LinuxArchivePath`n请在 Linux 环境/CI 生成 $ExpectedLinuxAssetName"
}
$ArchivePath = (Resolve-Path $ArchivePath).Path
$LinuxArchivePath = (Resolve-Path $LinuxArchivePath).Path
$WinAssetName = Split-Path -Leaf $ArchivePath
$LinuxAssetName = Split-Path -Leaf $LinuxArchivePath
if ($WinAssetName -ne $ExpectedWinAssetName) {
    Write-Host "[警告] Windows 附件名 $WinAssetName 与规范名 $ExpectedWinAssetName 不一致。" -ForegroundColor Yellow
}
if ($LinuxAssetName -ne $ExpectedLinuxAssetName) {
    Write-Host "[警告] Linux 附件名 $LinuxAssetName 与规范名 $ExpectedLinuxAssetName 不一致。" -ForegroundColor Yellow
}
if (-not (Test-Path $NotesFile)) { $NotesFile = "" }

$WinSizeMB = [Math]::Round((Get-Item $ArchivePath).Length / 1MB, 2)
$LinuxSizeMB = [Math]::Round((Get-Item $LinuxArchivePath).Length / 1MB, 2)
$WinSha256 = (Get-FileHash -Algorithm SHA256 $ArchivePath).Hash
$LinuxSha256 = (Get-FileHash -Algorithm SHA256 $LinuxArchivePath).Hash

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  Mesh2STEP Release 发布（双平台附件：Windows + Linux）" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  版本    : $Version" -ForegroundColor Gray
Write-Host "  Tag     : $Tag" -ForegroundColor Gray
Write-Host "  仓库    : $Repo" -ForegroundColor Gray
Write-Host "  Win附件 : $WinAssetName ($WinSizeMB MB)" -ForegroundColor Gray
Write-Host "  WinSHA  : $WinSha256" -ForegroundColor Gray
Write-Host "  Lin附件 : $LinuxAssetName ($LinuxSizeMB MB)" -ForegroundColor Gray
Write-Host "  LinSHA  : $LinuxSha256" -ForegroundColor Gray
Write-Host ""

if ($DryRun) {
    Write-Host "[DryRun] 不执行任何远端写操作，计划动作：" -ForegroundColor Yellow
    Write-Host "  1. 确保 tag $Tag 存在" -ForegroundColor Yellow
    Write-Host "  2. 确保 Release '$Title' 存在" -ForegroundColor Yellow
    Write-Host "  3. 上传 $WinAssetName 与 $LinuxAssetName（覆盖同名附件）" -ForegroundColor Yellow
    Write-Host "  4. 删除 $Tag 上除上述两个附件之外的全部附件" -ForegroundColor Yellow
    Write-Host "  5. 复核：附件数必须为 2 且与白名单一致" -ForegroundColor Yellow
    exit 0
}

# --- 2. GitHub CLI availability / auth -------------------------------------------
if (-not (Get-Command gh -ErrorAction SilentlyContinue)) {
    throw "未检测到 GitHub CLI (gh)，请先安装并执行 gh auth login"
}
& gh auth status 2>&1 | Out-Null
if ($LASTEXITCODE -ne 0) {
    throw "GitHub CLI 未登录，请先执行 gh auth login"
}

# --- 3. Tag must exist ------------------------------------------------------------
$tagExists = $true
& gh api "repos/$Repo/git/ref/tags/$Tag" 2>$null | Out-Null
if ($LASTEXITCODE -ne 0) { $tagExists = $false }

if (-not $tagExists) {
    if (-not $CreateTag) {
        throw "远端不存在 tag $Tag。确认无误后使用 -CreateTag 重新执行（或先手动推送该 tag）。"
    }
    Write-Host "[1/5] 创建并推送 tag $Tag ..." -ForegroundColor Yellow
    $tagTarget = if ($TagCommit) { $TagCommit } else { "HEAD" }
    & git tag -a $Tag $tagTarget -m "Mesh2STEP v$Version"
    if ($LASTEXITCODE -ne 0) { throw "本地创建 tag $Tag 失败" }
    & git push origin $Tag
    if ($LASTEXITCODE -ne 0) { throw "推送 tag $Tag 失败" }
    Write-Host "      tag $Tag -> $(git rev-list -n 1 $Tag)" -ForegroundColor Gray
} else {
    Write-Host "[1/5] tag $Tag 已存在，跳过。" -ForegroundColor Gray
}

# --- 4. Release create / update ----------------------------------------------------
$releaseExists = $true
& gh release view $Tag --repo $Repo 2>$null | Out-Null
if ($LASTEXITCODE -ne 0) { $releaseExists = $false }

# Release 说明正文：双平台附件信息 + SHA256 写入正文（不单独上传 SHA256SUMS.txt）
$notesBody = if ($NotesFile) {
    (Get-Content -Raw -Encoding UTF8 $NotesFile)
} else {
    @"
# Mesh2STEP v$Version

## 中文

Mesh2STEP 把离线三角网格逆向成可编辑的 STEP 实体。本页提供 Windows 64 位与 Linux 64 位两个免安装包。

### 安装

Windows 下载 ``$WinAssetName``，解压后运行 ``Mesh2STEP.exe``；Linux 下载 ``$LinuxAssetName``，解压后运行 ``Mesh2STEP/Mesh2STEP``。

## English

Mesh2STEP reverse-engineers an offline triangle mesh into an editable STEP solid. This release ships both portable Windows 64-bit and Linux 64-bit archives.

### Install

On Windows, download ``$WinAssetName``, extract it, and run ``Mesh2STEP.exe``. On Linux, download ``$LinuxAssetName``, extract it, and run ``Mesh2STEP/Mesh2STEP``.
"@
}
if ($notesBody -notmatch '## 下载 / Download|### 下载与校验') {
    $notesBody = @"
$notesBody

---

## 下载 / Download

| 项目 Item | 内容 Value |
|---|---|
| 文件 File | ``$WinAssetName`` / ``$LinuxAssetName`` |
| 大小 Size | $WinSizeMB MB / $LinuxSizeMB MB |
| SHA256 | ``$WinSha256`` / ``$LinuxSha256`` |
| 说明 Note | 每个版本恰好两个附件：Windows 与 Linux。Each release ships exactly two assets: Windows and Linux. |
"@
}
$notesFile = Join-Path $ProjectRoot ".tmp\release_notes\release_notes_$Tag.md"
New-Item -ItemType Directory -Force -Path (Split-Path -Parent $notesFile) | Out-Null
Set-Content -Path $notesFile -Value $notesBody -Encoding UTF8

if (-not $releaseExists) {
    Write-Host "[2/5] 创建 Release '$Title' ..." -ForegroundColor Yellow
    if ($NotLatest) {
        & gh release create $Tag --repo $Repo --title $Title --notes-file $notesFile --latest=false
    } else {
        & gh release create $Tag --repo $Repo --title $Title --notes-file $notesFile
    }
    if ($LASTEXITCODE -ne 0) { throw "创建 Release $Tag 失败" }
} else {
    Write-Host "[2/5] Release $Tag 已存在，更新标题与说明。" -ForegroundColor Gray
    & gh release edit $Tag --repo $Repo --title $Title --notes-file $notesFile
    if ($LASTEXITCODE -ne 0) { throw "更新 Release $Tag 失败" }
}

# --- 5. Upload the two whitelisted assets -------------------------------------------
$localAssets = @(
    @{ Path = $ArchivePath; Name = $WinAssetName },
    @{ Path = $LinuxArchivePath; Name = $LinuxAssetName }
)
foreach ($item in $localAssets) {
    $assetName = $item.Name
    $assetPath = $item.Path
    $localSize = (Get-Item $assetPath).Length
    $jqSize = '.assets[] | select(.name == "' + $assetName + '") | .size'
    $existingSize = @(& gh release view $Tag --repo $Repo --json assets --jq $jqSize)
    if ($LASTEXITCODE -eq 0 -and $existingSize.Count -gt 0 -and [int64]$existingSize[0] -eq $localSize) {
        Write-Host "[3/5] 附件 $assetName 已存在且大小一致（$localSize 字节），跳过上传。" -ForegroundColor Gray
    } else {
        Write-Host "[3/5] 上传附件 $assetName ..." -ForegroundColor Yellow
        & gh release upload $Tag $assetPath --repo $Repo --clobber
        if ($LASTEXITCODE -ne 0) { throw "上传 $assetName 失败" }
    }
}

# --- 6. Enforce the convention: drop every asset outside the whitelist ----------------
if ($KeepExtraAssets) {
    Write-Host "[4/5] -KeepExtraAssets：跳过附件清理（不符合发布规范，仅供调试）。" -ForegroundColor Yellow
} else {
    Write-Host "[4/5] 清理多余附件（规范：Release 只保留 Windows 7z + Linux tar.gz）..." -ForegroundColor Yellow
    $assets = @(& gh release view $Tag --repo $Repo --json assets --jq '.assets[].name')
    if ($LASTEXITCODE -ne 0) { throw "读取 Release 附件列表失败" }
    foreach ($asset in $assets) {
        if ($asset -and ($AllowedAssets -notcontains $asset)) {
            Write-Host "      删除附件 $asset" -ForegroundColor DarkYellow
            & gh release delete-asset $Tag $asset --repo $Repo --yes 2>&1 | Out-Null
            if ($LASTEXITCODE -ne 0) { throw "删除附件 $asset 失败" }
        }
    }
}

# --- 7. Verify -----------------------------------------------------------------------
Write-Host "[5/5] 复核附件列表 ..." -ForegroundColor Green
$final = @(& gh release view $Tag --repo $Repo --json assets --jq '.assets[].name')
if ($LASTEXITCODE -ne 0) { throw "读取 Release 附件列表失败" }
$final = @($final | Where-Object { $_ } | Sort-Object)
$expectedSorted = @(@($ExpectedWinAssetName, $ExpectedLinuxAssetName) | Sort-Object)

if ($KeepExtraAssets) {
    Write-Host "      [跳过严格复核] 当前附件：$($final -join ', ')" -ForegroundColor Yellow
} elseif ($final.Count -ne 2 -or (Compare-Object -ReferenceObject $expectedSorted -DifferenceObject $final)) {
    throw "发布规范校验失败：Release $Tag 的附件为 [$($final -join ', ')]，期望恰好两个附件 [$($ExpectedWinAssetName, $ExpectedLinuxAssetName -join ', ')]"
}

if ($MakeLatest) {
    $releaseId = (& gh api "repos/$Repo/releases/tags/$Tag" --jq '.id' 2>$null)
    if ($LASTEXITCODE -eq 0 -and $releaseId) {
        & gh api -X PATCH "repos/$Repo/releases/$releaseId" -f make_latest=true 2>&1 | Out-Null
        if ($LASTEXITCODE -eq 0) { Write-Host "      已将 $Tag 标记为 Latest。" -ForegroundColor Gray }
    }
}

Write-Host ""
Write-Host "============================================================" -ForegroundColor Green
Write-Host "  发布完成，符合规范 ✓" -ForegroundColor Green
Write-Host "  Release : https://github.com/$Repo/releases/tag/$Tag" -ForegroundColor Green
Write-Host "  附件    : $WinAssetName ($WinSizeMB MB) + $LinuxAssetName ($LinuxSizeMB MB)" -ForegroundColor Green
Write-Host "  SHA256  : $WinSha256 / $LinuxSha256" -ForegroundColor Green
Write-Host "============================================================" -ForegroundColor Green
