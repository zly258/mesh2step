"""Unified OpenCASCADE compatibility layer supporting pythonocc-core (OCC.Core) and cadquery-ocp (OCP)."""

from __future__ import annotations

BACKEND = "none"

try:
    from OCC.Core.BRep import BRep_Tool
    from OCC.Core.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
    from OCC.Core.BRepBuilderAPI import (
        BRepBuilderAPI_MakeEdge,
        BRepBuilderAPI_MakeFace,
        BRepBuilderAPI_MakeSolid,
        BRepBuilderAPI_MakeVertex,
        BRepBuilderAPI_MakeWire,
        BRepBuilderAPI_Sewing,
        BRepBuilderAPI_Transform,
    )
    from OCC.Core.BRepCheck import BRepCheck_Analyzer
    from OCC.Core.BRepExtrema import BRepExtrema_DistShapeShape
    from OCC.Core.BRepFilletAPI import BRepFilletAPI_MakeChamfer, BRepFilletAPI_MakeFillet
    from OCC.Core.BRepGProp import brepgprop_VolumeProperties as _volume_props
    from OCC.Core.BRepLib import breplib_BuildCurves3d as _build_curves_3d
    from OCC.Core.BRepMesh import BRepMesh_IncrementalMesh
    from OCC.Core.BRepPrimAPI import (
        BRepPrimAPI_MakeBox,
        BRepPrimAPI_MakeCone,
        BRepPrimAPI_MakeCylinder,
        BRepPrimAPI_MakePrism,
        BRepPrimAPI_MakeSphere,
        BRepPrimAPI_MakeTorus,
    )
    from OCC.Core.GC import GC_MakeArcOfCircle
    from OCC.Core.Geom import (
        Geom_Circle,
        Geom_ConicalSurface,
        Geom_CylindricalSurface,
        Geom_Plane,
        Geom_SphericalSurface,
        Geom_ToroidalSurface,
    )
    from OCC.Core.Geom2d import Geom2d_Line, Geom2d_TrimmedCurve
    from OCC.Core.GeomPlate import (
        GeomPlate_BuildPlateSurface,
        GeomPlate_MakeApprox,
        GeomPlate_PointConstraint,
    )
    from OCC.Core.GProp import GProp_GProps
    from OCC.Core.IFSelect import IFSelect_RetDone
    from OCC.Core.Interface import Interface_Static_SetCVal as _set_cval
    from OCC.Core.ShapeFix import ShapeFix_Face, ShapeFix_Shape, ShapeFix_Solid, ShapeFix_Wire
    from OCC.Core.STEPControl import STEPControl_AsIs, STEPControl_Writer
    from OCC.Core.StlAPI import StlAPI_Writer
    from OCC.Core.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SHELL, TopAbs_SOLID
    from OCC.Core.TopExp import TopExp_Explorer
    from OCC.Core.TopoDS import (
        TopoDS_Shape,
        topods_Edge as _as_edge,
        topods_Shell as _as_shell,
        topods_Solid as _as_solid,
    )
    from OCC.Core.gp import gp_Ax1, gp_Ax2, gp_Ax3, gp_Circ, gp_Dir, gp_Dir2d, gp_Pln, gp_Pnt, gp_Pnt2d, gp_Trsf, gp_Vec

    BACKEND = "pythonocc-core"

    def build_curves_3d(shape: TopoDS_Shape) -> bool:
        return bool(_build_curves_3d(shape))

    def volume_properties(shape: TopoDS_Shape, props: GProp_GProps) -> None:
        _volume_props(shape, props)

    def as_edge(shape: TopoDS_Shape):
        return _as_edge(shape)

    def as_shell(shape: TopoDS_Shape):
        return _as_shell(shape)

    def as_solid(shape: TopoDS_Shape):
        return _as_solid(shape)

    def set_step_unit_mm() -> None:
        _set_cval("write.step.unit", "MM")

