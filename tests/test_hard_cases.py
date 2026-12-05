"""Hard-case stress tests targeting real-world CAD reverse-engineering failure modes."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import trimesh

from mesh2step.core.occ_compat import (
    BRepAlgoAPI_Cut,
    BRepAlgoAPI_Fuse,
    BRepBuilderAPI_MakeVertex,
    BRepBuilderAPI_Transform,
    BRepExtrema_DistShapeShape,
    BRepFilletAPI_MakeChamfer,
    BRepMesh_IncrementalMesh,
    BRepPrimAPI_MakeBox,
    BRepPrimAPI_MakeCylinder,
    BRepPrimAPI_MakeSphere,
    BRepPrimAPI_MakeTorus,
    GProp_GProps,
    StlAPI_Writer,
    TopAbs_EDGE,
    TopAbs_FACE,
    TopExp_Explorer,
    as_edge,
    gp_Ax1,
    gp_Ax2,
    gp_Dir,
    gp_Pnt,
    gp_Trsf,
    volume_properties,
)
from mesh2step.pipeline import convert_mesh_to_step
from mesh2step.core.types import PipelineConfig


def _export_stl(shape, path: Path, lin: float = 0.05, ang: float = 0.15) -> float:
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


def test_hard_full_torus_oring(tmp_path: Path):
    """Full Torus (O-ring R=20, r=6): verifies Torus fitting + Geom_ToroidalSurface solid."""
    torus = BRepPrimAPI_MakeTorus(20.0, 6.0).Shape()
    stl = tmp_path / "torus_oring.stl"
    gt_vol = _export_stl(torus, stl, lin=0.04, ang=0.14)

    out_step = tmp_path / "torus_oring_recon.step"
    rep = convert_mesh_to_step(stl, out_step)
    assert rep.brep_valid and rep.is_solid, f"Torus failed: {rep.warnings}"
    assert "torus" in rep.primitive_counts, f"Expected torus, got {rep.primitive_counts}"
    assert rep.fit_rms_mm < 0.05
    assert abs(rep.volume_mm3 - gt_vol) / gt_vol < 0.01


def test_hard_multi_hole_bolt_flange(tmp_path: Path):
    """Bolt flange with 1 central bore + 4 circular bolt holes (5 inner loops on a single plane!)."""
    disc = BRepPrimAPI_MakeCylinder(40.0, 10.0).Shape()
    center_hole = BRepPrimAPI_MakeCylinder(
        gp_Ax2(gp_Pnt(0.0, 0.0, -1.0), gp_Dir(0.0, 0.0, 1.0)), 14.0, 12.0
    ).Shape()
    shape = BRepAlgoAPI_Cut(disc, center_hole).Shape()
    for i in range(4):
        ang = i * math.pi / 2.0
        cx, cy = 27.0 * math.cos(ang), 27.0 * math.sin(ang)
        bolt = BRepPrimAPI_MakeCylinder(
            gp_Ax2(gp_Pnt(cx, cy, -1.0), gp_Dir(0.0, 0.0, 1.0)), 4.0, 12.0
        ).Shape()
        shape = BRepAlgoAPI_Cut(shape, bolt).Shape()

    stl = tmp_path / "bolt_flange.stl"
    gt_vol = _export_stl(shape, stl)
    out_step = tmp_path / "bolt_flange_recon.step"
    rep = convert_mesh_to_step(stl, out_step)
    assert rep.brep_valid and rep.is_solid, f"Bolt flange failed: {rep.warnings}"
    assert rep.primitive_counts.get("cylinder", 0) == 6  # 1 outer + 1 center + 4 bolts
    assert rep.fit_rms_mm < 0.05
    assert abs(rep.volume_mm3 - gt_vol) / gt_vol < 0.01


def test_hard_counterbored_block(tmp_path: Path):
    """Block with stepped concentric counterbore (two coaxial internal cylinders + recessed ledge)."""
    blk = BRepPrimAPI_MakeBox(40.0, 40.0, 20.0).Shape()
    through = BRepPrimAPI_MakeCylinder(
        gp_Ax2(gp_Pnt(20.0, 20.0, -1.0), gp_Dir(0.0, 0.0, 1.0)), 6.0, 22.0
    ).Shape()
    cbore = BRepPrimAPI_MakeCylinder(
        gp_Ax2(gp_Pnt(20.0, 20.0, 12.0), gp_Dir(0.0, 0.0, 1.0)), 11.0, 10.0
    ).Shape()
    shape = BRepAlgoAPI_Cut(BRepAlgoAPI_Cut(blk, through).Shape(), cbore).Shape()

    stl = tmp_path / "counterbore.stl"
    gt_vol = _export_stl(shape, stl)
    out_step = tmp_path / "counterbore_recon.step"
    rep = convert_mesh_to_step(stl, out_step)
    assert rep.brep_valid and rep.is_solid, f"Counterbore failed: {rep.warnings}"
    assert rep.fit_rms_mm < 0.05
    assert abs(rep.volume_mm3 - gt_vol) / gt_vol < 0.01


def test_hard_chamfered_block_45deg(tmp_path: Path):
    """Box with 45-deg chamfer: verifies non-orthogonal 45-deg plane is preserved (not snapped to 90 deg)."""
    box = BRepPrimAPI_MakeBox(40.0, 30.0, 20.0).Shape()
    ch = BRepFilletAPI_MakeChamfer(box)
    exp = TopExp_Explorer(box, TopAbs_EDGE)
    target_edge = None
    while exp.More():
        e = as_edge(exp.Current())
        vtx = BRepBuilderAPI_MakeVertex(gp_Pnt(20.0, 0.0, 20.0)).Vertex()
        ext = BRepExtrema_DistShapeShape(vtx, e)
        ext.Perform()
        if ext.IsDone() and ext.Value() < 0.1:
            target_edge = e
            break
        exp.Next()
    assert target_edge is not None
    # OCP MakeChamfer.Add(dis, edge)
    ch.Add(4.0, target_edge)
    ch.Build()
    shape = ch.Shape()

    stl = tmp_path / "chamfer_block.stl"
    gt_vol = _export_stl(shape, stl)
    out_step = tmp_path / "chamfer_block_recon.step"
    rep = convert_mesh_to_step(stl, out_step)
    assert rep.brep_valid and rep.is_solid, f"Chamfer block failed: {rep.warnings}"
    assert rep.num_regions == 7  # 6 box faces + 1 chamfer plane
    assert abs(rep.volume_mm3 - gt_vol) / gt_vol < 0.01


def test_hard_arbitrarily_rotated_part_traditional_and_ai(tmp_path: Path):
    """Arbitrarily rotated hollow bushing (37 deg X, 53 deg Y): verifies rotation invariance in both traditional and AI modes."""
    outer = BRepPrimAPI_MakeCylinder(18.0, 28.0).Shape()
    inner = BRepPrimAPI_MakeCylinder(
        gp_Ax2(gp_Pnt(0.0, 0.0, -1.0), gp_Dir(0.0, 0.0, 1.0)), 9.0, 30.0
    ).Shape()
    bushing = BRepAlgoAPI_Cut(outer, inner).Shape()

    tr1 = gp_Trsf()
    tr1.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(1, 0, 0)), math.radians(37.0))
    tr2 = gp_Trsf()
    tr2.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 1, 0)), math.radians(53.0))
    tr = tr2.Multiplied(tr1)
    rotated = BRepBuilderAPI_Transform(bushing, tr, True).Shape()

    stl = tmp_path / "rotated_bushing.stl"
    gt_vol = _export_stl(rotated, stl)

    for backend in ("traditional", "ai"):
        out_step = tmp_path / f"rotated_bushing_{backend}.step"
        rep = convert_mesh_to_step(stl, out_step, PipelineConfig(segmentation_backend=backend))
        assert rep.brep_valid and rep.is_solid, f"Rotated bushing ({backend}) failed: {rep.warnings}"
        assert rep.fit_rms_mm < 0.05
        assert abs(rep.volume_mm3 - gt_vol) / gt_vol < 0.01


def test_hard_mesh_with_missing_triangle_hole_repair(tmp_path: Path):
    """Box mesh with 1 deleted triangle (open non-watertight hole): verifies automatic hole repair + valid Solid."""
    box = BRepPrimAPI_MakeBox(30.0, 25.0, 18.0).Shape()
    stl_clean = tmp_path / "clean_box.stl"
    gt_vol = _export_stl(box, stl_clean)

    m = trimesh.load(str(stl_clean), force="mesh")
    m.merge_vertices()
    # Delete 1 face to create a real open triangular hole
    m.update_faces(np.arange(len(m.faces)) != 0)
    assert not m.is_watertight
    stl_holed = tmp_path / "holed_box.stl"
    m.export(str(stl_holed))

    out_step = tmp_path / "repaired_box.step"
    rep = convert_mesh_to_step(stl_holed, out_step, PipelineConfig(fill_holes=True))
    assert rep.brep_valid and rep.is_solid, f"Holed mesh repair failed: {rep.warnings}"
    assert abs(rep.volume_mm3 - gt_vol) / gt_vol < 0.01
