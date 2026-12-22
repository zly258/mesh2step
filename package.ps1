<#
.SYNOPSIS
    Build Mesh2STEP standalone Windows executable (.exe) via PyInstaller and package into a .7z archive.
.EXAMPLE
    .\package.ps1
    .\package.ps1 -PythonExe "C:\miniconda3\envs\occ\python.exe"
    .\package.ps1 -SkipClean
#>
param(
    [string]$PythonExe = "",
    [string]$SevenZipExe = "",
    [switch]$SkipClean,
    [switch]$Fast
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectRoot

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  Mesh2STEP Windows EXE + 7z One-Click Packager" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan

# 1. Resolve Python interpreter
if ([string]::IsNullOrWhiteSpace($PythonExe)) {
    if ($env:CONDA_PREFIX -and (Test-Path (Join-Path $env:CONDA_PREFIX "python.exe"))) {
        $PythonExe = Join-Path $env:CONDA_PREFIX "python.exe"
    } elseif (Test-Path (Join-Path $ProjectRoot ".venv\Scripts\python.exe")) {
        $PythonExe = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
    } else {
        $PythonExe = "python"
    }
}
Write-Host "[1/5] Python: $PythonExe" -ForegroundColor Gray

# Verify PyInstaller is available
& $PythonExe -c "import PyInstaller" 2>$null
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller 未安装，请先执行：$PythonExe -m pip install pyinstaller"
}

# Read version dynamically from mesh2step/__init__.py
$Version = (& $PythonExe -c "import re, pathlib; m = re.search(r'__version__\s*=\s*[\x22\x27]([^\x22\x27]+)', pathlib.Path('mesh2step/__init__.py').read_text(encoding='utf-8')); print(m.group(1) if m else '2.5.0')").Trim()
if ([string]::IsNullOrWhiteSpace($Version)) { $Version = "2.5.0" }
Write-Host "      Version: v$Version" -ForegroundColor Gray

$BuildDir = Join-Path $ProjectRoot "build"
$DistDir = Join-Path $ProjectRoot "dist"
$AppDir = Join-Path $DistDir "Mesh2STEP"
$SpecFile = Join-Path $ProjectRoot "packaging\mesh2step.spec"
$ArchiveName = "Mesh2STEP_v${Version}_win64.7z"
$ArchivePath = Join-Path $DistDir $ArchiveName

# 2. Clean previous build artifacts
if ($Fast) { $SkipClean = $true }
if (-not $SkipClean) {
    Write-Host "[2/5] Cleaning previous build/dist artifacts..." -ForegroundColor Yellow
    if (Test-Path $BuildDir) { Remove-Item -Recurse -Force $BuildDir }
    if (Test-Path $AppDir)   { Remove-Item -Recurse -Force $AppDir }
    if (Test-Path $ArchivePath) { Remove-Item -Force $ArchivePath }
}
New-Item -ItemType Directory -Force -Path $BuildDir | Out-Null
New-Item -ItemType Directory -Force -Path $DistDir  | Out-Null

# 3. Generate Windows .ico from mesh2step/ui/logo.png (if Pillow is installed)
Write-Host "[3/5] Generating Windows application icon (build\mesh2step.ico)..." -ForegroundColor Yellow
$LogoPng = Join-Path $ProjectRoot "mesh2step\ui\logo.png"
$IcoFile = Join-Path $BuildDir "mesh2step.ico"
if (Test-Path $LogoPng) {
    & $PythonExe -c "
from PIL import Image
img = Image.open(r'$LogoPng').convert('RGBA')
img.save(r'$IcoFile', format='ICO', sizes=[(16,16),(24,24),(32,32),(48,48),(64,64),(128,128),(256,256)])
print('      Icon generated:', r'$IcoFile')
" 2>$null
    if ($LASTEXITCODE -ne 0) {
        Write-Host "      Pillow 未安装或转换跳过，将使用默认图标。" -ForegroundColor DarkYellow
    }
}

# 4. Run PyInstaller
Write-Host "[4/5] Building standalone Mesh2STEP.exe via PyInstaller..." -ForegroundColor Yellow
$env:PYTHONPATH = if ($env:PYTHONPATH) { "$ProjectRoot;$env:PYTHONPATH" } else { $ProjectRoot }

# PyInstaller >= 6 loads hook-setuptools.py during analysis and aborts with
# "TypeError: '<' not supported between instances of 'NoneType' and 'tuple'"
# when the interpreter ships setuptools without its distribution metadata
# (common in slimmed conda environments).  Recover with a workspace-scoped
# setuptools install before handing over to PyInstaller.
& $PythonExe -c "import importlib.metadata as m; m.version('setuptools')" 2>$null | Out-Null
$setuptoolsReady = ($LASTEXITCODE -eq 0)
if (-not $setuptoolsReady) {
    $FallbackSite = Join-Path $ProjectRoot ".tmp\pylibs"
    if (Test-Path (Join-Path $FallbackSite "setuptools")) {
        Write-Host "      setuptools metadata missing; using local fallback $FallbackSite" -ForegroundColor DarkYellow
        $env:PYTHONPATH = "$FallbackSite;$env:PYTHONPATH"
    } else {
        throw "缺少 setuptools 元数据，PyInstaller 无法加载 hook-setuptools.py。请执行：$PythonExe -m pip install setuptools"
    }
}

