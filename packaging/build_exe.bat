@echo off
setlocal
echo === Mesh2STEP Windows Standalone Build (PyInstaller) ===
cd /d "%~dp0.."

if not exist "mesh2step\ai\models\face_prim_net.onnx" (
    echo [1/2] Pre-trained ONNX model missing, training lightweight model...
    python -m mesh2step train-ai --out-dir build_ai_data
)

echo [2/2] Building standalone Mesh2STEP package...
pyinstaller --clean --noconfirm packaging\mesh2step.spec

echo Done! Output executable: dist\Mesh2STEP\Mesh2STEP.exe
endlocal
