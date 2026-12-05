"""Unit and integration tests for Mesh2STEP V2.0 Direction 1:
Complex Intersection & Tangent Topology Reconstruction (`mesh2step.complex_topology`).
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from mesh2step.geometry.complex_topology import (
    build_plane_ellipse_wire,
    build_smooth_3d_intersection_edge,
    build_surface_intersection_wire_points,
    fit_2d_ellipse_check,
    split_tangent_plane_cylinder_regions,
)
from mesh2step.geometry.fitting import fit_region_primitive
from mesh2step.io.mesh_loader import load_and_preprocess
from mesh2step.core.occ_compat import (
    BRepAlgoAPI_Cut,
    BRepBuilderAPI_MakeEdge,
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakeWire,
    BRepCheck_Analyzer,
    BRepMesh_IncrementalMesh,
    BRepPrimAPI_MakeBox,
    BRepPrimAPI_MakeCylinder,
    BRepPrimAPI_MakePrism,
    GC_MakeArcOfCircle,
    StlAPI_Writer,
    gp_Ax2,
    gp_Ax3,
    gp_Dir,
    gp_Pln,
    gp_Pnt,
    gp_Vec,
)
from mesh2step.geometry.segmentation import segment_mesh
from mesh2step.core.types import PipelineConfig, PrimitiveFit, PrimitiveType


def _export_stl(shape, path: Path, lin: float = 0.05, ang: float = 0.15) -> None:
    BRepMesh_IncrementalMesh(shape, lin, False, ang, True).Perform()
    writer = StlAPI_Writer()
    if hasattr(writer, "SetASCIIMode"):
        writer.SetASCIIMode(False)
    else:
        writer.ASCIIMode = False
    writer.Write(shape, str(path))


def _make_slotted_lug_solid(length: float = 30.0, radius: float = 10.0, height: float = 12.0):
    """Build a racetrack / slotted lug solid: 2 parallel planes smoothly tangent to 2 semi-cylinders."""
    half_l = length * 0.5
    p1 = gp_Pnt(-half_l, -radius, 0.0)
    p2 = gp_Pnt(half_l, -radius, 0.0)
    p3 = gp_Pnt(half_l + radius, 0.0, 0.0)
    p4 = gp_Pnt(half_l, radius, 0.0)
    p5 = gp_Pnt(-half_l, radius, 0.0)
    p6 = gp_Pnt(-half_l - radius, 0.0, 0.0)

    e1 = BRepBuilderAPI_MakeEdge(p1, p2).Edge()
    e2 = BRepBuilderAPI_MakeEdge(GC_MakeArcOfCircle(p2, p3, p4).Value()).Edge()
    e3 = BRepBuilderAPI_MakeEdge(p4, p5).Edge()
    e4 = BRepBuilderAPI_MakeEdge(GC_MakeArcOfCircle(p5, p6, p1).Value()).Edge()
    wire = BRepBuilderAPI_MakeWire(e1, e2, e3, e4).Wire()
    face = BRepBuilderAPI_MakeFace(wire).Face()
    return BRepPrimAPI_MakePrism(face, gp_Vec(0.0, 0.0, height)).Shape()


def test_case1_slotted_lug_tangent_split_and_fit(tmp_path: Path):
    """用例 1: 腰型耳片 (2 平行平面光滑相切于 2 半圆柱，无尖锐过渡边) 拆分与准确拟合 (RMS < 0.05 mm)."""
    radius = 10.0
    solid = _make_slotted_lug_solid(length=30.0, radius=radius, height=12.0)
    stl = tmp_path / "slotted_lug.stl"
    _export_stl(solid, stl, lin=0.05, ang=0.15)

    cfg = PipelineConfig()
    mesh = load_and_preprocess(stl, cfg)

    # Standard segmentation merges the entire smooth G1 perimeter into 1 mixed region (3 regions total)
    regions_raw, rag_raw, labels_raw = segment_mesh(mesh, cfg)
    assert len(regions_raw) in (3, 6), f"Expected 3 (unsplit) or 6 (auto-split) regions, got {len(regions_raw)}"

    # Apply tangent plane-cylinder splitting
    regions, rag, face_labels = split_tangent_plane_cylinder_regions(
        mesh, regions_raw, rag_raw, labels_raw, cfg
    )

    # Should split into 6 clean regions: top, bottom, 2 side planes, 2 semi-cylinders
    assert len(regions) == 6, f"Expected 6 regions after tangent split, got {len(regions)}"
    assert len(face_labels) == len(mesh.faces)
    assert set(rag.keys()) == {r.region_id for r in regions}

    fits = [fit_region_primitive(mesh, reg, cfg) for reg in regions]
    plane_fits = [f for f in fits if f.ptype == PrimitiveType.PLANE]
    cyl_fits = [f for f in fits if f.ptype == PrimitiveType.CYLINDER]

    assert len(plane_fits) == 4, f"Expected 4 planes, got {len(plane_fits)}"
    assert len(cyl_fits) == 2, f"Expected 2 semi-cylinders, got {len(cyl_fits)}"

    for f in fits:
        assert f.rms_error < 0.05, f"Region {f.region_id} ({f.ptype.value}) RMS={f.rms_error:.4f} >= 0.05 mm"

    for cf in cyl_fits:
        assert abs(cf.params["radius"] - radius) < 0.05, f"Cylinder radius mismatch: {cf.params['radius']}"

    # Safety check: a pure cylinder must NOT be falsely split
    pure_cyl = BRepPrimAPI_MakeCylinder(12.0, 25.0).Shape()
    cyl_stl = tmp_path / "pure_cyl.stl"
    _export_stl(pure_cyl, cyl_stl)
    cyl_mesh = load_and_preprocess(cyl_stl, cfg)
    c_regs, c_rag, c_labels = segment_mesh(cyl_mesh, cfg)
    c_regs2, _, _ = split_tangent_plane_cylinder_regions(cyl_mesh, c_regs, c_rag, c_labels, cfg)
    assert len(c_regs2) == len(c_regs) == 3


def test_case2_oblique_cut_cylinder_ellipse_wire(tmp_path: Path):
    """用例 2: 30° 斜切圆柱 -> fit_2d_ellipse_check 精准识别长短半轴并构造合法 OCCT TopoDS_Wire."""
    radius = 12.0
    tilt_deg = 30.0
    tilt_rad = math.radians(tilt_deg)
    expected_major = radius / math.cos(tilt_rad)
    expected_minor = radius

    # Build a real 30-degree oblique-cut cylinder in OCCT and mesh it to STL
    cyl = BRepPrimAPI_MakeCylinder(radius, 40.0).Shape()
    # Cutting half-space box aligned with plane passing through (0, 0, 22) with normal (sin 30, 0, cos 30)
    cut_origin = np.array([0.0, 0.0, 22.0], dtype=np.float64)
    cut_normal = np.array([math.sin(tilt_rad), 0.0, math.cos(tilt_rad)], dtype=np.float64)
    x_ax = np.array([math.cos(tilt_rad), 0.0, -math.sin(tilt_rad)], dtype=np.float64)
    y_ax = np.array([0.0, 1.0, 0.0], dtype=np.float64)

    cut_box_ax2 = gp_Ax2(
        gp_Pnt(float(cut_origin[0]), float(cut_origin[1]), float(cut_origin[2])),
        gp_Dir(float(cut_normal[0]), float(cut_normal[1]), float(cut_normal[2])),
        gp_Dir(float(x_ax[0]), float(x_ax[1]), float(x_ax[2])),
    )
    # Shift box in -x, -y so it fully covers the cylinder cross-section
    box_orig = cut_origin - 30.0 * x_ax - 30.0 * y_ax
    box_ax2 = gp_Ax2(
        gp_Pnt(float(box_orig[0]), float(box_orig[1]), float(box_orig[2])),
        gp_Dir(float(cut_normal[0]), float(cut_normal[1]), float(cut_normal[2])),
        gp_Dir(float(x_ax[0]), float(x_ax[1]), float(x_ax[2])),
    )
    cutter = BRepPrimAPI_MakeBox(box_ax2, 60.0, 60.0, 40.0).Shape()
    oblique_cyl = BRepAlgoAPI_Cut(cyl, cutter).Shape()

    stl = tmp_path / "oblique_cyl.stl"
    _export_stl(oblique_cyl, stl, lin=0.03, ang=0.12)

    cfg = PipelineConfig()
    mesh = load_and_preprocess(stl, cfg)
    regions, _, _ = segment_mesh(mesh, cfg)

    # Locate the oblique planar end-cap region (normal aligned with cut_normal)
    oblique_reg = None
    for reg in regions:
        if abs(float(np.dot(reg.mean_normal, cut_normal))) > 0.99:
            oblique_reg = reg
            break
    assert oblique_reg is not None, "Failed to find 30-deg oblique planar cap region"
    assert len(oblique_reg.boundary_loops) == 1

    loop_pts3d = mesh.vertices[oblique_reg.boundary_loops[0]]
    rel = loop_pts3d - cut_origin
    pts_2d = np.column_stack([rel @ x_ax, rel @ y_ax])
    area_2d = 0.5 * float(np.sum(pts_2d[:, 0] * np.roll(pts_2d[:, 1], -1) - np.roll(pts_2d[:, 0], -1) * pts_2d[:, 1]))

    is_elips, c2d, major_r, minor_r, _ang = fit_2d_ellipse_check(pts_2d, tol=0.06)
    assert is_elips, "fit_2d_ellipse_check failed to recognize 30-deg oblique cylinder ellipse"
    assert abs(major_r - expected_major) < 0.05, f"Major axis mismatch: {major_r:.4f} vs {expected_major:.4f}"
    assert abs(minor_r - expected_minor) < 0.05, f"Minor axis mismatch: {minor_r:.4f} vs {expected_minor:.4f}"
    assert float(np.linalg.norm(c2d)) < 0.05, f"Ellipse center offset too large: {c2d}"

    wire = build_plane_ellipse_wire(pts_2d, cut_origin, x_ax, y_ax, cut_normal, area_2d, tol=0.06)
    assert wire is not None, "build_plane_ellipse_wire returned None"
    assert BRepCheck_Analyzer(wire).IsValid(), "Constructed ellipse TopoDS_Wire failed BRepCheck_Analyzer"

    # Also verify wire constructs a valid planar TopoDS_Face
    pln = gp_Pln(
        gp_Ax3(
            gp_Pnt(float(cut_origin[0]), float(cut_origin[1]), float(cut_origin[2])),
            gp_Dir(float(cut_normal[0]), float(cut_normal[1]), float(cut_normal[2])),
            gp_Dir(float(x_ax[0]), float(x_ax[1]), float(x_ax[2])),
        )
    )
    if area_2d < 0.0:
        wire.Reverse()
    face = BRepBuilderAPI_MakeFace(pln, wire, True).Face()
    assert BRepCheck_Analyzer(face).IsValid(), "Planar face bounded by ellipse wire failed BRepCheck_Analyzer"


def test_case3_orthogonal_cylinder_intersection_3d_curve():
    """用例 3: 正交圆柱-圆柱相贯点列 -> 精确投影并构造光顺 3D 相贯曲线边 (BRepCheck_Analyzer 通过)."""
    r_main = 12.0
    r_branch = 7.0

    # Main cylinder along Z (x^2 + y^2 = r_main^2), branch cylinder along X (y^2 + z^2 = r_branch^2)
    fit_main = PrimitiveFit(
        region_id=0,
        ptype=PrimitiveType.CYLINDER,
        params={
            "origin": np.array([0.0, 0.0, 0.0]),
            "axis": np.array([0.0, 0.0, 1.0]),
            "radius": r_main,
            "outward": True,
        },
        rms_error=0.0,
        max_error=0.0,
        inlier_ratio=1.0,
    )
    fit_branch = PrimitiveFit(
        region_id=1,
        ptype=PrimitiveType.CYLINDER,
        params={
            "origin": np.array([0.0, 0.0, 0.0]),
            "axis": np.array([1.0, 0.0, 0.0]),
            "radius": r_branch,
            "outward": True,
        },
        rms_error=0.0,
        max_error=0.0,
        inlier_ratio=1.0,
    )

    # Sample the +X branch of the 3D saddle intersection curve with synthetic mesh noise (~0.08 mm)
    rng = np.random.default_rng(42)
    n_pts = 48
    angles = np.linspace(0.0, 2.0 * np.pi, n_pts, endpoint=False)
    y = r_branch * np.cos(angles)
    z = r_branch * np.sin(angles)
    x = np.sqrt(r_main * r_main - y * y)
    gt_pts = np.column_stack([x, y, z])
    noisy_pts = gt_pts + rng.normal(0.0, 0.08, size=gt_pts.shape)

    # 1. Verify exact surface-surface intersection projection
    proj_pts = build_surface_intersection_wire_points(noisy_pts, fit_main, fit_branch)
    err_main = np.abs(np.hypot(proj_pts[:, 0], proj_pts[:, 1]) - r_main)
    err_branch = np.abs(np.hypot(proj_pts[:, 1], proj_pts[:, 2]) - r_branch)
    assert float(np.max(err_main)) < 1e-6, f"Main cylinder projection error: {np.max(err_main)}"
    assert float(np.max(err_branch)) < 1e-6, f"Branch cylinder projection error: {np.max(err_branch)}"

    # 2. Build smooth closed 3D intersection edge (with analytic surfaces -> IntSS or BSpline)
    edge_closed = build_smooth_3d_intersection_edge(
        noisy_pts, closed=True, tol_3d=0.02, fit_a=fit_main, fit_b=fit_branch
    )
    assert edge_closed is not None
    assert BRepCheck_Analyzer(edge_closed).IsValid(), "Closed 3D intersection edge failed BRepCheck_Analyzer"

    # 3. Also explicitly test pure GeomAPI_PointsToBSpline path (without fit_a/fit_b)
    edge_bspline = build_smooth_3d_intersection_edge(proj_pts, closed=True, tol_3d=0.01)
    assert edge_bspline is not None
    assert BRepCheck_Analyzer(edge_bspline).IsValid(), "Closed BSpline intersection edge failed BRepCheck_Analyzer"

    # 4. Also test open intersection arc (half saddle curve)
    edge_open = build_smooth_3d_intersection_edge(
        noisy_pts[: n_pts // 2], closed=False, tol_3d=0.02, fit_a=fit_main, fit_b=fit_branch
    )
    assert edge_open is not None
    assert BRepCheck_Analyzer(edge_open).IsValid(), "Open 3D intersection edge failed BRepCheck_Analyzer"