$pyiArgs = @("-m", "PyInstaller", "--noconfirm")
if (-not $SkipClean) { $pyiArgs += "--clean" }
$pyiArgs += $SpecFile
& $PythonExe @pyiArgs
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller 打包失败 (exit=$LASTEXITCODE)"
}

$ExePath = Join-Path $AppDir "Mesh2STEP.exe"
if (-not (Test-Path $ExePath)) {
    throw "未找到生成的 $ExePath"
}

# Copy concise release docs alongside executable
foreach ($doc in @("README.md", "CHANGELOG.md", "LICENSE")) {
    $srcDoc = Join-Path $ProjectRoot $doc
    if (Test-Path $srcDoc) {
        Copy-Item -Force $srcDoc (Join-Path $AppDir $doc)
    }
}

# 5. Compress dist\Mesh2STEP into .7z archive (prefer 7z.exe, fallback to py7zr)
Write-Host "[5/5] Compressing into $ArchiveName ..." -ForegroundColor Yellow
if ([string]::IsNullOrWhiteSpace($SevenZipExe)) {
    $cmd7z = Get-Command "7z" -ErrorAction SilentlyContinue
    if ($cmd7z) {
        $SevenZipExe = $cmd7z.Source
    } else {
        foreach ($cand in @(
            "C:\Program Files\7-Zip\7z.exe",
            "C:\Program Files (x86)\7-Zip\7z.exe"
        )) {
            if (Test-Path $cand) {
                $SevenZipExe = $cand
                break
            }
        }
    }
}

if (-not [string]::IsNullOrWhiteSpace($SevenZipExe) -and (Test-Path $SevenZipExe)) {
    Push-Location $DistDir
    try {
        $mxLevel = if ($Fast) { "-mx=5" } else { "-mx=7" }
        & $SevenZipExe a -t7z $mxLevel -m0=lzma2 -mmt=on $ArchivePath "Mesh2STEP" 
        if ($LASTEXITCODE -ne 0) {
            throw "7z 压缩失败 (exit=$LASTEXITCODE)"
        }
    } finally {
        Pop-Location
    }
} else {
    Write-Host "      未检测到 7z.exe，尝试使用 Python py7zr 模块压缩..." -ForegroundColor DarkYellow
    & $PythonExe -c "
import pathlib, py7zr
src = pathlib.Path(r'$AppDir')
out = pathlib.Path(r'$ArchivePath')
with py7zr.SevenZipFile(out, 'w') as zf:
    zf.writeall(src, arcname='Mesh2STEP')
"
    if ($LASTEXITCODE -ne 0) {
        throw "未找到 7-Zip (7z.exe) 且未安装 py7zr。请安装 7-Zip 或执行：$PythonExe -m pip install py7zr"
    }
}

	# Fail closed if conda MKL was traced in again. NumPy/SciPy use the OpenBLAS
	# copies in numpy.libs / scipy.libs; the full oneAPI set is about 100 MB extra.
	$mklHits = @(Get-ChildItem -Path $AppDir -Recurse -File -ErrorAction SilentlyContinue | Where-Object {
		$_.Name -match '^(mkl_|libiomp|impi\.dll)'
	})
	if ($mklHits.Count -gt 0) {
		$shown = ($mklHits | Select-Object -First 8 | ForEach-Object { $_.Name }) -join ', '
		throw "打包混入了 Intel MKL（$shown）。这些库不应进入发行包，见 packaging/mesh2step.spec 的 _DROP_BINARY_PREFIXES。"
	}

	$SizeMB = [Math]::Round((Get-Item $ArchivePath).Length / 1MB, 2)
	if ($SizeMB -gt 140) {
		throw "7z 体积 $SizeMB MB 超过 140 MB 上限。v3.6–v3.10 约为 94 MB；体积暴涨通常表示又打进了整套 MKL。"
	}
	$Sha256 = (Get-FileHash -Algorithm SHA256 $ArchivePath).Hash

Write-Host ""
Write-Host "============================================================" -ForegroundColor Green
Write-Host "  打包完成！" -ForegroundColor Green
Write-Host "  EXE 路径 : $ExePath" -ForegroundColor Green
Write-Host "  7z 归档  : $ArchivePath ($SizeMB MB)" -ForegroundColor Green
Write-Host "  SHA256   : $Sha256" -ForegroundColor Green
Write-Host "============================================================" -ForegroundColor Green
