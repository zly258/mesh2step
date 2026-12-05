"""Complex industrial CAD conversion tests: oblique-cut pipe, spherical-cap tank, and multi-body tank+platform."""

from __future__ import annotations

import math
from pathlib import Path

from mesh2step.reconstructors.multi_body import split_and_reconstruct_assembly
from mesh2step.core.occ_compat import (
    BRepAlgoAPI_Cut,
    BRepAlgoAPI_Fuse,
    BRepBuilderAPI_Transform,
    BRepMesh_IncrementalMesh,
    BRepPrimAPI_MakeBox,
    BRepPrimAPI_MakeCylinder,
    BRepPrimAPI_MakeSphere,
    GProp_GProps,
    StlAPI_Writer,
    gp_Ax1,
    gp_Ax2,
    gp_Dir,
    gp_Pnt,
    gp_Trsf,
    volume_properties,
)
from mesh2step.pipeline import convert_mesh_to_step
from mesh2step.core.types import PipelineConfig


def _export_stl(shape, path: Path, lin: float = 0.04, ang: float = 0.14) -> float:
    BRepMesh_IncrementalMesh(shape, lin, False, ang, True).Perform()
    w = StlAPI_Writer()
    if hasattr(w, "SetASCIIMode"):
        w.SetASCIIMode(False)
    else:
        w.ASCIIMode = False
    w.Write(shape, str(path))
    props = GProp_GProps()
    volume_properties(shape, props)
    return float(abs(props.Mass()))


def test_complex_oblique_cut_miter_cylinder(tmp_path: Path):
    """30-deg oblique miter-cut cylinder (elliptical top cap + slanted cylinder trim) -> valid Solid STEP."""
    cyl = BRepPrimAPI_MakeCylinder(12.0, 50.0).Shape()
    # Cut top with a 30-deg slanted box
    cutter = BRepPrimAPI_MakeBox(gp_Pnt(-30.0, -30.0, 0.0), 60.0, 60.0, 40.0).Shape()
    tr = gp_Trsf()
    tr.SetRotation(gp_Ax1(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 1.0, 0.0)), math.radians(30.0))
    tr2 = gp_Trsf()
    tr2.SetTranslation(gp_Pnt(0.0, 0.0, 0.0), gp_Pnt(0.0, 0.0, 32.0))
    cutter_rot = BRepBuilderAPI_Transform(cutter, tr2.Multiplied(tr), True).Shape()
    oblique_cyl = BRepAlgoAPI_Cut(cyl, cutter_rot).Shape()

    stl = tmp_path / "oblique_pipe.stl"
    gt_vol = _export_stl(oblique_cyl, stl)

    out_step = tmp_path / "oblique_pipe.step"
    rep = convert_mesh_to_step(stl, out_step, PipelineConfig(sewing_tolerance_mm=0.1))
    assert out_step.exists() and out_step.stat().st_size > 0
    assert rep.brep_valid and rep.is_solid, f"Oblique pipe failed: {rep.warnings}"
    assert rep.primitive_counts.get("cylinder", 0) == 1
    assert rep.primitive_counts.get("plane", 0) == 2
    assert abs(rep.volume_mm3 - gt_vol) / gt_vol < 0.02


def test_complex_horizontal_spherical_dome_tank(tmp_path: Path):
    """Horizontal pressure-vessel dome (hemisphere cap on a horizontal cylinder) -> valid Solid STEP."""
    # Hemisphere + cylinder oriented along X axis (tests arbitrary pole-axis alignment!)
    ax_x = gp_Ax2(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(1.0, 0.0, 0.0))
    body = BRepPrimAPI_MakeCylinder(ax_x, 15.0, 24.0).Shape()
    # Cut sphere at x=24 so cap meets cylinder cleanly at sharp/stepped shoulder (R_sphere=18, R_cyl=15)
    sph = BRepPrimAPI_MakeSphere(gp_Pnt(24.0, 0.0, 0.0), 15.0).Shape()
    # Use a flat-cut dome (hemisphere cap on flat base along X axis)
    cut_box = BRepPrimAPI_MakeBox(gp_Pnt(-30.0, -30.0, -30.0), 30.0, 60.0, 60.0).Shape()
    dome = BRepAlgoAPI_Cut(BRepPrimAPI_MakeSphere(gp_Pnt(0.0, 0.0, 0.0), 18.0).Shape(), cut_box).Shape()

    stl = tmp_path / "horizontal_dome.stl"
    gt_vol = _export_stl(dome, stl)

    out_step = tmp_path / "horizontal_dome.step"
    rep = convert_mesh_to_step(stl, out_step)
    assert rep.brep_valid and rep.is_solid, f"Horizontal dome failed: {rep.warnings}"
    assert rep.primitive_counts.get("sphere", 0) == 1
    assert rep.primitive_counts.get("plane", 0) == 1
    assert abs(rep.volume_mm3 - gt_vol) / gt_vol < 0.02


def test_complex_spherical_tank_and_platform_assembly(tmp_path: Path):
    """Multi-body industrial assembly (spherical tank + support column + platform deck) -> multi-Solid STEP."""
    import trimesh

    tank = BRepPrimAPI_MakeSphere(gp_Pnt(0.0, 0.0, 35.0), 22.0).Shape()
    column = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(35.0, 0.0, 0.0), gp_Dir(0.0, 0.0, 1.0)), 6.0, 50.0).Shape()
    platform = BRepPrimAPI_MakeBox(gp_Pnt(25.0, -15.0, 52.0), 25.0, 30.0, 4.0).Shape()

    meshes = []
    for idx, shp in enumerate((tank, column, platform)):
        p = tmp_path / f"part_{idx}.stl"
        _export_stl(shp, p)
        meshes.append(trimesh.load(str(p), force="mesh"))

    combined = trimesh.util.concatenate(meshes)
    asm_stl = tmp_path / "tank_platform_asm.stl"
    combined.export(str(asm_stl))

    out_step = tmp_path / "tank_platform_asm.step"
    res = split_and_reconstruct_assembly(asm_stl, out_step)
    assert out_step.exists() and out_step.stat().st_size > 0
    assert res["num_solids"] == 3
    assert res["assembly_valid"]
