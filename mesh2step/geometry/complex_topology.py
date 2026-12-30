"""Complex topology reconstruction for Mesh2STEP V2.0 (Direction 1).

Provides three composable, backend-agnostic (OCP) capabilities:
1. Tangent plane-cylinder region splitting (`split_tangent_plane_cylinder_regions`)
   for smooth G1 transitions (e.g. slotted lugs / racetrack ears) where no sharp
   dihedral edge separates planar and cylindrical patches.
2. Oblique-cut 2D ellipse detection & exact OCCT `gp_Elips` wire construction
   (`fit_2d_ellipse_check`, `build_plane_ellipse_wire`).
3. Analytic surface-surface intersection projection & smooth 3D intersection
   edge construction (`build_surface_intersection_wire_points`,
   `build_smooth_3d_intersection_edge`).
"""

from __future__ import annotations

from collections import defaultdict, deque
from typing import Any

import numpy as np

from .fitting import fit_region_primitive
from ..core.occ_compat import (
    BRepBuilderAPI_MakeEdge,
    BRepBuilderAPI_MakeWire,
    BRepCheck_Analyzer,
    Geom_ConicalSurface,
    Geom_CylindricalSurface,
    Geom_Plane,
    Geom_SphericalSurface,
    Geom_ToroidalSurface,
    gp_Ax2,
    gp_Ax3,
    gp_Dir,
    gp_Pnt,
)
from .segmentation import _build_face_graph, _extract_boundary_loops
from ..core.types import FaceRegion, MeshData, PipelineConfig, PrimitiveFit, PrimitiveType

# ---------------------------------------------------------------------------
# Additional OCCT imports (cadquery-ocp / OCP 7.8+ compatible)
# ---------------------------------------------------------------------------

from OCP.GeomAbs import GeomAbs_C1, GeomAbs_C2
from OCP.GeomAPI import GeomAPI_IntSS, GeomAPI_PointsToBSpline
from OCP.gp import gp_Elips

try:
    from OCP.TColgp import TColgp_Array1OfPnt as _Array1OfPnt
except ImportError:
    from OCP.collections import Array1_gp_Pnt as _Array1OfPnt


# ---------------------------------------------------------------------------
# Internal geometry helpers
# ---------------------------------------------------------------------------


def _to_pnt(p: np.ndarray) -> gp_Pnt:
    return gp_Pnt(float(p[0]), float(p[1]), float(p[2]))


def _to_dir(d: np.ndarray) -> gp_Dir:
    n = float(np.linalg.norm(d))
    if n < 1e-12:
        return gp_Dir(0.0, 0.0, 1.0)
    u = d / n
    return gp_Dir(float(u[0]), float(u[1]), float(u[2]))


