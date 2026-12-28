"""Analytical Intersecting Cylinders Reconstructor (Phase 1 / v2.7) for Mesh2STEP.

Detects high-error, multi-loop (``len(region.boundary_loops) >= 3``) compound
regions formed by 2~3 orthogonal intersecting cylinders (such as T-junctions,
4-way cross fittings, and hydraulic valve block cross-holes), fits each branch
cylinder with Kasa circle fitting, computes exact analytical intersection curves
(相贯线) via OCCT ``BRepAlgoAPI_Fuse``, extracts the cylindrical side walls
(excluding planar end caps), and validates topology, bounding box, and surface
area.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Any

import numpy as np

from ..core.occ_compat import (
    BRepAlgoAPI_Fuse,
    BRepCheck_Analyzer,
    BRepPrimAPI_MakeCylinder,
    GProp_GProps,
    ShapeFix_Face,
    TopAbs_FACE,
    TopExp_Explorer,
    TopoDS_Shape,
    as_face,
    bbox_bounds,
    gp_Ax2,
    is_null_handle,
    orthonormal_axes,
    surface_properties,
    to_dir,
    to_pnt,
)

from OCP.Bnd import Bnd_Box
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBndLib import BRepBndLib
from OCP.GeomAbs import GeomAbs_Cylinder


def _local_adjacency_pairs(f_idx: np.ndarray, mesh) -> tuple[np.ndarray, np.ndarray]:
    """Adjacency pairs inside ``f_idx`` as local indices, vectorized.

    The previous per-region Python scan over the whole mesh adjacency list
    cost O(regions x total_adjacency); this is a single indexed lookup.
    """
    adj = getattr(mesh, "face_adjacency", None)
    if adj is None or len(adj) == 0 or len(f_idx) == 0:
        return np.empty(0, dtype=np.int64), np.empty(0, dtype=np.int64)
    adj = np.asarray(adj, dtype=np.int64)
    n_faces_total = int(max(adj.max(), f_idx.max())) + 1
    local_of = np.full(n_faces_total, -1, dtype=np.int64)
    local_of[np.asarray(f_idx, dtype=np.int64)] = np.arange(len(f_idx), dtype=np.int64)
    la = local_of[adj[:, 0]]
    lb = local_of[adj[:, 1]]
    keep = (la >= 0) & (lb >= 0) & (la != lb)
    return la[keep], lb[keep]


@dataclass
class _CylinderBranch:
    """Fitted analytical parameters for a single branch cylinder."""

    axis: np.ndarray  # (3,) unit vector
    center_perp: np.ndarray  # (3,) point on axis perpendicular to axis (center_perp · axis == 0)
    radius: float
    t_min: float
    t_max: float
    face_indices: np.ndarray  # global mesh face indices assigned to this branch
    rms_error: float
    has_min_loop: bool = False
    has_max_loop: bool = False


@dataclass
class _LoopCircle:
    """Fitted planar circular boundary loop."""

    center: np.ndarray  # (3,)
    normal: np.ndarray  # (3,) unit vector
    radius: float


def _add_shape_to_box(shape: TopoDS_Shape, box: Bnd_Box) -> None:
    """Add a shape's tight bounding box to ``box`` across OCP 8.x / 7.x."""
    if hasattr(BRepBndLib, "AddOptimal_s"):
        BRepBndLib.AddOptimal_s(shape, box, False, False)
    elif hasattr(BRepBndLib, "AddOptimal"):
        BRepBndLib.AddOptimal(shape, box, False, False)
    elif hasattr(BRepBndLib, "Add_s"):
        BRepBndLib.Add_s(shape, box)
    else:
        BRepBndLib.Add(shape, box)


def _canonicalize_axis(v: np.ndarray) -> np.ndarray:
    """Normalize a 3D direction vector and give it a canonical sign."""
    n = float(np.linalg.norm(v))
    if n < 1e-12:
        return np.array([0.0, 0.0, 1.0], dtype=np.float64)
    u = v / n
    for comp in u:
        if abs(comp) > 1e-6:
            return u if comp > 0.0 else -u
    return u


