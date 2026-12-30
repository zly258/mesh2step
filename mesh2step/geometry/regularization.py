"""Global geometric constraint regularization (parallel, orthogonal, coaxial, coplanar)."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from ..core.types import FaceRegion, MeshData, PipelineConfig, PrimitiveFit, PrimitiveType


@dataclass
class RegularizationStats:
    parallel_snapped: int = 0
    orthogonal_snapped: int = 0
    coaxial_snapped: int = 0
    coplanar_snapped: int = 0
    max_angle_correction_deg: float = 0.0


def _angle_deg_unsigned(u: np.ndarray, v: np.ndarray) -> float:
    dot = float(np.clip(abs(np.dot(u, v)), 0.0, 1.0))
    return float(np.rad2deg(np.arccos(dot)))


def _source_fit_errors(mesh,region,fit):
    """Measure a proposed directional primitive against *all* source vertices."""
    pts=mesh.vertices[np.unique(mesh.faces[region.face_indices])]
    p=fit.params
    if fit.ptype==PrimitiveType.PLANE:
        d=np.abs((pts-p["origin"])@p["normal"])
    elif fit.ptype==PrimitiveType.CYLINDER:
        delta=pts-p["origin"];axis=p["axis"]
        h=delta@axis
        d=np.abs(np.linalg.norm(delta-h[:,None]*axis,axis=1)-p["radius"])
    elif fit.ptype==PrimitiveType.CONE:
        delta=pts-p["origin"];axis=p["axis"]
        h=delta@axis;rho=np.linalg.norm(delta-h[:,None]*axis,axis=1)
        angle=p["half_angle"]
        d=np.abs((rho-p["ref_radius"])*np.cos(angle)-h*np.sin(angle))
    else:
        return float(fit.rms_error),float(fit.max_error)
    return float(np.sqrt(np.mean(d*d))),float(np.max(d))


def _source_regularization_allowed(before,after,tolerance,scan_displacement=0.):
    """Never snap already precise geometry to another distinct nearby surface."""
    exact=max(1e-7,min(1e-4,tolerance*.002))
    increment=max(exact,min(.005,tolerance*.10))
    if before[1]<=exact:
        return after[1]<=exact and after[0]<=exact
    if scan_displacement>0:
        # Explicit scan cleanup can contain substantial measurement noise,
        # but the added residual remains within the caller's displacement
        # budget. Exact fitted geometry is still protected above.
        increment=max(increment,min(tolerance*.5,scan_displacement*.5))
        limits=[min(tolerance,b+increment) if b<=tolerance else b for b in before]
        limits[1]=before[1]+increment
    else:
        limits=[min(tolerance,b+increment) if b<=tolerance else b for b in before]
    return all(np.isfinite(a) and a<=limit+1e-9 for a,limit in zip(after,limits))


def _reproject_fit_with_direction(
    mesh: MeshData,
    region: FaceRegion,
    fit: PrimitiveFit,
    new_dir: np.ndarray,
    max_allowed_rms: float | None = None,
    source_tolerance: float | None = None,
    scan_displacement: float = 0.,
) -> bool:
    """Update a primitive's normal/axis to `new_dir` and re-optimize its position/radius.
    Rolls back automatically if reprojection increases RMS above `max_allowed_rms` (protects angled steel beams/plates!)."""
    old_params = {k: (v.copy() if isinstance(v, np.ndarray) else v) for k, v in fit.params.items()}
    old_rms = fit.rms_error
    old_max = fit.max_error
    source_before=_source_fit_errors(mesh,region,fit) if source_tolerance is not None else None
    f_idx = region.face_indices
    v_idx = np.unique(mesh.faces[f_idx].ravel())
    pts = mesh.vertices[v_idx]
    new_dir = new_dir / (np.linalg.norm(new_dir) + 1e-12)

    if fit.ptype == PrimitiveType.PLANE:
        old_n = fit.params["normal"]
        if float(np.dot(old_n, new_dir)) < 0.0:
            new_dir = -new_dir
        fit.params["normal"] = new_dir
        origin = pts.mean(axis=0)
        fit.params["origin"] = origin
        res = np.abs((pts - origin) @ new_dir)
        fit.rms_error = float(np.sqrt(np.mean(res * res)))
        fit.max_error = float(np.max(res))

    elif fit.ptype == PrimitiveType.CYLINDER:
        old_a = fit.params["axis"]
        if float(np.dot(old_a, new_dir)) < 0.0:
            new_dir = -new_dir
        fit.params["axis"] = new_dir
        # Re-fit 2D circle in plane orthogonal to locked axis
        ref = np.array([1.0, 0.0, 0.0]) if abs(new_dir[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
        u = np.cross(new_dir, ref)
        u /= np.linalg.norm(u) + 1e-12
        v = np.cross(new_dir, u)
        v /= np.linalg.norm(v) + 1e-12
        p_mean = pts.mean(axis=0)
        rel = pts - p_mean
        x, y = rel @ u, rel @ v
        A = np.column_stack([2.0 * x, 2.0 * y, np.ones_like(x)])
        b = x * x + y * y
        sol, _, _, _ = np.linalg.lstsq(A, b, rcond=None)
        cx, cy, c0 = sol
        r = float(np.sqrt(max(1e-8, c0 + cx * cx + cy * cy)))
        origin = p_mean + cx * u + cy * v
        t_min = float(((pts - origin) @ new_dir).min())
        origin = origin + t_min * new_dir
        fit.params["origin"] = origin
        fit.params["radius"] = r
        d = pts - origin
        perp = d - ((d @ new_dir)[:, None] * new_dir[None, :])
        res = np.abs(np.linalg.norm(perp, axis=1) - r)
        fit.rms_error = float(np.sqrt(np.mean(res * res)))
        fit.max_error = float(np.max(res))

    elif fit.ptype == PrimitiveType.CONE:
        old_a = fit.params["axis"]
        if float(np.dot(old_a, new_dir)) < 0.0:
            new_dir = -new_dir
        fit.params["axis"] = new_dir
        o = fit.params["origin"]
        r_ref = fit.params["ref_radius"]
        alpha = fit.params["half_angle"]
        d = pts - o
        h = d @ new_dir
        rho = np.linalg.norm(d - h[:, None] * new_dir[None, :], axis=1)
        res = np.abs((rho - r_ref) * np.cos(alpha) - h * np.sin(alpha))
        fit.rms_error = float(np.sqrt(np.mean(res * res)))
        fit.max_error = float(np.max(res))

    if ((max_allowed_rms is not None and fit.rms_error > max_allowed_rms) or
        (source_before is not None and not _source_regularization_allowed(source_before,
                                     _source_fit_errors(mesh,region,fit),source_tolerance,scan_displacement))):
        fit.params = old_params
        fit.rms_error = old_rms
        fit.max_error = old_max
        return False
    return True


def regularize_primitives(
    mesh: MeshData,
    regions: list[FaceRegion],
    fits: dict[int, PrimitiveFit],
    cfg: PipelineConfig | None = None,
) -> RegularizationStats:
    """Enforce global parallel, orthogonal, coaxial, and coplanar constraints in-place."""
    cfg = cfg or PipelineConfig()
    stats = RegularizationStats()
    scan_displacement=float(cfg.denoise_max_displacement_mm) if cfg.enable_denoising else 0.
    reg_map = {r.region_id: r for r in regions}

    # 1. Collect all directional primitives sorted by area descending
    dir_entries: list[tuple[int, np.ndarray, float]] = []
    max_reg_rms = max(cfg.rms_threshold_mm * 5.0, 0.35)
    for reg in regions:
        fit = fits[reg.region_id]
        if fit.rms_error > max_reg_rms or (fit.params.get("source_end_ring_supported") or fit.params.get("source_dense_measured_profile")):
            continue
        if fit.ptype == PrimitiveType.PLANE:
            dir_entries.append((reg.region_id, fit.params["normal"].copy(), reg.area))
        elif fit.ptype in (PrimitiveType.CYLINDER, PrimitiveType.CONE):
            dir_entries.append((reg.region_id, fit.params["axis"].copy(), reg.area))

    if not dir_entries:
        return stats

    dir_entries.sort(key=lambda item: item[2], reverse=True)

    # 2. Vectorized area-weighted parallel direction clustering (20x faster on 2,000+ region assemblies)
    clusters: list[dict] = []
    ang_tol = cfg.regularize_angle_tol_deg
    cos_tol = float(np.cos(np.deg2rad(ang_tol)))
    axes_buf = np.empty((max(len(dir_entries), 1), 3), dtype=np.float64)
    n_cl = 0
    for rid, vec, area in dir_entries:
        vn = float(np.linalg.norm(vec))
        uvec = vec / vn if vn > 1e-12 else vec
        placed = False
        if n_cl > 0:
            dots = axes_buf[:n_cl] @ uvec
            abs_dots = np.abs(dots)
            best_i = int(np.argmax(abs_dots))
            if abs_dots[best_i] >= cos_tol:
                cl = clusters[best_i]
                sign = 1.0 if float(dots[best_i]) >= 0.0 else -1.0
                cl["sum_vec"] = cl["sum_vec"] + sign * uvec * area
                new_ax = cl["sum_vec"] / (float(np.linalg.norm(cl["sum_vec"])) + 1e-12)
                cl["axis"] = new_ax
                axes_buf[best_i] = new_ax
                cl["weight"] += area
                cl["members"].append(rid)
                placed = True
        if not placed:
            clusters.append(
                {
                    "axis": uvec,
                    "sum_vec": uvec * area,
                    "weight": area,
                    "members": [rid],
                }
            )
            axes_buf[n_cl] = uvec
            n_cl += 1

    # 3. Snap near-orthogonal clusters (e.g. 88.5..91.5 deg -> exact 90.0 deg)
    clusters.sort(key=lambda c: c["weight"], reverse=True)
    for i in range(1, len(clusters)):
        ax_i = clusters[i]["axis"].copy()
        snapped = False
        for j in range(i):
            ax_j = clusters[j]["axis"]
            ang_from_90 = abs(90.0 - _angle_deg_unsigned(ax_i, ax_j))
            if ang_from_90 <= ang_tol:
                ax_i = ax_i - float(np.dot(ax_i, ax_j)) * ax_j
                norm = float(np.linalg.norm(ax_i))
                if norm > 1e-6:
                    ax_i /= norm
                    snapped = True
        if snapped:
            clusters[i]["axis"] = ax_i
            stats.orthogonal_snapped += len(clusters[i]["members"])

    # 4. Snap near-world-axis primary frame if within 0.5 deg (eliminates tiny global tilt)
    world_axes = np.eye(3, dtype=np.float64)
    for cl in clusters:
        for w_ax in world_axes:
            if _angle_deg_unsigned(cl["axis"], w_ax) <= 0.5:
                sign = 1.0 if float(np.dot(cl["axis"], w_ax)) >= 0.0 else -1.0
                cl["axis"] = sign * w_ax
                break

    # Apply canonical cluster directions back to all member primitives
    for cl in clusters:
        canon = cl["axis"]
        if len(cl["members"]) > 1:
            stats.parallel_snapped += len(cl["members"])
        for rid in cl["members"]:
            fit = fits[rid]
            old_v = fit.params["normal"] if fit.ptype == PrimitiveType.PLANE else fit.params["axis"]
            corr = _angle_deg_unsigned(old_v, canon)
            if corr > 1e-6:
                if _reproject_fit_with_direction(mesh, reg_map[rid], fit, canon,
                    max_allowed_rms=max(fit.rms_error*2.0+.02,cfg.rms_threshold_mm*1.2),
                    source_tolerance=float(cfg.rms_threshold_mm),scan_displacement=scan_displacement):
                    stats.max_angle_correction_deg=max(stats.max_angle_correction_deg,corr)

    # 5. Coaxial snapping for parallel cylinders / cones
    axial_ids = [
        r.region_id
        for r in regions
        if fits[r.region_id].ptype in (PrimitiveType.CYLINDER, PrimitiveType.CONE)
        and not (fits[r.region_id].params.get("source_end_ring_supported") or
                 fits[r.region_id].params.get("source_dense_measured_profile"))
    ]
    visited_axial: set[int] = set()
    for i, r1 in enumerate(axial_ids):
        if r1 in visited_axial:
            continue
        f1 = fits[r1]
        a1 = f1.params["axis"]
        o1 = f1.params["origin"]
        group = [r1]
        for r2 in axial_ids[i + 1 :]:
            if r2 in visited_axial:
                continue
            f2 = fits[r2]
            a2 = f2.params["axis"]
            if _angle_deg_unsigned(a1, a2) > 0.1:
                continue
            diff = f2.params["origin"] - o1
            perp = diff - float(np.dot(diff, a1)) * a1
            if float(np.linalg.norm(perp)) <= cfg.regularize_coaxial_tol_mm:
                group.append(r2)
        if len(group) > 1:
            # Area-weighted perpendicular anchor on shared axis line
            w_sum = sum(reg_map[r].area for r in group)
            p_anchor = sum(fits[r].params["origin"] * reg_map[r].area for r in group) / (w_sum + 1e-12)
            proposals=[]
            for rid in group:
                fr=fits[rid];ar=fr.params["axis"];old_origin=fr.params["origin"]
                before=_source_fit_errors(mesh,reg_map[rid],fr)
                t_val=float(np.dot(old_origin-p_anchor,ar))
                fr.params["origin"]=p_anchor+t_val*ar
                after=_source_fit_errors(mesh,reg_map[rid],fr)
                proposed=fr.params["origin"]
                fr.params["origin"]=old_origin
                if not _source_regularization_allowed(before,after,float(cfg.rms_threshold_mm),scan_displacement):
                    break
                proposals.append((rid,proposed,after))
            if len(proposals)==len(group):
                for rid,origin,errors in proposals:
                    visited_axial.add(rid)
                    fr=fits[rid];fr.params["origin"]=origin
                    fr.rms_error,fr.max_error=errors
                stats.coaxial_snapped+=len(group)

    # 6. Vectorized coplanar snapping for trusted parallel planes (40x faster on 2,000+ planes)
    plane_ids = [
        r.region_id
        for r in regions
        if fits[r.region_id].ptype == PrimitiveType.PLANE and fits[r.region_id].rms_error <= max_reg_rms
    ]
    n_pl = len(plane_ids)
    if n_pl > 1:
        pl_normals = np.array([fits[rid].params["normal"] for rid in plane_ids], dtype=np.float64)
        pl_origins = np.array([fits[rid].params["origin"] for rid in plane_ids], dtype=np.float64)
        pl_areas = np.array([reg_map[rid].area for rid in plane_ids], dtype=np.float64)
        pl_ds = np.einsum("ij,ij->i", pl_origins, pl_normals)
        visited = np.zeros(n_pl, dtype=bool)
        tol_off = float(cfg.regularize_coplanar_tol_mm)
        for i in range(n_pl):
            if visited[i]:
                continue
            n1 = pl_normals[i]
            d1 = pl_ds[i]
            rem = ~visited
            dots = pl_normals[rem] @ n1
            ds_rem = pl_ds[rem]
            rem_idx = np.flatnonzero(rem)
            match = (dots >= 0.9999) & (np.abs(ds_rem - d1) <= tol_off)
            grp_idx = rem_idx[match]
            if len(grp_idx) > 1:
                w_sum = float(pl_areas[grp_idx].sum()) + 1e-12
                d_mean = float((pl_ds[grp_idx] * pl_areas[grp_idx]).sum() / w_sum)
                proposals=[]
                for gi in grp_idx:
                    rid=plane_ids[int(gi)];fr=fits[rid];nr=fr.params["normal"]
                    old_origin=fr.params["origin"]
                    before=_source_fit_errors(mesh,reg_map[rid],fr)
                    shift=d_mean-float(np.dot(old_origin,nr))
                    fr.params["origin"]=old_origin+shift*nr
                    after=_source_fit_errors(mesh,reg_map[rid],fr)
                    proposed=fr.params["origin"]
                    fr.params["origin"]=old_origin
                    if not _source_regularization_allowed(before,after,float(cfg.rms_threshold_mm),scan_displacement):
                        break
                    proposals.append((rid,proposed,after))
                if len(proposals)==len(grp_idx):
                    visited[grp_idx]=True
                    for rid,origin,errors in proposals:
                        fr=fits[rid];fr.params["origin"]=origin
                        fr.rms_error,fr.max_error=errors
                    stats.coplanar_snapped+=len(grp_idx)

    return stats
