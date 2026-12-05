"""Analytic primitive fitting (Plane, Sphere, Cylinder, Cone) with normal-verified LM refinement."""

from __future__ import annotations

import numpy as np
from scipy.optimize import least_squares

from ..core.types import FaceRegion, MeshData, PipelineConfig, PrimitiveFit, PrimitiveType




def _subsample_for_lm(points: np.ndarray, max_pts: int = 400) -> np.ndarray:
    """Deterministically subsample dense point sets so LM optimization stays <5 ms."""
    if len(points) <= max_pts:
        return points
    idx = np.linspace(0, len(points) - 1, max_pts, dtype=int)
    return points[idx]


def _orthonormal_basis(axis: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Return two unit vectors orthogonal to unit vector `axis`."""
    a = axis / (np.linalg.norm(axis) + 1e-12)
    ref = np.array([1.0, 0.0, 0.0]) if abs(a[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
    u = np.cross(a, ref)
    u /= np.linalg.norm(u) + 1e-12
    v = np.cross(a, u)
    v /= np.linalg.norm(v) + 1e-12
    return u, v


def _fit_circle_2d_kasa(xy: np.ndarray) -> tuple[np.ndarray, float]:
    """Algebraic Kasa 2D circle fit returning (center_2d, radius)."""
    x, y = xy[:, 0], xy[:, 1]
    A = np.column_stack([2.0 * x, 2.0 * y, np.ones_like(x)])
    b = x * x + y * y
    sol, _, _, _ = np.linalg.lstsq(A, b, rcond=None)
    cx, cy, c0 = sol
    r_sq = max(1e-8, c0 + cx * cx + cy * cy)
    return np.array([cx, cy], dtype=np.float64), float(np.sqrt(r_sq))


def _normal_rms_deg(pred_normals: np.ndarray, face_normals: np.ndarray, face_areas: np.ndarray) -> float:
    """Area-weighted RMS angular deviation (degrees) between predicted surface normals and mesh face normals."""
    dots = np.clip(np.abs(np.einsum("ij,ij->i", pred_normals, face_normals)), 0.0, 1.0)
    ang_deg = np.rad2deg(np.arccos(dots))
    w = face_areas / (float(face_areas.sum()) + 1e-12)
    return float(np.sqrt(np.sum(w * ang_deg * ang_deg)))


def _fit_plane(
    points: np.ndarray,
    face_centroids: np.ndarray,
    face_normals: np.ndarray,
    face_areas: np.ndarray,
) -> PrimitiveFit:
    total_area = float(face_areas.sum()) + 1e-12
    origin = (face_centroids * face_areas[:, None]).sum(axis=0) / total_area
    # Area-weighted centroid covariance + vertex SVD prevents dense tiny boundary triangles
    # from biasing the planar normal away from the large flat interior.
    if len(face_centroids) >= 4:
        w_sqrt = np.sqrt(np.maximum(face_areas, 1e-12))[:, None]
        centered_c = (face_centroids - origin) * w_sqrt
        _, s_c, vt_c = np.linalg.svd(centered_c, full_matrices=False)
        if len(s_c) >= 2 and float(s_c[1]) > 1e-6:
            normal = vt_c[-1]
        else:
            _, _, vt = np.linalg.svd(points - origin, full_matrices=False)
            normal = vt[-1]
    else:
        _, _, vt = np.linalg.svd(points - origin, full_matrices=False)
        normal = vt[-1]
    normal /= np.linalg.norm(normal) + 1e-12

    mean_n = (face_normals * face_areas[:, None]).sum(axis=0)
    if float(np.dot(normal, mean_n)) < 0.0:
        normal = -normal

    dist = (points - origin) @ normal
    origin = origin + float(dist.mean()) * normal
    residuals = np.abs((points - origin) @ normal)

    rms = float(np.sqrt(np.mean(residuals * residuals)))
    max_err = float(np.max(residuals))
    pred_n = np.broadcast_to(normal[None, :], face_normals.shape)
    n_rms = _normal_rms_deg(pred_n, face_normals, face_areas)

    return PrimitiveFit(
        region_id=-1,
        ptype=PrimitiveType.PLANE,
        params={"origin": origin, "normal": normal, "normal_rms_deg": n_rms},
        rms_error=rms,
        max_error=max_err,
        inlier_ratio=1.0,
    )


def _fit_sphere(
    points: np.ndarray,
    face_centroids: np.ndarray,
    face_normals: np.ndarray,
    face_areas: np.ndarray,
    bbox_diag: float,
) -> PrimitiveFit | None:
    # A genuine sphere / dome cap needs >= 16 faces and >= 12 vertices; tiny stair treads/brackets are never spheres
    if len(points) < 12 or len(face_centroids) < 16:
        return None
    # Require genuine 2-axis normal variation (excludes flat plates and 1D curved cylinders/strips)
    n_centered = face_normals - face_normals.mean(axis=0)
    sv_n = np.linalg.svd(n_centered, compute_uv=False)
    if len(sv_n) < 2 or float(sv_n[1]) / max(float(np.sqrt(len(face_normals))), 1.0) < 0.08:
        return None
    A = np.column_stack([2.0 * points, np.ones(len(points))])
    b = np.einsum("ij,ij->i", points, points)
    try:
        sol, _, _, _ = np.linalg.lstsq(A, b, rcond=None)
    except np.linalg.LinAlgError:
        return None
    c0 = sol[:3]
    r0_sq = sol[3] + float(np.dot(c0, c0))
    if r0_sq <= 1e-6:
        return None
    r0 = float(np.sqrt(r0_sq))
    if r0 > bbox_diag * 20.0:
        return None

    pts_lm = _subsample_for_lm(points)
    def res_fn(x: np.ndarray) -> np.ndarray:
        c = x[:3]
        r = abs(x[3])
        return np.linalg.norm(pts_lm - c, axis=1) - r

    opt = least_squares(res_fn, np.array([c0[0], c0[1], c0[2], r0]), method="lm", max_nfev=200)
    center = opt.x[:3]
    radius = abs(float(opt.x[3]))
    if radius < 1e-3 or radius > bbox_diag * 20.0:
        return None

    residuals = np.abs(np.linalg.norm(points - center, axis=1) - radius)
    rms = float(np.sqrt(np.mean(residuals * residuals)))
    max_err = float(np.max(residuals))

    radial = face_centroids - center
    radial_n = radial / (np.linalg.norm(radial, axis=1, keepdims=True) + 1e-12)
    outward = float(np.sum(np.einsum("ij,ij->i", radial_n, face_normals) * face_areas)) >= 0.0
    n_rms = _normal_rms_deg(radial_n, face_normals, face_areas)
    # Reject degenerate spheres where radial vectors are nearly planar/1D (e.g. narrow rings or strips)
    p_rad = (points - center) / (np.linalg.norm(points - center, axis=1, keepdims=True) + 1e-12)
    sv_r = np.linalg.svd(p_rad - p_rad.mean(axis=0), compute_uv=False)
    if len(sv_r) < 2 or float(sv_r[1]) / max(float(np.sqrt(len(points))), 1.0) < 0.08:
        return None

    return PrimitiveFit(
        region_id=-1,
        ptype=PrimitiveType.SPHERE,
        params={"center": center, "radius": radius, "outward": outward, "normal_rms_deg": n_rms},
        rms_error=rms,
        max_error=max_err,
        inlier_ratio=1.0,
    )


def _fit_cylinder(
    points: np.ndarray,
    face_centroids: np.ndarray,
    face_normals: np.ndarray,
    face_areas: np.ndarray,
    bbox_diag: float,
) -> PrimitiveFit | None:
    if len(points) < 6:
        return None

    w = face_areas / (float(face_areas.sum()) + 1e-12)
    cov_n = (face_normals * w[:, None]).T @ face_normals
    _eigvals, eigvecs = np.linalg.eigh(cov_n)
    axis0 = eigvecs[:, 0]
    axis0 /= np.linalg.norm(axis0) + 1e-12

    # Refine initial cylinder axis via pairwise normal cross-product voting (robust on partial arcs / curved pipes)
    if len(face_normals) >= 6:
        idx_s = np.linspace(0, len(face_normals) - 1, min(len(face_normals), 24), dtype=int)
        ns = face_normals[idx_s]
        crosses = np.cross(ns[:, None, :], ns[None, :, :]).reshape(-1, 3)
        norms_c = np.linalg.norm(crosses, axis=1)
        valid_c = norms_c > 0.15  # >= ~9 deg between normals
        if np.any(valid_c):
            dirs = crosses[valid_c] / norms_c[valid_c, None]
            # Align sign to axis0 and take weighted median direction
            signs = np.where((dirs @ axis0) >= 0.0, 1.0, -1.0)
            voted = np.median(dirs * signs[:, None], axis=0)
            vnorm = float(np.linalg.norm(voted))
            if vnorm > 0.5:
                cand_ax = voted / vnorm
                # Use voted axis if it is more orthogonal to face normals than PCA axis0
                if float(np.mean(np.abs(face_normals @ cand_ax))) < float(np.mean(np.abs(face_normals @ axis0))):
                    axis0 = cand_ax

    u0, v0 = _orthonormal_basis(axis0)
    p_mean = points.mean(axis=0)
    rel = points - p_mean
    xy = np.column_stack([rel @ u0, rel @ v0])
    c2d, r0 = _fit_circle_2d_kasa(xy)
    if r0 < 1e-3 or r0 > bbox_diag * 20.0:
        return None

    x0 = np.array([0.0, 0.0, c2d[0], c2d[1], r0], dtype=np.float64)

    def unpack(x: np.ndarray):
        a = axis0 + x[0] * u0 + x[1] * v0
        a /= np.linalg.norm(a) + 1e-12
        o = p_mean + x[2] * u0 + x[3] * v0
        r = abs(float(x[4]))
        return o, a, r

    pts_lm = _subsample_for_lm(points)
    def res_fn(x: np.ndarray) -> np.ndarray:
        o, a, r = unpack(x)
        d = pts_lm - o
        perp = d - ((d @ a)[:, None] * a[None, :])
        return np.linalg.norm(perp, axis=1) - r

    opt = least_squares(res_fn, x0, method="lm", max_nfev=300)
    origin, axis, radius = unpack(opt.x)
    if radius < 1e-3 or radius > bbox_diag * 20.0:
        return None

    t_vals = (points - origin) @ axis
    origin = origin + float(t_vals.min()) * axis

    d = points - origin
    perp = d - ((d @ axis)[:, None] * axis[None, :])
    residuals = np.abs(np.linalg.norm(perp, axis=1) - radius)
    rms = float(np.sqrt(np.mean(residuals * residuals)))
    max_err = float(np.max(residuals))

    dc = face_centroids - origin
    radial = dc - ((dc @ axis)[:, None] * axis[None, :])
    radial_n = radial / (np.linalg.norm(radial, axis=1, keepdims=True) + 1e-12)
    outward = float(np.sum(np.einsum("ij,ij->i", radial_n, face_normals) * face_areas)) >= 0.0
    n_rms = _normal_rms_deg(radial_n, face_normals, face_areas)

    return PrimitiveFit(
        region_id=-1,
        ptype=PrimitiveType.CYLINDER,
        params={"origin": origin, "axis": axis, "radius": radius, "outward": outward, "normal_rms_deg": n_rms},
        rms_error=rms,
        max_error=max_err,
        inlier_ratio=1.0,
    )


def _fit_cone(
    points: np.ndarray,
    face_centroids: np.ndarray,
    face_normals: np.ndarray,
    face_areas: np.ndarray,
    bbox_diag: float,
    min_half_angle_deg: float,
) -> PrimitiveFit | None:
    if len(points) < 8:
        return None

    w = face_areas / (float(face_areas.sum()) + 1e-12)
    mean_n = (face_normals * w[:, None]).sum(axis=0)
    dn = face_normals - mean_n[None, :]
    cov_dn = (dn * w[:, None]).T @ dn
    _eigvals, eigvecs = np.linalg.eigh(cov_dn)
    axis0 = eigvecs[:, 0]
    axis0 /= np.linalg.norm(axis0) + 1e-12

    sin_a = float(np.clip(abs(np.dot(mean_n, axis0)), 0.0, 0.99))
    alpha0 = float(np.arcsin(sin_a))
    if np.rad2deg(alpha0) < min_half_angle_deg or np.rad2deg(alpha0) > 85.0:
        return None

    u0, v0 = _orthonormal_basis(axis0)
    p_mean = points.mean(axis=0)
    t_vals = (points - p_mean) @ axis0
    t_med = float(np.median(t_vals))
    low_pts = points[t_vals <= t_med]
    high_pts = points[t_vals >= t_med]
    if len(low_pts) < 3 or len(high_pts) < 3:
        return None
    rel_l = low_pts - p_mean
    rel_h = high_pts - p_mean
    c_l, r_l = _fit_circle_2d_kasa(np.column_stack([rel_l @ u0, rel_l @ v0]))
    c_h, r_h = _fit_circle_2d_kasa(np.column_stack([rel_h @ u0, rel_h @ v0]))
    if r_h < r_l:
        axis0 = -axis0
        u0, v0 = _orthonormal_basis(axis0)
        t_vals = -t_vals
        r_l, r_h = r_h, r_l
        c_l, c_h = -c_l, -c_h

    t_min = float(t_vals.min())
    t_max = float(t_vals.max())
    if t_max - t_min < 1e-4:
        return None
    c_mid = 0.5 * (c_l + c_h)
    o_init = p_mean + c_mid[0] * u0 + c_mid[1] * v0 + t_min * axis0
    d_init = points - o_init
    h_init = d_init @ axis0
    rho_init = np.linalg.norm(d_init - h_init[:, None] * axis0[None, :], axis=1)
    slope, r_ref0 = np.polyfit(h_init, rho_init, 1)
    if slope <= np.tan(np.deg2rad(min_half_angle_deg)):
        return None
    alpha0 = float(np.arctan(slope))
    r_ref0 = max(1e-3, float(r_ref0))

    x0 = np.array([0.0, 0.0, 0.0, 0.0, r_ref0, alpha0], dtype=np.float64)

    def unpack(x: np.ndarray):
        a = axis0 + x[0] * u0 + x[1] * v0
        a /= np.linalg.norm(a) + 1e-12
        o = o_init + x[2] * u0 + x[3] * v0
        r_ref = max(1e-4, float(x[4]))
        alpha = float(np.clip(x[5], np.deg2rad(0.5), np.deg2rad(85.0)))
        return o, a, r_ref, alpha

    pts_lm = _subsample_for_lm(points)
    def res_fn(x: np.ndarray) -> np.ndarray:
        o, a, r_ref, alpha = unpack(x)
        d = pts_lm - o
        h = d @ a
        rho = np.linalg.norm(d - h[:, None] * a[None, :], axis=1)
        return (rho - r_ref) * np.cos(alpha) - h * np.sin(alpha)

    opt = least_squares(res_fn, x0, method="trf", max_nfev=300)
    origin, axis, r_ref, alpha = unpack(opt.x)
    if np.rad2deg(alpha) < min_half_angle_deg or r_ref > bbox_diag * 20.0:
        return None

    h_all = (points - origin) @ axis
    h_min = float(h_all.min())
    r_at_min = r_ref + h_min * np.tan(alpha)
    if r_at_min < 1e-4:
        h_shift = (1e-3 - r_ref) / (np.tan(alpha) + 1e-12)
        origin = origin + h_shift * axis
        r_ref = 1e-3
    else:
        origin = origin + h_min * axis
        r_ref = float(r_at_min)

    d = points - origin
    h = d @ axis
    rho = np.linalg.norm(d - h[:, None] * axis[None, :], axis=1)
    residuals = np.abs((rho - r_ref) * np.cos(alpha) - h * np.sin(alpha))
    rms = float(np.sqrt(np.mean(residuals * residuals)))
    max_err = float(np.max(residuals))

    dc = face_centroids - origin
    hc = dc @ axis
    radial = dc - hc[:, None] * axis[None, :]
    radial_n = radial / (np.linalg.norm(radial, axis=1, keepdims=True) + 1e-12)
    cone_out_n = radial_n * np.cos(alpha) - axis[None, :] * np.sin(alpha)
    cone_out_n /= np.linalg.norm(cone_out_n, axis=1, keepdims=True) + 1e-12
    outward = float(np.sum(np.einsum("ij,ij->i", cone_out_n, face_normals) * face_areas)) >= 0.0
    n_rms = _normal_rms_deg(cone_out_n, face_normals, face_areas)

    return PrimitiveFit(
        region_id=-1,
        ptype=PrimitiveType.CONE,
        params={
            "origin": origin,
            "axis": axis,
            "ref_radius": r_ref,
            "half_angle": alpha,
            "outward": outward,
            "normal_rms_deg": n_rms,
        },
        rms_error=rms,
        max_error=max_err,
        inlier_ratio=1.0,
    )




def _fit_torus(
    points: np.ndarray,
    face_centroids: np.ndarray,
    face_normals: np.ndarray,
    face_areas: np.ndarray,
    bbox_diag: float,
) -> PrimitiveFit | None:
    if len(points) < 12:
        return None
    c0 = points.mean(axis=0)
    centered = points - c0
    cov = (centered.T @ centered) / max(len(points), 1)
    _eigvals, eigvecs = np.linalg.eigh(cov)
    # Smallest variance axis of a full or planar-arc torus is its revolution axis
    axis0 = eigvecs[:, 0]
    axis0 /= np.linalg.norm(axis0) + 1e-12
    u0, v0 = _orthonormal_basis(axis0)

    h0 = centered @ axis0
    rho0 = np.linalg.norm(centered - h0[:, None] * axis0[None, :], axis=1)
    R0 = float(np.median(rho0))
    r0 = float(max(0.5, np.std(h0) * 1.4))
    if R0 < 1e-2 or R0 > bbox_diag * 10.0:
        return None

    x0 = np.array([0.0, 0.0, 0.0, 0.0, 0.0, R0, min(r0, R0 * 0.8)], dtype=np.float64)

    def unpack(x: np.ndarray):
        a = axis0 + x[0] * u0 + x[1] * v0
        a /= np.linalg.norm(a) + 1e-12
        c = c0 + x[2] * u0 + x[3] * v0 + x[4] * axis0
        R = max(1e-3, abs(float(x[5])))
        r = max(1e-3, abs(float(x[6])))
        return c, a, R, r

    pts_lm = _subsample_for_lm(points)
    def res_fn(x: np.ndarray) -> np.ndarray:
        c, a, R, r = unpack(x)
        d = pts_lm - c
        h = d @ a
        rho = np.linalg.norm(d - h[:, None] * a[None, :], axis=1)
        return np.sqrt((rho - R) ** 2 + h ** 2) - r

    try:
        opt = least_squares(res_fn, x0, method="trf", max_nfev=45, ftol=1e-4, xtol=1e-4)
    except Exception:
        return None
    center, axis, R, r = unpack(opt.x)
    if r < 0.2 or R <= r * 1.05 or R > bbox_diag * 10.0:
        return None

    d = points - center
    h = d @ axis
    rho = np.linalg.norm(d - h[:, None] * axis[None, :], axis=1)
    residuals = np.abs(np.sqrt((rho - R) ** 2 + h ** 2) - r)
    rms = float(np.sqrt(np.mean(residuals * residuals)))
    max_err = float(np.max(residuals))

    # Analytic outward normal on torus
    dc = face_centroids - center
    hc = dc @ axis
    rad_vec = dc - hc[:, None] * axis[None, :]
    rad_norm = np.linalg.norm(rad_vec, axis=1, keepdims=True)
    spine_pts = center[None, :] + R * (rad_vec / np.where(rad_norm < 1e-12, 1.0, rad_norm))
    tube_vec = face_centroids - spine_pts
    tube_n = tube_vec / (np.linalg.norm(tube_vec, axis=1, keepdims=True) + 1e-12)
    outward = float(np.sum(np.einsum("ij,ij->i", tube_n, face_normals) * face_areas)) >= 0.0
    n_rms = _normal_rms_deg(tube_n, face_normals, face_areas)

    return PrimitiveFit(
        region_id=-1,
        ptype=PrimitiveType.TORUS,
        params={
            "center": center,
            "axis": axis,
            "major_radius": R,
            "minor_radius": r,
            "outward": outward,
            "normal_rms_deg": n_rms,
        },
        rms_error=rms,
        max_error=max_err,
        inlier_ratio=1.0,
    )


def fit_region_primitive(
    mesh: MeshData, region: FaceRegion, cfg: PipelineConfig | None = None
) -> PrimitiveFit:
    """Fit Plane, Sphere, Cylinder, and Cone candidates and select the best normal-consistent model."""
    cfg = cfg or PipelineConfig()
    f_idx = region.face_indices
    v_idx = np.unique(mesh.faces[f_idx].ravel())
    points = mesh.vertices[v_idx]
    centroids = mesh.face_centroids[f_idx]
    normals = mesh.face_normals[f_idx]
    areas = mesh.face_areas[f_idx]

    plane_fit = _fit_plane(points, centroids, normals, areas)
    plane_fit.region_id = region.region_id
    plane_fit.inlier_ratio = float(
        np.mean(np.abs((points - plane_fit.params["origin"]) @ plane_fit.params["normal"]) <= cfg.rms_threshold_mm)
    )

    if (plane_fit.rms_error <= cfg.plane_preference_rms_mm and plane_fit.params["normal_rms_deg"] <= 5.0) or len(f_idx) <= 3:
        return plane_fit

    candidates: list[PrimitiveFit] = [plane_fit]
    fast_rms = max(cfg.rms_threshold_mm, 0.05)

    cyl = _fit_cylinder(points, centroids, normals, areas, mesh.bbox_diag)
    if cyl is not None:
        cyl.region_id = region.region_id
        if cyl.rms_error <= fast_rms and cyl.params.get("normal_rms_deg", 99.0) <= 3.5:
            return cyl
        candidates.append(cyl)

    sph = _fit_sphere(points, centroids, normals, areas, mesh.bbox_diag)
    if sph is not None:
        sph.region_id = region.region_id
        if sph.rms_error <= fast_rms and sph.params.get("normal_rms_deg", 99.0) <= 3.5:
            return sph
        candidates.append(sph)

    cone = _fit_cone(points, centroids, normals, areas, mesh.bbox_diag, cfg.cone_min_half_angle_deg)
    if cone is not None:
        cone.region_id = region.region_id
        if cone.rms_error <= fast_rms and cone.params.get("normal_rms_deg", 99.0) <= 3.5:
            return cone
        candidates.append(cone)

    if len(f_idx) >= 16:
        torus = _fit_torus(points, centroids, normals, areas, mesh.bbox_diag)
        if torus is not None:
            torus.region_id = region.region_id
            candidates.append(torus)

    # Filter out geometrically inconsistent models (e.g., sphere passing through cylinder end-caps)
    valid_cands = [c for c in candidates if c.params.get("normal_rms_deg", 99.0) <= 12.0]
    if not valid_cands:
        valid_cands = candidates

    complexity = {
        PrimitiveType.PLANE: 0,
        PrimitiveType.CYLINDER: 1,
        PrimitiveType.CONE: 2,
        PrimitiveType.SPHERE: 3,
        PrimitiveType.TORUS: 4,
    }

    # Combined score: position RMS + small normal-consistency tie-breaker
    def score(f: PrimitiveFit) -> float:
        return f.rms_error + 0.002 * f.params.get("normal_rms_deg", 0.0)

    best = min(valid_cands, key=score)

    for cand in sorted(valid_cands, key=lambda f: complexity[f.ptype]):
        if cand.rms_error <= cfg.rms_threshold_mm and score(cand) <= score(best) * cfg.plane_preference_margin + 1e-4:
            best = cand
            break

    # Compute accurate inlier_ratio for the winning primitive (not just planes)
    thr = max(float(cfg.rms_threshold_mm), 1e-4)
    if best.ptype == PrimitiveType.PLANE:
        d_in = np.abs((points - best.params["origin"]) @ best.params["normal"])
    elif best.ptype == PrimitiveType.SPHERE:
        d_in = np.abs(np.linalg.norm(points - best.params["center"], axis=1) - float(best.params["radius"]))
    elif best.ptype == PrimitiveType.CYLINDER:
        rel = points - best.params["origin"]
        ax = best.params["axis"]
        proj = (rel @ ax)[:, None] * ax[None, :]
        d_in = np.abs(np.linalg.norm(rel - proj, axis=1) - float(best.params["radius"]))
    elif best.ptype == PrimitiveType.CONE:
        rel = points - best.params["origin"]
        ax = best.params["axis"]
        h = rel @ ax
        r_perp = np.linalg.norm(rel - h[:, None] * ax[None, :], axis=1)
        r_ref = float(best.params["ref_radius"])
        ha = float(best.params["half_angle"])
        d_in = np.abs((r_perp - (r_ref + h * np.tan(ha))) * np.cos(ha))
    elif best.ptype == PrimitiveType.TORUS:
        rel = points - best.params["center"]
        ax = best.params["axis"]
        h = rel @ ax
        r_rad = np.linalg.norm(rel - h[:, None] * ax[None, :], axis=1)
        d_in = np.abs(np.hypot(r_rad - float(best.params["major_radius"]), h) - float(best.params["minor_radius"]))
    else:
        d_in = None
    if d_in is not None and len(d_in) > 0:
        best.inlier_ratio = float(np.mean(d_in <= thr))
    return best


def merge_coplanar_regions(
    mesh: MeshData,
    regions: list[FaceRegion],
    fits: dict[int, PrimitiveFit],
    angle_tol_deg: float = 2.0,
    offset_tol_mm: float = 0.12,
) -> tuple[list[FaceRegion], dict[int, PrimitiveFit]]:
    """Merge adjacent coplanar PLANE regions into single clean planar CAD faces."""
    if len(regions) <= 1:
        return regions, fits

    # Build face -> region_id lookup and region adjacency via shared edges
    face_to_reg = np.full(len(mesh.faces), -1, dtype=np.int32)
    reg_map: dict[int, FaceRegion] = {}
    for r in regions:
        face_to_reg[r.face_indices] = r.region_id
        reg_map[r.region_id] = r

    # Fast edge-based adjacency
    f = mesh.faces
    edges = np.vstack([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]])
    e_sorted = np.sort(edges, axis=1)
    f_ids = np.tile(np.arange(len(f), dtype=np.int32), 3)
    keys = e_sorted[:, 0].astype(np.int64) * (len(mesh.vertices) + 1) + e_sorted[:, 1].astype(np.int64)
    order = np.argsort(keys)
    ks = keys[order]
    fs = f_ids[order]
    same = ks[:-1] == ks[1:]
    r1 = face_to_reg[fs[:-1][same]]
    r2 = face_to_reg[fs[1:][same]]
    diff = (r1 != r2) & (r1 >= 0) & (r2 >= 0)

    # Union-Find over adjacent coplanar PLANE regions
    parent: dict[int, int] = {r.region_id: r.region_id for r in regions}

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    cos_thr = float(np.cos(np.deg2rad(angle_tol_deg)))
    for a, b in zip(r1[diff].tolist(), r2[diff].tolist()):
        ra, rb = find(a), find(b)
        if ra == rb:
            continue
        fa, fb = fits.get(ra), fits.get(rb)
        if fa is None or fb is None:
            continue
        if fa.ptype != PrimitiveType.PLANE or fb.ptype != PrimitiveType.PLANE:
            continue
        na, nb = fa.params["normal"], fb.params["normal"]
        if float(np.dot(na, nb)) < cos_thr:
            continue
        oa, ob = fa.params["origin"], fb.params["origin"]
        if abs(float(np.dot(ob - oa, na))) > offset_tol_mm:
            continue
        # Merge smaller into larger
        if len(reg_map[ra].face_indices) < len(reg_map[rb].face_indices):
            ra, rb = rb, ra
        parent[rb] = ra

    groups: dict[int, list[int]] = {}
    for r in regions:
        groups.setdefault(find(r.region_id), []).append(r.region_id)

    if len(groups) == len(regions):
        return regions, fits

    from .segmentation import extract_boundary_loops

    new_regions: list[FaceRegion] = []
    new_fits: dict[int, PrimitiveFit] = {}
    new_face_labels = np.full(len(mesh.faces), -1, dtype=np.int64)

    for new_id, (root_id, members) in enumerate(groups.items()):
        if len(members) == 1:
            r = reg_map[root_id]
            nr = FaceRegion(
                region_id=new_id,
                face_indices=r.face_indices,
                area=r.area,
                mean_normal=r.mean_normal.copy(),
                boundary_loops=list(r.boundary_loops),
                neighbor_ids=set(),
            )
            nf = fits[root_id]
            nf.region_id = new_id
        else:
            f_idx = np.sort(np.concatenate([reg_map[m].face_indices for m in members]))
            r_area = float(mesh.face_areas[f_idx].sum())
            w_n = (mesh.face_normals[f_idx] * mesh.face_areas[f_idx, None]).sum(axis=0)
            n_norm = float(np.linalg.norm(w_n))
            mean_n = w_n / n_norm if n_norm > 1e-12 else mesh.face_normals[f_idx[0]].copy()
            loops = extract_boundary_loops(mesh, f_idx)
            nr = FaceRegion(
                region_id=new_id,
                face_indices=f_idx,
                area=r_area,
                mean_normal=mean_n,
                boundary_loops=loops,
                neighbor_ids=set(),
            )
            v_idx = np.unique(mesh.faces[f_idx].ravel())
            nf = _fit_plane(
                mesh.vertices[v_idx],
                mesh.face_centroids[f_idx],
                mesh.face_normals[f_idx],
                mesh.face_areas[f_idx],
            )
            nf.region_id = new_id
        new_face_labels[nr.face_indices] = new_id
        new_regions.append(nr)
        new_fits[new_id] = nf

    # Rebuild accurate neighbor_ids on merged FaceRegion objects
    for f0, f1 in mesh.face_adjacency:
        l0, l1 = int(new_face_labels[f0]), int(new_face_labels[f1])
        if l0 != l1 and l0 >= 0 and l1 >= 0:
            new_regions[l0].neighbor_ids.add(l1)
            new_regions[l1].neighbor_ids.add(l0)

    return new_regions, new_fits
