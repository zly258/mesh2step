# -*- mode: python ; coding: utf-8 -*-
"""Ultra-slim PyInstaller spec for Mesh2STEP standalone Windows .exe (lean VTK GPU + OCCT)."""

from pathlib import Path
from PyInstaller.utils.hooks import collect_dynamic_libs

project_root = Path(SPECPATH).parent
ico_path = project_root / "build" / "mesh2step.ico"

datas = [
    (str(project_root / "mesh2step" / "ui" / "logo.png"), "mesh2step/ui"),
    (str(project_root / "mesh2step" / "ui" / "assets" / "alipay_qr.png"), "mesh2step/ui/assets"),
    (str(project_root / "mesh2step" / "ui" / "assets" / "check_white.png"), "mesh2step/ui/assets"),
]

# Collect OCP and planar-domain GEOS libraries; PyInstaller traces PE DLL dependencies
# for the exact whitelisted vtkmodules.* extensions below (no vtkmodules.all / no OCC / no onnxruntime).
binaries = []
try:
    binaries += collect_dynamic_libs("OCP")
    binaries += collect_dynamic_libs("shapely")
except Exception:
    pass

# Exact minimal VTK module whitelist (no vtkInteractionWidgets / vtkRenderingAnnotation / vtkRenderingVolume)
VTK_LEAN_HIDDENIMPORTS = [
    "vtkmodules.vtkCommonCore",
    "vtkmodules.vtkCommonDataModel",
    "vtkmodules.vtkCommonExecutionModel",
    "vtkmodules.vtkCommonMath",
    "vtkmodules.vtkCommonMisc",
    "vtkmodules.vtkCommonSystem",
    "vtkmodules.vtkCommonTransforms",
    "vtkmodules.vtkFiltersCore",
    "vtkmodules.vtkFiltersGeneral",
    "vtkmodules.vtkFiltersSources",
    "vtkmodules.vtkInteractionStyle",
    "vtkmodules.vtkRenderingCore",
    "vtkmodules.vtkRenderingFreeType",
    "vtkmodules.vtkRenderingOpenGL2",
    "vtkmodules.vtkRenderingUI",
    "vtkmodules.qt",
    "vtkmodules.qt.QVTKRenderWindowInteractor",
    "vtkmodules.util",
    "vtkmodules.util.numpy_support",
    "vtkmodules.util.vtkConstants",
    "vtkmodules.numpy_interface",
    "vtkmodules.numpy_interface.dataset_adapter",
]

hiddenimports = [
    "mesh2step.safe_worker",
    "mesh2step.pipeline",
    "mesh2step.cli",
    "mesh2step.ui.main_window",
    "mesh2step.ui.viewport_common",
    "mesh2step.ui.vtk_viewport",
    "mesh2step.ui.batch_dialog",
    # Explicit hiddenimports for PEP 562 lazy package exports
    "mesh2step.export.compare_report",
    "mesh2step.export.qa_report",
    "mesh2step.export.step_exporter",
    "mesh2step.export.xde_step_writer",
    "mesh2step.io.denoising",
    "mesh2step.io.fbx_loader",
    "mesh2step.io.free_edges",
    "mesh2step.io.mesh_loader",
    "mesh2step.io.step_loader",
    "mesh2step.geometry.complex_topology",
    "mesh2step.geometry.fitting",
    "mesh2step.geometry.regularization",
    "mesh2step.geometry.segmentation",
    "mesh2step.reconstructors.analytic_faces",
    "mesh2step.reconstructors.base",
    "mesh2step.reconstructors.brep_builder",
    "mesh2step.reconstructors.component_analyzer",
    "mesh2step.reconstructors.feature_surfaces",
    "mesh2step.reconstructors.fillet_handler",
    "mesh2step.reconstructors.freeform",
    "mesh2step.reconstructors.helical_pipe",
    "mesh2step.reconstructors.intersecting_cylinders",
    "mesh2step.reconstructors.mesh_instancer",
    "mesh2step.reconstructors.multi_body",
    "mesh2step.reconstructors.organic_surface",
    "mesh2step.reconstructors.planar_patch",
    "mesh2step.reconstructors.radial_nurbs",
    "shapely",
    "shapely.geometry",
    "shapely.ops",
    "mesh2step.reconstructors.revolved",
    "mesh2step.reconstructors.solid_assembler",
    "mesh2step.reconstructors.torus_elbow",
    "scipy.optimize",
    "scipy.spatial",
    "scipy.spatial.transform._rotation_groups",
    "trimesh",
    *VTK_LEAN_HIDDENIMPORTS,
]

