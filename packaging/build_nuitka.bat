@echo off
setlocal
echo === Mesh2STEP Windows Standalone Build (Nuitka) ===
cd /d "%~dp0.."

python -m nuitka ^
    --standalone ^
    --windows-console-mode=disable ^
    --enable-plugin=pyside6 ^
    --include-data-file=mesh2step/ui/logo.png=mesh2step/ui/logo.png ^
    --nofollow-import-to=torch,matplotlib,tkinter,pytest ^
    --output-dir=dist_nuitka ^
    --output-filename=Mesh2STEP.exe ^
    mesh2step/__main__.py

echo Done! Output executable in dist_nuitka\
endlocal