except ImportError:
    from OCP.BRep import BRep_Tool
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
    from OCP.BRepBuilderAPI import (
        BRepBuilderAPI_MakeEdge,
        BRepBuilderAPI_MakeFace,
        BRepBuilderAPI_MakeSolid,
        BRepBuilderAPI_MakeVertex,
        BRepBuilderAPI_MakeWire,
        BRepBuilderAPI_Sewing,
        BRepBuilderAPI_Transform,
    )
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    from OCP.BRepFilletAPI import BRepFilletAPI_MakeChamfer, BRepFilletAPI_MakeFillet
    from OCP.BRepGProp import BRepGProp
    from OCP.BRepLib import BRepLib
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.BRepPrimAPI import (
        BRepPrimAPI_MakeBox,
        BRepPrimAPI_MakeCone,
        BRepPrimAPI_MakeCylinder,
        BRepPrimAPI_MakePrism,
        BRepPrimAPI_MakeSphere,
        BRepPrimAPI_MakeTorus,
    )
    from OCP.GC import GC_MakeArcOfCircle
    from OCP.Geom import (
        Geom_Circle,
        Geom_ConicalSurface,
        Geom_CylindricalSurface,
        Geom_Plane,
        Geom_SphericalSurface,
        Geom_ToroidalSurface,
    )
    from OCP.Geom2d import Geom2d_Line, Geom2d_TrimmedCurve
    from OCP.GeomPlate import (
        GeomPlate_BuildPlateSurface,
        GeomPlate_MakeApprox,
        GeomPlate_PointConstraint,
    )
    from OCP.GProp import GProp_GProps
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.Interface import Interface_Static
    from OCP.ShapeFix import ShapeFix_Face, ShapeFix_Shape, ShapeFix_Solid, ShapeFix_Wire
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
    from OCP.StlAPI import StlAPI_Writer
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SHELL, TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS, TopoDS_Shape
    from OCP.gp import gp_Ax1, gp_Ax2, gp_Ax3, gp_Circ, gp_Dir, gp_Dir2d, gp_Pln, gp_Pnt, gp_Pnt2d, gp_Trsf, gp_Vec

    BACKEND = "cadquery-ocp"

    def build_curves_3d(shape: TopoDS_Shape) -> bool:
        return bool(BRepLib.BuildCurves3d_s(shape))

    def volume_properties(shape: TopoDS_Shape, props: GProp_GProps) -> None:
        BRepGProp.VolumeProperties_s(shape, props)

    def as_edge(shape: TopoDS_Shape):
        return TopoDS.Edge_s(shape) if hasattr(TopoDS, "Edge_s") else TopoDS.Edge(shape)

    def as_shell(shape: TopoDS_Shape):
        return TopoDS.Shell_s(shape) if hasattr(TopoDS, "Shell_s") else TopoDS.Shell(shape)

    def as_solid(shape: TopoDS_Shape):
        return TopoDS.Solid_s(shape) if hasattr(TopoDS, "Solid_s") else TopoDS.Solid(shape)

    def set_step_unit_mm() -> None:
        Interface_Static.SetCVal_s("write.step.unit", "MM")


