"""Analytic B-Rep face builders (Plane, Cylinder, Cone, Sphere, Torus, Wavy Rev) & boundary vertex refinement."""

from __future__ import annotations

from collections import defaultdict

import numpy as np

from ..core.occ_compat import (
    bbox_bounds,
    BRepBuilderAPI_MakeEdge,
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakeVertex,
    BRepBuilderAPI_MakeWire,
    BRepCheck_Analyzer,
    BRepExtrema_DistShapeShape,
    GC_MakeArcOfCircle,
    Geom2d_Line,
    Geom2d_TrimmedCurve,
    Geom_Circle,
    Geom_ConicalSurface,
    Geom_CylindricalSurface,
    Geom_Plane,
    Geom_SphericalSurface,
    Geom_ToroidalSurface,
    ShapeFix_Face,
    ShapeFix_Wire,
    TopAbs_EDGE as _TOPABS_EDGE,
    TopExp_Explorer,
    TopoDS_Shape,
    build_curves_3d,
    gp_Ax2,
    gp_Ax3,
    gp_Circ,
    gp_Dir,
    gp_Dir2d,
    gp_Pln,
    gp_Pnt,
    gp_Pnt2d,
)
from ..core.types import FaceRegion, MeshData, PipelineConfig, PrimitiveFit, PrimitiveType


def _to_pnt(p: np.ndarray) -> gp_Pnt:
    return gp_Pnt(float(p[0]), float(p[1]), float(p[2]))


def _to_dir(d: np.ndarray) -> gp_Dir:
    d = d / (np.linalg.norm(d) + 1e-12)
    return gp_Dir(float(d[0]), float(d[1]), float(d[2]))


