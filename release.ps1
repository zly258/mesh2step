<#
.SYNOPSIS
    Publish a Mesh2STEP GitHub Release whose only asset is the .7z archive that packages the EXE.
.DESCRIPTION
    发布规范（强制）：每个 GitHub Release 只允许存在一个附件 —— 打包 EXE 的 .7z 压缩包
    （命名：Mesh2STEP_v<version>_win64.7z）。

    本脚本按规范完成一次发布：
      1. 校验 .7z 附件存在、命名合规，并计算 SHA256；
      2. 确认 tag 存在（缺省要求远端已有 tag；-CreateTag 可在当前 HEAD 打 tag 并推送）；
      3. 创建或更新 Release（标题 / 说明）；
      4. 只上传该 .7z，并清理历史遗留附件（changes.zip、source.zip、SHA256SUMS.txt 等）；
      5. 复核附件列表，确保 Release 上只剩 1 个 .7z。

    完整规范见 docs/RELEASE_PROCESS.md。
.EXAMPLE
    # 发布已构建好的 v3.8.0
    .\release.ps1 -Version 3.8.0

    # 预览将要执行的动作（不改动远端）
    .\release.ps1 -Version 3.8.0 -DryRun

    # 版本尚未打 tag 时，在当前 HEAD 打 tag 并推送后发布
    .\release.ps1 -Version 3.7.0 -CreateTag
#>
param(
    [Parameter(Mandatory = $true)]
    [string]$Version,

    [string]$ArchivePath = "",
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
    throw "版本号格式非法：$Version（应形如 3.8.0）"
}
$Tag = "v$Version"
$ExpectedAssetName = "Mesh2STEP_v${Version}_win64.7z"

if ([string]::IsNullOrWhiteSpace($Title)) {
    $Title = "Mesh2STEP v$Version"
}

# --- 1. Resolve and validate the single asset ------------------------------------
if ([string]::IsNullOrWhiteSpace($ArchivePath)) {
    $ArchivePath = Join-Path $ProjectRoot "dist\Mesh2STEP_v${Version}_win64.7z"
}
if (-not (Test-Path $ArchivePath)) {
    throw "未找到 7z 附件：$ArchivePath`n请先执行 .\package.ps1 生成 $ExpectedAssetName"
}
$ArchivePath = (Resolve-Path $ArchivePath).Path
$AssetName = Split-Path -Leaf $ArchivePath
if ($AssetName -ne $ExpectedAssetName) {
    Write-Host "[警告] 附件名 $AssetName 与规范名 $ExpectedAssetName 不一致。" -ForegroundColor Yellow
}
if (-not (Test-Path $NotesFile)) { $NotesFile = "" }

$SizeMB = [Math]::Round((Get-Item $ArchivePath).Length / 1MB, 2)
$Sha256 = (Get-FileHash -Algorithm SHA256 $ArchivePath).Hash

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  Mesh2STEP Release 发布（仅保留 7z 附件）" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  版本    : $Version" -ForegroundColor Gray
Write-Host "  Tag     : $Tag" -ForegroundColor Gray
Write-Host "  仓库    : $Repo" -ForegroundColor Gray
Write-Host "  附件    : $AssetName ($SizeMB MB)" -ForegroundColor Gray
Write-Host "  SHA256  : $Sha256" -ForegroundColor Gray
Write-Host ""

if ($DryRun) {
    Write-Host "[DryRun] 不执行任何远端写操作，计划动作：" -ForegroundColor Yellow
    Write-Host "  1. 确保 tag $Tag 存在" -ForegroundColor Yellow
    Write-Host "  2. 确保 Release '$Title' 存在" -ForegroundColor Yellow
    Write-Host "  3. 上传 $AssetName（覆盖同名附件）" -ForegroundColor Yellow
    Write-Host "  4. 删除 $Tag 上除 $AssetName 之外的全部附件" -ForegroundColor Yellow
    Write-Host "  5. 复核：附件数必须为 1" -ForegroundColor Yellow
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

# Release 说明正文：附件信息 + SHA256 写入正文（不再单独上传 SHA256SUMS.txt）
$notesBody = if ($NotesFile) {
    (Get-Content -Raw -Encoding UTF8 $NotesFile)
} else {
    @"
# Mesh2STEP v$Version

## 中文

Mesh2STEP 把离线三角网格逆向成可编辑的 STEP 实体。本页只提供一个 Windows 64 位免安装包。

### 安装

下载下方唯一附件，解压后运行 ``Mesh2STEP.exe``。

## English

Mesh2STEP reverse-engineers an offline triangle mesh into an editable STEP solid. This release ships one portable Windows 64-bit archive.

### Install

Download the single asset below, extract it, and run ``Mesh2STEP.exe``.
"@
}
if ($notesBody -notmatch '## 下载 / Download|### 下载与校验') {
    $notesBody = @"
$notesBody

---

## 下载 / Download

| 项目 Item | 内容 Value |
|---|---|
| 文件 File | ``$AssetName`` |
| 大小 Size | $SizeMB MB |
| SHA256 | ``$Sha256`` |
| 说明 Note | 每个版本只有这一个附件。Each release has exactly one asset. |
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

# --- 5. Upload the single 7z asset --------------------------------------------------
$localSize = (Get-Item $ArchivePath).Length
$jqSize = '.assets[] | select(.name == "' + $AssetName + '") | .size'
$existingSize = @(& gh release view $Tag --repo $Repo --json assets --jq $jqSize)
if ($LASTEXITCODE -eq 0 -and $existingSize.Count -gt 0 -and [int64]$existingSize[0] -eq $localSize) {
    Write-Host "[3/5] 附件 $AssetName 已存在且大小一致（$localSize 字节），跳过上传。" -ForegroundColor Gray
} else {
    Write-Host "[3/5] 上传附件 $AssetName ..." -ForegroundColor Yellow
    & gh release upload $Tag $ArchivePath --repo $Repo --clobber
    if ($LASTEXITCODE -ne 0) { throw "上传 $AssetName 失败" }
}

# --- 6. Enforce the convention: drop every other asset --------------------------------
if ($KeepExtraAssets) {
    Write-Host "[4/5] -KeepExtraAssets：跳过附件清理（不符合发布规范，仅供调试）。" -ForegroundColor Yellow
} else {
    Write-Host "[4/5] 清理多余附件（规范：Release 只保留打包 EXE 的 7z）..." -ForegroundColor Yellow
    $assets = @(& gh release view $Tag --repo $Repo --json assets --jq '.assets[].name')
    if ($LASTEXITCODE -ne 0) { throw "读取 Release 附件列表失败" }
    foreach ($asset in $assets) {
        if ($asset -and $asset -ne $AssetName) {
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
$final = @($final | Where-Object { $_ })

if ($final.Count -ne 1 -or $final[0] -ne $AssetName) {
    throw "发布规范校验失败：Release $Tag 的附件为 [$($final -join ', ')]，期望仅 [$AssetName]"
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
Write-Host "  附件    : $($final[0]) ($SizeMB MB)" -ForegroundColor Green
Write-Host "  SHA256  : $Sha256" -ForegroundColor Green
Write-Host "============================================================" -ForegroundColor Green