def _orthonormal_axes(z_axis: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    z = np.asarray(z_axis, dtype=np.float64)
    z = z / (float(np.linalg.norm(z)) + 1e-12)
    ref = np.array([1.0, 0.0, 0.0]) if abs(z[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
    x = np.cross(ref, z)
    x /= float(np.linalg.norm(x)) + 1e-12
    y = np.cross(z, x)
    y /= float(np.linalg.norm(y)) + 1e-12
    return x, y, z


def _surface_sdf_and_normal(p: np.ndarray, fit: PrimitiveFit) -> tuple[float, np.ndarray]:
    """Return signed distance f(p) and unit outward gradient grad(f) for an analytic PrimitiveFit."""
    if fit.ptype == PrimitiveType.PLANE:
        o = np.asarray(fit.params["origin"], dtype=np.float64)
        n = np.asarray(fit.params["normal"], dtype=np.float64)
        n = n / (float(np.linalg.norm(n)) + 1e-12)
        return float(np.dot(p - o, n)), n

    if fit.ptype == PrimitiveType.CYLINDER:
        o = np.asarray(fit.params["origin"], dtype=np.float64)
        a = np.asarray(fit.params["axis"], dtype=np.float64)
        a = a / (float(np.linalg.norm(a)) + 1e-12)
        r = float(fit.params["radius"])
        d = p - o
        radial = d - float(np.dot(d, a)) * a
        nr = float(np.linalg.norm(radial))
        n = radial / (nr + 1e-12)
        return nr - r, n

    if fit.ptype == PrimitiveType.SPHERE:
        c = np.asarray(fit.params["center"], dtype=np.float64)
        r = float(fit.params["radius"])
        v = p - c
        nv = float(np.linalg.norm(v))
        n = v / (nv + 1e-12)
        return nv - r, n

    if fit.ptype == PrimitiveType.CONE:
        o = np.asarray(fit.params["origin"], dtype=np.float64)
        a = np.asarray(fit.params["axis"], dtype=np.float64)
        a = a / (float(np.linalg.norm(a)) + 1e-12)
        r_ref = float(fit.params["ref_radius"])
        alpha = float(fit.params["half_angle"])
        d = p - o
        h = float(np.dot(d, a))
        radial = d - h * a
        nr = float(np.linalg.norm(radial))
        r_dir = radial / (nr + 1e-12)
        signed_dist = (nr - r_ref) * np.cos(alpha) - h * np.sin(alpha)
        n = r_dir * np.cos(alpha) - a * np.sin(alpha)
        n = n / (float(np.linalg.norm(n)) + 1e-12)
        return float(signed_dist), n

    if fit.ptype == PrimitiveType.TORUS:
        c = np.asarray(fit.params["center"], dtype=np.float64)
        a = np.asarray(fit.params["axis"], dtype=np.float64)
        a = a / (float(np.linalg.norm(a)) + 1e-12)
        R = float(fit.params["major_radius"])
        r = float(fit.params["minor_radius"])
        d = p - c
        h = float(np.dot(d, a))
        rad = d - h * a
        nr = float(np.linalg.norm(rad))
        spine = c + R * (rad / (nr + 1e-12))
        tv = p - spine
        nt = float(np.linalg.norm(tv))
        n = tv / (nt + 1e-12)
        return nt - r, n

    return 0.0, np.zeros(3, dtype=np.float64)


def _project_point_onto_fit(p: np.ndarray, fit: PrimitiveFit) -> np.ndarray:
    """Orthogonally project a 3D point onto the analytic surface of `fit`."""
    dist, n = _surface_sdf_and_normal(p, fit)
    return p - dist * n


def _fit_to_geom_surface(fit: PrimitiveFit):
    """Convert an analytic PrimitiveFit into an OCCT Geom_Surface (or None if unsupported)."""
    if fit.ptype == PrimitiveType.PLANE:
        x_ax, _, z_ax = _orthonormal_axes(fit.params["normal"])
        return Geom_Plane(gp_Ax3(_to_pnt(fit.params["origin"]), _to_dir(z_ax), _to_dir(x_ax)))
    if fit.ptype == PrimitiveType.CYLINDER:
        x_ax, _, z_ax = _orthonormal_axes(fit.params["axis"])
        return Geom_CylindricalSurface(
            gp_Ax3(_to_pnt(fit.params["origin"]), _to_dir(z_ax), _to_dir(x_ax)),
            float(fit.params["radius"]),
        )
    if fit.ptype == PrimitiveType.CONE:
        x_ax, _, z_ax = _orthonormal_axes(fit.params["axis"])
        return Geom_ConicalSurface(
            gp_Ax3(_to_pnt(fit.params["origin"]), _to_dir(z_ax), _to_dir(x_ax)),
            float(fit.params["half_angle"]),
            float(fit.params["ref_radius"]),
        )
    if fit.ptype == PrimitiveType.SPHERE:
        return Geom_SphericalSurface(
            gp_Ax3(_to_pnt(fit.params["center"]), gp_Dir(0.0, 0.0, 1.0)),
            float(fit.params["radius"]),
        )
    if fit.ptype == PrimitiveType.TORUS:
        x_ax, _, z_ax = _orthonormal_axes(fit.params["axis"])
        return Geom_ToroidalSurface(
            gp_Ax3(_to_pnt(fit.params["center"]), _to_dir(z_ax), _to_dir(x_ax)),
            float(fit.params["major_radius"]),
            float(fit.params["minor_radius"]),
        )
    return None


def _rebuild_regions_and_rag(
    mesh: MeshData, face_labels: np.ndarray
) -> tuple[list[FaceRegion], dict[int, set[int]], np.ndarray]:
    """Re-index face_labels contiguously 0..R-1 and construct FaceRegion list + RAG."""
    unique_labels = np.unique(face_labels)
    remap = {int(old): new for new, old in enumerate(unique_labels)}
    new_labels = np.asarray([remap[int(x)] for x in face_labels], dtype=np.int64)

    rag: dict[int, set[int]] = {i: set() for i in range(len(unique_labels))}
    for f0, f1 in mesh.face_adjacency:
        r0, r1 = int(new_labels[f0]), int(new_labels[f1])
        if r0 != r1:
            rag[r0].add(r1)
            rag[r1].add(r0)

    regions: list[FaceRegion] = []
    for rid in range(len(unique_labels)):
        f_idx = np.where(new_labels == rid)[0]
        r_area = float(mesh.face_areas[f_idx].sum())
        w_normal = (mesh.face_normals[f_idx] * mesh.face_areas[f_idx, None]).sum(axis=0)
        n_norm = float(np.linalg.norm(w_normal))
        mean_normal = w_normal / n_norm if n_norm > 1e-12 else mesh.face_normals[f_idx[0]]
        loops = _extract_boundary_loops(mesh, f_idx)
        regions.append(
            FaceRegion(
                region_id=rid,
                face_indices=f_idx,
                area=r_area,
                mean_normal=mean_normal,
                boundary_loops=loops,
                neighbor_ids=set(rag[rid]),
            )
        )
    return regions, rag, new_labels


# ---------------------------------------------------------------------------
# 1. Tangent Plane-Cylinder Region Splitting (G1 smooth transitions)
# ---------------------------------------------------------------------------


def split_tangent_plane_cylinder_regions(
    mesh: MeshData,
    regions: list[FaceRegion],
    rag: dict[int, set[int]],
    face_labels: np.ndarray,
    cfg: PipelineConfig | None = None,
    coplanar_angle_deg: float = 0.8,
) -> tuple[list[FaceRegion], dict[int, set[int]], np.ndarray]:
    """Split mixed G1-tangent regions (e.g. slotted lugs / racetrack ears) into
    independent planar and curved sub-regions.

    When a flat plane meets a semi-cylinder smoothly (dihedral angle < sharp_angle_deg),
    standard region growing merges the entire loop into one region. This function:
      1. Skips regions that already fit a single analytic primitive cleanly.
      2. Extracts coplanar connected components (internal dihedral < `coplanar_angle_deg`,
         face count >= 2) that represent true planar patches — either containing strictly
         interior flat faces (local neighborhood max dihedral < `coplanar_angle_deg`) or
         forming macroscopic flat quads (>= 3x median coplanar-strip area, >= 5% region area).
      3. Splits the remaining curved faces into connected components (e.g. separate
         semi-cylinders), merges any tiny fragments, and rebuilds `regions, rag, face_labels`.
    """
    cfg = cfg or PipelineConfig()
    adj = None
    coplanar_rad = float(np.deg2rad(coplanar_angle_deg))
    normal_dev_rad = float(np.deg2rad(coplanar_angle_deg * 1.5))

    new_labels = face_labels.copy()
    next_label = int(new_labels.max()) + 1 if len(new_labels) > 0 else 0
    any_split = False

    for reg in regions:
        f_indices = reg.face_indices
        if len(f_indices)>max(1000,int(cfg.max_speculative_region_faces)):
            # Avoid allocating a Python graph for a giant unresolved
            # terrain/scan surface. The main analytic fit still runs.
            continue
        if len(f_indices) < 4:
            continue

        # Skip regions that are already globally planar
        reg_normals = mesh.face_normals[f_indices]
        dots = np.clip(reg_normals @ reg.mean_normal, -1.0, 1.0)
        if float(np.max(np.arccos(dots))) <= np.deg2rad(1.5):
            continue

        # Skip regions that already fit a single analytic primitive cleanly (prevents
        # false splits on pure cylinders, cones, spheres, or tori)
        whole_fit = fit_region_primitive(mesh, reg, cfg)
        if (
            whole_fit.rms_error <= cfg.rms_threshold_mm
            and float(whole_fit.params.get("normal_rms_deg", 99.0)) <= 5.0
        ):
            continue

        if adj is None:
            adj = _build_face_graph(mesh)
        fset = set(int(x) for x in f_indices)

        # Compute per-face max in-region non-sharp dihedral angle
        max_local_ang: dict[int, float] = {}
        has_curved_edge = False
        for fi in fset:
            in_angs = [ang for nb, ang, is_sharp in adj[fi] if nb in fset and not is_sharp]
            m_ang = max(in_angs) if in_angs else 0.0
            max_local_ang[fi] = m_ang
            if m_ang >= coplanar_rad:
                has_curved_edge = True

        if not has_curved_edge:
            continue

        # Extract coplanar connected components (edges with dihedral < coplanar_rad)
        visited: set[int] = set()
        coplanar_comps: list[list[int]] = []
        # Process larger faces first for deterministic seeding
        ordered_faces = sorted(fset, key=lambda fi: -float(mesh.face_areas[fi]))
        for seed in ordered_faces:
            if seed in visited:
                continue
            comp = [seed]
            visited.add(seed)
            n_sum = mesh.face_normals[seed] * float(mesh.face_areas[seed])
            q = deque([seed])
            while q:
                u = q.popleft()
                mean_n = n_sum / (float(np.linalg.norm(n_sum)) + 1e-12)
                for v, ang, is_sharp in adj[u]:
                    if v not in fset or v in visited or is_sharp:
                        continue
                    if ang >= coplanar_rad:
                        continue
                    dev = float(np.arccos(np.clip(np.dot(mesh.face_normals[v], mean_n), -1.0, 1.0)))
                    if dev <= normal_dev_rad:
                        visited.add(v)
                        comp.append(v)
                        n_sum = n_sum + mesh.face_normals[v] * float(mesh.face_areas[v])
                        q.append(v)
            coplanar_comps.append(comp)

        if len(coplanar_comps) <= 1:
            continue

        comp_areas = [float(mesh.face_areas[c].sum()) for c in coplanar_comps]
        median_comp_area = float(np.median(comp_areas))

        # Classify true planar subsets vs. narrow curved cylinder strips or flat islands inside smooth lofts.
        # A genuine G1-tangent planar wall (e.g. slotted lug / racetrack ear / rounded-rect flange)
        # ALWAYS touches sharp CAD boundary edges (top/bottom faces); never punch interior islands
        # (n_sharp == 0) out of smooth doubly-curved lofts (square-to-round transitions, ducts)!
        planar_comps: list[list[int]] = []
        for comp, c_area in zip(coplanar_comps, comp_areas):
            if len(comp) < 2:
                continue
            comp_set = set(comp)
            n_sharp_ext = 0
            for fi in comp:
                for nb, _ang, is_sharp in adj[fi]:
                    if nb not in comp_set and is_sharp:
                        n_sharp_ext += 1
            if n_sharp_ext < 2 and not (n_sharp_ext >= 1 and c_area >= 0.15 * reg.area and len(comp) >= 4):
                continue
            has_interior_flat = any(max_local_ang[fi] < coplanar_rad for fi in comp)
            is_macro_flat_quad = (
                c_area >= 3.0 * median_comp_area
                and c_area >= 0.05 * reg.area
            )
            if has_interior_flat or is_macro_flat_quad:
                planar_comps.append(comp)

        if not planar_comps:
            continue

        planar_faces = {fi for comp in planar_comps for fi in comp}
        curved_faces = fset - planar_faces
        if len(curved_faces) < cfg.min_region_faces:
            continue

        # Partition remaining curved faces into connected components
        curved_visited: set[int] = set()
        curved_comps: list[list[int]] = []
        for seed in sorted(curved_faces):
            if seed in curved_visited:
                continue
            c_comp = [seed]
            curved_visited.add(seed)
            q = deque([seed])
            while q:
                u = q.popleft()
                for v, _ang, is_sharp in adj[u]:
                    if v in curved_faces and v not in curved_visited and not is_sharp:
                        curved_visited.add(v)
                        c_comp.append(v)
                        q.append(v)
            curved_comps.append(c_comp)

        sub_groups = planar_comps + curved_comps
        if len(sub_groups) < 2:
            continue

        # Assign provisional sub-region labels inside this region
        sub_label_map: dict[int, int] = {}
        group_ids: list[int] = []
        for grp in sub_groups:
            lbl = next_label
            next_label += 1
            group_ids.append(lbl)
            for fi in grp:
                sub_label_map[fi] = lbl

        # Merge any tiny fragment sub-groups back into best adjacent sub-group
        min_area = float(mesh.face_areas.sum()) * cfg.min_region_area_ratio
        for lbl in list(group_ids):
            grp_faces = [fi for fi, l in sub_label_map.items() if l == lbl]
            if not grp_faces:
                continue
            g_area = float(mesh.face_areas[grp_faces].sum())
            if len(grp_faces) >= cfg.min_region_faces and g_area >= min_area:
                continue
            nb_scores: dict[int, float] = defaultdict(float)
            for u in grp_faces:
                for v, ang, is_sharp in adj[u]:
                    if v not in sub_label_map:
                        continue
                    v_lbl = sub_label_map[v]
                    if v_lbl == lbl:
                        continue
                    nb_scores[v_lbl] += (0.2 if is_sharp else 2.0) + max(0.0, float(np.cos(ang)))
            if nb_scores:
                best_nb = max(nb_scores, key=nb_scores.get)
                for u in grp_faces:
                    sub_label_map[u] = best_nb

        # Commit only if we still have >= 2 distinct sub-regions
        if len(set(sub_label_map.values())) >= 2:
            for fi, lbl in sub_label_map.items():
                new_labels[fi] = lbl
            any_split = True

    if not any_split:
        return regions, rag, face_labels

    return _rebuild_regions_and_rag(mesh, new_labels)


# ---------------------------------------------------------------------------
# 2. Direct Least-Squares 2D Ellipse Fitting & OCCT gp_Elips Wire Construction
# ---------------------------------------------------------------------------


def _ellipse_geometric_distances(
    u: np.ndarray, v: np.ndarray, a: float, b: float, n_iter: int = 6
) -> tuple[np.ndarray, np.ndarray]:
    """Compute orthogonal distances from 2D points (u, v) to axis-aligned ellipse (u/a)^2 + (v/b)^2 = 1.

    Returns:
        distances: (N,) Euclidean distances to nearest point on ellipse
        theta: (N,) parametric angles on ellipse
    """
    theta = np.arctan2(v / (b + 1e-12), u / (a + 1e-12))
    c2 = b * b - a * a
    for _ in range(n_iter):
        st = np.sin(theta)
        ct = np.cos(theta)
        g = c2 * st * ct + a * u * st - b * v * ct
        gp = c2 * (ct * ct - st * st) + a * u * ct + b * v * st
        step = np.where(np.abs(gp) > 1e-12, g / gp, 0.0)
        theta = theta - np.clip(step, -0.5, 0.5)
    ex = a * np.cos(theta)
    ey = b * np.sin(theta)
    dists = np.hypot(u - ex, v - ey)
    return dists, theta


def fit_2d_ellipse_check(
    pts_2d: np.ndarray, tol: float = 0.06
) -> tuple[bool, np.ndarray, float, float, float]:
    """Fit a 2D ellipse via numerically stable Halir-Flusser / Fitzgibbon direct least squares.

    Args:
        pts_2d: (N, 2) array of 2D boundary points on a plane.
        tol: Maximum allowed geometric RMS distance (mm).

    Returns:
        (is_ellipse, center_2d, major_radius, minor_radius, angle_rad)
        where `major_radius >= minor_radius > 0` and `angle_rad` is the orientation
        angle (radians) of the major axis in the 2D plane frame.
    """
    pts = np.asarray(pts_2d, dtype=np.float64)
    if pts.ndim != 2 or pts.shape[1] != 2 or len(pts) < 6:
        return False, np.zeros(2, dtype=np.float64), 0.0, 0.0, 0.0

    # Normalize points for numerical stability
    mean = pts.mean(axis=0)
    shifted = pts - mean
    scale = float(np.sqrt(np.mean(np.sum(shifted * shifted, axis=1))))
    if scale < 1e-6:
        return False, np.zeros(2, dtype=np.float64), 0.0, 0.0, 0.0

    xn = shifted[:, 0] / scale
    yn = shifted[:, 1] / scale

    # Halir & Flusser (1998) stable block formulation of Fitzgibbon's direct ellipse fit
    D1 = np.column_stack([xn * xn, xn * yn, yn * yn])
    D2 = np.column_stack([xn, yn, np.ones_like(xn)])
    S1 = D1.T @ D1
    S2 = D1.T @ D2
    S3 = D2.T @ D2

    try:
        T = -np.linalg.pinv(S3) @ S2.T
    except np.linalg.LinAlgError:
        return False, np.zeros(2, dtype=np.float64), 0.0, 0.0, 0.0

    M0 = S1 + S2 @ T
    # Premultiply by C1^{-1} = [[0, 0, 0.5], [0, -1, 0], [0.5, 0, 0]]
    M = np.vstack([0.5 * M0[2, :], -M0[1, :], 0.5 * M0[0, :]])

    try:
        _eigvals, eigvecs = np.linalg.eig(M)
    except np.linalg.LinAlgError:
        return False, np.zeros(2, dtype=np.float64), 0.0, 0.0, 0.0

    # Select eigenvector satisfying ellipse constraint 4*a*c - b^2 > 0
    best_a1 = None
    best_alg_err = float("inf")
    for k in range(3):
        vec = eigvecs[:, k]
        if np.max(np.abs(np.imag(vec))) > 1e-6:
            continue
        v = np.real(vec)
        cond = 4.0 * v[0] * v[2] - v[1] * v[1]
        if cond > 1e-12:
            v = v / np.sqrt(cond)
            a2 = T @ v
            alg_res = D1 @ v + D2 @ a2
            err = float(np.mean(alg_res * alg_res))
            if err < best_alg_err:
                best_alg_err = err
                best_a1 = v

    if best_a1 is None:
        return False, np.zeros(2, dtype=np.float64), 0.0, 0.0, 0.0

    A, B, C = float(best_a1[0]), float(best_a1[1]), float(best_a1[2])
    D, E, F = (float(x) for x in (T @ best_a1))

    # Extract center and semi-axes in normalized coordinates
    denom = B * B - 4.0 * A * C
    if abs(denom) < 1e-12:
        return False, np.zeros(2, dtype=np.float64), 0.0, 0.0, 0.0

    cx_n = (2.0 * C * D - B * E) / denom
    cy_n = (2.0 * A * E - B * D) / denom
    F_center = A * cx_n * cx_n + B * cx_n * cy_n + C * cy_n * cy_n + D * cx_n + E * cy_n + F

    Q = np.array([[A, 0.5 * B], [0.5 * B, C]], dtype=np.float64)
    q_vals, q_vecs = np.linalg.eigh(Q)
    if np.any(np.abs(q_vals) < 1e-12):
        return False, np.zeros(2, dtype=np.float64), 0.0, 0.0, 0.0

    r_sq = -F_center / q_vals
    if np.any(r_sq <= 1e-8):
        return False, np.zeros(2, dtype=np.float64), 0.0, 0.0, 0.0

    radii_n = np.sqrt(r_sq)
    if radii_n[0] >= radii_n[1]:
        major_r = float(radii_n[0] * scale)
        minor_r = float(radii_n[1] * scale)
        major_dir = q_vecs[:, 0]
    else:
        major_r = float(radii_n[1] * scale)
        minor_r = float(radii_n[0] * scale)
        major_dir = q_vecs[:, 1]

    if minor_r < 1e-4 or (major_r / minor_r) > 50.0:
        return False, np.zeros(2, dtype=np.float64), 0.0, 0.0, 0.0

    major_dir = major_dir / (float(np.linalg.norm(major_dir)) + 1e-12)
    minor_dir = np.array([-major_dir[1], major_dir[0]], dtype=np.float64)
    angle_rad = float(np.arctan2(major_dir[1], major_dir[0]))
    center_2d = mean + scale * np.array([cx_n, cy_n], dtype=np.float64)

    # Geometric RMS error & 360-degree angular coverage check
    rel = pts - center_2d
    u = rel @ major_dir
    v = rel @ minor_dir
    dists, theta = _ellipse_geometric_distances(u, v, major_r, minor_r)
    rms = float(np.sqrt(np.mean(dists * dists)))
    if rms > tol:
        return False, np.zeros(2, dtype=np.float64), 0.0, 0.0, 0.0

    theta_sorted = np.sort(theta)
    gaps = np.diff(np.concatenate([theta_sorted, [theta_sorted[0] + 2.0 * np.pi]]))
    from ..reconstructors.analytic_faces import _is_full_revolution, _single_ordered_winding
    if not _is_full_revolution(gaps) or not _single_ordered_winding(theta):
        return False, np.zeros(2, dtype=np.float64), 0.0, 0.0, 0.0

    return True, center_2d, major_r, minor_r, angle_rad


def build_plane_ellipse_wire(
    pts_2d: np.ndarray,
    origin: np.ndarray,
    x_ax: np.ndarray,
    y_ax: np.ndarray,
    normal: np.ndarray,
    area_2d: float,
    tol: float = 0.06,
):
    """Fit a 2D closed ellipse on a plane and build a single-edge OCCT `TopoDS_Wire`.

    Compatible with `OCP`. Returns `None` if `pts_2d` does not
    satisfy `fit_2d_ellipse_check(..., tol=tol)` or if OCCT wire construction fails.
    """
    is_elips, c2d, major_r, minor_r, angle_rad = fit_2d_ellipse_check(pts_2d, tol=tol)
    if not is_elips:
        return None

    o = np.asarray(origin, dtype=np.float64)
    x_u = np.asarray(x_ax, dtype=np.float64)
    y_u = np.asarray(y_ax, dtype=np.float64)
    n_u = np.asarray(normal, dtype=np.float64)

    center_3d = o + c2d[0] * x_u + c2d[1] * y_u
    major_3d = np.cos(angle_rad) * x_u + np.sin(angle_rad) * y_u
    # Align ellipse normal with loop winding (CCW -> +normal, CW -> -normal)
    elips_dir = n_u if area_2d >= 0.0 else -n_u

    # OCCT gp_Elips requires MajorRadius >= MinorRadius > 0
    if major_r < minor_r:
        major_r, minor_r = minor_r, major_r
        major_3d = -np.sin(angle_rad) * x_u + np.cos(angle_rad) * y_u

    ax2 = gp_Ax2(_to_pnt(center_3d), _to_dir(elips_dir), _to_dir(major_3d))
    elips = gp_Elips(ax2, float(major_r), float(minor_r))

    edge_maker = BRepBuilderAPI_MakeEdge(elips)
    if not edge_maker.IsDone():
        return None
    wire_maker = BRepBuilderAPI_MakeWire(edge_maker.Edge())
    if not wire_maker.IsDone():
        return None
    wire = wire_maker.Wire()
    if not BRepCheck_Analyzer(wire).IsValid():
        return None
    return wire


# ---------------------------------------------------------------------------
# 3. Analytic Surface-Surface Intersection & Smooth 3D Intersection Edge
# ---------------------------------------------------------------------------


def build_surface_intersection_wire_points(
    boundary_pts: np.ndarray,
    fit_a: PrimitiveFit,
    fit_b: PrimitiveFit,
    n_iter: int = 20,
    max_shift_mm: float | None = None,
) -> np.ndarray:
    """Project an ordered sequence of 3D boundary points onto the exact intersection
    curve of two adjacent analytic surfaces (`fit_a` ∩ `fit_b`).

    Uses simultaneous 2-surface Gauss-Newton projection (fast convergence even at
    shallow intersection angles) with automatic fallback to alternating projection
    near tangent configurations.
    """
    pts = np.asarray(boundary_pts, dtype=np.float64)
    if pts.ndim != 2 or pts.shape[1] != 3 or len(pts) == 0:
        return pts.copy()

    out = pts.copy()
    for i in range(len(pts)):
        p0 = pts[i]
        p = p0.copy()
        for _ in range(n_iter):
            fa, na = _surface_sdf_and_normal(p, fit_a)
            fb, nb = _surface_sdf_and_normal(p, fit_b)
            if abs(fa) < 1e-10 and abs(fb) < 1e-10:
                break

            dot_ab = float(np.dot(na, nb))
            det = 1.0 - dot_ab * dot_ab
            if det > 1e-6:
                # Minimum-norm Newton step solving J * dp = -[fa, fb]
                c_a = (fa - dot_ab * fb) / det
                c_b = (fb - dot_ab * fa) / det
                dp = -(c_a * na + c_b * nb)
                p = p + dp
            else:
                # Near-tangent fallback: alternating orthogonal projection
                p = _project_point_onto_fit(p, fit_a)
                p = _project_point_onto_fit(p, fit_b)

        if max_shift_mm is not None and float(np.linalg.norm(p - p0)) > max_shift_mm:
            out[i] = p0
        else:
            out[i] = p

    return out


def _try_intss_intersection_edge(
    pts: np.ndarray,
    fit_a: PrimitiveFit,
    fit_b: PrimitiveFit,
    closed: bool,
    tol_3d: float,
):
    """Attempt exact analytic surface-surface intersection via OCCT `GeomAPI_IntSS`."""
    surf_a = _fit_to_geom_surface(fit_a)
    surf_b = _fit_to_geom_surface(fit_b)
    if surf_a is None or surf_b is None:
        return None

    try:
        intss = GeomAPI_IntSS(surf_a, surf_b, max(1e-4, tol_3d * 0.1))
    except Exception:
        return None

    if not intss.IsDone() or intss.NbLines() == 0:
        return None

    best_edge = None
    best_err = float("inf")
    n_samples = max(64, len(pts) * 2)

    for k in range(1, intss.NbLines() + 1):
        crv = intss.Line(k)
        u0 = float(crv.FirstParameter())
        u1 = float(crv.LastParameter())
        if not np.isfinite(u0) or not np.isfinite(u1) or (u1 - u0) < 1e-8:
            continue

        # Sample curve points to check match against input boundary points
        us = np.linspace(u0, u1, n_samples)
        crv_pts = np.empty((n_samples, 3), dtype=np.float64)
        for j, u in enumerate(us):
            gp_p = crv.Value(float(u))
            crv_pts[j, 0] = gp_p.X()
            crv_pts[j, 1] = gp_p.Y()
            crv_pts[j, 2] = gp_p.Z()

        is_crv_closed = float(np.linalg.norm(crv_pts[0] - crv_pts[-1])) <= max(tol_3d * 2.0, 0.05)
        if closed and not is_crv_closed:
            continue

        # Max distance from input pts to sampled curve
        dmat = np.linalg.norm(pts[:, None, :] - crv_pts[None, :, :], axis=2)
        max_d = float(np.max(np.min(dmat, axis=1)))
        if max_d > max(tol_3d * 2.5, 0.1):
            continue

        if closed:
            edge_maker = BRepBuilderAPI_MakeEdge(crv)
        else:
            # Trim analytic curve to nearest parameters of start/end points
            idx_s = int(np.argmin(np.linalg.norm(crv_pts - pts[0], axis=1)))
            idx_e = int(np.argmin(np.linalg.norm(crv_pts - pts[-1], axis=1)))
            u_s, u_e = float(us[idx_s]), float(us[idx_e])
            if abs(u_e - u_s) < 1e-6:
                continue
            edge_maker = BRepBuilderAPI_MakeEdge(crv, min(u_s, u_e), max(u_s, u_e))

        if not edge_maker.IsDone():
            continue
        edge = edge_maker.Edge()
        if BRepCheck_Analyzer(edge).IsValid() and max_d < best_err:
            best_err = max_d
            best_edge = edge

    return best_edge


def build_smooth_3d_intersection_edge(
    pts_3d: np.ndarray,
    closed: bool = False,
    tol_3d: float = 0.02,
    fit_a: PrimitiveFit | None = None,
    fit_b: PrimitiveFit | None = None,
    deg_min: int = 3,
    deg_max: int = 8,
):
    """Construct a smooth, BRepCheck-valid 3D OCCT `TopoDS_Edge` along a surface
    intersection curve.

    If both `fit_a` and `fit_b` are supplied, points are first projected onto the
    exact intersection `fit_a ∩ fit_b` via `build_surface_intersection_wire_points`,
    and exact `GeomAPI_IntSS` curve matching is attempted before falling back to
    `GeomAPI_PointsToBSpline` (C2 smooth 3D B-spline approximation).
    """
    pts = np.asarray(pts_3d, dtype=np.float64)
    if pts.ndim != 2 or pts.shape[1] != 3 or len(pts) < 2:
        raise ValueError(f"Expected (N>=2, 3) 3D points, got shape {pts.shape}")

    if fit_a is not None and fit_b is not None:
        pts = build_surface_intersection_wire_points(pts, fit_a, fit_b)

    # Remove consecutive duplicate points
    cleaned = [pts[0]]
    for p in pts[1:]:
        if float(np.linalg.norm(p - cleaned[-1])) > 1e-6:
            cleaned.append(p)
    if closed and len(cleaned) >= 3:
        if float(np.linalg.norm(cleaned[-1] - cleaned[0])) > 1e-6:
            cleaned.append(cleaned[0])
    pts_clean = np.asarray(cleaned, dtype=np.float64)

    if len(pts_clean) < 2:
        raise ValueError("Degenerate point sequence: fewer than 2 distinct points.")

    # Straight segment fast path for 2 points
    if len(pts_clean) == 2:
        edge_maker = BRepBuilderAPI_MakeEdge(_to_pnt(pts_clean[0]), _to_pnt(pts_clean[1]))
        if not edge_maker.IsDone():
            raise RuntimeError("Failed to create straight 3D edge.")
        return edge_maker.Edge()

    # Try exact analytic GeomAPI_IntSS when both surfaces are provided
    if fit_a is not None and fit_b is not None:
        intss_edge = _try_intss_intersection_edge(pts_clean, fit_a, fit_b, closed=closed, tol_3d=tol_3d)
        if intss_edge is not None:
            return intss_edge

    # Smooth 3D BSpline approximation via GeomAPI_PointsToBSpline
    arr = _Array1OfPnt(1, len(pts_clean))
    for i, p in enumerate(pts_clean):
        arr.SetValue(i + 1, _to_pnt(p))

    d_min = min(int(deg_min), max(1, len(pts_clean) - 1))
    d_max = max(d_min, min(int(deg_max), len(pts_clean) - 1))

    bs = GeomAPI_PointsToBSpline(arr, d_min, d_max, GeomAbs_C2, float(tol_3d))
    if not bs.IsDone():
        bs = GeomAPI_PointsToBSpline(arr, min(d_min, 2), d_max, GeomAbs_C1, float(tol_3d) * 5.0)
    if not bs.IsDone():
        raise RuntimeError("GeomAPI_PointsToBSpline failed to approximate 3D intersection points.")

    curve = bs.Curve()
    edge_maker = BRepBuilderAPI_MakeEdge(curve)
    if not edge_maker.IsDone():
        raise RuntimeError("BRepBuilderAPI_MakeEdge failed on BSpline intersection curve.")
    return edge_maker.Edge()


__all__ = [
    "split_tangent_plane_cylinder_regions",
    "fit_2d_ellipse_check",
    "build_plane_ellipse_wire",
    "build_surface_intersection_wire_points",
    "build_smooth_3d_intersection_edge",
]


# ---------------------------------------------------------------------------
# v2.1 Compound Curved Region Splitter (Coaxial Cyl/Cone + Intersecting Cyls)
# ---------------------------------------------------------------------------

def _connected_components_in_subset(
    mesh: MeshData, face_subset: np.ndarray
) -> list[np.ndarray]:
    """Return face-index connected components within `face_subset`."""
    if len(face_subset) == 0:
        return []
    sub_set = set(int(x) for x in face_subset.tolist())
    adj: dict[int, list[int]] = {f: [] for f in sub_set}
    for f0, f1 in mesh.face_adjacency:
        a, b = int(f0), int(f1)
        if a in sub_set and b in sub_set:
            adj[a].append(b)
            adj[b].append(a)
    visited: set[int] = set()
    comps: list[np.ndarray] = []
    for seed in sub_set:
        if seed in visited:
            continue
        stack = [seed]
        visited.add(seed)
        comp = []
        while stack:
            u = stack.pop()
            comp.append(u)
            for v in adj[u]:
                if v not in visited:
                    visited.add(v)
                    stack.append(v)
        comps.append(np.sort(np.asarray(comp, dtype=np.int64)))
    comps.sort(key=len, reverse=True)
    return comps


def _try_split_coaxial_bands(
    mesh: MeshData,
    region: FaceRegion,
    cfg: PipelineConfig,
) -> list[np.ndarray] | None:
    """Split a coaxial cylinder+cone(+cylinder) compound region by axial normal tilt bands."""
    f_idx = region.face_indices
    if len(f_idx) < 24:
        return None
    normals = mesh.face_normals[f_idx]
    areas = mesh.face_areas[f_idx]

    # Estimate dominant revolution axis via pairwise normal cross products
    rng = np.random.default_rng(42)
    n_f = len(f_idx)
    n_pairs = min(400, n_f * 2)
    i1 = rng.integers(0, n_f, size=n_pairs)
    i2 = rng.integers(0, n_f, size=n_pairs)
    crosses = np.cross(normals[i1], normals[i2])
    c_norms = np.linalg.norm(crosses, axis=1)
    valid = c_norms > 0.25
    if int(valid.sum()) < 10:
        return None
    crosses = crosses[valid] / c_norms[valid, None]
    # Align cross directions to dominant hemisphere via SVD
    _, svals, vt = np.linalg.svd(crosses, full_matrices=False)
    if len(svals) < 2 or float(svals[0]) < float(svals[1]) * 1.45:
        return None
    axis = vt[0]
    axis = axis / (float(np.linalg.norm(axis)) + 1e-12)

    nz = normals @ axis
    # If all normals have nearly identical axial component, it is NOT a cylinder+cone transition
    if float(np.percentile(nz, 95) - np.percentile(nz, 5)) < 0.045:
        return None

    # Build local adjacency inside region and grow connected bands with consistent axial tilt nz
    sub_map = {int(f): idx for idx, f in enumerate(f_idx.tolist())}
    local_adj: list[list[int]] = [[] for _ in range(n_f)]
    for f0, f1 in mesh.face_adjacency:
        a = sub_map.get(int(f0))
        b = sub_map.get(int(f1))
        if a is not None and b is not None:
            local_adj[a].append(b)
            local_adj[b].append(a)

    labels = np.full(n_f, -1, dtype=np.int64)
    order = np.argsort(-areas)
    cur = 0
    nz_tol = 0.032  # ~1.8 deg axial tilt jump separates cylinder (0.0) from cone (sin(alpha))
    for seed in order:
        seed = int(seed)
        if labels[seed] != -1:
            continue
        q = [seed]
        labels[seed] = cur
        nz_sum = float(nz[seed] * areas[seed])
        w_sum = float(areas[seed])
        while q:
            u = q.pop()
            mean_nz = nz_sum / (w_sum + 1e-12)
            for v in local_adj[u]:
                if labels[v] != -1:
                    continue
                if abs(float(nz[v]) - mean_nz) <= nz_tol:
                    labels[v] = cur
                    nz_sum += float(nz[v] * areas[v])
                    w_sum += float(areas[v])
                    q.append(v)
        cur += 1

    if cur < 2 or cur > 12:
        return None

    # Merge tiny sliver bands (< 8 faces) into neighbor band with closest mean nz
    band_faces: dict[int, list[int]] = {}
    for idx, lbl in enumerate(labels.tolist()):
        band_faces.setdefault(lbl, []).append(idx)

    for lbl in list(band_faces.keys()):
        if len(band_faces.get(lbl, [])) >= 8:
            continue
        members = band_faces.pop(lbl)
        mean_self = float(np.mean(nz[members]))
        nb_cands: set[int] = set()
        for u in members:
            for v in local_adj[u]:
                nl = int(labels[v])
                if nl != lbl and nl in band_faces:
                    nb_cands.add(nl)
        if not nb_cands:
            band_faces[lbl] = members
            continue
        best_nb = min(nb_cands, key=lambda b: abs(float(np.mean(nz[band_faces[b]])) - mean_self))
        for u in members:
            labels[u] = best_nb
        band_faces[best_nb].extend(members)

    groups = [np.sort(f_idx[np.asarray(idxs, dtype=np.int64)]) for idxs in band_faces.values() if len(idxs) >= 6]
    if len(groups) < 2 or len(groups) > 8:
        return None
    return groups


def _try_split_intersecting_cylinders(
    mesh: MeshData,
    region: FaceRegion,
    cfg: PipelineConfig,
) -> list[np.ndarray] | None:
    """Peel intersecting cylinders (tees, crosses, cross-drilled valve bores) via normal-pair RANSAC."""
    from ..geometry.fitting import _fit_circle_2d_kasa, _orthonormal_basis

    f_idx = region.face_indices
    if len(f_idx) < 32:
        return None

    remaining = f_idx.copy()
    peeled: list[np.ndarray] = []
    rng = np.random.default_rng(123)
    inlier_tol = max(float(cfg.rms_threshold_mm) * 2.5, 0.12)

    for _ in range(6):
        n_rem = len(remaining)
        if n_rem < 16:
            break
        normals = mesh.face_normals[remaining]
        centroids = mesh.face_centroids[remaining]
        areas = mesh.face_areas[remaining]

        # Sample candidate cylinder axes from pairs of face normals
        n_trials = min(140, max(40, n_rem))
        i1 = rng.integers(0, n_rem, size=n_trials)
        i2 = rng.integers(0, n_rem, size=n_trials)
        dots = np.abs(np.einsum("ij,ij->i", normals[i1], normals[i2]))
        valid = (dots > 0.05) & (dots < 0.94)
        if not np.any(valid):
            break
        cand_axes = np.cross(normals[i1[valid]], normals[i2[valid]])
        cn = np.linalg.norm(cand_axes, axis=1, keepdims=True)
        cand_axes = cand_axes / np.where(cn < 1e-12, 1.0, cn)

        # Deduplicate candidate axes roughly (within 4 deg)
        uniq_axes: list[np.ndarray] = []
        for ax in cand_axes:
            if not any(abs(float(np.dot(ax, prev))) > 0.9975 for prev in uniq_axes):
                uniq_axes.append(ax)
                if len(uniq_axes) >= 24:
                    break

        # Seeded candidates: two faces of one cylinder define axis (cross of
        # normals) and centre (intersection of their normal lines). This
        # survives mixed-radius regions where a Kasa fit over all
        # axis-perpendicular faces averages several cylinders together.
        seeded: list[tuple[np.ndarray, np.ndarray, float]] = []
        n_seed = min(300, max(80, n_rem))
        j1 = rng.integers(0, n_rem, size=n_seed)
        j2 = rng.integers(0, n_rem, size=n_seed)
        for a_idx, b_idx in zip(j1.tolist(), j2.tolist()):
            na, nb = normals[a_idx], normals[b_idx]
            d = abs(float(np.dot(na, nb)))
            if d <= 0.05 or d >= 0.94:
                continue
            ax = np.cross(na, nb)
            axn = float(np.linalg.norm(ax))
            if axn < 1e-9:
                continue
            ax = ax / axn
            u_ax, v_ax = _orthonormal_basis(ax)
            pa = np.array([centroids[a_idx] @ u_ax, centroids[a_idx] @ v_ax])
            pb = np.array([centroids[b_idx] @ u_ax, centroids[b_idx] @ v_ax])
            da = np.array([na @ u_ax, na @ v_ax]); da = da / (np.linalg.norm(da) + 1e-12)
            db = np.array([nb @ u_ax, nb @ v_ax]); db = db / (np.linalg.norm(db) + 1e-12)
            det = da[0] * (-db[1]) - da[1] * (-db[0])
            if abs(det) < 1e-6:
                continue
            rhs = pb - pa
            t = (rhs[0] * (-db[1]) - rhs[1] * (-db[0])) / det
            c2d_s = pa + t * da
            r_s = float(np.linalg.norm(pa - c2d_s))
            if r_s < 0.3 or r_s > mesh.bbox_diag * 2.0:
                continue
            if abs(float(np.linalg.norm(pb - c2d_s)) - r_s) > inlier_tol:
                continue
            seeded.append((ax, c2d_s, r_s))

        best_inlier_mask = None
        best_area_score = 0.0

        def _score_cylinder(ax, c2d, r_est):
            nonlocal best_inlier_mask, best_area_score
            perp_mask = np.abs(normals @ ax) < 0.075
            if int(perp_mask.sum()) < 14:
                return
            u_ax, v_ax = _orthonormal_basis(ax)
            c_sub = centroids[perp_mask]
            n_sub = normals[perp_mask]
            xy = np.column_stack([c_sub @ u_ax, c_sub @ v_ax])
            d_rad = np.abs(np.linalg.norm(xy - c2d[None, :], axis=1) - r_est)
            radial_2d = xy - c2d[None, :]
            radial_2d /= np.linalg.norm(radial_2d, axis=1, keepdims=True) + 1e-12
            n_2d = np.column_stack([n_sub @ u_ax, n_sub @ v_ax])
            n_2d /= np.linalg.norm(n_2d, axis=1, keepdims=True) + 1e-12
            n_align = np.abs(np.einsum("ij,ij->i", radial_2d, n_2d))
            in_sub = (d_rad <= inlier_tol) & (n_align >= 0.96)
            if int(in_sub.sum()) < 14:
                return
            try:
                c2d_ref, r_ref = _fit_circle_2d_kasa(xy[in_sub])
            except Exception:
                return
            d_rad2 = np.abs(np.linalg.norm(xy - c2d_ref[None, :], axis=1) - r_ref)
            in_sub2 = (d_rad2 <= inlier_tol) & (n_align >= 0.96)
            if int(in_sub2.sum()) < 14:
                return
            full_mask = np.zeros(n_rem, dtype=bool)
            full_mask[np.where(perp_mask)[0][in_sub2]] = True
            a_score = float(areas[full_mask].sum())
            if a_score > best_area_score:
                best_area_score = a_score
                best_inlier_mask = full_mask

        for ax_s, c2d_s, r_s in seeded:
            _score_cylinder(ax_s, c2d_s, r_s)

        for ax in uniq_axes:
            # Faces perpendicular to cylinder axis
            perp_mask = np.abs(normals @ ax) < 0.075  # ~4.3 deg
            if int(perp_mask.sum()) < 14:
                continue
            u_ax, v_ax = _orthonormal_basis(ax)
            c_sub = centroids[perp_mask]
            n_sub = normals[perp_mask]
            xy = np.column_stack([c_sub @ u_ax, c_sub @ v_ax])
            try:
                c2d, r_est = _fit_circle_2d_kasa(xy)
            except Exception:
                continue
            if r_est < 0.3 or r_est > mesh.bbox_diag * 5.0:
                continue

            # Evaluate all perpendicular faces against this cylinder
            d_rad = np.abs(np.linalg.norm(xy - c2d[None, :], axis=1) - r_est)
            # Check radial normal alignment
            radial_2d = xy - c2d[None, :]
            radial_2d /= np.linalg.norm(radial_2d, axis=1, keepdims=True) + 1e-12
            n_2d = np.column_stack([n_sub @ u_ax, n_sub @ v_ax])
            n_2d /= np.linalg.norm(n_2d, axis=1, keepdims=True) + 1e-12
            n_align = np.abs(np.einsum("ij,ij->i", radial_2d, n_2d))

            in_sub = (d_rad <= inlier_tol) & (n_align >= 0.96)
            if int(in_sub.sum()) < 14:
                continue

            # Refine Kasa circle on inliers once
            c2d_ref, r_ref = _fit_circle_2d_kasa(xy[in_sub])
            d_rad2 = np.abs(np.linalg.norm(xy - c2d_ref[None, :], axis=1) - r_ref)
            in_sub2 = (d_rad2 <= inlier_tol) & (n_align >= 0.96)
            if int(in_sub2.sum()) < 14:
                continue

            full_mask = np.zeros(n_rem, dtype=bool)
            full_mask[np.where(perp_mask)[0][in_sub2]] = True
            a_score = float(areas[full_mask].sum())
            if a_score > best_area_score:
                best_area_score = a_score
                best_inlier_mask = full_mask

        if best_inlier_mask is None:
            break

        inlier_faces = remaining[best_inlier_mask]
        comps = _connected_components_in_subset(mesh, inlier_faces)
        kept_any = False
        used_set: set[int] = set()
        for comp in comps:
            if len(comp) >= 14:
                peeled.append(comp)
                used_set.update(int(x) for x in comp.tolist())
                kept_any = True
        if not kept_any:
            break
        remaining = np.asarray([f for f in remaining.tolist() if f not in used_set], dtype=np.int64)

    if len(peeled) < 2:
        return None

    # Assign any remaining unassigned faces to the adjacent peeled cylinder with best normal match
    if len(remaining) > 0:
        if len(remaining) >= 14:
            # Could be another valid primitive (e.g. plane or cone)
            peeled.extend(_connected_components_in_subset(mesh, remaining))
        else:
            # Attach tiny leftover triangles to nearest peeled component via adjacency
            f_to_grp: dict[int, int] = {}
            for gi, grp in enumerate(peeled):
                for fi in grp.tolist():
                    f_to_grp[fi] = gi
            rem_list = list(remaining.tolist())
            for _pass in range(4):
                still = []
                for fi in rem_list:
                    nb_grps = []
                    for f0, f1 in mesh.face_adjacency:
                        if int(f0) == fi and int(f1) in f_to_grp:
                            nb_grps.append(f_to_grp[int(f1)])
                        elif int(f1) == fi and int(f0) in f_to_grp:
                            nb_grps.append(f_to_grp[int(f0)])
                    if nb_grps:
                        best_g = max(set(nb_grps), key=nb_grps.count)
                        f_to_grp[fi] = best_g
                    else:
                        still.append(fi)
                rem_list = still
                if not rem_list:
                    break
            rebuilt = [[] for _ in range(len(peeled))]
            for fi, gi in f_to_grp.items():
                rebuilt[gi].append(fi)
            peeled = [np.sort(np.asarray(g, dtype=np.int64)) for g in rebuilt if len(g) >= 3]

    return peeled if len(peeled) >= 2 else None



def _try_split_cylinder_and_caps(
    mesh: MeshData,
    region: FaceRegion,
    cfg: PipelineConfig,
) -> list[np.ndarray] | None:
    """Split a smooth C1 cylinder + dome/hemisphere/conical cap(s) compound region (e.g., capsule)."""
    f_idx = region.face_indices
    if len(f_idx) < 24:
        return None
    normals = mesh.face_normals[f_idx]
    areas = mesh.face_areas[f_idx]
    total_area = float(areas.sum())
    if total_area <= 1e-12:
        return None

    # Candidate axes: (1) principal elongation axis of vertices, (2) dominant normal cross-product axis
    cand_axes: list[np.ndarray] = []
    v_ids = np.unique(mesh.faces[f_idx].ravel())
    pts = mesh.vertices[v_ids]
    pts_c = pts - pts.mean(axis=0)
    try:
        _, s_pts, vt_pts = np.linalg.svd(pts_c, full_matrices=False)
        if len(s_pts) >= 2 and float(s_pts[0]) > float(s_pts[1]) * 1.05:
            cand_axes.append(vt_pts[0] / (float(np.linalg.norm(vt_pts[0])) + 1e-12))
    except Exception:
        pass

    rng = np.random.default_rng(42)
    n_f = len(f_idx)
    n_pairs = min(400, n_f * 2)
    i1 = rng.integers(0, n_f, size=n_pairs)
    i2 = rng.integers(0, n_f, size=n_pairs)
    crosses = np.cross(normals[i1], normals[i2])
    c_norms = np.linalg.norm(crosses, axis=1)
    valid = c_norms > 0.25
    if int(valid.sum()) >= 10:
        crosses = crosses[valid] / c_norms[valid, None]
        try:
            _, svals, vt = np.linalg.svd(crosses, full_matrices=False)
            if len(svals) >= 2 and float(svals[0]) > float(svals[1]) * 1.15:
                cand_axes.append(vt[0] / (float(np.linalg.norm(vt[0])) + 1e-12))
        except Exception:
            pass

    for raw_axis in cand_axes:
        # Refine axis using normals nearly perpendicular to raw_axis (cylinder barrel)
        band = np.abs(normals @ raw_axis) < 0.12
        if int(band.sum()) < 12:
            continue
        band_n = normals[band] * np.sqrt(np.maximum(areas[band], 1e-12))[:, None]
        try:
            _, _, vt_n = np.linalg.svd(band_n, full_matrices=False)
            axis = vt_n[-1]
            axis = axis / (float(np.linalg.norm(axis)) + 1e-12)
        except Exception:
            axis = raw_axis

        abs_nz = np.abs(normals @ axis)
        cyl_mask = abs_nz < 0.04
        n_cyl = int(cyl_mask.sum())
        n_cap = n_f - n_cyl
        if n_cyl < 12 or n_cap < 12:
            continue
        cyl_area_ratio = float(areas[cyl_mask].sum()) / total_area
        if cyl_area_ratio < 0.08 or cyl_area_ratio > 0.92:
            continue

        cyl_comps = _connected_components_in_subset(mesh, f_idx[cyl_mask])
        cap_comps = _connected_components_in_subset(mesh, f_idx[~cyl_mask])
        groups = [g for g in (cyl_comps + cap_comps) if len(g) >= 6]
        if 2 <= len(groups) <= 8:
            # Verify no significant faces were dropped
            kept = sum(len(g) for g in groups)
            if kept >= n_f - 4:
                return groups
    return None


def _compound_split_acceptable(
    *,
    n_regions: int,
    n_analytic: int,
    analytic_area: float,
    total_area: float,
    orig_rms: float,
    new_rms: float,
    rms_threshold: float,
) -> bool:
    """Acceptance gate for compound-region splits.

    Splits into at most 8 sub-regions use the historical criteria.  Larger
    splits (up to 24) are only allowed when the evidence that the region is
    genuinely compound is overwhelming in *absolute* terms, not merely a
    favourable ratio:

    * the original single-primitive fit must be catastrophically wrong
      (>= 40x the RMS tolerance), and
    * the sub-fits must land well inside tolerance (<= 0.5x), i.e. the
      pieces are true analytic surfaces rather than fragments of a smooth
      surface approximated piecemeal, and
    * essentially all of the area must be analytic (>= 95%).

    Measured reference cases (rms_threshold = 0.05 mm): a smooth capsule
    over-split into 19 cylinder/sphere fragments has orig_rms = 1.55 mm
    (31x tolerance) and new_rms = 0.035 mm (0.7x tolerance), so it is
    rejected and the dedicated cylinder+caps strategy handles it as
    1 cylinder + 2 hemispheres.  A flanged valve body split into 13 true
    cylinders has orig_rms = 5.85 mm (117x tolerance) and new_rms ~ 0,
    so it is accepted.  A plain ``n <= 24`` cap accepted both (capsule
    regression); a plain ``n <= 8`` cap rejected both (valve precision
    loss).  When the gate rejects a large split the caller falls through
    to the next strategy / unsplit region, which is the safe fallback.
    """
    if n_analytic < 2 or total_area <= 0:
        return False
    if not (new_rms < orig_rms * 0.25 and new_rms <= rms_threshold * 1.5):
        return False
    if n_regions <= 8:
        return analytic_area >= total_area * 0.85
    if n_regions > 24:
        return False
    return (
        analytic_area >= total_area * 0.95
        and orig_rms >= rms_threshold * 40.0
        and new_rms <= rms_threshold * 0.5
        and (orig_rms - new_rms) >= rms_threshold * 40.0
    )


def _try_split_analytic_patches(mesh: MeshData, region: FaceRegion, cfg: PipelineConfig):
    """Bounded, deterministic local analytic hypotheses for compound blends.

    Grow small graph neighbourhoods, validate a primitive over the whole
    region's source vertices and face normals, then peel connected support.
    Keep every remaining triangle as a residual group for the outer gate.
    """
    from dataclasses import replace
    from .segmentation import extract_boundary_loops
    from ..reconstructors.analytic_faces import _project_points_onto_fit_vec

    fids=np.asarray(region.face_indices,dtype=np.int64)
    if len(fids)<100 or len(fids)>40000:return None
    dense=len(fids)>6000
    ctr=mesh.face_centroids[fids]
    raw_normals=mesh.face_normals[fids]
    areas=mesh.face_areas[fids]
    if dense:
        lookup=np.full(len(mesh.faces),-1,dtype=np.int64)
        lookup[fids]=np.arange(len(fids))
        links=lookup[mesh.face_adjacency]
        links=links[np.all(links>=0,axis=1)]
        adj=[[] for _ in range(len(fids))]
        for a,b in links:
            adj[int(a)].append(int(b));adj[int(b)].append(int(a))
    else:
        lookup={int(f):i for i,f in enumerate(fids)}
        graph=_build_face_graph(mesh)
        adj=[[lookup[n] for n,_,_ in graph[int(f)] if n in lookup] for f in fids]
    vids=np.unique(mesh.faces[fids])
    compact=np.searchsorted(vids,mesh.faces[fids])
    vertices=mesh.vertices[vids]
    tol=max(.001,min(.005 if dense else .02,cfg.rms_threshold_mm*(.1 if dense else .4)))
    local_cfg=replace(cfg,rms_threshold_mm=tol,plane_preference_rms_mm=min(.003,tol*.2))
    seeds=[int(np.argmax(areas))]
    # Include normal direction in dense CAD seed diversity. Each local
    # hypothesis is still projected onto all source vertices and normals.
    features=np.hstack((ctr,raw_normals*max(.1,mesh.bbox_diag*.15))) if dense else ctr
    nearest=np.sum((features-features[seeds[0]])**2,axis=1)
    for _ in range(31 if dense else 15):
        i=int(np.argmax(nearest))
        if nearest[i]<1e-12:break
        seeds.append(i);nearest=np.minimum(nearest,np.sum((features-features[i])**2,axis=1))
    hypotheses=[]
    for seed in seeds:
        seen={seed};queue=deque([seed]);neigh=[]
        while queue and len(neigh)<(400 if dense else 100):
            i=queue.popleft();neigh.append(i)
            for j in adj[i]:
                if j not in seen:seen.add(j);queue.append(j)
        if len(neigh)<24:continue
        part=fids[neigh]
        w=mesh.face_areas[part]
        n=(mesh.face_normals[part]*w[:,None]).sum(axis=0)
        nr=np.linalg.norm(n)
        r=FaceRegion(-1,part,float(w.sum()),n/max(nr,1e-12),extract_boundary_loops(mesh,part))
        try:fit=fit_region_primitive(mesh,r,local_cfg)
        except Exception:continue
        if fit.max_error>tol or fit.params.get("normal_rms_deg",99.)>5.5 or fit.ptype==PrimitiveType.FREEFORM:
            continue
        projected=_project_points_onto_fit_vec(vertices,fit)
        vd=np.linalg.norm(vertices-projected,axis=1)
        # Surface normals must match at the source triangle centres; a
        # shape happening to intersect the sampled vertices is insufficient.
        p=fit.params
        if fit.ptype==PrimitiveType.PLANE:
            ns=np.broadcast_to(p["normal"],ctr.shape)
        elif fit.ptype==PrimitiveType.SPHERE:
            ns=ctr-p["center"]
        else:
            axis=np.asarray(p["axis"])
            origin=np.asarray(p["center"] if fit.ptype==PrimitiveType.TORUS else p["origin"])
            d=ctr-origin;h=d@axis;rad=d-h[:,None]*axis
            unit=rad/np.maximum(np.linalg.norm(rad,axis=1)[:,None],1e-12)
            if fit.ptype==PrimitiveType.CYLINDER:ns=unit
            elif fit.ptype==PrimitiveType.CONE:ns=unit*np.cos(p["half_angle"])-axis*np.sin(p["half_angle"])
            elif fit.ptype==PrimitiveType.TORUS:ns=rad-p["major_radius"]*unit+h[:,None]*axis
            else:continue
        ns=ns/np.maximum(np.linalg.norm(ns,axis=1)[:,None],1e-12)
        matched=(vd[compact].max(axis=1)<=tol)&(np.abs(np.einsum("ij,ij->i",ns,raw_normals))>=np.cos(np.deg2rad(6.)))
        if np.count_nonzero(matched)>=24:
            hypotheses.append(matched)
    if not hypotheses:return None
    remaining=np.ones(len(fids),dtype=bool);sub=[]
    def components(mask):
        if dense:
            from scipy.sparse import coo_matrix
            from scipy.sparse.csgraph import connected_components
            ids=np.flatnonzero(mask)
            if not len(ids):return []
            remap=np.full(len(mask),-1,dtype=np.int64);remap[ids]=np.arange(len(ids))
            local=remap[links]
            local=local[np.all(local>=0,axis=1)]
            graph=coo_matrix((np.ones(len(local),dtype=np.int8),(local[:,0],local[:,1])),
                             shape=(len(ids),len(ids))).tocsr()
            n,labels=connected_components(graph,directed=False)
            return [ids[labels==i] for i in range(n)]
        seen=np.zeros(len(mask),dtype=bool);result=[]
        for seed in np.flatnonzero(mask):
            if seen[seed]:continue
            q=[int(seed)];seen[seed]=True;component=[]
            while q:
                i=q.pop();component.append(i)
                for j in adj[i]:
                    if mask[j] and not seen[j]:seen[j]=True;q.append(j)
            result.append(np.asarray(component,dtype=np.int64))
        return result
    while len(sub)<12:
        best=None;score=0.
        for hypothesis in hypotheses:
            for comp in components(hypothesis&remaining):
                area=float(areas[comp].sum())
                if len(comp)>=24 and area>score:
                    best=comp;score=area
        if best is None or score<region.area*.025:break
        remaining[best]=False;sub.append(fids[best])
    if len(sub)<2:return None
    for comp in components(remaining):
        sub.append(fids[comp])
    return sub if len(sub)<=24 else None


def _partition_covers_region(source_faces, sub_groups) -> bool:
    """Every original triangle must occur exactly once in the proposed split."""
    if sub_groups is None or len(sub_groups) < 2 or any(len(g) == 0 for g in sub_groups):
        return False
    source = np.asarray(source_faces, dtype=np.int64)
    merged = np.concatenate([np.asarray(g, dtype=np.int64) for g in sub_groups])
    return (len(merged) == len(source) and len(np.unique(source)) == len(source)
            and np.array_equal(np.sort(merged), np.sort(source)))


def _split_touching_torus_charts(mesh, region, fit, cfg):
    """Partition an exact torus into connected source charts at touching trim vertices.

    A CAD face cannot safely contain multiple inner wires touching at a
    vertex. Partition the original triangles, rather than fill or delete
    the touching holes. All charts retain the same fitted analytic torus;
    their new interfaces follow actual mesh edges and are never fabricated.
    """
    if (fit.ptype!=PrimitiveType.TORUS or len(region.boundary_loops)<3 or
            fit.max_error>max(1e-7,min(.005,cfg.rms_threshold_mm*.1))):
        return None
    p=fit.params
    R,r=float(p["major_radius"]),float(p["minor_radius"])
    if R<=r:return None
    loops=[set(map(int,l)) for l in region.boundary_loops]
    touching=set()
    for i,a in enumerate(loops):
        for b in loops[i+1:]:touching.update(a&b)
    if not 2<=len(touching)<=12:return None
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    from .segmentation import extract_boundary_loops
    from copy import deepcopy

    x,y,z=_orthonormal_axes(p["axis"]);center=p["center"]
    fids=np.asarray(region.face_indices,dtype=np.int64)
    tris=mesh.faces[fids]
    verts=np.asarray(mesh.vertices,dtype=float)
    rel=verts-center
    rx,ry=rel@x,rel@y
    u=np.mod(np.arctan2(ry,rx),2*np.pi)
    v=np.mod(np.arctan2(rel@z,np.hypot(rx,ry)-R),2*np.pi)
    used_vertices=np.unique(tris)
    vs=np.sort(v[used_vertices])
    gaps=np.diff(np.r_[vs,vs[0]+2*np.pi]);kk=int(np.argmax(gaps))
    v_start=float(vs[(kk+1)%len(vs)]);v_width=2*np.pi-float(gaps[kk])
    # The source may have a full minor wrap, in which case no bounded
    # cross-cut can be proven and this specialization declines.
    if not .01<v_width<2*np.pi-.15:return None
    v_chart=np.mod(v-v_start,2*np.pi)
    v_chart=np.where(v_chart>2*np.pi-1e-5,0.,v_chart)
    shared_v=v_chart[list(touching)]
    v_cut=float(np.median(shared_v))
    if not .1*v_width<v_cut<.9*v_width:return None
    if np.ptp(shared_v)>.15*v_width:return None
    # Cut through the touching-hole chain in the minor angle. Assign
    # whole source triangles by their chart centroids, keeping the true
    # jagged shared boundary rather than making a synthetic planar cut.
    assignments=(v_chart[tris].mean(axis=1)>v_cut).astype(np.int64)
    result=[]
    for k in range(2):
        members=fids[assignments==k]
        if len(members)==0:return None
        local=np.full(len(mesh.faces),-1,dtype=np.int64)
        local[members]=np.arange(len(members))
        adj=local[mesh.face_adjacency]
        adj=adj[(adj>=0).all(axis=1)]
        graph=coo_matrix((np.ones(len(adj),dtype=np.int8),(adj[:,0],adj[:,1])),
                         shape=(len(members),len(members)))
        n,cc=connected_components(graph,directed=False)
        for comp in range(n):
            ids=np.sort(members[cc==comp])
            if len(ids)<2:return None
            boundaries=extract_boundary_loops(mesh,ids)
            if not boundaries:return None
            bi=[set(map(int,l)) for l in boundaries]
            if any(a&b for i,a in enumerate(bi) for b in bi[i+1:]):return None
            # Each resulting periodic band must have exactly two winding
            # contours, which the analytic ordered-band builder supports.
            if len(boundaries)!=2:return None
            for loop in boundaries:
                a=u[loop]
                delta=np.arctan2(np.sin(np.roll(a,-1)-a),np.cos(np.roll(a,-1)-a))
                if abs(abs(delta.sum())-2*np.pi)>1e-3:return None
            areas=mesh.face_areas[ids]
            normal=(mesh.face_normals[ids]*areas[:,None]).sum(axis=0)
            norm=float(np.linalg.norm(normal))
            sub=FaceRegion(-1,ids,float(areas.sum()),normal/max(norm,1e-12),
                           boundaries,set())
            sf=deepcopy(fit)
            sf.region_id=-1
            sf.params["source_touching_torus_chart"]=True
            result.append((sub,sf))
    if not 2<=len(result)<=8 or not _partition_covers_region(fids,[x[0].face_indices for x in result]):
        return None
    return result


def split_compound_curved_regions(
    mesh: MeshData,
    regions: list[FaceRegion],
    fits: dict[int, PrimitiveFit],
    cfg: PipelineConfig,
    profile_only: bool = False,
) -> tuple[list[FaceRegion], dict[int, PrimitiveFit], dict[int, set[int]]]:
    """Detect high-RMS compound curved regions (coaxial cylinder+cone or intersecting cylinders) and split them."""
    from ..geometry.fitting import fit_region_primitive
    from ..geometry.segmentation import extract_boundary_loops

    any_split = False
    out_regions: list[FaceRegion] = []
    out_fits: dict[int, PrimitiveFit] = {}

    for reg in regions:
        fit = fits[reg.region_id]
        if fit.ptype == PrimitiveType.TORUS and len(reg.boundary_loops)>2:
            charts=_split_touching_torus_charts(mesh,reg,fit,cfg)
            if charts is not None:
                for sr,sf in charts:
                    out_regions.append(sr)
                    out_fits[id(sr)]=sf
                any_split=True
                continue
        if (not profile_only and fit.ptype in (PrimitiveType.SPHERE,PrimitiveType.TORUS,PrimitiveType.CYLINDER,
                PrimitiveType.CONE,PrimitiveType.FREEFORM) and
                (fit.max_error>cfg.rms_threshold_mm or fit.ptype in (PrimitiveType.SPHERE,PrimitiveType.TORUS))
                and 80<=len(reg.face_indices)<=3000):
            from .revolution_profile import split_exact_linear_profile
            exact=split_exact_linear_profile(mesh,reg,fits,cfg)
            if exact is not None:
                for sr,sf in exact:
                    out_regions.append(sr);out_fits[id(sr)]=sf
                any_split=True
                continue
        if len(reg.face_indices)>max(1000,int(cfg.max_speculative_region_faces)):
            out_regions.append(reg);out_fits[id(reg)]=fit
            continue
        # Only inspect regions that failed analytic fitting and have enough faces
        # Tiny curved parts can have a compound fit whose RMS looks
        # acceptable (e.g. a 0.25 mm fillet) while the worst vertex fails.
        inspect_small = (mesh.bbox_diag <= 30.0 and len(reg.face_indices)>=100
                         and fit.max_error>cfg.rms_threshold_mm
                         and fit.rms_error>cfg.rms_threshold_mm*.35)
        inspect_dense = (profile_only and len(reg.face_indices)>=3000
                         and fit.params.get("normal_rms_deg",0)>5.5)
        # Dense, small source CAD blends may have near-tangent adjacent
        # exact tori/cylinders. The single-fit error can look modest even
        # when the actual surfaces differ. Permit bounded source-analytic
        # hypotheses; the existing complete-partition/analytic-area/RMS
        # gate remains unchanged.
        inspect_precision_compound=(6000<len(reg.face_indices)<=40000 and
            mesh.bbox_diag<=100. and fit.ptype==PrimitiveType.FREEFORM
            and fit.max_error>cfg.rms_threshold_mm)
        if (fit.rms_error <= cfg.rms_threshold_mm * 1.5 and not inspect_small and not inspect_dense
            and not inspect_precision_compound) or len(reg.face_indices) < 24:
            out_regions.append(reg)
            out_fits[reg.region_id] = fit
            continue

        orig_rms = float(fit.rms_error)
        if profile_only:
            # A dense CAD surface may contain many tiny planar fragments,
            # but a large measured revolution region still deserves the
            # bounded exact-profile strategy. No generic local splitting.
            profile=None
            if len(reg.face_indices)>=3000:
                from .revolution_profile import split_revolution_profile
                profile=split_revolution_profile(mesh,reg,fits,cfg)
            if profile is not None:
                for sr,sf in profile:
                    out_regions.append(sr);out_fits[id(sr)]=sf
                any_split=True
            else:
                out_regions.append(reg);out_fits[id(reg)]=fit
            continue
        if fit.ptype == PrimitiveType.FREEFORM and len(reg.boundary_loops) == 2:
            from ..reconstructors.helical_pipe import is_source_supported_full_helix
            if is_source_supported_full_helix(reg,mesh,cfg.rms_threshold_mm):
                # A source-supported complete helix is a sweep, not a
                # collection of accidental local cylinder/torus fits.
                out_regions.append(reg)
                out_fits[id(reg)] = fit
                continue
        # The exact compact radial profile is a stronger source hypothesis
        # than local fragment fitting. Try it first only on large strongly
        # mismatched regions, after the dedicated helix certificate. A
        # failed attempt does not weaken any subsequent recovery gate.
        profile_attempted=False
        if len(reg.face_indices)>=15000 and orig_rms>3*cfg.rms_threshold_mm:
            from .revolution_profile import split_revolution_profile
            profile_attempted=True
            profile=split_revolution_profile(mesh,reg,fits,cfg)
            if profile is not None:
                for sr,sf in profile:
                    out_regions.append(sr);out_fits[id(sr)]=sf
                any_split=True
                continue
        # Never shatter a 2-loop smooth torus elbow or swept pipe (let dedicated torus_elbow/swept reconstructor handle it)
        # Try every strategy and keep the first whose sub-fits pass acceptance:
        # an early strategy returning groups must not block a later, correct one
        # (e.g. cylinder+caps mis-splitting cross-drilled intersecting bores).
        strategies = [_try_split_coaxial_bands]
        if len(reg.boundary_loops) != 2:
            strategies += [_try_split_intersecting_cylinders, _try_split_cylinder_and_caps]
        if (orig_rms >= max(.15, cfg.rms_threshold_mm * 3) or inspect_small or inspect_precision_compound) and len(reg.face_indices) >= 100:
            strategies.append(_try_split_analytic_patches)
        accepted = False
        for strategy in strategies:
            sub_groups = strategy(mesh, reg, cfg)
            if not _partition_covers_region(reg.face_indices, sub_groups):
                continue
            cand_regs: list[FaceRegion] = []
            cand_fits: list[PrimitiveFit] = []
            w_sq = 0.0
            a_tot = 0.0
            for idx_s, f_sub in enumerate(sub_groups):
                r_area = float(mesh.face_areas[f_sub].sum())
                w_n = (mesh.face_normals[f_sub] * mesh.face_areas[f_sub, None]).sum(axis=0)
                nn = float(np.linalg.norm(w_n))
                mean_n = w_n / nn if nn > 1e-12 else mesh.face_normals[f_sub[0]].copy()
                loops = extract_boundary_loops(mesh, f_sub)
                sr = FaceRegion(
                    region_id=idx_s,
                    face_indices=f_sub,
                    area=r_area,
                    mean_normal=mean_n,
                    boundary_loops=loops,
                    neighbor_ids=set(),
                )
                sf = fit_region_primitive(mesh, sr, cfg)
                if cfg.enable_freeform_fallback and sf.rms_error > cfg.rms_threshold_mm * 1.5:
                    sf.ptype = PrimitiveType.FREEFORM
                cand_regs.append(sr)
                cand_fits.append(sf)
                w_sq += (sf.rms_error ** 2) * r_area
                a_tot += r_area

            new_rms = float(np.sqrt(w_sq / (a_tot + 1e-12)))
            n_analytic = sum(1 for sf in cand_fits if sf.ptype != PrimitiveType.FREEFORM)
            analytic_area = sum(sr.area for sr, sf in zip(cand_regs, cand_fits) if sf.ptype != PrimitiveType.FREEFORM)
            if _compound_split_acceptable(
                n_regions=len(cand_regs),
                n_analytic=n_analytic,
                analytic_area=analytic_area,
                total_area=a_tot,
                orig_rms=orig_rms,
                new_rms=new_rms,
                rms_threshold=float(cfg.rms_threshold_mm),
            ):
                for sr, sf in zip(cand_regs, cand_fits):
                    out_regions.append(sr)
                    out_fits[id(sr)] = sf  # temp key until re-indexed
                accepted = True
                any_split = True
            if accepted:
                break

        if not accepted and not profile_attempted and len(reg.face_indices)>=300:
            from .revolution_profile import split_revolution_profile
            profile = split_revolution_profile(mesh, reg, fits, cfg)
            if profile is not None:
                for sr, sf in profile:
                    out_regions.append(sr)
                    out_fits[id(sr)] = sf
                accepted = True
                any_split = True
        if not accepted:
            out_regions.append(reg)
            out_fits[id(reg)] = fit

    if not any_split:
        rag = {r.region_id: set(r.neighbor_ids) for r in regions}
        return regions, fits, rag

    # Re-index contiguously and rebuild RAG
    final_regions: list[FaceRegion] = []
    final_fits: dict[int, PrimitiveFit] = {}
    face_labels = np.full(len(mesh.faces), -1, dtype=np.int64)
    for new_id, r in enumerate(out_regions):
        sf = out_fits.get(id(r)) or fits[r.region_id]
        sf.region_id = new_id
        nr = FaceRegion(
            region_id=new_id,
            face_indices=r.face_indices,
            area=r.area,
            mean_normal=r.mean_normal,
            boundary_loops=r.boundary_loops,
            neighbor_ids=set(),
        )
        face_labels[nr.face_indices] = new_id
        final_regions.append(nr)
        final_fits[new_id] = sf

    rag: dict[int, set[int]] = {i: set() for i in range(len(final_regions))}
    for f0, f1 in mesh.face_adjacency:
        l0, l1 = int(face_labels[f0]), int(face_labels[f1])
        if l0 != l1 and l0 >= 0 and l1 >= 0:
            rag[l0].add(l1)
            rag[l1].add(l0)
            final_regions[l0].neighbor_ids.add(l1)
            final_regions[l1].neighbor_ids.add(l0)

    return final_regions, final_fits, rag