__all__ = [
    "BACKEND",
    "BRep_Tool",
    "BRepAlgoAPI_Cut",
    "BRepAlgoAPI_Fuse",
    "BRepBuilderAPI_MakeEdge",
    "BRepBuilderAPI_MakeFace",
    "BRepBuilderAPI_MakeSolid",
    "BRepBuilderAPI_MakeVertex",
    "BRepBuilderAPI_MakeWire",
    "BRepBuilderAPI_Sewing",
    "BRepBuilderAPI_Transform",
    "BRepCheck_Analyzer",
    "BRepExtrema_DistShapeShape",
    "BRepFilletAPI_MakeChamfer",
    "BRepFilletAPI_MakeFillet",
    "BRepMesh_IncrementalMesh",
    "BRepPrimAPI_MakeBox",
    "BRepPrimAPI_MakeCone",
    "BRepPrimAPI_MakeCylinder",
    "BRepPrimAPI_MakePrism",
    "BRepPrimAPI_MakeSphere",
    "BRepPrimAPI_MakeTorus",
    "GC_MakeArcOfCircle",
    "Geom_Circle",
    "Geom_ConicalSurface",
    "Geom_CylindricalSurface",
    "Geom_Plane",
    "Geom_SphericalSurface",
    "Geom_ToroidalSurface",
    "Geom2d_Line",
    "Geom2d_TrimmedCurve",
    "GeomPlate_BuildPlateSurface",
    "GeomPlate_MakeApprox",
    "GeomPlate_PointConstraint",
    "GProp_GProps",
    "IFSelect_RetDone",
    "ShapeFix_Face",
    "ShapeFix_Shape",
    "ShapeFix_Solid",
    "ShapeFix_Wire",
    "STEPControl_AsIs",
    "STEPControl_Writer",
    "StlAPI_Writer",
    "TopAbs_EDGE",
    "TopAbs_FACE",
    "TopAbs_SHELL",
    "TopAbs_SOLID",
    "TopExp_Explorer",
    "TopoDS_Shape",
    "gp_Ax1",
    "gp_Ax2",
    "gp_Ax3",
    "gp_Circ",
    "gp_Dir",
    "gp_Dir2d",
    "gp_Pln",
    "gp_Pnt",
    "gp_Pnt2d",
    "gp_Trsf",
    "gp_Vec",
    "as_edge",
    "as_shell",
    "as_solid",
    "build_curves_3d",
    "set_step_unit_mm",
    "volume_properties",
    "surface_properties",
    "as_face",
    "is_null_handle",
    "orthonormal_axes",
    "to_dir",
    "to_pnt",
    "bbox_bounds",
]


# ---------------------------------------------------------------------------
# Shared OCCT geometry & handle helpers (centralized to avoid duplication)
# ---------------------------------------------------------------------------

def to_pnt(p) -> gp_Pnt:
    """Convert a 3D array-like to an OCCT gp_Pnt."""
    return gp_Pnt(float(p[0]), float(p[1]), float(p[2]))


def to_dir(v) -> gp_Dir:
    """Convert a 3D vector to a normalized OCCT gp_Dir."""
    import numpy as _np
    arr = _np.asarray(v, dtype=_np.float64)
    n = float(_np.linalg.norm(arr))
    if n < 1e-12:
        return gp_Dir(0.0, 0.0, 1.0)
    arr = arr / n
    return gp_Dir(float(arr[0]), float(arr[1]), float(arr[2]))


def orthonormal_axes(axis):
    """Return two orthonormal unit vectors (u, v) perpendicular to `axis`."""
    import numpy as _np
    a = _np.asarray(axis, dtype=_np.float64)
    a = a / (float(_np.linalg.norm(a)) + 1e-12)
    ref = _np.array([1.0, 0.0, 0.0]) if abs(a[0]) < 0.9 else _np.array([0.0, 1.0, 0.0])
    u = _np.cross(a, ref)
    u = u / (float(_np.linalg.norm(u)) + 1e-12)
    v = _np.cross(a, u)
    v = v / (float(_np.linalg.norm(v)) + 1e-12)
    return u, v


def is_null_handle(obj) -> bool:
    """Safely check whether an OCCT handle or TopoDS_Shape is None or IsNull()."""
    if obj is None:
        return True
    fn = getattr(obj, "IsNull", None)
    if callable(fn):
        try:
            return bool(fn())
        except Exception:
            return False
    return False


def as_face(shape: TopoDS_Shape):
    """Downcast a TopoDS_Shape to TopoDS_Face across both OCP and pythonocc-core."""
    if BACKEND == "pythonocc-core":
        from OCC.Core.TopoDS import topods
        return topods.Face(shape)
    from OCP.TopoDS import TopoDS
    return TopoDS.Face_s(shape) if hasattr(TopoDS, "Face_s") else TopoDS.Face(shape)


