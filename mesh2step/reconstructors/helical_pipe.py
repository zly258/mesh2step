"""Helical Spring & Spatial 3D Pipe Reconstructor (Phase 2 / v2.8) for Mesh2STEP.

Detects 2-boundary-loop high-aspect-ratio tubular regions with approximately
constant circular cross-section (e.g. cylindrical helical compression springs
and spatial 3D hydraulic pipes), extracts an ordered 3D centerline spine via
topological BFS ring propagation, fits a smooth C2 B-spline spine via
``GeomAPI_PointsToBSpline``, and sweeps a circular cross-section with
``BRepOffsetAPI_MakePipeShell`` (corrected Frenet frame via ``SetMode(True)``).

Compatible with OCP 8.0.1.1 / 7.x via ``mesh2step.core.occ_compat``.
"""

from __future__ import annotations

from collections import deque

import numpy as np

from ..core.occ_compat import (
    BRepBuilderAPI_MakeEdge,
    BRepBuilderAPI_MakeWire,
    BRepCheck_Analyzer,
    GProp_GProps,
    ShapeFix_Face,
    TopAbs_FACE,
    TopExp_Explorer,
    TopoDS_Shape,
    as_face,
    bbox_bounds,
    surface_properties,
    to_pnt,
)

try:
    from OCP.Bnd import Bnd_Box
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepOffsetAPI import BRepOffsetAPI_MakePipeShell
    from OCP.Geom import Geom_Circle
    from OCP.GeomAbs import GeomAbs_C2
    from OCP.GeomAPI import GeomAPI_PointsToBSpline
    from OCP.TopAbs import TopAbs_REVERSED
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Vec

    try:
        from OCP.collections import Array1_gp_Pnt as _Array1OfPnt
    except ImportError:
        from OCP.TColgp import TColgp_Array1OfPnt as _Array1OfPnt
except ImportError:  # pragma: no cover
    raise


def _fit_3d_circle_loop(pts: np.ndarray) -> tuple[np.ndarray, np.ndarray, float] | None:
    """Fit a 3D plane + algebraic 2D circle to a closed boundary vertex loop.

    Returns ``(center_3d, unit_normal, radius)`` if the loop is planar, circular,
    and spans ~360 degrees; otherwise ``None``.
    """
    if len(pts) < 6:
        return None

    mean_p = pts.mean(axis=0)
    centered = pts - mean_p
    try:
        _, _, vt = np.linalg.svd(centered, full_matrices=False)
    except np.linalg.LinAlgError:
        return None

    e1, e2, normal = vt[0], vt[1], vt[-1]
    n_norm = float(np.linalg.norm(normal))
    if n_norm < 1e-12:
        return None
    normal = normal / n_norm

    x = centered @ e1
    y = centered @ e2
    A = np.column_stack([2.0 * x, 2.0 * y, np.ones_like(x)])
    b = x * x + y * y
    try:
        sol, _, _, _ = np.linalg.lstsq(A, b, rcond=None)
    except np.linalg.LinAlgError:
        return None

    cx, cy, c0 = float(sol[0]), float(sol[1]), float(sol[2])
    r_sq = c0 + cx * cx + cy * cy
    if not np.isfinite(r_sq) or r_sq <= 1e-6:
        return None
    radius = float(np.sqrt(r_sq))
    if radius < 0.1:
        return None

    center_3d = mean_p + cx * e1 + cy * e2

    # Check planarity
    plane_dists = np.abs((pts - center_3d) @ normal)
    plane_rms = float(np.sqrt(np.mean(plane_dists * plane_dists)))
    if plane_rms > max(0.35, radius * 0.06):
        return None

    # Check circularity
    radii = np.hypot(x - cx, y - cy)
    rad_rms = float(np.sqrt(np.mean((radii - radius) ** 2)))
    if rad_rms > max(0.35, radius * 0.06):
        return None

    # Check full 360-deg angular coverage around circle center
    angles = np.sort(np.arctan2(y - cy, x - cx))
    gaps = np.diff(np.concatenate([angles, [angles[0] + 2.0 * np.pi]]))
    if float(np.max(gaps)) > np.deg2rad(65.0):
        return None

    return center_3d, normal, radius


