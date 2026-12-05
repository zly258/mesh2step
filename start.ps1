<#
.SYNOPSIS
    Mesh2STEP Windows PowerShell Launcher (starts the Qt Fusion Desktop Workbench).
.EXAMPLE
    .\start.ps1
    .\start.ps1 "path\to\model.stl"
#>
param(
    [Parameter(Position = 0)]
    [string]$InputMesh = ""
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectRoot
$env:PYTHONPATH = $ProjectRoot

$PythonExe = "python"
if ($env:CONDA_PREFIX -and (Test-Path (Join-Path $env:CONDA_PREFIX "python.exe"))) {
    $PythonExe = Join-Path $env:CONDA_PREFIX "python.exe"
}

Write-Host "Starting Mesh2STEP v3.0 Desktop Workbench..." -ForegroundColor Cyan
if ($InputMesh -ne "") {
    & $PythonExe -m mesh2step ui "$InputMesh"
} else {
    & $PythonExe -m mesh2step ui
}
