"""Exact Single-Face Revolved Surface Reconstructor (M2) for Mesh2STEP.

Detects 2-boundary-loop axisymmetric surfaces of revolution (e.g. bell-mouth
nozzles, curved reducers, torispherical transitions), extracts the smooth
meridional ``(h, r)`` profile, fits a ``GeomAPI_PointsToBSpline`` meridian curve,
and builds an exact ``GeomAbs_SurfaceOfRevolution`` face via
``BRepPrimAPI_MakeRevol`` (OCP 8.0 / 7.x compatible).
"""

from __future__ import annotations

import numpy as np

from OCP.Bnd import Bnd_Box
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepPrimAPI import BRepPrimAPI_MakeRevol
from OCP.GeomAPI import GeomAPI_PointsToBSpline
from OCP.ShapeFix import ShapeFix_Face
from OCP.TopAbs import TopAbs_FACE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt

try:
    from OCP.collections import Array1_gp_Pnt as _Array1OfPnt
except ImportError:
    from OCP.TColgp import TColgp_Array1OfPnt as _Array1OfPnt


def _as_face(shape):
    """OCP 8.0 / 7.x compatible TopoDS_Shape -> TopoDS_Face cast."""
    return TopoDS.Face(shape) if hasattr(TopoDS, "Face") else TopoDS.Face_s(shape)


def _to_pnt(p: np.ndarray) -> gp_Pnt:
    return gp_Pnt(float(p[0]), float(p[1]), float(p[2]))


def _to_dir(d: np.ndarray) -> gp_Dir:
    n = float(np.linalg.norm(d))
    if n < 1e-12:
        raise ValueError("Zero-length direction vector")
    return gp_Dir(float(d[0] / n), float(d[1] / n), float(d[2] / n))