def _extract_bfs_spine(
    loop0_vids: np.ndarray,
    loop1_vids: np.ndarray,
    tris: np.ndarray,
    verts: np.ndarray,
    c0: np.ndarray,
    c1: np.ndarray,
) -> np.ndarray | None:
    """Propagate topological BFS rings from loop0 to loop1 and return ordered ring centers."""
    if len(tris) == 0:
        return None
    # Remap region vertices to compact [0, n_local) indices for O(E) CSR BFS
    uniq_v, inv = np.unique(tris.ravel(), return_inverse=True)
    n_local = len(uniq_v)
    local_tris = inv.reshape(-1, 3)

    src = np.concatenate((
        local_tris[:, 0], local_tris[:, 1], local_tris[:, 2],
        local_tris[:, 1], local_tris[:, 2], local_tris[:, 0],
    ))
    dst = np.concatenate((
        local_tris[:, 1], local_tris[:, 2], local_tris[:, 0],
        local_tris[:, 0], local_tris[:, 1], local_tris[:, 2],
    ))
    order = np.argsort(src, kind="quicksort")
    src_s = src[order]
    dst_s = dst[order].tolist()
    counts = np.bincount(src_s, minlength=n_local)
    offsets = np.empty(n_local + 1, dtype=np.int64)
    offsets[0] = 0
    np.cumsum(counts, out=offsets[1:])
    offsets_list = offsets.tolist()

    # Map loop0 and loop1 vertices to local indices
    pos0 = np.searchsorted(uniq_v, loop0_vids)
    valid0 = (pos0 < n_local) & (uniq_v[np.minimum(pos0, n_local - 1)] == loop0_vids)
    seed_local = pos0[valid0].tolist()
    if not seed_local:
        return None

    pos1 = np.searchsorted(uniq_v, loop1_vids)
    valid1 = (pos1 < n_local) & (uniq_v[np.minimum(pos1, n_local - 1)] == loop1_vids)
    target_local = pos1[valid1]
    if len(target_local) == 0:
        return None

    dist_arr = [-1] * n_local
    queue: deque[int] = deque()
    for u in seed_local:
        if dist_arr[u] == -1:
            dist_arr[u] = 0
            queue.append(u)

    while queue:
        u = queue.popleft()
        nd = dist_arr[u] + 1
        for idx in range(offsets_list[u], offsets_list[u + 1]):
            nb = dst_s[idx]
            if dist_arr[nb] == -1:
                dist_arr[nb] = nd
                queue.append(nb)

    dist_np = np.asarray(dist_arr, dtype=np.int32)
    l1_dists = dist_np[target_local]
    l1_dists = l1_dists[l1_dists >= 0]
    if len(l1_dists) == 0:
        return None

    l1_min_d = int(l1_dists.min())
    if l1_min_d < 5:
        return None

    # Compute per-layer vertex counts & centroids vectorized via np.bincount
    in_range = (dist_np >= 0) & (dist_np <= l1_min_d)
    d_valid = dist_np[in_range]
    v_valid = verts[uniq_v[in_range]]
    layer_counts = np.bincount(d_valid, minlength=l1_min_d + 1)
    non_empty = layer_counts[layer_counts > 0]
    if len(non_empty) == 0:
        return None
    med_size = float(np.median(non_empty))
    min_ring_verts = max(4, int(0.4 * med_size))

    sum_x = np.bincount(d_valid, weights=v_valid[:, 0], minlength=l1_min_d + 1)
    sum_y = np.bincount(d_valid, weights=v_valid[:, 1], minlength=l1_min_d + 1)
    sum_z = np.bincount(d_valid, weights=v_valid[:, 2], minlength=l1_min_d + 1)

    pts_spine: list[np.ndarray] = [c0]
    for d in range(1, l1_min_d):
        cnt = int(layer_counts[d])
        if cnt < min_ring_verts:
            continue
        cent = np.array([sum_x[d] / cnt, sum_y[d] / cnt, sum_z[d] / cnt], dtype=np.float64)
        if float(np.linalg.norm(cent - pts_spine[-1])) > 1e-4:
            pts_spine.append(cent)
    if float(np.linalg.norm(c1 - pts_spine[-1])) > 1e-4:
        pts_spine.append(c1)
    else:
        pts_spine[-1] = c1

    if len(pts_spine) < 6:
        return None
    return np.asarray(pts_spine, dtype=np.float64)


