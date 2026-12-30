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
    local_snap=None
    if len(mesh.faces)>=10000 and float(mesh.bbox_diag)<=30.0:
        # A global half-millimetre snap can erase a true tiny trim. Its
        # own shortest incident edge supplies a conservative geometric
        # displacement cap, even when the configured tolerance is much
        # larger than that feature.
        local_snap=np.full(len(mesh.vertices),np.inf,dtype=float)
        for k in range(3):
            aa=mesh.faces[:,k];bb=mesh.faces[:,(k+1)%3]
            length=np.linalg.norm(mesh.vertices[aa]-mesh.vertices[bb],axis=1)
            np.minimum.at(local_snap,aa,length);np.minimum.at(local_snap,bb,length)
        local_snap=np.minimum(float(cfg.rms_threshold_mm)*.25,local_snap*.1)**2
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
        cap=snap_max_sq if local_snap is None else np.minimum(snap_max_sq,local_snap[v_arr])
        ok = np.einsum("ij,ij->i", dp0, dp0) <= cap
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

    # A very thin C-shaped annulus can have all vertices on nearly the
    # same radius. Its ordered contour traverses the two arcs in opposite
    # directions; sorted angular coverage alone would seal the opening.
    ordered = np.arctan2(y - cy, x - cx)
    if not _single_ordered_winding(ordered):
        return False, np.zeros(2), 0.0
    angles = np.sort(ordered)
    gaps = np.diff(np.concatenate([angles, [angles[0] + 2.0 * np.pi]]))
    # A D-shaped rim can contain only circle-lying vertices plus one
    # un-sampled chord. Compare its largest gap to the regular angular
    # resolution rather than accepting every gap below sixty degrees.
    if not _is_full_revolution(gaps):
        return False, np.zeros(2), 0.0
    return True, np.array([cx, cy], dtype=np.float64), r


def _single_ordered_winding(angles):
    angles=np.asarray(angles,dtype=float)
    d=np.roll(angles,-1)-angles
    d=np.arctan2(np.sin(d),np.cos(d))
    winding=float(d.sum())
    if abs(abs(winding)-2*np.pi)>1e-3:
        return False
    directed=d*np.sign(winding)
    return bool(-directed[directed<0].sum()<=.12)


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


def _curve_follows_source_polyline(curve, points, tolerance=.05):
    """Reject interpolated/fitted edges that leave the observed ordered path."""
    points=np.asarray(points,dtype=float)
    if len(points)<2:return False
    a,b=points[:-1],points[1:]
    d=b-a
    length2=np.einsum("ij,ij->i",d,d)
    try:
        params=np.linspace(curve.FirstParameter(),curve.LastParameter(),max(33,min(257,len(points)*3)))
        sampled=np.asarray([curve.Value(float(p)).Coord() for p in params])
        if not np.isfinite(sampled).all():return False
        for p in sampled:
            t=np.clip(np.einsum("ij,ij->i",p-a,d)/np.maximum(length2,1e-20),0.,1.)
            if np.min(np.linalg.norm(a+d*t[:,None]-p,axis=1))>tolerance:
                return False
        return True
    except Exception:return False


def _source_obround_wire(points2d,origin,x_ax,y_ax):
    """Exact capsule/obround contour from a measured ordered planar loop."""
    q=np.asarray(points2d,float)
    if len(q)<12:return None
    edges=np.roll(q,-1,axis=0)-q;length=np.linalg.norm(edges,axis=1)
    # The two observed long straight spans define the slot axis.
    k=int(np.argmax(length));a=edges[k]/max(length[k],1e-12)
    b=np.array([-a[1],a[0]])
    p=np.c_[q@a,q@b];lo=p.min(0);hi=p.max(0);mid=(lo+hi)*.5
    r=float((hi[1]-lo[1])*.5);half=float((hi[0]-lo[0])*.5-r)
    if r<=1e-6 or half<=r*.2:return None
    rel=p-mid;nearest=np.c_[np.clip(rel[:,0],-half,half),np.zeros(len(p))]
    err=np.abs(np.linalg.norm(rel-nearest,axis=1)-r)
    tol=min(1e-5,r*.001)
    if np.max(err)>tol:return None
    if abs(abs(_signed_area_2d(q))-(4*half*r+np.pi*r*r))>max(1e-8,.015*(4*half*r+np.pi*r*r)):return None
    if np.sum((length>=half*.8)&(np.abs(edges@b)<=tol))<2:return None
    # Keep orientation of the source contour and native straight/round
    # portions; no tessellated arc or hull fill substitutes for the slot.
    def point(xx,yy):
        xy=(mid[0]+xx)*a+(mid[1]+yy)*b
        return _to_pnt(origin+xy[0]*x_ax+xy[1]*y_ax)
    nodes=[point(-half,-r),point(half,-r),point(half,r),point(-half,r)]
    arcs=[GC_MakeArcOfCircle(nodes[1],point(half+r,0),nodes[2]),
          GC_MakeArcOfCircle(nodes[3],point(-half-r,0),nodes[0])]
    if not all(c.IsDone() for c in arcs):return None
    edges=[BRepBuilderAPI_MakeEdge(nodes[0],nodes[1]).Edge(),
           BRepBuilderAPI_MakeEdge(arcs[0].Value()).Edge(),
           BRepBuilderAPI_MakeEdge(nodes[2],nodes[3]).Edge(),
           BRepBuilderAPI_MakeEdge(arcs[1].Value()).Edge()]
    wb=BRepBuilderAPI_MakeWire()
    for e in edges:wb.Add(e)
    if not wb.IsDone():return None
    w=wb.Wire()
    if _signed_area_2d(q)<0:w.Reverse()
    return w