def _snap_axis_if_canonical(axis: np.ndarray, tol_deg: float = 1.0) -> np.ndarray:
    """Snap an axis to a canonical X/Y/Z coordinate axis if within ``tol_deg``."""
    cos_tol = float(np.cos(np.deg2rad(tol_deg)))
    for canon in (
        np.array([1.0, 0.0, 0.0], dtype=np.float64),
        np.array([0.0, 1.0, 0.0], dtype=np.float64),
        np.array([0.0, 0.0, 1.0], dtype=np.float64),
    ):
        if abs(float(np.dot(axis, canon))) >= cos_tol:
            return canon.copy()
    return _canonicalize_axis(axis)


def _kasa_circle_fit_2d(x: np.ndarray, y: np.ndarray) -> tuple[float, float, float, float] | None:
    """Algebraic Kasa circle fit in 2D.

    Returns ``(cx, cy, radius, radial_rms)`` or ``None`` if degenerate.
    """
    if len(x) < 4:
        return None
    mx = float(np.mean(x))
    my = float(np.mean(y))
    xs = x - mx
    ys = y - my
    A = np.column_stack([2.0 * xs, 2.0 * ys, np.ones_like(xs)])
    b = xs * xs + ys * ys
    try:
        sol, _, _, _ = np.linalg.lstsq(A, b, rcond=None)
    except np.linalg.LinAlgError:
        return None
    dx, dy, c0 = float(sol[0]), float(sol[1]), float(sol[2])
    r_sq = c0 + dx * dx + dy * dy
    if not np.isfinite(r_sq) or r_sq <= 1e-8:
        return None
    r = float(np.sqrt(r_sq))
    cx = mx + dx
    cy = my + dy
    radii = np.hypot(x - cx, y - cy)
    rms = float(np.sqrt(np.mean((radii - r) ** 2)))
    return cx, cy, r, rms


def _fit_3d_circle_loop(pts: np.ndarray) -> _LoopCircle | None:
    """Fit a planar 3D circle to a closed boundary loop via SVD + Kasa fit."""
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
    normal = _canonicalize_axis(normal / n_norm)

    x = centered @ e1
    y = centered @ e2
    fit = _kasa_circle_fit_2d(x, y)
    if fit is None:
        return None
    cx, cy, radius, rad_rms = fit
    if radius < 0.2:
        return None

    center_3d = mean_p + cx * e1 + cy * e2
    plane_dists = np.abs((pts - center_3d) @ normal)
    plane_rms = float(np.sqrt(np.mean(plane_dists * plane_dists)))
    if plane_rms > max(0.35, radius * 0.05):
        return None
    if rad_rms > max(0.35, radius * 0.05):
        return None

    return _LoopCircle(center=center_3d, normal=normal, radius=radius)


def _weighted_axis_mode(
    dirs: np.ndarray,
    weights: np.ndarray,
    candidates: np.ndarray,
    cos_tol: float,
) -> tuple[np.ndarray, float] | None:
    """Find the dominant antipodal unit vector cluster among ``dirs``."""
    if len(dirs) == 0 or len(candidates) == 0:
        return None
    # Matrix multiply (K, 3) @ (3, P) -> (K, P)
    dots = np.abs(candidates @ dirs.T)
    mask = dots >= cos_tol
    scores = mask @ weights
    best_i = int(np.argmax(scores))
    best_score = float(scores[best_i])
    if best_score <= 0.0:
        return None

    inlier_mask = mask[best_i]
    in_dirs = dirs[inlier_mask]
    in_w = weights[inlier_mask]
    # Weighted antipodal scatter matrix
    cov = (in_dirs * in_w[:, None]).T @ in_dirs
    try:
        eigvals, eigvecs = np.linalg.eigh(cov)
    except np.linalg.LinAlgError:
        return _canonicalize_axis(candidates[best_i]), best_score
    axis = _canonicalize_axis(eigvecs[:, int(np.argmax(eigvals))])
    return axis, best_score


def _refine_axis_from_normals(
    normals: np.ndarray,
    areas: np.ndarray,
    init_axis: np.ndarray,
) -> np.ndarray:
    """Refine a cylinder axis as the nullspace (smallest singular vector) of face normals."""
    if len(normals) < 4:
        return init_axis
    w = np.sqrt(np.maximum(areas, 1e-12))
    wn = normals * w[:, None]
    try:
        _, _, vt = np.linalg.svd(wn, full_matrices=False)
    except np.linalg.LinAlgError:
        return init_axis
    refined = _canonicalize_axis(vt[-1])
    if abs(float(np.dot(refined, init_axis))) < 0.9:
        return init_axis
    return refined


