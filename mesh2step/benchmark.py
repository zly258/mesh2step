"""Synthetic ground-truth CAD benchmark generator (10 typical mechanical parts)."""

from __future__ import annotations

import json
import math
from pathlib import Path

from .core.occ_compat import (
    BRepAlgoAPI_Cut,
    BRepAlgoAPI_Fuse,
    BRepBuilderAPI_MakeEdge,
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakeWire,
    BRepMesh_IncrementalMesh,
    BRepPrimAPI_MakeBox,
    BRepPrimAPI_MakeCone,
    BRepPrimAPI_MakeCylinder,
    BRepPrimAPI_MakePrism,
    BRepPrimAPI_MakeSphere,
    GProp_GProps,
    IFSelect_RetDone,
    STEPControl_AsIs,
    STEPControl_Writer,
    StlAPI_Writer,
    TopoDS_Shape,
    gp_Ax2,
    gp_Dir,
    gp_Pnt,
    gp_Vec,
    set_step_unit_mm,
    volume_properties,
)


def _make_hex_prism(radius: float, height: float) -> TopoDS_Shape:
    pts = [
        gp_Pnt(radius * math.cos(i * math.pi / 3.0), radius * math.sin(i * math.pi / 3.0), 0.0)
        for i in range(6)
    ]
    wb = BRepBuilderAPI_MakeWire()
    for i in range(6):
        wb.Add(BRepBuilderAPI_MakeEdge(pts[i], pts[(i + 1) % 6]).Edge())
    face = BRepBuilderAPI_MakeFace(wb.Wire()).Face()
    return BRepPrimAPI_MakePrism(face, gp_Vec(0.0, 0.0, height)).Shape()


def build_benchmark_shapes() -> list[tuple[str, TopoDS_Shape, list[str]]]:
    """Return 10 canonical mechanical CAD parts with expected primitive families."""
    parts: list[tuple[str, TopoDS_Shape, list[str]]] = []

    # 01. Standard Box
    parts.append(("01_box", BRepPrimAPI_MakeBox(40.0, 30.0, 20.0).Shape(), ["plane"]))

    # 02. Stepped Block (L-profile concave planar)
    b1 = BRepPrimAPI_MakeBox(50.0, 30.0, 12.0).Shape()
    b2 = BRepPrimAPI_MakeBox(gp_Pnt(0.0, 0.0, 12.0), 22.0, 30.0, 18.0).Shape()
    parts.append(("02_stepped_block", BRepAlgoAPI_Fuse(b1, b2).Shape(), ["plane"]))

    # 03. Solid Cylinder Pin
    parts.append(("03_cylinder", BRepPrimAPI_MakeCylinder(15.0, 40.0).Shape(), ["plane", "cylinder"]))

    # 04. Hollow Bushing (coaxial cylinders + annular planar faces)
    outer = BRepPrimAPI_MakeCylinder(20.0, 30.0).Shape()
    inner = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0.0, 0.0, -1.0), gp_Dir(0.0, 0.0, 1.0)), 10.0, 32.0).Shape()
    parts.append(("04_hollow_bushing", BRepAlgoAPI_Cut(outer, inner).Shape(), ["plane", "cylinder"]))

    # 05. Flanged Stepped Shaft
    flange = BRepPrimAPI_MakeCylinder(28.0, 10.0).Shape()
    shaft = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0.0, 0.0, 10.0), gp_Dir(0.0, 0.0, 1.0)), 14.0, 25.0).Shape()
    parts.append(("05_flanged_shaft", BRepAlgoAPI_Fuse(flange, shaft).Shape(), ["plane", "cylinder"]))

    # 06. L-Bracket with Through Bore
    base = BRepPrimAPI_MakeBox(50.0, 30.0, 10.0).Shape()
    wall = BRepPrimAPI_MakeBox(gp_Pnt(0.0, 0.0, 10.0), 12.0, 30.0, 25.0).Shape()
    bracket = BRepAlgoAPI_Fuse(base, wall).Shape()
    bore = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(32.0, 15.0, -1.0), gp_Dir(0.0, 0.0, 1.0)), 6.0, 15.0).Shape()
    parts.append(("06_l_bracket_hole", BRepAlgoAPI_Cut(bracket, bore).Shape(), ["plane", "cylinder"]))

    # 07. Truncated Frustum Cone Reducer
    parts.append(("07_frustum_cone", BRepPrimAPI_MakeCone(22.0, 10.0, 30.0).Shape(), ["plane", "cone"]))

    # 08. Precision Steel Sphere
    parts.append(("08_sphere", BRepPrimAPI_MakeSphere(18.0).Shape(), ["sphere"]))

    # 09. Hex Nut Blank (6 planar flats + central through cylinder)
    hex_body = _make_hex_prism(20.0, 14.0)
    hex_hole = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0.0, 0.0, -1.0), gp_Dir(0.0, 0.0, 1.0)), 9.0, 16.0).Shape()
    parts.append(("09_hex_nut", BRepAlgoAPI_Cut(hex_body, hex_hole).Shape(), ["plane", "cylinder"]))

    # 10. Bearing Housing (rectangular base + semi-cylindrical arch + horizontal bore)
    housing_base = BRepPrimAPI_MakeBox(gp_Pnt(-30.0, -12.0, 0.0), 60.0, 24.0, 18.0).Shape()
    arch = BRepPrimAPI_MakeCylinder(
        gp_Ax2(gp_Pnt(0.0, -12.0, 18.0), gp_Dir(0.0, 1.0, 0.0)), 18.0, 24.0
    ).Shape()
    housing = BRepAlgoAPI_Fuse(housing_base, arch).Shape()
    shaft_bore = BRepPrimAPI_MakeCylinder(
        gp_Ax2(gp_Pnt(0.0, -14.0, 18.0), gp_Dir(0.0, 1.0, 0.0)), 9.0, 28.0
    ).Shape()
    parts.append(("10_bearing_housing", BRepAlgoAPI_Cut(housing, shaft_bore).Shape(), ["plane", "cylinder"]))

    return parts


