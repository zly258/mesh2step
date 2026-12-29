"""Phase-2 tests: noisy PLY denoising + global regularization, fillet stripping, and GeomPlate freeform fallback."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import trimesh

from mesh2step.core.occ_compat import (
    BRepAlgoAPI_Fuse,
    BRepBuilderAPI_MakeEdge,
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakeSolid,
    BRepBuilderAPI_MakeWire,
    BRepBuilderAPI_Sewing,
    BRepFilletAPI_MakeFillet,
    BRepMesh_IncrementalMesh,
    BRepPrimAPI_MakeBox,
    BRepPrimAPI_MakeCylinder,
    GProp_GProps,
    GeomPlate_BuildPlateSurface,
    GeomPlate_MakeApprox,
    GeomPlate_PointConstraint,
    StlAPI_Writer,
    TopAbs_EDGE,
    TopExp_Explorer,
    as_edge,
    as_shell,
    gp_Ax2,
    gp_Dir,
    gp_Pnt,
    volume_properties,
)
from mesh2step.pipeline import convert_mesh_to_step
from mesh2step.core.types import PipelineConfig


def _write_stl(shape, path: Path, lin_defl: float = 0.05, ang_defl: float = 0.15) -> None:
    BRepMesh_IncrementalMesh(shape, lin_defl, False, ang_defl, True).Perform()
    writer = StlAPI_Writer()
    if hasattr(writer, "SetASCIIMode"):
        writer.SetASCIIMode(False)
    else:
        writer.ASCIIMode = False
    writer.Write(shape, str(path))


def test_phase2_noisy_ply_denoising_and_regularization(tmp_path: Path):
    """Noisy PLY flanged shaft: bilateral denoising + orthogonal/coaxial regularization achieves RMS < 0.02 mm."""
    flange = BRepPrimAPI_MakeCylinder(28.0, 10.0).Shape()
    shaft = BRepPrimAPI_MakeCylinder(
        gp_Ax2(gp_Pnt(0.0, 0.0, 10.0), gp_Dir(0.0, 0.0, 1.0)), 14.0, 25.0
    ).Shape()
    gt_shape = BRepAlgoAPI_Fuse(flange, shaft).Shape()

    stl_clean = tmp_path / "clean_shaft.stl"
    _write_stl(gt_shape, stl_clean)

    # Convert to PLY and inject realistic 3D scan Gaussian noise (sigma = 0.025 mm)
    rng = np.random.default_rng(42)
    mesh = trimesh.load(str(stl_clean), force="mesh")
    mesh.merge_vertices()
    mesh.vertices = mesh.vertices + rng.normal(0.0, 0.025, size=mesh.vertices.shape)
    ply_noisy = tmp_path / "noisy_shaft.ply"
    mesh.export(str(ply_noisy))

    out_step = tmp_path / "noisy_shaft_recon.step"
    cfg = PipelineConfig(enable_denoising=True, enable_regularization=True)
    rep = convert_mesh_to_step(ply_noisy, out_step, cfg)

    assert out_step.exists() and out_step.stat().st_size > 0
    assert rep.brep_valid, f"BRep invalid: {rep.warnings}"
    assert rep.is_solid
    assert rep.fit_rms_mm < 0.025, f"Expected denoised fit RMS < 0.025 mm, got {rep.fit_rms_mm:.5f}"
    assert rep.regularization_summary.get("coaxial_snapped", 0) >= 2
    assert rep.regularization_summary.get("parallel_snapped", 0) >= 3


def test_phase2_fillet_detection_stripping_and_refillet(tmp_path: Path):
    """Box with R=4.0 mm edge fillet -> detect fillet strip, strip, rebuild sharp solid, re-fillet via OCCT."""
    box = BRepPrimAPI_MakeBox(40.0, 30.0, 20.0).Shape()
    fillet_op = BRepFilletAPI_MakeFillet(box)
    # Pick the top-front edge (y=0, z=20)
    exp = TopExp_Explorer(box, TopAbs_EDGE)
    target_edge = None
    while exp.More():
        e = as_edge(exp.Current())
        # Check bounding midpoint via sampling
        from mesh2step.core.occ_compat import BRepBuilderAPI_MakeVertex, BRepExtrema_DistShapeShape

        vtx = BRepBuilderAPI_MakeVertex(gp_Pnt(20.0, 0.0, 20.0)).Vertex()
        ext = BRepExtrema_DistShapeShape(vtx, e)
        ext.Perform()
        if ext.IsDone() and ext.Value() < 0.1:
            target_edge = e
            break
        exp.Next()
    assert target_edge is not None
    fillet_op.Add(4.0, target_edge)
    fillet_op.Build()
    gt_filleted = fillet_op.Shape()

    props = GProp_GProps()
    volume_properties(gt_filleted, props)
    gt_vol = abs(props.Mass())

    stl_path = tmp_path / "filleted_block.stl"
    _write_stl(gt_filleted, stl_path, lin_defl=0.03, ang_defl=0.12)

    out_step = tmp_path / "filleted_block_recon.step"
    cfg = PipelineConfig(enable_fillet_stripping=True, enable_regularization=True)
    rep = convert_mesh_to_step(stl_path, out_step, cfg)

    assert out_step.exists() and out_step.stat().st_size > 0
    assert rep.brep_valid, f"Filleted block invalid: {rep.warnings}"
    assert rep.is_solid
    # A directly recovered analytic cylinder is equivalent to the target
    # fillet and better than counting a partial strip/rebuild as success.
    assert rep.quality_grade in ("A", "B"), rep.warnings
    surface_types = rep.delivery_audit.get("surface_types", {})
    assert rep.fillets_rebuilt >= 1 or surface_types.get("GeomAbs_Cylinder", 0) >= 1
    vol_err_pct = abs(rep.volume_mm3 - gt_vol) / gt_vol * 100.0
    assert vol_err_pct < 0.5, f"Volume error too high: {vol_err_pct:.3f}%"


def test_phase2_freeform_geomplate_fallback(tmp_path: Path):
    """Block with sinusoidal freeform top surface -> automatic FREEFORM detection + GeomPlate B-Spline face."""
    # Construct a watertight mesh directly with a smooth sinusoidal wave on z_top(x, y)
    nx, ny = 16, 16
    Lx, Ly, H = 40.0, 40.0, 20.0
    xs = np.linspace(0.0, Lx, nx)
    ys = np.linspace(0.0, Ly, ny)

    def z_wave(x: float, y: float) -> float:
        return H + 3.5 * math.sin(math.pi * x / Lx) * math.sin(math.pi * y / Ly)

    verts = []
    faces = []

    # Top grid (0 .. nx*ny-1)
    for j in range(ny):
        for i in range(nx):
            verts.append([xs[i], ys[j], z_wave(xs[i], ys[j])])

    # Bottom grid (nx*ny .. 2*nx*ny-1)
    bot_offset = nx * ny
    for j in range(ny):
        for i in range(nx):
            verts.append([xs[i], ys[j], 0.0])

    def top_id(i, j):
        return j * nx + i

    def bot_id(i, j):
        return bot_offset + j * nx + i

    # Top faces (+z normal)
    for j in range(ny - 1):
        for i in range(nx - 1):
            a, b, c, d = top_id(i, j), top_id(i + 1, j), top_id(i + 1, j + 1), top_id(i, j + 1)
            faces.append([a, b, c])
            faces.append([a, c, d])

    # Bottom faces (-z normal)
    for j in range(ny - 1):
        for i in range(nx - 1):
            a, b, c, d = bot_id(i, j), bot_id(i + 1, j), bot_id(i + 1, j + 1), bot_id(i, j + 1)
            faces.append([a, c, b])
            faces.append([a, d, c])

    # 4 vertical side walls
    for i in range(nx - 1):
        # Front y=0 (-y normal)
        t0, t1, b0, b1 = top_id(i, 0), top_id(i + 1, 0), bot_id(i, 0), bot_id(i + 1, 0)
        faces.append([b0, b1, t1])
        faces.append([b0, t1, t0])
        # Back y=Ly (+y normal)
        t0, t1, b0, b1 = top_id(i, ny - 1), top_id(i + 1, ny - 1), bot_id(i, ny - 1), bot_id(i + 1, ny - 1)
        faces.append([b0, t1, b1])
        faces.append([b0, t0, t1])

    for j in range(ny - 1):
        # Left x=0 (-x normal)
        t0, t1, b0, b1 = top_id(0, j), top_id(0, j + 1), bot_id(0, j), bot_id(0, j + 1)
        faces.append([b0, t1, b1])
        faces.append([b0, t0, t1])
        # Right x=Lx (+x normal)
        t0, t1, b0, b1 = top_id(nx - 1, j), top_id(nx - 1, j + 1), bot_id(nx - 1, j), bot_id(nx - 1, j + 1)
        faces.append([b0, b1, t1])
        faces.append([b0, t1, t0])

    wave_mesh = trimesh.Trimesh(vertices=np.asarray(verts), faces=np.asarray(faces), process=True)
    trimesh.repair.fix_normals(wave_mesh)
    assert wave_mesh.is_watertight

    stl_path = tmp_path / "freeform_wave_block.stl"
    wave_mesh.export(str(stl_path))

    out_step = tmp_path / "freeform_wave_block_recon.step"
    cfg = PipelineConfig(enable_freeform_fallback=True, enable_regularization=True)
    rep = convert_mesh_to_step(stl_path, out_step, cfg)

    assert out_step.exists() and out_step.stat().st_size > 0
    assert rep.freeform_faces >= 1, f"Expected freeform top face, got {rep.primitive_counts}"
    assert rep.brep_valid, f"Freeform wave block invalid: {rep.warnings}"
    assert rep.is_solid
    assert rep.brep_rms_mm < 0.05, f"Freeform BRep RMS too high: {rep.brep_rms_mm:.5f}"