def _extract_orthogonal_cylinder_axes(
    f_idx: np.ndarray,
    mesh,
    loop_circles: list[_LoopCircle],
    cfg,
) -> list[np.ndarray]:
    """Extract 2~3 orthogonal primary cylinder axes via face normal pair cross-product clustering."""
    normals = mesh.face_normals[f_idx]
    areas = mesh.face_areas[f_idx]
    n_faces = len(f_idx)
    total_area = float(np.sum(areas))
    if n_faces < 12 or total_area <= 1e-6:
        return []

    # 1) Build face pairs: internal adjacent pairs + deterministic strided global pairs
    adj_i, adj_j = _local_adjacency_pairs(f_idx, mesh)

    max_sample = min(n_faces, 160)
    sample_idx = np.linspace(0, n_faces - 1, max_sample, dtype=np.int64)
    gi, gj = np.triu_indices(len(sample_idx), k=1)
    pair_i = np.concatenate([adj_i, sample_idx[gi]])
    pair_j = np.concatenate([adj_j, sample_idx[gj]])

    if len(pair_i) == 0:
        return []

    cross = np.cross(normals[pair_i], normals[pair_j])
    norms = np.linalg.norm(cross, axis=1)
    valid = norms > 0.12  # ~7 degrees between normals
    if int(np.sum(valid)) < 8:
        return []

    dirs = cross[valid] / norms[valid, None]
    w = np.sqrt(np.maximum(areas[pair_i[valid]] * areas[pair_j[valid]], 1e-12)) * norms[valid]

    # Build candidate pool: canonical axes + boundary loop normals + top/strided cross-product dirs
    cand_list: list[np.ndarray] = [
        np.array([1.0, 0.0, 0.0], dtype=np.float64),
        np.array([0.0, 1.0, 0.0], dtype=np.float64),
        np.array([0.0, 0.0, 1.0], dtype=np.float64),
    ]
    for lc in loop_circles:
        cand_list.append(lc.normal)

    n_dirs = len(dirs)
    if n_dirs <= 250:
        cand_list.append(dirs)
    else:
        top_k = np.argpartition(w, -150)[-150:]
        stride_k = np.linspace(0, n_dirs - 1, 120, dtype=np.int64)
        cand_list.append(dirs[np.unique(np.concatenate([top_k, stride_k]))])

    candidates = np.vstack([c.reshape(-1, 3) for c in cand_list])
    cos_cluster = float(np.cos(np.deg2rad(8.0)))
    sin_ortho = float(np.sin(np.deg2rad(12.0)))

    # Axis 1
    res1 = _weighted_axis_mode(dirs, w, candidates, cos_cluster)
    if res1 is None:
        return []
    a1, score1 = res1

    # Axis 2: orthogonal to a1
    cand_orth1 = candidates[np.abs(candidates @ a1) < sin_ortho]
    dir_orth1_mask = np.abs(dirs @ a1) < sin_ortho
    if len(cand_orth1) == 0 or int(np.sum(dir_orth1_mask)) < 4:
        return []

    res2 = _weighted_axis_mode(dirs[dir_orth1_mask], w[dir_orth1_mask], cand_orth1, cos_cluster)
    if res2 is None:
        return []
    a2, score2 = res2
    if score2 < score1 * 0.015:
        return []

    axes: list[np.ndarray] = [a1, a2]

    # Axis 3: mutually orthogonal a1 x a2, if supported by exclusive faces
    a3_cand = _canonicalize_axis(np.cross(a1, a2))
    sin_perp = float(np.sin(np.deg2rad(14.0)))
    sin_excl = float(np.sin(np.deg2rad(16.0)))
    excl3 = (
        (np.abs(normals @ a3_cand) < sin_perp)
        & (np.abs(normals @ a1) > sin_excl)
        & (np.abs(normals @ a2) > sin_excl)
    )
    if int(np.sum(excl3)) >= 6 and float(np.sum(areas[excl3])) >= total_area * 0.03:
        a3 = _refine_axis_from_normals(normals[excl3], areas[excl3], a3_cand)
        if abs(float(np.dot(a3, a1))) < sin_ortho and abs(float(np.dot(a3, a2))) < sin_ortho:
            axes.append(a3)

    # Refine each axis using its exclusive faces (perpendicular to self, not perpendicular to others)
    refined_axes: list[np.ndarray] = []
    for k, ax in enumerate(axes):
        excl_mask = np.abs(normals @ ax) < sin_perp
        for j, other in enumerate(axes):
            if j != k:
                excl_mask &= np.abs(normals @ other) > sin_excl
        if int(np.sum(excl_mask)) >= 6 and float(np.sum(areas[excl_mask])) >= total_area * 0.03:
            ax = _refine_axis_from_normals(normals[excl_mask], areas[excl_mask], ax)
            refined_axes.append(ax)
        else:
            # Insufficient exclusive face support -> drop this axis
            continue

    if len(refined_axes) < 2:
        return []

    # Optional canonical snapping and exact orthogonalization within tolerance
    reg_tol_deg = float(getattr(cfg, "regularize_angle_tol_deg", 3.0)) if cfg is not None else 3.0
    snap_tol = min(reg_tol_deg, 1.5)
    ortho_tol_sin = float(np.sin(np.deg2rad(min(reg_tol_deg, 3.0))))

    final_axes: list[np.ndarray] = []
    for ax in refined_axes:
        ax = _snap_axis_if_canonical(ax, tol_deg=snap_tol)
        # Gram-Schmidt orthogonalization against previously accepted axes if nearly orthogonal
        for prev in final_axes:
            dot = float(np.dot(ax, prev))
            if abs(dot) < ortho_tol_sin:
                ax = ax - dot * prev
                ax = _canonicalize_axis(ax)
        # Ensure still orthogonal to all previous
        if all(abs(float(np.dot(ax, prev))) < sin_ortho for prev in final_axes):
            final_axes.append(ax)

    return final_axes if len(final_axes) >= 2 else []