def _taubin_smooth_polyline(
    pts: np.ndarray,
    iters: int = 4,
    lam: float = 0.33,
    mu: float = -0.34,
) -> np.ndarray:
    """Volume-preserving Taubin smoothing on interior polyline vertices."""
    p = pts.copy()
    if len(p) < 5:
        return p
    for _ in range(iters):
        lap = 0.5 * (p[:-2] + p[2:]) - p[1:-1]
        p[1:-1] = p[1:-1] + lam * lap
        lap = 0.5 * (p[:-2] + p[2:]) - p[1:-1]
        p[1:-1] = p[1:-1] + mu * lap
    return p


def _prepare_spine_points(
    raw_spine: np.ndarray,
    r: float,
    c0: np.ndarray,
    c1: np.ndarray,
) -> np.ndarray:
    """Subdivide long straight spans and subsample/smooth high-density spring spines."""
    spine = raw_spine

    # Subdivide unusually long straight jumps (e.g. straight pipe segments between bends)
    # so cubic B-spline approximation stays straight instead of bowing.
    if len(spine) >= 3:
        seg_lens = np.linalg.norm(np.diff(spine, axis=0), axis=1)
        med_seg = float(np.median(seg_lens))
        if med_seg > 1e-6 and bool(np.any(seg_lens > med_seg * 2.5)):
            new_pts: list[np.ndarray] = [spine[0]]
            for i in range(len(spine) - 1):
                sl = float(seg_lens[i])
                if sl > med_seg * 2.5:
                    n_sub = max(2, min(20, int(round(sl / med_seg))))
                    for k in range(1, n_sub):
                        alpha = k / n_sub
                        new_pts.append((1.0 - alpha) * spine[i] + alpha * spine[i + 1])
                new_pts.append(spine[i + 1])
            spine = np.asarray(new_pts, dtype=np.float64)

    # For high-density springs, apply non-shrinking Taubin smoothing and uniform
    # arc-length resampling to prevent B-spline overfitting to BFS wavefront jitter.
    if len(spine) > 80:
        spine = _taubin_smooth_polyline(spine, iters=4)
        seg_lens = np.linalg.norm(np.diff(spine, axis=0), axis=1)
        cum = np.concatenate([[0.0], np.cumsum(seg_lens)])
        total_len = float(cum[-1])
        if total_len > 1e-6:
            n_target = min(len(spine), max(80, min(140, int(total_len / max(r * 1.5, 1.0)))))
            s_grid = np.linspace(0.0, total_len, n_target)
            spine = np.column_stack(
                [
                    np.interp(s_grid, cum, spine[:, 0]),
                    np.interp(s_grid, cum, spine[:, 1]),
                    np.interp(s_grid, cum, spine[:, 2]),
                ]
            )
            spine[0] = c0
            spine[-1] = c1

    return spine


def _point_to_polyline_distances(pts: np.ndarray, poly: np.ndarray) -> np.ndarray:
    """Compute exact Euclidean distance from each point in ``pts`` to polyline ``poly``."""
    a = poly[:-1]  # (S, 3)
    ab = poly[1:] - a  # (S, 3)
    ab_sq = np.maximum(np.sum(ab * ab, axis=1), 1e-12)  # (S,)

    # Broadcast: (P, S, 3)
    ap = pts[:, None, :] - a[None, :, :]
    t = np.clip(np.sum(ap * ab[None, :, :], axis=2) / ab_sq[None, :], 0.0, 1.0)
    closest = a[None, :, :] + t[:, :, None] * ab[None, :, :]
    dists = np.linalg.norm(pts[:, None, :] - closest, axis=2)
    return dists.min(axis=1)


def _shape_bbox(shape: TopoDS_Shape) -> tuple[np.ndarray, np.ndarray] | None:
    """Compute tight 3D bounding box of a TopoDS_Shape using ``occ_compat.bbox_bounds``."""
    box = Bnd_Box()
    if hasattr(BRepBndLib, "AddOptimal_s"):
        BRepBndLib.AddOptimal_s(shape, box, False, False)
    elif hasattr(BRepBndLib, "AddOptimal"):
        BRepBndLib.AddOptimal(shape, box, False, False)
    elif hasattr(BRepBndLib, "Add_s"):
        BRepBndLib.Add_s(shape, box)
    else:
        BRepBndLib.Add(shape, box)

    if box.IsVoid():
        return None
    xmin, ymin, zmin, xmax, ymax, zmax = bbox_bounds(box)
    bmin = np.array([xmin, ymin, zmin], dtype=np.float64)
    bmax = np.array([xmax, ymax, zmax], dtype=np.float64)
    if not (np.all(np.isfinite(bmin)) and np.all(np.isfinite(bmax))):
        return None
    return bmin, bmax