def _orthonormal_axes(z_axis: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    z = z_axis / (np.linalg.norm(z_axis) + 1e-12)
    ref = np.array([1.0, 0.0, 0.0]) if abs(z[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
    x = np.cross(ref, z)
    x /= np.linalg.norm(x) + 1e-12
    y = np.cross(z, x)
    y /= np.linalg.norm(y) + 1e-12
    return x, y, z


def _project_point_onto_fit(p: np.ndarray, fit: PrimitiveFit) -> np.ndarray:
    """Orthogonally project 3D point p onto the analytic surface of fit."""
    if fit.ptype == PrimitiveType.PLANE:
        o = fit.params["origin"]
        n = fit.params["normal"]
        return p - float(np.dot(p - o, n)) * n
    if fit.ptype == PrimitiveType.SPHERE:
        c = fit.params["center"]
        r = fit.params["radius"]
        v = p - c
        nv = float(np.linalg.norm(v))
        return c + (r / (nv + 1e-12)) * v
    if fit.ptype == PrimitiveType.CYLINDER:
        o = fit.params["origin"]
        a = fit.params["axis"]
        r = fit.params["radius"]
        d = p - o
        h = float(np.dot(d, a))
        radial = d - h * a
        nr = float(np.linalg.norm(radial))
        return o + h * a + (r / (nr + 1e-12)) * radial
    if fit.ptype == PrimitiveType.CONE:
        o = fit.params["origin"]
        a = fit.params["axis"]
        r_ref = fit.params["ref_radius"]
        alpha = fit.params["half_angle"]
        d = p - o
        h = float(np.dot(d, a))
        radial = d - h * a
        nr = float(np.linalg.norm(radial))
        r_dir = radial / (nr + 1e-12)
        # Signed distance to cone surface along outward normal (r_dir*cos(a) - a*sin(a))
        signed_dist = (nr - r_ref) * np.cos(alpha) - h * np.sin(alpha)
        n_surf = r_dir * np.cos(alpha) - a * np.sin(alpha)
        return p - signed_dist * n_surf
    if fit.ptype == PrimitiveType.TORUS:
        c = fit.params["center"]
        a = fit.params["axis"]
        R = float(fit.params["major_radius"])
        r = float(fit.params["minor_radius"])
        d = p - c
        h = float(np.dot(d, a))
        rad = d - h * a
        nr = float(np.linalg.norm(rad))
        spine = c + R * (rad / (nr + 1e-12))
        tv = p - spine
        return spine + r * (tv / (float(np.linalg.norm(tv)) + 1e-12))
    return p


def _project_points_onto_fit_vec(pts: np.ndarray, fit: PrimitiveFit) -> np.ndarray:
    """Vectorized orthogonal projection of (K, 3) points onto an analytic PrimitiveFit."""
    fp = fit.params
    if fit.ptype == PrimitiveType.PLANE:
        n = fp["normal"]
        d = (pts - fp["origin"]) @ n
        return pts - d[:, None] * n[None, :]
    if fit.ptype == PrimitiveType.SPHERE:
        c = fp["center"]
        r = float(fp["radius"])
        v = pts - c
        d = np.linalg.norm(v, axis=1, keepdims=True)
        return np.where(d > 1e-12, c + v * (r / np.maximum(d, 1e-12)), pts)
    if fit.ptype == PrimitiveType.CYLINDER:
        o = fp["origin"]
        a = fp["axis"]
        r = float(fp["radius"])
        rel = pts - o
        h = rel @ a
        rad = rel - h[:, None] * a[None, :]
        d = np.linalg.norm(rad, axis=1, keepdims=True)
        return np.where(d > 1e-12, o + h[:, None] * a[None, :] + rad * (r / np.maximum(d, 1e-12)), pts)
    if fit.ptype == PrimitiveType.CONE:
        o = fp["origin"]
        a = fp["axis"]
        r_ref = float(fp["ref_radius"])
        ha = float(fp["half_angle"])
        rel = pts - o
        h = rel @ a
        rad = rel - h[:, None] * a[None, :]
        d = np.linalg.norm(rad, axis=1)
        safe_d = np.maximum(d, 1e-12)
        u_rad = rad / safe_d[:, None]
        r_exp = r_ref + h * np.tan(ha)
        signed_err = (d - r_exp) * np.cos(ha)
        surf_n = np.cos(ha) * u_rad - np.sin(ha) * a[None, :]
        proj = pts - signed_err[:, None] * surf_n
        return np.where(d[:, None] > 1e-12, proj, pts)
    if fit.ptype == PrimitiveType.TORUS:
        c = fp["center"]
        a = fp["axis"]
        R = float(fp["major_radius"])
        r = float(fp["minor_radius"])
        rel = pts - c
        h = rel @ a
        rad = rel - h[:, None] * a[None, :]
        d_rad = np.linalg.norm(rad, axis=1)
        safe_dr = np.maximum(d_rad, 1e-12)
        ring_c = c + rad * (R / safe_dr)[:, None]
        v = pts - ring_c
        dv = np.linalg.norm(v, axis=1, keepdims=True)
        valid = (d_rad > 1e-12)[:, None] & (dv > 1e-12)
        return np.where(valid, ring_c + v * (r / np.maximum(dv, 1e-12)), pts)
    return pts


def _refine_boundary_vertices(
    mesh: MeshData,
    regions: list[FaceRegion],
    fits: dict[int, PrimitiveFit],
    cfg: PipelineConfig,
) -> np.ndarray:
    """Snap shared boundary vertices onto the exact intersection of adjacent analytic surfaces."""
    refined = mesh.vertices.copy()
    trustworthy_ids = {
        rid
        for rid, fit in fits.items()
        if fit.ptype != PrimitiveType.FREEFORM and _is_analytic_fit_trustworthy(fit, cfg)
    }
    if len(trustworthy_ids) < 2:
        return refined

    vert_regions: dict[int, set[int]] = defaultdict(set)
    for reg in regions:
        rid = reg.region_id
        if rid not in trustworthy_ids:
            continue
        for loop in reg.boundary_loops:
            for vid in loop:
                vert_regions[int(vid)].add(rid)

    # Group boundary vertices by their exact sorted tuple of adjacent trustworthy regions
    groups: dict[tuple[int, ...], list[int]] = defaultdict(list)
    for vid, rids in vert_regions.items():
        if len(rids) >= 2:
            groups[tuple(sorted(rids))].append(vid)

    snap_max_sq = float(cfg.vertex_snap_max_mm) ** 2
    for key, vids in groups.items():
        fit_list = [fits[rid] for rid in key]
        v_arr = np.asarray(vids, dtype=np.int64)
        p0 = mesh.vertices[v_arr]
        p = p0.copy()
        for _ in range(5):
            p_prev = p
            for f in fit_list:
                p = _project_points_onto_fit_vec(p, f)
            dp = p - p_prev
            if float(np.max(np.einsum("ij,ij->i", dp, dp))) < 1e-8:
                break
        dp0 = p - p0
        ok = np.einsum("ij,ij->i", dp0, dp0) <= snap_max_sq
        if np.any(ok):
            refined[v_arr[ok]] = p[ok]
    return refined


def _fit_2d_circle_check(pts_2d: np.ndarray, tol: float = 0.05) -> tuple[bool, np.ndarray, float]:
    """Check if 2D points lie on a full circle (~360 deg) within tolerance."""
    if len(pts_2d) < 6:
        return False, np.zeros(2), 0.0
    x, y = pts_2d[:, 0], pts_2d[:, 1]
    A = np.column_stack([2.0 * x, 2.0 * y, np.ones_like(x)])
    b = x * x + y * y
    try:
        sol, _, _, _ = np.linalg.lstsq(A, b, rcond=None)
    except np.linalg.LinAlgError:
        return False, np.zeros(2), 0.0
    cx, cy, c0 = sol
    r_sq = c0 + cx * cx + cy * cy
    if r_sq <= 1e-6:
        return False, np.zeros(2), 0.0
    r = float(np.sqrt(r_sq))
    radii = np.sqrt((x - cx) ** 2 + (y - cy) ** 2)
    res = np.abs(radii - r)
    rms = float(np.sqrt(np.mean(res * res)))
    if rms > tol:
        # Outlier-resistant circle refit for noisy/spiked circular rims (e.g. scanned cylinders)
        if len(pts_2d) >= 12:
            med_r = float(np.median(res))
            in_thr = max(tol * 3.0, 3.5 * max(med_r, 0.02))
            in_mask = res <= in_thr
            if float(np.mean(in_mask)) >= 0.88 and int(np.sum(in_mask)) >= 8:
                xi, yi = x[in_mask], y[in_mask]
                Ai = np.column_stack([2.0 * xi, 2.0 * yi, np.ones_like(xi)])
                bi = xi * xi + yi * yi
                try:
                    sol_i, _, _, _ = np.linalg.lstsq(Ai, bi, rcond=None)
                    cxi, cyi, c0i = sol_i
                    r_sq_i = c0i + cxi * cxi + cyi * cyi
                    if r_sq_i > 1e-6:
                        ri = float(np.sqrt(r_sq_i))
                        res_i = np.abs(np.sqrt((xi - cxi) ** 2 + (yi - cyi) ** 2) - ri)
                        rms_i = float(np.sqrt(np.mean(res_i * res_i)))
                        if rms_i <= max(tol * 2.0, 0.10):
                            cx, cy, r = cxi, cyi, ri
                            rms = rms_i
                except np.linalg.LinAlgError:
                    pass
        if rms > max(tol * 2.0, 0.10):
            return False, np.zeros(2), 0.0

    # A run of consecutive far-off-circle points is a real feature (e.g. a
    # keyway notch in a bore rim), not scan noise: replacing the loop with a
    # full circle would erase the notch and leave the shell unsewable.
    # Isolated spikes (1-2 points) are still tolerated above.
    res_all = np.abs(np.sqrt((x - cx) ** 2 + (y - cy) ** 2) - r)
    far = res_all > max(tol * 2.5, 0.18)
    if int(np.sum(far)) >= 2:
        # Two far points within a short loop window = chord/notch feature
        # (the chord midpoint itself can lie near the circle, so a strict
        # consecutive-run test misses flat-milled/keyway rims).
        doubled = np.concatenate([far, far]).astype(np.int64)
        window = np.convolve(doubled, np.ones(5, dtype=np.int64), mode="valid")
        if int(np.max(window[: len(far)])) >= 2:
            return False, np.zeros(2), 0.0

    # Verify angular coverage spans nearly 360 deg
    angles = np.sort(np.arctan2(y - cy, x - cx))
    gaps = np.diff(np.concatenate([angles, [angles[0] + 2.0 * np.pi]]))
    max_gap = float(np.max(gaps))
    if max_gap > np.deg2rad(60.0):
        return False, np.zeros(2), 0.0
    return True, np.array([cx, cy], dtype=np.float64), r


def _is_full_revolution(u_gaps: np.ndarray) -> bool:
    """True if azimuth samples wrap the full 360 degrees.

    The gap threshold adapts to tessellation density: a finely tessellated
    bore interrupted by a keyway slot has a ~30 degree gap against a ~5
    degree median step and must NOT be inflated into a full cylinder, while
    a coarsely tessellated (e.g. 12-segment) full cylinder legitimately has
    30 degree steps everywhere.
    """
    if len(u_gaps) == 0:
        return False
    max_gap = float(np.max(u_gaps))
    positive = u_gaps[u_gaps > 1e-9]
    median_gap = float(np.median(positive)) if len(positive) else max_gap
    threshold = min(np.deg2rad(45.0), max(np.deg2rad(12.0), 4.0 * median_gap))
    return max_gap < threshold


def _signed_area_2d(pts_2d: np.ndarray) -> float:
    x = pts_2d[:, 0]
    y = pts_2d[:, 1]
    return 0.5 * float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))


def _build_plane_wire(
    loop_vids: np.ndarray,
    refined_verts: np.ndarray,
    origin: np.ndarray,
    x_ax: np.ndarray,
    y_ax: np.ndarray,
    normal: np.ndarray,
    vert_regions: dict[int, set[int]],
    region_id: int,
    fits: dict[int, PrimitiveFit],
) -> tuple[object, float]:
    """Build an OCCT TopoDS_Wire on a plane from an oriented boundary vertex loop."""
    pts3d = refined_verts[loop_vids]
    # Project onto exact plane
    pts3d = pts3d - ((pts3d - origin) @ normal)[:, None] * normal[None, :]
    pts2d = np.column_stack([(pts3d - origin) @ x_ax, (pts3d - origin) @ y_ax])
    area_2d = _signed_area_2d(pts2d)

    # Case 1: Full closed circle (e.g., cylinder/cone end-cap or through-hole)
    is_circ, c2d, radius = _fit_2d_circle_check(pts2d, tol=0.08)
    if is_circ:
        center_3d = origin + c2d[0] * x_ax + c2d[1] * y_ax
        # Align circle normal with loop orientation (CCW -> +normal, CW -> -normal)
        circ_dir = normal if area_2d >= 0.0 else -normal
        ax2 = gp_Ax2(_to_pnt(center_3d), _to_dir(circ_dir))
        edge = BRepBuilderAPI_MakeEdge(gp_Circ(ax2, radius)).Edge()
        wire = BRepBuilderAPI_MakeWire(edge).Wire()
        return wire, area_2d

    # Case 1b: Full closed ellipse (oblique-cut cylinder/cone end-cap)
    from ..geometry.complex_topology import build_plane_ellipse_wire
    elips_wire = build_plane_ellipse_wire(pts2d, origin, x_ax, y_ax, normal, area_2d, tol=0.06)
    if elips_wire is not None:
        return elips_wire, area_2d

    # Case 2: General polygon / line + arc boundary
    n = len(loop_vids)
    # Vectorized 2D turning angle & multi-region corner identification
    v1_all = pts2d - np.roll(pts2d, 1, axis=0)
    v2_all = np.roll(pts2d, -1, axis=0) - pts2d
    n1_all = np.linalg.norm(v1_all, axis=1)
    n2_all = np.linalg.norm(v2_all, axis=1)
    valid_turn = (n1_all > 1e-8) & (n2_all > 1e-8)
    cos_turn_thr = float(np.cos(np.deg2rad(28.0)))
    dots_all = np.einsum("ij,ij->i", v1_all, v2_all)
    denom_all = np.where(valid_turn, n1_all * n2_all, 1.0)
    sharp_turn = valid_turn & ((dots_all / denom_all) < cos_turn_thr)
    vids_py = loop_vids.tolist()
    sharp_py = sharp_turn.tolist()
    corners: list[int] = [
        i for i in range(n)
        if sharp_py[i] or len(vert_regions.get(vids_py[i], ())) >= 3
    ]

    if len(corners) < 2:
        corners = [0, n // 2]

    num_c = len(corners)
    seg_records: list[tuple[np.ndarray, np.ndarray, bool]] = []
    all_straight = True
    for ci in range(num_c):
        i_start = corners[ci]
        i_end = corners[(ci + 1) % num_c]
        if i_end > i_start:
            seg_pts3d = pts3d[i_start : i_end + 1]
            seg_pts2d = pts2d[i_start : i_end + 1]
        else:
            seg_pts3d = np.concatenate((pts3d[i_start:], pts3d[: i_end + 1]), axis=0)
            seg_pts2d = np.concatenate((pts2d[i_start:], pts2d[: i_end + 1]), axis=0)

        p_a = seg_pts3d[0]
        p_b = seg_pts3d[-1]
        if float(np.linalg.norm(p_b - p_a)) < 1e-6:
            continue

        line_vec = seg_pts2d[-1] - seg_pts2d[0]
        line_len = float(np.linalg.norm(line_vec))
        is_straight = True
        if len(seg_pts2d) > 2 and line_len > 1e-6:
            line_u = line_vec / line_len
            rel = seg_pts2d[1:-1] - seg_pts2d[0]
            perp_dist = np.abs(rel[:, 0] * (-line_u[1]) + rel[:, 1] * line_u[0])
            if float(np.max(perp_dist)) > 0.025:
                is_straight = False
        if not is_straight:
            all_straight = False
        seg_records.append((seg_pts3d, seg_pts2d, is_straight))

    # Pure polygon fast path: batch all straight edges in a single BRepBuilderAPI_MakePolygon
    if all_straight and len(seg_records) >= 3:
        from OCP.BRepBuilderAPI import BRepBuilderAPI_MakePolygon

        poly = BRepBuilderAPI_MakePolygon()
        for seg_pts3d, _seg_pts2d, _ in seg_records:
            poly.Add(_to_pnt(seg_pts3d[0]))
        poly.Close()
        if poly.IsDone():
            return poly.Wire(), area_2d

    wire_builder = BRepBuilderAPI_MakeWire()
    for seg_pts3d, seg_pts2d, is_straight in seg_records:
        p_a = seg_pts3d[0]
        p_b = seg_pts3d[-1]
        if is_straight:
            edge = BRepBuilderAPI_MakeEdge(_to_pnt(p_a), _to_pnt(p_b)).Edge()
            wire_builder.Add(edge)
        else:
            # Compute max interior turning angle to prevent fitting smooth arcs/BSplines across sharp polygon corners
            max_interior_turn_deg = 0.0
            if len(seg_pts2d) >= 3:
                d_seg = np.diff(seg_pts2d, axis=0)
                dn = np.linalg.norm(d_seg, axis=1, keepdims=True)
                d_u = d_seg / np.where(dn < 1e-9, 1.0, dn)
                dots_s = np.clip(np.einsum("ij,ij->i", d_u[:-1], d_u[1:]), -1.0, 1.0)
                max_interior_turn_deg = float(np.rad2deg(np.max(np.arccos(dots_s))))

            # Try circular arc fit ONLY when >= 5 smooth points verify genuine circular curvature
            arc_ok = False
            if len(seg_pts3d) >= 5 and max_interior_turn_deg < 28.0:
                mid_idx = len(seg_pts3d) // 2
                p_m = seg_pts3d[mid_idx]
                arc_maker = GC_MakeArcOfCircle(_to_pnt(p_a), _to_pnt(p_m), _to_pnt(p_b))
                if arc_maker.IsDone():
                    try:
                        circ_g = arc_maker.Value().BasisCurve().Circ()
                        c_gp = circ_g.Location()
                        c_arr = np.array([c_gp.X(), c_gp.Y(), c_gp.Z()], dtype=np.float64)
                        r_arc = float(circ_g.Radius())
                        dists = np.abs(np.linalg.norm(seg_pts3d - c_arr[None, :], axis=1) - r_arc)
                        if float(np.max(dists)) <= min(0.15, max(0.02, r_arc * 0.005)):
                            edge = BRepBuilderAPI_MakeEdge(arc_maker.Value()).Edge()
                            wire_builder.Add(edge)
                            arc_ok = True
                    except Exception:
                        arc_ok = False
            if not arc_ok:
                bspline_ok = False
                if len(seg_pts3d) >= 8 and max_interior_turn_deg < 20.0:
                    try:
                        from OCP.GeomAPI import GeomAPI_PointsToBSpline
                        try:
                            from OCP.TColgp import TColgp_Array1OfPnt as _Arr1Pnt
                        except ImportError:
                            from OCP.collections import Array1_gp_Pnt as _Arr1Pnt
                        clean_pts = [seg_pts3d[0]]
                        for pt in seg_pts3d[1:]:
                            if float(np.linalg.norm(pt - clean_pts[-1])) > 1e-4:
                                clean_pts.append(pt)
                        if len(clean_pts) >= 5 and float(np.linalg.norm(clean_pts[-1] - clean_pts[0])) > 1e-3:
                            a1 = _Arr1Pnt(1, len(clean_pts))
                            for ii, pt in enumerate(clean_pts, start=1):
                                a1.SetValue(ii, _to_pnt(pt))
                            approx = GeomAPI_PointsToBSpline(a1, 2, 5)
                            if approx.IsDone():
                                wire_builder.Add(BRepBuilderAPI_MakeEdge(approx.Curve()).Edge())
                                bspline_ok = True
                    except Exception:
                        bspline_ok = False
                if not bspline_ok:
                    # Batch polyline segment via BRepBuilderAPI_MakePolygon (preserving shared vertices for sewing)
                    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakePolygon

                    poly = BRepBuilderAPI_MakePolygon()
                    poly.Add(_to_pnt(seg_pts3d[0]))
                    last_pt = seg_pts3d[0]
                    n_added = 1
                    for k in range(1, len(seg_pts3d)):
                        if float(np.linalg.norm(seg_pts3d[k] - last_pt)) > 1e-6:
                            poly.Add(_to_pnt(seg_pts3d[k]))
                            last_pt = seg_pts3d[k]
                            n_added += 1
                    if n_added >= 2 and poly.IsDone():
                        wire_builder.Add(poly.Wire())
                    else:
                        for k in range(len(seg_pts3d) - 1):
                            if float(np.linalg.norm(seg_pts3d[k + 1] - seg_pts3d[k])) > 1e-6:
                                wire_builder.Add(
                                    BRepBuilderAPI_MakeEdge(_to_pnt(seg_pts3d[k]), _to_pnt(seg_pts3d[k + 1])).Edge()
                                )

    return wire_builder.Wire(), area_2d


def _build_plane_face(
    region: FaceRegion,
    fit: PrimitiveFit,
    refined_verts: np.ndarray,
    vert_regions: dict[int, set[int]],
    fits: dict[int, PrimitiveFit],
) -> TopoDS_Shape:
    origin = fit.params["origin"]
    normal = fit.params["normal"]
    x_ax, y_ax, z_ax = _orthonormal_axes(normal)
    pln = gp_Pln(gp_Ax3(_to_pnt(origin), _to_dir(z_ax), _to_dir(x_ax)))

    built_wires = []
    for loop in region.boundary_loops:
        w, area_2d = _build_plane_wire(
            loop, refined_verts, origin, x_ax, y_ax, z_ax, vert_regions, region.region_id, fits
        )
        built_wires.append((w, area_2d))

    # Largest absolute area loop is outer boundary; remaining are inner holes
    built_wires.sort(key=lambda item: abs(item[1]), reverse=True)
    outer_wire, outer_area = built_wires[0]
    if outer_area < 0.0:
        outer_wire.Reverse()

    face_maker = BRepBuilderAPI_MakeFace(pln, outer_wire, True)
    for inner_wire, inner_area in built_wires[1:]:
        if inner_area > 0.0:
            inner_wire.Reverse()
        face_maker.Add(inner_wire)

    face = face_maker.Face()
    fixer = ShapeFix_Face(face)
    fixer.FixOrientation()
    fixer.Perform()
    return fixer.Face()


def _build_cylinder_face(
    region: FaceRegion,
    fit: PrimitiveFit,
    mesh: MeshData,
    refined_verts: np.ndarray,
) -> TopoDS_Shape:
    origin = fit.params["origin"]
    axis = fit.params["axis"]
    radius = fit.params["radius"]
    outward = fit.params["outward"]
    x_ax, y_ax, z_ax = _orthonormal_axes(axis)
    geom_cyl = Geom_CylindricalSurface(gp_Ax3(_to_pnt(origin), _to_dir(z_ax), _to_dir(x_ax)), radius)

    v_idx = np.unique(mesh.faces[region.face_indices].ravel())
    pts = refined_verts[v_idx]
    rel = pts - origin
    v_vals = rel @ z_ax
    u_vals = np.arctan2(rel @ y_ax, rel @ x_ax)
    u_sorted = np.sort(u_vals)
    u_gaps = np.diff(np.concatenate([u_sorted, [u_sorted[0] + 2.0 * np.pi]]))
    is_full_revolution = _is_full_revolution(u_gaps)

    # Check if full 360 cylinder with planar end caps perpendicular to axis
    if is_full_revolution and len(region.boundary_loops) == 2:
        loop_v_spreads = []
        loop_v_means = []
        loop_v_robust_ok = True
        loop_v_medians = []
        for loop in region.boundary_loops:
            lv = (refined_verts[loop] - origin) @ z_ax
            loop_v_spreads.append(float(lv.max() - lv.min()))
            loop_v_means.append(float(lv.mean()))
            med_lv = float(np.median(lv))
            loop_v_medians.append(med_lv)
            if len(lv) < 12 or float(np.mean(np.abs(lv - med_lv) <= 0.25)) < 0.88:
                loop_v_robust_ok = False
        if max(loop_v_spreads) <= 0.15 or loop_v_robust_ok:
            vals_use = loop_v_means if max(loop_v_spreads) <= 0.15 else loop_v_medians
            v_min, v_max = min(vals_use), max(vals_use)
            face = BRepBuilderAPI_MakeFace(geom_cyl, 0.0, 2.0 * np.pi, v_min, v_max, 1e-6).Face()
            if not outward:
                face.Reverse()
            return face

    # Full 360-deg cylinder with oblique/slanted end caps (e.g., 30-deg mitered pipe):
    # Trim extended cylinder by its 2 boundary loops via 3D ellipse/circle wires on geom_cyl
    if is_full_revolution and len(region.boundary_loops) == 2:
        from ..geometry.complex_topology import build_smooth_3d_intersection_edge
        # Build two clean 180-deg UV patches? Even cleaner: evaluate v(u) on exact fitted loop planes
        # Fit planes to the 2 boundary loops and build exact 2D p-curve trimmed cylinder using seam-split
        lp0, lp1 = region.boundary_loops[0], region.boundary_loops[1]
        pts0, pts1 = refined_verts[lp0], refined_verts[lp1]
        v0_mean = float(((pts0 - origin) @ z_ax).mean())
        v1_mean = float(((pts1 - origin) @ z_ax).mean())
        if v0_mean > v1_mean:
            pts0, pts1 = pts1, pts0

        def _fit_loop_plane(lpts: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
            c = lpts.mean(axis=0)
            _, _, vt = np.linalg.svd(lpts - c, full_matrices=False)
            n = vt[-1]
            if float(np.dot(n, z_ax)) < 0.0:
                n = -n
            return c, n

        c_bot, n_bot = _fit_loop_plane(pts0)
        c_top, n_top = _fit_loop_plane(pts1)
        nb_z = float(np.dot(n_bot, z_ax))
        nt_z = float(np.dot(n_top, z_ax))
        if abs(nb_z) > 0.15 and abs(nt_z) > 0.15:
            def _v_at(u_rad: float, c_pl: np.ndarray, n_pl: np.ndarray, nz: float) -> float:
                p_ring = origin + radius * (np.cos(u_rad) * x_ax + np.sin(u_rad) * y_ax)
                return float(np.dot(c_pl - p_ring, n_pl) / nz)

            def _loop_uv_polyline(pts_lp: np.ndarray, c_pl: np.ndarray, n_pl: np.ndarray, nz: float) -> list[tuple[float, float]]:
                rel_lp = pts_lp - origin
                v_lp = rel_lp @ z_ax
                # 1. Strictly flat end loop -> 1 exact Geom2d_Line (0 -> 2pi) => exact 3D Geom_Circle!
                if float(np.ptp(v_lp)) <= 0.05:
                    vc = float(np.mean(v_lp))
                    return [(0.0, vc), (2.0 * np.pi, vc)]
                # 2. Pure oblique planar cut (e.g. mitered pipe) -> exact analytic v(u)
                pl_rms = float(np.sqrt(np.mean(((pts_lp - c_pl) @ n_pl) ** 2)))
                if pl_rms <= 0.05:
                    us_s = np.linspace(0.0, 2.0 * np.pi, 49)
                    return [(float(u), _v_at(float(u), c_pl, n_pl, nz)) for u in us_s]
                # 3. Stepped / ribbed / non-planar loop -> exact sorted UV vertices with flat-span merging
                u_lp = np.mod(np.arctan2(rel_lp @ y_ax, rel_lp @ x_ax), 2.0 * np.pi)
                order = np.argsort(u_lp)
                u_s = u_lp[order]
                v_s = v_lp[order]
                # Deduplicate same-u vertices (keep mean v)
                pts_uv: list[tuple[float, float]] = []
                i = 0
                n_s = len(u_s)
                while i < n_s:
                    j = i + 1
                    while j < n_s and u_s[j] - u_s[i] < 1e-4:
                        j += 1
                    pts_uv.append((float(np.mean(u_s[i:j])), float(np.mean(v_s[i:j]))))
                    i = j
                if len(pts_uv) < 3:
                    vc = float(np.mean(v_lp))
                    return [(0.0, vc), (2.0 * np.pi, vc)]
                # Interpolate exact seam value at u=0 and u=2pi
                u0_prev = pts_uv[-1][0] - 2.0 * np.pi
                v0_seam = float(np.interp(0.0, [u0_prev, pts_uv[0][0]], [pts_uv[-1][1], pts_uv[0][1]]))
                raw = [(0.0, v0_seam)] + pts_uv + [(2.0 * np.pi, v0_seam)]
                # Collapse consecutive collinear horizontal (constant-v) segments into single exact circular arcs
                merged = [raw[0]]
                for pt in raw[1:]:
                    if len(merged) >= 2 and abs(pt[1] - merged[-1][1]) < 1e-3 and abs(merged[-1][1] - merged[-2][1]) < 1e-3:
                        merged[-1] = pt
                    else:
                        merged.append(pt)
                return merged

            bot_uv = _loop_uv_polyline(pts0, c_bot, n_bot, nb_z)
            top_uv = _loop_uv_polyline(pts1, c_top, n_top, nt_z)
            # Construct closed 2D UV wire: bottom (0 -> 2pi), right seam, top (2pi -> 0), left seam
            uv_ring = list(bot_uv) + list(reversed(top_uv))
            wb = BRepBuilderAPI_MakeWire()
            for k in range(len(uv_ring)):
                a = uv_ring[k]
                b = uv_ring[(k + 1) % len(uv_ring)]
                du, dv = b[0] - a[0], b[1] - a[1]
                slen = float(np.hypot(du, dv))
                if slen < 1e-8:
                    continue
                l2d = Geom2d_Line(gp_Pnt2d(a[0], a[1]), gp_Dir2d(du / slen, dv / slen))
                s2d = Geom2d_TrimmedCurve(l2d, 0.0, slen)
                wb.Add(BRepBuilderAPI_MakeEdge(s2d, geom_cyl).Edge())
            w_ob = wb.Wire()
            build_curves_3d(w_ob)
            f_ob = BRepBuilderAPI_MakeFace(geom_cyl, w_ob, True).Face()
            fx = ShapeFix_Face(f_ob)
            fx.FixOrientation()
            fx.Perform()
            f_ob = fx.Face()
            if not outward:
                f_ob.Reverse()
            return f_ob

    # V8.2: A 1-loop cylinder is ALWAYS an open/partial cylindrical patch (e.g. >315-deg bearing arch),
    # never a closed 360-deg tube -> route to UV-trimmed face so the base gap is preserved accurately.
    if len(region.boundary_loops) == 1:
        return _build_uv_trimmed_face(geom_cyl, region, refined_verts, origin, x_ax, y_ax, z_ax, outward, is_cone=False)

    # V8.2: Full 360-deg cylinder with >=3 boundary loops (e.g. spline shaft with 6/8 keyways,
    # or hydraulic manifold bore with cross-drilled T-junction holes):
    # Separate full-wrap axial end loops from localized side-hole loops, rotate seam to a hole-free
    # meridian, and punch every localized hole wire directly on the cylindrical surface!
    if is_full_revolution and len(region.boundary_loops) >= 3:
        v_min, v_max = float(v_vals.min()), float(v_vals.max())
        if v_max - v_min > 1e-6:
            hole_loops = []
            end_v_ranges = []
            for loop in region.boundary_loops:
                if len(loop) < 3:
                    continue
                lpts = refined_verts[loop]
                lrel = lpts - origin
                lu = np.arctan2(lrel @ y_ax, lrel @ x_ax)
                # Compute unwrapped angular span of this loop
                lu_sorted = np.sort(lu)
                lu_gaps = np.diff(np.concatenate([lu_sorted, [lu_sorted[0] + 2.0 * np.pi]]))
                ang_span = 2.0 * np.pi - float(np.max(lu_gaps))
                lv = lrel @ z_ax
                # End loops are (near-)constant-v rings; a cross-drill
                # intersection loop can wrap >250 deg around the barrel but
                # still spans a wide v range, so classify by v-spread too.
                if ang_span < np.deg2rad(250.0) or float(lv.max() - lv.min()) > 0.15 * max(v_max - v_min, 1e-9):
                    hole_loops.append((loop, lpts, lu))
                else:
                    end_v_ranges.append(float(lv.mean()))
            if hole_loops:
                try:
                    # Pick a seam angle u_seam in [0, 2pi) that avoids all hole loops
                    n_bins = 72
                    blocked = np.zeros(n_bins, dtype=bool)
                    for _, _, lu in hole_loops:
                        # Mark angular interval of this hole as blocked
                        lu_mod = np.mod(lu, 2.0 * np.pi)
                        lu_s = np.sort(lu_mod)
                        gaps = np.diff(np.concatenate([lu_s, [lu_s[0] + 2.0 * np.pi]]))
                        g_idx = int(np.argmax(gaps))
                        a_start = lu_s[(g_idx + 1) % len(lu_s)]
                        a_end = lu_s[g_idx]
                        if a_end < a_start:
                            a_end += 2.0 * np.pi
                        for bi in range(n_bins):
                            ang = bi * (2.0 * np.pi / n_bins)
                            ang_t = ang if ang >= a_start else ang + 2.0 * np.pi
                            if a_start - 0.08 <= ang_t <= a_end + 0.08:
                                blocked[bi] = True
                    free_bins = np.where(~blocked)[0]
                    u_seam = float(free_bins[len(free_bins) // 2]) * (2.0 * np.pi / n_bins) if len(free_bins) > 0 else 0.0

                    # Rotate (x_ax, y_ax) by u_seam so seam lies at u = 0
                    cs, sn = float(np.cos(u_seam)), float(np.sin(u_seam))
                    rx_ax = cs * x_ax + sn * y_ax
                    ry_ax = -sn * x_ax + cs * y_ax
                    geom_cyl_rot = Geom_CylindricalSurface(gp_Ax3(_to_pnt(origin), _to_dir(z_ax), _to_dir(rx_ax)), radius)

                    if len(end_v_ranges) == 2:
                        v0_c, v1_c = min(end_v_ranges), max(end_v_ranges)
                        if v1_c - v0_c > 1e-4:
                            v_min, v_max = v0_c, v1_c

                    mk_f = BRepBuilderAPI_MakeFace(geom_cyl_rot, 0.0, 2.0 * np.pi, v_min, v_max, 1e-6)
                    added_holes = 0
                    for loop, lpts, _ in hole_loops:
                        lrel = lpts - origin
                        lu_r = np.mod(np.arctan2(lrel @ ry_ax, lrel @ rx_ax), 2.0 * np.pi)
                        # Unwrap continuously around median u so hole never jumps across 0/2pi
                        u_ref = float(np.median(lu_r))
                        lu_u = u_ref + np.arctan2(np.sin(lu_r - u_ref), np.cos(lu_r - u_ref))
                        # Shift into [0, 2pi] if possible
                        if lu_u.mean() < 0.0:
                            lu_u = lu_u + 2.0 * np.pi
                        elif lu_u.mean() > 2.0 * np.pi:
                            lu_u = lu_u - 2.0 * np.pi
                        lv_r = lrel @ z_ax
                        # Keep hole wire strictly interior to [v_min, v_max] (1 micron margin prevents tangent-wire rejection)
                        if v_max - v_min > 0.01:
                            lv_r = np.clip(lv_r, v_min + 1e-3, v_max - 1e-3)
                        uv_h = np.column_stack([lu_u, lv_r])
                        # Ensure CW orientation in UV space for an inner hole wire on cylindrical surface
                        if _signed_area_2d(uv_h) > 0.0:
                            uv_h = uv_h[::-1]
                        wb_h = BRepBuilderAPI_MakeWire()
                        n_h = len(uv_h)
                        n_edges = 0
                        for k in range(n_h):
                            a = uv_h[k]
                            b = uv_h[(k + 1) % n_h]
                            du, dv = float(b[0] - a[0]), float(b[1] - a[1])
                            slen = float(np.hypot(du, dv))
                            if slen < 1e-7:
                                continue
                            l2d = Geom2d_Line(gp_Pnt2d(float(a[0]), float(a[1])), gp_Dir2d(du / slen, dv / slen))
                            s2d = Geom2d_TrimmedCurve(l2d, 0.0, slen)
                            wb_h.Add(BRepBuilderAPI_MakeEdge(s2d, geom_cyl_rot).Edge())
                            n_edges += 1
                        if n_edges >= 3 and wb_h.IsDone():
                            w_h = wb_h.Wire()
                            build_curves_3d(w_h)
                            mk_f.Add(w_h)
                            added_holes += 1

                    if added_holes > 0 and mk_f.IsDone():
                        f_holed = mk_f.Face()
                        fx = ShapeFix_Face(f_holed)
                        fx.FixOrientation()
                        fx.Perform()
                        f_holed = fx.Face()
                        if BRepCheck_Analyzer(f_holed).IsValid():
                            if not outward:
                                f_holed.Reverse()
                            return f_holed
                except Exception:
                    pass

    # Full 360-deg cylinder fallback (0 loops or hole-trim failed)
    if is_full_revolution or not region.boundary_loops:
        v_min, v_max = float(v_vals.min()), float(v_vals.max())
        if v_max - v_min > 1e-6:
            face = BRepBuilderAPI_MakeFace(geom_cyl, 0.0, 2.0 * np.pi, v_min, v_max, 1e-6).Face()
            if not outward:
                face.Reverse()
            return face

    # Partial cylindrical patch (e.g. semi-cylinder boss): build 2D UV wire on geom_cyl
    return _build_uv_trimmed_face(geom_cyl, region, refined_verts, origin, x_ax, y_ax, z_ax, outward, is_cone=False)


def _build_full_rev_wavy_face(
    geom_surf,
    uv_loops_list: list[tuple[np.ndarray, np.ndarray]],
    outward: bool,
    n_seg: int = 72,
    v_clamp_range: tuple[float, float] | None = None,
) -> TopoDS_Shape | None:
    """Build a full-360° analytic surface of revolution (cone/sphere) bounded by 2 wavy periodic loops v(u)."""
    if len(uv_loops_list) != 2:
        return None
    (u0, v0), (u1, v1) = uv_loops_list
    if len(u0) < 4 or len(u1) < 4:
        return None
    if float(np.mean(v0)) > float(np.mean(v1)):
        u0, v0, u1, v1 = u1, v1, u0, v0

    def _sample_periodic_v(u_arr: np.ndarray, v_arr: np.ndarray, u_grid: np.ndarray) -> np.ndarray:
        u_mod = np.mod(u_arr, 2.0 * np.pi)
        order = np.argsort(u_mod)
        us_s = u_mod[order]
        vs_s = v_arr[order]
        # Deduplicate nearly identical u values by averaging their v
        uniq_u, uniq_v = [], []
        i = 0
        n = len(us_s)
        while i < n:
            j = i + 1
            while j < n and us_s[j] - us_s[i] < 1e-4:
                j += 1
            uniq_u.append(float(np.mean(us_s[i:j])))
            uniq_v.append(float(np.mean(vs_s[i:j])))
            i = j
        if len(uniq_u) < 3:
            return np.full_like(u_grid, float(np.mean(v_arr)))
        u_ext = np.concatenate([[uniq_u[-1] - 2.0 * np.pi], uniq_u, [uniq_u[0] + 2.0 * np.pi]])
        v_ext = np.concatenate([[uniq_v[-1]], uniq_v, [uniq_v[0]]])
        return np.interp(u_grid, u_ext, v_ext)

    us = np.linspace(0.0, 2.0 * np.pi, n_seg + 1)
    vb = _sample_periodic_v(u0, v0, us)
    vt = _sample_periodic_v(u1, v1, us)
    # Enforce exact periodicity at seam u=0 and u=2pi
    vb[-1] = vb[0]
    vt[-1] = vt[0]
    if v_clamp_range is not None:
        vmin_c, vmax_c = v_clamp_range
        vb = np.clip(vb, vmin_c, vmax_c)
        vt = np.clip(vt, vmin_c, vmax_c)
    # Ensure strictly positive band thickness everywhere so 2D UV wire never self-intersects
    vt = np.maximum(vt, vb + 1e-3)

    uv_ring: list[tuple[float, float]] = []
    if float(np.ptp(vb)) <= 0.05:
        vc_b = float(np.mean(vb))
        uv_ring.extend([(0.0, vc_b), (2.0 * np.pi, vc_b)])
    else:
        for k in range(len(us)):
            uv_ring.append((float(us[k]), float(vb[k])))
    if float(np.ptp(vt)) <= 0.05:
        vc_t = float(np.mean(vt))
        uv_ring.extend([(2.0 * np.pi, vc_t), (0.0, vc_t)])
    else:
        for k in range(len(us) - 1, -1, -1):
            uv_ring.append((float(us[k]), float(vt[k])))

    try:
        wb = BRepBuilderAPI_MakeWire()
        m = len(uv_ring)
        for k in range(m):
            a = uv_ring[k]
            b = uv_ring[(k + 1) % m]
            du, dv = b[0] - a[0], b[1] - a[1]
            slen = float(np.hypot(du, dv))
            if slen < 1e-8:
                continue
            l2d = Geom2d_Line(gp_Pnt2d(a[0], a[1]), gp_Dir2d(du / slen, dv / slen))
            s2d = Geom2d_TrimmedCurve(l2d, 0.0, slen)
            mk_ew = BRepBuilderAPI_MakeEdge(s2d, geom_surf)
            if mk_ew.IsDone():
                wb.Add(mk_ew.Edge())
        if not wb.IsDone():
            return None
        w = wb.Wire()
        build_curves_3d(w)
        mf = BRepBuilderAPI_MakeFace(geom_surf, w, True)
        if not mf.IsDone():
            return None
        face = mf.Face()
        fx = ShapeFix_Face(face)
        fx.FixOrientation()
        fx.Perform()
        face = fx.Face()
        if not BRepCheck_Analyzer(face).IsValid():
            return None
        if not outward:
            face.Reverse()
        return face
    except Exception:
        return None


def _build_cone_face(
    region: FaceRegion,
    fit: PrimitiveFit,
    mesh: MeshData,
    refined_verts: np.ndarray,
) -> TopoDS_Shape:
    origin = fit.params["origin"]
    axis = fit.params["axis"]
    ref_radius = fit.params["ref_radius"]
    half_angle = fit.params["half_angle"]
    outward = fit.params["outward"]
    x_ax, y_ax, z_ax = _orthonormal_axes(axis)
    geom_cone = Geom_ConicalSurface(
        gp_Ax3(_to_pnt(origin), _to_dir(z_ax), _to_dir(x_ax)), half_angle, ref_radius
    )

    v_idx = np.unique(mesh.faces[region.face_indices].ravel())
    pts = refined_verts[v_idx]
    rel = pts - origin
    u_vals = np.arctan2(rel @ y_ax, rel @ x_ax)
    u_sorted = np.sort(u_vals)
    u_gaps = np.diff(np.concatenate([u_sorted, [u_sorted[0] + 2.0 * np.pi]]))
    is_full_revolution = _is_full_revolution(u_gaps)

    # OCCT cone v parameter is distance along the generatrix: h = v * cos(alpha)
    cos_a = float(np.cos(half_angle))
    if is_full_revolution and len(region.boundary_loops) in (1, 2):
        loop_v_means = []
        loop_v_spreads = []
        for loop in region.boundary_loops:
            lh = (refined_verts[loop] - origin) @ z_ax
            lv = lh / cos_a
            loop_v_spreads.append(float(lv.max() - lv.min()))
            loop_v_means.append(float(lv.mean()))
        if max(loop_v_spreads) <= 0.15:
            if len(loop_v_means) == 2:
                v_min, v_max = min(loop_v_means), max(loop_v_means)
            else:
                # Cone extending to apex
                all_v = ((pts - origin) @ z_ax) / cos_a
                v_min, v_max = float(all_v.min()), float(all_v.max())
            face = BRepBuilderAPI_MakeFace(geom_cone, 0.0, 2.0 * np.pi, v_min, v_max, 1e-6).Face()
            if not outward:
                face.Reverse()
            return face
        elif len(region.boundary_loops) == 2:
            uv_loops_c = []
            for loop in region.boundary_loops:
                lrel = refined_verts[loop] - origin
                lu = np.arctan2(lrel @ y_ax, lrel @ x_ax)
                lv = (lrel @ z_ax) / cos_a
                uv_loops_c.append((lu, lv))
            wavy_face = _build_full_rev_wavy_face(geom_cone, uv_loops_c, outward)
            if wavy_face is not None:
                return wavy_face

    return _build_uv_trimmed_face(
        geom_cone, region, refined_verts, origin, x_ax, y_ax, z_ax, outward, is_cone=True, cos_alpha=cos_a
    )


def _build_uv_trimmed_face(
    geom_surf,
    region: FaceRegion,
    refined_verts: np.ndarray,
    origin: np.ndarray,
    x_ax: np.ndarray,
    y_ax: np.ndarray,
    z_ax: np.ndarray,
    outward: bool,
    is_cone: bool = False,
    cos_alpha: float = 1.0,
) -> TopoDS_Shape:
    """Build a trimmed analytic cylinder/cone face using unwrapped 2D (u, v) boundary p-curves."""
    uv_loops: list[tuple[np.ndarray, float]] = []
    for loop in region.boundary_loops:
        pts = refined_verts[loop]
        rel = pts - origin
        u = np.arctan2(rel @ y_ax, rel @ x_ax)
        # Unwrap u continuously along closed loop
        u = np.unwrap(u)
        # Shift u into [0, 2*pi] range if entirely negative
        if u.min() < 0.0:
            u = u + 2.0 * np.pi
        v = (rel @ z_ax) / (cos_alpha if is_cone else 1.0)
        uv = np.column_stack([u, v])
        area_uv = _signed_area_2d(uv)
        uv_loops.append((uv, area_uv))

    uv_loops.sort(key=lambda item: abs(item[1]), reverse=True)

    def make_uv_wire(uv: np.ndarray, want_ccw: bool):
        area = _signed_area_2d(uv)
        if (want_ccw and area < 0.0) or (not want_ccw and area > 0.0):
            uv = uv[::-1]
        # Simplify collinear UV points so axial lines and circular arcs become exact single UV segments
        n = len(uv)
        corners = []
        for i in range(n):
            p_prev = uv[(i - 1) % n]
            p_curr = uv[i]
            p_next = uv[(i + 1) % n]
            v1 = p_curr - p_prev
            v2 = p_next - p_curr
            n1, n2 = np.linalg.norm(v1), np.linalg.norm(v2)
            turn = 0.0
            if n1 > 1e-8 and n2 > 1e-8:
                turn = float(np.arccos(np.clip(np.dot(v1, v2) / (n1 * n2), -1.0, 1.0)))
            if turn > np.deg2rad(0.5):
                corners.append(i)
        if len(corners) < 3:
            corners = list(range(n))

        wb = BRepBuilderAPI_MakeWire()
        m = len(corners)
        for ci in range(m):
            a = uv[corners[ci]]
            b = uv[corners[(ci + 1) % m]]
            if float(np.linalg.norm(b - a)) < 1e-8:
                continue
            du = float(b[0] - a[0])
            dv = float(b[1] - a[1])
            seg_len = float(np.hypot(du, dv))
            line2d = Geom2d_Line(gp_Pnt2d(float(a[0]), float(a[1])), gp_Dir2d(du / seg_len, dv / seg_len))
            seg2d = Geom2d_TrimmedCurve(line2d, 0.0, seg_len)
            edge = BRepBuilderAPI_MakeEdge(seg2d, geom_surf).Edge()
            wb.Add(edge)
        wire = wb.Wire()
        build_curves_3d(wire)
        return wire

    outer_uv, _ = uv_loops[0]
    outer_wire = make_uv_wire(outer_uv, want_ccw=True)
    face_maker = BRepBuilderAPI_MakeFace(geom_surf, outer_wire, True)
    for inner_uv, _ in uv_loops[1:]:
        face_maker.Add(make_uv_wire(inner_uv, want_ccw=False))

    face = face_maker.Face()
    fixer = ShapeFix_Face(face)
    fixer.FixOrientation()
    fixer.Perform()
    face = fixer.Face()
    if not outward:
        face.Reverse()
    return face


def _build_sphere_face(
    region: FaceRegion,
    fit: PrimitiveFit,
    mesh: MeshData,
    refined_verts: np.ndarray,
) -> TopoDS_Shape:
    center = fit.params["center"]
    radius = fit.params["radius"]
    outward = fit.params["outward"]
    geom_sph = Geom_SphericalSurface(gp_Ax3(_to_pnt(center), gp_Dir(0.0, 0.0, 1.0)), radius)

    if len(region.boundary_loops) == 0:
        face = BRepBuilderAPI_MakeFace(
            geom_sph, 0.0, 2.0 * np.pi, -0.5 * np.pi, 0.5 * np.pi, 1e-6
        ).Face()
        if not outward:
            face.Reverse()
        return face

    # Spherical cap (dome / tank head) with arbitrary 3D orientation: align pole Z-axis to cap symmetry axis
    pts = refined_verts[np.unique(mesh.faces[region.face_indices].ravel())]
    cap_vec = pts.mean(axis=0) - center
    cap_norm = float(np.linalg.norm(cap_vec))
    pole_axis = cap_vec / cap_norm if cap_norm > 1e-6 else np.array([0.0, 0.0, 1.0])
    x_ax, _y_ax, z_ax = _orthonormal_axes(pole_axis)
    geom_sph_aligned = Geom_SphericalSurface(
        gp_Ax3(_to_pnt(center), _to_dir(z_ax), _to_dir(x_ax)), radius
    )
    rel = pts - center
    rel_len = np.linalg.norm(rel, axis=1) + 1e-12
    # Verify genuine full 360-deg azimuthal coverage around pole_axis; never inflate a partial patch into a 360-deg ball!
    y_ax = np.cross(z_ax, x_ax)
    u_vals = np.arctan2(rel @ y_ax, rel @ x_ax)
    u_sorted = np.sort(u_vals)
    u_gaps = np.diff(np.concatenate([u_sorted, [u_sorted[0] + 2.0 * np.pi]]))
    if float(np.max(u_gaps)) >= np.deg2rad(45.0):
        raise ValueError("Partial non-360 spherical patch; deferring to boundary-exact B-Rep fallback")
    v_vals = np.arcsin(np.clip((rel @ z_ax) / rel_len, -1.0, 1.0))
    if len(region.boundary_loops) == 2:
        uv_loops_s = []
        v_spreads_s = []
        for loop in region.boundary_loops:
            lrel = refined_verts[loop] - center
            lrl = np.linalg.norm(lrel, axis=1) + 1e-12
            lu = np.arctan2(lrel @ y_ax, lrel @ x_ax)
            lv = np.arcsin(np.clip((lrel @ z_ax) / lrl, -1.0, 1.0))
            uv_loops_s.append((lu, lv))
            v_spreads_s.append(float(lv.max() - lv.min()))
        if max(v_spreads_s) > 0.04:
            wavy_s = _build_full_rev_wavy_face(
                geom_sph_aligned,
                uv_loops_s,
                outward,
                v_clamp_range=(-0.5 * np.pi + 1e-3, 0.5 * np.pi - 1e-3),
            )
            if wavy_s is not None:
                return wavy_s

    v_min = float(v_vals.min())
    v_max = min(0.5 * np.pi, float(v_vals.max()))
    if 0.5 * np.pi - v_max < 0.08:
        v_max = 0.5 * np.pi
    face = BRepBuilderAPI_MakeFace(
        geom_sph_aligned, 0.0, 2.0 * np.pi, v_min, v_max, 1e-6
    ).Face()
    if not outward:
        face.Reverse()
    return face




def _build_torus_face(
    region: FaceRegion,
    fit: PrimitiveFit,
    mesh: MeshData,
    refined_verts: np.ndarray,
) -> TopoDS_Shape:
    center = fit.params["center"]
    axis = fit.params["axis"]
    R = float(fit.params["major_radius"])
    r = float(fit.params["minor_radius"])
    outward = fit.params["outward"]
    x_ax, y_ax, z_ax = _orthonormal_axes(axis)
    geom_torus = Geom_ToroidalSurface(gp_Ax3(_to_pnt(center), _to_dir(z_ax), _to_dir(x_ax)), R, r)

    if len(region.boundary_loops) == 0:
        face = BRepBuilderAPI_MakeFace(
            geom_torus, 0.0, 2.0 * np.pi, 0.0, 2.0 * np.pi, 1e-6
        ).Face()
        if not outward:
            face.Reverse()
        return face

    # Partial elbow torus: compute continuous unwrapped u range around spine
    pts = refined_verts[np.unique(mesh.faces[region.face_indices].ravel())]
    rel = pts - center
    u_raw = np.arctan2(rel @ y_ax, rel @ x_ax)
    u_sorted = np.sort(u_raw)
    gaps = np.diff(np.concatenate([u_sorted, [u_sorted[0] + 2.0 * np.pi]]))
    max_gap_idx = int(np.argmax(gaps))
    u_start = float(u_sorted[(max_gap_idx + 1) % len(u_sorted)])
    u_span = float(np.clip(2.0 * np.pi - gaps[max_gap_idx], 1e-3, 2.0 * np.pi))
    # Rotate torus reference X-axis to u_start so parameter range is strictly [0, u_span]
    # and never straddles the periodic u=2*pi seam across OCCT builds.
    x_rot = np.cos(u_start) * x_ax + np.sin(u_start) * y_ax
    geom_torus_rot = Geom_ToroidalSurface(gp_Ax3(_to_pnt(center), _to_dir(z_ax), _to_dir(x_rot)), R, r)
    face = BRepBuilderAPI_MakeFace(
        geom_torus_rot, 0.0, u_span, 0.0, 2.0 * np.pi, 1e-6
    ).Face()
    if not outward:
        face.Reverse()
    return face


def evaluate_brep_deviation(
    shape: TopoDS_Shape,
    vertices: np.ndarray,
    max_samples: int = 200,
    fit_residuals: np.ndarray | None = None,
    strict: bool = False,
) -> tuple[float, float] | dict[str, float]:
    """Compute deviation statistics from sampled mesh vertices to reconstructed B-Rep.

    Uses exact OCCT ``BRepExtrema_DistShapeShape`` for small analytic shapes, and automatically
    switches to vectorized tessellated KDTree point-to-triangle projection for B-Spline or
    high-face-count shapes (10-100x faster on organic NURBS with <0.01 mm evaluation error).

    Sampling uses two-stage hotspot selection (spatially-stratified coverage + Top-K
    highest-fitting-residual vertices) so localized spikes are never missed by uniform
    subsampling. Pass ``strict=True`` to evaluate every vertex (QA / acceptance mode).

    Returns
    -------
    tuple[float, float] | dict[str, float]
        ``(rms_mm, max_mm)`` by default; a dict with ``rms_mm/p95_mm/p99_mm/max_mm``
        keys when ``strict=True`` or ``fit_residuals`` is provided (full statistics).
    """
    if len(vertices) == 0:
        return 0.0, 0.0

    # Detect B-Spline faces or high face count where per-point BRepExtrema is slow
    from ..core.occ_compat import TopAbs_FACE, TopExp_Explorer, as_face
    from ..geometry.eval_sampling import hotspot_sample_vertices

    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import (
        GeomAbs_Cone,
        GeomAbs_Cylinder,
        GeomAbs_Plane,
        GeomAbs_Sphere,
        GeomAbs_Torus,
    )

    _ANALYTIC_FAST_TYPES = (
        GeomAbs_Plane,
        GeomAbs_Cylinder,
        GeomAbs_Cone,
        GeomAbs_Sphere,
        GeomAbs_Torus,
    )
    use_fast_kdtree = False
    n_faces = 0
    exp = TopExp_Explorer(shape, TopAbs_FACE)
    while exp.More():
        n_faces += 1
        if n_faces > 18:
            use_fast_kdtree = True
            break
        try:
            f = as_face(exp.Current())
            if BRepAdaptor_Surface(f, False).GetType() not in _ANALYTIC_FAST_TYPES:
                use_fast_kdtree = True
                break
        except Exception:
            pass
        exp.Next()

    if use_fast_kdtree:
        try:
            from .multi_body import fast_brep_deviation_kdtree

            verts_arr = np.asarray(vertices, dtype=np.float64)
            diag = float(np.linalg.norm(verts_arr.max(axis=0) - verts_arr.min(axis=0)))
            lin_defl = max(0.02, min(0.12, diag * 0.0018))
            if strict:
                eval_pts = verts_arr
            else:
                eval_pts = hotspot_sample_vertices(
                    verts_arr,
                    max(max_samples * 4, 800),
                    fit_residuals=fit_residuals,
                )
            rms_mm, max_mm, dists = fast_brep_deviation_kdtree(
                shape,
                eval_pts,
                linear_deflection=lin_defl,
                refine_tail=True,
                refine_top_k=8,
            )
            if np.isfinite(rms_mm) and np.isfinite(max_mm):
                if strict or fit_residuals is not None:
                    from ..geometry.eval_sampling import robust_deviation_stats

                    stats = robust_deviation_stats(dists)
                    stats["eval_mode"] = "strict" if strict else "hybrid_exact_tail"
                    return stats
                return rms_mm, max_mm
        except Exception:
            pass

    if strict:
        sample_pts = vertices
    elif len(vertices) > max_samples:
        sample_pts = hotspot_sample_vertices(
            vertices, max_samples, fit_residuals=fit_residuals
        )
    else:
        sample_pts = vertices

    # Pure-analytic closed-form NumPy fast path (exact to <= 1e-5 mm vs BRepExtrema)
    if (n_faces >= 8 or strict) and n_faces <= 18:
        try:
            from ..geometry.analytic_distance import evaluate_analytic_brep_distances

            analytic_arr = evaluate_analytic_brep_distances(shape, sample_pts)
            if analytic_arr is not None and len(analytic_arr) == len(sample_pts):
                if strict or fit_residuals is not None:
                    from ..geometry.eval_sampling import robust_deviation_stats

                    stats = robust_deviation_stats(analytic_arr)
                    stats["eval_mode"] = "strict" if strict else "analytic_exact"
                    return stats
                return float(np.sqrt(np.mean(analytic_arr * analytic_arr))), float(np.max(analytic_arr))
        except Exception:
            pass

    dists = []
    if n_faces >= 8:
        ext = BRepExtrema_DistShapeShape()
        ext.LoadS2(shape)
        for p in sample_pts:
            vtx = BRepBuilderAPI_MakeVertex(_to_pnt(p)).Vertex()
            ext.LoadS1(vtx)
            ext.Perform()
            if ext.IsDone():
                dists.append(float(ext.Value()))
    else:
        for p in sample_pts:
            vtx = BRepBuilderAPI_MakeVertex(_to_pnt(p)).Vertex()
            ext = BRepExtrema_DistShapeShape(vtx, shape)
            ext.Perform()
            if ext.IsDone():
                dists.append(float(ext.Value()))
    if not dists:
        return float("nan"), float("nan")
    arr = np.asarray(dists, dtype=np.float64)
    if strict or fit_residuals is not None:
        from ..geometry.eval_sampling import robust_deviation_stats

        return robust_deviation_stats(arr)
    return float(np.sqrt(np.mean(arr * arr))), float(np.max(arr))


def _is_analytic_fit_trustworthy(fit: PrimitiveFit, cfg: PipelineConfig) -> bool:
    """Reject inaccurate analytic fits while allowing tessellated chord-sagitta on circular pipes & elbows."""
    if fit.ptype == PrimitiveType.TORUS:
        r_min = float(fit.params.get("minor_radius", 0.0))
        # Octagonal/12-sided tessellated circular pipes naturally have ~3-4% minor-radius chord sagitta
        return r_min > 1e-3 and fit.rms_error <= max(cfg.rms_threshold_mm * 8.0, min(1.0, r_min * 0.045))
    max_abs_rms = max(cfg.rms_threshold_mm * 5.0, 0.35)
    if fit.rms_error > max_abs_rms:
        return False
    if fit.ptype in (PrimitiveType.CYLINDER, PrimitiveType.SPHERE):
        r = float(fit.params.get("radius", 0.0))
        if r <= 1e-3 or fit.rms_error > r * 0.03:
            return False
    return True


def _face_within_region_bbox(face: TopoDS_Shape, reg_pts: np.ndarray, margin: float) -> bool:
    """Reject degenerate/unbounded OCCT analytic faces whose bbox shoots far outside the source region."""
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib
    box = Bnd_Box()
    BRepBndLib.Add_s(face, box)
    if box.IsVoid():
        return False
    xmin, ymin, zmin, xmax, ymax, zmax = bbox_bounds(box)
    rmin = reg_pts.min(axis=0) - margin
    rmax = reg_pts.max(axis=0) + margin
    if not np.all(np.isfinite([xmin, ymin, zmin, xmax, ymax, zmax])):
        return False
    return (
        xmin >= rmin[0] and ymin >= rmin[1] and zmin >= rmin[2]
        and xmax <= rmax[0] and ymax <= rmax[1] and zmax <= rmax[2]
    )