def surface_properties(shape: TopoDS_Shape, props: GProp_GProps) -> None:
    """Compute surface area properties across both OCP and pythonocc-core."""
    if BACKEND == "pythonocc-core":
        from OCC.Core.BRepGProp import brepgprop_SurfaceProperties
        brepgprop_SurfaceProperties(shape, props)
    else:
        from OCP.BRepGProp import BRepGProp
        BRepGProp.SurfaceProperties_s(shape, props)


def bbox_bounds(box) -> tuple[float, float, float, float, float, float]:
    """Return (xmin, ymin, zmin, xmax, ymax, zmax) safely across OCCT 7.x, OCP 8.x, and pythonocc-core."""
    if hasattr(box, "CornerMin") and hasattr(box, "CornerMax"):
        pmin = box.CornerMin()
        pmax = box.CornerMax()
        return (
            float(pmin.X()), float(pmin.Y()), float(pmin.Z()),
            float(pmax.X()), float(pmax.Y()), float(pmax.Z()),
        )
    xmin, ymin, zmin, xmax, ymax, zmax = box.Get()
    return float(xmin), float(ymin), float(zmin), float(xmax), float(ymax), float(zmax)


def get_ascii_temp_dir(fallback_file: str | None = None) -> str:
    """Return a writable pure-ASCII temp directory so OCCT narrow-char C++ fopen never mangles Unicode paths."""
    import os as _os
    import tempfile as _tempfile
    from pathlib import Path as _Path

    tmp_dir = _tempfile.gettempdir()
    if str(tmp_dir).isascii():
        return tmp_dir
    cands = []
    if fallback_file:
        cands.append(str(_Path(fallback_file).resolve().parent))
    sys_root = _os.environ.get("SystemRoot", "")
    if sys_root:
        cands.append(sys_root + "\\Temp")
    for cand in cands:
        if cand and _Path(cand).exists() and str(cand).isascii():
            return cand
    return tmp_dir


def ascii_temp_read_path(path, prefix: str = "mesh2step_read_"):
    """Context manager yielding a pure-ASCII Path copy when reading non-ASCII/Unicode paths via OCCT."""
    import contextlib as _cl
    import os as _os
    import shutil as _shutil
    import tempfile as _tempfile
    from pathlib import Path as _Path

    @_cl.contextmanager
    def _cm():
        src = _Path(path)
        if str(src).isascii():
            yield src
            return
        tmp_dir = get_ascii_temp_dir(__file__)
        fd, tmp_name = _tempfile.mkstemp(prefix=prefix, suffix=src.suffix or ".tmp", dir=tmp_dir)
        _os.close(fd)
        tmp_p = _Path(tmp_name)
        try:
            _shutil.copy2(str(src), str(tmp_p))
            yield tmp_p
        finally:
            if tmp_p.exists():
                try:
                    tmp_p.unlink()
                except OSError:
                    pass

    return _cm()


def ascii_temp_write_path(dest, prefix: str = "mesh2step_write_"):
    """Context manager yielding a pure-ASCII temp Path to write via OCCT, then moving atomically to `dest`."""
    import contextlib as _cl
    import os as _os
    import shutil as _shutil
    import tempfile as _tempfile
    from pathlib import Path as _Path

    @_cl.contextmanager
    def _cm():
        dst = _Path(dest)
        dst.parent.mkdir(parents=True, exist_ok=True)
        if str(dst).isascii():
            yield dst
            return
        tmp_dir = get_ascii_temp_dir(__file__)
        fd, tmp_name = _tempfile.mkstemp(prefix=prefix, suffix=dst.suffix or ".tmp", dir=tmp_dir)
        _os.close(fd)
        tmp_p = _Path(tmp_name)
        try:
            yield tmp_p
            if tmp_p.exists():
                _shutil.move(str(tmp_p), str(dst))
        finally:
            if tmp_p.exists():
                try:
                    tmp_p.unlink()
                except OSError:
                    pass

    return _cm()