def generate_benchmark_suite(
    out_dir: str | Path,
    linear_deflection: float = 0.05,
    angular_deflection: float = 0.15,
) -> list[dict]:
    """Generate ground-truth STEP + triangulated STL files and manifest JSON."""
    root = Path(out_dir)
    gt_step_dir = root / "gt_step"
    stl_dir = root / "stl"
    gt_step_dir.mkdir(parents=True, exist_ok=True)
    stl_dir.mkdir(parents=True, exist_ok=True)

    set_step_unit_mm()
    manifest: list[dict] = []

    for name, shape, expected_prims in build_benchmark_shapes():
        step_path = gt_step_dir / f"{name}.step"
        stl_path = stl_dir / f"{name}.stl"

        writer = STEPControl_Writer()
        writer.Transfer(shape, STEPControl_AsIs)
        from .core.occ_compat import ascii_temp_write_path
        with ascii_temp_write_path(step_path, prefix="mesh2step_bench_") as _tmp_stp:
            status = writer.Write(str(_tmp_stp))
        if status != IFSelect_RetDone:
            raise RuntimeError(f"Failed writing GT STEP {step_path}")

        mesh_algo = BRepMesh_IncrementalMesh(shape, linear_deflection, False, angular_deflection, True)
        mesh_algo.Perform()

        stl_writer = StlAPI_Writer()
        if hasattr(stl_writer, 'SetASCIIMode'):
            stl_writer.SetASCIIMode(False)
        else:
            stl_writer.ASCIIMode = False
        from .core.occ_compat import ascii_temp_write_path
        with ascii_temp_write_path(stl_path, prefix="mesh2step_stl_") as _tmp_stl:
            stl_writer.Write(shape, str(_tmp_stl))

        props = GProp_GProps()
        volume_properties(shape, props)

        manifest.append(
            {
                "name": name,
                "gt_step": str(step_path),
                "stl": str(stl_path),
                "expected_primitives": expected_prims,
                "gt_volume_mm3": round(float(abs(props.Mass())), 4),
            }
        )

    manifest_path = root / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    return manifest
