"""Analytic primitive fitting (Plane, Sphere, Cylinder, Cone, Torus) with normal-verified LM refinement."""

from __future__ import annotations

import numpy as np

from ..core.types import FaceRegion, MeshData, PipelineConfig, PrimitiveFit, PrimitiveType

_MAX_INIT_PTS = 2000
_MAX_EVAL_PTS = 50000


def _subsample_for_lm(points: np.ndarray, max_pts: int = 400) -> np.ndarray:
    """Deterministically subsample dense point sets so LM optimization stays <5 ms."""
    if len(points) <= max_pts:
        return points
    idx = np.linspace(0, len(points) - 1, max_pts, dtype=int)
    return points[idx]


def _svd3_via_eigh(x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Return (singular_values_desc, smallest_right_singular_vec) for an (N, 3) array via 3x3 eigh."""
    cov = x.T @ x
    eigvals, eigvecs = np.linalg.eigh(cov)
    sv = np.sqrt(np.maximum(eigvals[::-1], 0.0))
    return sv, eigvecs[:, 0]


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
    if len(xy) > _MAX_INIT_PTS:
        xy = _subsample_for_lm(xy, _MAX_INIT_PTS)
    x, y = xy[:, 0], xy[:, 1]
    A = np.column_stack([2.0 * x, 2.0 * y, np.ones_like(x)])
    b = x * x + y * y
    try:
        sol, _, _, _ = np.linalg.lstsq(A, b, rcond=None)
    except np.linalg.LinAlgError:
        c = xy.mean(axis=0)
        r = float(np.mean(np.linalg.norm(xy - c, axis=1)))
        return c.astype(np.float64), max(1e-4, r)
    cx, cy, c0 = sol
    r_sq = max(1e-8, float(c0 + cx * cx + cy * cy))
    return np.array([cx, cy], dtype=np.float64), float(np.sqrt(r_sq))


def _normal_rms_deg(pred_normals: np.ndarray, face_normals: np.ndarray, face_areas: np.ndarray) -> float:
    """Area-weighted RMS angular deviation (degrees) between predicted surface normals and mesh face normals."""
    if len(face_normals) == 0:
        return 0.0
    dots = np.clip(np.abs(np.einsum("ij,ij->i", pred_normals, face_normals)), 0.0, 1.0)
    ang_deg = np.rad2deg(np.arccos(dots))
    area_sum = float(face_areas.sum())
    if area_sum > 1e-12:
        w = face_areas / area_sum
        return float(np.sqrt(np.sum(w * ang_deg * ang_deg)))
    return float(np.sqrt(np.mean(ang_deg * ang_deg)))


def _fit_plane(
    points: np.ndarray,
    face_centroids: np.ndarray,
    face_normals: np.ndarray,
    face_areas: np.ndarray,
) -> PrimitiveFit:
    if len(points) == 0:
        return PrimitiveFit(
            region_id=-1,
            ptype=PrimitiveType.PLANE,
            params={"origin": np.zeros(3, dtype=np.float64), "normal": np.array([0.0, 0.0, 1.0]), "normal_rms_deg": 0.0},
            rms_error=0.0,
            max_error=0.0,
            inlier_ratio=1.0,
        )

    area_sum = float(face_areas.sum())
    if area_sum > 1e-12 and len(face_centroids) > 0:
        origin = (face_centroids * face_areas[:, None]).sum(axis=0) / area_sum
    else:
        origin = points.mean(axis=0)

    # Area-weighted centroid covariance + vertex covariance prevents dense tiny boundary triangles
    # from biasing the planar normal away from the large flat interior.
    if len(face_centroids) >= 4 and area_sum > 1e-12:
        w_sqrt = np.sqrt(np.maximum(face_areas, 1e-12))[:, None]
        centered_c = (face_centroids - origin) * w_sqrt
        s_c, v_min_c = _svd3_via_eigh(centered_c)
        if len(s_c) >= 2 and float(s_c[1]) > 1e-6:
            normal = v_min_c
        else:
            _, normal = _svd3_via_eigh(points - origin)
    else:
        _, normal = _svd3_via_eigh(points - origin)

    n_len = float(np.linalg.norm(normal))
    if n_len < 1e-12:
        normal = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    else:
        normal = normal / n_len

    if len(face_normals) > 0:
        mean_n = (face_normals * face_areas[:, None]).sum(axis=0) if area_sum > 1e-12 else face_normals.mean(axis=0)
        if float(np.dot(normal, mean_n)) < 0.0:
            normal = -normal

    dist = (points - origin) @ normal
    origin = origin + float(dist.mean()) * normal
    residuals = np.abs((points - origin) @ normal)

    rms = float(np.sqrt(np.mean(residuals * residuals)))
    max_err = float(np.max(residuals))
    robust_rms = rms
    robust_inlier_frac = 1.0

    # Outlier-resistant refit: if >=85% of vertices lie tightly on a plane and a few
    # extreme spike outliers dominate least-squares SVD, refit origin/normal on inliers.
    if len(points) >= 12 and rms > 0.05:
        med_d = float(np.median(residuals))
        if max_err > max(0.3, 4.0 * max(med_d, 1e-4)):
            inlier_thr = max(0.15, 3.5 * max(med_d, 0.02))
            in_mask = residuals <= inlier_thr
            if float(np.mean(in_mask)) >= 0.85 and int(np.sum(in_mask)) >= 6:
                in_pts = points[in_mask]
                in_origin = in_pts.mean(axis=0)
                _, in_norm = _svd3_via_eigh(in_pts - in_origin)
                in_nlen = float(np.linalg.norm(in_norm))
                if in_nlen > 1e-12:
                    in_norm = in_norm / in_nlen
                    if float(np.dot(in_norm, normal)) < 0.0:
                        in_norm = -in_norm
                    in_res = np.abs((in_pts - in_origin) @ in_norm)
                    in_rms = float(np.sqrt(np.mean(in_res * in_res)))
                    if in_rms < 0.5 * rms:
                        origin = in_origin
                        normal = in_norm
                        residuals = np.abs((points - origin) @ normal)
                        rms = float(np.sqrt(np.mean(residuals * residuals)))
                        max_err = float(np.max(residuals))
                        robust_rms = in_rms
                        robust_inlier_frac = float(np.mean(in_mask))

    pred_n = np.broadcast_to(normal[None, :], face_normals.shape)
    n_rms = _normal_rms_deg(pred_n, face_normals, face_areas)

    return PrimitiveFit(
        region_id=-1,
        ptype=PrimitiveType.PLANE,
        params={
            "origin": origin,
            "normal": normal,
            "normal_rms_deg": n_rms,
            "robust_rms": robust_rms,
            "robust_inlier_frac": robust_inlier_frac,
        },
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
    sv_n, _ = _svd3_via_eigh(n_centered)
    if len(sv_n) < 2 or float(sv_n[1]) / max(float(np.sqrt(len(face_normals))), 1.0) < 0.08:
        return None

    pts_init = _subsample_for_lm(points, _MAX_INIT_PTS)
    A = np.column_stack([2.0 * pts_init, np.ones(len(pts_init))])
    b = np.einsum("ij,ij->i", pts_init, pts_init)
    try:
        sol, _, _, _ = np.linalg.lstsq(A, b, rcond=None)
    except np.linalg.LinAlgError:
        return None
    c0 = sol[:3]
    r0_sq = float(sol[3] + np.dot(c0, c0))
    if r0_sq <= 1e-6:
        return None
    r0 = float(np.sqrt(r0_sq))
    if r0 > bbox_diag * 20.0:
        return None

    pts_lm = _subsample_for_lm(points)

    from scipy.optimize import least_squares

    def res_fn(x: np.ndarray) -> np.ndarray:
        c = x[:3]
        r = abs(x[3])
        return np.linalg.norm(pts_lm - c, axis=1) - r

    def jac_fn(x: np.ndarray) -> np.ndarray:
        d = pts_lm - x[:3]
        rho = np.linalg.norm(d, axis=1)
        safe_rho = np.where(rho < 1e-12, 1.0, rho)
        J = np.empty((len(pts_lm), 4), dtype=np.float64)
        J[:, :3] = -d / safe_rho[:, None]
        J[:, 3] = -1.0 if x[3] >= 0.0 else 1.0
        return J

    try:
        opt = least_squares(res_fn, np.array([c0[0], c0[1], c0[2], r0]), jac=jac_fn, method="lm", max_nfev=200)
    except Exception:
        return None
    center = opt.x[:3]
    radius = abs(float(opt.x[3]))
    if radius < 1e-3 or radius > bbox_diag * 20.0 or not np.all(np.isfinite(center)):
        return None

    pts_eval = _subsample_for_lm(points, _MAX_EVAL_PTS)
    p_rel = pts_eval - center
    p_norms = np.linalg.norm(p_rel, axis=1)
    residuals = np.abs(p_norms - radius)
    rms = float(np.sqrt(np.mean(residuals * residuals)))
    max_err = float(np.max(residuals))

    radial = face_centroids - center
    radial_n = radial / (np.linalg.norm(radial, axis=1, keepdims=True) + 1e-12)
    outward = float(np.sum(np.einsum("ij,ij->i", radial_n, face_normals) * face_areas)) >= 0.0
    n_rms = _normal_rms_deg(radial_n, face_normals, face_areas)

    # Reject degenerate spheres where radial vectors are nearly planar/1D (e.g. narrow rings or strips)
    p_rad = p_rel / (p_norms[:, None] + 1e-12)
    sv_r, _ = _svd3_via_eigh(p_rad - p_rad.mean(axis=0))
    if len(sv_r) < 2 or float(sv_r[1]) / max(float(np.sqrt(len(pts_eval))), 1.0) < 0.08:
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
    if len(points) < 6 or len(face_normals) < 3:
        return None

    area_sum = float(face_areas.sum())
    w = face_areas / area_sum if area_sum > 1e-12 else np.full(len(face_normals), 1.0 / len(face_normals))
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
    pts_init = _subsample_for_lm(points, _MAX_INIT_PTS)
    p_mean = pts_init.mean(axis=0)
    rel = pts_init - p_mean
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

    from scipy.optimize import least_squares

    def res_fn(x: np.ndarray) -> np.ndarray:
        o, a, r = unpack(x)
        d = pts_lm - o
        perp = d - ((d @ a)[:, None] * a[None, :])
        return np.linalg.norm(perp, axis=1) - r

    def jac_fn(x: np.ndarray) -> np.ndarray:
        a_raw = axis0 + x[0] * u0 + x[1] * v0
        L = float(np.linalg.norm(a_raw)) + 1e-12
        a = a_raw / L
        o = p_mean + x[2] * u0 + x[3] * v0
        d = pts_lm - o
        h = d @ a
        perp = d - h[:, None] * a[None, :]
        rho = np.linalg.norm(perp, axis=1)
        inv_rho = np.where(rho < 1e-12, 0.0, 1.0 / np.where(rho < 1e-12, 1.0, rho))
        pu = perp @ u0
        pv = perp @ v0
        J = np.empty((len(pts_lm), 5), dtype=np.float64)
        coeff_a = -(h * inv_rho) / L
        J[:, 0] = coeff_a * pu
        J[:, 1] = coeff_a * pv
        J[:, 2] = -pu * inv_rho
        J[:, 3] = -pv * inv_rho
        J[:, 4] = -1.0 if x[4] >= 0.0 else 1.0
        return J

    try:
        opt = least_squares(res_fn, x0, jac=jac_fn, method="lm", max_nfev=300)
    except Exception:
        return None
    origin, axis, radius = unpack(opt.x)
    if radius < 1e-3 or radius > bbox_diag * 20.0 or not np.all(np.isfinite(origin)):
        return None

    pts_eval = _subsample_for_lm(points, _MAX_EVAL_PTS)
    t_vals = (pts_eval - origin) @ axis
    origin = origin + float(t_vals.min()) * axis

    d = pts_eval - origin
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
    if len(points) < 8 or len(face_normals) < 4:
        return None

    area_sum = float(face_areas.sum())
    w = face_areas / area_sum if area_sum > 1e-12 else np.full(len(face_normals), 1.0 / len(face_normals))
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

    pts_init = _subsample_for_lm(points, _MAX_INIT_PTS)
    u0, v0 = _orthonormal_basis(axis0)
    p_mean = pts_init.mean(axis=0)
    # Estimate the transverse cone axis from the projected source
    # normals. The radial component of a conical normal points towards
    # (or away from) the axis, independent of the cone radius at that z.
    # This is more stable for a partial cone than fitting two circles to
    # mixed radii and avoids the incorrect sign change of one basis axis.
    xy_c = np.column_stack([(face_centroids-p_mean)@u0,(face_centroids-p_mean)@v0])
    radial_n = np.column_stack([face_normals@u0,face_normals@v0])
    nr = np.linalg.norm(radial_n,axis=1)
    good = nr>0.1
    if np.count_nonzero(good)<4:
        return None
    tangent = np.column_stack([-radial_n[good,1],radial_n[good,0]]) / nr[good,None]
    weights = np.sqrt(np.maximum(w[good],1e-15))
    A = tangent*weights[:,None]
    rhs = np.einsum("ij,ij->i",tangent,xy_c[good])*weights
    center,_,rank,_ = np.linalg.lstsq(A,rhs,rcond=None)
    if rank<2 or not np.isfinite(center).all():
        return None
    center_3d=p_mean+center[0]*u0+center[1]*v0
    d=pts_init-center_3d
    h=d@axis0
    rho=np.linalg.norm(d-h[:,None]*axis0,axis=1)
    dh=h-h.mean()
    denom=float(np.dot(dh,dh))
    if denom<1e-12:
        return None
    slope=float(np.dot(dh,rho-rho.mean())/denom)
    if slope<0:
        axis0=-axis0
        u0,v0=_orthonormal_basis(axis0)
        h=-h
        slope=-slope
    if slope<=np.tan(np.deg2rad(min_half_angle_deg)):
        return None
    h_min=float(h.min())
    o_init=center_3d+h_min*axis0
    alpha0=float(np.arctan(slope))
    r_ref0=max(1e-3,float(rho.mean()-slope*(h.mean()-h_min)))

    x0 = np.array([0.0, 0.0, 0.0, 0.0, r_ref0, alpha0], dtype=np.float64)

    def unpack(x: np.ndarray):
        a = axis0 + x[0] * u0 + x[1] * v0
        a /= np.linalg.norm(a) + 1e-12
        o = o_init + x[2] * u0 + x[3] * v0
        r_ref = max(1e-4, float(x[4]))
        alpha = float(np.clip(x[5], np.deg2rad(0.5), np.deg2rad(85.0)))
        return o, a, r_ref, alpha

    pts_lm = _subsample_for_lm(points)

    from scipy.optimize import least_squares

    _alpha_lo = float(np.deg2rad(0.5))
    _alpha_hi = float(np.deg2rad(85.0))

    def res_fn(x: np.ndarray) -> np.ndarray:
        o, a, r_ref, alpha = unpack(x)
        d = pts_lm - o
        h = d @ a
        rho = np.linalg.norm(d - h[:, None] * a[None, :], axis=1)
        return (rho - r_ref) * np.cos(alpha) - h * np.sin(alpha)

    def jac_fn(x: np.ndarray) -> np.ndarray:
        a_raw = axis0 + x[0] * u0 + x[1] * v0
        L = float(np.linalg.norm(a_raw)) + 1e-12
        a = a_raw / L
        o = o_init + x[2] * u0 + x[3] * v0
        r_ref = max(1e-4, float(x[4]))
        alpha = float(np.clip(x[5], _alpha_lo, _alpha_hi))
        ca = float(np.cos(alpha))
        sa = float(np.sin(alpha))
        d = pts_lm - o
        h = d @ a
        perp = d - h[:, None] * a[None, :]
        rho = np.linalg.norm(perp, axis=1)
        inv_rho = np.where(rho < 1e-12, 0.0, 1.0 / np.where(rho < 1e-12, 1.0, rho))
        pu = perp @ u0
        pv = perp @ v0
        # da/dx0 = (u0 - (u0.a)*a) / L; note perp.a = 0 and d.da = perp.da = pu/L
        coeff_a = (-ca * h * inv_rho - sa) / L
        J = np.empty((len(pts_lm), 6), dtype=np.float64)
        J[:, 0] = coeff_a * pu
        J[:, 1] = coeff_a * pv
        J[:, 2] = -ca * pu * inv_rho + sa * float(np.dot(a, u0))
        J[:, 3] = -ca * pv * inv_rho + sa * float(np.dot(a, v0))
        J[:, 4] = -ca if x[4] > 1e-4 else 0.0
        J[:, 5] = (-(rho - r_ref) * sa - h * ca) if (_alpha_lo < x[5] < _alpha_hi) else 0.0
        return J

    try:
        opt = least_squares(res_fn, x0, jac=jac_fn, method="trf", max_nfev=300)
    except Exception:
        return None
    origin, axis, r_ref, alpha = unpack(opt.x)
    if np.rad2deg(alpha) < min_half_angle_deg or r_ref > bbox_diag * 20.0 or not np.all(np.isfinite(origin)):
        return None

    pts_eval = _subsample_for_lm(points, _MAX_EVAL_PTS)
    h_all = (pts_eval - origin) @ axis
    h_min = float(h_all.min())
    r_at_min = r_ref + h_min * np.tan(alpha)
    if r_at_min < 1e-4:
        h_shift = (1e-3 - r_ref) / (np.tan(alpha) + 1e-12)
        origin = origin + h_shift * axis
        r_ref = 1e-3
    else:
        origin = origin + h_min * axis
        r_ref = float(r_at_min)

    d = pts_eval - origin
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


def _torus_normal_seeds(points, centroids, normals, areas, bbox_diag):
    """Derive circle-spine seeds from source normal offsets, including partial arcs.

    On a ring torus, offsetting each surface point by its signed tube
    radius along the normal puts it on one circle. Weighted planarity of
    that offset cloud is a cheap scalar initialization, not a final fit.
    """
    from scipy.optimize import minimize_scalar
    if len(centroids)<12:return []
    if len(centroids)>1200:
        ii=np.linspace(0,len(centroids)-1,1200,dtype=int)
        centroids,normals,areas=centroids[ii],normals[ii],areas[ii]
    w=areas/max(float(areas.sum()),1e-12)
    scale=max(float(np.linalg.norm(np.ptp(points,axis=0))),.01)
    lo=max(.001,scale*.0001);hi=min(bbox_diag*2,scale*5)
    if hi<=lo:return []
    def cloud(signed_radius):
        spine=centroids-signed_radius*normals
        mean=(spine*w[:,None]).sum(axis=0)
        cov=((spine-mean)*w[:,None]).T@(spine-mean)
        vals,vecs=np.linalg.eigh(cov)
        return spine,mean,vals,vecs[:,0]
    def loss(signed_radius):
        _,_,vals,_=cloud(signed_radius)
        if vals[1]<scale*scale*1e-10:return 1.
        return max(0.,float(vals[0]))/max(float(vals[1]),1e-12)
    grid=np.geomspace(lo,hi,24)
    seeds=[]
    for sign in (-1.,1.):
        val=np.array([loss(sign*r) for r in grid])
        orders=np.argsort(val)[:3]
        for idx in orders:
            low=grid[max(0,idx-1)];high=grid[min(len(grid)-1,idx+1)]
            if high<=low:continue
            res=minimize_scalar(lambda r:loss(sign*r),bounds=(low,high),method="bounded",options={"maxiter":24})
            minor=float(res.x);spine,mean,vals,axis=cloud(sign*minor)
            u,v=_orthonormal_basis(axis)
            rel=spine-mean
            c2,major=_fit_circle_2d_kasa(np.column_stack([rel@u,rel@v]))
            center=mean+c2[0]*u+c2[1]*v
            if major<=minor*1.001 or major>bbox_diag*10 or not np.isfinite(center).all():continue
            d=points-center;h=d@axis;rho=np.linalg.norm(d-h[:,None]*axis,axis=1)
            err=float(np.sqrt(np.mean((np.hypot(rho-major,h)-minor)**2)))
            if np.isfinite(err):seeds.append((err,center,axis,major,minor))
    seeds.sort(key=lambda t:t[0])
    return [x[1:] for x in seeds[:2]]


def _fit_torus(
    points: np.ndarray,
    face_centroids: np.ndarray,
    face_normals: np.ndarray,
    face_areas: np.ndarray,
    bbox_diag: float,
) -> PrimitiveFit | None:
    if len(points)<12:return None
    pts_init=_subsample_for_lm(points,_MAX_INIT_PTS)
    c0=pts_init.mean(axis=0)
    centered=pts_init-c0
    _,eigvecs=np.linalg.eigh(centered.T@centered/max(len(pts_init),1))
    axis0=eigvecs[:,0]
    h0=centered@axis0
    rho0=np.linalg.norm(centered-h0[:,None]*axis0,axis=1)
    R0=float(np.median(rho0));r0=min(max(.005,float(np.std(h0)*1.4)),R0*.8)
    best=None
    args=(points,face_centroids,face_normals,face_areas,bbox_diag)
    if R0>1e-3 and R0<=bbox_diag*10:
        best=_fit_torus_with_seed(*args,c0,axis0,R0,r0)
    if best is not None and best.max_error<=.002 and best.params.get("normal_rms_deg",99.)<=3.:
        return best
    for seed in _torus_normal_seeds(pts_init,face_centroids,face_normals,face_areas,bbox_diag):
        cand=_fit_torus_with_seed(*args,*seed)
        if cand is None:continue
        score=lambda f:f.rms_error+.002*f.params.get("normal_rms_deg",99.)
        if best is None or score(cand)<score(best):best=cand
        if best.max_error<=.002 and best.params.get("normal_rms_deg",99.)<=3.:break
    return best


def _fit_torus_with_seed(points,face_centroids,face_normals,face_areas,bbox_diag,c0,axis0,R0,r0):
    axis0=np.asarray(axis0,dtype=float).copy()
    axis0/=max(np.linalg.norm(axis0),1e-12)
    u0,v0=_orthonormal_basis(axis0)
    x0 = np.array([0.0, 0.0, 0.0, 0.0, 0.0, R0, min(r0, R0 * 0.8)], dtype=np.float64)

    def unpack(x: np.ndarray):
        a = axis0 + x[0] * u0 + x[1] * v0
        a /= np.linalg.norm(a) + 1e-12
        c = c0 + x[2] * u0 + x[3] * v0 + x[4] * axis0
        R = max(1e-3, abs(float(x[5])))
        r = max(1e-3, abs(float(x[6])))
        return c, a, R, r

    pts_lm = _subsample_for_lm(points)

    from scipy.optimize import least_squares

    def res_fn(x: np.ndarray) -> np.ndarray:
        c, a, R, r = unpack(x)
        d = pts_lm - c
        h = d @ a
        rho = np.linalg.norm(d - h[:, None] * a[None, :], axis=1)
        return np.sqrt((rho - R) ** 2 + h ** 2) - r

    def jac_fn(x: np.ndarray) -> np.ndarray:
        a_raw = axis0 + x[0] * u0 + x[1] * v0
        L = float(np.linalg.norm(a_raw)) + 1e-12
        a = a_raw / L
        c = c0 + x[2] * u0 + x[3] * v0 + x[4] * axis0
        R = max(1e-3, abs(float(x[5])))
        d = pts_lm - c
        h = d @ a
        perp = d - h[:, None] * a[None, :]
        rho = np.linalg.norm(perp, axis=1)
        inv_rho = np.where(rho < 1e-12, 0.0, 1.0 / np.where(rho < 1e-12, 1.0, rho))
        q = np.hypot(rho - R, h)
        inv_q = np.where(q < 1e-12, 0.0, 1.0 / np.where(q < 1e-12, 1.0, q))
        df_drho = (rho - R) * inv_q
        df_dh = h * inv_q
        pu = perp @ u0
        pv = perp @ v0
        pa = perp @ axis0
        coeff_a = (-df_drho * h * inv_rho + df_dh) / L
        J = np.empty((len(pts_lm), 7), dtype=np.float64)
        J[:, 0] = coeff_a * pu
        J[:, 1] = coeff_a * pv
        J[:, 2] = -df_drho * pu * inv_rho - df_dh * float(np.dot(a, u0))
        J[:, 3] = -df_drho * pv * inv_rho - df_dh * float(np.dot(a, v0))
        J[:, 4] = -df_drho * pa * inv_rho - df_dh * float(np.dot(a, axis0))
        J[:, 5] = -df_drho * (1.0 if x[5] >= 0.0 else -1.0) if abs(x[5]) > 1e-3 else 0.0
        J[:, 6] = (-1.0 if x[6] >= 0.0 else 1.0) if abs(x[6]) > 1e-3 else 0.0
        return J

    try:
        opt = least_squares(res_fn, x0, jac=jac_fn, method="trf", max_nfev=75, ftol=1e-5, xtol=1e-5)
    except Exception:
        return None
    center, axis, R, r = unpack(opt.x)
    if r < 0.005 or R <= r * 1.001 or R > bbox_diag * 10.0 or not np.all(np.isfinite(center)):
        return None

    pts_eval = _subsample_for_lm(points, _MAX_EVAL_PTS)
    d = pts_eval - center
    h = d @ axis
    rho = np.linalg.norm(d - h[:, None] * axis[None, :], axis=1)
    residuals = np.abs(np.hypot(rho - R, h) - r)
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
    """Fit Plane, Sphere, Cylinder, Cone, and Torus candidates and select the best normal-consistent model."""
    cfg = cfg or PipelineConfig()
    f_idx = region.face_indices
    if len(f_idx) == 0:
        pf = _fit_plane(
            np.empty((0, 3), dtype=np.float64),
            np.empty((0, 3), dtype=np.float64),
            np.empty((0, 3), dtype=np.float64),
            np.empty(0, dtype=np.float64),
        )
        pf.region_id = region.region_id
        return pf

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

    # Early returns require near-exact source evidence, not merely a
    # result small enough to hide a fillet/cone on a tiny component.
    early_tol=max(1e-5,min(.005,cfg.rms_threshold_mm*.1))
    if (plane_fit.rms_error <= cfg.plane_preference_rms_mm and plane_fit.max_error <= early_tol
        and plane_fit.params["normal_rms_deg"] <= 5.0) or len(f_idx) <= 3:
        return plane_fit

    # Spiked planar face guard: if >=90% of vertices are tight planar inliers (robust_rms <= plane_preference_rms_mm)
    # and median face normal aligns with the fitted plane within 6 deg, keep as PLANE instead of misfitting a giant cylinder.
    plane_robust_rms = float(plane_fit.params.get("robust_rms", plane_fit.rms_error))
    plane_rob_frac = float(plane_fit.params.get("robust_inlier_frac", plane_fit.inlier_ratio))
    if (
        len(f_idx) >= 12
        and (plane_fit.inlier_ratio >= 0.90 or (plane_rob_frac >= 0.88 and plane_robust_rms < 0.5 * plane_fit.rms_error))
        and plane_robust_rms <= max(cfg.plane_preference_rms_mm, 0.08)
    ):
        dots_p = np.clip(np.abs(normals @ plane_fit.params["normal"]), 0.0, 1.0)
        med_ang_p = float(np.rad2deg(np.arccos(np.median(dots_p))))
        if med_ang_p <= 6.0:
            plane_fit.rms_error = plane_robust_rms
            return plane_fit

    candidates: list[PrimitiveFit] = [plane_fit]
    fast_rms = max(cfg.rms_threshold_mm, 0.05)

    cyl = _fit_cylinder(points, centroids, normals, areas, mesh.bbox_diag)
    if cyl is not None:
        cyl.region_id = region.region_id
        if cyl.rms_error <= fast_rms and cyl.max_error <= early_tol and cyl.params.get("normal_rms_deg", 99.0) <= 3.5:
            return cyl
        # Spiked cylinder guard: if >=88% of vertices lie tightly on the cylinder and only
        # a few extreme spike vertices inflate least-squares RMS, use the inlier RMS.
        if len(points) >= 24 and cyl.rms_error > fast_rms and cyl.max_error > 4.0 * fast_rms:
            rel_c = points - cyl.params["origin"]
            ax_c = cyl.params["axis"]
            proj_c = (rel_c @ ax_c)[:, None] * ax_c[None, :]
            d_c = np.abs(np.linalg.norm(rel_c - proj_c, axis=1) - float(cyl.params["radius"]))
            med_c = float(np.median(d_c))
            in_thr_c = max(0.15, 3.5 * max(med_c, 0.02))
            in_mask_c = d_c <= in_thr_c
            if float(np.mean(in_mask_c)) >= 0.88:
                in_rms_c = float(np.sqrt(np.mean(d_c[in_mask_c] ** 2)))
                if in_rms_c <= max(cfg.rms_threshold_mm * 1.4, 0.08) and in_rms_c < 0.5 * cyl.rms_error:
                    cyl.rms_error = in_rms_c
        candidates.append(cyl)

    sph = _fit_sphere(points, centroids, normals, areas, mesh.bbox_diag)
    if sph is not None:
        sph.region_id = region.region_id
        if sph.rms_error <= fast_rms and sph.max_error <= early_tol and sph.params.get("normal_rms_deg", 99.0) <= 3.5:
            return sph
        candidates.append(sph)

    cone = _fit_cone(points, centroids, normals, areas, mesh.bbox_diag, cfg.cone_min_half_angle_deg)
    if cone is not None:
        cone.region_id = region.region_id
        if cone.rms_error <= fast_rms and cone.max_error <= early_tol and cone.params.get("normal_rms_deg", 99.0) <= 3.5:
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
    pts_eval = _subsample_for_lm(points, _MAX_EVAL_PTS)
    if best.ptype == PrimitiveType.PLANE:
        d_in = np.abs((pts_eval - best.params["origin"]) @ best.params["normal"])
    elif best.ptype == PrimitiveType.SPHERE:
        d_in = np.abs(np.linalg.norm(pts_eval - best.params["center"], axis=1) - float(best.params["radius"]))
    elif best.ptype == PrimitiveType.CYLINDER:
        rel = pts_eval - best.params["origin"]
        ax = best.params["axis"]
        proj = (rel @ ax)[:, None] * ax[None, :]
        d_in = np.abs(np.linalg.norm(rel - proj, axis=1) - float(best.params["radius"]))
    elif best.ptype == PrimitiveType.CONE:
        rel = pts_eval - best.params["origin"]
        ax = best.params["axis"]
        h = rel @ ax
        r_perp = np.linalg.norm(rel - h[:, None] * ax[None, :], axis=1)
        r_ref = float(best.params["ref_radius"])
        ha = float(best.params["half_angle"])
        d_in = np.abs((r_perp - (r_ref + h * np.tan(ha))) * np.cos(ha))
    elif best.ptype == PrimitiveType.TORUS:
        rel = pts_eval - best.params["center"]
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

    # Build face -> region_id lookup and region adjacency
    face_to_reg = np.full(len(mesh.faces), -1, dtype=np.int32)
    reg_map: dict[int, FaceRegion] = {}
    for r in regions:
        face_to_reg[r.face_indices] = r.region_id
        reg_map[r.region_id] = r

    # Reuse precomputed mesh.face_adjacency directly (O(K) instead of O(3M log 3M) edge sort)
    if len(mesh.face_adjacency) > 0:
        r1 = face_to_reg[mesh.face_adjacency[:, 0]]
        r2 = face_to_reg[mesh.face_adjacency[:, 1]]
        diff = (r1 != r2) & (r1 >= 0) & (r2 >= 0)
    else:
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

    # Deduplicate cross-region pairs before Union-Find
    if np.any(diff):
        a_arr = r1[diff]
        b_arr = r2[diff]
        lo = np.minimum(a_arr, b_arr).astype(np.int64)
        hi = np.maximum(a_arr, b_arr).astype(np.int64)
        max_rid = max(int(hi.max()) + 1, 1)
        pair_keys = np.unique(lo * max_rid + hi)
        pair_a = (pair_keys // max_rid).tolist()
        pair_b = (pair_keys % max_rid).tolist()
    else:
        pair_a, pair_b = [], []

    # Union-Find over adjacent coplanar PLANE regions
    parent: dict[int, int] = {r.region_id: r.region_id for r in regions}

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    cos_thr = float(np.cos(np.deg2rad(angle_tol_deg)))
    for a, b in zip(pair_a, pair_b):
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

    # Rebuild accurate neighbor_ids on merged FaceRegion objects (vectorized cross-region filter)
    if len(mesh.face_adjacency) > 0:
        l0 = new_face_labels[mesh.face_adjacency[:, 0]]
        l1 = new_face_labels[mesh.face_adjacency[:, 1]]
        d_mask = (l0 != l1) & (l0 >= 0) & (l1 >= 0)
        if np.any(d_mask):
            for a, b in zip(l0[d_mask].tolist(), l1[d_mask].tolist()):
                new_regions[a].neighbor_ids.add(b)
                new_regions[b].neighbor_ids.add(a)

    return new_regions, new_fits
