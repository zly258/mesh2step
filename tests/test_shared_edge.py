"""Shared-edge topology reconstruction tests."""

import numpy as np
import pytest

pytest.importorskip("OCP")

from mesh2step.core.types import FaceRegion, MeshData
from mesh2step.reconstructors.shared_edge import (
    _region_boundary_chains,
    free_edge_count,
    stitch_shared_edges,
)


def _mesh(vertices, faces, adjacency, adj_edges):
    vertices = np.array(vertices, dtype=np.float64)
    faces = np.array(faces, dtype=np.int64)
    return MeshData(
        vertices=vertices,
        faces=faces,
        face_normals=np.zeros((len(faces), 3)),
        face_areas=np.ones(len(faces)),
        face_centroids=np.zeros((len(faces), 3)),
        face_adjacency=np.array(adjacency, dtype=np.int64),
        face_adjacency_angles=np.zeros(len(adjacency)),
        face_adjacency_edges=np.array(adj_edges, dtype=np.int64),
        sharp_edge_mask=np.zeros(len(adjacency), dtype=bool),
        bbox_diag=10.0,
        is_watertight=False,
    )


def test_region_boundary_chains_split_at_junctions():
    # Two regions sharing a two-segment chain 1-2-3, plus a branch at 2
    # belonging to a third region, so 2 is a junction.
    vertices = [
        [0, 0, 0],
        [1, 0, 0],
        [2, 0, 0],
        [3, 0, 0],
        [1, 1, 0],
        [2, 1, 0],
        [2, -1, 0],
    ]
    faces = [[0, 1, 4], [1, 2, 5], [2, 3, 5], [1, 6, 2]]
    mesh = _mesh(
        vertices,
        faces,
        adjacency=[[0, 1], [0, 2], [1, 3]],
        adj_edges=[[1, 2], [2, 3], [1, 2]],
    )
    regions = [
        FaceRegion(0, np.array([0]), 1.0, np.array([0, 0, 1.0]),
                   boundary_loops=[np.array([0, 1, 2, 3])]),
        FaceRegion(1, np.array([1, 2]), 1.0, np.array([0, 0, 1.0]),
                   boundary_loops=[np.array([1, 2, 3])]),
        FaceRegion(2, np.array([3]), 1.0, np.array([0, 0, 1.0]),
                   boundary_loops=[np.array([1, 2, 6])]),
    ]
    chains = _region_boundary_chains(mesh, regions, mesh.vertices.copy())
    pair01 = [c for c in chains if c["regions"] == (0, 1)]
    # segment 2-3 is its own chain; 1-2 is shared with region 2 junction
    assert pair01
    assert all(c["length"] > 0 for c in chains)
    assert sum(c["length"] for c in pair01) == pytest.approx(2.0)


def test_stitch_shared_edges_cube_with_subdivided_face():
    from OCP.BRepBuilderAPI import (
        BRepBuilderAPI_MakeEdge,
        BRepBuilderAPI_MakeFace,
        BRepBuilderAPI_MakePolygon,
        BRepBuilderAPI_MakeWire,
        BRepBuilderAPI_Sewing,
    )
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    from OCP.gp import gp_Dir, gp_Pln, gp_Pnt

    def plane_face(points, normal):
        poly = BRepBuilderAPI_MakePolygon()
        for p in points:
            poly.Add(gp_Pnt(*p))
        poly.Close()
        pln = gp_Pln(gp_Pnt(*points[0]), gp_Dir(*normal))
        return BRepBuilderAPI_MakeFace(pln, poly.Wire(), True).Face()

    # unit cube, top face boundary subdivided with a mid-edge vertex offset
    # slightly outward so plain sewing at tight tolerance leaves it open
    s = 10.0
    faces = [
        plane_face([(0, 0, 0), (0, s, 0), (s, s, 0), (s, 0, 0)], (0, 0, -1)),
        plane_face([(0, 0, s), (s, 0, s), (s / 2, s, s), (0, s, s)], (0, 0, 1)),
        plane_face([(0, 0, 0), (s, 0, 0), (s, 0, s), (0, 0, s)], (0, -1, 0)),
        plane_face([(0, s, 0), (0, s, s), (s, s, s), (s, s, 0)], (0, 1, 0)),
        plane_face([(0, 0, 0), (0, 0, s), (0, s, s), (0, s, 0)], (-1, 0, 0)),
        plane_face([(s, 0, 0), (s, s, 0), (s, s, s), (s, 0, s)], (1, 0, 0)),
    ]
    assert free_edge_count(faces) > 0
    stitched, stats = stitch_shared_edges(faces, max_rounds=4)
    assert stats["free_after"] <= stats["free_before"]
    sew = BRepBuilderAPI_Sewing(0.05)
    for f in stitched:
        sew.Add(f)
    sew.Perform()
    out = sew.SewedShape()
    assert BRepCheck_Analyzer(out).IsValid()


def test_pair_segments_by_endpoints():
    from mesh2step.reconstructors.shared_edge import _pair_segments

    def seg(face, ends):
        return dict(face=face, ends=[np.array(e, dtype=float) for e in ends])

    segments = [
        seg(0, [(0, 0, 0), (10, 0, 0)]),
        seg(1, [(10.05, 0, 0), (0.05, 0, 0)]),  # reversed, near endpoints
        seg(2, [(0, 5, 0), (10, 5, 0)]),  # far away, no pair
        seg(0, [(0, 0, 0), (10, 0, 0)]),  # same face as 0, must not pair with it
    ]
    pairs = _pair_segments(segments)
    assert len(pairs) == 1
    assert {pairs[0][1], pairs[0][2]} == {0, 1}


def test_roundtrip_repair_keeps_valid_file(tmp_path):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer

    from mesh2step.export.step_exporter import (
        _readback_invalid_faces,
        _roundtrip_repair,
    )

    shape = BRepPrimAPI_MakeBox(10.0, 10.0, 10.0).Shape()
    out = tmp_path / "box.step"
    writer = STEPControl_Writer()
    writer.Transfer(shape, STEPControl_AsIs)
    writer.Write(str(out))
    assert _readback_invalid_faces(out) == 0
    assert _roundtrip_repair(out, shape) is False
    assert _readback_invalid_faces(out) == 0