def _connected_face_components(face_indices: np.ndarray, mesh) -> list[np.ndarray]:
    """Split a subset of global mesh face indices into edge-connected components."""
    fset = set(int(f) for f in face_indices)
    adj: dict[int, list[int]] = {fid: [] for fid in fset}
    la, lb = _local_adjacency_pairs(np.asarray(face_indices, dtype=np.int64), mesh)
    f_list = [int(f) for f in face_indices]
    for i, j in zip(la.tolist(), lb.tolist()):
        ia, ib = f_list[i], f_list[j]
        adj[ia].append(ib)
        adj[ib].append(ia)

    visited: set[int] = set()
    comps: list[np.ndarray] = []
    for fid in face_indices:
        start = int(fid)
        if start in visited:
            continue
        comp: list[int] = []
        q = deque([start])
        visited.add(start)
        while q:
            cur = q.popleft()
            comp.append(cur)
            for nb in adj[cur]:
                if nb not in visited:
                    visited.add(nb)
                    q.append(nb)
        comps.append(np.asarray(comp, dtype=np.int64))
    return comps


def _fit_cylinder_on_faces(
    axis: np.ndarray,
    face_indices: np.ndarray,
    mesh,
    refined_verts: np.ndarray,
) -> tuple[np.ndarray, float, float] | None:
    """Fit cylinder (center_perp, radius, radial_rms) along ``axis`` using Kasa circle fit."""
    if len(face_indices) < 4:
        return None
    v_idx = np.unique(mesh.faces[face_indices].ravel())
    pts = refined_verts[v_idx]
    u, v = orthonormal_axes(axis)
    x = pts @ u
    y = pts @ v
    fit = _kasa_circle_fit_2d(x, y)
    if fit is None:
        return None
    cx, cy, r, rms = fit
    if r < 0.2:
        return None

    # Outlier trim pass (if minor bevel/seam vertices perturb the fit)
    radii = np.hypot(x - cx, y - cy)
    res = np.abs(radii - r)
    inliers = res <= max(0.5, 0.05 * r)
    if int(np.sum(inliers)) >= 6 and int(np.sum(inliers)) < len(x):
        fit2 = _kasa_circle_fit_2d(x[inliers], y[inliers])
        if fit2 is not None and fit2[2] >= 0.2:
            cx, cy, r, rms = fit2

    center_perp = cx * u + cy * v
    return center_perp, r, rms