def _try_source_obround_extrusion(region,fit,mesh):
    """Two identical measured obround end contours yield 4 native
    extruded side patches. Reject tapered/rotated/unmatched end profiles."""
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.gp import gp_Vec
    from OCP.TopAbs import TopAbs_FACE
    from ..core.occ_compat import as_face
    from ..geometry.brep_sampling import sampled_patch_matches_source
    if len(region.boundary_loops)!=2:return None
    ax=np.asarray(fit.params.get("axis"),float)
    if ax.shape!=(3,):return None
    x,y,z=_orthonormal_axes(ax);pts=[mesh.vertices[l] for l in region.boundary_loops]
    hs=[p@z for p in pts]
    if any(np.ptp(h)>1e-5 for h in hs):return None
    i,j=sorted((0,1),key=lambda k:float(np.mean(hs[k])))
    h0,h1=float(np.mean(hs[i])),float(np.mean(hs[j]))
    if h1-h0<1e-6:return None
    q=[np.c_[p@x,p@y] for p in pts]
    from scipy.spatial import cKDTree
    if max(cKDTree(q[i]).query(q[j])[0].max(),cKDTree(q[j]).query(q[i])[0].max())>1e-5:return None
    wire=_source_obround_wire(q[i],h0*z,x,y)
    if wire is None:return None
    shape=BRepPrimAPI_MakePrism(wire,gp_Vec(*map(float,(h1-h0)*z)),False,True).Shape()
    ex=TopExp_Explorer(shape,TopAbs_FACE);faces=[]
    while ex.More():faces.append(as_face(ex.Current()));ex.Next()
    if len(faces)!=4 or not all(BRepCheck_Analyzer(f).IsValid() for f in faces):return None
    if not sampled_patch_matches_source(faces,mesh.vertices,mesh.faces[region.face_indices],.003,sample_count=256):return None
    # Source bore walls point toward the profile interior.
    if not fit.params.get("outward",True):
        for fc in faces:fc.Reverse()
    return faces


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
    force_polyline: bool = False,
) -> tuple[object, float]:
    """Build an OCCT TopoDS_Wire on a plane from an oriented boundary vertex loop."""
    pts3d = refined_verts[loop_vids]
    # Project onto exact plane
    pts3d = pts3d - ((pts3d - origin) @ normal)[:, None] * normal[None, :]
    pts2d = np.column_stack([(pts3d - origin) @ x_ax, (pts3d - origin) @ y_ax])
    area_2d = _signed_area_2d(pts2d)

    if force_polyline:
        from OCP.BRepBuilderAPI import BRepBuilderAPI_MakePolygon
        poly=BRepBuilderAPI_MakePolygon()
        for pt in pts3d:poly.Add(_to_pnt(pt))
        poly.Close()
        if not poly.IsDone():raise ValueError("invalid source polygon boundary")
        return poly.Wire(),area_2d

    capsule=_source_obround_wire(pts2d,origin,x_ax,y_ax)
    if capsule is not None:return capsule,area_2d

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
                        if (float(np.max(dists)) <= min(0.15, max(0.02, r_arc * 0.005))
                            and _curve_follows_source_polyline(arc_maker.Value(),seg_pts3d)):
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
                            if approx.IsDone() and _curve_follows_source_polyline(approx.Curve(),seg_pts3d):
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
    force_polyline: bool = False,
) -> TopoDS_Shape:
    origin = fit.params["origin"]
    normal = fit.params["normal"]
    x_ax, y_ax, z_ax = _orthonormal_axes(normal)
    pln = gp_Pln(gp_Ax3(_to_pnt(origin), _to_dir(z_ax), _to_dir(x_ax)))

    built_wires = []
    for loop in region.boundary_loops:
        w, area_2d = _build_plane_wire(
            loop, refined_verts, origin, x_ax, y_ax, z_ax, vert_regions, region.region_id, fits,
            force_polyline=force_polyline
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


def _ordered_periodic_end_loop(u, v):
    """Split a source-ordered full-winding loop at the periodic seam.

    Preserve same-angle Z steps. Sorting by angle and averaging duplicates
    erases real keyways/notches. Refuse backtracking rather than inventing
    an end-plane boundary.
    """
    u = np.asarray(u, dtype=float)
    v = np.asarray(v, dtype=float)
    if len(u) < 3:
        return None
    delta = np.arctan2(np.sin(np.roll(u, -1)-u), np.cos(np.roll(u, -1)-u))
    if abs(abs(delta.sum()) - 2*np.pi) > 1e-3:
        return None
    if delta.sum() < 0:
        u, v = u[::-1], v[::-1]
        delta = np.arctan2(np.sin(np.roll(u, -1)-u), np.cos(np.roll(u, -1)-u))
    if np.any(delta < -1e-4):
        return None
    # Small numerical negative increments at axis-parallel segments are
    # collapsed to zero, not averaged across two distinct axial vertices.
    delta = np.maximum(delta, 0.0)
    unwrapped = np.r_[u[0], u[0] + np.cumsum(delta)]
    vals = np.r_[v, v[0]]
    seam = np.ceil((unwrapped[0] + 1e-10)/(2*np.pi))*2*np.pi
    # Pick the source edge crossing the seam; if the seam coincides with
    # vertical geometry, avoid degeneracy and let the caller refuse it.
    at = np.flatnonzero((unwrapped[:-1] < seam) & (unwrapped[1:] >= seam))
    if len(at) != 1:
        return None
    i = int(at[0])
    span = unwrapped[i+1] - unwrapped[i]
    if span < 1e-8:
        return None
    v_seam = float(vals[i]+(vals[i+1]-vals[i])*(seam-unwrapped[i])/span)
    raw = [(0.0, v_seam)]
    for k in list(range(i+1, len(u))) + list(range(i+1)):
        ang = float(unwrapped[k]-seam + (2*np.pi if k <= i else 0.0))
        if -1e-5 <= ang <= 2*np.pi+1e-5:
            raw.append((max(0., min(2*np.pi,ang)), float(v[k])))
    raw.append((2*np.pi, v_seam))
    # Only merge exactly level adjacent source spans. Retain axial steps.
    out = []
    for pt in raw:
        if out and np.linalg.norm(np.asarray(pt)-out[-1]) < 1e-8:
            continue
        if len(out) >= 2 and abs(pt[1]-out[-1][1]) < 1e-6 and abs(out[-1][1]-out[-2][1]) < 1e-6:
            out[-1] = pt
        else:
            out.append(pt)
    return out if len(out) >= 2 else None


def _cylinder_source_ellipse_wire(geom,uv,origin,axis,radius):
    """Recover source planar intersection runs on a cylinder as native
    circular/elliptical arcs; preserve every unresolved UV contour edge.
    A plane meeting a cylinder obliquely has a true ellipse, not a
    polyline in parameter space. All accepted arcs retain the original
    source contour and a checked native p-curve.
    """
    from OCP.Geom import Geom_Ellipse,Geom_TrimmedCurve
    from OCP.GeomProjLib import GeomProjLib
    from OCP.BRep import BRep_Builder,BRep_Tool
    from OCP.BRepLib import BRepLib
    from OCP.TopLoc import TopLoc_Location
    from OCP.gp import gp_Vec2d
    uv=np.asarray(uv,float)
    uv=np.vstack((uv,uv[0]))
    pts=np.array([geom.Value(float(u),float(v)).Coord() for u,v in uv])
    def arc_candidate(p,q):
        if len(p)<4 or np.ptp(q[:,0])>np.pi*1.5:return None
        a,m,b=p[0],p[len(p)//2],p[-1]
        n=np.cross(m-a,b-a);nn=np.linalg.norm(n)
        if nn<1e-12:return None
        n/=nn;dot=float(axis@n)
        if abs(dot)<.02:return None
        if np.max(np.abs((p-a)@n))>1e-6:return None
        c=origin+axis*(float((a-origin)@n)/dot)
        x=axis-dot*n;nx=np.linalg.norm(x)
        if nx<1e-7:x=a-c;x/=np.linalg.norm(x)
        else:x/=nx
        y=np.cross(n,x);major=radius/abs(dot)
        if major>radius*50:return None
        rel=p-c;angles=np.unwrap(np.arctan2(rel@y/radius,rel@x/major))
        d=np.diff(angles)
        if abs(angles[-1]-angles[0])>=2*np.pi-.001 or np.any(d*(angles[-1]-angles[0])<=1e-12):return None
        recon=c+major*np.cos(angles)[:,None]*x+radius*np.sin(angles)[:,None]*y
        if np.max(np.linalg.norm(recon-p,axis=1))>1e-6:return None
        mid=.5*(angles[:-1]+angles[1:])
        sample=c+major*np.cos(mid)[:,None]*x+radius*np.sin(mid)[:,None]*y
        if np.max(np.linalg.norm(sample-.5*(p[:-1]+p[1:]),axis=1))>min(.01,radius*.02):return None
        curve=Geom_Ellipse(gp_Ax2(_to_pnt(c),_to_dir(n),_to_dir(x)),major,radius)
        lo,hi=sorted((float(angles[0]),float(angles[-1])))
        return curve,lo,hi,angles[-1]<angles[0]
    def edge_from_arc(cand,q):
        curve,lo,hi,rev=cand
        curve=Geom_TrimmedCurve(curve,lo,hi,True,True)
        lo,hi=curve.FirstParameter(),curve.LastParameter()
        pc=GeomProjLib.Curve2d_s(curve,lo,hi,geom,0.,2*np.pi,float(uv[:,1].min()-1),float(uv[:,1].max()+1),1e-7)
        if pc is None:return None
        start=pc.Value(hi if rev else lo)
        shift=2*np.pi*round((q[0,0]-start.X())/(2*np.pi))
        if abs(shift)>1e-8:pc.Translate(gp_Vec2d(float(shift),0.))
        for t in np.linspace(lo,hi,19):
            z=pc.Value(float(t))
            if z.X()<-1e-6 or z.X()>2*np.pi+1e-6:return None
            if geom.Value(z.X(),z.Y()).Distance(curve.Value(float(t)))>1e-5:return None
        em=BRepBuilderAPI_MakeEdge(curve,lo,hi)
        if not em.IsDone():return None
        e=em.Edge();BRep_Builder().UpdateEdge(e,pc,geom,TopLoc_Location(),1e-7)
        BRepLib.SameParameter_s(e,1e-7,True)
        if BRep_Tool.Tolerance_s(e)>1e-4:return None
        if rev:
            from ..core.occ_compat import as_edge
            e=as_edge(e.Reversed())
        return e
    wb=BRepBuilderAPI_MakeWire();i=0;arcs=0
    while i<len(uv)-1:
        best=None;jbest=i+1
        for j in range(i+3,len(uv)):
            cand=arc_candidate(pts[i:j+1],uv[i:j+1])
            if cand is None:break
            best=cand;jbest=j
        try:edge=edge_from_arc(best,uv[i:jbest+1]) if best is not None else None
        except Exception:edge=None
        if edge is None:
            jbest=i+1;a,b=uv[i],uv[jbest];d=b-a;length=float(np.linalg.norm(d))
            if length<=1e-9:i=jbest;continue
            line=Geom2d_Line(gp_Pnt2d(*map(float,a)),gp_Dir2d(*map(float,d/length)))
            em=BRepBuilderAPI_MakeEdge(Geom2d_TrimmedCurve(line,0.,length),geom)
            if not em.IsDone():return None,0
            edge=em.Edge()
        else:arcs+=1
        wb.Add(edge)
        if not wb.IsDone():return None,0
        i=jbest
    if not wb.IsDone():return None,0
    w=wb.Wire();build_curves_3d(w)
    return w,arcs


def _build_source_ring_cylinder_face(region,fit,mesh):
    """Exact source end-ring cylinder with real oblique trim arcs.
    Decline unsupported winding arrangements; caller retains existing
    source-backed trim. No extra face or guessed cap is added.
    """
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from ..geometry.brep_sampling import sampled_patch_matches_source
    origin=np.asarray(fit.params["origin"],float);axis=np.asarray(fit.params["axis"],float);axis=axis/np.linalg.norm(axis)
    radius=float(fit.params["radius"]);x,y,z=_orthonormal_axes(axis)
    loops=[]
    for l in region.boundary_loops:
        p=mesh.vertices[l]-origin;u=np.arctan2(p@y,p@x);v=p@z
        d=np.arctan2(np.sin(np.roll(u,-1)-u),np.cos(np.roll(u,-1)-u))
        if abs(d.sum())<1e-3:winding=0
        elif abs(abs(d.sum())-2*np.pi)<1e-3:winding=1
        else:return None
        loops.append((u,v,winding))
    if not loops:return None
    winding=sum(l[2] for l in loops)
    if not (winding==2 and len(loops)==2 or winding==0 and len(loops)==1):return None
    charts=[]
    for seam in (np.arange(48)+.37)*2*np.pi/48:
        if winding==2:
            rows=[]
            for u,v,_ in loops:
                contour=_periodic_loop_with_seam(u,v,seam)
                if contour is None:break
                if np.ptp(v)<1e-6:val=float(np.mean(v));contour=[(0.,val),(2*np.pi,val)]
                rows.append(contour)
            if len(rows)!=2:continue
            rows.sort(key=lambda q:np.mean([a[1] for a in q]))
            uv=np.asarray(list(rows[0])+list(reversed(rows[1])))
        else:
            u,v,_=loops[0];us=np.mod(u-seam,2*np.pi)
            if np.max(np.abs(np.roll(us,-1)-us))>np.pi:continue
            uv=np.c_[us,v]
        if _signed_area_2d(uv)<0:uv=uv[::-1]
        xr=np.cos(seam)*x+np.sin(seam)*y
        geom=Geom_CylindricalSurface(gp_Ax3(_to_pnt(origin),_to_dir(axis),_to_dir(xr)),radius)
        # Prefer seams away from observed vertices; no synthetic cut
        # across a bounded loop is allowed.
        clearance=min(float(np.min(np.abs(np.arctan2(np.sin(u-seam),np.cos(u-seam))))) for u,_,_ in loops)
        charts.append((-clearance,geom,uv))
    for _,geom,uv in sorted(charts,key=lambda c:c[0])[:4]:
        try:
            w,arcs=_cylinder_source_ellipse_wire(geom,uv,origin,axis,radius)
            if w is None or arcs==0:continue
            mk=BRepBuilderAPI_MakeFace(geom,w,True)
            if not mk.IsDone():continue
            face=mk.Face();fix=ShapeFix_Face(face);fix.FixOrientation();fix.Perform();face=fix.Face()
            if not BRepCheck_Analyzer(face).IsValid():continue
            props=GProp_GProps();BRepGProp.SurfaceProperties_s(face,props,1e-3)
            if abs(abs(float(props.Mass()))-region.area)>max(1e-7,.025*region.area):continue
            if not sampled_patch_matches_source([face],mesh.vertices,mesh.faces[region.face_indices],.0125,sample_count=256):continue
            if not fit.params["outward"]:face.Reverse()
            return face
        except Exception:continue
    return None


def _build_cylinder_face(
    region: FaceRegion,
    fit: PrimitiveFit,
    mesh: MeshData,
    refined_verts: np.ndarray,
) -> TopoDS_Shape:
    if fit.params.get("source_end_ring_supported"):
        native=_build_source_ring_cylinder_face(region,fit,mesh)
        if native is not None:return native
    origin = fit.params["origin"]
    axis = fit.params["axis"]
    radius = fit.params["radius"]
    outward = fit.params["outward"]
    # A fixed 0.05 mm flat-end tolerance would erase an entire notch on a
    # 0.25 mm diameter hole. Tighten only small-radius cylindrical trims;
    # larger scan/engineering parts retain their established tolerance.
    flat_tol=min(.05,max(.001,radius*.01)) if radius<.5 else .05
    plateau_tol=min(.005,flat_tol*.2)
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
        loop_source_spreads = []
        loop_v_means = []
        for loop in region.boundary_loops:
            lv = (refined_verts[loop] - origin) @ z_ax
            source_v = (mesh.vertices[loop] - origin) @ z_ax
            loop_v_spreads.append(float(np.ptp(lv)))
            loop_source_spreads.append(float(np.ptp(source_v)))
            # Flatten refinement noise only when the original source loop
            # supports a planar end. A real notch fails the source test.
            loop_v_means.append(float(lv.mean()) if np.ptp(lv) <= flat_tol else float(np.median(lv)))
        if max(loop_source_spreads) <= flat_tol:
            vals_use = loop_v_means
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
        raw0, raw1 = mesh.vertices[lp0], mesh.vertices[lp1]
        v0_mean = float(((pts0 - origin) @ z_ax).mean())
        v1_mean = float(((pts1 - origin) @ z_ax).mean())
        if v0_mean > v1_mean:
            pts0, pts1 = pts1, pts0
            raw0, raw1 = raw1, raw0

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

            def _loop_uv_polyline(pts_lp: np.ndarray, raw_lp: np.ndarray, c_pl: np.ndarray, n_pl: np.ndarray, nz: float):
                rel_lp = pts_lp - origin
                v_lp = rel_lp @ z_ax
                raw_v = (raw_lp - origin) @ z_ax
                # Flatness is source evidence, not inferred by trimming
                # outliers from a genuinely stepped loop.
                if float(np.ptp(raw_v)) <= flat_tol:
                    vc = float(np.median(v_lp))
                    return [(0.0, vc), (2.0 * np.pi, vc)]
                # 2. Pure oblique planar cut (e.g. mitered pipe) -> exact analytic v(u)
                pl_rms = float(np.sqrt(np.mean(((pts_lp - c_pl) @ n_pl) ** 2)))
                if pl_rms <= flat_tol and float(np.max(np.abs((pts_lp - c_pl) @ n_pl))) <= flat_tol:
                    us_s = np.linspace(0.0, 2.0 * np.pi, 49)
                    return [(float(u), _v_at(float(u), c_pl, n_pl, nz)) for u in us_s]
                # 3. Stepped / ribbed / non-planar loop: retain source order
                # and vertical edges; never average away a true notch.
                # The source may contain exact axial plateaus but vertex
                # refinement introduces small axial oscillations at each
                # triangulated neighbor. Retain each distinct plateau;
                # use its median refined level, bounded by source evidence.
                cleaned = v_lp.copy()
                idx = np.argsort(raw_v)
                i = 0
                while i < len(idx):
                    j = i + 1
                    while j < len(idx) and raw_v[idx[j]]-raw_v[idx[i]] <= plateau_tol:
                        j += 1
                    group = idx[i:j]
                    if len(group) >= 2:
                        rv = float(np.mean(raw_v[group]))
                        cleaned[group] = np.clip(float(np.median(v_lp[group])), rv-flat_tol, rv+flat_tol)
                    i = j
                return _ordered_periodic_end_loop(np.arctan2(rel_lp @ y_ax, rel_lp @ x_ax), cleaned)

            bot_uv = _loop_uv_polyline(pts0, raw0, c_bot, n_bot, nb_z)
            top_uv = _loop_uv_polyline(pts1, raw1, c_top, n_top, nt_z)
            if bot_uv is None or top_uv is None:
                # No safe trim: the caller may preserve the actual mesh
                # patch instead of filling the missing/notched boundary.
                return None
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
            if not BRepCheck_Analyzer(f_ob).IsValid():
                return None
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
                    return None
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
                raw_v = (mesh.vertices[loop] - origin) @ z_ax
                if ang_span < np.deg2rad(250.0) or np.ptp(raw_v) > 0.05:
                    hole_loops.append((loop, lpts, lu))
                else:
                    end_v_ranges.append(float(lv.mean()))
            # Oblique ends plus holes require a distinct intersection trim;
            # do not synthesize planar caps for unsupported geometry.
            if len(end_v_ranges) != 2:
                return None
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
                    if not len(free_bins):
                        return None
                    u_seam = float(free_bins[len(free_bins) // 2]) * (2.0 * np.pi / n_bins)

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
                        # A side opening touching an end is a notch, not an
                        # interior hole. Clipping would replace its outline.
                        if (lv_r.min() <= v_min + 1e-6 or lv_r.max() >= v_max - 1e-6
                            or lu_u.min() <= 1e-6 or lu_u.max() >= 2*np.pi-1e-6):
                            return None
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

                    if added_holes == len(hole_loops) and mk_f.IsDone():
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

    # Never invent a complete untrimmed barrel when source trim loops
    # exist but could not be represented. Preserve the source facets instead.
    if is_full_revolution and region.boundary_loops:
        return None
    if not region.boundary_loops:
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
    pts = mesh.vertices[v_idx]
    rel = pts - origin
    u_vals = np.arctan2(rel @ y_ax, rel @ x_ax)
    u_sorted = np.sort(u_vals)
    u_gaps = np.diff(np.concatenate([u_sorted, [u_sorted[0] + 2.0 * np.pi]]))
    is_full_revolution = _is_full_revolution(u_gaps)

    # OCCT cone v parameter is distance along the generatrix: h = v * cos(alpha)
    cos_a = float(np.cos(half_angle))
    if is_full_revolution and len(region.boundary_loops)>=3:
        # A frustum can have genuine side cutouts or an isolated measured
        # planar source patch while still winding fully around its axis.
        # Classify boundaries by source winding, never fill or flatten an
        # inner contour. Pick a seam outside every hole, preserve ordered
        # UV backtracking, and reject touching/ambiguous domains.
        full=[];holes=[]
        for loop in region.boundary_loops:
            q=mesh.vertices[loop]-origin
            u=np.arctan2(q@y_ax,q@x_ax);v=(q@z_ax)/cos_a
            d=np.arctan2(np.sin(np.roll(u,-1)-u),np.cos(np.roll(u,-1)-u))
            winding=float(d.sum())
            if abs(abs(winding)-2*np.pi)<=1e-3:full.append((u,v))
            elif abs(winding)<=1e-3:holes.append((u,v))
            else:return None
        if len(full)!=2 or not holes:return None
        for seam in (np.arange(72)+.37)*2*np.pi/72:
            outer=[]
            for lu,lv in full:
                uv=_periodic_loop_with_seam(lu,lv,seam)
                if uv is None:break
                if np.ptp(lv)<=1e-4:
                    c=float(np.mean(lv));uv=[(0.,c),(2*np.pi,c)]
                outer.append(uv)
            if len(outer)!=2:continue
            inner=[]
            for u,v in holes:
                uu=np.unwrap(u-seam);uu-=2*np.pi*np.floor(float(uu.mean())/(2*np.pi))
                if min(uu)<=1e-6 or max(uu)>=2*np.pi-1e-6:break
                inner.append(np.c_[uu,v])
            if len(inner)!=len(holes):continue
            outer.sort(key=lambda a:np.mean([p[1] for p in a]))
            xr=np.cos(seam)*x_ax+np.sin(seam)*y_ax
            geom=Geom_ConicalSurface(gp_Ax3(_to_pnt(origin),_to_dir(z_ax),_to_dir(xr)),half_angle,ref_radius)
            radius_scale=float(np.max(np.linalg.norm(rel-(rel@z_ax)[:,None]*z_ax,axis=1)))
            face=_ordered_uv_band(geom,outer[0],outer[1],outward,
                                 metric_scale=(radius_scale,1.),holes=inner)
            if face is not None:return face
        return None
    if is_full_revolution and len(region.boundary_loops) in (1, 2):
        loop_v_means = []
        loop_v_spreads = []
        for loop in region.boundary_loops:
            lh = (mesh.vertices[loop] - origin) @ z_ax
            lv = lh / cos_a
            loop_v_spreads.append(float(lv.max() - lv.min()))
            loop_v_means.append(float(lv.mean()))
        if max(loop_v_spreads) <= (1e-4 if len(loop_v_means)==2 else .15):
            if len(loop_v_means) == 2:
                v_min, v_max = min(loop_v_means), max(loop_v_means)
            else:
                # A full cone with one boundary loop can terminate at a
                # real source apex. Numerical fitting shifts that apex by
                # microns; using the extreme projected vertex creates an
                # artificial tiny circular opening in exported STEP.
                all_v = ((pts - origin) @ z_ax) / cos_a
                v_min, v_max = float(all_v.min()), float(all_v.max())
                sin_a = float(np.sin(half_angle))
                if abs(sin_a) > 1e-8:
                    apex_v = -float(ref_radius) / sin_a
                    apex_pt = origin + z_ax * (apex_v * cos_a)
                    # Require a real interior source vertex close to the
                    # theoretical apex. Never extrapolate a truncated cone.
                    inner = np.setdiff1d(v_idx, np.asarray(region.boundary_loops[0], dtype=int))
                    limit = min(0.05, max(0.01, 2.0 * float(fit.max_error)))
                    if len(inner) and np.min(np.linalg.norm(mesh.vertices[inner] - apex_pt, axis=1)) <= limit:
                        if abs(v_min - apex_v) * abs(cos_a) <= limit and abs(loop_v_means[0] - v_max) * abs(cos_a) <= 0.15:
                            v_min, v_max = apex_v, loop_v_means[0]
                        elif abs(v_max - apex_v) * abs(cos_a) <= limit and abs(loop_v_means[0] - v_min) * abs(cos_a) <= 0.15:
                            v_min, v_max = loop_v_means[0], apex_v
            face = BRepBuilderAPI_MakeFace(geom_cone, 0.0, 2.0 * np.pi, v_min, v_max, 1e-6).Face()
            if not outward:
                face.Reverse()
            return face
        elif len(region.boundary_loops) == 2:
            # Preserve the actual winding source contours, including
            # local angular backtracking. Sorting by angle and averaging
            # distinct v values creates cutouts or bridges across a
            # real cross-trim. Same source-ordered pcurve route as torus.
            uv_loops_c=[]
            for loop in region.boundary_loops:
                lrel=mesh.vertices[loop]-origin
                uv_loops_c.append((np.arctan2(lrel@y_ax,lrel@x_ax),(lrel@z_ax)/cos_a))
            for seam in (np.arange(72)+.37)*2*np.pi/72:
                ordered=[]
                for lu,lv in uv_loops_c:
                    contour=_periodic_loop_with_seam(lu,lv,seam)
                    if contour is None:break
                    if np.ptp(lv)<=1e-4:
                        vc=float(np.mean(lv));contour=[(0.,vc),(2*np.pi,vc)]
                    ordered.append(contour)
                if len(ordered)!=2:continue
                ordered.sort(key=lambda q:np.mean([a[1] for a in q]))
                xr=np.cos(seam)*x_ax+np.sin(seam)*y_ax
                geom=Geom_ConicalSurface(gp_Ax3(_to_pnt(origin),_to_dir(z_ax),_to_dir(xr)),half_angle,ref_radius)
                face=_ordered_uv_band(geom,ordered[0],ordered[1],outward)
                if face is not None:return face
            return None

    return _build_uv_trimmed_face(
        geom_cone, region, refined_verts, origin, x_ax, y_ax, z_ax, outward, is_cone=True, cos_alpha=cos_a
    )


def _source_uv_trim_vertices(uv, radius_scale, tolerance=1e-5):
    """Closed trim vertices; simplify only within a physical UV bound.

    On a cylinder or cone, radius_scale bounds the circumferential
    metric while the axial/generatrix coordinate is already in mm.
    A tiny fixed chord bound is not a delivery tolerance relaxation.
    """
    points=np.asarray(uv,dtype=float)
    closed=np.vstack((points,points[0]))
    if not np.isfinite(radius_scale) or radius_scale<=0:return closed
    simplified=_simplify_ordered_uv_polyline(closed,(radius_scale,1.),tolerance)
    if len(simplified)<4:return closed
    return simplified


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
        # A local turn-angle threshold is not a length/error bound:
        # hundreds of individually shallow turns can approximate a
        # curved intersection with a chord displaced by many tolerances.
        # Use a closed, ordered polyline and physically scaled UV
        # distance. Keep true axial/circumferential collinearity exact.
        rel_all=refined_verts[np.unique(np.concatenate(region.boundary_loops))]-origin
        radius_scale=float(np.max(np.hypot(rel_all@x_ax,rel_all@y_ax)))
        trimmed=_source_uv_trim_vertices(uv,radius_scale)
        wb = BRepBuilderAPI_MakeWire()
        for a,b in zip(trimmed[:-1],trimmed[1:]):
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


def _periodic_loop_with_seam(u, v, seam):
    """Unwrap a full-winding source loop while retaining local backtracking.

    Require precisely one transverse crossing of the selected seam. A
    different seam may succeed; no sorting or averaging of the contour.
    """
    u=np.asarray(u,float);v=np.asarray(v,float)
    if len(u)<3:return None
    delta=np.arctan2(np.sin(np.roll(u,-1)-u),np.cos(np.roll(u,-1)-u))
    winding=float(delta.sum())
    if abs(abs(winding)-2*np.pi)>1e-3:return None
    if winding<0:
        u,v=u[::-1],v[::-1]
        delta=np.arctan2(np.sin(np.roll(u,-1)-u),np.cos(np.roll(u,-1)-u))
    unwrapped=np.r_[u[0]-seam,u[0]-seam+np.cumsum(delta)]
    if np.any(np.abs((unwrapped/(2*np.pi))-np.round(unwrapped/(2*np.pi)))<1e-9):
        return None
    crossing=[]
    for i,(a,b) in enumerate(zip(unwrapped[:-1],unwrapped[1:])):
        lo,hi=sorted((a,b))
        for k in range(int(np.floor(lo/(2*np.pi)))+1,int(np.floor(hi/(2*np.pi)))+1):
            level=k*2*np.pi
            crossing.append((i,level,(level-a)/(b-a)))
    if len(crossing)!=1:return None
    i,level,t=crossing[0]
    if delta[i]<=0:return None
    v_at=float(v[i]+t*(v[(i+1)%len(v)]-v[i]))
    result=[(0.,v_at)]
    for j in list(range(i+1,len(v)))+list(range(i+1)):
        ang=float(unwrapped[j]-level+(2*np.pi if j<=i else 0.))
        if ang< -1e-7 or ang>2*np.pi+1e-7:return None
        result.append((min(max(ang,0.),2*np.pi),float(v[j])))
    result.append((2*np.pi,v_at))
    return result


def _simplify_ordered_uv_polyline(uv,metric_scale,tolerance=1e-5):
    """Remove redundant p-curve vertices only within a physical error bound.

    For a torus, scaling U by R+r and V by r upper-bounds the physical
    displacement along its parameter map. Keep endpoints and source
    backtracking unless all intermediate samples stay within the explicit
    tiny tolerance of the replacement segment.
    """
    q=np.asarray(uv,dtype=float)
    if len(q)<=2:return q
    p=q*np.asarray(metric_scale,dtype=float)
    keep={0,len(q)-1}
    pending=[(0,len(q)-1)]
    while pending:
        start,end=pending.pop()
        if end-start<=1:continue
        a,b=p[start],p[end];d=b-a;dd=float(d@d)
        if dd<=1e-24:
            dist=np.linalg.norm(p[start+1:end]-a,axis=1)
        else:
            sub=p[start+1:end]-a
            t=np.clip((sub@d)/dd,0.,1.)
            dist=np.linalg.norm(sub-t[:,None]*d,axis=1)
        j=int(np.argmax(dist))
        if float(dist[j])>tolerance:
            k=start+1+j;keep.add(k);pending.extend([(start,k),(k,end)])
    return q[sorted(keep)]


def _ordered_uv_band(geom, bottom, top, outward, metric_scale=None, holes=()):
    """Build a periodic UV patch with all original ordered contours."""
    if metric_scale is not None:
        bottom=_simplify_ordered_uv_polyline(bottom,metric_scale)
        top=_simplify_ordered_uv_polyline(top,metric_scale)
    uv=list(bottom)+list(reversed(top))
    try:
        wb=BRepBuilderAPI_MakeWire()
        for i,(u0,v0) in enumerate(uv):
            u1,v1=uv[(i+1)%len(uv)]
            du,dv=u1-u0,v1-v0;length=float(np.hypot(du,dv))
            if length<=1e-8:continue
            curve=Geom2d_Line(gp_Pnt2d(u0,v0),gp_Dir2d(du/length,dv/length))
            wb.Add(BRepBuilderAPI_MakeEdge(Geom2d_TrimmedCurve(curve,0.,length),geom).Edge())
        if not wb.IsDone():return None
        w=wb.Wire();build_curves_3d(w)
        mk=BRepBuilderAPI_MakeFace(geom,w,True)
        if holes:
            from shapely.geometry import Polygon
            domain=Polygon(uv,[np.asarray(h,float) for h in holes])
            outer_domain=Polygon(uv)
            if not domain.is_valid or domain.is_empty or not outer_domain.is_valid:return None
            for contour in holes:
                h=np.asarray(contour,float)
                if len(h)<3 or not outer_domain.contains(Polygon(h)):return None
                if _signed_area_2d(h)>0:h=h[::-1]
                iw=BRepBuilderAPI_MakeWire()
                for a,b in zip(h,np.roll(h,-1,axis=0)):
                    du,dv=b-a;length=float(np.hypot(du,dv))
                    if length<=1e-8:continue
                    curve=Geom2d_Line(gp_Pnt2d(*map(float,a)),gp_Dir2d(float(du/length),float(dv/length)))
                    e=BRepBuilderAPI_MakeEdge(Geom2d_TrimmedCurve(curve,0.,length),geom)
                    if not e.IsDone():return None
                    iw.Add(e.Edge())
                if not iw.IsDone():return None
                inner=iw.Wire();build_curves_3d(inner);mk.Add(inner)
        if not mk.IsDone():return None
        face=mk.Face();fx=ShapeFix_Face(face);fx.FixOrientation();fx.Perform();face=fx.Face()
        if not BRepCheck_Analyzer(face).IsValid():return None
        if holes:
            from OCP.TopAbs import TopAbs_WIRE
            ex=TopExp_Explorer(face,TopAbs_WIRE);count=0
            while ex.More():count+=1;ex.Next()
            if count!=len(holes)+1:return None
        if not outward:face.Reverse()
        return face
    except Exception:
        return None


def _spherical_source_arc_wire(geom, uv, center, radius):
    """Preserve source-derived circular arcs on a spherical trim.

    A straight UV chord is not a plane/sphere intersection on an oblique
    chart and can overshoot a physical trim plane. Recover ordered
    co-circular runs using the actual source points; remaining individual
    edges follow the radial projection of their source chord, with a
    bounded source sag. Keep native circles and real p-curves.
    """
    from OCP.GeomProjLib import GeomProjLib
    from OCP.BRep import BRep_Builder,BRep_Tool
    from OCP.TopLoc import TopLoc_Location
    from OCP.BRepLib import BRepLib
    from OCP.gp import gp_Vec2d
    uv=np.asarray(uv,float)
    pts=np.array([geom.Value(float(u),float(v)).Coord() for u,v in uv])
    if len(pts)<3:return None
    prev=pts-np.roll(pts,1,axis=0);nxt=np.roll(pts,-1,axis=0)-pts
    dots=np.sum(prev*nxt,axis=1)/np.maximum(np.linalg.norm(prev,axis=1)*np.linalg.norm(nxt,axis=1),1e-20)
    start=int(np.argmin(dots))
    pts=np.roll(pts,-start,axis=0);uv=np.roll(uv,-start,axis=0)
    pts=np.vstack((pts,pts[0]));uv=np.vstack((uv,uv[0]))
    def arc_candidate(p):
        if len(p)<4:return None
        a,m,b=p[0],p[len(p)//2],p[-1]
        normal=np.cross(m-a,b-a);nn=np.linalg.norm(normal)
        if nn<1e-10:return None
        normal/=nn
        h=float((a-center)@normal)
        c=center+h*normal;r=float(np.sqrt(max(0.,radius*radius-h*h)))
        rel=p-c
        if (r<=1e-8 or np.max(np.abs(rel@normal))>1e-4
                or np.max(np.abs(np.linalg.norm(rel,axis=1)-r))>1e-4):return None
        x=rel[0]/np.linalg.norm(rel[0]);y=np.cross(normal,x)
        angles=np.arctan2(rel@y,rel@x)
        d=np.arctan2(np.sin(np.diff(angles)),np.cos(np.diff(angles)))
        if abs(d.sum())>2*np.pi-.001 or np.any(d*d.sum()<=1e-10):return None
        if r*(1.-np.cos(np.max(np.abs(d))/2.))>.02:return None
        arc=GC_MakeArcOfCircle(_to_pnt(a),_to_pnt(m),_to_pnt(b))
        return arc.Value() if arc.IsDone() else None
    def projected_edge(curve, expected):
        first,last=curve.FirstParameter(),curve.LastParameter()
        pc=GeomProjLib.Curve2d_s(curve,first,last,geom,0.,2*np.pi,-np.pi/2,np.pi/2,1e-7)
        if pc is None:return None
        p=pc.Value(first);shift=2*np.pi*round((expected[0]-p.X())/(2*np.pi))
        if abs(shift)>1e-8:pc.Translate(gp_Vec2d(float(shift),0.))
        for t in np.linspace(first,last,17):
            q=pc.Value(float(t))
            if q.X()<-1e-6 or q.X()>2*np.pi+1e-6:return None
            if geom.Value(q.X(),q.Y()).Distance(curve.Value(float(t)))>1e-5:return None
        maker=BRepBuilderAPI_MakeEdge(curve,first,last)
        if not maker.IsDone():return None
        edge=maker.Edge();BRep_Builder().UpdateEdge(edge,pc,geom,TopLoc_Location(),1e-7)
        BRepLib.SameParameter_s(edge,1e-7,True)
        if BRep_Tool.Tolerance_s(edge)>1e-4:return None
        return edge
    # For a complete measured circle, construct two source-supported
    # arcs rather than a nearly full arc plus an erroneous geodesic sliver.
    mid=(len(pts)-1)//2
    if mid>=3 and len(pts)-mid>=4:
        c1,c2=arc_candidate(pts[:mid+1]),arc_candidate(pts[mid:])
        if c1 is not None and c2 is not None:
            # Both halves may be independent arcs; only accept the special
            # path if their defining planes actually coincide.
            q=pts[:-1]-pts[:-1].mean(0)
            _,_,vt=np.linalg.svd(q,full_matrices=False)
            if np.max(np.abs(q@vt[-1]))<=1e-4:
                e1,e2=projected_edge(c1,uv[0]),projected_edge(c2,uv[mid])
                if e1 is not None and e2 is not None:
                    w=BRepBuilderAPI_MakeWire();w.Add(e1);w.Add(e2)
                    if w.IsDone():return w.Wire()
    wb=BRepBuilderAPI_MakeWire();i=0
    while i<len(pts)-1:
        best=None;jbest=i+1
        for j in range(i+3,len(pts)):
            curve=arc_candidate(pts[i:j+1])
            if curve is None:break
            best=curve;jbest=j
        edge=projected_edge(best,uv[i]) if best is not None else None
        if edge is None:
            jbest=i+1;a,b=pts[i],pts[jbest]
            m=(a+b)*.5;v=m-center;d=np.linalg.norm(v)
            if d<=1e-8 or radius-d>.02:return None
            mid=center+v*(radius/d)
            arc=GC_MakeArcOfCircle(_to_pnt(a),_to_pnt(mid),_to_pnt(b))
            if not arc.IsDone():return None
            edge=projected_edge(arc.Value(),uv[i])
        if edge is None:return None
        wb.Add(edge)
        if not wb.IsDone():return None
        i=jbest
    return wb.Wire() if wb.IsDone() else None


def _build_spherical_latitude_band(region, fit, mesh):
    """A spherical band with source-supported circular and noncircular holes.

    Use true spherical latitude curves at the two parallel circular
    boundaries. Planar circular holes are the exact intersection with a
    one-sided coaxial cylinder, not polygon-approximated p-curves. Retain
    any other source contour in a chart whose seam avoids that contour.
    Independently reject a patch whose area, geometry, or trim topology
    does not agree with its source.
    """
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_FACE,TopAbs_WIRE
    from ..core.occ_compat import as_face
    from ..geometry.brep_sampling import sampled_patch_matches_source
    center=np.asarray(fit.params["center"],float)
    radius=float(fit.params["radius"])
    raw=[mesh.vertices[l]-center for l in region.boundary_loops]
    rings=[]
    for p in raw:
        circle=None
        if len(p)>=8:
            q=p-p.mean(0);_,_,vt=np.linalg.svd(q,full_matrices=False);normal=vt[-1]
            h=float(np.mean(p@normal))
            if h<0:normal=-normal;h=-h
            r=float(np.sqrt(max(0.,radius*radius-h*h)))
            rel=p-h*normal
            if (r>1e-6 and np.max(np.abs(p@normal-h))<=1e-4
                    and np.max(np.abs(np.linalg.norm(rel,axis=1)-r))<=1e-4):
                x,y,_=_orthonormal_axes(normal)
                u=np.arctan2(rel@y,rel@x)
                d=np.arctan2(np.sin(np.roll(u,-1)-u),np.cos(np.roll(u,-1)-u))
                if (abs(abs(float(d.sum()))-2*np.pi)<1e-3
                        and np.min(d*d.sum())>1e-9
                        and r*(1.-np.cos(np.max(np.abs(d))/2.))<=.02):
                    circle=(normal,h,r)
        rings.append(circle)
    # The largest observed parallel rings usually bound the useful band.
    # Try alternatives only when independently supported.
    pairs=[]
    for i,a in enumerate(rings):
        if a is None:continue
        for j in range(i+1,len(rings)):
            b=rings[j]
            if b is not None and abs(a[0]@b[0])>1.-1e-8:
                pairs.append((-(a[2]+b[2]),i,j))
    for _,i,j in sorted(pairs):
        axis=rings[i][0]
        lat=[np.arcsin(np.clip(np.mean(raw[k]@axis)/radius,-1,1)) for k in (i,j)]
        lo,hi=sorted(lat)
        if hi-lo<1e-5:continue
        x,y,z=_orthonormal_axes(axis)
        remaining=[k for k in range(len(raw)) if k not in (i,j)]
        general=[k for k in remaining if rings[k] is None]
        chart=[]
        for seam in (np.arange(72)+.37)*2*np.pi/72:
            holes=[];clearances=[]
            for k in remaining:
                pts=raw[k]
                u=np.mod(np.arctan2(pts@y,pts@x)-seam,2*np.pi)
                v=np.arcsin(np.clip(pts@z/np.linalg.norm(pts,axis=1),-1,1))
                if (np.max(np.abs(np.roll(u,-1)-u))>np.pi
                        or np.min(u)<1e-7 or np.max(u)>2*np.pi-1e-7
                        or np.min(v)<=lo+1e-8 or np.max(v)>=hi-1e-8):
                    break
                h=np.c_[u,v]
                if abs(_signed_area_2d(h))<1e-9:break
                clearances.append(min(float(u.min()),float(2*np.pi-u.max())))
                if k in general:holes.append(h)
            else:
                clearance=min(clearances,default=1.)
                chart.append((-clearance,seam,holes))
        for _,seam,holes in sorted(chart,key=lambda c:c[:2])[:2]:
            try:
                xr=np.cos(seam)*x+np.sin(seam)*y
                geom=Geom_SphericalSurface(gp_Ax3(_to_pnt(center),_to_dir(z),_to_dir(xr)),radius)
                base=BRepBuilderAPI_MakeFace(geom,0.,2*np.pi,float(lo),float(hi),1e-7).Face()
                mk=BRepBuilderAPI_MakeFace(base)
                for uv in holes:
                    if _signed_area_2d(uv)>0:uv=uv[::-1]
                    w=_spherical_source_arc_wire(geom,uv,center,radius)
                    if w is None:break
                    mk.Add(w)
                else:
                    if holes and not mk.IsDone():continue
                    shape=mk.Face() if holes else base
                    # Each circular cap is removed from just inside its
                    # measured ring plane, without cutting the opposite bore.
                    for k in remaining:
                        if rings[k] is None:continue
                        normal,h,r=rings[k]
                        start=center+(h-min(.1,.01*r))*normal
                        tool=BRepPrimAPI_MakeCylinder(gp_Ax2(_to_pnt(start),_to_dir(normal)),r,2*radius).Solid()
                        cut=BRepAlgoAPI_Cut(shape,tool);cut.Build()
                        if not cut.IsDone():break
                        shape=cut.Shape()
                    else:
                        ex=TopExp_Explorer(shape,TopAbs_FACE);faces=[]
                        while ex.More():faces.append(as_face(ex.Current()));ex.Next()
                        if len(faces)!=1:continue
                        face=faces[0]
                        if not BRepCheck_Analyzer(face).IsValid():continue
                        ex=TopExp_Explorer(face,TopAbs_WIRE);n=0
                        while ex.More():n+=1;ex.Next()
                        if n!=len(remaining)+1:continue
                        props=GProp_GProps();BRepGProp.SurfaceProperties_s(face,props,1e-3)
                        if abs(float(props.Mass())-region.area)>max(.002,.015*region.area):continue
                        if not sampled_patch_matches_source([face],mesh.vertices,mesh.faces[region.face_indices],.025,sample_count=384):continue
                        if not fit.params["outward"]:face.Reverse()
                        return face
            except Exception:
                continue
    return None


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

    pts=mesh.vertices[np.unique(mesh.faces[region.face_indices].ravel())]
    cap_vec=pts.mean(axis=0)-center
    cap_norm=float(np.linalg.norm(cap_vec))
    pole=cap_vec/cap_norm if cap_norm>1e-6 else np.array([0.,0.,1.])
    # A planar circular source boundary is stronger evidence of the
    # spherical band axis than the centroid of a deeply notched patch.
    for loop in region.boundary_loops:
        if len(loop)<8:continue
        p=mesh.vertices[loop];mean=p.mean(axis=0)
        _,_,vt=np.linalg.svd(p-mean,full_matrices=False)
        normal=vt[-1]
        if np.max(np.abs((p-mean)@normal))<=.005:
            pole=normal if np.dot(normal,pole)>=0 else -normal
            break
    x,y,z=_orthonormal_axes(pole)
    def to_uv(p):
        rel=p-center;norm=np.maximum(np.linalg.norm(rel,axis=1),1e-12)
        return np.arctan2(rel@y,rel@x),np.arcsin(np.clip(rel@z/norm,-1.,1.))
    u,v=to_uv(pts)
    if len(region.boundary_loops)==2:
        loops=[to_uv(mesh.vertices[l]) for l in region.boundary_loops]
        for seam in (np.arange(72)+.37)*2*np.pi/72:
            ordered=[]
            for lu,lv in loops:
                contour=_periodic_loop_with_seam(lu,lv,seam)
                if contour is None:break
                # True latitude rings may be reduced to one exact edge.
                if np.ptp(lv)*radius<=1e-4:
                    vc=float(np.mean(lv));contour=[(0.,vc),(2*np.pi,vc)]
                ordered.append(contour)
            if len(ordered)!=2:continue
            ordered.sort(key=lambda q:np.mean([a[1] for a in q]))
            xr=np.cos(seam)*x+np.sin(seam)*y
            geom=Geom_SphericalSurface(gp_Ax3(_to_pnt(center),_to_dir(z),_to_dir(xr)),radius)
            face=_ordered_uv_band(geom,ordered[0],ordered[1],outward)
            if face is not None:return face
        # No safe pair of source contours: do not inflate an untrimmed
        # spherical band after a notch/seam trim failure.
        return None
    if len(region.boundary_loops)>2:
        return _build_spherical_latitude_band(region,fit,mesh)
    if len(region.boundary_loops)!=1:return None
    lu,lv=to_uv(mesh.vertices[region.boundary_loops[0]])
    delta=np.arctan2(np.sin(np.roll(lu,-1)-lu),np.cos(np.roll(lu,-1)-lu))
    if abs(abs(delta.sum())-2*np.pi)<1e-3 and np.ptp(lv)*radius<=.005:
        # A complete circular cap reaches a pole in the source.
        vc=float(np.mean(lv))
        # A tessellation often ends with a small triangle fan near its
        # mathematical pole rather than an explicit pole vertex. Confirm
        # the full cap by source area and bounded angular gap.
        if v.max()>=np.pi/2-.08:
            bot,top=vc,np.pi/2
        elif v.min()<=-np.pi/2+.08:
            bot,top=-np.pi/2,vc
        else:return None
        expected=2*np.pi*radius**2*(np.sin(top)-np.sin(bot))
        if expected<=0 or abs(expected-region.area)>max(.01,.03*region.area):
            return None
        geom=Geom_SphericalSurface(gp_Ax3(_to_pnt(center),_to_dir(z),_to_dir(x)),radius)
        face=BRepBuilderAPI_MakeFace(geom,0.,2*np.pi,bot,top,1e-6).Face()
        if not outward:face.Reverse()
        return face
    # Partial simply connected spherical patch. Choose a parameter pole
    # away from the patch and avoid converting it to a full cap.
    if cap_norm<=1e-6:return None
    x0,_,_= _orthonormal_axes(cap_vec/cap_norm)
    x,y,z=_orthonormal_axes(x0)
    lu,lv=to_uv(mesh.vertices[region.boundary_loops[0]])
    delta=np.arctan2(np.sin(np.roll(lu,-1)-lu),np.cos(np.roll(lu,-1)-lu))
    if abs(delta.sum())>1e-3 or np.max(np.abs(lv))>np.pi/2-.02:return None
    uv=np.c_[np.unwrap(lu),lv]
    if _signed_area_2d(uv)<0:uv=uv[::-1]
    geom=Geom_SphericalSurface(gp_Ax3(_to_pnt(center),_to_dir(z),_to_dir(x)),radius)
    try:
        wb=BRepBuilderAPI_MakeWire()
        for a,b in zip(uv,np.roll(uv,-1,axis=0)):
            d=b-a;length=float(np.linalg.norm(d))
            if length<=1e-8:continue
            curve=Geom2d_Line(gp_Pnt2d(*map(float,a)),gp_Dir2d(*map(float,d/length)))
            wb.Add(BRepBuilderAPI_MakeEdge(Geom2d_TrimmedCurve(curve,0.,length),geom).Edge())
        if not wb.IsDone():return None
        wire=wb.Wire();build_curves_3d(wire)
        mk=BRepBuilderAPI_MakeFace(geom,wire,True)
        if not mk.IsDone():return None
        face=mk.Face()
        if not BRepCheck_Analyzer(face).IsValid():return None
        if not outward:face.Reverse()
        return face
    except Exception:return None



def _build_torus_band_with_holes(center, axis_x, axis_y, axis_z, R, r,
                                loops, vs, vw, region_area, outward):
    """Recover a U-periodic toroidal band with interior source trim loops.

    Two outer loops must wind once in U and not in V; holes must wind in
    neither parameter. Try a seam clear of all holes, retain each source
    contour in UV, and require OCCT validity and source area agreement.
    No missing hole, untrimmed torus, or self-intersecting spindle branch
    may substitute for a failed reconstruction.
    """
    if R<=r or vw<=1e-8 or vw>=2*np.pi-1e-5:
        return None
    bands=[];holes=[]
    for u,v in loops:
        du=np.arctan2(np.sin(np.roll(u,-1)-u),np.cos(np.roll(u,-1)-u))
        dv=np.arctan2(np.sin(np.roll(v,-1)-v),np.cos(np.roll(v,-1)-v))
        v=vs+np.mod(v-vs,2*np.pi)
        v=np.where(v>vs+2*np.pi-1e-6,vs,v)
        if np.ptp(v)>vw+1e-5 or abs(dv.sum())>1e-3:
            return None
        if abs(abs(du.sum())-2*np.pi)<1e-3:
            bands.append((u,v))
        elif abs(du.sum())<1e-3:
            holes.append((u,v))
        else:
            return None
    if len(bands)!=2 or not holes:
        return None

    def wire(geom,uv,ccw):
        uv=np.asarray(uv,dtype=float)
        area=_signed_area_2d(uv)
        if abs(area)<1e-10:return None
        if (area>0)!=ccw:uv=uv[::-1]
        wb=BRepBuilderAPI_MakeWire()
        for a,b in zip(uv,np.roll(uv,-1,axis=0)):
            d=b-a;length=float(np.linalg.norm(d))
            if length<1e-9:continue
            curve=Geom2d_Line(gp_Pnt2d(*map(float,a)),gp_Dir2d(*map(float,d/length)))
            maker=BRepBuilderAPI_MakeEdge(Geom2d_TrimmedCurve(curve,0.,length),geom)
            if not maker.IsDone():return None
            wb.Add(maker.Edge())
        if not wb.IsDone():return None
        out=wb.Wire();build_curves_3d(out)
        return out

    for seam in (np.arange(72)+.37)*2*np.pi/72:
        inner=[]
        for u,v in holes:
            us=np.mod(u-seam,2*np.pi)
            if np.any(np.abs(np.roll(us,-1)-us)>np.pi) or np.min(us)<1e-7 or np.max(us)>2*np.pi-1e-7:
                break
            inner.append(np.c_[us,v])
        if len(inner)!=len(holes):continue
        outer=[]
        for u,v in bands:
            contour=_periodic_loop_with_seam(u,v,seam)
            if contour is None:break
            if np.ptp(v)*r<=1e-6:
                val=float(np.mean(v));contour=[(0.,val),(2*np.pi,val)]
            outer.append(contour)
        if len(outer)!=2:continue
        outer.sort(key=lambda q:np.mean([p[1] for p in q]))
        uv=np.asarray(list(outer[0])+list(reversed(outer[1])))
        try:
            xr=np.cos(seam)*axis_x+np.sin(seam)*axis_y
            geom=Geom_ToroidalSurface(gp_Ax3(_to_pnt(center),_to_dir(axis_z),_to_dir(xr)),R,r)
            outer_wire=wire(geom,uv,True)
            if outer_wire is None:continue
            mk=BRepBuilderAPI_MakeFace(geom,outer_wire,True)
            all_ok=True
            for hole in inner:
                hw=wire(geom,hole,False)
                if hw is None:
                    all_ok=False;break
                mk.Add(hw)
            if not all_ok or not mk.IsDone():continue
            face=mk.Face()
            fx=ShapeFix_Face(face);fx.FixOrientation();fx.Perform();face=fx.Face()
            if not BRepCheck_Analyzer(face).IsValid():continue
            # The fixer may delete invalid wires. Every source hole must
            # remain represented in the native face.
            from OCP.TopAbs import TopAbs_WIRE
            exp=TopExp_Explorer(face,TopAbs_WIRE);num=0
            while exp.More():num+=1;exp.Next()
            if num!=len(holes)+1:continue
            from OCP.BRepGProp import BRepGProp
            from OCP.GProp import GProp_GProps
            props=GProp_GProps();BRepGProp.SurfaceProperties_s(face,props)
            area=abs(float(props.Mass()))
            if abs(area-region_area)>max(.002,.025*region_area):
                continue
            if not outward:face.Reverse()
            return face
        except Exception:
            continue
    return None


def _build_torus_bounded_multiwire(geom, raw_uv, loops, verts, us, vs, uw, vw,
                                  region_area, outward):
    """Bounded toroidal chart with one outer loop and zero or more inner loops."""
    contour=[]
    for loop in loops:
        u,v=raw_uv(verts[loop])
        u=np.mod(u-us,2*np.pi)
        v=np.mod(v-vs,2*np.pi)
        u=np.where(u>2*np.pi-1e-6,0.,u)
        v=np.where(v>2*np.pi-1e-6,0.,v)
        uv=np.c_[u,v+vs]
        if np.any(np.abs(np.roll(uv,-1,axis=0)-uv)>np.pi):
            return None
        if np.max(u)>uw+1e-5 or np.max(v)>vw+1e-5:
            return None
        area=_signed_area_2d(uv)
        if abs(area)<1e-10:return None
        contour.append((uv,area))
    if not contour:return None
    contour.sort(key=lambda x:abs(x[1]),reverse=True)
    if abs(contour[0][1])<=sum(abs(x[1]) for x in contour[1:]):
        return None

    def make(uv,area,ccw):
        if (area>0)!=ccw:uv=uv[::-1]
        wire=BRepBuilderAPI_MakeWire()
        for a,b in zip(uv,np.roll(uv,-1,axis=0)):
            d=b-a;length=float(np.linalg.norm(d))
            if length<1e-9:continue
            curve=Geom2d_Line(gp_Pnt2d(*map(float,a)),gp_Dir2d(*map(float,d/length)))
            edge=BRepBuilderAPI_MakeEdge(Geom2d_TrimmedCurve(curve,0.,length),geom)
            if not edge.IsDone():return None
            wire.Add(edge.Edge())
        if not wire.IsDone():return None
        out=wire.Wire();build_curves_3d(out)
        return out
    try:
        outer=make(*contour[0],True)
        if outer is None:return None
        maker=BRepBuilderAPI_MakeFace(geom,outer,True)
        for u,a in contour[1:]:
            w=make(u,a,False)
            if w is None:return None
            maker.Add(w)
        if not maker.IsDone():return None
        face=maker.Face()
        fx=ShapeFix_Face(face);fx.FixOrientation();fx.Perform();face=fx.Face()
        if not BRepCheck_Analyzer(face).IsValid():return None
        from OCP.TopAbs import TopAbs_WIRE
        exp=TopExp_Explorer(face,TopAbs_WIRE);n=0
        while exp.More():n+=1;exp.Next()
        if n!=len(contour):return None
        from OCP.BRepGProp import BRepGProp
        from OCP.GProp import GProp_GProps
        props=GProp_GProps();BRepGProp.SurfaceProperties_s(face,props)
        if abs(abs(props.Mass())-region_area)>max(1e-6,.035*region_area):return None
        if not outward:face.Reverse()
        return face
    except Exception:return None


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
        if R <= r:
            return None
        face = BRepBuilderAPI_MakeFace(
            geom_torus, 0.0, 2.0 * np.pi, 0.0, 2.0 * np.pi, 1e-6
        ).Face()
        if not outward:
            face.Reverse()
        return face

    # A toroidal fillet is generally partial in *both* periodic
    # parameters. Old code only trimmed U and expanded every fillet to a
    # full V tube. Use source loops to recover the true toroidal patch.
    pts = mesh.vertices[np.unique(mesh.faces[region.face_indices].ravel())]

    def raw_uv(points):
        rel=points-center
        x,y,h=rel@x_ax,rel@y_ax,rel@z_ax
        return np.arctan2(y,x),np.arctan2(h,np.hypot(x,y)-R)

    def interval(values):
        angle=np.sort(np.mod(values,2*np.pi))
        gaps=np.diff(np.r_[angle,angle[0]+2*np.pi])
        k=int(np.argmax(gaps))
        start=float(angle[(k+1)%len(angle)])
        return start,2*np.pi-float(gaps[k]),_is_full_revolution(gaps)

    u_raw,v_raw=raw_uv(pts)
    us,uw,uf=interval(u_raw);vs,vw,vf=interval(v_raw)
    if len(region.boundary_loops)>1 and not uf and not vf and R>r:
        xr=np.cos(us)*x_ax+np.sin(us)*y_ax
        geom=Geom_ToroidalSurface(gp_Ax3(_to_pnt(center),_to_dir(z_ax),_to_dir(xr)),R,r)
        return _build_torus_bounded_multiwire(geom,raw_uv,region.boundary_loops,mesh.vertices,
                                             us,vs,uw,vw,region.area,outward)
    # Closed periodic bands need two genuine boundary loops, each
    # winding in one parameter while constant in the other.
    if len(region.boundary_loops)==2:
        loops=[raw_uv(mesh.vertices[l]) for l in region.boundary_loops]
        # A small physical waviness is still a real source trim. The old
        # .03 mm criterion misclassified measured near-constant winding
        # loops as rectangular bands and then either lost the trim or
        # declined them. Only numerically constant loops take that path;
        # source-supported U-wavy contours use the ordered boundary route.
        u_band=uf and all(interval(lu)[2] and interval(lv)[1]*r<=1e-4 for lu,lv in loops)
        v_band=vf and all(interval(lv)[2] and interval(lu)[1]*(R+r)<=1e-4 for lu,lv in loops)
        if u_band==v_band:
            # A rotational fillet may terminate on a cross-cut or a
            # wavy neighbouring face. Two source-ordered winding loops
            # still define a U-periodic band, even when one minor angle
            # is not constant. Preserve that contour instead of filling
            # an untrimmed torus or dropping to a triangle patch.
            if not uf or vf:
                return None
            shifted = [(lu, vs+np.mod(lv-vs,2*np.pi)) for lu,lv in loops]
            # Floating point values immediately below the chosen seam
            # belong to its first sample, not an extra full minor turn.
            shifted = [(lu,np.where(lv>vs+2*np.pi-1e-6,vs,lv)) for lu,lv in shifted]
            if any(np.ptp(lv)>vw+1e-5 for _,lv in shifted):
                return None
            if R<=r:
                # Prove the entire represented minor interval remains
                # on the regular positive-radius branch.
                lo,hi=vs,vs+vw
                critical=[lo,hi]+[np.pi+2*np.pi*k for k in range(-1,3) if lo<=np.pi+2*np.pi*k<=hi]
                if min(R+r*np.cos(vv) for vv in critical)<=1e-6:
                    return None
            for seam in (np.arange(72)+.37)*2*np.pi/72:
                ordered=[]
                for lu,lv in shifted:
                    contour=_periodic_loop_with_seam(lu,lv,seam)
                    if contour is None:break
                    if np.ptp(lv)*r<=1e-4:
                        vc=float(np.mean(lv))
                        contour=[(0.,vc),(2*np.pi,vc)]
                    ordered.append(contour)
                if len(ordered)!=2:continue
                ordered.sort(key=lambda q:np.mean([p[1] for p in q]))
                xr=np.cos(seam)*x_ax+np.sin(seam)*y_ax
                geom=Geom_ToroidalSurface(gp_Ax3(_to_pnt(center),_to_dir(z_ax),_to_dir(xr)),R,r)
                face=_ordered_uv_band(geom,ordered[0],ordered[1],outward,
                                      metric_scale=(R+r,r) if fit.params.get("source_touching_torus_chart") else None)
                if face is not None:return face
            return None
        if u_band:
            uw=2*np.pi
        else:
            vw=2*np.pi
    elif len(region.boundary_loops)==1:
        # A simply connected patch must stay bounded in both parameters.
        # A nearly full wrap with an unresolved cut is not made periodic.
        u_band=v_band=False
    else:
        if uf and not vf:
            loops=[raw_uv(mesh.vertices[l]) for l in region.boundary_loops]
            return _build_torus_band_with_holes(center,x_ax,y_ax,z_ax,R,r,loops,vs,vw,region.area,outward)
        return None
    if uw<=1e-8 or vw<=1e-8:return None
    if R <= r:
        # A trimmed spindle torus is legitimate only on the regular
        # positive-radius branch. Never cross the self-intersecting axis.
        lo,hi=vs,vs+vw
        critical=[lo,hi]+[np.pi+2*np.pi*k for k in range(-1,3) if lo<=np.pi+2*np.pi*k<=hi]
        if min(R+r*np.cos(vv) for vv in critical)<=1e-6:
            return None
    x_rot=np.cos(us)*x_ax+np.sin(us)*y_ax
    geom=Geom_ToroidalSurface(gp_Ax3(_to_pnt(center),_to_dir(z_ax),_to_dir(x_rot)),R,r)
    # Pick a smooth-parametric rectangular patch only if its *actual
    # source boundary* lies on rectangle sides and its area agrees.
    def uv_shift(points):
        u,v=raw_uv(points)
        uu=np.mod(u-us,2*np.pi)
        vv=np.mod(v-vs,2*np.pi)
        uu=np.where(uu>2*np.pi-1e-5,0.,uu)
        vv=np.where(vv>2*np.pi-1e-5,0.,vv)
        return np.c_[uu,vv]
    raw_loops=[uv_shift(mesh.vertices[l]) for l in region.boundary_loops]
    rect=True
    for uv in raw_loops:
        du=np.minimum(abs(uv[:,0]),abs(uv[:,0]-uw))*(R+r)
        dv=np.minimum(abs(uv[:,1]),abs(uv[:,1]-vw))*r
        if u_band: near=dv
        elif v_band: near=du
        else: near=np.minimum(du,dv)
        if np.max(near)>.03:rect=False;break
    expected_area=r*uw*(R*vw+r*(np.sin(vs+vw)-np.sin(vs)))
    if rect and expected_area>0 and abs(expected_area-region.area)<=max(.01,.07*region.area):
        face=BRepBuilderAPI_MakeFace(geom,0.,uw,vs,vs+vw,1e-6).Face()
    elif len(raw_loops)==1:
        # Preserve ordered boundary p-curves for non-rectangular partial
        # patches. Refuse ambiguous jumps across period seams.
        uv=raw_loops[0].copy()
        uv[:,1]+=vs
        jumps=np.abs(np.roll(uv,-1,axis=0)-uv)
        if np.any(jumps>np.pi):return None
        if _signed_area_2d(uv)<0:uv=uv[::-1]
        wb=BRepBuilderAPI_MakeWire()
        for i in range(len(uv)):
            p0,p1=uv[i],uv[(i+1)%len(uv)]
            diff=p1-p0;length=float(np.linalg.norm(diff))
            if length<=1e-8:continue
            curve=Geom2d_Line(gp_Pnt2d(*map(float,p0)),gp_Dir2d(*map(float,diff/length)))
            wb.Add(BRepBuilderAPI_MakeEdge(Geom2d_TrimmedCurve(curve,0.,length),geom).Edge())
        if not wb.IsDone():return None
        wire=wb.Wire();build_curves_3d(wire)
        mk=BRepBuilderAPI_MakeFace(geom,wire,True)
        if not mk.IsDone():return None
        face=mk.Face()
    else:
        return None
    if not BRepCheck_Analyzer(face).IsValid():return None
    if not outward:face.Reverse()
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
    rmin = reg_pts.min(axis=0) - margin
    rmax = reg_pts.max(axis=0) + margin

    def fits_box(box):
        if box.IsVoid():
            return False
        bounds = np.asarray(bbox_bounds(box))
        return bool(np.isfinite(bounds).all()
                    and np.all(bounds[:3]>=rmin)
                    and np.all(bounds[3:]<=rmax))

    box = Bnd_Box()
    BRepBndLib.Add_s(face, box)
    if fits_box(box):
        return True
    # Add_s may enclose the untrimmed supporting surface. In particular
    # a thin inside band of a large toroidal fillet has a small true
    # radial extent. Re-evaluate the actual trimmed face, not a relaxed
    # source envelope. The later area/validity gates remain unchanged.
    exact = Bnd_Box()
    try:
        BRepBndLib.AddOptimal_s(face, exact, False, False)
    except Exception:
        return False
    return fits_box(exact)


def _build_cylinder_source_charts(region, fit, mesh, cfg):
    """Bounded source-connected chart fallback for exact trimmed cylinders.

    Cross-drilled holes may occupy every possible global seam, or a notch
    can backtrack across it. Partition original triangles (never invent
    a cut or cap), then build exact analytic cylindrical faces with every
    ordered chart boundary and inner loop. Reject the entire candidate
    unless every original triangle is represented and all charts pass
    local two-way source checks.
    """
    # Very small cylindrical strips often fail a periodic reconstruction
    # despite having a supported, narrow, non-periodic UV chart. Do not
    # split these by angular bins. Their original trim and bidirectional
    # source samples must still meet the actual requested tolerance.
    small = 3 <= len(region.face_indices) < 12
    limit = min(.01,cfg.rms_threshold_mm*.25) if small else min(.001,cfg.rms_threshold_mm*.02)
    if len(region.face_indices)<3 or fit.max_error>limit:
        return None
    # Every chart below uses this exact supporting cylinder. A source
    # interior witness beyond the chart's geometry tolerance disproves
    # every possible trim of it before expensive UV topology construction.
    from ..geometry.source_resolution import cylinder_candidate_witness
    if cylinder_candidate_witness(mesh,region,fit,max(.025,cfg.rms_threshold_mm)+1e-6):
        return None
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    from ..geometry.revolution_profile import _region
    from ..geometry.brep_sampling import sampled_patch_matches_source
    from ..core.occ_compat import GProp_GProps, surface_properties

    x,y,z=_orthonormal_axes(np.asarray(fit.params["axis"],float))
    origin=np.asarray(fit.params["origin"],float)
    radius=float(fit.params["radius"])
    fids=np.asarray(region.face_indices,np.int64)
    points=mesh.vertices[mesh.faces[fids]].mean(axis=1)-origin
    angles=np.mod(np.arctan2(points@y,points@x),2*np.pi)
    local_index=np.full(len(mesh.faces),-1,np.int64)
    local_index[fids]=np.arange(len(fids))
    adj=local_index[mesh.face_adjacency]
    adj=adj[np.all(adj>=0,axis=1)]

    def chart_face(reg):
        pts=mesh.vertices[np.unique(mesh.faces[reg.face_indices])]-origin
        raw=np.mod(np.arctan2(pts@y,pts@x),2*np.pi)
        sorted_u=np.sort(raw)
        gaps=np.diff(np.r_[sorted_u,sorted_u[0]+2*np.pi])
        gap=int(np.argmax(gaps))
        start=sorted_u[(gap+1)%len(sorted_u)]
        width=2*np.pi-float(gaps[gap])
        if width>np.pi or width<1e-7:return None
        # Local seam is on the opposite side of this bounded chart.
        center=start+width/2
        lx=x*np.cos(center)+y*np.sin(center)
        ly=-x*np.sin(center)+y*np.cos(center)
        geom=Geom_CylindricalSurface(gp_Ax3(_to_pnt(origin),_to_dir(z),_to_dir(lx)),radius)
        contours=[]
        for ids in reg.boundary_loops:
            q=mesh.vertices[ids]-origin
            u=np.arctan2(q@ly,q@lx);v=q@z
            if np.any(abs(u)>np.pi-.01) or len(u)<3:return None
            uv=np.c_[u,v];a=_signed_area_2d(uv)
            if abs(a)*radius<1e-10:return None
            contours.append((uv,a))
        if not contours:return None
        contours.sort(key=lambda q:abs(q[1]),reverse=True)
        if abs(contours[0][1])<=sum(abs(a) for _,a in contours[1:]):return None
        def wire(uv,a,ccw):
            if (a>0)!=ccw:uv=uv[::-1]
            # Preserve all actual chart junctions; simplify only a closed
            # collinear chain under a tiny physical displacement bound.
            uv=_simplify_ordered_uv_polyline(np.vstack((uv,uv[0])),(radius,1.),tolerance=1e-7)
            if len(uv)<4:return None
            wb=BRepBuilderAPI_MakeWire()
            for p0,p1 in zip(uv[:-1],uv[1:]):
                delta=p1-p0;ln=float(np.linalg.norm(delta))
                if ln<1e-10:continue
                l2=Geom2d_Line(gp_Pnt2d(*map(float,p0)),gp_Dir2d(*map(float,delta/ln)))
                e=BRepBuilderAPI_MakeEdge(Geom2d_TrimmedCurve(l2,0.,ln),geom)
                if not e.IsDone():return None
                wb.Add(e.Edge())
            if not wb.IsDone():return None
            w=wb.Wire();build_curves_3d(w);return w
        try:
            outer=wire(*contours[0],True)
            if outer is None:return None
            mf=BRepBuilderAPI_MakeFace(geom,outer,True)
            for uv,a in contours[1:]:
                w=wire(uv,a,False)
                if w is None:return None
                mf.Add(w)
            if not mf.IsDone():return None
            face=mf.Face()
            fx=ShapeFix_Face(face);fx.FixOrientation();fx.Perform();face=fx.Face()
            if not BRepCheck_Analyzer(face).IsValid():return None
            from OCP.TopAbs import TopAbs_WIRE
            ex=TopExp_Explorer(face,TopAbs_WIRE);nw=0
            while ex.More():nw+=1;ex.Next()
            if nw!=len(contours):return None
            props=GProp_GProps();surface_properties(face,props,1e-3)
            if abs(abs(props.Mass())-reg.area)>max(1e-6,.02*reg.area):return None
            if not fit.params["outward"]:face.Reverse()
            if not sampled_patch_matches_source([face],mesh.vertices,mesh.faces[reg.face_indices],
                                                max(.025,cfg.rms_threshold_mm)):
                return None
            return face
        except Exception:return None

    if small:
        face=chart_face(region)
        return [face] if face is not None else None

    for n in (4,8):
        for offset in (.0,.5):
            labels=np.floor(np.mod(angles-offset*(2*np.pi/n),2*np.pi)/(2*np.pi/n)).astype(int)
            mask=labels[adj[:,0]]==labels[adj[:,1]] if len(adj) else np.empty(0,bool)
            edge=adj[mask]
            graph=coo_matrix((np.ones(len(edge),np.int8),(edge[:,0],edge[:,1])),
                             shape=(len(fids),len(fids))).tocsr()
            count,parts=connected_components(graph,directed=False)
            if count>24:continue
            faces=[];covered=0
            for i in range(count):
                ff=fids[parts==i]
                if len(ff)<2:break
                reg=_region(mesh,ff)
                face=chart_face(reg)
                if face is None:break
                faces.append(face);covered+=len(ff)
            if covered==len(fids) and len(faces)==count:return faces
    return None
