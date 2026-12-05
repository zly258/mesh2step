"""Freeform B-Spline surface fallback via OCCT GeomPlate_BuildPlateSurface (crash-hardened, OCP 7.x/8.0 safe)."""

from __future__ import annotations

from typing import Any

import numpy as np

from ..core.occ_compat import (
    BACKEND,
    BRepBuilderAPI_MakeEdge,
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakeVertex,
    BRepBuilderAPI_MakeWire,
    BRepCheck_Analyzer,
    GeomPlate_BuildPlateSurface,
    GeomPlate_MakeApprox,
    GeomPlate_PointConstraint,
    ShapeFix_Face,
    ShapeFix_Shape,
    TopoDS_Shape,
    gp_Pnt,
)
from ..core.types import FaceRegion, MeshData

if "ocp" in BACKEND.lower():
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    def _as_face(shape: TopoDS_Shape):
        fn = getattr(TopoDS, "Face_s", None) or getattr(TopoDS, "Face")
        return fn(shape)
else:
    from OCC.Core.TopAbs import TopAbs_FACE
    from OCC.Core.TopExp import TopExp_Explorer
    from OCC.Core.TopoDS import topods_Face as _as_face


def _to_pnt(p: np.ndarray) -> gp_Pnt:
    return gp_Pnt(float(p[0]), float(p[1]), float(p[2]))


def _is_null_handle(obj: Any) -> bool:
    if obj is None:
        return True
    fn = getattr(obj, "IsNull", None)
    if callable(fn):
        try:
            return bool(fn())
        except Exception:
            return False
    return False


def _sanitize_loop(lp: Any, refined_verts: np.ndarray) -> list[int]:
    """Filter out-of-bounds, non-finite, and consecutive duplicate/near-coincident vertices in a loop."""
    if lp is None or len(lp) < 3:
        return []
    n_verts = len(refined_verts)
    clean: list[int] = []
    for raw_vid in lp:
        iv = int(raw_vid)
        if not (0 <= iv < n_verts):
            continue
        pt = refined_verts[iv]
        if not np.all(np.isfinite(pt)):
            continue
        if clean:
            if iv == clean[-1]:
                continue
            if float(np.linalg.norm(pt - refined_verts[clean[-1]])) <= 1e-5:
                continue
        clean.append(iv)
    # Close wrap-around duplicate check
    while len(clean) >= 2 and (
        clean[-1] == clean[0]
        or float(np.linalg.norm(refined_verts[clean[-1]] - refined_verts[clean[0]])) <= 1e-5
    ):
        clean.pop()
    return clean if len(clean) >= 3 else []


def _loop_perimeter(lp: list[int], refined_verts: np.ndarray) -> float:
    pts = refined_verts[lp]
    return float(np.sum(np.linalg.norm(np.roll(pts, -1, axis=0) - pts, axis=1)))


def build_freeform_plate_face(
    region: FaceRegion,
    mesh: MeshData,
    refined_verts: np.ndarray,
    max_interior_pts: int = 80,
) -> TopoDS_Shape:
    """Fit a smooth B-Spline plate surface (GeomPlate) to a freeform region and trim by boundary wire."""
    if region is None or not region.boundary_loops:
        rid = getattr(region, "region_id", -1)
        raise ValueError(f"Freeform region {rid} has no boundary loop for trimming.")

    verts = np.asarray(refined_verts, dtype=np.float64)
    if len(verts) < 3:
        raise ValueError(f"Freeform region {region.region_id} has insufficient vertices.")

    valid_loops = [_sanitize_loop(lp, verts) for lp in region.boundary_loops]
    valid_loops = [lp for lp in valid_loops if len(lp) >= 3]
    if not valid_loops:
        raise ValueError(f"Freeform region {region.region_id} has no valid boundary loops.")

    # Pick largest perimeter loop as outer boundary
    loops_sorted = sorted(
        valid_loops,
        key=lambda lp: _loop_perimeter(lp, verts),
        reverse=True,
    )

    outer_pts = verts[loops_sorted[0]]
    diag = max(float(np.linalg.norm(outer_pts.max(axis=0) - outer_pts.min(axis=0))), 1e-3)

    plate = GeomPlate_BuildPlateSurface(2, 10, 2)

    # Adaptive spatial deduplication prevents OCCT Plate_Plate singular-matrix C++ segfaults
    added_pts: list[np.ndarray] = []
    min_sep = max(1e-2, diag * 0.005)
    min_sep_sq = min_sep * min_sep
    max_total_constraints = 48

    def _try_add_constraint(pt: np.ndarray) -> bool:
        if len(added_pts) >= max_total_constraints:
            return False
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
        for iv in lp[::step]:
            if iv not in boundary_set:
                boundary_set.add(iv)
                _try_add_constraint(verts[iv])

    # Add sampled interior vertices as G0 point constraints
    if len(region.face_indices) > 0:
        face_vids = mesh.faces[region.face_indices].ravel()
        valid_f = face_vids[(face_vids >= 0) & (face_vids < len(verts))]
        all_vids = np.unique(valid_f)
        interior_vids = [int(v) for v in all_vids if int(v) not in boundary_set]
        cap_int = min(int(max_interior_pts), 24)
        if len(interior_vids) > cap_int and cap_int > 0:
            idx = np.linspace(0, len(interior_vids) - 1, cap_int, dtype=int)
            interior_vids = [interior_vids[i] for i in idx]
        for vid in interior_vids:
            _try_add_constraint(verts[vid])

    if len(added_pts) < 4:
        raise RuntimeError(f"GeomPlate insufficient distinct points ({len(added_pts)}) on region {region.region_id}")

    # Guard against collinear / degenerate or deeply 3D-wrapped point sets that fault OCCT Plate_Plate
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

    # Build strictly closed 3D boundary wire using shared TopoDS_Vertex per loop vertex
    def build_loop_wire(lp: list[int]):
        n = len(lp)
        t_verts = [BRepBuilderAPI_MakeVertex(_to_pnt(verts[vid])).Vertex() for vid in lp]
        wb = BRepBuilderAPI_MakeWire()
        n_edges = 0
        for i in range(n):
            va = t_verts[i]
            vb = t_verts[(i + 1) % n]
            mk_e = BRepBuilderAPI_MakeEdge(va, vb)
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
    fixer.SetPrecision(max(1e-3, diag * 0.001))
    fixer.SetMaxTolerance(max(0.2, diag * 0.02))
    fixer.FixOrientation()
    fixer.Perform()
    fixed = fixer.Face()
    if _is_null_handle(fixed):
        raise RuntimeError(f"ShapeFix_Face returned null face on region {region.region_id}")

    if not BRepCheck_Analyzer(fixed).IsValid():
        try:
            sf = ShapeFix_Shape(fixed)
            sf.SetPrecision(max(1e-3, diag * 0.002))
            sf.SetMaxTolerance(max(0.5, diag * 0.03))
            sf.Perform()
            exp = TopExp_Explorer(sf.Shape(), TopAbs_FACE)
            if exp.More():
                cand = _as_face(exp.Current())
                if not _is_null_handle(cand) and BRepCheck_Analyzer(cand).IsValid():
                    fixed = cand
        except Exception:
            pass

    return fixed