def _orthonormal_axes(z_axis: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    z = z_axis / (float(np.linalg.norm(z_axis)) + 1e-12)
    ref = np.array([1.0, 0.0, 0.0]) if abs(z[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
    x = np.cross(ref, z)
    x /= float(np.linalg.norm(x)) + 1e-12
    y = np.cross(z, x)
    y /= float(np.linalg.norm(y)) + 1e-12
    return x, y, z


def _fit_3d_circle_loop(pts: np.ndarray) -> tuple[np.ndarray, np.ndarray, float] | None:
    """Fit a 3D plane + algebraic 2D circle to a closed boundary vertex loop."""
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
    if radius < 1.0:
        return None

    center_3d = mean_p + cx * e1 + cy * e2

    plane_dists = np.abs((pts - center_3d) @ normal)
    if float(np.sqrt(np.mean(plane_dists * plane_dists))) > max(0.5, radius * 0.05):
        return None

    radii = np.hypot(x - cx, y - cy)
    if float(np.std(radii)) / radius > 0.04:
        return None

    angles = np.sort(np.arctan2(y - cy, x - cx))
    gaps = np.diff(np.concatenate([angles, [angles[0] + 2.0 * np.pi]]))
    if float(np.max(gaps)) > np.deg2rad(65.0):
        return None

    return center_3d, normal, radius


def _face_bbox(face) -> tuple[np.ndarray, np.ndarray] | None:
    """Compute tight rotation-invariant 3D bounding box of an OCCT TopoDS_Face."""
    # First verify OCCT Bnd_Box is non-void and finite
    box = Bnd_Box()
    if hasattr(BRepBndLib, "Add_s"):
        BRepBndLib.Add_s(face, box)
    else:
        BRepBndLib.Add(face, box)
    if box.IsVoid():
        return None

    # Evaluate BRepAdaptor_Surface across its exact UV bounds to avoid AABB inflation on rotated surfaces
    surf = BRepAdaptor_Surface(face, True)
    u1, u2 = float(surf.FirstUParameter()), float(surf.LastUParameter())
    v1, v2 = float(surf.FirstVParameter()), float(surf.LastVParameter())
    if not np.all(np.isfinite([u1, u2, v1, v2])) or u2 <= u1 or v2 <= v1:
        return None

    us = np.linspace(u1, u2, 25)
    vs = np.linspace(v1, v2, 17)
    pts = []
    for u in us:
        for v in vs:
            p = surf.Value(float(u), float(v))
            pts.append((p.X(), p.Y(), p.Z()))
    arr = np.asarray(pts, dtype=np.float64)
    if not np.all(np.isfinite(arr)):
        return None
    return arr.min(axis=0), arr.max(axis=0)


def _bbox_matches_region(face, reg_pts: np.ndarray, r_max: float) -> bool:
    """Verify face bbox closely matches region bbox in both directions."""
    fb = _face_bbox(face)
    if fb is None:
        return False
    fmin, fmax = fb
    rmin = reg_pts.min(axis=0)
    rmax = reg_pts.max(axis=0)
    reg_diag = float(np.linalg.norm(rmax - rmin))
    margin = max(2.0, r_max * 0.15, reg_diag * 0.08)
    return bool(
        np.all(fmin >= rmin - margin)
        and np.all(fmax <= rmax + margin)
        and np.all(rmin >= fmin - margin)
        and np.all(rmax <= fmax + margin)
    )


def _group_height_rings(
    h: np.ndarray,
    r: np.ndarray,
    theta: np.ndarray,
    h_span: float,
) -> list[tuple[float, float]] | None:
    """Cluster vertices into height rings via 1D gap splitting and verify axisymmetry per ring."""
    order = np.argsort(h)
    h_s = h[order]
    r_s = r[order]
    t_s = theta[order]

    # Split into discrete rings wherever consecutive sorted heights jump by > 1.5% of span
    h_tol = max(1e-3, h_span * 0.015)
    diffs = np.diff(h_s)
    split_idx = np.where(diffs > h_tol)[0] + 1
    groups = np.split(np.arange(len(h_s)), split_idx)

    profile_hr: list[tuple[float, float]] = []
    for grp in groups:
        if len(grp) < 6:
            continue
        hb = h_s[grp]
        rb = r_s[grp]
        tb = t_s[grp]
        r_m = float(rb.mean())
        if r_m < 1e-3:
            return None
        if float(np.std(rb)) / r_m > 0.035:
            return None  # Not axisymmetric

        # Verify ring covers ~360 deg around axis (reject partial revolved strips)
        t_sorted = np.sort(tb)
        t_gaps = np.diff(np.concatenate([t_sorted, [t_sorted[0] + 2.0 * np.pi]]))
        if float(np.max(t_gaps)) > np.deg2rad(65.0):
            return None

        profile_hr.append((float(hb.mean()), r_m))

    if len(profile_hr) < 4:
        return None
    profile_hr.sort(key=lambda pair: pair[0])
    return profile_hr


def try_build_revolved_faces(
    region,
    mesh,
    refined_verts: np.ndarray,
) -> list | None:
    """Detect and reconstruct an axisymmetric surface of revolution via ``BRepPrimAPI_MakeRevol``.

    Parameters
    ----------
    region : FaceRegion
        Segmented mesh region with ``boundary_loops`` and ``face_indices``.
    mesh : MeshData
        Triangle mesh containing ``faces`` (and optionally ``face_normals``, ``face_centroids``).
    refined_verts : np.ndarray
        Refined vertex coordinates ``(N, 3)`` in mm.

    Returns
    -------
    list | None
        A list of valid ``TopoDS_Face`` (1 exact ``GeomAbs_SurfaceOfRevolution`` face
        for smooth single-span profiles) on success, or ``None``.
    """
    if len(region.boundary_loops) != 2 or len(region.face_indices) < 24:
        return None

    loop0 = np.asarray(refined_verts[region.boundary_loops[0]], dtype=np.float64)
    loop1 = np.asarray(refined_verts[region.boundary_loops[1]], dtype=np.float64)
    if len(loop0) < 8 or len(loop1) < 8:
        return None

    fit0 = _fit_3d_circle_loop(loop0)
    fit1 = _fit_3d_circle_loop(loop1)
    if fit0 is None or fit1 is None:
        return None

    c0, n0, r0 = fit0
    c1, n1, r1 = fit1

    axis_vec = c1 - c0
    axis_len = float(np.linalg.norm(axis_vec))
    if axis_len < 1.0:
        return None
    axis = axis_vec / axis_len

    # Verify both circular boundary loops are coaxial (loop planes perpendicular to axis)
    if abs(float(np.dot(n0, axis))) < 0.99 or abs(float(np.dot(n1, axis))) < 0.99:
        return None

    for lp, c, r_fit in ((loop0, c0, r0), (loop1, c1, r1)):
        rel_lp = lp - c
        h_spread = float(np.std(rel_lp @ axis))
        if h_spread > max(0.5, r_fit * 0.05):
            return None

    # Project all region vertices into cylindrical (h, r, theta) coordinates
    v_idx = np.unique(np.asarray(mesh.faces[region.face_indices], dtype=np.int64).ravel())
    pts = np.asarray(refined_verts[v_idx], dtype=np.float64)
    x_ax, y_ax, z_ax = _orthonormal_axes(axis)

    rel = pts - c0
    h = rel @ z_ax
    rx = rel @ x_ax
    ry = rel @ y_ax
    r = np.hypot(rx, ry)
    theta = np.arctan2(ry, rx)

    h_min, h_max = float(h.min()), float(h.max())
    h_span = max(h_max - h_min, 1e-6)

    profile_hr = _group_height_rings(h, r, theta, h_span)
    if profile_hr is None:
        return None

    # Snap exact endpoints from loop0 and loop1 when they coincide with profile ends
    if abs(profile_hr[0][0] - 0.0) <= max(1.0, h_span * 0.02):
        profile_hr[0] = (0.0, r0)
    if abs(profile_hr[-1][0] - axis_len) <= max(1.0, h_span * 0.02):
        profile_hr[-1] = (axis_len, r1)

    # Deduplicate near-coincident consecutive profile points
    clean_hr = [profile_hr[0]]
    for hv, rv in profile_hr[1:]:
        ph, pr = clean_hr[-1]
        if float(np.hypot(hv - ph, rv - pr)) > 1e-4:
            clean_hr.append((hv, rv))
    if len(clean_hr) < 4:
        return None

    r_max = max(rv for _, rv in clean_hr)

    # Determine outward vs inward orientation relative to mesh face normals
    outward = True
    if hasattr(mesh, "face_normals") and hasattr(mesh, "face_centroids"):
        f_normals = np.asarray(mesh.face_normals[region.face_indices], dtype=np.float64)
        f_cents = np.asarray(mesh.face_centroids[region.face_indices], dtype=np.float64)
        c_rel = f_cents - c0
        c_rad = c_rel - np.outer(c_rel @ z_ax, z_ax)
        c_rad_norm = np.maximum(np.linalg.norm(c_rad, axis=1, keepdims=True), 1e-12)
        c_rad_unit = c_rad / c_rad_norm
        if float(np.mean(np.sum(f_normals * c_rad_unit, axis=1))) < 0.0:
            outward = False

    try:
        a1 = _Array1OfPnt(1, len(clean_hr))
        for ii, (hv, rv) in enumerate(clean_hr, start=1):
            p3 = c0 + hv * z_ax + rv * x_ax
            a1.SetValue(ii, _to_pnt(p3))

        approx = GeomAPI_PointsToBSpline(a1, 2, 5)
        if not approx.IsDone():
            return None

        prof_edge = BRepBuilderAPI_MakeEdge(approx.Curve()).Edge()
        ax1 = gp_Ax1(_to_pnt(c0), _to_dir(z_ax))
        rev_maker = BRepPrimAPI_MakeRevol(prof_edge, ax1, 2.0 * np.pi)
        rev_maker.Build()
        if not rev_maker.IsDone():
            return None
        rev_shape = rev_maker.Shape()

        out_faces: list = []
        exp = TopExp_Explorer(rev_shape, TopAbs_FACE)
        while exp.More():
            f = _as_face(exp.Current())
            sff = ShapeFix_Face(f)
            sff.FixOrientation()
            sff.Perform()
            f = _as_face(sff.Face())

            if not outward:
                f.Reverse()

            if not BRepCheck_Analyzer(f).IsValid():
                return None
            if not _bbox_matches_region(f, pts, r_max):
                return None
            out_faces.append(f)
            exp.Next()

        return out_faces if out_faces else None
    except Exception:
        return None
