"""Freeform B-Spline surface fallback via OCCT GeomPlate_BuildPlateSurface (crash-hardened)."""

from __future__ import annotations

import numpy as np

from ..core.occ_compat import (
    BRepBuilderAPI_MakeEdge,
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakeWire,
    GeomPlate_BuildPlateSurface,
    GeomPlate_MakeApprox,
    GeomPlate_PointConstraint,
    ShapeFix_Face,
    TopoDS_Shape,
    gp_Pnt,
)
from ..core.types import FaceRegion, MeshData


def _to_pnt(p: np.ndarray) -> gp_Pnt:
    return gp_Pnt(float(p[0]), float(p[1]), float(p[2]))


def _is_null_handle(obj) -> bool:
    if obj is None:
        return True
    fn = getattr(obj, "IsNull", None)
    if callable(fn):
        try:
            return bool(fn())
        except Exception:
            return False
    return False


def build_freeform_plate_face(
    region: FaceRegion,
    mesh: MeshData,
    refined_verts: np.ndarray,
    max_interior_pts: int = 80,
) -> TopoDS_Shape:
    """Fit a smooth B-Spline plate surface (GeomPlate) to a freeform region and trim by boundary wire."""
    if not region.boundary_loops:
        raise ValueError(f"Freeform region {region.region_id} has no boundary loop for trimming.")

    # Pick largest perimeter loop as outer boundary
    loops_sorted = sorted(
        region.boundary_loops,
        key=lambda lp: float(
            np.sum(np.linalg.norm(refined_verts[np.roll(lp, -1)] - refined_verts[lp], axis=1))
        ),
        reverse=True,
    )

    plate = GeomPlate_BuildPlateSurface(2, 10, 2)

    # Spatial deduplication prevents OCCT Plate_Plate singular-matrix C++ segfaults
    added_pts: list[np.ndarray] = []
    min_sep_sq = 1e-4  # (0.01 mm)^2

    def _try_add_constraint(pt: np.ndarray) -> bool:
        if not np.all(np.isfinite(pt)):
            return False
        for prev in added_pts:
            diff = pt - prev
            if float(diff[0] * diff[0] + diff[1] * diff[1] + diff[2] * diff[2]) < min_sep_sq:
                return False
        added_pts.append(pt)
        plate.Add(GeomPlate_PointConstraint(_to_pnt(pt), 0))
        return True

    # Add boundary vertices as G0 point constraints so the plate hugs the exact boundary
    boundary_set: set[int] = set()
    for lp in loops_sorted:
        step = max(1, len(lp) // 24)
        for vid in lp[::step]:
            iv = int(vid)
            if iv not in boundary_set:
                boundary_set.add(iv)
                _try_add_constraint(refined_verts[iv])

    # Add sampled interior vertices as G0 point constraints
    all_vids = np.unique(mesh.faces[region.face_indices].ravel())
    interior_vids = [int(v) for v in all_vids if int(v) not in boundary_set]
    cap_int = min(int(max_interior_pts), 24)
    if len(interior_vids) > cap_int:
        idx = np.linspace(0, len(interior_vids) - 1, cap_int, dtype=int)
        interior_vids = [interior_vids[i] for i in idx]
    for vid in interior_vids:
        _try_add_constraint(refined_verts[vid])

    if len(added_pts) < 4:
        raise RuntimeError(f"GeomPlate insufficient distinct points ({len(added_pts)}) on region {region.region_id}")

    # Guard against collinear / degenerate point sets that fault OCCT Plate_Plate
    pts_arr = np.asarray(added_pts, dtype=np.float64)
    centered = pts_arr - pts_arr.mean(axis=0)
    svals = np.linalg.svd(centered, compute_uv=False)
    if len(svals) < 2 or float(svals[1]) < 1e-3:
        raise RuntimeError(f"GeomPlate degenerate/collinear points on region {region.region_id}")
    if len(svals) >= 3 and float(svals[0]) > 1e-6 and float(svals[2]) / float(svals[0]) > 0.35:
        raise RuntimeError(f"GeomPlate deeply curved 3D patch rejected on region {region.region_id}")

    plate.Perform()
    if not plate.IsDone():
        raise RuntimeError(f"GeomPlate_BuildPlateSurface failed on region {region.region_id}")

    plate_surf = plate.Surface()
    if _is_null_handle(plate_surf):
        raise RuntimeError(f"GeomPlate returned null surface on region {region.region_id}")

    approx = GeomPlate_MakeApprox(plate_surf, 1e-3, 16, 6, 1e-3, 0)
    bspline_surf = approx.Surface()
    if _is_null_handle(bspline_surf):
        raise RuntimeError(f"GeomPlate_MakeApprox returned null B-Spline surface on region {region.region_id}")

    # Build 3D boundary wire (straight segments along refined boundary vertices)
    def build_loop_wire(lp: np.ndarray):
        wb = BRepBuilderAPI_MakeWire()
        n = len(lp)
        n_edges = 0
        for i in range(n):
            p_a = refined_verts[int(lp[i])]
            p_b = refined_verts[int(lp[(i + 1) % n])]
            if float(np.linalg.norm(p_b - p_a)) > 1e-5:
                mk_e = BRepBuilderAPI_MakeEdge(_to_pnt(p_a), _to_pnt(p_b))
                if mk_e.IsDone():
                    wb.Add(mk_e.Edge())
                    n_edges += 1
        if n_edges < 3 or not wb.IsDone():
            raise RuntimeError(f"Degenerate boundary wire on region {region.region_id}")
        return wb.Wire()

    outer_wire = build_loop_wire(loops_sorted[0])
    face_maker = BRepBuilderAPI_MakeFace(bspline_surf, outer_wire, True)
    if not face_maker.IsDone():
        raise RuntimeError(f"BRepBuilderAPI_MakeFace failed on freeform region {region.region_id}")
    for inner_lp in loops_sorted[1:]:
        try:
            face_maker.Add(build_loop_wire(inner_lp))
        except Exception:
            continue

    if not face_maker.IsDone():
        raise RuntimeError(f"BRepBuilderAPI_MakeFace failed after inner loops on region {region.region_id}")
    face = face_maker.Face()
    if _is_null_handle(face):
        raise RuntimeError(f"Null TopoDS_Face on region {region.region_id}")

    fixer = ShapeFix_Face(face)
    fixer.FixOrientation()
    fixer.Perform()
    fixed = fixer.Face()
    if _is_null_handle(fixed):
        raise RuntimeError(f"ShapeFix_Face returned null face on region {region.region_id}")
    return fixed