def _closest_axial_param(
    p1: np.ndarray,
    d1: np.ndarray,
    p2: np.ndarray,
    d2: np.ndarray,
) -> float | None:
    """Return parameter ``t1`` along line ``p1 + t1 * d1`` closest to line ``p2 + t2 * d2``."""
    b = float(np.dot(d1, d2))
    denom = 1.0 - b * b
    if denom < 1e-6:
        return None
    w0 = p1 - p2
    d = float(np.dot(d1, w0))
    e = float(np.dot(d2, w0))
    return (b * e - d) / denom


def _point_to_axis_dist(pts: np.ndarray, center_perp: np.ndarray, axis: np.ndarray) -> np.ndarray:
    """Compute perpendicular distance from 3D points ``(N, 3)`` to cylinder axis."""
    rel = pts - center_perp[None, :]
    proj = (rel @ axis)[:, None] * axis[None, :]
    return np.linalg.norm(rel - proj, axis=1)


def _fit_branch_cylinders(
    axes: list[np.ndarray],
    f_idx: np.ndarray,
    mesh,
    refined_verts: np.ndarray,
    loop_circles: list[_LoopCircle],
    cfg,
) -> list[_CylinderBranch] | None:
    """Fit individual branch cylinders via 2-pass Kasa circle fitting and determine axial spans."""
    normals = mesh.face_normals[f_idx]
    areas = mesh.face_areas[f_idx]
    centroids = mesh.face_centroids[f_idx]
    total_area = float(np.sum(areas))

    sin_perp = float(np.sin(np.deg2rad(14.0)))
    sin_excl = float(np.sin(np.deg2rad(16.0)))

    # Pass 1: Fit initial cylinders from exclusive faces per axis
    initial_cyls: list[tuple[np.ndarray, np.ndarray, float]] = []  # (axis, center_perp, radius)
    for k, ax in enumerate(axes):
        excl_mask = np.abs(normals @ ax) < sin_perp
        for j, other in enumerate(axes):
            if j != k:
                excl_mask &= np.abs(normals @ other) > sin_excl
        excl_fids = f_idx[excl_mask]
        if len(excl_fids) < 6:
            return None

        single_fit = _fit_cylinder_on_faces(ax, excl_fids, mesh, refined_verts)
        if single_fit is not None and single_fit[2] <= max(0.45, 0.045 * single_fit[1]):
            initial_cyls.append((ax, single_fit[0], single_fit[1]))
        else:
            # Try splitting parallel branches along the same axis via connected components
            comps = _connected_face_components(excl_fids, mesh)
            added = 0
            for comp in comps:
                if len(comp) < 6:
                    continue
                cfit = _fit_cylinder_on_faces(ax, comp, mesh, refined_verts)
                if cfit is not None and cfit[2] <= max(0.45, 0.045 * cfit[1]):
                    initial_cyls.append((ax, cfit[0], cfit[1]))
                    added += 1
            if added == 0:
                return None

    if len(initial_cyls) < 2:
        return None

    # Pass 2: Assign every face in region to its best matching cylinder (radial distance + normal)
    n_cyls = len(initial_cyls)
    sin_assign = float(np.sin(np.deg2rad(22.0)))
    dist_matrix = np.full((len(f_idx), n_cyls), np.inf, dtype=np.float64)
    for m, (ax, c_perp, r) in enumerate(initial_cyls):
        norm_ok = np.abs(normals @ ax) < sin_assign
        if np.any(norm_ok):
            d_rad = np.abs(_point_to_axis_dist(centroids[norm_ok], c_perp, ax) - r)
            dist_matrix[norm_ok, m] = d_rad

    best_cyl = np.argmin(dist_matrix, axis=1)
    best_dist = dist_matrix[np.arange(len(f_idx)), best_cyl]

    # Refit each cylinder on its full assigned face set
    branches: list[_CylinderBranch] = []
    explained_area = 0.0
    for m, (ax, init_c, init_r) in enumerate(initial_cyls):
        rad_tol = max(0.55, 0.055 * init_r)
        mask_m = (best_cyl == m) & (best_dist <= rad_tol)
        fids_m = f_idx[mask_m]
        if len(fids_m) < 6:
            continue
        refit = _fit_cylinder_on_faces(ax, fids_m, mesh, refined_verts)
        if refit is None:
            continue
        c_perp, r, rms = refit
        if rms > max(0.5, 0.05 * r):
            return None
        explained_area += float(np.sum(areas[mask_m]))
        v_idx_m = np.unique(mesh.faces[fids_m].ravel())
        t_vals = (refined_verts[v_idx_m] - c_perp[None, :]) @ ax
        branches.append(
            _CylinderBranch(
                axis=ax,
                center_perp=c_perp,
                radius=r,
                t_min=float(np.min(t_vals)),
                t_max=float(np.max(t_vals)),
                face_indices=fids_m,
                rms_error=rms,
            )
        )

    if len(branches) < 2:
        return None
    if explained_area < total_area * 0.85:
        return None

    # Snap nearly equal radii (avoid tiny numerical step on equal-radius crosses)
    for i in range(len(branches)):
        for j in range(i + 1, len(branches)):
            r_mean = 0.5 * (branches[i].radius + branches[j].radius)
            if abs(branches[i].radius - branches[j].radius) <= max(0.02, 0.002 * r_mean):
                branches[i].radius = r_mean
                branches[j].radius = r_mean

    # Match planar circular boundary loops to branch open ends
    cos_loop = float(np.cos(np.deg2rad(10.0)))
    for br in branches:
        span = max(br.t_max - br.t_min, 1e-3)
        end_tol = max(1.5, 0.15 * span)
        for lc in loop_circles:
            if abs(float(np.dot(lc.normal, br.axis))) < cos_loop:
                continue
            perp_dist = float(_point_to_axis_dist(lc.center[None, :], br.center_perp, br.axis)[0])
            if perp_dist > max(1.0, 0.12 * br.radius):
                continue
            if abs(lc.radius - br.radius) > max(1.0, 0.12 * br.radius):
                continue
            t_loop = float(np.dot(lc.center - br.center_perp, br.axis))
            if abs(t_loop - br.t_min) <= end_tol:
                br.t_min = t_loop
                br.has_min_loop = True
            elif abs(t_loop - br.t_max) <= end_tol:
                br.t_max = t_loop
                br.has_max_loop = True

    # Extend internal junction ends (without boundary loop) inward to the intersecting axis centerline
    for i, br in enumerate(branches):
        if br.has_min_loop and br.has_max_loop:
            continue
        t_ints: list[float] = []
        for j, other in enumerate(branches):
            if i == j:
                continue
            t_int = _closest_axial_param(br.center_perp, br.axis, other.center_perp, other.axis)
            if t_int is not None:
                t_ints.append(t_int)
        if not t_ints:
            continue
        if not br.has_min_loop:
            below = [t for t in t_ints if t <= br.t_min + br.radius * 0.5]
            if below:
                # Choose the intersection centerline closest to br.t_min
                t_target = max(below)
                br.t_min = min(br.t_min, t_target)
        if not br.has_max_loop:
            above = [t for t in t_ints if t >= br.t_max - br.radius * 0.5]
            if above:
                t_target = min(above)
                br.t_max = max(br.t_max, t_target)

    for br in branches:
        if br.t_max - br.t_min <= 1e-3:
            return None

    return branches


