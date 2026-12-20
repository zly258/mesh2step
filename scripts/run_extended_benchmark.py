#!/usr/bin/env python3
"""Extended 15-model mesh2step CLI benchmark suite.

Generates >=12 deterministic STL models (trimesh built-ins + procedural CAD/organic
shapes), invokes `python -m mesh2step convert <in> <out.step> --json` for each,
reads back the produced STEP via `STEPControl_Reader`, computes analytic surface
coverage, QA vertex error, and elapsed time, and outputs Markdown + CSV + JSON.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable

import numpy as np
import trimesh

from OCP.BRepAdaptor import BRepAdaptor_Surface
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
    BRepPrimAPI_MakeRevol,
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
from OCP.BRep import BRep_Builder
from OCP.gp import gp_Ax1, gp_Ax2, gp_Dir, gp_Pnt, gp_Vec


ANALYTIC_TYPES = {
    GeomAbs_Plane,
    GeomAbs_Cylinder,
    GeomAbs_Cone,
    GeomAbs_Sphere,
    GeomAbs_Torus,
}


def _export_occ_shape_to_stl(
    shape: TopoDS_Shape,
    stl_path: Path,
    linear_deflection: float = 0.08,
    angular_deflection: float = 0.18,
) -> None:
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
    mesh.export(str(stl_path), file_type="stl")
    if not stl_path.is_file() or stl_path.stat().st_size == 0:
        raise RuntimeError(f"Failed to export trimesh to STL: {stl_path}")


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
    # Fillet vertical edges (parallel to Z)
    fillet = BRepFilletAPI_MakeFillet(box)
    exp = TopExp_Explorer(box, TopAbs_EDGE)
    while exp.More():
        edge = (TopoDS.Edge_s if hasattr(TopoDS, 'Edge_s') else TopoDS.Edge)(exp.Current())
        from OCP.BRepAdaptor import BRepAdaptor_Curve
        curve = BRepAdaptor_Curve(edge)
        p0 = curve.Value(curve.FirstParameter())
        p1 = curve.Value(curve.LastParameter())
        dz = abs(p1.Z() - p0.Z())
        if dz > 15.0:
            fillet.Add(4.0, edge)
        exp.Next()
    filleted = fillet.Shape()

    # Chamfer top horizontal edges (z ~ 22)
    chamfer = BRepFilletAPI_MakeChamfer(filleted)
    exp2 = TopExp_Explorer(filleted, TopAbs_EDGE)
    while exp2.More():
        edge = (TopoDS.Edge_s if hasattr(TopoDS, 'Edge_s') else TopoDS.Edge)(exp2.Current())
        from OCP.BRepAdaptor import BRepAdaptor_Curve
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
    # 90-degree solid pipe elbow (quarter torus, angle = pi/2)
    shape = BRepPrimAPI_MakeTorus(gp_Ax2(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 0.0, 1.0)), 25.0, 8.0, math.pi / 2.0).Shape()
    _export_occ_shape_to_stl(shape, stl_path, linear_deflection=0.06, angular_deflection=0.15)


def _make_helical_pipe(stl_path: Path) -> None:
    # Procedural closed watertight helical tube (1.5 turns, R_helix=20, pitch=18, r_tube=4.0)
    n_u = 120
    n_v = 24
    r_helix = 20.0
    pitch = 18.0
    r_tube = 4.0
    turns = 1.5
    t_vals = np.linspace(0.0, 2.0 * math.pi * turns, n_u)
    theta_vals = np.linspace(0.0, 2.0 * math.pi, n_v, endpoint=False)

    verts = []
    for t in t_vals:
        c = np.array([r_helix * math.cos(t), r_helix * math.sin(t), pitch * t / (2.0 * math.pi)])
        tang = np.array([-r_helix * math.sin(t), r_helix * math.cos(t), pitch / (2.0 * math.pi)])
        tang = tang / np.linalg.norm(tang)
        # Normal pointing roughly radially inward
        rad = np.array([-math.cos(t), -math.sin(t), 0.0])
        rad = rad - np.dot(rad, tang) * tang
        rad = rad / np.linalg.norm(rad)
        binorm = np.cross(tang, rad)
        for th in theta_vals:
            p = c + r_tube * (math.cos(th) * rad + math.sin(th) * binorm)
            verts.append(p)

    # Start and end cap centers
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

    # Cap start (outward normal opposite tangent)
    for j in range(n_v):
        jn = (j + 1) % n_v
        faces.append([idx_start, jn, j])
    # Cap end
    base_end = (n_u - 1) * n_v
    for j in range(n_v):
        jn = (j + 1) % n_v
        faces.append([idx_end, base_end + j, base_end + jn])

    m = trimesh.Trimesh(vertices=np.asarray(verts, dtype=np.float64), faces=np.asarray(faces, dtype=np.int64), process=True)
    if m.volume < 0:
        m.invert()
    _export_trimesh_to_stl(m, stl_path)


def _make_intersecting_cylinders(stl_path: Path) -> None:
    c1 = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0.0, 0.0, -25.0), gp_Dir(0.0, 0.0, 1.0)), 10.0, 50.0).Shape()
    c2 = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(-25.0, 0.0, 0.0), gp_Dir(1.0, 0.0, 0.0)), 8.0, 50.0).Shape()
    shape = BRepAlgoAPI_Fuse(c1, c2).Shape()
    _export_occ_shape_to_stl(shape, stl_path, linear_deflection=0.06, angular_deflection=0.15)


def _make_revolved_vase(stl_path: Path) -> None:
    # Smooth vase profile revolved 360 deg around Z axis (closed watertight mesh)
    n_z = 36
    n_th = 48
    zs = np.linspace(0.0, 45.0, n_z)
    # Vase radius r(z): base 10, belly 16, neck 7, rim 11
    t = zs / 45.0
    rs = 10.0 + 6.0 * np.sin(math.pi * t * 1.4) - 3.5 * np.sin(math.pi * (t ** 1.6) * 1.8) + 2.5 * (t ** 3)
    rs = np.clip(rs, 5.0, 20.0)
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
    # Bottom cap
    for j in range(n_th):
        jn = (j + 1) % n_th
        faces.append([idx_bot, jn, j])
    # Top cap
    top_off = (n_z - 1) * n_th
    for j in range(n_th):
        jn = (j + 1) % n_th
        faces.append([idx_top, top_off + j, top_off + jn])

    m = trimesh.Trimesh(vertices=np.asarray(verts, dtype=np.float64), faces=np.asarray(faces, dtype=np.int64), process=True)
    if m.volume < 0:
        m.invert()
    _export_trimesh_to_stl(m, stl_path)


def _make_sphere_plane_combo(stl_path: Path) -> None:
    # Sphere sitting on / fused with a flat rectangular base (dome on plate)
    base = BRepPrimAPI_MakeBox(gp_Pnt(-22.0, -22.0, 0.0), 44.0, 44.0, 10.0).Shape()
    dome = BRepPrimAPI_MakeSphere(gp_Pnt(0.0, 0.0, 10.0), 15.0).Shape()
    shape = BRepAlgoAPI_Fuse(base, dome).Shape()
    _export_occ_shape_to_stl(shape, stl_path, linear_deflection=0.06, angular_deflection=0.15)


def _make_multibody_assembly(stl_path: Path) -> None:
    # 3 clearly separated disjoint bodies: Box + Cylinder + Sphere
    b1 = BRepPrimAPI_MakeBox(gp_Pnt(0.0, 0.0, 0.0), 20.0, 20.0, 15.0).Shape()
    b2 = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(45.0, 10.0, 0.0), gp_Dir(0.0, 0.0, 1.0)), 10.0, 25.0).Shape()
    b3 = BRepPrimAPI_MakeSphere(gp_Pnt(85.0, 10.0, 12.0), 12.0).Shape()
    comp = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(comp)
    builder.Add(comp, b1)
    builder.Add(comp, b2)
    builder.Add(comp, b3)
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
    # Deterministic smooth organic multi-harmonic deformation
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


MODEL_BUILDERS: list[tuple[str, str, Callable[[Path], None]]] = [
    ("01_trimesh_box", "trimesh:box", _make_trimesh_box),
    ("02_trimesh_annulus", "trimesh:annulus", _make_trimesh_annulus),
    ("03_trimesh_capsule", "trimesh:capsule", _make_trimesh_capsule),
    ("04_hex_prism", "procedural:hex_prism", _make_hex_prism),
    ("05_chamfered_filleted_box", "procedural:chamfer_fillet_box", _make_chamfered_filleted_box),
    ("06_torus", "procedural:torus", _make_torus),
    ("07_elbow_90deg", "procedural:elbow_90deg", _make_elbow_90deg),
    ("08_helical_pipe", "procedural:helical_pipe", _make_helical_pipe),
    ("09_intersecting_cylinders", "procedural:intersecting_cylinders", _make_intersecting_cylinders),
    ("10_revolved_vase", "procedural:revolved_vase", _make_revolved_vase),
    ("11_sphere_plane_combo", "procedural:sphere_plane_combo", _make_sphere_plane_combo),
    ("12_multibody_assembly", "procedural:multibody_assembly", _make_multibody_assembly),
    ("13_plate_with_holes", "procedural:plate_with_holes", _make_plate_with_holes),
    ("14_frustum_cone", "procedural:frustum_cone", _make_frustum_cone),
    ("15_organic_noise_sphere", "procedural:organic_noise_sphere", _make_organic_noise_sphere),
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
        face = (TopoDS.Face_s if hasattr(TopoDS, 'Face_s') else TopoDS.Face)(exp.Current())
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
    # OCCT may print messages before/after JSON; extract the outermost JSON object
    start = stdout.find("{")
    end = stdout.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return {}
    try:
        return json.loads(stdout[start : end + 1])
    except json.JSONDecodeError:
        return {}


def run_benchmark(
    out_dir: Path,
    selected_models: list[str] | None = None,
    timeout_sec: int = 120,
) -> list[dict]:
    stl_dir = out_dir / "stl"
    step_dir = out_dir / "step"
    stl_dir.mkdir(parents=True, exist_ok=True)
    step_dir.mkdir(parents=True, exist_ok=True)

    rows: list[dict] = []
    for name, category, builder in MODEL_BUILDERS:
        if selected_models and name not in selected_models:
            continue
        stl_path = stl_dir / f"{name}.stl"
        step_path = step_dir / f"{name}.step"
        builder(stl_path)

        tri_mesh = trimesh.load_mesh(str(stl_path), force="mesh")
        in_tris = int(len(tri_mesh.faces))

        cmd = [
            sys.executable,
            "-m",
            "mesh2step",
            "convert",
            str(stl_path),
            str(step_path),
            "--json",
        ]
        t0 = time.perf_counter()
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout_sec,
            )
            elapsed_cli = time.perf_counter() - t0
            rc = proc.returncode
            rep = _extract_json_from_stdout(proc.stdout)
            err_msg = "" if rc == 0 else (proc.stderr.strip().splitlines()[-1] if proc.stderr.strip() else f"exit={rc}")
        except subprocess.TimeoutExpired:
            elapsed_cli = float(timeout_sec)
            rc = -1
            rep = {}
            err_msg = f"timeout>{timeout_sec}s"

        step_info = inspect_step_file(step_path)
        brep_valid = bool(rep.get("brep_valid", False))
        is_solid = bool(rep.get("is_solid", False))
        fit_rms = float(rep.get("fit_rms_mm", float("nan"))) if "fit_rms_mm" in rep else float("nan")
        brep_rms = float(rep.get("brep_rms_mm", float("nan"))) if "brep_rms_mm" in rep else float("nan")
        brep_max = float(rep.get("brep_max_mm", float("nan"))) if "brep_max_mm" in rep else float("nan")
        num_regions = int(rep.get("num_regions", 0)) if "num_regions" in rep else 0
        elapsed = float(rep.get("elapsed_sec", elapsed_cli))

        success = bool(step_info["step_read_ok"] and brep_valid)
        row = {
            "model": name,
            "category": category,
            "in_tris": in_tris,
            "num_regions": num_regions,
            "step_read_ok": step_info["step_read_ok"],
            "brep_valid": brep_valid,
            "is_solid": is_solid,
            "success": success,
            "step_faces": step_info["step_faces"],
            "analytic_faces": step_info["analytic_faces"],
            "analytic_ratio": step_info["analytic_ratio"],
            "fit_rms_mm": round(fit_rms, 5) if not math.isnan(fit_rms) else None,
            "brep_rms_mm": round(brep_rms, 5) if not math.isnan(brep_rms) else None,
            "brep_max_mm": round(brep_max, 5) if not math.isnan(brep_max) else None,
            "elapsed_sec": round(elapsed, 3),
            "cli_rc": rc,
            "warnings": "; ".join(rep.get("warnings", [])) if rep.get("warnings") else err_msg,
        }
        rows.append(row)
        print(
            f"[{name:<26}] ok={str(success):<5} solid={str(is_solid):<5} "
            f"tris={in_tris:>5} faces={step_info['step_faces']:>4} "
            f"analytic={step_info['analytic_ratio']*100:>5.1f}% "
            f"brep_rms={row['brep_rms_mm']!s:>8} max={row['brep_max_mm']!s:>8} "
            f"t={row['elapsed_sec']:>6.3f}s",
            flush=True,
        )
    return rows


def sort_rows_worst_first(rows: list[dict]) -> list[dict]:
    """Sort by: failed first, then highest brep_rms_mm, then lowest analytic_ratio."""
    def _key(r: dict):
        rms = r["brep_rms_mm"] if r["brep_rms_mm"] is not None else 1e9
        return (
            0 if not r["success"] else 1,
            -rms,
            r["analytic_ratio"],
        )
    return sorted(rows, key=_key)


def format_markdown_table(rows: list[dict]) -> str:
    lines = [
        "| Model | Input Tris | STEP Read | Valid | Solid | STEP Faces | Analytic Faces | Analytic % | BRep RMS (mm) | BRep Max (mm) | Time (s) |",
        "|---|---:|:---:|:---:|:---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in rows:
        rms = f"{r['brep_rms_mm']:.4f}" if r["brep_rms_mm"] is not None else "N/A"
        mx = f"{r['brep_max_mm']:.4f}" if r["brep_max_mm"] is not None else "N/A"
        lines.append(
            f"| `{r['model']}` | {r['in_tris']} | {'Yes' if r['step_read_ok'] else 'No'} | "
            f"{'Yes' if r['brep_valid'] else 'No'} | {'Yes' if r['is_solid'] else 'No'} | "
            f"{r['step_faces']} | {r['analytic_faces']} | {r['analytic_ratio']*100:.1f}% | "
            f"{rms} | {mx} | {r['elapsed_sec']:.3f} |"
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
    parser = argparse.ArgumentParser(description="Run extended 15-model mesh2step CLI benchmark")
    parser.add_argument("--out-dir", default="benchmark_extended_out", help="Output directory for STL/STEP/reports")
    parser.add_argument("--models", nargs="*", default=None, help="Optional subset of model names to run")
    parser.add_argument("--timeout", type=int, default=120, help="Per-model CLI timeout in seconds")
    parser.add_argument("--sort-worst", action="store_true", help="Sort output table worst-first")
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = run_benchmark(out_dir, selected_models=args.models, timeout_sec=args.timeout)
    ordered = sort_rows_worst_first(rows) if args.sort_worst else rows

    json_path = out_dir / "benchmark_results.json"
    csv_path = out_dir / "benchmark_results.csv"
    md_path = out_dir / "benchmark_results.md"

    json_path.write_text(json.dumps(ordered, indent=2, ensure_ascii=False), encoding="utf-8")
    write_csv(ordered, csv_path)
    md_table = format_markdown_table(ordered)
    md_path.write_text(md_table + "\n", encoding="utf-8")

    n_ok = sum(1 for r in rows if r["success"])
    print(f"\nSummary: {n_ok}/{len(rows)} succeeded | CSV={csv_path} | MD={md_path}")
    return 0 if n_ok == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
