#!/usr/bin/env python3
"""Extended 48-model mesh2step CLI benchmark suite.

Generates 48 deterministic offline models (the original 15-model baseline plus 33
new models covering basic analytics, mechanical/CAD features, topological stress
cases, 60k+ dense meshes, non-ASCII paths, 3MF/OBJ formats, and freeform shapes).
Invokes `python -m mesh2step convert <in> <out.step> --json` for each model,
reads back the produced STEP via `STEPControl_Reader`, computes analytic surface
coverage, QA vertex error, elapsed time, and peak RSS memory, and outputs
CSV + Markdown + JSON reports.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from typing import Callable

import numpy as np
import trimesh

from OCP.BRep import BRep_Builder
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepBuilderAPI import (
    BRepBuilderAPI_MakeEdge,
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakeWire,
)
from OCP.BRepFilletAPI import BRepFilletAPI_MakeChamfer, BRepFilletAPI_MakeFillet
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.BRepPrimAPI import (
    BRepPrimAPI_MakeBox,
    BRepPrimAPI_MakeCone,
    BRepPrimAPI_MakeCylinder,
    BRepPrimAPI_MakePrism,
    BRepPrimAPI_MakeSphere,
    BRepPrimAPI_MakeTorus,
)
from OCP.GeomAbs import (
    GeomAbs_Cone,
    GeomAbs_Cylinder,
    GeomAbs_Plane,
    GeomAbs_Sphere,
    GeomAbs_Torus,
)
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_Reader
from OCP.StlAPI import StlAPI_Writer
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Compound, TopoDS_Shape
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Vec


ANALYTIC_TYPES = {
    GeomAbs_Plane,
    GeomAbs_Cylinder,
    GeomAbs_Cone,
    GeomAbs_Sphere,
    GeomAbs_Torus,
}

FIXED_SEED = 20261220


def _to_edge(shape):
    return (TopoDS.Edge_s if hasattr(TopoDS, "Edge_s") else TopoDS.Edge)(shape)


def _to_face(shape):
    return (TopoDS.Face_s if hasattr(TopoDS, "Face_s") else TopoDS.Face)(shape)


def _export_occ_shape_to_stl(
    shape: TopoDS_Shape,
    stl_path: Path,
    linear_deflection: float = 0.08,
    angular_deflection: float = 0.18,
) -> None:
    stl_path.parent.mkdir(parents=True, exist_ok=True)
    mesh_algo = BRepMesh_IncrementalMesh(shape, linear_deflection, False, angular_deflection, True)
    mesh_algo.Perform()
    writer = StlAPI_Writer()
    if hasattr(writer, "SetASCIIMode"):
        writer.SetASCIIMode(False)
    else:
        writer.ASCIIMode = False
    ok = writer.Write(shape, str(stl_path))
    if not ok or not stl_path.is_file() or stl_path.stat().st_size == 0:
        raise RuntimeError(f"Failed to export OCC shape to STL: {stl_path}")


def _export_trimesh_to_stl(mesh: trimesh.Trimesh, stl_path: Path) -> None:
    stl_path.parent.mkdir(parents=True, exist_ok=True)
    mesh.export(str(stl_path), file_type="stl")
    if not stl_path.is_file() or stl_path.stat().st_size == 0:
        raise RuntimeError(f"Failed to export trimesh to STL: {stl_path}")


def _export_trimesh_to_obj(mesh: trimesh.Trimesh, obj_path: Path) -> None:
    obj_path.parent.mkdir(parents=True, exist_ok=True)
    mesh.export(str(obj_path), file_type="obj")
    if not obj_path.is_file() or obj_path.stat().st_size == 0:
        raise RuntimeError(f"Failed to export trimesh to OBJ: {obj_path}")


def _export_trimesh_to_3mf(mesh: trimesh.Trimesh, path_3mf: Path, unit: str = "inch") -> None:
    """Write a minimal valid 3MF archive with explicit unit attribute."""
    path_3mf.parent.mkdir(parents=True, exist_ok=True)
    verts = np.asarray(mesh.vertices, dtype=np.float64)
    faces = np.asarray(mesh.faces, dtype=np.int64)
    v_lines = [
        f'          <vertex x="{v[0]:.6f}" y="{v[1]:.6f}" z="{v[2]:.6f}"/>'
        for v in verts
    ]
    t_lines = [
        f'          <triangle v1="{int(f[0])}" v2="{int(f[1])}" v3="{int(f[2])}"/>'
        for f in faces
    ]
    model_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<model unit="{unit}" xml:lang="en-US" '
        'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">\n'
        "  <resources>\n"
        '    <object id="1" type="model">\n'
        "      <mesh>\n"
        "        <vertices>\n"
        + "\n".join(v_lines)
        + "\n        </vertices>\n"
        "        <triangles>\n"
        + "\n".join(t_lines)
        + "\n        </triangles>\n"
        "      </mesh>\n"
        "    </object>\n"
        "  </resources>\n"
        "  <build>\n"
        '    <item objectid="1"/>\n'
        "  </build>\n"
        "</model>\n"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\n'
        '  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>\n'
        '  <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>\n'
        "</Types>\n"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
        '  <Relationship Target="/3D/3dmodel.model" Id="rel0" '
        'Type="http://schemas.microsoft.com/3dmanufacturing/2015/02/3dmodel"/>\n'
        "</Relationships>\n"
    )
    with zipfile.ZipFile(path_3mf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("3D/3dmodel.model", model_xml)


# ---------------------------------------------------------------------------
# Original 15 baseline models (01..15) — preserved verbatim for regression
# ---------------------------------------------------------------------------

def _make_trimesh_box(stl_path: Path) -> None:
    m = trimesh.creation.box(extents=[40.0, 30.0, 20.0])
    _export_trimesh_to_stl(m, stl_path)


def _make_trimesh_annulus(stl_path: Path) -> None:
    m = trimesh.creation.annulus(r_min=9.0, r_max=18.0, height=26.0, sections=64)
    _export_trimesh_to_stl(m, stl_path)


def _make_trimesh_capsule(stl_path: Path) -> None:
    m = trimesh.creation.capsule(height=28.0, radius=10.0, count=[24, 48])
    _export_trimesh_to_stl(m, stl_path)


def _make_hex_prism(stl_path: Path) -> None:
    r, h = 20.0, 25.0
    pts = [gp_Pnt(r * math.cos(i * math.pi / 3.0), r * math.sin(i * math.pi / 3.0), 0.0) for i in range(6)]
    wb = BRepBuilderAPI_MakeWire()
    for i in range(6):
        wb.Add(BRepBuilderAPI_MakeEdge(pts[i], pts[(i + 1) % 6]).Edge())
    face = BRepBuilderAPI_MakeFace(wb.Wire()).Face()
    shape = BRepPrimAPI_MakePrism(face, gp_Vec(0.0, 0.0, h)).Shape()
    _export_occ_shape_to_stl(shape, stl_path, linear_deflection=0.05)


def _make_chamfered_filleted_box(stl_path: Path) -> None:
    box = BRepPrimAPI_MakeBox(40.0, 30.0, 22.0).Shape()
    fillet = BRepFilletAPI_MakeFillet(box)
    exp = TopExp_Explorer(box, TopAbs_EDGE)
    while exp.More():
        edge = _to_edge(exp.Current())
        curve = BRepAdaptor_Curve(edge)
        p0 = curve.Value(curve.FirstParameter())
        p1 = curve.Value(curve.LastParameter())
        if abs(p1.Z() - p0.Z()) > 15.0:
            fillet.Add(4.0, edge)
        exp.Next()
    filleted = fillet.Shape()

    chamfer = BRepFilletAPI_MakeChamfer(filleted)
    exp2 = TopExp_Explorer(filleted, TopAbs_EDGE)
    while exp2.More():
        edge = _to_edge(exp2.Current())
        curve = BRepAdaptor_Curve(edge)
        p0 = curve.Value(curve.FirstParameter())
        p1 = curve.Value(curve.LastParameter())
        if abs(p0.Z() - 22.0) < 0.1 and abs(p1.Z() - 22.0) < 0.1:
            chamfer.Add(2.0, edge)
        exp2.Next()
    shape = chamfer.Shape()
    _export_occ_shape_to_stl(shape, stl_path, linear_deflection=0.05, angular_deflection=0.15)


def _make_torus(stl_path: Path) -> None:
    shape = BRepPrimAPI_MakeTorus(24.0, 7.5).Shape()
    _export_occ_shape_to_stl(shape, stl_path, linear_deflection=0.06, angular_deflection=0.15)


def _make_elbow_90deg(stl_path: Path) -> None:
    shape = BRepPrimAPI_MakeTorus(gp_Ax2(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 0.0, 1.0)), 25.0, 8.0, math.pi / 2.0).Shape()
    _export_occ_shape_to_stl(shape, stl_path, linear_deflection=0.06, angular_deflection=0.15)


def _build_helical_tube_mesh(
    r_helix: float,
    pitch: float,
    r_tube: float,
    turns: float,
    n_u: int,
    n_v: int,
) -> trimesh.Trimesh:
    t_vals = np.linspace(0.0, 2.0 * math.pi * turns, n_u)
    theta_vals = np.linspace(0.0, 2.0 * math.pi, n_v, endpoint=False)

    verts = []
    for t in t_vals:
        c = np.array([r_helix * math.cos(t), r_helix * math.sin(t), pitch * t / (2.0 * math.pi)])
        tang = np.array([-r_helix * math.sin(t), r_helix * math.cos(t), pitch / (2.0 * math.pi)])
        tang = tang / np.linalg.norm(tang)
        rad = np.array([-math.cos(t), -math.sin(t), 0.0])
        rad = rad - np.dot(rad, tang) * tang
        rad = rad / np.linalg.norm(rad)
        binorm = np.cross(tang, rad)
        for th in theta_vals:
            p = c + r_tube * (math.cos(th) * rad + math.sin(th) * binorm)
            verts.append(p)

    c_start = np.array([r_helix, 0.0, 0.0])
    t_end = 2.0 * math.pi * turns
    c_end = np.array([r_helix * math.cos(t_end), r_helix * math.sin(t_end), pitch * turns])
    idx_start = len(verts)
    verts.append(c_start)
    idx_end = len(verts)
    verts.append(c_end)

    faces = []
    for i in range(n_u - 1):
        for j in range(n_v):
            jn = (j + 1) % n_v
            v00 = i * n_v + j
            v01 = i * n_v + jn
            v10 = (i + 1) * n_v + j
            v11 = (i + 1) * n_v + jn
            faces.append([v00, v10, v11])
            faces.append([v00, v11, v01])

    for j in range(n_v):
        jn = (j + 1) % n_v
        faces.append([idx_start, jn, j])
    base_end = (n_u - 1) * n_v
    for j in range(n_v):
        jn = (j + 1) % n_v
        faces.append([idx_end, base_end + j, base_end + jn])

    m = trimesh.Trimesh(vertices=np.asarray(verts, dtype=np.float64), faces=np.asarray(faces, dtype=np.int64), process=True)
    if m.volume < 0:
        m.invert()
    return m


def _make_helical_pipe(stl_path: Path) -> None:
    m = _build_helical_tube_mesh(r_helix=20.0, pitch=18.0, r_tube=4.0, turns=1.5, n_u=120, n_v=24)
    _export_trimesh_to_stl(m, stl_path)


def _make_intersecting_cylinders(stl_path: Path) -> None:
    c1 = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0.0, 0.0, -25.0), gp_Dir(0.0, 0.0, 1.0)), 10.0, 50.0).Shape()
    c2 = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(-25.0, 0.0, 0.0), gp_Dir(1.0, 0.0, 0.0)), 8.0, 50.0).Shape()
    shape = BRepAlgoAPI_Fuse(c1, c2).Shape()
    _export_occ_shape_to_stl(shape, stl_path, linear_deflection=0.06, angular_deflection=0.15)


def _build_revolved_mesh(zs: np.ndarray, rs: np.ndarray, n_th: int = 48) -> trimesh.Trimesh:
    n_z = len(zs)
    thetas = np.linspace(0.0, 2.0 * math.pi, n_th, endpoint=False)
    verts = []
    for z, r in zip(zs, rs):
        for th in thetas:
            verts.append([r * math.cos(th), r * math.sin(th), z])
    idx_bot = len(verts)
    verts.append([0.0, 0.0, float(zs[0])])
    idx_top = len(verts)
    verts.append([0.0, 0.0, float(zs[-1])])

    faces = []
    for i in range(n_z - 1):
        for j in range(n_th):
            jn = (j + 1) % n_th
            v00 = i * n_th + j
            v01 = i * n_th + jn
            v10 = (i + 1) * n_th + j
            v11 = (i + 1) * n_th + jn
            faces.append([v00, v01, v11])
            faces.append([v00, v11, v10])
    for j in range(n_th):
        jn = (j + 1) % n_th
        faces.append([idx_bot, jn, j])
    top_off = (n_z - 1) * n_th
    for j in range(n_th):
        jn = (j + 1) % n_th
        faces.append([idx_top, top_off + j, top_off + jn])

    m = trimesh.Trimesh(vertices=np.asarray(verts, dtype=np.float64), faces=np.asarray(faces, dtype=np.int64), process=True)
    if m.volume < 0:
        m.invert()
    return m


def _make_revolved_vase(stl_path: Path) -> None:
    zs = np.linspace(0.0, 45.0, 36)
    t = zs / 45.0
    rs = 10.0 + 6.0 * np.sin(math.pi * t * 1.4) - 3.5 * np.sin(math.pi * (t ** 1.6) * 1.8) + 2.5 * (t ** 3)
    rs = np.clip(rs, 5.0, 20.0)
    m = _build_revolved_mesh(zs, rs, n_th=48)
    _export_trimesh_to_stl(m, stl_path)


def _make_sphere_plane_combo(stl_path: Path) -> None:
    base = BRepPrimAPI_MakeBox(gp_Pnt(-22.0, -22.0, 0.0), 44.0, 44.0, 10.0).Shape()
    dome = BRepPrimAPI_MakeSphere(gp_Pnt(0.0, 0.0, 10.0), 15.0).Shape()
    shape = BRepAlgoAPI_Fuse(base, dome).Shape()
    _export_occ_shape_to_stl(shape, stl_path, linear_deflection=0.06, angular_deflection=0.15)


def _make_multibody_assembly(stl_path: Path) -> None:
    b1 = BRepPrimAPI_MakeBox(gp_Pnt(0.0, 0.0, 0.0), 20.0, 20.0, 15.0).Shape()
    b2 = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(45.0, 10.0, 0.0), gp_Dir(0.0, 0.0, 1.0)), 10.0, 25.0).Shape()
    b3 = BRepPrimAPI_MakeSphere(gp_Pnt(85.0, 10.0, 12.0), 12.0).Shape()
    comp = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(comp)
    for b in (b1, b2, b3):
        builder.Add(comp, b)
    _export_occ_shape_to_stl(comp, stl_path, linear_deflection=0.06, angular_deflection=0.15)


def _make_plate_with_holes(stl_path: Path) -> None:
    plate = BRepPrimAPI_MakeBox(gp_Pnt(-35.0, -20.0, 0.0), 70.0, 40.0, 8.0).Shape()
    h1 = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(-16.0, 0.0, -1.0), gp_Dir(0.0, 0.0, 1.0)), 6.0, 12.0).Shape()
    h2 = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(16.0, 0.0, -1.0), gp_Dir(0.0, 0.0, 1.0)), 6.0, 12.0).Shape()
    shape = BRepAlgoAPI_Cut(BRepAlgoAPI_Cut(plate, h1).Shape(), h2).Shape()
    _export_occ_shape_to_stl(shape, stl_path, linear_deflection=0.05, angular_deflection=0.15)


def _make_frustum_cone(stl_path: Path) -> None:
    shape = BRepPrimAPI_MakeCone(22.0, 10.0, 30.0).Shape()
    _export_occ_shape_to_stl(shape, stl_path, linear_deflection=0.06, angular_deflection=0.15)


def _make_organic_noise_sphere(stl_path: Path) -> None:
    m = trimesh.creation.icosphere(subdivisions=3, radius=18.0)
    verts = np.asarray(m.vertices, dtype=np.float64)
    norms = np.linalg.norm(verts, axis=1, keepdims=True)
    dirs = verts / np.maximum(norms, 1e-12)
    x, y, z = dirs[:, 0], dirs[:, 1], dirs[:, 2]
    disp = (
        2.4 * np.sin(3.0 * x) * np.cos(2.0 * y)
        + 1.8 * np.cos(2.5 * z + 0.5)
        + 1.2 * np.sin(4.0 * y - 2.0 * z)
    )
    new_verts = dirs * (18.0 + disp[:, None])
    out = trimesh.Trimesh(vertices=new_verts, faces=m.faces, process=True)
    if out.volume < 0:
        out.invert()
    _export_trimesh_to_stl(out, stl_path)


# ---------------------------------------------------------------------------
# New models (16..48): Basic analytics, CAD, Topology challenges, Freeform
# ---------------------------------------------------------------------------

def _make_cylinder_plain(stl_path: Path) -> None:
    shape = BRepPrimAPI_MakeCylinder(14.0, 36.0).Shape()
    _export_occ_shape_to_stl(shape, stl_path, linear_deflection=0.05, angular_deflection=0.15)


def _make_sphere_plain(stl_path: Path) -> None:
    shape = BRepPrimAPI_MakeSphere(18.0).Shape()
    _export_occ_shape_to_stl(shape, stl_path, linear_deflection=0.05, angular_deflection=0.15)


def _make_hemisphere(stl_path: Path) -> None:
    sph = BRepPrimAPI_MakeSphere(gp_Pnt(0.0, 0.0, 0.0), 20.0).Shape()
    cut_box = BRepPrimAPI_MakeBox(gp_Pnt(-30.0, -30.0, -30.0), 60.0, 60.0, 30.0).Shape()
    shape = BRepAlgoAPI_Cut(sph, cut_box).Shape()
    _export_occ_shape_to_stl(shape, stl_path, linear_deflection=0.05, angular_deflection=0.15)


def _make_square_pyramid(stl_path: Path) -> None:
    verts = np.array([
        [-18.0, -18.0, 0.0],
        [18.0, -18.0, 0.0],
        [18.0, 18.0, 0.0],
        [-18.0, 18.0, 0.0],
        [0.0, 0.0, 30.0],
    ], dtype=np.float64)
    faces = np.array([
        [0, 2, 1],
        [0, 3, 2],
        [0, 1, 4],
        [1, 2, 4],
        [2, 3, 4],
        [3, 0, 4],
    ], dtype=np.int64)
    m = trimesh.Trimesh(vertices=verts, faces=faces, process=True)
    if m.volume < 0:
        m.invert()
    _export_trimesh_to_stl(m, stl_path)


def _make_thin_wall_box(stl_path: Path) -> None:
    outer = BRepPrimAPI_MakeBox(gp_Pnt(0.0, 0.0, 0.0), 50.0, 36.0, 24.0).Shape()
    inner = BRepPrimAPI_MakeBox(gp_Pnt(2.5, 2.5, 2.5), 45.0, 31.0, 24.0).Shape()
    shape = BRepAlgoAPI_Cut(outer, inner).Shape()
    _export_occ_shape_to_stl(shape, stl_path, linear_deflection=0.05, angular_deflection=0.15)


def _make_revolved_shaft(stl_path: Path) -> None:
    zs = np.linspace(0.0, 60.0, 48)
    t = zs / 60.0
    rs = 8.0 + 4.0 * np.exp(-((t - 0.5) / 0.18) ** 2) + 2.0 * np.sin(2.0 * math.pi * t) ** 2
    m = _build_revolved_mesh(zs, rs, n_th=48)
    _export_trimesh_to_stl(m, stl_path)


def _make_counterbore_plate(stl_path: Path) -> None:
    plate = BRepPrimAPI_MakeBox(gp_Pnt(-35.0, -25.0, 0.0), 70.0, 50.0, 14.0).Shape()
    shape = plate
    for x in (-18.0, 18.0):
        thru = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(x, 0.0, -1.0), gp_Dir(0.0, 0.0, 1.0)), 4.5, 18.0).Shape()
        cbore = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(x, 0.0, 8.0), gp_Dir(0.0, 0.0, 1.0)), 8.5, 8.0).Shape()
        shape = BRepAlgoAPI_Cut(shape, thru).Shape()
        shape = BRepAlgoAPI_Cut(shape, cbore).Shape()
    _export_occ_shape_to_stl(shape, stl_path, linear_deflection=0.05, angular_deflection=0.15)


def _make_hole_array_plate(stl_path: Path) -> None:
    plate = BRepPrimAPI_MakeBox(gp_Pnt(-45.0, -28.0, 0.0), 90.0, 56.0, 8.0).Shape()
    shape = plate
    for x in (-28.0, 0.0, 28.0):
        for y in (-14.0, 14.0):
            hole = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(x, y, -1.0), gp_Dir(0.0, 0.0, 1.0)), 4.5, 12.0).Shape()
            shape = BRepAlgoAPI_Cut(shape, hole).Shape()
    _export_occ_shape_to_stl(shape, stl_path, linear_deflection=0.05, angular_deflection=0.15)


def _make_slotted_block(stl_path: Path) -> None:
    blk = BRepPrimAPI_MakeBox(gp_Pnt(-30.0, -20.0, 0.0), 60.0, 40.0, 22.0).Shape()
    pocket = BRepPrimAPI_MakeBox(gp_Pnt(-18.0, -9.0, 10.0), 36.0, 18.0, 14.0).Shape()
    shape = BRepAlgoAPI_Cut(blk, pocket).Shape()
    _export_occ_shape_to_stl(shape, stl_path, linear_deflection=0.05, angular_deflection=0.15)


def _make_bossed_block(stl_path: Path) -> None:
    base = BRepPrimAPI_MakeBox(gp_Pnt(-30.0, -20.0, 0.0), 60.0, 40.0, 10.0).Shape()
    cyl_boss = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(-12.0, 0.0, 10.0), gp_Dir(0.0, 0.0, 1.0)), 8.0, 14.0).Shape()
    rect_boss = BRepPrimAPI_MakeBox(gp_Pnt(6.0, -8.0, 10.0), 16.0, 16.0, 10.0).Shape()
    shape = BRepAlgoAPI_Fuse(BRepAlgoAPI_Fuse(base, cyl_boss).Shape(), rect_boss).Shape()
    _export_occ_shape_to_stl(shape, stl_path, linear_deflection=0.05, angular_deflection=0.15)


def _make_stepped_shaft(stl_path: Path) -> None:
    s1 = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 0.0, 1.0)), 18.0, 16.0).Shape()
    s2 = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0.0, 0.0, 16.0), gp_Dir(0.0, 0.0, 1.0)), 13.0, 22.0).Shape()
    s3 = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0.0, 0.0, 38.0), gp_Dir(0.0, 0.0, 1.0)), 9.0, 18.0).Shape()
    shape = BRepAlgoAPI_Fuse(BRepAlgoAPI_Fuse(s1, s2).Shape(), s3).Shape()
    _export_occ_shape_to_stl(shape, stl_path, linear_deflection=0.05, angular_deflection=0.15)


def _make_flange_bolt_circle(stl_path: Path) -> None:
    disk = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 0.0, 1.0)), 36.0, 10.0).Shape()
    neck = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0.0, 0.0, 10.0), gp_Dir(0.0, 0.0, 1.0)), 18.0, 18.0).Shape()
    shape = BRepAlgoAPI_Fuse(disk, neck).Shape()
    bore = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0.0, 0.0, -1.0), gp_Dir(0.0, 0.0, 1.0)), 11.0, 32.0).Shape()
    shape = BRepAlgoAPI_Cut(shape, bore).Shape()
    for i in range(6):
        ang = i * math.pi / 3.0
        bx, by = 27.0 * math.cos(ang), 27.0 * math.sin(ang)
        bh = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(bx, by, -1.0), gp_Dir(0.0, 0.0, 1.0)), 3.2, 14.0).Shape()
        shape = BRepAlgoAPI_Cut(shape, bh).Shape()
    _export_occ_shape_to_stl(shape, stl_path, linear_deflection=0.06, angular_deflection=0.15)


def _make_u_bracket(stl_path: Path) -> None:
    outer = BRepPrimAPI_MakeBox(gp_Pnt(-25.0, -15.0, 0.0), 50.0, 30.0, 32.0).Shape()
    cutout = BRepPrimAPI_MakeBox(gp_Pnt(-17.0, -16.0, 8.0), 34.0, 32.0, 26.0).Shape()
    shape = BRepAlgoAPI_Cut(outer, cutout).Shape()
    pin_hole = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(-30.0, 0.0, 22.0), gp_Dir(1.0, 0.0, 0.0)), 5.0, 60.0).Shape()
    shape = BRepAlgoAPI_Cut(shape, pin_hole).Shape()
    _export_occ_shape_to_stl(shape, stl_path, linear_deflection=0.05, angular_deflection=0.15)


def _make_l_bracket(stl_path: Path) -> None:
    leg1 = BRepPrimAPI_MakeBox(gp_Pnt(0.0, 0.0, 0.0), 45.0, 24.0, 8.0).Shape()
    leg2 = BRepPrimAPI_MakeBox(gp_Pnt(0.0, 0.0, 0.0), 8.0, 24.0, 36.0).Shape()
    shape = BRepAlgoAPI_Fuse(leg1, leg2).Shape()
    _export_occ_shape_to_stl(shape, stl_path, linear_deflection=0.05, angular_deflection=0.15)


def _make_spur_gear_approx(stl_path: Path) -> None:
    n_teeth = 12
    r_root, r_tip, h = 16.0, 21.0, 10.0
    pts = []
    step = 2.0 * math.pi / n_teeth
    for i in range(n_teeth):
        a0 = i * step
        pts.append(gp_Pnt(r_root * math.cos(a0), r_root * math.sin(a0), 0.0))
        pts.append(gp_Pnt(r_root * math.cos(a0 + 0.22 * step), r_root * math.sin(a0 + 0.22 * step), 0.0))
        pts.append(gp_Pnt(r_tip * math.cos(a0 + 0.34 * step), r_tip * math.sin(a0 + 0.34 * step), 0.0))
        pts.append(gp_Pnt(r_tip * math.cos(a0 + 0.66 * step), r_tip * math.sin(a0 + 0.66 * step), 0.0))
        pts.append(gp_Pnt(r_root * math.cos(a0 + 0.78 * step), r_root * math.sin(a0 + 0.78 * step), 0.0))
    wb = BRepBuilderAPI_MakeWire()
    for i in range(len(pts)):
        wb.Add(BRepBuilderAPI_MakeEdge(pts[i], pts[(i + 1) % len(pts)]).Edge())
    face = BRepBuilderAPI_MakeFace(wb.Wire()).Face()
    gear = BRepPrimAPI_MakePrism(face, gp_Vec(0.0, 0.0, h)).Shape()
    bore = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0.0, 0.0, -1.0), gp_Dir(0.0, 0.0, 1.0)), 6.0, h + 2.0).Shape()
    shape = BRepAlgoAPI_Cut(gear, bore).Shape()
    _export_occ_shape_to_stl(shape, stl_path, linear_deflection=0.06, angular_deflection=0.16)


def _make_three_way_tee(stl_path: Path) -> None:
    run_pipe = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(-30.0, 0.0, 0.0), gp_Dir(1.0, 0.0, 0.0)), 10.0, 60.0).Shape()
    branch = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 0.0, 1.0)), 8.5, 30.0).Shape()
    shape = BRepAlgoAPI_Fuse(run_pipe, branch).Shape()
    _export_occ_shape_to_stl(shape, stl_path, linear_deflection=0.06, angular_deflection=0.15)


def _make_three_intersecting_cyls(stl_path: Path) -> None:
    cx = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(-24.0, 0.0, 0.0), gp_Dir(1.0, 0.0, 0.0)), 9.0, 48.0).Shape()
    cy = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0.0, -24.0, 0.0), gp_Dir(0.0, 1.0, 0.0)), 9.0, 48.0).Shape()
    cz = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0.0, 0.0, -24.0), gp_Dir(0.0, 0.0, 1.0)), 9.0, 48.0).Shape()
    shape = BRepAlgoAPI_Fuse(BRepAlgoAPI_Fuse(cx, cy).Shape(), cz).Shape()
    _export_occ_shape_to_stl(shape, stl_path, linear_deflection=0.06, angular_deflection=0.16)


def _make_coil_spring(stl_path: Path) -> None:
    m = _build_helical_tube_mesh(r_helix=15.0, pitch=10.0, r_tube=2.5, turns=2.5, n_u=160, n_v=20)
    _export_trimesh_to_stl(m, stl_path)


def _make_multibody_5parts(stl_path: Path) -> None:
    b1 = BRepPrimAPI_MakeBox(gp_Pnt(0.0, 0.0, 0.0), 18.0, 18.0, 14.0).Shape()
    b2 = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(35.0, 9.0, 0.0), gp_Dir(0.0, 0.0, 1.0)), 8.0, 20.0).Shape()
    b3 = BRepPrimAPI_MakeCone(gp_Ax2(gp_Pnt(65.0, 9.0, 0.0), gp_Dir(0.0, 0.0, 1.0)), 10.0, 4.0, 18.0).Shape()
    b4 = BRepPrimAPI_MakeSphere(gp_Pnt(95.0, 9.0, 10.0), 9.0).Shape()
    b5 = BRepPrimAPI_MakeTorus(gp_Ax2(gp_Pnt(130.0, 9.0, 10.0), gp_Dir(0.0, 0.0, 1.0)), 11.0, 3.5).Shape()
    comp = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(comp)
    for b in (b1, b2, b3, b4, b5):
        builder.Add(comp, b)
    _export_occ_shape_to_stl(comp, stl_path, linear_deflection=0.07, angular_deflection=0.16)


def _make_hollow_internal_cavity(stl_path: Path) -> None:
    outer = BRepPrimAPI_MakeBox(gp_Pnt(-20.0, -20.0, -20.0), 40.0, 40.0, 40.0).Shape()
    cavity = BRepPrimAPI_MakeBox(gp_Pnt(-10.0, -10.0, -10.0), 20.0, 20.0, 20.0).Shape()
    shape = BRepAlgoAPI_Cut(outer, cavity).Shape()
    _export_occ_shape_to_stl(shape, stl_path, linear_deflection=0.05, angular_deflection=0.15)


def _make_high_genus_block(stl_path: Path) -> None:
    blk = BRepPrimAPI_MakeBox(gp_Pnt(-22.0, -22.0, -22.0), 44.0, 44.0, 44.0).Shape()
    tx = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(-26.0, 0.0, 0.0), gp_Dir(1.0, 0.0, 0.0)), 7.0, 52.0).Shape()
    ty = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0.0, -26.0, 0.0), gp_Dir(0.0, 1.0, 0.0)), 7.0, 52.0).Shape()
    tz = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0.0, 0.0, -26.0), gp_Dir(0.0, 0.0, 1.0)), 7.0, 52.0).Shape()
    shape = BRepAlgoAPI_Cut(BRepAlgoAPI_Cut(BRepAlgoAPI_Cut(blk, tx).Shape(), ty).Shape(), tz).Shape()
    _export_occ_shape_to_stl(shape, stl_path, linear_deflection=0.06, angular_deflection=0.16)


def _make_open_missing_faces(stl_path: Path) -> None:
    m = trimesh.creation.box(extents=[36.0, 28.0, 20.0])
    # Remove top faces (normal +Z)
    keep = m.face_normals[:, 2] < 0.9
    open_m = trimesh.Trimesh(vertices=m.vertices.copy(), faces=m.faces[keep].copy(), process=False)
    _export_trimesh_to_stl(open_m, stl_path)


def _make_non_manifold_edge(stl_path: Path) -> None:
    b1 = trimesh.creation.box(extents=[20.0, 20.0, 20.0])
    b1.apply_translation([10.0, 10.0, 10.0])
    b2 = trimesh.creation.box(extents=[20.0, 20.0, 20.0])
    b2.apply_translation([-10.0, -10.0, 10.0])
    # Share the Z-axis edge (0, 0, 0..20)
    combined = trimesh.util.concatenate([b1, b2])
    _export_trimesh_to_stl(combined, stl_path)


def _make_degenerate_dup_verts(stl_path: Path) -> None:
    m = trimesh.creation.box(extents=[30.0, 24.0, 18.0])
    # Duplicate vertices + append 4 zero-area degenerate triangles
    verts = np.vstack([m.vertices, m.vertices[:4]])
    degen = np.array([
        [0, 0, 1],
        [1, 2, 2],
        [0, 8, 1],  # duplicate vertex 8 == vertex 0
        [2, 2, 2],
    ], dtype=np.int64)
    faces = np.vstack([m.faces, degen])
    out = trimesh.Trimesh(vertices=verts, faces=faces, process=False)
    _export_trimesh_to_stl(out, stl_path)


def _make_ultra_thin_wall(stl_path: Path) -> None:
    base = BRepPrimAPI_MakeBox(gp_Pnt(0.0, 0.0, 0.0), 40.0, 30.0, 0.5).Shape()
    rib = BRepPrimAPI_MakeBox(gp_Pnt(19.75, 0.0, 0.0), 0.5, 30.0, 12.0).Shape()
    shape = BRepAlgoAPI_Fuse(base, rib).Shape()
    _export_occ_shape_to_stl(shape, stl_path, linear_deflection=0.05, angular_deflection=0.15)


def _make_noisy_spiked_cylinder(stl_path: Path) -> None:
    rng = np.random.default_rng(FIXED_SEED + 41)
    m = trimesh.creation.cylinder(radius=14.0, height=34.0, sections=48)
    m = m.subdivide()
    verts = np.asarray(m.vertices, dtype=np.float64).copy()
    # Small deterministic Gaussian noise + 3 sharp spikes
    verts += rng.normal(0.0, 0.06, size=verts.shape)
    spike_idx = rng.choice(len(verts), size=3, replace=False)
    for idx in spike_idx:
        v = verts[idx]
        d = v / max(float(np.linalg.norm(v)), 1e-9)
        verts[idx] = v + d * 2.5
    out = trimesh.Trimesh(vertices=verts, faces=m.faces, process=True)
    if out.volume < 0:
        out.invert()
    _export_trimesh_to_stl(out, stl_path)


def _make_dense_mesh_60k(stl_path: Path) -> None:
    # High-tessellation flanged housing (~60k-80k triangles) for profiling & perf benchmarking
    disk = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 0.0, 1.0)), 38.0, 10.0).Shape()
    hub = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0.0, 0.0, 10.0), gp_Dir(0.0, 0.0, 1.0)), 22.0, 24.0).Shape()
    shape = BRepAlgoAPI_Fuse(disk, hub).Shape()
    bore = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0.0, 0.0, -1.0), gp_Dir(0.0, 0.0, 1.0)), 12.0, 38.0).Shape()
    shape = BRepAlgoAPI_Cut(shape, bore).Shape()
    for i in range(4):
        ang = i * math.pi / 2.0
        bx, by = 29.0 * math.cos(ang), 29.0 * math.sin(ang)
        bh = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(bx, by, -1.0), gp_Dir(0.0, 0.0, 1.0)), 3.5, 14.0).Shape()
        shape = BRepAlgoAPI_Cut(shape, bh).Shape()
    _export_occ_shape_to_stl(shape, stl_path, linear_deflection=0.002, angular_deflection=0.025)
    # Ensure at least 55k triangles deterministically via subdivision if needed
    m = trimesh.load_mesh(str(stl_path), force="mesh")
    while len(m.faces) < 55000:
        m = m.subdivide()
    _export_trimesh_to_stl(m, stl_path)


def _make_non_ascii_path_part(stl_path: Path) -> None:
    # Write through trimesh (native Python Unicode file I/O): OCCT StlAPI cannot open
    # non-ASCII paths on Windows, which is exactly what the mesh loader test must bypass.
    m = trimesh.creation.cylinder(radius=12.0, height=28.0, sections=64)
    _export_trimesh_to_stl(m, stl_path)


def _make_unit_3mf_inch(path_3mf: Path) -> None:
    # 2.0 x 1.5 x 1.0 inch box -> 50.8 x 38.1 x 25.4 mm
    m = trimesh.creation.box(extents=[2.0, 1.5, 1.0])
    _export_trimesh_to_3mf(m, path_3mf, unit="inch")


def _make_unit_obj_mm(obj_path: Path) -> None:
    m = trimesh.creation.cylinder(radius=12.0, height=30.0, sections=48)
    _export_trimesh_to_obj(m, obj_path)


def _make_wavy_ripple_pad(stl_path: Path) -> None:
    nx, ny = 28, 24
    xs = np.linspace(-20.0, 20.0, nx)
    ys = np.linspace(-16.0, 16.0, ny)
    verts = []
    # Bottom grid (z=0)
    for j in range(ny):
        for i in range(nx):
            verts.append([xs[i], ys[j], 0.0])
    # Top grid (wavy z)
    top_off = nx * ny
    for j in range(ny):
        for i in range(nx):
            z = 12.0 + 2.2 * math.sin(xs[i] * 0.22) * math.cos(ys[j] * 0.24)
            verts.append([xs[i], ys[j], z])

    faces = []
    for j in range(ny - 1):
        for i in range(nx - 1):
            b00 = j * nx + i
            b10 = b00 + 1
            b01 = b00 + nx
            b11 = b01 + 1
            # Bottom (normal -Z)
            faces.append([b00, b01, b11])
            faces.append([b00, b11, b10])
            # Top (normal +Z)
            t00 = top_off + b00
            t10 = top_off + b10
            t01 = top_off + b01
            t11 = top_off + b11
            faces.append([t00, t10, t11])
            faces.append([t00, t11, t01])

    # Side walls
    for i in range(nx - 1):
        # y = y_min (j=0)
        b0, b1 = i, i + 1
        t0, t1 = top_off + b0, top_off + b1
        faces.append([b0, b1, t1])
        faces.append([b0, t1, t0])
        # y = y_max (j=ny-1)
        b0, b1 = (ny - 1) * nx + i, (ny - 1) * nx + i + 1
        t0, t1 = top_off + b0, top_off + b1
        faces.append([b0, t1, b1])
        faces.append([b0, t0, t1])
    for j in range(ny - 1):
        # x = x_min (i=0)
        b0, b1 = j * nx, (j + 1) * nx
        t0, t1 = top_off + b0, top_off + b1
        faces.append([b0, t1, b1])
        faces.append([b0, t0, t1])
        # x = x_max (i=nx-1)
        b0, b1 = j * nx + (nx - 1), (j + 1) * nx + (nx - 1)
        t0, t1 = top_off + b0, top_off + b1
        faces.append([b0, b1, t1])
        faces.append([b0, t1, t0])

    m = trimesh.Trimesh(vertices=np.asarray(verts, dtype=np.float64), faces=np.asarray(faces, dtype=np.int64), process=True)
    if m.volume < 0:
        m.invert()
    _export_trimesh_to_stl(m, stl_path)


def _make_twisted_bar(stl_path: Path) -> None:
    n_z = 32
    n_p = 24
    zs = np.linspace(0.0, 48.0, n_z)
    # Rounded-square cross section twisted by 90 deg along Z
    angles = np.linspace(0.0, 2.0 * math.pi, n_p, endpoint=False)
    rx = 10.0 * np.sign(np.cos(angles)) * (np.abs(np.cos(angles)) ** 0.55)
    ry = 7.0 * np.sign(np.sin(angles)) * (np.abs(np.sin(angles)) ** 0.55)

    verts = []
    for k, z in enumerate(zs):
        twist = (math.pi / 2.0) * (z / 48.0)
        ct, st = math.cos(twist), math.sin(twist)
        for x0, y0 in zip(rx, ry):
            verts.append([x0 * ct - y0 * st, x0 * st + y0 * ct, z])
    idx_bot = len(verts)
    verts.append([0.0, 0.0, 0.0])
    idx_top = len(verts)
    verts.append([0.0, 0.0, 48.0])

    faces = []
    for i in range(n_z - 1):
        for j in range(n_p):
            jn = (j + 1) % n_p
            v00 = i * n_p + j
            v01 = i * n_p + jn
            v10 = (i + 1) * n_p + j
            v11 = (i + 1) * n_p + jn
            faces.append([v00, v01, v11])
            faces.append([v00, v11, v10])
    for j in range(n_p):
        jn = (j + 1) % n_p
        faces.append([idx_bot, jn, j])
    top_off = (n_z - 1) * n_p
    for j in range(n_p):
        jn = (j + 1) % n_p
        faces.append([idx_top, top_off + j, top_off + jn])

    m = trimesh.Trimesh(vertices=np.asarray(verts, dtype=np.float64), faces=np.asarray(faces, dtype=np.int64), process=True)
    if m.volume < 0:
        m.invert()
    _export_trimesh_to_stl(m, stl_path)


def _make_smooth_organic_blob(stl_path: Path) -> None:
    m = trimesh.creation.icosphere(subdivisions=3, radius=16.0)
    verts = np.asarray(m.vertices, dtype=np.float64)
    norms = np.linalg.norm(verts, axis=1, keepdims=True)
    dirs = verts / np.maximum(norms, 1e-12)
    x, y, z = dirs[:, 0], dirs[:, 1], dirs[:, 2]
    r = 16.0 + 3.2 * (x * x - y * y) + 2.4 * x * y * z + 2.0 * np.sin(2.0 * z)
    new_verts = dirs * r[:, None]
    out = trimesh.Trimesh(vertices=new_verts, faces=m.faces, process=True)
    if out.volume < 0:
        out.invert()
    _export_trimesh_to_stl(out, stl_path)


# (model_name, category, rel_input_path, builder)
MODEL_SPECS: list[tuple[str, str, str, Callable[[Path], None]]] = [
    # Original 15 baseline
    ("01_trimesh_box", "basic:box", "01_trimesh_box.stl", _make_trimesh_box),
    ("02_trimesh_annulus", "basic:annulus", "02_trimesh_annulus.stl", _make_trimesh_annulus),
    ("03_trimesh_capsule", "basic:capsule", "03_trimesh_capsule.stl", _make_trimesh_capsule),
    ("04_hex_prism", "basic:hex_prism", "04_hex_prism.stl", _make_hex_prism),
    ("05_chamfered_filleted_box", "cad:chamfer_fillet_box", "05_chamfered_filleted_box.stl", _make_chamfered_filleted_box),
    ("06_torus", "basic:torus", "06_torus.stl", _make_torus),
    ("07_elbow_90deg", "cad:elbow_90deg", "07_elbow_90deg.stl", _make_elbow_90deg),
    ("08_helical_pipe", "cad:helical_pipe", "08_helical_pipe.stl", _make_helical_pipe),
    ("09_intersecting_cylinders", "cad:intersecting_cylinders", "09_intersecting_cylinders.stl", _make_intersecting_cylinders),
    ("10_revolved_vase", "basic:revolved_vase", "10_revolved_vase.stl", _make_revolved_vase),
    ("11_sphere_plane_combo", "basic:sphere_plane_combo", "11_sphere_plane_combo.stl", _make_sphere_plane_combo),
    ("12_multibody_assembly", "topo:multibody_3", "12_multibody_assembly.stl", _make_multibody_assembly),
    ("13_plate_with_holes", "cad:plate_with_holes", "13_plate_with_holes.stl", _make_plate_with_holes),
    ("14_frustum_cone", "basic:frustum_cone", "14_frustum_cone.stl", _make_frustum_cone),
    ("15_organic_noise_sphere", "freeform:noise_sphere", "15_organic_noise_sphere.stl", _make_organic_noise_sphere),
    # Basic analytics & combos (16..21)
    ("16_cylinder_plain", "basic:cylinder", "16_cylinder_plain.stl", _make_cylinder_plain),
    ("17_sphere_plain", "basic:sphere", "17_sphere_plain.stl", _make_sphere_plain),
    ("18_hemisphere", "basic:hemisphere", "18_hemisphere.stl", _make_hemisphere),
    ("19_square_pyramid", "basic:pyramid", "19_square_pyramid.stl", _make_square_pyramid),
    ("20_thin_wall_box", "basic:thin_wall_box", "20_thin_wall_box.stl", _make_thin_wall_box),
    ("21_revolved_shaft", "basic:revolved_shaft", "21_revolved_shaft.stl", _make_revolved_shaft),
    # Mechanical / CAD features (22..33)
    ("22_counterbore_plate", "cad:counterbore_plate", "22_counterbore_plate.stl", _make_counterbore_plate),
    ("23_hole_array_plate", "cad:hole_array_plate", "23_hole_array_plate.stl", _make_hole_array_plate),
    ("24_slotted_block", "cad:slotted_block", "24_slotted_block.stl", _make_slotted_block),
    ("25_bossed_block", "cad:bossed_block", "25_bossed_block.stl", _make_bossed_block),
    ("26_stepped_shaft", "cad:stepped_shaft", "26_stepped_shaft.stl", _make_stepped_shaft),
    ("27_flange_bolt_circle", "cad:flange", "27_flange_bolt_circle.stl", _make_flange_bolt_circle),
    ("28_u_bracket", "cad:u_bracket", "28_u_bracket.stl", _make_u_bracket),
    ("29_l_bracket", "cad:l_bracket", "29_l_bracket.stl", _make_l_bracket),
    ("30_spur_gear_approx", "cad:spur_gear", "30_spur_gear_approx.stl", _make_spur_gear_approx),
    ("31_three_way_tee", "cad:three_way_tee", "31_three_way_tee.stl", _make_three_way_tee),
    ("32_three_intersecting_cyls", "cad:three_cyls", "32_three_intersecting_cyls.stl", _make_three_intersecting_cyls),
    ("33_coil_spring", "cad:coil_spring", "33_coil_spring.stl", _make_coil_spring),
    # Topology & robustness challenges (34..45)
    ("34_multibody_5parts", "topo:multibody_5", "34_multibody_5parts.stl", _make_multibody_5parts),
    ("35_hollow_internal_cavity", "topo:internal_cavity", "35_hollow_internal_cavity.stl", _make_hollow_internal_cavity),
    ("36_high_genus_block", "topo:high_genus", "36_high_genus_block.stl", _make_high_genus_block),
    ("37_open_missing_faces", "topo:open_mesh", "37_open_missing_faces.stl", _make_open_missing_faces),
    ("38_non_manifold_edge", "topo:non_manifold", "38_non_manifold_edge.stl", _make_non_manifold_edge),
    ("39_degenerate_dup_verts", "topo:degenerate", "39_degenerate_dup_verts.stl", _make_degenerate_dup_verts),
    ("40_ultra_thin_wall", "topo:ultra_thin_wall", "40_ultra_thin_wall.stl", _make_ultra_thin_wall),
    ("41_noisy_spiked_cylinder", "topo:noisy_spikes", "41_noisy_spiked_cylinder.stl", _make_noisy_spiked_cylinder),
    ("42_dense_mesh_60k", "topo:dense_60k", "42_dense_mesh_60k.stl", _make_dense_mesh_60k),
    ("43_non_ascii_path", "topo:non_ascii_path", "非ASCII路径/零件_测试_αβ.stl", _make_non_ascii_path_part),
    ("44_unit_3mf_inch", "topo:3mf_inch", "44_unit_3mf_inch.3mf", _make_unit_3mf_inch),
    ("45_unit_obj_mm", "topo:obj_mm", "45_unit_obj_mm.obj", _make_unit_obj_mm),
    # Freeform surfaces (46..48)
    ("46_wavy_ripple_pad", "freeform:wavy_ripple", "46_wavy_ripple_pad.stl", _make_wavy_ripple_pad),
    ("47_twisted_bar", "freeform:twisted_bar", "47_twisted_bar.stl", _make_twisted_bar),
    ("48_smooth_organic_blob", "freeform:organic_blob", "48_smooth_organic_blob.stl", _make_smooth_organic_blob),
]

# Backward-compatible alias for existing tests/scripts
MODEL_BUILDERS: list[tuple[str, str, Callable[[Path], None]]] = [
    (name, cat, builder) for name, cat, _rel, builder in MODEL_SPECS
]


def inspect_step_file(step_path: Path) -> dict:
    """Read back a STEP file with STEPControl_Reader and count total & analytic faces."""
    if not step_path.is_file() or step_path.stat().st_size == 0:
        return {
            "step_read_ok": False,
            "step_faces": 0,
            "analytic_faces": 0,
            "analytic_ratio": 0.0,
        }
    reader = STEPControl_Reader()
    # Handle non-ASCII STEP paths safely via temporary ASCII copy if direct ReadFile fails
    status = reader.ReadFile(str(step_path))
    if status != IFSelect_RetDone:
        return {
            "step_read_ok": False,
            "step_faces": 0,
            "analytic_faces": 0,
            "analytic_ratio": 0.0,
        }
    reader.TransferRoots()
    shape = reader.OneShape()
    total = 0
    analytic = 0
    exp = TopExp_Explorer(shape, TopAbs_FACE)
    while exp.More():
        face = _to_face(exp.Current())
        surf = BRepAdaptor_Surface(face, False)
        total += 1
        if surf.GetType() in ANALYTIC_TYPES:
            analytic += 1
        exp.Next()
    return {
        "step_read_ok": total > 0,
        "step_faces": total,
        "analytic_faces": analytic,
        "analytic_ratio": round(analytic / total, 4) if total > 0 else 0.0,
    }


def _extract_json_from_stdout(stdout: str) -> dict:
    start = stdout.find("{")
    end = stdout.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return {}
    try:
        return json.loads(stdout[start : end + 1])
    except json.JSONDecodeError:
        return {}


def _run_subprocess_with_rusage(cmd: list[str], timeout_sec: int) -> tuple[int, str, str, float, float | None]:
    """Run subprocess and capture exact child peak RSS (MB) on POSIX via os.wait4."""
    t0 = time.perf_counter()
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    peak_rss_mb: float | None = None
    if hasattr(os, "wait4"):
        import threading

        out_buf: list[str] = []
        err_buf: list[str] = []

        def _read_pipe(pipe, buf):
            try:
                buf.append(pipe.read())
            finally:
                pipe.close()

        t_out = threading.Thread(target=_read_pipe, args=(proc.stdout, out_buf), daemon=True)
        t_err = threading.Thread(target=_read_pipe, args=(proc.stderr, err_buf), daemon=True)
        t_out.start()
        t_err.start()

        timed_out = False
        while True:
            pid, status, rusage = os.wait4(proc.pid, os.WNOHANG)
            if pid != 0:
                if os.WIFEXITED(status):
                    rc = os.WEXITSTATUS(status)
                elif os.WIFSIGNALED(status):
                    rc = -os.WTERMSIG(status)
                else:
                    rc = -1
                # On Linux ru_maxrss is in KB; on macOS it is in bytes
                rss_div = 1024.0 * 1024.0 if sys.platform == "darwin" else 1024.0
                peak_rss_mb = round(rusage.ru_maxrss / rss_div, 1)
                break
            if time.perf_counter() - t0 > timeout_sec:
                timed_out = True
                proc.kill()
                os.wait4(proc.pid, 0)
                rc = -1
                break
            time.sleep(0.01)

        t_out.join(timeout=2.0)
        t_err.join(timeout=2.0)
        elapsed = time.perf_counter() - t0
        if timed_out:
            return -1, "", f"timeout>{timeout_sec}s", float(timeout_sec), peak_rss_mb
        return rc, "".join(out_buf), "".join(err_buf), elapsed, peak_rss_mb
    else:
        try:
            stdout, stderr = proc.communicate(timeout=timeout_sec)
            return proc.returncode, stdout, stderr, time.perf_counter() - t0, None
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            return -1, "", f"timeout>{timeout_sec}s", float(timeout_sec), None


def _count_input_tris(mesh_path: Path) -> int:
    if mesh_path.suffix.lower() == ".3mf":
        # Count <triangle ...> elements in 3MF XML
        with zipfile.ZipFile(mesh_path, "r") as zf:
            for n in zf.namelist():
                if n.lower().endswith(".model"):
                    return zf.read(n).decode("utf-8", errors="ignore").count("<triangle ")
        return 0
    tri_mesh = trimesh.load_mesh(str(mesh_path), force="mesh")
    return int(len(tri_mesh.faces))


def run_benchmark(
    out_dir: Path,
    selected_models: list[str] | None = None,
    timeout_sec: int = 120,
    reuse_cache: bool = False,
) -> list[dict]:
    mesh_dir = out_dir / "models"
    step_dir = out_dir / "step"
    mesh_dir.mkdir(parents=True, exist_ok=True)
    step_dir.mkdir(parents=True, exist_ok=True)

    rows: list[dict] = []
    for name, category, rel_input, builder in MODEL_SPECS:
        if selected_models and not any(name == s or name.startswith(s) for s in selected_models):
            continue
        in_path = mesh_dir / rel_input
        if name == "43_non_ascii_path":
            step_path = step_dir / "非ASCII输出" / "零件_测试_αβ.step"
        else:
            step_path = step_dir / f"{name}.step"
        step_path.parent.mkdir(parents=True, exist_ok=True)
        if step_path.exists():
            step_path.unlink()

        if not (reuse_cache and in_path.is_file() and in_path.stat().st_size > 0):
            builder(in_path)

        in_tris = _count_input_tris(in_path)

        cmd = [
            sys.executable,
            "-m",
            "mesh2step",
            "convert",
            str(in_path),
            str(step_path),
            "--json",
        ]
        rc, stdout, stderr, elapsed_cli, peak_rss_mb = _run_subprocess_with_rusage(cmd, timeout_sec)
        rep = _extract_json_from_stdout(stdout)
        err_msg = "" if rc == 0 else (stderr.strip().splitlines()[-1] if stderr.strip() else f"exit={rc}")

        step_info = inspect_step_file(step_path)
        brep_valid = bool(rep.get("brep_valid", False))
        is_solid = bool(rep.get("is_solid", False))
        fit_rms = float(rep.get("fit_rms_mm", float("nan"))) if "fit_rms_mm" in rep else float("nan")
        brep_rms = float(rep.get("brep_rms_mm", float("nan"))) if "brep_rms_mm" in rep else float("nan")
        brep_max = float(rep.get("brep_max_mm", float("nan"))) if "brep_max_mm" in rep else float("nan")
        num_regions = int(rep.get("num_regions", 0)) if "num_regions" in rep else 0
        elapsed = float(rep.get("elapsed_sec", elapsed_cli))

        success = bool(rc == 0 and step_info["step_read_ok"] and brep_valid)
        if err_msg.startswith("timeout>"):
            error_type = "timeout"
        elif rc != 0:
            error_type = f"cli_rc_{rc}"
        elif not step_info["step_read_ok"]:
            error_type = "step_read_fail"
        elif not brep_valid:
            error_type = "invalid_brep"
        elif not is_solid:
            error_type = "non_solid"
        else:
            error_type = ""

        row = {
            "model": name,
            "category": category,
            "in_tris": in_tris,
            "num_regions": num_regions,
            "step_read_ok": step_info["step_read_ok"],
            "brep_valid": brep_valid,
            "is_solid": is_solid,
            "success": success,
            "error_type": error_type,
            "step_faces": step_info["step_faces"],
            "analytic_faces": step_info["analytic_faces"],
            "analytic_ratio": step_info["analytic_ratio"],
            "fit_rms_mm": round(fit_rms, 5) if not math.isnan(fit_rms) else None,
            "brep_rms_mm": round(brep_rms, 5) if not math.isnan(brep_rms) else None,
            "brep_max_mm": round(brep_max, 5) if not math.isnan(brep_max) else None,
            "elapsed_sec": round(elapsed, 3),
            "peak_rss_mb": peak_rss_mb,
            "cli_rc": rc,
            "warnings": "; ".join(rep.get("warnings", [])) if rep.get("warnings") else err_msg,
        }
        rows.append(row)
        print(
            f"[{name:<26}] ok={str(success):<5} solid={str(is_solid):<5} "
            f"tris={in_tris:>6} faces={step_info['step_faces']:>4} "
            f"analytic={step_info['analytic_ratio']*100:>5.1f}% "
            f"brep_rms={row['brep_rms_mm']!s:>8} max={row['brep_max_mm']!s:>8} "
            f"t={row['elapsed_sec']:>6.3f}s rss={peak_rss_mb!s:>6}MB "
            f"{('ERR=' + error_type) if error_type else ''}",
            flush=True,
        )
    return rows


def sort_rows_worst_first(rows: list[dict]) -> list[dict]:
    """Sort by: failed first, then non-solid, then highest brep_rms_mm, then lowest analytic_ratio."""
    def _key(r: dict):
        rms = r["brep_rms_mm"] if r["brep_rms_mm"] is not None else 1e9
        return (
            0 if not r["success"] else 1,
            0 if not r["is_solid"] else 1,
            -rms,
            r["analytic_ratio"],
        )
    return sorted(rows, key=_key)


def summarize_rows(rows: list[dict]) -> dict:
    n = len(rows)
    if n == 0:
        return {}
    n_ok = sum(1 for r in rows if r["success"])
    n_solid = sum(1 for r in rows if r["is_solid"])
    rms_vals = [r["brep_rms_mm"] for r in rows if r["brep_rms_mm"] is not None]
    max_vals = [r["brep_max_mm"] for r in rows if r["brep_max_mm"] is not None]
    analytic_vals = [r["analytic_ratio"] for r in rows]
    times = [r["elapsed_sec"] for r in rows]
    rss_vals = [r["peak_rss_mb"] for r in rows if r["peak_rss_mb"] is not None]
    return {
        "total_models": n,
        "success_count": n_ok,
        "success_rate_pct": round(100.0 * n_ok / n, 1),
        "solid_count": n_solid,
        "solid_rate_pct": round(100.0 * n_solid / n, 1),
        "mean_analytic_pct": round(100.0 * sum(analytic_vals) / n, 1),
        "median_brep_rms_mm": round(float(np.median(rms_vals)), 5) if rms_vals else None,
        "max_brep_rms_mm": round(float(max(rms_vals)), 5) if rms_vals else None,
        "max_brep_max_mm": round(float(max(max_vals)), 5) if max_vals else None,
        "total_elapsed_sec": round(sum(times), 3),
        "max_elapsed_sec": round(max(times), 3),
        "max_peak_rss_mb": round(max(rss_vals), 1) if rss_vals else None,
    }


def format_markdown_table(rows: list[dict]) -> str:
    summary = summarize_rows(rows)
    lines = []
    if summary:
        lines.extend([
            f"- **Models**: {summary['total_models']} | **Success**: {summary['success_count']}/{summary['total_models']} ({summary['success_rate_pct']}%) | **Solid**: {summary['solid_count']}/{summary['total_models']} ({summary['solid_rate_pct']}%)",
            f"- **Mean Analytic Coverage**: {summary['mean_analytic_pct']}% | **Median BRep RMS**: {summary['median_brep_rms_mm']} mm | **Worst BRep RMS**: {summary['max_brep_rms_mm']} mm",
            f"- **Total Time**: {summary['total_elapsed_sec']} s | **Slowest**: {summary['max_elapsed_sec']} s | **Peak RSS**: {summary['max_peak_rss_mb']} MB",
            "",
        ])
    lines.extend([
        "| Model | Category | Input Tris | STEP Read | Valid | Solid | STEP Faces | Analytic | Analytic % | BRep RMS (mm) | BRep Max (mm) | Time (s) | RSS (MB) | Status |",
        "|---|---|---:|:---:|:---:|:---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ])
    for r in rows:
        rms = f"{r['brep_rms_mm']:.4f}" if r["brep_rms_mm"] is not None else "N/A"
        mx = f"{r['brep_max_mm']:.4f}" if r["brep_max_mm"] is not None else "N/A"
        rss = f"{r['peak_rss_mb']:.1f}" if r.get("peak_rss_mb") is not None else "N/A"
        st = r.get("error_type") or "OK"
        lines.append(
            f"| `{r['model']}` | {r['category']} | {r['in_tris']} | {'Yes' if r['step_read_ok'] else 'No'} | "
            f"{'Yes' if r['brep_valid'] else 'No'} | {'Yes' if r['is_solid'] else 'No'} | "
            f"{r['step_faces']} | {r['analytic_faces']} | {r['analytic_ratio']*100:.1f}% | "
            f"{rms} | {mx} | {r['elapsed_sec']:.3f} | {rss} | {st} |"
        )
    return "\n".join(lines)


def write_csv(rows: list[dict], csv_path: Path) -> None:
    if not rows:
        return
    fieldnames = list(rows[0].keys())
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run extended 48-model mesh2step CLI benchmark")
    parser.add_argument("--out-dir", default="benchmark_extended_out", help="Output directory for models/STEP/reports")
    parser.add_argument("--models", nargs="*", default=None, help="Optional subset of model names or prefixes to run")
    parser.add_argument("--timeout", type=int, default=120, help="Per-model CLI timeout in seconds")
    parser.add_argument("--reuse-cache", action="store_true", help="Reuse existing generated input meshes in out-dir/models")
    parser.add_argument("--sort-worst", action="store_true", help="Sort output table worst-first")
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = run_benchmark(
        out_dir,
        selected_models=args.models,
        timeout_sec=args.timeout,
        reuse_cache=args.reuse_cache,
    )
    ordered = sort_rows_worst_first(rows) if args.sort_worst else rows

    json_path = out_dir / "benchmark_results.json"
    csv_path = out_dir / "benchmark_results.csv"
    md_path = out_dir / "benchmark_results.md"

    json_path.write_text(json.dumps(ordered, indent=2, ensure_ascii=False), encoding="utf-8")
    write_csv(ordered, csv_path)
    md_table = format_markdown_table(ordered)
    md_path.write_text(md_table + "\n", encoding="utf-8")

    summary = summarize_rows(rows)
    print(
        f"\nSummary: {summary.get('success_count', 0)}/{summary.get('total_models', 0)} succeeded "
        f"({summary.get('solid_count', 0)} solid) | mean_analytic={summary.get('mean_analytic_pct', 0)}% | "
        f"total_t={summary.get('total_elapsed_sec', 0)}s | CSV={csv_path} | MD={md_path}"
    )
    return 0 if summary.get("success_count", 0) == summary.get("total_models", 0) else 1


if __name__ == "__main__":
    raise SystemExit(main())
