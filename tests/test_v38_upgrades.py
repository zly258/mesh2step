"""Tests for Mesh2STEP v3.8.0: sewing hang guard, large-mesh faceted fast path, and Unicode OCCT paths."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from mesh2step import __version__
from mesh2step.core.occ_compat import ascii_temp_read_path, ascii_temp_write_path
from mesh2step.core.types import FaceRegion, MeshData, PipelineConfig, PrimitiveFit, PrimitiveType
from mesh2step.reconstructors.brep_builder import reconstruct_brep
from mesh2step.reconstructors.feature_surfaces import (
    _build_faceted_brep_faces,
    _simplify_region_tris_vertex_cluster,
)


def _make_grid_mesh(nx: int = 24, ny: int = 24, scale: float = 100.0) -> tuple[MeshData, FaceRegion]:
    xs = np.linspace(0.0, scale, nx + 1)
    ys = np.linspace(0.0, scale, ny + 1)
    xx, yy = np.meshgrid(xs, ys, indexing="ij")
    zz = np.sin(xx / max(scale, 1e-6) * np.pi) * np.cos(yy / max(scale, 1e-6) * np.pi) * (scale * 0.05)
    verts = np.column_stack([xx.ravel(), yy.ravel(), zz.ravel()])

    tris = []
    for i in range(nx):
        for j in range(ny):
            v00 = i * (ny + 1) + j
            v10 = (i + 1) * (ny + 1) + j
            v01 = i * (ny + 1) + (j + 1)
            v11 = (i + 1) * (ny + 1) + (j + 1)
            tris.append([v00, v10, v11])
            tris.append([v00, v11, v01])
    faces = np.asarray(tris, dtype=np.int64)
    p0 = verts[faces[:, 0]]
    p1 = verts[faces[:, 1]]
    p2 = verts[faces[:, 2]]
    cross = np.cross(p1 - p0, p2 - p0)
    norms = np.linalg.norm(cross, axis=1)
    normals = cross / np.maximum(norms[:, None], 1e-12)
    areas = 0.5 * norms
    centroids = (p0 + p1 + p2) / 3.0
    diag = float(np.linalg.norm(verts.max(axis=0) - verts.min(axis=0)))

    mesh = MeshData(
        vertices=verts,
        faces=faces,
        face_normals=normals,
        face_areas=areas,
        face_centroids=centroids,
        face_adjacency=np.zeros((0, 2), dtype=np.int64),
        face_adjacency_angles=np.zeros((0,), dtype=np.float64),
        face_adjacency_edges=np.zeros((0, 2), dtype=np.int64),
        sharp_edge_mask=np.zeros((0,), dtype=bool),
        bbox_diag=diag,
        is_watertight=False,
    )
    reg = FaceRegion(
        region_id=0,
        face_indices=np.arange(len(faces), dtype=np.int64),
        area=float(areas.sum()),
        mean_normal=np.array([0.0, 0.0, 1.0], dtype=np.float64),
        boundary_loops=[],
    )
    return mesh, reg


def test_version_is_380():
    assert __version__ == "3.10.0"


def test_ascii_temp_path_unicode_roundtrip(tmp_path: Path):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Reader, STEPControl_Writer

    cn_dir = tmp_path / "测试目录_中文"
    cn_file = cn_dir / "零件输出_测试.step"

    box = BRepPrimAPI_MakeBox(10.0, 20.0, 30.0).Shape()
    with ascii_temp_write_path(cn_file, prefix="mesh2step_v38_") as tmp_out:
        writer = STEPControl_Writer()
        writer.Transfer(box, STEPControl_AsIs)
        status = writer.Write(str(tmp_out))
        assert status == IFSelect_RetDone

    assert cn_file.exists()
    assert cn_file.stat().st_size > 100

    with ascii_temp_read_path(cn_file, prefix="mesh2step_v38_") as tmp_in:
        reader = STEPControl_Reader()
        assert reader.ReadFile(str(tmp_in)) == IFSelect_RetDone
        reader.TransferRoots()
        shape = reader.OneShape()
        assert not shape.IsNull()


def test_simplify_region_tris_bounded_output():
    mesh, reg = _make_grid_mesh(nx=24, ny=24, scale=100.0)
    assert len(mesh.faces) == 1152

    out_v, out_t = _simplify_region_tris_vertex_cluster(mesh.vertices, mesh.faces, target_tris=96)
    assert len(out_t) > 0
    assert len(out_t) <= 200
    assert len(out_v) > 0


def test_build_faceted_brep_faces_vectorized_and_degenerate_filter():
    mesh, reg = _make_grid_mesh(nx=8, ny=8, scale=50.0)
    deg_face = np.array([[0, 0, 1]], dtype=np.int64)
    mesh.faces = np.vstack([mesh.faces, deg_face])
    reg.face_indices = np.arange(len(mesh.faces), dtype=np.int64)

    built = _build_faceted_brep_faces(reg, mesh, mesh.vertices, max_tris=64)
    assert len(built) > 0
    assert len(built) <= 130


def test_reconstruct_brep_small_scale_sewing_guard():
    mesh, reg = _make_grid_mesh(nx=16, ny=16, scale=0.1)
    assert len(mesh.faces) == 512
    fit = PrimitiveFit(
        region_id=0,
        ptype=PrimitiveType.FREEFORM,
        params={},
        rms_error=0.01,
        max_error=0.02,
        inlier_ratio=1.0,
    )
    cfg = PipelineConfig()
    shape, info = reconstruct_brep(
        mesh, [reg], {0: fit}, cfg
    )
    assert shape is not None and not shape.IsNull()
    assert isinstance(info, dict)
    assert isinstance(info.get("brep_valid"), bool)
    assert info.get("is_solid") is False
    assert float(info.get("volume_mm3", 0.0)) >= 0.0