excludes = [
    # Prevent vtkmodules.all & heavy unused VTK widget/volume modules
    "vtk",
    "vtkmodules.all",
    "vtkmodules.vtkInteractionWidgets",
    "vtkmodules.vtkRenderingAnnotation",
    "vtkmodules.vtkRenderingVolume",
    "vtkmodules.vtkRenderingVolumeOpenGL2",
    "vtkmodules.vtkRenderingContext2D",
    "vtkmodules.vtkRenderingContextOpenGL2",
    # Pure-geometric ultra-slim build: exclude onnxruntime (~38 MB) and all ML/Conda bloat (~1.25 GB)
    "onnxruntime",
    "tensorflow",
    "tensorflow_core",
    "tensorboard",
    "keras",
    "h5py",
    "grpc",
    "grpcio",
    "absl",
    "ml_dtypes",
    "opt_einsum",
    "OCC",
    "skimage",
    "imageio",
    "cryptography",
    "OpenSSL",
    "lxml",
    "pyglet",
    "networkx",
    "rtree",
    "meshio",
    "torch",
    "torchvision",
    "torchaudio",
    "onnx",
    "matplotlib",
    "mpl_toolkits",
    "PIL",
    "Pillow",
    "sympy",
    "pandas",
    "sklearn",
    "cv2",
    # Unused SciPy subpackages (~20-25 MB); keep optimize, spatial, sparse, linalg, special, fft, constants
    "scipy.stats",
    "scipy.signal",
    "scipy.ndimage",
    "scipy.io",
    "scipy.interpolate",
    "scipy.integrate",
    "scipy.odr",
    "scipy.cluster",
    "scipy.datasets",
    "scipy.misc",
    # Dev / notebook / test suites (safe: keeps setuptools/distutils/unittest needed by hooks & scipy)
    "tkinter",
    "IPython",
    "jupyter",
    "notebook",
    "pytest",
    "test",
    "tests",
    "doctest",
    "pdb",
    "idlelib",
    "turtledemo",
    "lib2to3",
    "pydoc_data",
    "numpy.tests",
    "numpy._core.tests",
    "numpy.core.tests",
    "numpy.f2py.tests",
    "numpy.linalg.tests",
    "numpy.random.tests",
    "numpy.typing.tests",
    "scipy.tests",
    "scipy.optimize.tests",
    "scipy.spatial.tests",
    "scipy.sparse.tests",
    "scipy.linalg.tests",
    "scipy.special.tests",
    "scipy.fft.tests",
    "trimesh.tests",
    "docutils",
    "sphinx",
    # Unused PySide6 / PyQt6 modules (keep QtCore, QtGui, QtWidgets, QtOpenGL*)
    "PySide6.QtWebEngine",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.Qt3DInput",
    "PySide6.Qt3DExtras",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtNetwork",
    "PySide6.QtSql",
    "PySide6.QtSvg",
    "PySide6.QtSvgWidgets",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtGraphs",
    "PySide6.QtDesigner",
    "PySide6.QtHelp",
    "PySide6.QtLocation",
    "PySide6.QtPositioning",
    "PySide6.QtRemoteObjects",
    "PySide6.QtScxml",
    "PySide6.QtSensors",
    "PySide6.QtSerialPort",
    "PySide6.QtSpatialAudio",
    "PySide6.QtStateMachine",
    "PySide6.QtTest",
    "PySide6.QtTextToSpeech",
    "PySide6.QtVirtualKeyboard",
    "PySide6.QtWebChannel",
    "PySide6.QtWebSockets",
    "PySide6.QtXml",
    "PySide6.QtDBus",
    "PySide6.QtBluetooth",
    "PySide6.QtNfc",
]

