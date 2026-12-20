"""Freeform B-Spline surface fallback via OCCT GeomPlate_BuildPlateSurface (crash-hardened, OCP 7.x/8.0 safe)."""

from __future__ import annotations

from typing import Any

import numpy as np

from ..core.occ_compat import (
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

from OCP.TopAbs import TopAbs_FACE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS


def _as_face(shape: TopoDS_Shape):
    fn = getattr(TopoDS, "Face_s", None) or getattr(TopoDS, "Face")
    return fn(shape)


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



def _try_build_heightfield_bspline_face(
    region: FaceRegion,
    mesh: MeshData,
    verts: np.ndarray,
    loops_sorted: list[list[int]],
    diag: float,
) -> TopoDS_Shape | None:
    """Fit a smooth C2 B-Spline surface to a single-valued open freeform patch (height-field in PCA UV).

    Uses scipy RBFInterpolator (thin-plate spline) on PCA (u, v) -> w to sample a dense
    regular grid, builds an OCCT BSpline surface via GeomAPI_PointsToBSplineSurface,
    and trims it with the exact 3D boundary wire. Far more accurate and faster than
    sparse GeomPlate on wavy/ripple/sculpted open surfaces.
    """
    if len(loops_sorted) != 1 or len(region.face_indices) < 16:
        return None
    try:
        from scipy.interpolate import RBFInterpolator
        from OCP.GeomAPI import GeomAPI_PointsToBSplineSurface
        from OCP.GeomAbs import GeomAbs_C2
        try:
            from OCP.TColgp import TColgp_Array2OfPnt as _Arr2Pnt
        except ImportError:
            from OCP.collections import Array2_gp_Pnt as _Arr2Pnt
    except Exception:
        return None

    face_vids = mesh.faces[region.face_indices].ravel()
    valid_f = face_vids[(face_vids >= 0) & (face_vids < len(verts))]
    all_vids = np.unique(valid_f)
    if len(all_vids) < 20:
        return None

    pts = verts[all_vids]
    center = pts.mean(axis=0)
    rel = pts - center
    _, svals, vt = np.linalg.svd(rel, full_matrices=False)
    if len(svals) < 3 or float(svals[0]) < 1e-6 or float(svals[1]) < 1e-4:
        return None
    # Reject deeply wrapped 3D patches
    if float(svals[2]) / float(svals[0]) > 0.35:
        return None

    u_ax, v_ax, w_ax = vt[0], vt[1], vt[2]
    # Orient w_ax with region mean normal and guarantee a right-handed (u, v, w) frame
    if float(np.dot(w_ax, region.mean_normal)) < 0.0:
        w_ax = -w_ax
    if float(np.dot(np.cross(u_ax, v_ax), w_ax)) < 0.0:
        v_ax = -v_ax

    # Verify patch is genuinely single-valued along w_ax (no overhangs or folds)
    f_normals = mesh.face_normals[region.face_indices]
    dots = f_normals @ w_ax
    if float(np.mean(dots)) < 0.65 or float(np.percentile(dots, 5)) < 0.15:
        return None

    u_coords = rel @ u_ax
    v_coords = rel @ v_ax
    w_coords = rel @ w_ax

    u_min, u_max = float(u_coords.min()), float(u_coords.max())
    v_min, v_max = float(v_coords.min()), float(v_coords.max())
    u_span = u_max - u_min
    v_span = v_max - v_min
    if u_span < 1e-4 or v_span < 1e-4:
        return None

    # Subsample deterministically if very dense so RBF solve stays <30 ms
    uv_all = np.column_stack([u_coords, v_coords])
    if len(uv_all) > 450:
        # Always keep boundary vertices + evenly spaced interior vertices
        bnd_set = set(loops_sorted[0])
        is_bnd = np.array([int(vid) in bnd_set for vid in all_vids], dtype=bool)
        bnd_idx = np.flatnonzero(is_bnd)
        int_idx = np.flatnonzero(~is_bnd)
        if len(bnd_idx) > 150:
            bnd_idx = bnd_idx[np.linspace(0, len(bnd_idx) - 1, 150, dtype=int)]
        rem = max(50, 450 - len(bnd_idx))
        if len(int_idx) > rem:
            int_idx = int_idx[np.linspace(0, len(int_idx) - 1, rem, dtype=int)]
        keep_idx = np.concatenate([bnd_idx, int_idx])
        uv_fit = uv_all[keep_idx]
        w_fit = w_coords[keep_idx]
    else:
        uv_fit = uv_all
        w_fit = w_coords

    # Normalize UV to [-1, 1] for well-conditioned thin-plate spline
    u_mid = 0.5 * (u_min + u_max)
    v_mid = 0.5 * (v_min + v_max)
    uv_norm = np.column_stack([
        (uv_fit[:, 0] - u_mid) / (0.5 * u_span),
        (uv_fit[:, 1] - v_mid) / (0.5 * v_span),
    ])

    try:
        rbf = RBFInterpolator(uv_norm, w_fit, kernel="thin_plate_spline", smoothing=1e-4)
    except Exception:
        return None

    # Evaluate on a regular grid with 6% margin so boundary wire stays strictly inside UV domain
    n_grid = 28 if len(all_vids) >= 200 else 20
    pad_u = 0.06 * u_span
    pad_v = 0.06 * v_span
    ug = np.linspace(u_min - pad_u, u_max + pad_u, n_grid)
    vg = np.linspace(v_min - pad_v, v_max + pad_v, n_grid)
    uu, vv = np.meshgrid(ug, vg, indexing="ij")
    grid_uv_norm = np.column_stack([
        (uu.ravel() - u_mid) / (0.5 * u_span),
        (vv.ravel() - v_mid) / (0.5 * v_span),
    ])
    ww = rbf(grid_uv_norm).reshape(n_grid, n_grid)
    if not np.all(np.isfinite(ww)):
        return None

    # Check RBF accuracy at all mesh vertices before constructing OCCT surface
    all_uv_norm = np.column_stack([
        (u_coords - u_mid) / (0.5 * u_span),
        (v_coords - v_mid) / (0.5 * v_span),
    ])
    w_pred = rbf(all_uv_norm)
    fit_rms = float(np.sqrt(np.mean((w_pred - w_coords) ** 2)))
    if fit_rms > max(0.25, diag * 0.01):
        return None

    pts_3d = (
        center[None, None, :]
        + uu[:, :, None] * u_ax[None, None, :]
        + vv[:, :, None] * v_ax[None, None, :]
        + ww[:, :, None] * w_ax[None, None, :]
    )

    arr2 = _Arr2Pnt(1, n_grid, 1, n_grid)
    for i in range(n_grid):
        for j in range(n_grid):
            p3 = pts_3d[i, j]
            arr2.SetValue(i + 1, j + 1, gp_Pnt(float(p3[0]), float(p3[1]), float(p3[2])))

    tol = max(1e-3, diag * 0.0004)
    try:
        surf_maker = GeomAPI_PointsToBSplineSurface(arr2, 3, 5, GeomAbs_C2, tol)
        if not surf_maker.IsDone():
            return None
        bspline_surf = surf_maker.Surface()
        if _is_null_handle(bspline_surf):
            return None
    except Exception:
        return None

    # Trim with exact 2D p-curve boundary wire on bspline_surf + BRepLib.BuildCurves3d_s
    # so every edge has exact UV p-curve & on-surface 3D curve (passes strict OCCT 7.x & 8.0 BRepCheck).
    try:
        from OCP.BRepLib import BRepLib
        from OCP.Geom2d import Geom2d_Line, Geom2d_TrimmedCurve
        from OCP.GeomAPI import GeomAPI_ProjectPointOnSurf
        from OCP.gp import gp_Dir2d, gp_Pnt2d
    except Exception:
        return None

    u0_s, u1_s, v0_s, v1_s = bspline_surf.Bounds()
    u_margin = 1e-6 * max(1.0, abs(u1_s - u0_s))
    v_margin = 1e-6 * max(1.0, abs(v1_s - v0_s))

    lp = loops_sorted[0]
    uv_loop: list[tuple[float, float]] = []
    for vid in lp:
        pt = verts[vid]
        pu: float
        pv: float
        try:
            proj = GeomAPI_ProjectPointOnSurf(
                _to_pnt(pt), bspline_surf, u0_s, u1_s, v0_s, v1_s
            )
            if proj.NbPoints() > 0:
                pu, pv = proj.LowerDistanceParameters()
            else:
                r_p = pt - center
                pu = u0_s + ((float(r_p @ u_ax) - (u_min - pad_u)) / (u_span + 2.0 * pad_u)) * (u1_s - u0_s)
                pv = v0_s + ((float(r_p @ v_ax) - (v_min - pad_v)) / (v_span + 2.0 * pad_v)) * (v1_s - v0_s)
        except Exception:
            r_p = pt - center
            pu = u0_s + ((float(r_p @ u_ax) - (u_min - pad_u)) / (u_span + 2.0 * pad_u)) * (u1_s - u0_s)
            pv = v0_s + ((float(r_p @ v_ax) - (v_min - pad_v)) / (v_span + 2.0 * pad_v)) * (v1_s - v0_s)
        uv_pt = (
            float(np.clip(pu, u0_s + u_margin, u1_s - u_margin)),
            float(np.clip(pv, v0_s + v_margin, v1_s - v_margin)),
        )
        if not uv_loop or float(np.hypot(uv_pt[0] - uv_loop[-1][0], uv_pt[1] - uv_loop[-1][1])) > 1e-6:
            uv_loop.append(uv_pt)

    while len(uv_loop) >= 2 and float(np.hypot(uv_loop[-1][0] - uv_loop[0][0], uv_loop[-1][1] - uv_loop[0][1])) <= 1e-6:
        uv_loop.pop()
    if len(uv_loop) < 3:
        return None

    # Orient outer trimming loop strictly CCW in (u, v) parameter space
    uv_arr = np.asarray(uv_loop, dtype=np.float64)
    area2d = 0.5 * float(np.sum(uv_arr[:, 0] * np.roll(uv_arr[:, 1], -1) - np.roll(uv_arr[:, 0], -1) * uv_arr[:, 1]))
    if area2d < 0.0:
        uv_loop.reverse()

    # Build shared TopoDS_Vertex on exact surface points and 2D p-curve edges
    t_verts = [
        BRepBuilderAPI_MakeVertex(bspline_surf.Value(u_i, v_i)).Vertex()
        for u_i, v_i in uv_loop
    ]
    wb = BRepBuilderAPI_MakeWire()
    n_edges = 0
    n_uv = len(uv_loop)
    for i in range(n_uv):
        nxt = (i + 1) % n_uv
        u_a, v_a = uv_loop[i]
        u_b, v_b = uv_loop[nxt]
        du, dv = u_b - u_a, v_b - v_a
        seg_len = float(np.hypot(du, dv))
        if seg_len <= 1e-7:
            continue
        seg_2d = Geom2d_TrimmedCurve(Geom2d_Line(gp_Pnt2d(u_a, v_a), gp_Dir2d(du, dv)), 0.0, seg_len)
        mk_e = BRepBuilderAPI_MakeEdge(seg_2d, bspline_surf, t_verts[i], t_verts[nxt])
        if mk_e.IsDone():
            wb.Add(mk_e.Edge())
            n_edges += 1
    if n_edges < 3 or not wb.IsDone():
        return None

    face_maker = BRepBuilderAPI_MakeFace(bspline_surf, wb.Wire(), True)
    if not face_maker.IsDone():
        return None
    face = face_maker.Face()
    if _is_null_handle(face):
        return None

    # Build exact 3D curves on the B-Spline surface from the 2D p-curves
    try:
        build_3d = getattr(BRepLib, "BuildCurves3d_s", None) or getattr(BRepLib, "BuildCurves3d", None)
        if build_3d is not None:
            build_3d(face)
    except Exception:
        pass

    if BRepCheck_Analyzer(face, True).IsValid():
        return face

    # Fallback healing via ShapeFix_Shape (handles FixWire + FixEdgeCurves + FixSameParameter)
    try:
        sf = ShapeFix_Shape(face)
        sf.SetPrecision(max(1e-3, diag * 0.001))
        sf.SetMaxTolerance(max(0.2, diag * 0.02))
        sf.Perform()
        exp = TopExp_Explorer(sf.Shape(), TopAbs_FACE)
        if exp.More():
            cand = _as_face(exp.Current())
            if not _is_null_handle(cand) and BRepCheck_Analyzer(cand, True).IsValid():
                return cand
    except Exception:
        pass

    fixer = ShapeFix_Face(face)
    fixer.SetPrecision(max(1e-3, diag * 0.001))
    fixer.SetMaxTolerance(max(0.2, diag * 0.02))
    fixer.FixOrientation()
    fixer.Perform()
    fixed = fixer.Face()
    if _is_null_handle(fixed) or not BRepCheck_Analyzer(fixed, True).IsValid():
        return None
    return fixed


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

    # Fast, high-accuracy C2 RBF height-field B-Spline fitter for single-valued open patches
    hf_face = _try_build_heightfield_bspline_face(region, mesh, verts, loops_sorted, diag)
    if hf_face is not None:
        return hf_face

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