def _is_inward_bore(branches: list[_CylinderBranch], mesh) -> bool:
    """Determine whether the region's mesh normals point inward (bore) or outward (outer wall)."""
    dots_weighted = 0.0
    for br in branches:
        centroids = mesh.face_centroids[br.face_indices]
        normals = mesh.face_normals[br.face_indices]
        areas = mesh.face_areas[br.face_indices]
        rel = centroids - br.center_perp[None, :]
        proj = (rel @ br.axis)[:, None] * br.axis[None, :]
        rad_out = rel - proj
        rad_len = np.linalg.norm(rad_out, axis=1, keepdims=True)
        rad_unit = rad_out / np.maximum(rad_len, 1e-12)
        dots_weighted += float(np.sum(np.sum(normals * rad_unit, axis=1) * areas))
    return dots_weighted < 0.0


def _fuse_cylinders_and_extract_walls(
    branches: list[_CylinderBranch],
    is_bore: bool,
) -> list[TopoDS_Shape] | None:
    """Build analytical cylinder solids, fuse them via ``BRepAlgoAPI_Fuse``, and extract side walls."""
    solids: list[TopoDS_Shape] = []
    for br in branches:
        p_start = br.center_perp + br.t_min * br.axis
        height = float(br.t_max - br.t_min)
        try:
            ax2 = gp_Ax2(to_pnt(p_start), to_dir(br.axis))
            cyl = BRepPrimAPI_MakeCylinder(ax2, float(br.radius), height).Shape()
        except Exception:
            return None
        if is_null_handle(cyl):
            return None
        solids.append(cyl)

    fused = solids[0]
    for nxt in solids[1:]:
        try:
            op = BRepAlgoAPI_Fuse(fused, nxt)
            if hasattr(op, "SetFuzzyValue"):
                op.SetFuzzyValue(1e-4)
            op.Build()
            if not op.IsDone():
                return None
            fused = op.Shape()
            if is_null_handle(fused):
                return None
        except Exception:
            return None

    cyl_faces: list[TopoDS_Shape] = []
    exp = TopExp_Explorer(fused, TopAbs_FACE)
    while exp.More():
        face = as_face(exp.Current())
        exp.Next()
        if is_null_handle(face):
            continue
        try:
            stype = BRepAdaptor_Surface(face).GetType()
        except Exception:
            continue
        if stype != GeomAbs_Cylinder:
            continue
        if not BRepCheck_Analyzer(face).IsValid():
            try:
                sf = ShapeFix_Face(face)
                sf.Perform()
                fixed = sf.Face()
                if not is_null_handle(fixed) and BRepCheck_Analyzer(fixed).IsValid():
                    face = fixed
                else:
                    return None
            except Exception:
                return None
        if is_bore:
            face.Reverse()
        cyl_faces.append(face)

    return cyl_faces if len(cyl_faces) >= 2 else None