a = Analysis(
    [str(project_root / "mesh2step" / "__main__.py")],
    pathex=[str(project_root)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)

# ---------------------------------------------------------------------------
# Post-Analysis binary, data & pure-Python pruning (dependency-preserving)
# ---------------------------------------------------------------------------
_DROP_BINARY_PREFIXES = (
    # OCCT Draw/Tcl test harness DLLs (not linked by OCP.pyd)
    "tkdraw",
    "tkdcaf",
    "tkviewertest",
    "tktoptest",
    "tkqadraw",
    "tkxsdraw",
    "tkivtkdraw",
    "libtkdraw",
    "libtkdcaf",
    "libtkviewertest",
    "libtktoptest",
    "libtkqadraw",
    "libtkxsdraw",
    "libtkivtkdraw",
    # Conda Library\bin Intel oneAPI MKL. NumPy/SciPy already ship OpenBLAS
    # under numpy.libs and scipy.libs. Collecting MKL pulls every CPU kernel
    # (def/mc3/avx2/avx512/avx10), both thread runtimes, and ScaLAPACK, and
    # roughly doubles the 7z (v4.0.0 was 197 MB versus ~94 MB).
    "mkl_",
    "mkl-",
    "libiomp",
    "impi.dll",
    "impi.",
    # Unused Qt & software OpenGL rasterizer DLLs
    "qt6webengine",
    "qt6qml",
    "qt6quick",
    "qt6pdf",
    "qt6multimedia",
    "qt63d",
    "qt6charts",
    "qt6designer",
    "qt6sql",
    "qt6virtualkeyboard",
    "qt6shadertools",
    "qt6test",
    "qt6help",
    "qt6sensors",
    "qt6bluetooth",
    "qt6nfc",
    "qt6positioning",
    "qt6location",
    "qt6serialport",
    "qt6remoteobjects",
    "qt6webchannel",
    "qt6websockets",
    "qt6scxml",
    "qt6statemachine",
    "qt6texttospeech",
    "opengl32sw",
    # Linux 共享库（与上面 Windows DLL 前缀一一对应）
    "libqt6webengine",
    "libqt6qml",
    "libqt6quick",
    "libqt6pdf",
    "libqt6multimedia",
    "libqt63d",
    "libqt6charts",
    "libqt6designer",
    "libqt6sql",
    "libqt6virtualkeyboard",
    "libqt6shadertools",
    "libqt6test",
    "libqt6help",
    "libqt6sensors",
    "libqt6bluetooth",
    "libqt6nfc",
    "libqt6positioning",
    "libqt6location",
    "libqt6serialport",
    "libqt6remoteobjects",
    "libqt6webchannel",
    "libqt6websockets",
    "libqt6scxml",
    "libqt6statemachine",
    "libqt6texttospeech",
    # GTK3 平台主题插件（platformthemes/libqgtk3.so）及其独占的 GTK 运行库
    "libqgtk3",
    "libqtvirtualkeyboard",
    "libgtk-3",
    "libgdk-3",
    "libatk-1.0",
    "libatk-bridge-2.0",
    "libgdk_pixbuf-2.0",
    "libepoxy",
    "libatspi",
)

_DROP_QT_PLUGIN_DIRS = (
    "/qml/",
    "/mediaservice/",
    "/position/",
    "/printsupport/",
    "/sqldrivers/",
    "/texttospeech/",
    "/tls/",
    "/networkinformation/",
    "/generic/",
    "/geometryloaders/",
    "/sceneparsers/",
    "/renderers/",
    "/multimedia/",
    "/webview/",
)

_DROP_DEV_SUFFIXES = (".pdb", ".lib", ".a", ".h", ".hpp", ".cmake", ".pyc")


def _keep_binary(entry) -> bool:
    dest = entry[0].replace("\\", "/").lower()
    name = Path(dest).name
    if any(name.startswith(p) for p in _DROP_BINARY_PREFIXES):
        return False
    if any(d in dest for d in _DROP_QT_PLUGIN_DIRS):
        return False
    if dest.endswith(_DROP_DEV_SUFFIXES):
        return False
    return True


def _keep_data(entry) -> bool:
    dest = entry[0].replace("\\", "/").lower()
    if "/translations/" in dest and dest.endswith(".qm"):
        name = Path(dest).name
        if not ("_zh_cn" in name or "_en" in name):
            return False
    if any(d in dest for d in _DROP_QT_PLUGIN_DIRS):
        return False
    if "/tests/" in dest or "/test/" in dest or dest.endswith(_DROP_DEV_SUFFIXES):
        return False
    return True


a.binaries = [b for b in a.binaries if _keep_binary(b)]
a.datas = [d for d in a.datas if _keep_data(d)]
a.pure = [
    p for p in a.pure
    if ".tests." not in p[0] and not p[0].endswith(".tests")
]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Mesh2STEP",
    icon=str(ico_path) if ico_path.is_file() else None,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="Mesh2STEP",
)