def _bbox_matches_region(
    shape: TopoDS_Shape,
    reg_pts: np.ndarray,
    r: float,
) -> bool:
    """Verify swept pipe bounding box lies within the region bounding box with tight margin."""
    sb = _shape_bbox(shape)
    if sb is None:
        return False
    smin, smax = sb
    rmin = reg_pts.min(axis=0)
    rmax = reg_pts.max(axis=0)
    reg_diag = float(np.linalg.norm(rmax - rmin))
    margin = max(1.5, r * 0.35, reg_diag * 0.04)
    return bool(
        np.all(smin >= rmin - margin)
        and np.all(smax <= rmax + margin)
        and np.all(rmin >= smin - margin)
        and np.all(rmax <= smax + margin)
    )


def _estimate_mesh_outward(
    region,
    mesh,
    spine: np.ndarray,
) -> bool:
    """Return True if mesh face normals point away from the pipe centerline spine."""
    if not (hasattr(mesh, "face_normals") and hasattr(mesh, "face_centroids")):
        return True
    f_idx = np.asarray(region.face_indices, dtype=np.int64)
    step = max(1, len(f_idx) // 256)
    sel = f_idx[::step]
    cents = np.asarray(mesh.face_centroids[sel], dtype=np.float64)
    norms = np.asarray(mesh.face_normals[sel], dtype=np.float64)

    # Nearest spine vertex per sampled face centroid
    dmat = np.linalg.norm(cents[:, None, :] - spine[None, :, :], axis=2)
    nearest_idx = np.argmin(dmat, axis=1)
    radial = cents - spine[nearest_idx]
    rad_len = np.maximum(np.linalg.norm(radial, axis=1, keepdims=True), 1e-12)
    radial_unit = radial / rad_len
    return bool(float(np.mean(np.sum(norms * radial_unit, axis=1))) >= 0.0)


def _orient_pipe_face(face, spine: np.ndarray, want_outward: bool):
    """Align a swept pipe TopoDS_Face normal with the desired outward/inward orientation."""
    try:
        surf = BRepAdaptor_Surface(face, True)
        u_mid = 0.5 * (float(surf.FirstUParameter()) + float(surf.LastUParameter()))
        v_mid = 0.5 * (float(surf.FirstVParameter()) + float(surf.LastVParameter()))
        p = gp_Pnt()
        d1u = gp_Vec()
        d1v = gp_Vec()
        surf.D1(u_mid, v_mid, p, d1u, d1v)
        n_vec = d1u.Crossed(d1v)
        if n_vec.Magnitude() > 1e-12:
            n_arr = np.array([n_vec.X(), n_vec.Y(), n_vec.Z()], dtype=np.float64)
            n_arr /= float(np.linalg.norm(n_arr))
            if face.Orientation() == TopAbs_REVERSED:
                n_arr = -n_arr
            p_arr = np.array([p.X(), p.Y(), p.Z()], dtype=np.float64)
            nearest = spine[int(np.argmin(np.linalg.norm(spine - p_arr, axis=1)))]
            radial = p_arr - nearest
            if float(np.linalg.norm(radial)) > 1e-9:
                face_is_outward = float(np.dot(n_arr, radial)) >= 0.0
                if face_is_outward != want_outward:
                    face.Reverse()
    except Exception:
        pass
    return face


def is_source_supported_full_helix(region, mesh, tolerance_mm: float) -> bool:
    """High-confidence regular helical tube, before speculative patch splitting.

    A uniformly spaced spine with constant nonzero curvature and torsion
    over more than one complete turn, independently fitted equal circular
    end rings, every source vertex at the same tube radius, and matching
    source area supports preserving the full sweep. This is deliberately
    narrow; irregular sweeps, elbows, interrupted bands and radius changes
    continue through normal compound-region refinement. It is not a
    substitute for the later B-Rep construction or delivery audit.
    """
    if len(region.boundary_loops)!=2 or not 100<=len(region.face_indices)<=12000:
        return False
    verts=np.asarray(mesh.vertices,dtype=float)
    l0,l1=(np.asarray(loop,dtype=np.int64) for loop in region.boundary_loops)
    if len(l0)<12 or len(l1)<12:
        return False
    f0,f1=_fit_3d_circle_loop(verts[l0]),_fit_3d_circle_loop(verts[l1])
    if f0 is None or f1 is None:
        return False
    c0,n0,r0=f0;c1,n1,r1=f1
    radius=(r0+r1)*.5
    tol=max(1e-6,min(.02,float(tolerance_mm)*.2,radius*.005))
    if abs(r0-r1)>tol:
        return False
    for ids,c,n,r in ((l0,c0,n0,r0),(l1,c1,n1,r1)):
        rel=verts[ids]-c
        if np.max(np.abs(rel@n))>tol or np.max(np.abs(np.linalg.norm(rel,axis=1)-r))>tol:
            return False
    tris=mesh.faces[region.face_indices]
    spine=_extract_bfs_spine(l0,l1,tris,verts,c0,c1)
    if spine is None or not 24<=len(spine)<=512:
        return False
    ds=np.diff(spine,axis=0)
    lens=np.linalg.norm(ds,axis=1)
    length=float(np.median(lens))
    if length<=1e-8 or np.max(np.abs(lens-length))>length*.02:
        return False
    tangents=ds/lens[:,None]
    if min(abs(float(n0@tangents[0])),abs(float(n1@tangents[-1])))<.995:
        return False
    turns=np.arccos(np.clip(np.einsum("ij,ij->i",tangents[1:],tangents[:-1]),-1.,1.))
    turn=float(np.median(turns))
    if turn<1e-3 or turns.sum()<2*np.pi or np.max(np.abs(turns-turn))>turn*.05:
        return False
    bins=np.cross(tangents[:-1],tangents[1:])
    norms=np.linalg.norm(bins,axis=1)
    if np.min(norms)<1e-8:
        return False
    bins/=norms[:,None]
    tors=np.einsum("ij,ij->i",np.cross(bins[:-1],bins[1:]),tangents[1:-1])
    torsion=float(np.median(tors))
    if abs(torsion)<.002 or np.max(np.abs(tors-torsion))>abs(torsion)*.10:
        return False
    expect=2*np.pi*radius*float(lens.sum())
    if expect<=0 or abs(float(region.area)-expect)>expect*.02:
        return False
    pts=verts[np.unique(tris)]
    for start in range(0,len(pts),128):
        d=_point_to_polyline_distances(pts[start:start+128],spine)
        if np.max(np.abs(d-radius))>tol:
            return False
    return True


def try_build_helical_pipe_faces(
    region,
    mesh,
    refined_verts: np.ndarray,
) -> list[TopoDS_Shape] | None:
    """Detect and reconstruct a helical spring or spatial 3D pipe as swept B-Rep face(s).

    Parameters
    ----------
    region : FaceRegion
        Segmented mesh region with ``boundary_loops``, ``face_indices``, and ``area``.
    mesh : MeshData
        Triangle mesh containing ``faces`` (and optionally ``face_normals``,
        ``face_centroids``, ``face_areas``).
    refined_verts : np.ndarray
        Refined vertex coordinates ``(N, 3)`` in mm.

    Returns
    -------
    list[TopoDS_Shape] | None
        A list of valid ``TopoDS_Face`` (typically ``[pipe_face]``) on success,
        or ``None`` if the region does not qualify or fails validation.
    """
    if len(region.boundary_loops) != 2 or len(region.face_indices) < 48:
        return None

    verts = np.asarray(
        refined_verts if refined_verts is not None else mesh.vertices,
        dtype=np.float64,
    )
    loop0_vids = np.asarray(region.boundary_loops[0], dtype=np.int64)
    loop1_vids = np.asarray(region.boundary_loops[1], dtype=np.int64)
    if len(loop0_vids) < 6 or len(loop1_vids) < 6:
        return None

    fit0 = _fit_3d_circle_loop(verts[loop0_vids])
    fit1 = _fit_3d_circle_loop(verts[loop1_vids])
    if fit0 is None or fit1 is None:
        return None

    c0, _n0, r0 = fit0
    c1, _n1, r1 = fit1

    # End-loop radii must match within <= 15%
    r_max = max(r0, r1)
    if r_max < 0.1 or abs(r0 - r1) / r_max > 0.15:
        return None
    r = 0.5 * (r0 + r1)

    tris = np.asarray(mesh.faces[region.face_indices], dtype=np.int64)
    raw_spine = _extract_bfs_spine(loop0_vids, loop1_vids, tris, verts, c0, c1)
    if raw_spine is None:
        return None

    spine_len = float(np.sum(np.linalg.norm(np.diff(raw_spine, axis=0), axis=1)))
    end_dist = float(np.linalg.norm(c1 - c0))

    # Require high aspect ratio (L / D >= 2.5) and genuinely curved/helical spine
    if spine_len < 5.0 * r:
        return None
    if spine_len <= end_dist * 1.02:
        return None

    spine_fit = _prepare_spine_points(raw_spine, r, c0, c1)
    if len(spine_fit) < 4:
        return None

    # Verify cross-section radius is approximately constant along the spine
    v_idx = np.unique(tris.ravel())
    reg_pts = verts[v_idx]
    sample_idx = np.linspace(0, len(reg_pts) - 1, min(300, len(reg_pts)), dtype=int)
    v_dists = _point_to_polyline_distances(reg_pts[sample_idx], spine_fit)
    rad_med = float(np.median(v_dists))
    if rad_med < 0.1 or abs(rad_med - r) / r > 0.25:
        return None
    rad_rel_mad = float(np.median(np.abs(v_dists - rad_med))) / r
    if rad_rel_mad > 0.30:
        return None

    # Reference mesh area
    reg_area = float(getattr(region, "area", 0.0))
    if reg_area <= 1e-6 and hasattr(mesh, "face_areas"):
        reg_area = float(np.sum(mesh.face_areas[region.face_indices]))
    if reg_area <= 1e-6:
        return None

    want_outward = _estimate_mesh_outward(region, mesh, spine_fit)

    # Fit smooth 3D C2 B-spline spine and sweep circular section with corrected Frenet frame
    tol_ladder = (
        (3, max(0.05, r * 0.015)),
        (5, max(0.15, r * 0.05)),
        (5, max(0.35, r * 0.12)),
    )

    for deg_max, tol3d in tol_ladder:
        try:
            a1 = _Array1OfPnt(1, len(spine_fit))
            for idx_pt, pt in enumerate(spine_fit, start=1):
                a1.SetValue(idx_pt, to_pnt(pt))

            approx = GeomAPI_PointsToBSpline(a1, 3, int(deg_max), GeomAbs_C2, float(tol3d))
            if not approx.IsDone():
                continue

            curve = approx.Curve()
            # Anchor start/end poles to exact end-loop centers so pipe end rings meet planar end caps cleanly
            try:
                curve.SetPole(1, to_pnt(spine_fit[0]))
                curve.SetPole(curve.NbPoles(), to_pnt(spine_fit[-1]))
            except Exception:
                pass
            spine_edge = BRepBuilderAPI_MakeEdge(curve).Edge()
            spine_wire = BRepBuilderAPI_MakeWire(spine_edge).Wire()

            p_start = gp_Pnt()
            v_tan = gp_Vec()
            curve.D1(curve.FirstParameter(), p_start, v_tan)
            if v_tan.Magnitude() < 1e-9:
                continue

            ax2 = gp_Ax2(p_start, gp_Dir(v_tan))
            circ = Geom_Circle(ax2, float(r))
            prof_edge = BRepBuilderAPI_MakeEdge(circ).Edge()
            prof_wire = BRepBuilderAPI_MakeWire(prof_edge).Wire()

            pipe = BRepOffsetAPI_MakePipeShell(spine_wire)
            pipe.SetMode(True)  # Corrected Frenet frame to prevent twisting
            pipe.Add(prof_wire, False, False)
            pipe.Build()
            if not pipe.IsDone():
                continue

            pipe_shape = pipe.Shape()
            out_faces: list[TopoDS_Shape] = []
            total_area = 0.0
            all_valid = True

            exp = TopExp_Explorer(pipe_shape, TopAbs_FACE)
            while exp.More():
                f = as_face(exp.Current())
                sff = ShapeFix_Face(f)
                sff.FixOrientation()
                sff.Perform()
                f = as_face(sff.Face())
                f = _orient_pipe_face(f, spine_fit, want_outward)

                if not BRepCheck_Analyzer(f).IsValid():
                    all_valid = False
                    break

                props = GProp_GProps()
                surface_properties(f, props)
                total_area += float(props.Mass())
                out_faces.append(f)
                exp.Next()

            if not all_valid or not out_faces:
                continue

            area_err = abs(total_area - reg_area) / reg_area
            if area_err > 0.06:
                continue

            if not _bbox_matches_region(pipe_shape, reg_pts, r):
                continue

            return out_faces
        except Exception:
            continue

    return None