def _validate_reconstructed_faces(
    faces: list[TopoDS_Shape],
    region,
    mesh,
    refined_verts: np.ndarray,
    area_tol: float = 0.08,
) -> tuple[bool, dict[str, Any]]:
    """Validate reconstructed cylindrical faces: BRepCheck, bbox via ``bbox_bounds``, and area."""
    metrics: dict[str, Any] = {
        "brep_valid": False,
        "reconstructed_area": 0.0,
        "region_area": float(region.area),
        "area_rel_error": 1.0,
        "bbox_ok": False,
    }
    if not faces:
        return False, metrics

    total_area = 0.0
    box = Bnd_Box()
    for face in faces:
        if not BRepCheck_Analyzer(face).IsValid():
            return False, metrics
        props = GProp_GProps()
        surface_properties(face, props)
        area = float(props.Mass())
        if not np.isfinite(area) or area <= 1e-6:
            return False, metrics
        total_area += area
        _add_shape_to_box(face, box)

    metrics["brep_valid"] = True
    metrics["reconstructed_area"] = total_area

    if region.area <= 1e-6:
        return False, metrics
    area_rel_err = abs(total_area - float(region.area)) / float(region.area)
    metrics["area_rel_error"] = area_rel_err
    if area_rel_err > area_tol:
        return False, metrics

    if box.IsVoid():
        return False, metrics
    xmin, ymin, zmin, xmax, ymax, zmax = bbox_bounds(box)
    fmin = np.array([xmin, ymin, zmin], dtype=np.float64)
    fmax = np.array([xmax, ymax, zmax], dtype=np.float64)
    if not (np.all(np.isfinite(fmin)) and np.all(np.isfinite(fmax))):
        return False, metrics

    reg_verts = refined_verts[np.unique(mesh.faces[region.face_indices].ravel())]
    rmin = reg_verts.min(axis=0)
    rmax = reg_verts.max(axis=0)
    reg_diag = float(np.linalg.norm(rmax - rmin))
    margin = max(1.5, reg_diag * 0.05)

    bbox_ok = bool(
        np.all(fmin >= rmin - margin)
        and np.all(fmax <= rmax + margin)
        and np.all(rmin >= fmin - margin)
        and np.all(rmax <= fmax + margin)
    )
    metrics["bbox_ok"] = bbox_ok
    if not bbox_ok:
        return False, metrics

    return True, metrics


