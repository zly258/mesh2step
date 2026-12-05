"""Analytical Torus Elbow Reconstructor (M2) for Mesh2STEP.

Detects 2-boundary-loop tubular elbows (e.g. 45-deg, 90-deg 1.5D, or coarse 4x12
short-radius elbows) and reconstructs an exact trimmed ``Geom_ToroidalSurface``
B-Rep face using OpenCASCADE (OCP 8.0 / 7.x compatible).
"""

from __future__ import annotations

import numpy as np

from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.Geom import Geom_ToroidalSurface
from OCP.ShapeFix import ShapeFix_Face
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Ax3, gp_Dir, gp_Pnt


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

    e1 = vt[0]
    e2 = vt[1]
    normal = vt[-1]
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
    if radius < 0.5:
        return None

    center_3d = mean_p + cx * e1 + cy * e2

    # Check planarity and circularity
    plane_dists = np.abs((pts - center_3d) @ normal)
    plane_rms = float(np.sqrt(np.mean(plane_dists * plane_dists)))
    if plane_rms > max(0.35, radius * 0.04):
        return None

    radii = np.hypot(x - cx, y - cy)
    rad_rms = float(np.sqrt(np.mean((radii - radius) ** 2)))
    if rad_rms > max(0.35, radius * 0.04):
        return None

    # Check full 360-deg angular coverage around circle center
    angles = np.sort(np.arctan2(y - cy, x - cx))
    gaps = np.diff(np.concatenate([angles, [angles[0] + 2.0 * np.pi]]))
    if float(np.max(gaps)) > np.deg2rad(65.0):
        return None

    return center_3d, normal, radius


def _loop_interior_direction(
    loop_vids: np.ndarray,
    tris: np.ndarray,
    refined_verts: np.ndarray,
    center: np.ndarray,
    fallback_pt: np.ndarray,
) -> np.ndarray:
    """Estimate unit direction pointing from a boundary loop into the interior of the region."""
    loop_set = set(int(v) for v in loop_vids)
    nbr_vids: set[int] = set()
    for a, b, c in tris:
        ia, ib, ic = int(a), int(b), int(c)
        in_a = ia in loop_set
        in_b = ib in loop_set
        in_c = ic in loop_set
        if in_a or in_b or in_c:
            if not in_a:
                nbr_vids.add(ia)
            if not in_b:
                nbr_vids.add(ib)
            if not in_c:
                nbr_vids.add(ic)
    if nbr_vids:
        nbr_pts = refined_verts[list(nbr_vids)]
        vec = nbr_pts.mean(axis=0) - center
        if float(np.linalg.norm(vec)) > 1e-6:
            return vec
    return fallback_pt - center


def _face_bbox(face) -> tuple[np.ndarray, np.ndarray] | None:
    """Compute tight 3D bounding box of an OCCT TopoDS_Face."""
    box = Bnd_Box()
    if hasattr(BRepBndLib, "AddOptimal_s"):
        BRepBndLib.AddOptimal_s(face, box, False, False)
    elif hasattr(BRepBndLib, "AddOptimal"):
        BRepBndLib.AddOptimal(face, box, False, False)
    elif hasattr(BRepBndLib, "Add_s"):
        BRepBndLib.Add_s(face, box)
    else:
        BRepBndLib.Add(face, box)

    if box.IsVoid():
        return None
    cmin = box.CornerMin()
    cmax = box.CornerMax()
    bmin = np.array([cmin.X(), cmin.Y(), cmin.Z()], dtype=np.float64)
    bmax = np.array([cmax.X(), cmax.Y(), cmax.Z()], dtype=np.float64)
    if not (np.all(np.isfinite(bmin)) and np.all(np.isfinite(bmax))):
        return None
    return bmin, bmax


