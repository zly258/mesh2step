@echo off
setlocal
echo === Mesh2STEP Windows Standalone Build (Nuitka) ===
cd /d "%~dp0.."

python -m nuitka ^
    --standalone ^
    --windows-console-mode=disable ^
    --enable-plugin=pyside6 ^
    --include-data-dir=mesh2step/ui/assets=mesh2step/ui/assets ^
    --include-data-dir=mesh2step/ai/models=mesh2step/ai/models ^
    --nofollow-import-to=torch,onnx,matplotlib,tkinter,pytest ^
    --output-dir=dist_nuitka ^
    --output-filename=Mesh2STEP.exe ^
    mesh2step/__main__.py

echo Done! Output executable in dist_nuitka\
endlocal
