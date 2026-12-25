"""Closed-form vectorized NumPy distance evaluation for pure-analytic B-Rep shapes.

Computes exact Euclidean point-to-B-Rep distances for shapes composed exclusively of the
five canonical OCCT analytic surface types (``Plane``, ``Cylinder``, ``Cone``, ``Sphere``,
``Torus``) using:

1. Vectorized NumPy closed-form projection onto each infinite analytic surface, yielding
   infinite-surface distances ``d_inf`` and local ``(u, v)`` parameters.
2. Vectorized 3D AABB lower-bound pruning (``BRepBndLib.Add_s``) combined with per-face
   edge/face tolerance margins to form a strict lower bound ``lb <= d_exact``.
3. Exact branch-and-bound trimming via cached ``BRepTopAdaptor_TopolTool.Classify`` in
   parametric ``(u, v)`` space, falling back to per-face cached
   ``BRepExtrema_DistShapeShape`` only for the small subset of points whose nearest point
   lies on a trimmed edge or vertex.
4. Exact ``BRepClass3d_SolidClassifier`` parity for points strictly inside a
   ``TopoDS_Solid`` (matching ``BRepExtrema_DistShapeShape(vertex, solid) == 0.0``).

Single-threaded OCCT only; zero new dependencies.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from ..core.occ_compat import (
    BRepBuilderAPI_MakeVertex,
    BRepExtrema_DistShapeShape,
    TopAbs_FACE,
    TopAbs_SOLID,
    TopExp_Explorer,
    TopoDS_Shape,
    as_edge,
    as_face,
    as_solid,
    bbox_bounds,
    gp_Pnt,
)

_TWO_PI = 2.0 * math.pi


def _to_pnt(p: np.ndarray) -> gp_Pnt:
    return gp_Pnt(float(p[0]), float(p[1]), float(p[2]))



def _is_full_uv_rect(
    face: TopoDS_Shape,
    umin: float,
    umax: float,
    vmin: float,
    vmax: float,
) -> bool:
    """Return True iff ``face`` has a single wire whose p-curves lie solely on the UV box boundary."""
    from OCP.BRepAdaptor import BRepAdaptor_Curve2d
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_WIRE

    wexp = TopExp_Explorer(face, TopAbs_WIRE)
    n_wires = 0
    while wexp.More():
        n_wires += 1
        if n_wires > 1:
            return False
        wexp.Next()
    if n_wires != 1:
        return False

    tol = 1e-5
    n_edges = 0
    eexp = TopExp_Explorer(face, TopAbs_EDGE)
    while eexp.More():
        n_edges += 1
        edge = as_edge(eexp.Current())
        try:
            c2d = BRepAdaptor_Curve2d(edge, face)
            first = float(c2d.FirstParameter())
            last = float(c2d.LastParameter())
        except Exception:
            return False
        if not (math.isfinite(first) and math.isfinite(last)):
            return False
        # Sample 3 points (start, mid, end) on the 2D p-curve; all must sit on the same UV boundary side
        ts = (first, 0.5 * (first + last), last)
        pts2d = [c2d.Value(t) for t in ts]
        us = [pt.X() for pt in pts2d]
        vs = [pt.Y() for pt in pts2d]
        on_umin = all(abs(u - umin) <= tol for u in us)
        on_umax = all(abs(u - umax) <= tol for u in us)
        on_vmin = all(abs(v - vmin) <= tol for v in vs)
        on_vmax = all(abs(v - vmax) <= tol for v in vs)
        if not (on_umin or on_umax or on_vmin or on_vmax):
            return False
        eexp.Next()
    return n_edges >= 2


def _extract_analytic_faces(
    shape: TopoDS_Shape,
    max_faces: int = 32,
) -> list[dict[str, Any]] | None:
    """Inspect all faces of ``shape``; return analytic descriptors or ``None`` if unsupported."""
    from OCP.Bnd import Bnd_Box
    from OCP.BRep import BRep_Tool
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepBndLib import BRepBndLib
    from OCP.GeomAbs import (
        GeomAbs_Cone,
        GeomAbs_Cylinder,
        GeomAbs_Plane,
        GeomAbs_Sphere,
        GeomAbs_Torus,
    )
    from OCP.TopAbs import TopAbs_EDGE

    analytic_types = (
        GeomAbs_Plane,
        GeomAbs_Cylinder,
        GeomAbs_Cone,
        GeomAbs_Sphere,
        GeomAbs_Torus,
    )

    faces: list[dict[str, Any]] = []
    exp = TopExp_Explorer(shape, TopAbs_FACE)
    while exp.More():
        if len(faces) >= max_faces:
            return None
        face = as_face(exp.Current())
        adp = BRepAdaptor_Surface(face, True)
        stype = adp.GetType()
        if stype not in analytic_types:
            return None

        box = Bnd_Box()
        BRepBndLib.Add_s(face, box)
        if box.IsVoid():
            return None
        bmin_x, bmin_y, bmin_z, bmax_x, bmax_y, bmax_z = bbox_bounds(box)
        if not np.all(np.isfinite([bmin_x, bmin_y, bmin_z, bmax_x, bmax_y, bmax_z])):
            return None

        umin = float(adp.FirstUParameter())
        umax = float(adp.LastUParameter())
        vmin = float(adp.FirstVParameter())
        vmax = float(adp.LastVParameter())
        if not np.all(np.isfinite([umin, umax, vmin, vmax])):
            return None

        max_etol = float(BRep_Tool.Tolerance_s(face))
        eexp = TopExp_Explorer(face, TopAbs_EDGE)
        while eexp.More():
            et = float(BRep_Tool.Tolerance_s(as_edge(eexp.Current())))
            if et > max_etol:
                max_etol = et
            eexp.Next()

        info: dict[str, Any] = {
            "face": face,
            "adp": adp,  # keep alive for BRepTopAdaptor_TopolTool
            "stype": stype,
            "bmin": np.array([bmin_x, bmin_y, bmin_z], dtype=np.float64),
            "bmax": np.array([bmax_x, bmax_y, bmax_z], dtype=np.float64),
            "umin": umin,
            "umax": umax,
            "vmin": vmin,
            "vmax": vmax,
            "max_etol": max_etol,
            "is_uv_rect": _is_full_uv_rect(face, umin, umax, vmin, vmax),
            "topol_tool": None,
            "ext": None,
        }

        if stype == GeomAbs_Plane:
            ax3 = adp.Plane().Position()
        elif stype == GeomAbs_Cylinder:
            cyl = adp.Cylinder()
            ax3 = cyl.Position()
            info["radius"] = float(cyl.Radius())
        elif stype == GeomAbs_Cone:
            cone = adp.Cone()
            ax3 = cone.Position()
            info["ref_radius"] = float(cone.RefRadius())
            info["semi_angle"] = float(cone.SemiAngle())
        elif stype == GeomAbs_Sphere:
            sph = adp.Sphere()
            ax3 = sph.Position()
            info["radius"] = float(sph.Radius())
        elif stype == GeomAbs_Torus:
            tor = adp.Torus()
            ax3 = tor.Position()
            info["major_r"] = float(tor.MajorRadius())
            info["minor_r"] = float(tor.MinorRadius())
            # Self-intersecting / spindle tori fall back to OCCT BRepExtrema
            if info["major_r"] <= info["minor_r"]:
                return None

        loc = ax3.Location()
        xd = ax3.XDirection()
        yd = ax3.YDirection()
        zd = ax3.Direction()
        info["origin"] = np.array([loc.X(), loc.Y(), loc.Z()], dtype=np.float64)
        info["xdir"] = np.array([xd.X(), xd.Y(), xd.Z()], dtype=np.float64)
        info["ydir"] = np.array([yd.X(), yd.Y(), yd.Z()], dtype=np.float64)
        info["zdir"] = np.array([zd.X(), zd.Y(), zd.Z()], dtype=np.float64)
        faces.append(info)
        exp.Next()

    if not faces:
        return None
    return faces


def evaluate_analytic_brep_distances(
    shape: TopoDS_Shape,
    vertices: np.ndarray,
    *,
    tol_accept: float = 1e-6,
    max_faces: int = 32,
) -> np.ndarray | None:
    """Compute exact per-vertex Euclidean distances to a pure-analytic B-Rep shape.

    Matches ``BRepExtrema_DistShapeShape(vertex, shape)`` within ``<= 1e-5 mm`` across
    all five analytic surface types (including trimmed faces, holes, edge-closest points,
    and interior points of ``TopoDS_Solid`` shapes).

    Returns
    -------
    np.ndarray | None
        1-D ``float64`` array of distances of length ``len(vertices)``, or ``None`` if
        ``shape`` contains any non-analytic face, exceeds ``max_faces``, or encounters an
        unsupported/degenerate configuration (caller should fall back to ``BRepExtrema``).
    """
    pts = np.asarray(vertices, dtype=np.float64)
    if pts.ndim == 1:
        pts = pts.reshape(-1, 3)
    n = len(pts)
    if n == 0:
        return np.zeros((0,), dtype=np.float64)

    try:
        faces = _extract_analytic_faces(shape, max_faces=max_faces)
    except Exception:
        return None
    if faces is None:
        return None

    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepClass3d import BRepClass3d_SolidClassifier
    from OCP.BRepTopAdaptor import BRepTopAdaptor_TopolTool
    from OCP.GeomAbs import (
        GeomAbs_Cone,
        GeomAbs_Cylinder,
        GeomAbs_Plane,
        GeomAbs_Sphere,
        GeomAbs_Torus,
    )
    from OCP.gp import gp_Pnt2d
    from OCP.TopAbs import TopAbs_IN, TopAbs_ON

    nf = len(faces)
    d_inf = np.full((n, nf), np.inf, dtype=np.float64)
    lb = np.full((n, nf), np.inf, dtype=np.float64)
    u_arr = np.zeros((n, nf), dtype=np.float64)
    v_arr = np.zeros((n, nf), dtype=np.float64)
    valid_uv = np.ones((n, nf), dtype=bool)

    for j, info in enumerate(faces):
        bmin = info["bmin"]
        bmax = info["bmax"]
        dx_b = np.maximum(0.0, np.maximum(bmin[0] - pts[:, 0], pts[:, 0] - bmax[0]))
        dy_b = np.maximum(0.0, np.maximum(bmin[1] - pts[:, 1], pts[:, 1] - bmax[1]))
        dz_b = np.maximum(0.0, np.maximum(bmin[2] - pts[:, 2], pts[:, 2] - bmax[2]))
        d_bbox = np.maximum(0.0, np.sqrt(dx_b * dx_b + dy_b * dy_b + dz_b * dz_b) - 1e-6)

        rel = pts - info["origin"]
        lx = rel @ info["xdir"]
        ly = rel @ info["ydir"]
        lz = rel @ info["zdir"]
        st = info["stype"]

        if st == GeomAbs_Plane:
            d = np.abs(lz)
            u = lx
            v = ly
            ok = np.ones(n, dtype=bool)
        elif st == GeomAbs_Cylinder:
            r = np.hypot(lx, ly)
            d = np.abs(r - info["radius"])
            u = np.arctan2(ly, lx)
            v = lz
            u_mid = 0.5 * (info["umin"] + info["umax"])
            u = u + _TWO_PI * np.round((u_mid - u) / _TWO_PI)
            ok = r > 1e-12
        elif st == GeomAbs_Cone:
            r = np.hypot(lx, ly)
            sa = math.sin(info["semi_angle"])
            ca = math.cos(info["semi_angle"])
            dr = r - info["ref_radius"]
            v = dr * sa + lz * ca
            d = np.abs(dr * ca - lz * sa)
            u = np.arctan2(ly, lx)
            u_mid = 0.5 * (info["umin"] + info["umax"])
            u = u + _TWO_PI * np.round((u_mid - u) / _TWO_PI)
            ok = (r > 1e-12) & ((info["ref_radius"] + v * sa) > 1e-9)
        elif st == GeomAbs_Sphere:
            rho = np.sqrt(lx * lx + ly * ly + lz * lz)
            d = np.abs(rho - info["radius"])
            r_xy = np.hypot(lx, ly)
            u = np.arctan2(ly, lx)
            u_mid = 0.5 * (info["umin"] + info["umax"])
            u = u + _TWO_PI * np.round((u_mid - u) / _TWO_PI)
            safe_rho = np.where(rho > 1e-12, rho, 1.0)
            v = np.arcsin(np.clip(lz / safe_rho, -1.0, 1.0))
            ok = (rho > 1e-12) & (r_xy > 1e-9 * safe_rho)
        elif st == GeomAbs_Torus:
            r = np.hypot(lx, ly)
            dr = r - info["major_r"]
            rho_t = np.hypot(dr, lz)
            d = np.abs(rho_t - info["minor_r"])
            u = np.arctan2(ly, lx)
            v = np.arctan2(lz, dr)
            u_mid = 0.5 * (info["umin"] + info["umax"])
            v_mid = 0.5 * (info["vmin"] + info["vmax"])
            u = u + _TWO_PI * np.round((u_mid - u) / _TWO_PI)
            v = v + _TWO_PI * np.round((v_mid - v) / _TWO_PI)
            ok = (r > 1e-12) & (rho_t > 1e-12)
        else:
            return None

        uv_tol = 1e-5
        in_uv_box = (
            ok
            & (u >= info["umin"] - uv_tol)
            & (u <= info["umax"] + uv_tol)
            & (v >= info["vmin"] - uv_tol)
            & (v <= info["vmax"] + uv_tol)
        )
        d_inf[:, j] = d
        # Edge 3D curves can deviate from the analytic surface by up to max_etol;
        # subtract max_etol from the lower bound so closer edges are never pruned.
        lb[:, j] = np.maximum(np.maximum(0.0, d - info["max_etol"]), d_bbox)
        u_arr[:, j] = u
        v_arr[:, j] = v
        valid_uv[:, j] = in_uv_box

    # Exact BRepExtrema_DistShapeShape parity: OCCT returns 0.0 for interior points
    # ONLY when the top-level target shape is itself a TopoDS_Solid (not a Compound/Shell).
    solids: list[list[Any]] = []
    if shape.ShapeType() == TopAbs_SOLID:
        sol = as_solid(shape)
        sbox = Bnd_Box()
        BRepBndLib.Add_s(sol, sbox)
        if not sbox.IsVoid():
            sb = bbox_bounds(sbox)
            solids.append(
                [
                    sol,
                    np.array(sb[:3], dtype=np.float64),
                    np.array(sb[3:], dtype=np.float64),
                    None,
                ]
            )

    rect_bias = np.array([0.0 if info["is_uv_rect"] else 1e-11 for info in faces], dtype=np.float64)
    order = np.argsort(lb + 1e-9 * d_inf + rect_bias[None, :], axis=1)
    result = np.full(n, np.nan, dtype=np.float64)

    for i in range(n):
        best_upper = math.inf
        rejected: list[tuple[float, int]] = []
        vtx_cache = None

        for j_raw in order[i]:
            j = int(j_raw)
            lj = float(lb[i, j])
            if lj >= best_upper - tol_accept:
                break

            dj = float(d_inf[i, j])
            accepted = False
            if valid_uv[i, j] and dj < best_upper:
                info_j = faces[j]
                u_val = float(u_arr[i, j])
                v_val = float(v_arr[i, j])
                if info_j["is_uv_rect"]:
                    if (
                        info_j["umin"] + 1e-7 <= u_val <= info_j["umax"] - 1e-7
                        and info_j["vmin"] + 1e-7 <= v_val <= info_j["vmax"] - 1e-7
                    ):
                        state = TopAbs_IN
                    elif (
                        info_j["umin"] - 1e-7 <= u_val <= info_j["umax"] + 1e-7
                        and info_j["vmin"] - 1e-7 <= v_val <= info_j["vmax"] + 1e-7
                    ):
                        state = TopAbs_ON
                    else:
                        state = None
                else:
                    tt = info_j["topol_tool"]
                    if tt is None:
                        tt = BRepTopAdaptor_TopolTool(info_j["adp"])
                        info_j["topol_tool"] = tt
                    state = tt.Classify(gp_Pnt2d(u_val, v_val), 1e-7)
                if state == TopAbs_IN:
                    best_upper = dj
                    if info_j["max_etol"] <= 1e-5 or dj <= tol_accept:
                        accepted = True
                elif state == TopAbs_ON:
                    if dj <= tol_accept or info_j["max_etol"] <= 1e-5:
                        best_upper = dj
                        accepted = True
            if not accepted:
                rejected.append((lj, j))

        need_fb = [j for lj, j in rejected if lj < best_upper - tol_accept]
        if need_fb:
            if vtx_cache is None:
                vtx_cache = BRepBuilderAPI_MakeVertex(_to_pnt(pts[i])).Vertex()
            for j in need_fb:
                if float(lb[i, j]) >= best_upper - tol_accept:
                    continue
                info_j = faces[j]
                ext = info_j["ext"]
                if ext is None:
                    ext = BRepExtrema_DistShapeShape()
                    ext.LoadS2(info_j["face"])
                    info_j["ext"] = ext
                ext.LoadS1(vtx_cache)
                ext.Perform()
                if ext.IsDone():
                    val = float(ext.Value())
                    if val < best_upper:
                        best_upper = val

        if not math.isfinite(best_upper):
            # Defensive single-point fallback against full shape
            if vtx_cache is None:
                vtx_cache = BRepBuilderAPI_MakeVertex(_to_pnt(pts[i])).Vertex()
            sext = BRepExtrema_DistShapeShape(vtx_cache, shape)
            sext.Perform()
            if sext.IsDone():
                best_upper = float(sext.Value())

        result[i] = best_upper

        # Exact BRepExtrema parity: points strictly inside a TopoDS_Solid have distance 0
        if solids and result[i] > tol_accept:
            px, py, pz = float(pts[i, 0]), float(pts[i, 1]), float(pts[i, 2])
            gp_p: gp_Pnt | None = None
            for s_entry in solids:
                smin, smax = s_entry[1], s_entry[2]
                if (
                    smin[0] <= px <= smax[0]
                    and smin[1] <= py <= smax[1]
                    and smin[2] <= pz <= smax[2]
                ):
                    sc = s_entry[3]
                    if sc is None:
                        sc = BRepClass3d_SolidClassifier(s_entry[0])
                        s_entry[3] = sc
                    if gp_p is None:
                        gp_p = gp_Pnt(px, py, pz)
                    sc.Perform(gp_p, 1e-7)
                    if sc.State() == TopAbs_IN:
                        result[i] = 0.0
                        break

    if not np.all(np.isfinite(result)):
        return None
    return result
