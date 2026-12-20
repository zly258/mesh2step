"""Regression tests for weaknesses exposed by the 15-model extended benchmark."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import trimesh

from OCP.BRep import BRep_Builder
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakeSphere
from OCP.GeomAbs import GeomAbs_Cylinder, GeomAbs_Plane, GeomAbs_Sphere
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_Reader
from OCP.StlAPI import StlAPI_Writer
from OCP.TopAbs import TopAbs_FACE, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Compound
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

from mesh2step.core.types import PipelineConfig
from mesh2step.pipeline import convert_mesh_to_step


def _as_face(shape):
    fn = getattr(TopoDS, "Face_s", None) or getattr(TopoDS, "Face")
    return fn(shape)


def _read_step_stats(step_path: Path) -> tuple[int, int, int]:
    """Return (num_solids, num_faces, num_analytic_faces) from a STEP file."""
    reader = STEPControl_Reader()
    assert reader.ReadFile(str(step_path)) == IFSelect_RetDone
    reader.TransferRoots()
    shape = reader.OneShape()

    solids = 0
    exp_s = TopExp_Explorer(shape, TopAbs_SOLID)
    while exp_s.More():
        solids += 1
        exp_s.Next()

    faces = 0
    analytic = 0
    exp_f = TopExp_Explorer(shape, TopAbs_FACE)
    while exp_f.More():
        surf = BRepAdaptor_Surface(_as_face(exp_f.Current()), False)
        faces += 1
        if surf.GetType() in (GeomAbs_Plane, GeomAbs_Cylinder, GeomAbs_Sphere):
            analytic += 1
        exp_f.Next()

    return solids, faces, analytic


def test_capsule_splits_into_analytic_cylinder_and_hemispheres(tmp_path: Path):
    """Smooth C1 capsule must split into 1 cylinder + 2 spherical caps (100% analytic, near-zero error)."""
    stl_path = tmp_path / "capsule.stl"
    step_path = tmp_path / "capsule.step"

    mesh = trimesh.creation.capsule(height=28.0, radius=10.0, count=[24, 48])
    mesh.export(str(stl_path), file_type="stl")

    report = convert_mesh_to_step(stl_path, step_path, PipelineConfig())
    solids, faces, analytic = _read_step_stats(step_path)

    assert report.brep_valid
    assert report.is_solid
    assert solids == 1
    assert faces == 3
    assert analytic == 3
    assert report.brep_rms_mm < 0.01
    assert report.brep_max_mm < 0.05


def test_multibody_assembly_with_standalone_sphere_solidifies_all_bodies(tmp_path: Path):
    """Multi-body mesh containing a closed single-face sphere must solidify all 3 bodies."""
    stl_path = tmp_path / "multibody.stl"
    step_path = tmp_path / "multibody.step"

    b1 = BRepPrimAPI_MakeBox(gp_Pnt(0.0, 0.0, 0.0), 20.0, 20.0, 15.0).Shape()
    b2 = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(45.0, 10.0, 0.0), gp_Dir(0.0, 0.0, 1.0)), 10.0, 25.0).Shape()
    b3 = BRepPrimAPI_MakeSphere(gp_Pnt(85.0, 10.0, 12.0), 12.0).Shape()
    comp = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(comp)
    builder.Add(comp, b1)
    builder.Add(comp, b2)
    builder.Add(comp, b3)

    BRepMesh_IncrementalMesh(comp, 0.06, False, 0.15, True).Perform()
    writer = StlAPI_Writer()
    if hasattr(writer, "SetASCIIMode"):
        writer.SetASCIIMode(False)
    else:
        writer.ASCIIMode = False
    assert writer.Write(comp, str(stl_path))

    report = convert_mesh_to_step(stl_path, step_path, PipelineConfig())
    solids, faces, analytic = _read_step_stats(step_path)

    assert report.brep_valid
    assert report.is_solid
    assert solids == 3
    assert faces == 10
    assert analytic == 10
    assert report.brep_rms_mm < 0.01


def test_organic_noise_sphere_bspline_accuracy_and_solid(tmp_path: Path):
    """Organic noise-deformed sphere should produce a valid closed solid with tight BSpline RMS (<0.18 mm)."""
    stl_path = tmp_path / "organic_sphere.stl"
    step_path = tmp_path / "organic_sphere.step"

    m = trimesh.creation.icosphere(subdivisions=3, radius=18.0)
    verts = np.asarray(m.vertices, dtype=np.float64)
    dirs = verts / np.maximum(np.linalg.norm(verts, axis=1, keepdims=True), 1e-12)
    x, y, z = dirs[:, 0], dirs[:, 1], dirs[:, 2]
    disp = (
        2.4 * np.sin(3.0 * x) * np.cos(2.0 * y)
        + 1.8 * np.cos(2.5 * z + 0.5)
        + 1.2 * np.sin(4.0 * y - 2.0 * z)
    )
    out = trimesh.Trimesh(vertices=dirs * (18.0 + disp[:, None]), faces=m.faces, process=True)
    if out.volume < 0:
        out.invert()
    out.export(str(stl_path), file_type="stl")

    report = convert_mesh_to_step(stl_path, step_path, PipelineConfig())
    solids, faces, _ = _read_step_stats(step_path)

    assert report.brep_valid
    assert report.is_solid
    assert solids == 1
    assert faces >= 12
    assert report.brep_rms_mm < 0.18
    assert report.brep_max_mm < 0.50
