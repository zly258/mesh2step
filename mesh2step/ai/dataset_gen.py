"""Automated STEP -> labeled triangle mesh dataset generator (ABC Dataset / OCCT compatible)."""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

from ..benchmark import build_benchmark_shapes
from ..core.occ_compat import (
    BACKEND,
    BRepFilletAPI_MakeFillet,
    BRepMesh_IncrementalMesh,
    BRepPrimAPI_MakeBox,
    BRepPrimAPI_MakeTorus,
    TopAbs_EDGE,
    TopAbs_FACE,
    TopExp_Explorer,
    TopoDS_Shape,
    as_edge,
)
from .features import CLASS_TO_ID

if BACKEND == "pythonocc-core":
    from OCC.Core.BRep import BRep_Tool
    from OCC.Core.BRepAdaptor import BRepAdaptor_Surface
    from OCC.Core.GeomAbs import (
        GeomAbs_Cone,
        GeomAbs_Cylinder,
        GeomAbs_Plane,
        GeomAbs_Sphere,
        GeomAbs_Torus,
    )
    from OCC.Core.IFSelect import IFSelect_RetDone
    from OCC.Core.STEPControl import STEPControl_Reader
    from OCC.Core.TopLoc import TopLoc_Location
    from OCC.Core.TopoDS import topods_Face as _as_face
else:
    from OCP.BRep import BRep_Tool
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import (
        GeomAbs_Cone,
        GeomAbs_Cylinder,
        GeomAbs_Plane,
        GeomAbs_Sphere,
        GeomAbs_Torus,
    )
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_Reader
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS

    def _as_face(shape):
        return TopoDS.Face_s(shape) if hasattr(TopoDS, "Face_s") else TopoDS.Face(shape)


def _classify_occt_face(face, fillet_radius_threshold: float = 6.0) -> int:
    """Map an OCCT TopoDS_Face's exact analytic surface type to a 7-class training ID."""
    surf = BRepAdaptor_Surface(face, True)
    stype = surf.GetType()
    if stype == GeomAbs_Plane:
        return CLASS_TO_ID["plane"]
    if stype == GeomAbs_Cylinder:
        cyl = surf.Cylinder()
        u_span = abs(surf.LastUParameter() - surf.FirstUParameter())
        if cyl.Radius() <= fillet_radius_threshold and u_span < np.deg2rad(135.0):
            return CLASS_TO_ID["fillet"]
        return CLASS_TO_ID["cylinder"]
    if stype == GeomAbs_Cone:
        return CLASS_TO_ID["cone"]
    if stype == GeomAbs_Sphere:
        return CLASS_TO_ID["sphere"]
    if stype == GeomAbs_Torus:
        tor = surf.Torus()
        major_r = tor.MajorRadius()
        minor_r = tor.MinorRadius()
        v_span = abs(surf.LastVParameter() - surf.FirstVParameter())
        # Major radius > 8 mm or non-narrow fillet band -> torus; small-radius narrow fillet -> fillet
        if major_r > 8.0 or minor_r > fillet_radius_threshold or v_span >= np.deg2rad(135.0):
            return CLASS_TO_ID["torus"]
        return CLASS_TO_ID["fillet"]
    return CLASS_TO_ID["freeform"]


