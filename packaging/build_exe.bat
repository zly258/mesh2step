@echo off
setlocal
echo === Mesh2STEP Windows Standalone Build (PyInstaller) ===
cd /d "%~dp0.."

echo [1/1] Building standalone Mesh2STEP package...
pyinstaller --clean --noconfirm packaging\mesh2step.spec

echo Done! Output executable: dist\Mesh2STEP\Mesh2STEP.exe
endlocal