def _bbox_matches_region(face, reg_pts: np.ndarray, r: float, R: float) -> bool:
    """Verify face bbox closely matches region bbox in both directions (no spikes or complement arc)."""
    fb = _face_bbox(face)
    if fb is None:
        return False
    fmin, fmax = fb
    rmin = reg_pts.min(axis=0)
    rmax = reg_pts.max(axis=0)
    reg_diag = float(np.linalg.norm(rmax - rmin))

    # Allow for chord-sagitta bulge on coarse tessellated elbows (e.g. 4-ring x 12-seg)
    margin = max(2.0, r * 0.20, (R + r) * 0.06, reg_diag * 0.08)

    # 1) Face must not shoot outside region bbox
    if not (np.all(fmin >= rmin - margin) and np.all(fmax <= rmax + margin)):
        return False
    # 2) Face must cover region bbox (not a collapsed sliver)
    if not (np.all(rmin >= fmin - margin) and np.all(rmax <= fmax + margin)):
        return False
    return True


def try_build_torus_elbow_faces(
    region,
    mesh,
    refined_verts: np.ndarray,
) -> list | None:
    """Detect and reconstruct a tubular elbow as a single exact trimmed ``Geom_ToroidalSurface`` face.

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
        A 1-element list ``[face]`` of a valid ``TopoDS_Face`` on success, or ``None``.
    """
    if len(region.boundary_loops) != 2 or len(region.face_indices) < 24:
        return None

    loop0_vids = np.asarray(region.boundary_loops[0], dtype=np.int64)
    loop1_vids = np.asarray(region.boundary_loops[1], dtype=np.int64)
    if len(loop0_vids) < 6 or len(loop1_vids) < 6:
        return None

    pts0 = np.asarray(refined_verts[loop0_vids], dtype=np.float64)
    pts1 = np.asarray(refined_verts[loop1_vids], dtype=np.float64)

    fit0 = _fit_3d_circle_loop(pts0)
    fit1 = _fit_3d_circle_loop(pts1)
    if fit0 is None or fit1 is None:
        return None

    c0, n0, r0 = fit0
    c1, n1, r1 = fit1

    # Similar minor radius check: |r0 - r1| / max(r0, r1) <= 0.12
    r_max = max(r0, r1)
    if r_max < 0.5 or abs(r0 - r1) / r_max > 0.12:
        return None
    r = 0.5 * (r0 + r1)

    tris = np.asarray(mesh.faces[region.face_indices], dtype=np.int64)
    v_idx = np.unique(tris.ravel())
    reg_pts = np.asarray(refined_verts[v_idx], dtype=np.float64)
    p_mid = reg_pts.mean(axis=0)

    # Orient n0 to point INTO the elbow from loop0, and n1 to point OUT OF the elbow at loop1
    # so both n0 and n1 follow the pipe centerline tangent in the 0 -> 1 flow direction.
    v_in0 = _loop_interior_direction(loop0_vids, tris, refined_verts, c0, p_mid)
    v_in1 = _loop_interior_direction(loop1_vids, tris, refined_verts, c1, p_mid)
    if float(np.dot(n0, v_in0)) < 0.0:
        n0 = -n0
    if float(np.dot(n1, -v_in1)) < 0.0:
        n1 = -n1

    # Bend angle between 15 deg and 175 deg
    cos_bend = float(np.clip(np.dot(n0, n1), -1.0, 1.0))
    bend_angle_rad = float(np.arccos(cos_bend))
    bend_angle_deg = float(np.rad2deg(bend_angle_rad))
    if bend_angle_deg < 15.0 or bend_angle_deg > 175.0:
        return None

    # Torus revolution axis = cross(n0, n1)
    axis_raw = np.cross(n0, n1)
    axis_norm = float(np.linalg.norm(axis_raw))
    if axis_norm < 1e-6:
        return None
    z_ax = axis_raw / axis_norm

    # Verify both end-ring centers lie in the same bend plane (reject skewed/helical pipes)
    if abs(float(np.dot(c1 - c0, z_ax))) > max(1.0, r * 0.15):
        return None

    # Outward radial unit vectors from torus center to c0 and c1 in the bend plane:
    # Since z_ax = (n0 x n1) / sin(bend), u0 = n0 x z_ax points from O -> c0 and u1 = n1 x z_ax points from O -> c1.
    u0 = np.cross(n0, z_ax)
    u0 /= float(np.linalg.norm(u0)) + 1e-12
    u1 = np.cross(n1, z_ax)
    u1 /= float(np.linalg.norm(u1)) + 1e-12

    # Intersect the two radial lines in the bend plane: c0 - t0 * u0 = c1 - t1 * u1
    A = np.column_stack([-u0, u1])
    b = c1 - c0
    try:
        sol, _, _, _ = np.linalg.lstsq(A, b, rcond=None)
    except np.linalg.LinAlgError:
        return None

    t0, t1 = float(sol[0]), float(sol[1])
    if t0 <= r * 1.001 or t1 <= r * 1.001:
        return None
    if abs(t0 - t1) / max(t0, t1) > 0.12:
        return None

    O0 = c0 - t0 * u0
    O1 = c1 - t1 * u1
    if float(np.linalg.norm(O0 - O1)) > max(1.0, r * 0.15):
        return None

    center = 0.5 * (O0 + O1)
    R = 0.5 * (t0 + t1)

    # Verify vertex RMS to the exact torus surface: <= max(0.35, r * 0.03)
    rel = reg_pts - center
    h_z = rel @ z_ax
    rad_xy = np.linalg.norm(rel - np.outer(h_z, z_ax), axis=1)
    dist_to_spine = np.hypot(rad_xy - R, h_z)
    rms = float(np.sqrt(np.mean((dist_to_spine - r) ** 2)))
    if rms > max(0.35, r * 0.03):
        return None

    # Build orthonormal torus frame with x_ax = u0 -> loop0 is at u = 0, loop1 is at u = bend_angle_rad
    x_ax = u0
    y_ax = np.cross(z_ax, x_ax)
    y_ax /= float(np.linalg.norm(y_ax)) + 1e-12

    # Verify vertices lie on the [0, bend_angle_rad] bend arc (not the complement)
    u_raw = np.arctan2(rel @ y_ax, rel @ x_ax)
    u_mid_expected = 0.5 * bend_angle_rad
    u_wrapped = ((u_raw - u_mid_expected + np.pi) % (2.0 * np.pi)) - np.pi + u_mid_expected
    u_tol = max(np.deg2rad(5.0), bend_angle_rad * 0.05)
    if float(u_wrapped.min()) < -u_tol or float(u_wrapped.max()) > bend_angle_rad + u_tol:
        return None

    u_min = 0.0
    u_max = bend_angle_rad

    # Determine outward vs inward orientation relative to mesh face normals
    outward = True
    if hasattr(mesh, "face_normals") and hasattr(mesh, "face_centroids"):
        f_normals = np.asarray(mesh.face_normals[region.face_indices], dtype=np.float64)
        f_cents = np.asarray(mesh.face_centroids[region.face_indices], dtype=np.float64)
        c_rel = f_cents - center
        c_hz = c_rel @ z_ax
        c_rad = c_rel - np.outer(c_hz, z_ax)
        c_rad_len = np.maximum(np.linalg.norm(c_rad, axis=1, keepdims=True), 1e-12)
        spine_pts = center + R * (c_rad / c_rad_len)
        torus_out = f_cents - spine_pts
        torus_out /= np.maximum(np.linalg.norm(torus_out, axis=1, keepdims=True), 1e-12)
        if float(np.mean(np.sum(f_normals * torus_out, axis=1))) < 0.0:
            outward = False

    try:
        ax3 = gp_Ax3(_to_pnt(center), _to_dir(z_ax), _to_dir(x_ax))
        geom_torus = Geom_ToroidalSurface(ax3, float(R), float(r))
        face = BRepBuilderAPI_MakeFace(
            geom_torus, float(u_min), float(u_max), 0.0, 2.0 * np.pi, 1e-6
        ).Face()

        sff = ShapeFix_Face(face)
        sff.FixOrientation()
        sff.Perform()
        face = _as_face(sff.Face())

        if not outward:
            face.Reverse()

        if not BRepCheck_Analyzer(face).IsValid():
            return None
        if not _bbox_matches_region(face, reg_pts, r, R):
            return None
        return [face]
    except Exception:
        return None
