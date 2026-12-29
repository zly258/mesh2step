"""Engineering CAD feature surface builders (Loft, Sweep, Ruled Ribbon, Extrusion, Quad, Faceted Fallback)."""

from __future__ import annotations

from collections import defaultdict

import numpy as np

from ..core.occ_compat import (
    as_face,
    BRepBuilderAPI_MakeEdge,
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakeWire,
    BRepCheck_Analyzer,
    ShapeFix_Face,
    TopAbs_EDGE as _TOPABS_EDGE,
    TopExp_Explorer,
    TopoDS_Shape,
    gp_Ax1,
    gp_Ax2,
    gp_Circ,
    gp_Dir,
    gp_Pnt,
)
from ..core.types import FaceRegion, MeshData
from .analytic_faces import (
    _face_within_region_bbox,
    _fit_2d_circle_check,
    _orthonormal_axes,
    _to_dir,
    _to_pnt,
)


def _simplify_region_tris_vertex_cluster(
    verts: np.ndarray,
    tris: np.ndarray,
    target_tris: int,
    max_sampled_deviation_mm: float | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Fast deterministic spatial vertex-clustering to keep huge freeform regions CAD-openable in STEP."""
    n_in = len(tris)
    if n_in <= target_tris:
        return verts, tris
    # Preserve the interface to adjacent analytic regions. Never stride-sample
    # triangles: that creates new boundary holes instead of simplifying a mesh.
    target_tris = max(4, int(target_tris))
    used_v = np.unique(tris.ravel())
    pts = verts[used_v]
    pmin = pts.min(axis=0)
    span = np.maximum(pts.max(axis=0) - pmin, 1e-6)
    diag = float(np.linalg.norm(span))
    ratio = np.sqrt(target_tris / n_in)
    e0 = verts[tris[:, 1]] - verts[tris[:, 0]]
    cell = max(float(np.median(np.linalg.norm(e0, axis=1))), diag * 1e-4) / max(ratio, 0.05)

    def topology(t):
        from scipy.sparse import coo_matrix
        from scipy.sparse.csgraph import connected_components
        t_unique = np.unique(t.ravel())
        compact = np.searchsorted(t_unique, t)
        edges = np.sort(np.concatenate((t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]])), axis=1)
        edges, counts = np.unique(edges, axis=0, return_counts=True)
        ec = np.searchsorted(t_unique, edges)
        graph = coo_matrix((np.ones(len(ec)), (ec[:, 0], ec[:, 1])), shape=(len(t_unique), len(t_unique)))
        comps = connected_components(graph, directed=False, return_labels=False)
        return edges[counts == 1], bool(np.any(counts > 2)), len(t_unique) - len(edges) + len(t), comps

    def area(v, t):
        return float(np.linalg.norm(np.cross(v[t[:, 1]] - v[t[:, 0]], v[t[:, 2]] - v[t[:, 0]]), axis=1).sum() * 0.5)

    boundary, nonmanifold, euler, components = topology(tris)
    if nonmanifold:
        return verts, tris
    pin = np.unique(boundary.ravel())
    pin_mask = np.isin(used_v, pin)
    orig_area = area(verts, tris)
    best = (verts, tris)
    v2c = np.full(len(verts), -1, dtype=np.int64)
    for _ in range(6):
        q = np.floor((pts - pmin) / max(cell, 1e-6)).astype(np.int64)
        # Boundary vertices get distinct cells, separate from every interior vertex.
        unique_tag = np.where(pin_mask, np.arange(len(pts)) + 1, 0)
        keys = np.column_stack((q, unique_tag))
        _, inv = np.unique(keys, axis=0, return_inverse=True)
        n_c = int(inv.max()) + 1
        c_pts = np.zeros((n_c, 3), dtype=np.float64)
        np.add.at(c_pts, inv, pts)
        c_pts /= np.bincount(inv, minlength=n_c)[:, None]
        v2c[used_v] = inv
        candidate = v2c[tris]
        valid = ((candidate[:, 0] != candidate[:, 1]) &
                 (candidate[:, 1] != candidate[:, 2]) &
                 (candidate[:, 2] != candidate[:, 0]))
        candidate = candidate[valid]
        if len(candidate):
            _, keep = np.unique(np.sort(candidate, axis=1), axis=0, return_index=True)
            candidate = candidate[np.sort(keep)]
            new_boundary, new_nm, new_euler, new_components = topology(candidate)
            mapped_boundary = np.sort(v2c[boundary], axis=1).tolist()
            new_area = area(c_pts, candidate)
            if (not new_nm and new_euler == euler and new_components == components
                and sorted(mapped_boundary) == sorted(new_boundary.tolist())
                and (orig_area <= 1e-6 or abs(new_area - orig_area) <= 0.1 * orig_area)
                and len(candidate) < len(best[1])):
                best = (c_pts, candidate)
                if len(candidate) <= target_tris * 1.4:
                    break
        cell *= 1.45
    # Topology and total area alone can preserve a lobe while flattening
    # important curvature. Check both directions against the observed
    # source region before producing a reduced reference for delivery.
    if max_sampled_deviation_mm is not None and len(best[1])<len(tris):
        try:
            from ..export.step_audit import _sample_surface,_surface_distances
            def compact(v,t):
                ids,inv=np.unique(t.ravel(),return_inverse=True)
                return v[ids],inv.reshape(-1,3)
            sv,sf=compact(verts,tris);rv,rf=compact(*best)
            fwd=_surface_distances(_sample_surface(sv,sf,count=192),rv,rf)
            rev=_surface_distances(_sample_surface(rv,rf,count=192),sv,sf)
            worst=max(float(fwd.max()),float(rev.max()))
            if not np.isfinite(worst) or worst>max_sampled_deviation_mm:
                return verts,tris
        except Exception:
            return verts,tris
    # If no safe reduction exists, preserve the original mesh, not a perforated
    # sample. Callers may refuse an excessive reference export explicitly.
    return best


def _try_build_bilinear_quad_face(
    region: FaceRegion,
    mesh: MeshData,
    refined_verts: np.ndarray,
) -> list[TopoDS_Shape] | None:
    """Reconstruct a 2-triangle non-coplanar (warped) quad as a single exact smooth bilinear CAD face
    via BRepFill.Face(edge_a, edge_b), eliminating diagonal crease & halving face count."""
    if len(region.face_indices) != 2 or len(region.boundary_loops) != 1:
        return None
    loop = region.boundary_loops[0]
    if len(loop) != 4:
        return None
    pts = np.asarray(refined_verts[loop], dtype=np.float64)
    # Check non-degenerate edges
    for k in range(4):
        if float(np.linalg.norm(pts[(k + 1) % 4] - pts[k])) < 1e-4:
            return None
    try:
        from OCP.BRepFill import BRepFill
        e1 = BRepBuilderAPI_MakeEdge(_to_pnt(pts[0]), _to_pnt(pts[1])).Edge()
        e2 = BRepBuilderAPI_MakeEdge(_to_pnt(pts[3]), _to_pnt(pts[2])).Edge()
        face = BRepFill.Face_s(e1, e2) if hasattr(BRepFill, "Face_s") else BRepFill.Face(e1, e2)
        if face is None or (hasattr(face, "IsNull") and face.IsNull()):
            return None
        sff = ShapeFix_Face(face)
        sff.FixOrientation()
        sff.Perform()
        face = sff.Face()
        if face is None or (hasattr(face, "IsNull") and face.IsNull()):
            return None
        if not BRepCheck_Analyzer(face).IsValid():
            return None
        return [face]
    except Exception:
        return None


def _try_build_ruled_ribbon_faces(
    region: FaceRegion,
    mesh: MeshData,
    refined_verts: np.ndarray,
) -> list[TopoDS_Shape] | None:
    """Reconstruct a 4-corner curved/helical quad-strip ribbon (e.g. spiral stair stringer,
    bent sheet-metal flange, curved channel) as a single smooth CAD Ruled BSpline Surface."""
    if len(region.boundary_loops) != 1 or len(region.face_indices) < 12:
        return None
    loop = region.boundary_loops[0]
    n = len(loop)
    if n < 14:
        return None

    pts = np.asarray(refined_verts[loop], dtype=np.float64)
    diffs = np.roll(pts, -1, axis=0) - pts
    lens = np.linalg.norm(diffs, axis=1)
    if float(lens.min()) < 1e-6:
        return None
    dirs = diffs / lens[:, None]
    prev_dirs = np.roll(dirs, 1, axis=0)
    angles = np.rad2deg(np.arccos(np.clip(np.sum(prev_dirs * dirs, axis=1), -1.0, 1.0)))

    # Identify 4 ribbon corners adaptively (handles 90-deg square ends AND beveled/mitered ends)
    corners = np.where(angles > 45.0)[0]
    if len(corners) != 4:
        corners = np.where(angles > 25.0)[0]
    if len(corners) != 4:
        # Pick top-4 sharpest non-adjacent turning vertices (>18 deg)
        order = np.argsort(-angles)
        picked: list[int] = []
        for idx_c in order:
            if angles[idx_c] < 18.0:
                break
            if all(min(abs(int(idx_c) - p_c), n - abs(int(idx_c) - p_c)) >= 1 for p_c in picked):
                picked.append(int(idx_c))
            if len(picked) == 4:
                break
        if len(picked) != 4:
            return None
        corners = np.array(sorted(picked), dtype=np.int64)

    # Extract the 4 boundary chains between consecutive corners
    chains: list[np.ndarray] = []
    chain_lens: list[float] = []
    for k in range(4):
        i0 = int(corners[k])
        i1 = int(corners[(k + 1) % 4])
        if i1 > i0:
            idxs = list(range(i0, i1 + 1))
        else:
            idxs = list(range(i0, n)) + list(range(0, i1 + 1))
        c_pts = pts[idxs]
        c_len = float(np.linalg.norm(np.diff(c_pts, axis=0), axis=1).sum())
        chains.append(c_pts)
        chain_lens.append(c_len)

    # Opposite pair (0, 2) vs (1, 3): one pair must be the long rails (len >= 5 pts each)
    # and the other pair the short end-caps.
    pair02_len = chain_lens[0] + chain_lens[2]
    pair13_len = chain_lens[1] + chain_lens[3]
    if pair02_len >= pair13_len:
        rail_a, rail_b = chains[0], chains[2][::-1]
        cap_len = 0.5 * (chain_lens[1] + chain_lens[3])
        rail_len = 0.5 * pair02_len
    else:
        rail_a, rail_b = chains[1], chains[3][::-1]
        cap_len = 0.5 * (chain_lens[0] + chain_lens[2])
        rail_len = 0.5 * pair13_len

    if len(rail_a) < 6 or len(rail_b) < 6 or rail_len < max(cap_len * 3.0, 10.0):
        return None

    # Ensure rail_a and rail_b run in the same direction (no bowtie twist)
    d_same = float(np.linalg.norm(rail_a[0] - rail_b[0]) + np.linalg.norm(rail_a[-1] - rail_b[-1]))
    d_flip = float(np.linalg.norm(rail_a[0] - rail_b[-1]) + np.linalg.norm(rail_a[-1] - rail_b[0]))
    if d_flip < d_same:
        rail_b = rail_b[::-1]

    try:
        from OCP.GeomAPI import GeomAPI_PointsToBSpline
        from OCP.BRepFill import BRepFill
        try:
            from OCP.TColgp import TColgp_Array1OfPnt as _Arr1Pnt
        except ImportError:
            from OCP.collections import Array1_gp_Pnt as _Arr1Pnt

        def _make_bspline_edge(arr: np.ndarray):
            dedup = [arr[0]]
            for pt in arr[1:]:
                if float(np.linalg.norm(pt - dedup[-1])) > 1e-4:
                    dedup.append(pt)
            if len(dedup) < 3:
                return None
            arr = np.asarray(dedup, dtype=np.float64)
            if len(arr) > 60:
                idx = np.unique(np.round(np.linspace(0, len(arr) - 1, 60)).astype(int))
                arr = arr[idx]
            a1 = _Arr1Pnt(1, len(arr))
            for ii, pt in enumerate(arr, start=1):
                a1.SetValue(ii, gp_Pnt(float(pt[0]), float(pt[1]), float(pt[2])))
            deg_max = min(5, max(2, len(arr) - 1))
            approx = GeomAPI_PointsToBSpline(a1, 2, deg_max)
            if not approx.IsDone():
                return None
            crv = approx.Curve()
            if crv is None or (hasattr(crv, "IsNull") and crv.IsNull()):
                return None
            me = BRepBuilderAPI_MakeEdge(crv)
            return me.Edge() if me.IsDone() else None

        edge_a = _make_bspline_edge(rail_a)
        edge_b = _make_bspline_edge(rail_b)
        if edge_a is None or edge_b is None:
            return None

        face = BRepFill.Face_s(edge_a, edge_b) if hasattr(BRepFill, "Face_s") else BRepFill.Face(edge_a, edge_b)
        if face is None or (hasattr(face, "IsNull") and face.IsNull()):
            return None
        sff = ShapeFix_Face(face)
        sff.FixOrientation()
        sff.Perform()
        face = sff.Face()
        if face is None or (hasattr(face, "IsNull") and face.IsNull()):
            return None

        reg_pts = refined_verts[np.unique(mesh.faces[region.face_indices].ravel())]
        reg_diag = float(np.linalg.norm(reg_pts.max(axis=0) - reg_pts.min(axis=0)))
        if not BRepCheck_Analyzer(face).IsValid():
            return None
        if not _face_within_region_bbox(face, reg_pts, margin=max(20.0, reg_diag * 0.15)):
            return None
        return [face]
    except Exception:
        return None


def _try_build_4sided_loft_face(
    region: FaceRegion,
    mesh: MeshData,
    refined_verts: np.ndarray,
) -> list[TopoDS_Shape] | None:
    """V8.7: Reconstruct a 1-loop 4-sided lofted/transition shell (e.g. half of a square-to-round
    transition loft like 14_变截面放样过渡接头) by splitting its boundary loop at the 4 sharpest
    corners and building a smooth ruled/ThruSections B-Spline surface between opposite curves."""
    if len(region.boundary_loops) != 1 or len(region.face_indices) < 24:
        return None
    loop = region.boundary_loops[0]
    n = len(loop)
    if n < 12:
        return None
    pts = refined_verts[loop]
    p_prev = np.roll(pts, 1, axis=0)
    p_next = np.roll(pts, -1, axis=0)
    v1 = pts - p_prev
    v2 = p_next - pts
    n1 = np.linalg.norm(v1, axis=1) + 1e-12
    n2 = np.linalg.norm(v2, axis=1) + 1e-12
    turns = np.arccos(np.clip(np.sum(v1 * v2, axis=1) / (n1 * n2), -1.0, 1.0))

    # Pick top 4 well-separated sharp corners (> 40 deg)
    cand = np.argsort(-turns)
    corners: list[int] = []
    for idx in cand:
        if turns[idx] < np.deg2rad(40.0):
            break
        if int(idx) not in corners:
            corners.append(int(idx))
            if len(corners) == 4:
                break
    if len(corners) != 4:
        return None
    corners.sort()

    chains = []
    for k in range(4):
        i0, i1 = corners[k], corners[(k + 1) % 4]
        idxs = list(range(i0, i1 + 1)) if i1 > i0 else list(range(i0, n)) + list(range(0, i1 + 1))
        chains.append(pts[idxs])

    try:
        from OCP.GeomAPI import GeomAPI_PointsToBSpline
        from OCP.GeomAbs import GeomAbs_C2
        from OCP.BRepFill import BRepFill
        from OCP.BRepGProp import BRepGProp as _BGP_L4
        from OCP.GProp import GProp_GProps as _GP_L4
        try:
            from OCP.TColgp import TColgp_Array1OfPnt as _Arr1Pnt
        except ImportError:
            from OCP.collections import Array1_gp_Pnt as _Arr1Pnt

        def _make_bs_edge(arr: np.ndarray):
            dedup = [arr[0]]
            for pt in arr[1:]:
                if float(np.linalg.norm(pt - dedup[-1])) > 1e-4:
                    dedup.append(pt)
            if len(dedup) < 2:
                return None
            if len(dedup) == 2:
                mk_e = BRepBuilderAPI_MakeEdge(_to_pnt(dedup[0]), _to_pnt(dedup[1]))
                return mk_e.Edge() if mk_e.IsDone() else None
            a1 = _Arr1Pnt(1, len(dedup))
            for ii, pt in enumerate(dedup, start=1):
                a1.SetValue(ii, _to_pnt(pt))
            deg_min = 1 if len(dedup) < 4 else 2
            deg_max = min(5, max(deg_min, len(dedup) - 1))
            approx = GeomAPI_PointsToBSpline(a1, deg_min, deg_max, GeomAbs_C2, 0.05)
            if not approx.IsDone():
                return None
            crv = approx.Curve()
            if crv is None or (hasattr(crv, "IsNull") and crv.IsNull()):
                return None
            mk_e = BRepBuilderAPI_MakeEdge(crv)
            return mk_e.Edge() if mk_e.IsDone() else None

        reg_pts = refined_verts[np.unique(mesh.faces[region.face_indices].ravel())]
        reg_diag = float(np.linalg.norm(reg_pts.max(axis=0) - reg_pts.min(axis=0)))
        best_face = None
        best_err = 0.06  # strict 6% area gate

        for (ca, cb) in ((chains[0], chains[2]), (chains[1], chains[3])):
            if len(ca) < 3 and len(cb) < 3:
                continue
            d_same = float(np.linalg.norm(ca[0] - cb[0]) + np.linalg.norm(ca[-1] - cb[-1]))
            d_flip = float(np.linalg.norm(ca[0] - cb[-1]) + np.linalg.norm(ca[-1] - cb[0]))
            cb_use = cb[::-1] if d_flip < d_same else cb
            ea = _make_bs_edge(ca)
            eb = _make_bs_edge(cb_use)
            if ea is None or eb is None:
                continue
            fc = BRepFill.Face_s(ea, eb) if hasattr(BRepFill, "Face_s") else BRepFill.Face(ea, eb)
            if fc is None or (hasattr(fc, "IsNull") and fc.IsNull()):
                continue
            sff = ShapeFix_Face(fc)
            sff.FixOrientation()
            sff.Perform()
            fc = sff.Face()
            if fc is None or (hasattr(fc, "IsNull") and fc.IsNull()):
                continue
            if not BRepCheck_Analyzer(fc).IsValid():
                continue
            if not _face_within_region_bbox(fc, reg_pts, margin=max(15.0, reg_diag * 0.15)):
                continue
            gp_l = _GP_L4()
            _BGP_L4.SurfaceProperties_s(fc, gp_l)
            fa = abs(float(gp_l.Mass()))
            if region.area > 1e-3:
                rel_e = abs(fa - region.area) / region.area
                if rel_e < best_err:
                    best_err = rel_e
                    best_face = fc
        if best_face is not None:
            return [best_face]

        # V1.0: If ruled BRepFill failed (doubly-curved / S-profile loft panel), try 3-section smooth B-Spline loft
        from OCP.BRepOffsetAPI import BRepOffsetAPI_ThruSections as _TS4
        from OCP.TopAbs import TopAbs_FACE as _TF4
        for (ca, cb) in ((chains[0], chains[2]), (chains[1], chains[3])):
            if len(ca) < 3 or len(cb) < 3:
                continue
            d_same = float(np.linalg.norm(ca[0] - cb[0]) + np.linalg.norm(ca[-1] - cb[-1]))
            d_flip = float(np.linalg.norm(ca[0] - cb[-1]) + np.linalg.norm(ca[-1] - cb[0]))
            cb_use = cb[::-1] if d_flip < d_same else cb
            # Sample mid-section points nearest to the midpoint line between ca and cb_use
            n_mid_s = min(15, max(5, min(len(ca), len(cb_use))))
            ia = np.linspace(0, len(ca) - 1, n_mid_s).astype(int)
            ib = np.linspace(0, len(cb_use) - 1, n_mid_s).astype(int)
            mid_targets = 0.5 * (ca[ia] + cb_use[ib])
            mid_pts = []
            for mt in mid_targets:
                d2 = np.sum((reg_pts - mt) ** 2, axis=1)
                mid_pts.append(reg_pts[int(np.argmin(d2))])
            ea = _make_bs_edge(ca)
            em = _make_bs_edge(np.asarray(mid_pts, dtype=np.float64))
            eb = _make_bs_edge(cb_use)
            if ea is None or em is None or eb is None:
                continue
            wa = BRepBuilderAPI_MakeWire(ea)
            wm = BRepBuilderAPI_MakeWire(em)
            wb = BRepBuilderAPI_MakeWire(eb)
            if not (wa.IsDone() and wm.IsDone() and wb.IsDone()):
                continue
            ts = _TS4(False, False, 1e-3)
            ts.CheckCompatibility(True)
            ts.AddWire(wa.Wire())
            ts.AddWire(wm.Wire())
            ts.AddWire(wb.Wire())
            ts.Build()
            if not ts.IsDone():
                continue
            sh4 = ts.Shape()
            if sh4 is None or (hasattr(sh4, "IsNull") and sh4.IsNull()):
                continue
            e4 = TopExp_Explorer(sh4, _TF4)
            cand_faces = []
            tot_a = 0.0
            ok_all = True
            while e4.More():
                f4 = as_face(e4.Current())
                sff4 = ShapeFix_Face(f4)
                sff4.FixOrientation()
                sff4.Perform()
                f4 = sff4.Face()
                if f4 is None or (hasattr(f4, "IsNull") and f4.IsNull()) or not BRepCheck_Analyzer(f4).IsValid():
                    ok_all = False
                    break
                if not _face_within_region_bbox(f4, reg_pts, margin=max(15.0, reg_diag * 0.18)):
                    ok_all = False
                    break
                gp4 = _GP_L4()
                _BGP_L4.SurfaceProperties_s(f4, gp4)
                tot_a += abs(float(gp4.Mass()))
                cand_faces.append(f4)
                e4.Next()
            if ok_all and cand_faces and (region.area <= 1e-3 or abs(tot_a - region.area) / region.area <= 0.10):
                return cand_faces
        return None
    except Exception:
        return None


def _try_build_multi_section_loft_faces(
    region: FaceRegion,
    mesh: MeshData,
    refined_verts: np.ndarray,
    n_sections: int = 7,
) -> list[TopoDS_Shape] | None:
    """V1.0: Smooth multi-section B-Spline loft reconstructor for 2-loop variable-section lofts
    (square-to-round transitions, oval-to-circle ducts, S-curve reducers, twisted/irregular lofts).

    Slices the region axially between its 2 boundary loops, aligns every cross-section ring to a
    consistent reference angle to prevent twisting, preserves sharp corners (>38 deg) while fitting
    smooth B-Spline curves to curved segments, and lofts via BRepOffsetAPI_ThruSections.
    """
    if len(region.boundary_loops) != 2 or len(region.face_indices) < 32:
        return None
    lp0, lp1 = region.boundary_loops[0], region.boundary_loops[1]
    if len(lp0) < 8 or len(lp1) < 8:
        return None

    pts0 = refined_verts[lp0]
    pts1 = refined_verts[lp1]
    c0 = pts0.mean(axis=0)
    c1 = pts1.mean(axis=0)
    axis_vec = c1 - c0
    span = float(np.linalg.norm(axis_vec))
    if span < 1e-2:
        return None
    axis = axis_vec / span

    # Build orthonormal frame (u_dir, v_dir, axis)
    ref = np.array([1.0, 0.0, 0.0]) if abs(axis[0]) < 0.85 else np.array([0.0, 1.0, 0.0])
    u_dir = np.cross(axis, ref)
    u_dir /= float(np.linalg.norm(u_dir)) + 1e-12
    v_dir = np.cross(axis, u_dir)

    reg_vids = np.unique(mesh.faces[region.face_indices].ravel())
    reg_pts = refined_verts[reg_vids]
    reg_diag = float(np.linalg.norm(reg_pts.max(axis=0) - reg_pts.min(axis=0)))
    proj = (reg_pts - c0) @ axis

    def _order_and_resample_ring(
        ring_pts: np.ndarray, n_out: int = 40, ang_offset: float = 0.0
    ) -> np.ndarray | None:
        if len(ring_pts) < 6:
            return None
        rc = ring_pts.mean(axis=0)
        rel = ring_pts - rc
        ang = np.arctan2(rel @ v_dir, rel @ u_dir)
        order = np.argsort(ang)
        ang_s = ang[order]
        pts_s = ring_pts[order]
        # Resample uniformly in angle starting at -pi + ang_offset (wrapped to [-pi, pi))
        target_ang = ((np.linspace(-np.pi, np.pi, n_out, endpoint=False) + ang_offset + np.pi) % (2.0 * np.pi)) - np.pi
        # Pad ends for periodicity
        ang_ext = np.concatenate([ang_s - 2.0 * np.pi, ang_s, ang_s + 2.0 * np.pi])
        pts_ext = np.vstack([pts_s, pts_s, pts_s])
        # Deduplicate strictly increasing angles
        keep = np.concatenate([[True], np.diff(ang_ext) > 1e-5])
        ang_ext = ang_ext[keep]
        pts_ext = pts_ext[keep]
        if len(ang_ext) < 6:
            return None
        out = np.column_stack([
            np.interp(target_ang, ang_ext, pts_ext[:, 0]),
            np.interp(target_ang, ang_ext, pts_ext[:, 1]),
            np.interp(target_ang, ang_ext, pts_ext[:, 2]),
        ])
        return out

    def _ring_principal_angle(ring_pts: np.ndarray) -> float | None:
        if len(ring_pts) < 6:
            return None
        rel = ring_pts - ring_pts.mean(axis=0)
        xy = np.column_stack([rel @ u_dir, rel @ v_dir])
        cov = xy.T @ xy
        vals, vecs = np.linalg.eigh(cov)
        if vals[1] <= vals[0] * 1.08 or vals[1] < 1e-8:
            return None
        v = vecs[:, 1]
        return float(np.arctan2(v[1], v[0]))

    # Precompute region triangle vertices and axial projections for exact plane-triangle slicing
    tri_idx = mesh.faces[region.face_indices]
    tri_p = refined_verts[tri_idx]  # (F, 3, 3)
    tri_h = np.einsum("fki,i->fk", tri_p - c0[None, None, :], axis)  # (F, 3)
    tri_h_min = tri_h.min(axis=1)
    tri_h_max = tri_h.max(axis=1)
    tri_h_span_ok = (tri_h_max - tri_h_min) > 1e-9
    edges_pair = ((0, 1), (1, 2), (2, 0))

    def _slice_plane_exact(tk: float) -> np.ndarray | None:
        # Intersect all region triangles with plane (p - c0) . axis == tk
        hit = (tri_h_min <= tk) & (tri_h_max >= tk) & tri_h_span_ok
        if not np.any(hit):
            return None
        tp = tri_p[hit]
        th = tri_h[hit]
        pts_chunks = []
        for i0, i1 in edges_pair:
            h0 = th[:, i0]
            h1 = th[:, i1]
            cross = ((h0 <= tk) & (h1 > tk)) | ((h1 <= tk) & (h0 > tk))
            if np.any(cross):
                dh = h1[cross] - h0[cross]
                w = ((tk - h0[cross]) / dh)[:, None]
                pts_chunks.append(tp[cross, i0] + w * (tp[cross, i1] - tp[cross, i0]))
        if not pts_chunks:
            return None
        return np.vstack(pts_chunks)

    # Collect raw cross-section rings from t=0 to t=1
    raw_sections: list[np.ndarray] = [pts0]
    n_mid = max(2, int(n_sections) - 2)
    band_half = span / (2.0 * (n_mid + 1)) * 0.35
    for k in range(1, n_mid + 1):
        tk = (k / (n_mid + 1)) * span
        slice_pts = _slice_plane_exact(tk)
        if slice_pts is None or len(slice_pts) < 8:
            mask = np.abs(proj - tk) <= band_half
            if int(mask.sum()) < 8:
                continue
            slice_pts = reg_pts[mask]
        raw_sections.append(slice_pts)
    raw_sections.append(pts1)

    # Continuous 2D PCA principal-axis unwrapping for twisted lofts (aligns rulings with helical twist)
    p_angs = [_ring_principal_angle(sec) for sec in raw_sections]
    use_phase_align = False
    cum_offs = [0.0] * len(raw_sections)
    if all(a is not None for a in p_angs) and len(p_angs) >= 3:
        offs = [0.0]
        for idx_s in range(1, len(p_angs)):
            da = float(p_angs[idx_s]) - float(p_angs[idx_s - 1])
            da = ((da + 0.5 * np.pi) % np.pi) - 0.5 * np.pi
            offs.append(offs[-1] + da)
        if abs(float(np.rad2deg(offs[-1]))) >= 12.0:
            use_phase_align = True
            cum_offs = offs

    rings: list[np.ndarray] = []
    for sec_pts, ang_off in zip(raw_sections, cum_offs):
        rk = _order_and_resample_ring(sec_pts, n_out=40, ang_offset=ang_off if use_phase_align else 0.0)
        if rk is None:
            return None
        rings.append(rk)

    if len(rings) < 3:
        return None

    try:
        from OCP.BRepOffsetAPI import BRepOffsetAPI_ThruSections
        from OCP.GeomAPI import GeomAPI_PointsToBSpline
        from OCP.GeomAbs import GeomAbs_C2
        from OCP.BRepGProp import BRepGProp as _BGP_ML
        from OCP.GProp import GProp_GProps as _GP_ML
        from OCP.TopAbs import TopAbs_FACE as _TF_ML
        try:
            from OCP.TColgp import TColgp_Array1OfPnt as _Arr1PntML
        except ImportError:
            from OCP.collections import Array1_gp_Pnt as _Arr1PntML

        def _make_closed_wire(ring: np.ndarray):
            # Uniform 1-edge closed B-Spline wire across ALL rings so BRepOffsetAPI_ThruSections
            # never encounters mismatched edge-count wire compatibility faults (0xC0000005).
            diffs = np.linalg.norm(np.diff(ring, axis=0), axis=1)
            keep = np.empty(len(ring), dtype=bool)
            keep[0] = True
            keep[1:] = diffs > 1e-4
            dedup = ring[keep]
            if len(dedup) < 6:
                return None
            closed_pts = np.vstack([dedup, dedup[0:1]])
            a1 = _Arr1PntML(1, len(closed_pts))
            for ii, pt in enumerate(closed_pts, start=1):
                a1.SetValue(ii, _to_pnt(pt))
            ap = GeomAPI_PointsToBSpline(a1, 1, 3, GeomAbs_C2, 0.05)
            if not ap.IsDone() or ap.Curve() is None or (hasattr(ap.Curve(), 'IsNull') and ap.Curve().IsNull()):
                return None
            me = BRepBuilderAPI_MakeEdge(ap.Curve())
            if not me.IsDone():
                return None
            wb = BRepBuilderAPI_MakeWire(me.Edge())
            return wb.Wire() if wb.IsDone() else None

        wires = []
        for r in rings:
            w = _make_closed_wire(r)
            if w is None or (hasattr(w, "IsNull") and w.IsNull()):
                return None
            wires.append(w)

        loft = BRepOffsetAPI_ThruSections(False, False, 1e-3)
        loft.CheckCompatibility(not use_phase_align)
        for w in wires:
            loft.AddWire(w)
        loft.Build()
        if not loft.IsDone():
            return None
        sh = loft.Shape()
        if sh is None or (hasattr(sh, "IsNull") and sh.IsNull()):
            return None

        out_faces: list[TopoDS_Shape] = []
        total_area = 0.0
        exp = TopExp_Explorer(sh, _TF_ML)
        while exp.More():
            fc = as_face(exp.Current())
            sff = ShapeFix_Face(fc)
            sff.FixOrientation()
            sff.Perform()
            fc = sff.Face()
            if fc is None or (hasattr(fc, "IsNull") and fc.IsNull()) or not BRepCheck_Analyzer(fc).IsValid():
                return None
            if not _face_within_region_bbox(fc, reg_pts, margin=max(25.0, reg_diag * 0.45)):
                return None
            gp_l = _GP_ML()
            _BGP_ML.SurfaceProperties_s(fc, gp_l)
            total_area += abs(float(gp_l.Mass()))
            out_faces.append(fc)
            exp.Next()

        if not out_faces:
            return None
        if region.area > 1e-3 and abs(total_area - region.area) / region.area > 0.10:
            return None
        return out_faces
    except Exception:
        return None


def _try_build_revolved_faces(
    region: FaceRegion,
    mesh: MeshData,
    refined_verts: np.ndarray,
) -> list[TopoDS_Shape] | None:
    """Reconstruct a general axisymmetric surface of revolution (旋转体, e.g. bell nozzle,
    curved reducer, torispherical head) via BRepPrimAPI_MakeRevol."""
    if len(region.boundary_loops) != 2 or len(region.face_indices) < 24:
        return None
    loop0 = refined_verts[region.boundary_loops[0]]
    loop1 = refined_verts[region.boundary_loops[1]]
    if len(loop0) < 8 or len(loop1) < 8:
        return None

    c0 = loop0.mean(axis=0)
    c1 = loop1.mean(axis=0)
    axis_vec = c1 - c0
    axis_len = float(np.linalg.norm(axis_vec))
    if axis_len < 1.0:
        return None
    axis = axis_vec / axis_len

    # Verify both boundary loops are circular and coaxial with `axis`
    for lp, c in ((loop0, c0), (loop1, c1)):
        rel = lp - c
        h_spread = float(np.std(rel @ axis))
        rad_vecs = rel - np.outer(rel @ axis, axis)
        rads = np.linalg.norm(rad_vecs, axis=1)
        r_mean = float(rads.mean())
        if r_mean < 1.0 or h_spread > max(0.5, r_mean * 0.05) or float(np.std(rads)) / r_mean > 0.04:
            return None

    # Project all region vertices into (h, r) meridional coordinates & check axisymmetry
    v_idx = np.unique(mesh.faces[region.face_indices].ravel())
    pts = np.asarray(refined_verts[v_idx], dtype=np.float64)
    rel = pts - c0
    h = rel @ axis
    rad_vecs = rel - np.outer(h, axis)
    r = np.linalg.norm(rad_vecs, axis=1)

    # Group vertices by height h (quantized to 0.5% of axis_len) so each discrete ring stays separate,
    # then verify axisymmetry within each ring AND build the exact (h, r) meridional profile.
    h_min, h_max = float(h.min()), float(h.max())
    h_span = max(h_max - h_min, 1e-6)
    h_quant = np.round((h - h_min) / (h_span * 0.015)).astype(np.int64)
    uniq_q = np.unique(h_quant)
    profile_hr = []
    if len(uniq_q) >= 4:
        for q in uniq_q:
            mask = h_quant == q
            if np.sum(mask) < 6:
                continue
            rb = r[mask]
            hb = h[mask]
            r_m = float(rb.mean())
            if float(np.std(rb)) / max(r_m, 1e-6) > 0.035:
                return None  # Not axisymmetric!
            profile_hr.append((float(hb.mean()), r_m))
    if len(profile_hr) < 4:
        return None
    profile_hr.sort(key=lambda pair: pair[0])

    # Snap exact endpoints from loop0 and loop1
    r0_exact = float(np.linalg.norm((loop0 - c0) - np.outer((loop0 - c0) @ axis, axis), axis=1).mean())
    r1_exact = float(np.linalg.norm((loop1 - c1) - np.outer((loop1 - c1) @ axis, axis), axis=1).mean())
    profile_hr[0] = (0.0, r0_exact)
    profile_hr[-1] = (axis_len, r1_exact)

    try:
        from OCP.GeomAPI import GeomAPI_PointsToBSpline
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeRevol
        from OCP.gp import gp_Ax1
        try:
            from OCP.TColgp import TColgp_Array1OfPnt as _Arr1Pnt
        except ImportError:
            from OCP.collections import Array1_gp_Pnt as _Arr1Pnt

        x_ax, _, z_ax = _orthonormal_axes(axis)
        a1 = _Arr1Pnt(1, len(profile_hr))
        for ii, (hv, rv) in enumerate(profile_hr, start=1):
            p3 = c0 + hv * z_ax + rv * x_ax
            a1.SetValue(ii, gp_Pnt(float(p3[0]), float(p3[1]), float(p3[2])))
        approx = GeomAPI_PointsToBSpline(a1, 2, 5)
        if not approx.IsDone():
            return None
        prof_edge = BRepBuilderAPI_MakeEdge(approx.Curve()).Edge()
        ax1 = gp_Ax1(_to_pnt(c0), _to_dir(z_ax))
        rev_shape = BRepPrimAPI_MakeRevol(prof_edge, ax1, 2.0 * np.pi).Shape()

        out_faces: list[TopoDS_Shape] = []
        exp = TopExp_Explorer(rev_shape, _TOPABS_FACE)
        while exp.More():
            f = as_face(exp.Current())
            sff = ShapeFix_Face(f)
            sff.FixOrientation()
            sff.Perform()
            f = sff.Face()
            if BRepCheck_Analyzer(f).IsValid():
                out_faces.append(f)
            exp.Next()
        return out_faces if out_faces else None
    except Exception:
        return None


def _try_build_extrusion_faces(
    region: FaceRegion,
    mesh: MeshData,
    refined_verts: np.ndarray,
) -> list[TopoDS_Shape] | None:
    """Detect general extruded profiles (拉伸: curved ribs, channels, brackets) where all face normals
    are perpendicular to a single extrusion direction, and rebuild via BRepPrimAPI_MakePrism."""
    if len(region.boundary_loops) != 2 or len(region.face_indices) < 8:
        return None
    normals = mesh.face_normals[region.face_indices]
    areas = mesh.face_areas[region.face_indices]
    w = areas / (float(areas.sum()) + 1e-12)
    cov = (normals * w[:, None]).T @ normals
    eigvals, eigvecs = np.linalg.eigh(cov)
    ext_dir = eigvecs[:, 0]
    ext_dir = ext_dir / (float(np.linalg.norm(ext_dir)) + 1e-12)
    # Every face normal must be nearly perpendicular to ext_dir (<= 4 deg deviation)
    if float(np.max(np.abs(normals @ ext_dir))) > 0.07:
        return None

    lp0, lp1 = region.boundary_loops[0], region.boundary_loops[1]
    pts0, pts1 = refined_verts[lp0], refined_verts[lp1]
    z0 = pts0 @ ext_dir
    z1 = pts1 @ ext_dir
    # Both end loops must lie on planes perpendicular to ext_dir
    if float(z0.max() - z0.min()) > 0.5 or float(z1.max() - z1.min()) > 0.5:
        return None
    h = float(z1.mean() - z0.mean())
    if abs(h) < 0.5:
        return None
    if h < 0:
        ext_dir = -ext_dir
        h = -h

    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakePolygon
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.gp import gp_Vec
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopoDS import TopoDS

    poly = BRepBuilderAPI_MakePolygon()
    for p in pts0:
        poly.Add(_to_pnt(p))
    poly.Close()
    if not poly.IsDone():
        return None
    prism = BRepPrimAPI_MakePrism(poly.Wire(), gp_Vec(float(ext_dir[0] * h), float(ext_dir[1] * h), float(ext_dir[2] * h)))
    prism.Build()
    if not prism.IsDone():
        return None

    reg_pts = refined_verts[np.unique(mesh.faces[region.face_indices].ravel())]
    reg_diag = float(np.linalg.norm(reg_pts.max(axis=0) - reg_pts.min(axis=0)))
    out_faces: list[TopoDS_Shape] = []
    exp = TopExp_Explorer(prism.Shape(), TopAbs_FACE)
    while exp.More():
        f = as_face(exp.Current())
        sff = ShapeFix_Face(f)
        sff.FixOrientation()
        sff.Perform()
        f = sff.Face()
        if BRepCheck_Analyzer(f).IsValid() and _face_within_region_bbox(f, reg_pts, margin=max(10.0, reg_diag * 0.15)):
            out_faces.append(f)
        exp.Next()
    return out_faces if out_faces else None


def _try_build_swept_pipe_faces(
    region: FaceRegion,
    mesh: MeshData,
    refined_verts: np.ndarray,
) -> list[TopoDS_Shape] | None:
    """Detect & reconstruct 3D Swept Pipes/Elbows (扫掠: 45°/90° short-radius elbows + helical handrails)
    AND Variable-Radius Lofted Transitions/Reducers (放样) via BFS ring-marching + BRepOffsetAPI_ThruSections."""
    if len(region.boundary_loops) != 2 or len(region.face_indices) < 24:
        return None
    from collections import defaultdict, deque

    tris = mesh.faces[region.face_indices]
    adj: dict[int, set[int]] = defaultdict(set)
    for a, b, c in tris:
        ia, ib, ic = int(a), int(b), int(c)
        adj[ia].add(ib); adj[ia].add(ic)
        adj[ib].add(ia); adj[ib].add(ic)
        adj[ic].add(ia); adj[ic].add(ib)

    start_ring = [int(v) for v in region.boundary_loops[0]]
    if len(start_ring) < 4:
        return None
    dist = {v: 0 for v in start_ring}
    q = deque(start_ring)
    while q:
        u = q.popleft()
        d = dist[u]
        for w in adj[u]:
            if w not in dist:
                dist[w] = d + 1
                q.append(w)

    rings: dict[int, list[int]] = defaultdict(list)
    for v, d in dist.items():
        rings[d].append(v)
    max_d = max(rings.keys()) if rings else 0
    if 1 <= max_d <= 3:
        # V8.7: 2-loop closed chamfer / bevel / ruled transition ribbon (e.g. 45° chamfer along a kidney slot
        # or non-circular pocket where BFS depth between loop0 and loop1 is 1..3).
        try:
            from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge as _MkEdgeC2, BRepBuilderAPI_MakeWire as _MkWireC2
            from OCP.BRepOffsetAPI import BRepOffsetAPI_ThruSections
            from OCP.GeomAPI import GeomAPI_PointsToBSpline
            from OCP.BRepGProp import BRepGProp as _BGP_C2
            from OCP.GProp import GProp_GProps as _GP_C2
            try:
                from OCP.TColgp import TColgp_Array1OfPnt as _Arr1PntC2
            except ImportError:
                from OCP.collections import Array1_gp_Pnt as _Arr1PntC2

            lp0 = refined_verts[region.boundary_loops[0]]
            lp1 = refined_verts[region.boundary_loops[1]]
            if len(lp0) >= 6 and len(lp1) >= 6:
                def _resample_closed_loop(pts_in: np.ndarray, n_out: int = 48) -> np.ndarray:
                    closed = np.vstack([pts_in, pts_in[0:1]])
                    seg_l = np.linalg.norm(np.diff(closed, axis=0), axis=1)
                    cum = np.concatenate([[0.0], np.cumsum(seg_l)])
                    tot = float(cum[-1])
                    if tot < 1e-6:
                        return pts_in
                    s_new = np.linspace(0.0, tot, n_out, endpoint=False)
                    return np.column_stack([np.interp(s_new, cum, closed[:, ax]) for ax in range(3)])

                n_res = 48
                r0 = _resample_closed_loop(lp0, n_res)
                r1 = _resample_closed_loop(lp1, n_res)
                # Verify loops are roughly parallel / close (chamfer or short ruled band)
                best_d2 = float("inf")
                best_r1 = r1
                for cand in (r1, r1[::-1]):
                    for sh in range(n_res):
                        rolled = np.roll(cand, -sh, axis=0)
                        d2 = float(np.sum((r0 - rolled) ** 2))
                        if d2 < best_d2:
                            best_d2 = d2
                            best_r1 = rolled
                r1 = best_r1

                def _make_periodic_bspline_wire(arr_p: np.ndarray):
                    cl_p = np.vstack([arr_p, arr_p[0:1]])
                    a1_p = _Arr1PntC2(1, len(cl_p))
                    for kk, pt in enumerate(cl_p, start=1):
                        a1_p.SetValue(kk, _to_pnt(pt))
                    ap_p = GeomAPI_PointsToBSpline(a1_p, 2, 5)
                    if not ap_p.IsDone():
                        return None
                    mk_ed = _MkEdgeC2(ap_p.Curve())
                    if not mk_ed.IsDone():
                        return None
                    wb = _MkWireC2(mk_ed.Edge())
                    return wb.Wire() if wb.IsDone() else None

                w0 = _make_periodic_bspline_wire(r0)
                w1 = _make_periodic_bspline_wire(r1)
                if w0 is not None and w1 is not None:
                    loft_c = BRepOffsetAPI_ThruSections(False, True, 1e-3)
                    loft_c.CheckCompatibility(True)
                    loft_c.AddWire(w0)
                    loft_c.AddWire(w1)
                    loft_c.Build()
                    if loft_c.IsDone():
                        out_c: list[TopoDS_Shape] = []
                        tot_a = 0.0
                        from OCP.TopAbs import TopAbs_FACE as _TA_FACE_C2
                        from OCP.TopoDS import TopoDS as _TDS_C2
                        exp_c = TopExp_Explorer(loft_c.Shape(), _TA_FACE_C2)
                        while exp_c.More():
                            fc = _TDS_C2.Face_s(exp_c.Current()) if hasattr(_TDS_C2, 'Face_s') else _TDS_C2.Face(exp_c.Current())
                            sff = ShapeFix_Face(fc)
                            sff.FixOrientation()
                            sff.Perform()
                            fc = sff.Face()
                            if BRepCheck_Analyzer(fc).IsValid():
                                gp_c = _GP_C2()
                                _BGP_C2.SurfaceProperties_s(fc, gp_c)
                                tot_a += abs(float(gp_c.Mass()))
                                out_c.append(fc)
                            exp_c.Next()
                        if out_c and region.area > 1e-3 and abs(tot_a - region.area) / region.area <= 0.06:
                            return out_c
        except Exception:
            pass
        if max_d < 2:
            return None
    if max_d < 2:
        return None

    centers: list[np.ndarray] = []
    radii: list[float] = []
    ring_circularity: list[float] = []
    ring_keys: list[int] = []
    ring_pts_list: list[np.ndarray] = []
    for d in range(max_d + 1):
        vs = rings[d]
        if len(vs) < 4:
            continue
        pts = refined_verts[vs]
        c = pts.mean(axis=0)
        dists_r = np.linalg.norm(pts - c, axis=1)
        r_m = float(dists_r.mean())
        r_s = float(dists_r.std())
        centers.append(c)
        radii.append(r_m)
        ring_circularity.append(r_s / max(r_m, 1e-6))
        ring_keys.append(d)
        ring_pts_list.append(pts)

    if len(centers) < 3:
        return None
    c_arr = np.asarray(centers, dtype=np.float64)
    r_arr = np.asarray(radii, dtype=np.float64)
    circ_arr = np.asarray(ring_circularity, dtype=np.float64)

    keep = [0]
    for i in range(1, len(c_arr)):
        if float(np.linalg.norm(c_arr[i] - c_arr[keep[-1]])) > 1e-3:
            keep.append(i)
    c_arr = c_arr[keep]
    r_arr = r_arr[keep]
    circ_arr = circ_arr[keep]
    ring_keys = [ring_keys[i] for i in keep]
    ring_pts_list = [ring_pts_list[i] for i in keep]
    if len(c_arr) < 3:
        return None

    # V8.1: Re-evaluate cross-section circularity perpendicular to local centerline tangent
    # (fixes oblique BFS rings on ground helical compression springs and slanted pipe ends)
    n_c = len(c_arr)
    t_est = np.zeros_like(c_arr)
    t_est[0] = c_arr[1] - c_arr[0]
    t_est[-1] = c_arr[-1] - c_arr[-2]
    if n_c > 2:
        t_est[1:-1] = c_arr[2:] - c_arr[:-2]
    t_est /= np.maximum(np.linalg.norm(t_est, axis=1, keepdims=True), 1e-12)
    for i in range(n_c):
        ti = t_est[i]
        ref = np.array([0.0, 0.0, 1.0]) if abs(ti[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
        u = ref - float(np.dot(ref, ti)) * ti
        nu = float(np.linalg.norm(u))
        if nu < 1e-8:
            continue
        u = u / nu
        v = np.cross(ti, u)
        rel = ring_pts_list[i] - c_arr[i]
        x = rel @ u
        y = rel @ v
        if len(x) >= 4:
            M = np.column_stack([x, y, np.ones_like(x)])
            sol, *_ = np.linalg.lstsq(M, x * x + y * y, rcond=None)
            cx, cy = float(sol[0]) * 0.5, float(sol[1]) * 0.5
            r_fit = float(np.sqrt(max(float(sol[2]) + cx * cx + cy * cy, 1e-9)))
            d_fit = np.hypot(x - cx, y - cy)
            p_circ = float(np.std(d_fit) / max(r_fit, 1e-6))
            if p_circ < circ_arr[i] and 0.2 < r_fit < 5000.0:
                circ_arr[i] = p_circ
                r_arr[i] = r_fit

    path_len = float(np.linalg.norm(np.diff(c_arr, axis=0), axis=1).sum())
    # V8.2: Use interior rings + robust MAD CV so ground helical spring ends never inflate r_cv
    trim_k = max(1, len(r_arr) // 12) if len(r_arr) >= 16 else 0
    r_core = r_arr[trim_k : len(r_arr) - trim_k] if trim_k > 0 else r_arr
    r_med = float(np.median(r_core))
    r_mad = float(1.4826 * np.median(np.abs(r_core - r_med)))
    r_cv = min(float(np.std(r_core) / max(r_med, 1e-6)), r_mad / max(r_med, 1e-6))
    # Every ring must be reasonably circular (std/mean <= 0.18); supports BOTH constant-radius elbows/springs (扫掠)
    # and smooth variable-radius reducers/transitions (放样)!
    if r_med < 0.5 or path_len < r_med * 1.05:
        return None
    if float(np.median(circ_arr)) > 0.18:
        # Non-circular closed tubular sweep (e.g. bent rectangular/square tube, curved channel):
        # build ordered closed polygon wires per BFS ring and loft smoothly via ThruSections.
        if max_d < 2 or len(centers) < 3:
            return None
        try:
            from OCP.BRepOffsetAPI import BRepOffsetAPI_ThruSections
            n_st = len(centers)
            sample_idx = list(range(n_st)) if n_st <= 18 else np.unique(np.round(np.linspace(0, n_st - 1, 18)).astype(int)).tolist()
            # Collect ordered ring vertices per station using tangent frame angle sorting
            tangents_p = np.zeros_like(c_arr)
            tangents_p[0] = c_arr[1] - c_arr[0]
            tangents_p[-1] = c_arr[-1] - c_arr[-2]
            if n_st > 2:
                tangents_p[1:-1] = c_arr[2:] - c_arr[:-2]
            tangents_p /= np.maximum(np.linalg.norm(tangents_p, axis=1, keepdims=True), 1e-12)
            # Parallel-transport reference X axis along spine for consistent polygon seam alignment
            t0 = tangents_p[0]
            ref0 = np.array([1.0, 0.0, 0.0]) if abs(t0[0]) < 0.8 else np.array([0.0, 1.0, 0.0])
            x_ref = ref0 - float(np.dot(ref0, t0)) * t0
            x_ref /= max(float(np.linalg.norm(x_ref)), 1e-12)
            x_axes = [x_ref]
            for i in range(1, n_st):
                ti = tangents_p[i]
                xi = x_axes[-1] - float(np.dot(x_axes[-1], ti)) * ti
                nxi = float(np.linalg.norm(xi))
                x_axes.append(xi / nxi if nxi > 1e-8 else x_axes[-1])
            loft_p = BRepOffsetAPI_ThruSections(False, True, 1e-3)
            loft_p.CheckCompatibility(True)
            valid_wires = 0
            for idx_s in sample_idx:
                d_key = ring_keys[idx_s] if "ring_keys" in locals() else idx_s
                r_vids = rings.get(d_key, [])
                if len(r_vids) < 4:
                    continue
                r_pts = refined_verts[r_vids]
                ti = tangents_p[idx_s]
                xi = x_axes[idx_s]
                yi = np.cross(ti, xi)
                rel_p = r_pts - c_arr[idx_s]
                angs = np.arctan2(rel_p @ yi, rel_p @ xi)
                ord_pts = r_pts[np.argsort(angs)]
                # Simplify collinear points around polygon ring to get crisp corners
                wb = BRepBuilderAPI_MakeWire()
                m_p = len(ord_pts)
                added = 0
                for kk in range(m_p):
                    pa, pb = ord_pts[kk], ord_pts[(kk + 1) % m_p]
                    if float(np.linalg.norm(pb - pa)) > 1e-4:
                        wb.Add(BRepBuilderAPI_MakeEdge(_to_pnt(pa), _to_pnt(pb)).Edge())
                        added += 1
                if added >= 3 and wb.IsDone():
                    loft_p.AddWire(wb.Wire())
                    valid_wires += 1
            if valid_wires >= 3:
                loft_p.Build()
                if loft_p.IsDone():
                    sh_p = loft_p.Shape()
                    out_p: list[TopoDS_Shape] = []
                    exp_p = TopExp_Explorer(sh_p, _TOPABS_FACE)
                    while exp_p.More():
                        fp_face = _to_face(exp_p.Current())
                        sff = ShapeFix_Face(fp_face)
                        sff.FixOrientation()
                        sff.Perform()
                        fp_face = sff.Face()
                        if BRepCheck_Analyzer(fp_face).IsValid():
                            out_p.append(fp_face)
                        exp_p.Next()
                    if out_p:
                        return out_p
        except Exception:
            pass
        return None
    is_constant_pipe = r_cv <= 0.10
    if not is_constant_pipe and r_cv > 0.55:
        return None

    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeWire
    from OCP.BRepOffsetAPI import BRepOffsetAPI_ThruSections
    from OCP.gp import gp_Ax2, gp_Circ
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopoDS import TopoDS

    n_pts = len(c_arr)
    # V8.1: For long constant-radius helical coils / multi-turn pipes (n_pts > 48),
    # use true BRepOffsetAPI_MakePipeShell along a smooth BSpline centerline spine
    # instead of downsampling to 48 stations (which breaks multi-turn helices).
    if is_constant_pipe and n_pts > 48:
        try:
            from OCP.BRepOffsetAPI import BRepOffsetAPI_MakePipe
            from OCP.GeomAPI import GeomAPI_PointsToBSpline
            from OCP.GeomAbs import GeomAbs_C2
            from OCP.gp import gp_Pnt as _gp_Pnt, gp_Vec as _gp_Vec
            try:
                from OCP.TColgp import TColgp_Array1OfPnt
            except ImportError:
                from OCP.collections import Array1_gp_Pnt as TColgp_Array1OfPnt

            from OCP.BRepGProp import BRepGProp as _BGP_H
            from OCP.GProp import GProp_GProps as _GP_H
            for n_sp_cand, tol_mul in ((min(n_pts, 120), 0.06), (min(n_pts, 90), 0.08), (min(n_pts, 64), 0.10)):
                sp_idx = np.unique(np.linspace(0, n_pts - 1, n_sp_cand, dtype=int))
                sp_pts = c_arr[sp_idx]
                arr_sp = TColgp_Array1OfPnt(1, len(sp_pts))
                for k_sp, p_sp in enumerate(sp_pts, start=1):
                    arr_sp.SetValue(k_sp, _to_pnt(p_sp))
                bs_builder = GeomAPI_PointsToBSpline(arr_sp, 3, 8, GeomAbs_C2, max(0.20, r_med * tol_mul))
                if not bs_builder.IsDone():
                    continue
                spine_curve = bs_builder.Curve()
                p0_s, v0_s = _gp_Pnt(), _gp_Vec()
                spine_curve.D1(spine_curve.FirstParameter(), p0_s, v0_s)
                spine_edge = BRepBuilderAPI_MakeEdge(spine_curve).Edge()
                spine_wire = BRepBuilderAPI_MakeWire(spine_edge).Wire()
                prof_circ = gp_Circ(gp_Ax2(p0_s, gp_Dir(v0_s)), r_med)
                prof_wire = BRepBuilderAPI_MakeWire(BRepBuilderAPI_MakeEdge(prof_circ).Edge()).Wire()

                mp = BRepOffsetAPI_MakePipe(spine_wire, prof_wire)
                mp.Build()
                if not mp.IsDone():
                    continue
                pipe_sh = mp.Shape()
                out_h: list[TopoDS_Shape] = []
                exp_h = TopExp_Explorer(pipe_sh, TopAbs_FACE)
                while exp_h.More():
                    fh = as_face(exp_h.Current())
                    if not BRepCheck_Analyzer(fh).IsValid():
                        sff = ShapeFix_Face(fh)
                        sff.FixOrientation()
                        sff.Perform()
                        fh = sff.Face()
                    if BRepCheck_Analyzer(fh).IsValid():
                        gp_h = _GP_H()
                        _BGP_H.SurfaceProperties_s(fh, gp_h)
                        if gp_h.Mass() > 1e-3 and (region.area <= 1e-3 or abs(gp_h.Mass() - region.area) / region.area < 0.35):
                            out_h.append(fh)
                    exp_h.Next()
                if out_h:
                    return out_h
        except Exception:
            pass

    if n_pts > 48:
        idx_sel = np.unique(np.linspace(0, n_pts - 1, 48, dtype=int))
        pts_use = c_arr[idx_sel]
        r_use = r_arr[idx_sel]
    else:
        pts_use = c_arr
        r_use = r_arr

    loft = BRepOffsetAPI_ThruSections(False, True)
    loft.CheckCompatibility(True)
    prev_x = None
    for i in range(len(pts_use)):
        if i == 0:
            tan = pts_use[1] - pts_use[0]
        elif i == len(pts_use) - 1:
            tan = pts_use[-1] - pts_use[-2]
        else:
            tan = pts_use[i + 1] - pts_use[i - 1]
        tn = float(np.linalg.norm(tan))
        if tn < 1e-6:
            continue
        tan = tan / tn
        if prev_x is None:
            ref = np.array([0.0, 0.0, 1.0]) if abs(tan[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
            x_dir = ref - np.dot(ref, tan) * tan
        else:
            x_dir = prev_x - np.dot(prev_x, tan) * tan
        xn = float(np.linalg.norm(x_dir))
        if xn < 1e-6:
            ref = np.array([1.0, 0.0, 0.0]) if abs(tan[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
            x_dir = ref - np.dot(ref, tan) * tan
            xn = float(np.linalg.norm(x_dir))
        x_dir = x_dir / xn
        prev_x = x_dir
        sec_r = r_med if is_constant_pipe else float(r_use[i])
        if sec_r < 0.2:
            continue
        circ = gp_Circ(gp_Ax2(_to_pnt(pts_use[i]), _to_dir(tan), _to_dir(x_dir)), sec_r)
        w = BRepBuilderAPI_MakeWire(BRepBuilderAPI_MakeEdge(circ).Edge()).Wire()
        loft.AddWire(w)

    loft.Build()
    if not loft.IsDone():
        return None
    pipe_shape = loft.Shape()

    reg_pts = refined_verts[np.unique(tris.ravel())]
    reg_diag = float(np.linalg.norm(reg_pts.max(axis=0) - reg_pts.min(axis=0)))
    out_faces: list[TopoDS_Shape] = []
    exp = TopExp_Explorer(pipe_shape, TopAbs_FACE)
    while exp.More():
        f = as_face(exp.Current())
        if not BRepCheck_Analyzer(f).IsValid():
            sff = ShapeFix_Face(f)
            sff.FixOrientation()
            sff.Perform()
            f = sff.Face()
        if BRepCheck_Analyzer(f).IsValid() and _face_within_region_bbox(f, reg_pts, margin=max(20.0, r_med * 2.5, reg_diag * 0.2)):
            out_faces.append(f)
        exp.Next()
    if out_faces and region.area > 1.0:
        from OCP.BRepGProp import BRepGProp as _BGP_SW
        from OCP.GProp import GProp_GProps as _GP_SW
        tot_sw_a = 0.0
        for f_sw in out_faces:
            gp_sw = _GP_SW()
            _BGP_SW.SurfaceProperties_s(f_sw, gp_sw)
            tot_sw_a += float(gp_sw.Mass())
        if abs(tot_sw_a - region.area) / region.area > 0.12:
            return None
    return out_faces if out_faces else None


class ReferenceBudgetExceeded(ValueError):
    """No topology-preserving reference can meet the configured face budget."""


def _build_faceted_brep_faces(
    region: FaceRegion,
    mesh: MeshData,
    refined_verts: np.ndarray,
    max_tris: int = 240,
    max_sampled_deviation_mm: float | None = None,
) -> list[TopoDS_Shape]:
    """Fast planar B-Rep triangle fallback with spatial clustering so large freeform regions open cleanly in CAD."""
    f_idx = region.face_indices
    if len(f_idx) == 0:
        return []
    verts = refined_verts
    tris = mesh.faces[f_idx]
    if len(tris) > max_tris:
        verts, tris = _simplify_region_tris_vertex_cluster(verts, tris, target_tris=max_tris,
                                                          max_sampled_deviation_mm=max_sampled_deviation_mm)

    if len(tris) > max(12000, max_tris):
        raise ReferenceBudgetExceeded("Topology-preserving reference exceeds face budget; reduce mesh externally")

    # Vectorized degenerate-triangle pre-filter (avoids 4x per-triangle np.linalg.norm/cross overhead)
    p0_arr = verts[tris[:, 0]]
    p1_arr = verts[tris[:, 1]]
    p2_arr = verts[tris[:, 2]]
    e1 = p1_arr - p0_arr
    e2 = p2_arr - p0_arr
    e3 = p2_arr - p1_arr
    cross = np.cross(e1, e2)
    valid_mask = (
        (np.einsum("ij,ij->i", e1, e1) >= 1e-10)
        & (np.einsum("ij,ij->i", e2, e2) >= 1e-10)
        & (np.einsum("ij,ij->i", e3, e3) >= 1e-10)
        & (np.einsum("ij,ij->i", cross, cross) >= 1e-16)
    )
    if not np.any(valid_mask):
        return []
    return _build_indexed_triangle_faces(verts, tris[valid_mask],
                                         merge_coplanar_pairs=len(tris)>=120 and len(mesh.faces)>=10000)


class _ReferenceFaces(list):
    """List of B-Rep faces, with explicit source triangle coverage."""
    def __init__(self):
        super().__init__()
        self.represented_triangles=0
        self.merged_pairs=0


def _coplanar_triangle_pairs(verts,tris,plane_tol=1e-5):
    """Greedy disjoint exact-topology coplanar pairs with oriented quad boundaries."""
    if len(tris)<2:return {}
    tri=verts[tris]
    normals=np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0])
    lengths=np.linalg.norm(normals,axis=1)
    normals/=np.maximum(lengths[:,None],1e-30)
    ed=np.concatenate((tris[:,[0,1]],tris[:,[1,2]],tris[:,[2,0]]))
    owners=np.tile(np.arange(len(tris)),3)
    order=np.lexsort((np.maximum(ed[:,0],ed[:,1]),np.minimum(ed[:,0],ed[:,1])))
    ed=ed[order];owners=owners[order]
    keys=np.sort(ed,axis=1)
    same=np.all(keys[:-1]==keys[1:],axis=1)
    exactly_two=same & np.r_[True,~same[:-1]] & np.r_[~same[1:],True]
    q=np.flatnonzero(exactly_two)
    i,j=owners[q],owners[q+1]
    same_orientation=(ed[q,0]==ed[q+1,1])&(ed[q,1]==ed[q+1,0])
    coplanar=np.einsum("ij,ij->i",normals[i],normals[j])>1.-1e-8
    delta=tri[j]-tri[i,0,None,:]
    dist=np.max(np.abs(np.einsum("ijk,ik->ij",delta,normals[i])),axis=1)
    valid=same_orientation&coplanar&(dist<=plane_tol)
    pairs={};used=set()
    for a,b,shared in zip(i[valid],j[valid],keys[q[valid]]):
        a,b=int(a),int(b)
        if a==b or a in used or b in used:continue
        directed=[]
        for k in (a,b):
            t=tuple(map(int,tris[k]))
            directed.extend((l,r) for l,r in zip(t,t[1:]+t[:1])
                            if set((l,r))!=set(shared))
        succ={l:r for l,r in directed}
        if len(succ)!=4 or len(set(succ.values()))!=4:continue
        first=min(succ);cycle=[first]
        for _ in range(3):cycle.append(succ[cycle[-1]])
        if len(set(cycle))!=4 or succ[cycle[-1]]!=first:continue
        pairs[min(a,b)]=(max(a,b),tuple(cycle))
        used.update((a,b))
    return pairs


def _build_indexed_triangle_faces(verts: np.ndarray, tris: np.ndarray,
                                  merge_coplanar_pairs=False, *, source_points=None,source_edges=None) -> list[TopoDS_Shape]:
    """Build reference facets with source-indexed edges, not independent polygons.

    Exact source adjacency is retained within the patch. No new edge is
    shared solely because coordinates are spatially close. Optional verified
    coplanar two-triangle quads remove only an internal diagonal, never
    simplify a rounded surface, change a boundary, or omit source coverage.
    """
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
    from ..core.occ_compat import as_edge
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    points = {} if source_points is None else source_points
    edges = {} if source_edges is None else source_edges
    out_faces = _ReferenceFaces()
    check_each = len(tris) <= 32
    pairs=_coplanar_triangle_pairs(verts,tris) if merge_coplanar_pairs else {}
    consumed=set()

    def make_polygon(ids):
        if len(set(ids))!=len(ids) or not np.all(np.isfinite(verts[list(ids)])):
            return None
        wire=BRepBuilderAPI_MakeWire()
        for a,b in zip(ids,ids[1:]+ids[:1]):
            key=(min(a,b),max(a,b))
            if key not in edges:
                for i in key:
                    if i not in points:
                        points[i]=BRepBuilderAPI_MakeVertex(_to_pnt(verts[i])).Vertex()
                edge=BRepBuilderAPI_MakeEdge(points[key[0]],points[key[1]])
                if not edge.IsDone():return None
                edges[key]=edge.Edge()
            e=edges[key]
            wire.Add(e if a<b else as_edge(e.Reversed()))
        if not wire.IsDone():return None
        maker=BRepBuilderAPI_MakeFace(wire.Wire(),True)
        if not maker.IsDone():return None
        face=maker.Face()
        return None if face.IsNull() else face

    for idx,t in enumerate(tris):
        if idx in consumed:continue
        if idx in pairs:
            other,cycle=pairs[idx]
            try:
                face=make_polygon(cycle)
                if face is not None and BRepCheck_Analyzer(face).IsValid():
                    points_2=verts[tris[[idx,other]]]
                    expected=.5*float(np.linalg.norm(np.cross(points_2[:,1]-points_2[:,0],
                                                               points_2[:,2]-points_2[:,0]),axis=1).sum())
                    gp=GProp_GProps();BRepGProp.SurfaceProperties_s(face,gp)
                    if abs(float(gp.Mass())-expected)<=max(1e-9,expected*1e-6):
                        out_faces.append(face)
                        out_faces.represented_triangles+=2
                        out_faces.merged_pairs+=1
                        consumed.add(other)
                        continue
            except Exception:
                pass
        try:
            face=make_polygon(tuple(map(int,t)))
            if face is not None and (not check_each or BRepCheck_Analyzer(face).IsValid()):
                out_faces.append(face)
                out_faces.represented_triangles+=1
        except Exception:
            continue
    return out_faces


def _pack_connected_reference_patches(faces: list[TopoDS_Shape], *, validate_native=True) -> list[TopoDS_Shape]:
    """Preserve exact native edge adjacency in STEP OPEN_SHELL records.

    Exporting adjacent faces as independent compound children duplicates
    their shared edges on STEP readback. Group only connected, consistently
    oriented manifold patches. This is not sewing, healing, or solidification.
    """
    from OCP.BRep import BRep_Builder, BRep_Tool
    from OCP.TopAbs import TopAbs_FORWARD, TopAbs_REVERSED
    from OCP.TopoDS import TopoDS_Shell
    from ..core.occ_compat import as_edge
    try:
        from OCP.TopTools import TopTools_IndexedMapOfShape as IndexedMap
    except ImportError:
        from OCP.collections import IndexedMap_TopoDS_Shape_TopTools_ShapeMapHasher as IndexedMap

    if len(faces) < 2:
        return list(faces)
    index = IndexedMap()
    occurrences = defaultdict(list)
    for i, face in enumerate(faces):
        exp = TopExp_Explorer(face, _TOPABS_EDGE)
        while exp.More():
            edge = as_edge(exp.Current())
            if not BRep_Tool.Degenerated_s(edge):
                occurrences[index.Add(edge)].append((i, edge.Orientation()))
            exp.Next()
    parents = list(range(len(faces)))

    def root(i):
        while parents[i] != i:
            parents[i] = parents[parents[i]]
            i = parents[i]
        return i

    bad = set()
    for uses in occurrences.values():
        if len(uses) == 1:
            continue
        if (len(uses) != 2 or
                {uses[0][1], uses[1][1]} != {TopAbs_FORWARD, TopAbs_REVERSED}):
            bad.update(i for i, _ in uses)
            continue
        a, b = uses[0][0], uses[1][0]
        ra, rb = root(a), root(b)
        if ra != rb:
            parents[rb] = ra
    groups = defaultdict(list)
    for i in range(len(faces)):
        groups[root(i)].append(i)
    bad_roots = {root(i) for i in bad}
    builder = BRep_Builder()
    result = []
    for r, ids in groups.items():
        if len(ids) == 1 or r in bad_roots:
            result.extend(faces[i] for i in ids)
            continue
        try:
            shell = TopoDS_Shell()
            builder.MakeShell(shell)
            for i in ids:
                builder.Add(shell, faces[i])
            # Default open-reference callers require native shell
            # validation here. The exact closed-source caller may defer
            # this one redundant check until its complete solid audit;
            # if that audit fails it repacks with validation enabled.
            if validate_native and not BRepCheck_Analyzer(shell).IsValid():
                result.extend(faces[i] for i in ids)
            else:
                result.append(shell)
        except Exception:
            result.extend(faces[i] for i in ids)
    return result
