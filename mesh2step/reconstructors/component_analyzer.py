"""V8.0-M2 Component semantic inference and rigid-transform identical-component grouping."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from OCP.Bnd import Bnd_Box
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex, BRepBuilderAPI_Transform
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepGProp import BRepGProp
from OCP.GeomAbs import (
    GeomAbs_BezierSurface,
    GeomAbs_BSplineSurface,
    GeomAbs_Cone,
    GeomAbs_Cylinder,
    GeomAbs_Plane,
    GeomAbs_Sphere,
    GeomAbs_SurfaceOfExtrusion,
    GeomAbs_SurfaceOfRevolution,
    GeomAbs_Torus,
)
from OCP.gp import gp_Ax3, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_FACE, TopAbs_VERTEX
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Face, TopoDS_Shape, TopoDS_Vertex


def _to_face(sh: TopoDS_Shape) -> TopoDS_Face:
    return TopoDS.Face_s(sh) if hasattr(TopoDS, "Face_s") else TopoDS.Face(sh)


def _to_vertex(sh: TopoDS_Shape) -> TopoDS_Vertex:
    return TopoDS.Vertex_s(sh) if hasattr(TopoDS, "Vertex_s") else TopoDS.Vertex(sh)


def _shape_bbox_dims(shape: TopoDS_Shape) -> tuple[float, float, float]:
    bbox = Bnd_Box()
    BRepBndLib.Add_s(shape, bbox, False)
    if bbox.IsVoid():
        return (0.0, 0.0, 0.0)
    cmin = bbox.CornerMin()
    cmax = bbox.CornerMax()
    dims = sorted([
        max(0.0, cmax.X() - cmin.X()),
        max(0.0, cmax.Y() - cmin.Y()),
        max(0.0, cmax.Z() - cmin.Z()),
    ])
    return (dims[0], dims[1], dims[2])


def _shape_vertices(shape: TopoDS_Shape) -> list[gp_Pnt]:
    pts: list[gp_Pnt] = []
    exp = TopExp_Explorer(shape, TopAbs_VERTEX)
    while exp.More():
        v = _to_vertex(exp.Current())
        pts.append(BRep_Tool.Pnt_s(v))
        exp.Next()
    return pts


def _extent_along_axis(shape: TopoDS_Shape, axis_dir: gp_Dir) -> float:
    pts = _shape_vertices(shape)
    if pts:
        projs = [
            p.X() * axis_dir.X() + p.Y() * axis_dir.Y() + p.Z() * axis_dir.Z()
            for p in pts
        ]
        span = max(projs) - min(projs)
        if span > 1e-4:
            return span
    dims = _shape_bbox_dims(shape)
    return dims[2]


def infer_component_semantics(
    shape: TopoDS_Shape,
    region_fits: Any = None,
) -> tuple[str, str]:
    """Inspect OCCT surfaces, GProp_GProps, and Bnd_Box to return (semantic_name, category_key)."""
    type_areas: dict[Any, float] = {}
    cylinders: list[tuple[float, float, gp_Dir, float, float]] = []
    spheres: list[tuple[float, float]] = []
    toruses: list[tuple[float, float, float]] = []
    cones: list[tuple[float, float, float]] = []
    total_area = 0.0

    exp = TopExp_Explorer(shape, TopAbs_FACE)
    while exp.More():
        face = _to_face(exp.Current())
        fprops = GProp_GProps()
        BRepGProp.SurfaceProperties_s(face, fprops)
        area = max(0.0, float(fprops.Mass()))
        total_area += area

        surf = BRepAdaptor_Surface(face)
        stype = surf.GetType()
        type_areas[stype] = type_areas.get(stype, 0.0) + area

        if stype == GeomAbs_Cylinder:
            cyl = surf.Cylinder()
            v1, v2 = surf.FirstVParameter(), surf.LastVParameter()
            v_span = abs(v2 - v1) if (math.isfinite(v1) and math.isfinite(v2)) else 0.0
            cylinders.append((area, cyl.Radius(), cyl.Axis().Direction(), v_span, cyl.Radius()))
        elif stype == GeomAbs_Sphere:
            sph = surf.Sphere()
            spheres.append((area, sph.Radius()))
        elif stype == GeomAbs_Torus:
            tor = surf.Torus()
            toruses.append((area, tor.MajorRadius(), tor.MinorRadius()))
        elif stype == GeomAbs_Cone:
            cone = surf.Cone()
            v1, v2 = surf.FirstVParameter(), surf.LastVParameter()
            ref_r = cone.RefRadius()
            semi = cone.SemiAngle()
            r_max = ref_r
            if math.isfinite(v1) and math.isfinite(v2):
                r_v1 = abs(ref_r + v1 * math.sin(semi))
                r_v2 = abs(ref_r + v2 * math.sin(semi))
                r_max = max(r_v1, r_v2, ref_r)
            cones.append((area, r_max, semi))

        exp.Next()

    if total_area <= 1e-9:
        return ("实体零件", "solid")

    sphere_frac = type_areas.get(GeomAbs_Sphere, 0.0) / total_area
    torus_frac = type_areas.get(GeomAbs_Torus, 0.0) / total_area
    cyl_frac = type_areas.get(GeomAbs_Cylinder, 0.0) / total_area
    cone_frac = type_areas.get(GeomAbs_Cone, 0.0) / total_area
    plane_frac = type_areas.get(GeomAbs_Plane, 0.0) / total_area
    freeform_frac = (
        type_areas.get(GeomAbs_BSplineSurface, 0.0)
        + type_areas.get(GeomAbs_BezierSurface, 0.0)
        + type_areas.get(GeomAbs_SurfaceOfExtrusion, 0.0)
        + type_areas.get(GeomAbs_SurfaceOfRevolution, 0.0)
    ) / total_area

    if toruses and torus_frac >= 0.25:
        _, r_maj, r_min = max(toruses, key=lambda x: x[0])
        return (f"弯头_R{int(round(r_maj))}_D{int(round(2.0 * r_min))}", "elbow")

    if spheres and sphere_frac >= 0.5:
        _, r_sph = max(spheres, key=lambda x: x[0])
        return (f"球壳_R{int(round(r_sph))}", "sphere")

    if cones and cone_frac >= 0.4:
        _, r_cone, _ = max(cones, key=lambda x: x[0])
        return (f"圆锥_D{int(round(2.0 * r_cone))}", "cone")

    if cylinders and cyl_frac >= 0.45:
        _, r_cyl, ax_dir, v_span, _ = max(cylinders, key=lambda x: x[0])
        length = _extent_along_axis(shape, ax_dir)
        if length <= 1e-3 and v_span > 1e-3:
            length = v_span
        return (f"圆管_D{int(round(2.0 * r_cyl))}_L{int(round(length))}", "pipe")

    if plane_frac >= 0.85:
        d_min, d_mid, d_max = _shape_bbox_dims(shape)
        if d_mid > 1e-6 and (d_min <= 0.25 * d_mid or d_min < 1e-3):
            return (f"平板_{int(round(d_max))}x{int(round(d_mid))}", "plate")

    if freeform_frac >= 0.5:
        return ("螺旋构件", "ribbon")

    return ("实体零件", "solid")


def _count_faces(shape: TopoDS_Shape) -> int:
    n = 0
    exp = TopExp_Explorer(shape, TopAbs_FACE)
    while exp.More():
        n += 1
        exp.Next()
    return n


def _principal_frame(shape: TopoDS_Shape) -> tuple[int, float, tuple[float, float, float], gp_Pnt, list[tuple[float, gp_Dir]]]:
    n_faces = _count_faces(shape)
    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(shape, props)
    area = float(props.Mass())
    com = props.CentreOfMass()
    pp = props.PrincipalProperties()
    m1, m2, m3 = pp.Moments()
    axes = [
        (float(m1), gp_Dir(pp.FirstAxisOfInertia())),
        (float(m2), gp_Dir(pp.SecondAxisOfInertia())),
        (float(m3), gp_Dir(pp.ThirdAxisOfInertia())),
    ]
    axes.sort(key=lambda x: x[0])
    moments = (axes[0][0], axes[1][0], axes[2][0])
    return n_faces, area, moments, com, axes


def _oriented_bbox_dims(shape: TopoDS_Shape, com: gp_Pnt, axes: list[tuple[float, gp_Dir]]) -> tuple[float, float, float]:
    e1 = axes[0][1]
    e2 = axes[1][1]
    ax_local = gp_Ax3(com, e1.Crossed(e2), e1)
    tr = gp_Trsf()
    tr.SetDisplacement(ax_local, gp_Ax3())
    moved = BRepBuilderAPI_Transform(shape, tr, True).Shape()
    return _shape_bbox_dims(moved)


def _sample_shape_points(shape: TopoDS_Shape, max_per_face: int = 3) -> list[gp_Pnt]:
    pts = _shape_vertices(shape)
    exp = TopExp_Explorer(shape, TopAbs_FACE)
    while exp.More():
        face = _to_face(exp.Current())
        surf = BRepAdaptor_Surface(face)
        u1, u2 = surf.FirstUParameter(), surf.LastUParameter()
        v1, v2 = surf.FirstVParameter(), surf.LastVParameter()
        if all(math.isfinite(x) for x in (u1, u2, v1, v2)):
            for iu in range(1, max_per_face):
                u = u1 + (u2 - u1) * (iu / max_per_face)
                for iv in range(1, max_per_face):
                    v = v1 + (v2 - v1) * (iv / max_per_face)
                    pts.append(surf.Value(u, v))
        exp.Next()
    if len(pts) > 48:
        step = max(1, len(pts) // 48)
        pts = pts[::step]
    return pts


def _shape_sample_array(shape: TopoDS_Shape, max_pts: int = 96) -> np.ndarray:
    pts = _sample_shape_points(shape, max_per_face=3)
    if not pts:
        return np.zeros((0, 3), dtype=np.float64)
    arr = np.array([[p.X(), p.Y(), p.Z()] for p in pts], dtype=np.float64)
    if len(arr) > max_pts:
        idx = np.linspace(0, len(arr) - 1, max_pts, dtype=int)
        arr = arr[idx]
    return arr


def _max_alignment_error_fast(proto_arr: np.ndarray, trsf: gp_Trsf, target_tree) -> float:
    if len(proto_arr) == 0:
        return 1e9
    mat = np.array(
        [
            [trsf.Value(1, 1), trsf.Value(1, 2), trsf.Value(1, 3)],
            [trsf.Value(2, 1), trsf.Value(2, 2), trsf.Value(2, 3)],
            [trsf.Value(3, 1), trsf.Value(3, 2), trsf.Value(3, 3)],
        ],
        dtype=np.float64,
    )
    t_vec = np.array([trsf.Value(1, 4), trsf.Value(2, 4), trsf.Value(3, 4)], dtype=np.float64)
    transformed = proto_arr @ mat.T + t_vec[None, :]
    dists, _ = target_tree.query(transformed)
    return float(np.max(dists))


def _candidate_transforms(
    proto_shape: TopoDS_Shape,
    proto_com: gp_Pnt,
    proto_axes: list[tuple[float, gp_Dir]],
    inst_shape: TopoDS_Shape,
    inst_com: gp_Pnt,
    inst_axes: list[tuple[float, gp_Dir]],
) -> list[gp_Trsf]:
    """Generate candidate rigid gp_Trsf alignments handling 4 right-handed flips and axisymmetry."""
    m0, m1, m2 = proto_axes[0][0], proto_axes[1][0], proto_axes[2][0]
    rel_01 = abs(m1 - m0) / max(abs(m1), 1e-12)
    rel_12 = abs(m2 - m1) / max(abs(m2), 1e-12)

    candidates: list[gp_Trsf] = []

    # Standard 4 right-handed principal axis flips
    p_e1, p_e2 = proto_axes[0][1], proto_axes[1][1]
    p_ax = gp_Ax3(proto_com, p_e1.Crossed(p_e2), p_e1)
    i_e1, i_e2 = inst_axes[0][1], inst_axes[1][1]

    for s1 in (1.0, -1.0):
        for s2 in (1.0, -1.0):
            d1 = gp_Dir(i_e1.X() * s1, i_e1.Y() * s1, i_e1.Z() * s1)
            d2 = gp_Dir(i_e2.X() * s2, i_e2.Y() * s2, i_e2.Z() * s2)
            i_ax = gp_Ax3(inst_com, d1.Crossed(d2), d1)
            tr = gp_Trsf()
            tr.SetDisplacement(p_ax, i_ax)
            candidates.append(tr)

    # Handle 2-equal-moment axisymmetry (e.g. cylinders, cones, square prisms)
    unique_idx: int | None = None
    if rel_01 < 1e-3 and rel_12 >= 1e-3:
        unique_idx = 2
    elif rel_12 < 1e-3 and rel_01 >= 1e-3:
        unique_idx = 0

    if unique_idx is not None:
        u_p = proto_axes[unique_idx][1]
        u_i = inst_axes[unique_idx][1]
        p_verts = _shape_vertices(proto_shape)
        i_verts = _shape_vertices(inst_shape)

        # Pick an off-axis reference vertex on proto to lock roll angle around unique axis
        ref_vp = None
        ref_perp_p = None
        best_r = 0.0
        for vp in p_verts:
            vec = gp_Vec(proto_com, vp)
            proj = vec.X() * u_p.X() + vec.Y() * u_p.Y() + vec.Z() * u_p.Z()
            perp = gp_Vec(
                vec.X() - proj * u_p.X(),
                vec.Y() - proj * u_p.Y(),
                vec.Z() - proj * u_p.Z(),
            )
            r = perp.Magnitude()
            if r > best_r:
                best_r = r
                ref_vp = (proj, r)
                ref_perp_p = gp_Dir(perp)

        if ref_vp is not None and ref_perp_p is not None and best_r > 1e-4:
            ax_proto_u = gp_Ax3(proto_com, u_p, ref_perp_p)
            for s in (1.0, -1.0):
                u_i_signed = gp_Dir(u_i.X() * s, u_i.Y() * s, u_i.Z() * s)
                for vi in i_verts:
                    vec = gp_Vec(inst_com, vi)
                    proj_i = vec.X() * u_i_signed.X() + vec.Y() * u_i_signed.Y() + vec.Z() * u_i_signed.Z()
                    perp_i = gp_Vec(
                        vec.X() - proj_i * u_i_signed.X(),
                        vec.Y() - proj_i * u_i_signed.Y(),
                        vec.Z() - proj_i * u_i_signed.Z(),
                    )
                    r_i = perp_i.Magnitude()
                    if r_i > 1e-4 and abs(r_i - ref_vp[1]) <= 1.0 and abs(proj_i - ref_vp[0]) <= 1.0:
                        ax_inst_u = gp_Ax3(inst_com, u_i_signed, gp_Dir(perp_i))
                        tr = gp_Trsf()
                        tr.SetDisplacement(ax_proto_u, ax_inst_u)
                        candidates.append(tr)

    return candidates


def _signature_matches(
    sig_a: tuple[int, float, tuple[float, float, float], tuple[float, float, float]],
    sig_b: tuple[int, float, tuple[float, float, float], tuple[float, float, float]],
    tol_mm: float,
) -> bool:
    na, area_a, dims_a, mom_a = sig_a
    nb, area_b, dims_b, mom_b = sig_b
    if na != nb:
        return False
    if abs(area_a - area_b) > max(1.0, 0.01 * max(area_a, area_b)):
        return False
    for da, db in zip(dims_a, dims_b):
        if abs(da - db) > max(2.0 * tol_mm, 0.01 * max(da, db)):
            return False
    for ma, mb in zip(mom_a, mom_b):
        if abs(ma - mb) > max(1.0, 0.02 * max(abs(ma), abs(mb))):
            return False
    return True


def group_identical_components(
    shapes: list[TopoDS_Shape],
    tol_mm: float = 0.5,
) -> list[tuple[int, list[tuple[int, gp_Trsf]]]]:
    """Group geometrically identical components and return [(proto_idx, [(inst_idx, gp_Trsf), ...]), ...]."""
    if not shapes:
        return []

    records = []
    for idx, sh in enumerate(shapes):
        n_faces, area, moments, com, axes = _principal_frame(sh)
        obb_dims = _oriented_bbox_dims(sh, com, axes)
        sig = (n_faces, round(area, 1), obb_dims, moments)
        records.append((idx, sh, sig, com, axes))

    assigned = [False] * len(shapes)
    groups: list[tuple[int, list[tuple[int, gp_Trsf]]]] = []

    for i in range(len(records)):
        if assigned[i]:
            continue
        proto_idx, proto_sh, proto_sig, proto_com, proto_axes = records[i]
        assigned[i] = True
        instances: list[tuple[int, gp_Trsf]] = [(proto_idx, gp_Trsf())]
        from scipy.spatial import cKDTree
        proto_arr = _shape_sample_array(proto_sh, max_pts=64)

        for j in range(i + 1, len(records)):
            if assigned[j]:
                continue
            inst_idx, inst_sh, inst_sig, inst_com, inst_axes = records[j]
            if not _signature_matches(proto_sig, inst_sig, tol_mm):
                continue

            inst_arr = _shape_sample_array(inst_sh, max_pts=128)
            if len(inst_arr) == 0:
                continue
            inst_tree = cKDTree(inst_arr)

            cands = _candidate_transforms(
                proto_sh, proto_com, proto_axes,
                inst_sh, inst_com, inst_axes,
            )
            best_tr: gp_Trsf | None = None
            best_err = tol_mm + 1.0
            for tr in cands:
                err = _max_alignment_error_fast(proto_arr, tr, inst_tree)
                if err <= tol_mm and err < best_err:
                    best_err = err
                    best_tr = tr
                    if err < 1e-3:
                        break

            if best_tr is not None:
                assigned[j] = True
                instances.append((inst_idx, best_tr))

        groups.append((proto_idx, instances))

    return groups