def tessellate_shape_with_labels(
    shape: TopoDS_Shape,
    linear_deflection: float = 0.05,
    angular_deflection: float = 0.15,
    noise_sigma_mm: float = 0.0,
    seed: int = 0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Tessellate an OCCT shape and return (vertices, faces, primitive_labels, instance_ids)."""
    mesh_algo = BRepMesh_IncrementalMesh(shape, linear_deflection, False, angular_deflection, True)
    mesh_algo.Perform()

    all_verts: list[list[float]] = []
    all_faces: list[list[int]] = []
    prim_labels: list[int] = []
    inst_ids: list[int] = []

    exp = TopExp_Explorer(shape, TopAbs_FACE)
    face_inst = 0
    v_offset = 0

    while exp.More():
        face = _as_face(exp.Current())
        cls_id = _classify_occt_face(face)
        loc = TopLoc_Location()
        tri = BRep_Tool.Triangulation_s(face, loc) if hasattr(BRep_Tool, "Triangulation_s") else BRep_Tool.Triangulation(face, loc)

        if tri is not None:
            trsf = loc.Transformation()
            n_nodes = tri.NbNodes()
            for i in range(1, n_nodes + 1):
                pt = tri.Node(i).Transformed(trsf)
                all_verts.append([pt.X(), pt.Y(), pt.Z()])

            n_tris = tri.NbTriangles()
            is_rev = face.Orientation() == 1  # TopAbs_REVERSED
            for i in range(1, n_tris + 1):
                t = tri.Triangle(i)
                n1, n2, n3 = t.Get()
                if is_rev:
                    all_faces.append([v_offset + n1 - 1, v_offset + n3 - 1, v_offset + n2 - 1])
                else:
                    all_faces.append([v_offset + n1 - 1, v_offset + n2 - 1, v_offset + n3 - 1])
                prim_labels.append(cls_id)
                inst_ids.append(face_inst)

            v_offset += n_nodes
            face_inst += 1
        exp.Next()

    verts_arr = np.asarray(all_verts, dtype=np.float64)
    faces_arr = np.asarray(all_faces, dtype=np.int64)
    labels_arr = np.asarray(prim_labels, dtype=np.int64)
    inst_arr = np.asarray(inst_ids, dtype=np.int64)

    if noise_sigma_mm > 0.0 and len(verts_arr) > 0:
        rng = np.random.default_rng(seed)
        verts_arr = verts_arr + rng.normal(0.0, noise_sigma_mm, size=verts_arr.shape)

    return verts_arr, faces_arr, labels_arr, inst_arr


def _read_step_file(step_path: Path) -> TopoDS_Shape:
    reader = STEPControl_Reader()
    status = reader.ReadFile(str(step_path))
    if status != IFSelect_RetDone:
        raise RuntimeError(f"Failed reading STEP file: {step_path}")
    reader.TransferRoots()
    return reader.OneShape()


def _build_augmented_synthetic_shapes() -> list[tuple[str, TopoDS_Shape]]:
    """Build synthetic CAD corpus (10 base benchmark parts + filleted blocks + tori) for zero-download training."""
    shapes: list[tuple[str, TopoDS_Shape]] = [(n, s) for n, s, _ in build_benchmark_shapes()]

    # Add filleted mechanical blocks so the AI model learns fillet strips too
    for rad in (2.5, 4.0):
        box = BRepPrimAPI_MakeBox(40.0, 30.0, 20.0).Shape()
        fop = BRepFilletAPI_MakeFillet(box)
        exp = TopExp_Explorer(box, TopAbs_EDGE)
        added = 0
        while exp.More() and added < 2:
            fop.Add(rad, as_edge(exp.Current()))
            added += 1
            exp.Next()
        fop.Build()
        if fop.IsDone():
            shapes.append((f"filleted_box_r{rad:.1f}", fop.Shape()))

    # Add toroidal samples (compact 90-deg and 60-deg pipe elbows, major_r > 8 mm) for balanced torus class learning
    shapes.append(("torus_elbow90_r10_r3", BRepPrimAPI_MakeTorus(10.0, 3.0, math.pi / 2.0).Shape()))
    shapes.append(("torus_elbow60_r12_r4", BRepPrimAPI_MakeTorus(12.0, 4.0, math.pi / 3.0).Shape()))
    return shapes


def generate_labeled_dataset(
    out_dir: str | Path,
    step_dir: str | Path | None = None,
    deflections: tuple[float, ...] = (0.04, 0.08),
    noise_levels: tuple[float, ...] = (0.0, 0.015),
) -> list[dict]:
    """Generate labeled per-face .npz training samples from a STEP directory (e.g. ABC Dataset) or built-in CAD corpus."""
    root = Path(out_dir)
    root.mkdir(parents=True, exist_ok=True)

    sources: list[tuple[str, TopoDS_Shape]] = []
    if step_dir is not None:
        sdir = Path(step_dir)
        for sp in sorted(list(sdir.glob("*.step")) + list(sdir.glob("*.stp"))):
            sources.append((sp.stem, _read_step_file(sp)))
    if not sources:
        sources = _build_augmented_synthetic_shapes()

    manifest: list[dict] = []
    sample_idx = 0
    for name, shape in sources:
        for defl in deflections:
            for sigma in noise_levels:
                verts, faces, plabels, iids = tessellate_shape_with_labels(
                    shape,
                    linear_deflection=defl,
                    angular_deflection=0.15 if defl <= 0.05 else 0.25,
                    noise_sigma_mm=sigma,
                    seed=100 + sample_idx,
                )
                if len(faces) == 0:
                    continue
                sample_name = f"{name}_d{defl:.2f}_n{sigma:.3f}.npz"
                npz_path = root / sample_name
                np.savez_compressed(
                    npz_path,
                    vertices=verts,
                    faces=faces,
                    primitive_labels=plabels,
                    instance_ids=iids,
                )
                manifest.append(
                    {
                        "file": str(npz_path),
                        "source": name,
                        "num_faces": int(len(faces)),
                        "deflection": defl,
                        "noise_sigma_mm": sigma,
                    }
                )
                sample_idx += 1

    (root / "dataset_manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return manifest