def analyze_intersecting_cylinders(
    region,
    mesh,
    refined_verts: np.ndarray,
    cfg=None,
) -> tuple[list[TopoDS_Shape] | None, dict[str, Any]]:
    """Run intersecting-cylinder reconstruction and return ``(faces_or_None, diagnostics)``."""
    diag: dict[str, Any] = {
        "num_cylinders": 0,
        "num_faces": 0,
        "is_bore": False,
        "brep_valid": False,
        "area_rel_error": None,
        "reconstructed_area": None,
        "region_area": float(getattr(region, "area", 0.0)),
        "bbox_ok": False,
    }

    if len(region.boundary_loops) < 3 or len(region.face_indices) < 24 or region.area <= 1e-3:
        return None, diag

    f_idx = np.asarray(region.face_indices, dtype=np.int64)

    # Fit planar circular boundary loops (used for axis seeding and exact axial end snapping)
    loop_circles: list[_LoopCircle] = []
    for loop in region.boundary_loops:
        l_arr = np.asarray(loop, dtype=np.int64)
        if len(l_arr) < 6:
            continue
        lc = _fit_3d_circle_loop(refined_verts[l_arr])
        if lc is not None:
            loop_circles.append(lc)

    # Step 1: Extract 2~3 orthogonal primary cylinder axes via face normal pair cross-product clustering
    axes = _extract_orthogonal_cylinder_axes(f_idx, mesh, loop_circles, cfg)
    if len(axes) < 2:
        return None, diag

    # Step 2: Fit each branch cylinder with Kasa circle fit and determine axial spans
    branches = _fit_branch_cylinders(axes, f_idx, mesh, refined_verts, loop_circles, cfg)
    if not branches:
        return None, diag
    diag["num_cylinders"] = len(branches)

    # Step 3: Build OCCT cylinder solids, fuse for exact analytical intersection curves, extract side walls
    is_bore = _is_inward_bore(branches, mesh)
    diag["is_bore"] = is_bore
    faces = _fuse_cylinders_and_extract_walls(branches, is_bore=is_bore)
    if not faces:
        return None, diag

    # Step 4: Validate topology, bounding box, and area error (<= 8%)
    ok, val_metrics = _validate_reconstructed_faces(faces, region, mesh, refined_verts, area_tol=0.08)
    diag.update(val_metrics)
    if not ok:
        return None, diag

    diag["num_faces"] = len(faces)
    return faces, diag


def try_build_intersecting_cylinder_faces(
    region,
    mesh,
    refined_verts: np.ndarray,
    cfg=None,
) -> list[TopoDS_Shape] | None:
    """Reconstruct exact analytical cylindrical faces with intersection curves (相贯线).

    Targets high-error, multi-loop (``len(region.boundary_loops) >= 3``) compound
    regions of 2~3 orthogonal intersecting cylinders (e.g., T-junctions, 4-way
    cross fittings, and hydraulic valve block cross-holes).

    Parameters
    ----------
    region : FaceRegion
        Segmented mesh region with ``boundary_loops`` and ``face_indices``.
    mesh : MeshData
        Triangle mesh containing ``faces``, ``face_normals``, ``face_areas``,
        ``face_centroids``, and ``face_adjacency``.
    refined_verts : np.ndarray
        Refined vertex coordinates ``(N, 3)`` in mm.
    cfg : PipelineConfig | None
        Pipeline configuration (used for regularization angle tolerance).

    Returns
    -------
    list[TopoDS_Shape] | None
        List of validated analytical cylindrical ``TopoDS_Face`` shapes on success,
        or ``None`` if the region is not an orthogonal intersecting-cylinder compound
        or fails validation.
    """
    faces, _ = analyze_intersecting_cylinders(region, mesh, refined_verts, cfg)
    return faces


__all__ = [
    "analyze_intersecting_cylinders",
    "try_build_intersecting_cylinder_faces",
]
