"""Regression & optimization tests for Mesh2STEP v2.0 (pure-NumPy/SciPy, no OCCT/GUI required)."""

from __future__ import annotations

import numpy as np

from mesh2step.cli import build_parser
from mesh2step.core.presets import PRESET_LABELS, get_preset_config
from mesh2step.core.types import MeshData, PipelineConfig, PrimitiveType
from mesh2step.geometry.fitting import fit_region_primitive, merge_coplanar_regions
from mesh2step.geometry.regularization import regularize_primitives
from mesh2step.geometry.segmentation import extract_boundary_loops, segment_mesh


def _build_meshdata(vertices: np.ndarray, faces: np.ndarray, sharp_deg: float = 36.0) -> MeshData:
    vertices = np.asarray(vertices, dtype=np.float64)
    faces = np.asarray(faces, dtype=np.int64)
    v0, v1, v2 = vertices[faces[:, 0]], vertices[faces[:, 1]], vertices[faces[:, 2]]
    cross = np.cross(v1 - v0, v2 - v0)
    norms = np.linalg.norm(cross, axis=1)
    face_areas = 0.5 * norms
    face_normals = cross / np.where(norms[:, None] < 1e-12, 1.0, norms[:, None])
    face_centroids = vertices[faces].mean(axis=1)

    # Build face adjacency from shared edges
    edge_to_faces: dict[tuple[int, int], list[int]] = {}
    for fi, (a, b, c) in enumerate(faces.tolist()):
        for u, v in ((a, b), (b, c), (c, a)):
            k = (u, v) if u < v else (v, u)
            edge_to_faces.setdefault(k, []).append(fi)
    adj_pairs, adj_edges = [], []
    for k, flist in edge_to_faces.items():
        if len(flist) == 2:
            adj_pairs.append((flist[0], flist[1]))
            adj_edges.append(k)
    face_adjacency = np.asarray(adj_pairs, dtype=np.int64) if adj_pairs else np.zeros((0, 2), dtype=np.int64)
    face_adjacency_edges = np.asarray(adj_edges, dtype=np.int64) if adj_edges else np.zeros((0, 2), dtype=np.int64)
    if len(face_adjacency) > 0:
        dots = np.clip(np.einsum("ij,ij->i", face_normals[face_adjacency[:, 0]], face_normals[face_adjacency[:, 1]]), -1.0, 1.0)
        face_adjacency_angles = np.arccos(dots)
    else:
        face_adjacency_angles = np.zeros((0,), dtype=np.float64)
    sharp_edge_mask = face_adjacency_angles >= np.deg2rad(sharp_deg)
    bbox_diag = float(np.linalg.norm(vertices.max(axis=0) - vertices.min(axis=0)))
    return MeshData(
        vertices=vertices,
        faces=faces,
        face_normals=face_normals,
        face_areas=face_areas,
        face_centroids=face_centroids,
        face_adjacency=face_adjacency,
        face_adjacency_angles=face_adjacency_angles,
        face_adjacency_edges=face_adjacency_edges,
        sharp_edge_mask=sharp_edge_mask,
        bbox_diag=bbox_diag,
        is_watertight=True,
    )


def _make_box_mesh(lx: float = 20.0, ly: float = 10.0, lz: float = 5.0) -> MeshData:
    verts = np.array(
        [
            [0, 0, 0], [lx, 0, 0], [lx, ly, 0], [0, ly, 0],
            [0, 0, lz], [lx, 0, lz], [lx, ly, lz], [0, ly, lz],
        ],
        dtype=np.float64,
    )
    faces = np.array(
        [
            [0, 2, 1], [0, 3, 2],  # bottom (-Z)
            [4, 5, 6], [4, 6, 7],  # top (+Z)
            [0, 1, 5], [0, 5, 4],  # front (-Y)
            [2, 3, 7], [2, 7, 6],  # back (+Y)
            [0, 4, 7], [0, 7, 3],  # left (-X)
            [1, 2, 6], [1, 6, 5],  # right (+X)
        ],
        dtype=np.int64,
    )
    return _build_meshdata(verts, faces)


def _make_cylinder_mesh(radius: float = 10.0, height: float = 30.0, n_seg: int = 32) -> MeshData:
    angles = np.linspace(0.0, 2.0 * np.pi, n_seg, endpoint=False)
    bottom_ring = np.column_stack([radius * np.cos(angles), radius * np.sin(angles), np.zeros(n_seg)])
    top_ring = np.column_stack([radius * np.cos(angles), radius * np.sin(angles), np.full(n_seg, height)])
    c_bot = np.array([[0.0, 0.0, 0.0]])
    c_top = np.array([[0.0, 0.0, height]])
    verts = np.vstack([bottom_ring, top_ring, c_bot, c_top])
    bot_c = 2 * n_seg
    top_c = 2 * n_seg + 1
    faces = []
    for i in range(n_seg):
        j = (i + 1) % n_seg
        faces.append([i, j, n_seg + j])
        faces.append([i, n_seg + j, n_seg + i])
        faces.append([bot_c, j, i])
        faces.append([top_c, n_seg + i, n_seg + j])
    return _build_meshdata(verts, np.asarray(faces, dtype=np.int64))


def test_box_segmentation_fitting_and_regularization() -> None:
    mesh = _make_box_mesh(20.0, 10.0, 5.0)
    cfg = PipelineConfig()
    regions, rag, _ = segment_mesh(mesh, cfg)
    assert len(regions) == 6
    fits = {r.region_id: fit_region_primitive(mesh, r, cfg) for r in regions}
    assert all(f.ptype == PrimitiveType.PLANE for f in fits.values())
    assert all(f.rms_error < 1e-6 for f in fits.values())
    assert all(f.inlier_ratio == 1.0 for f in fits.values())
    stats = regularize_primitives(mesh, regions, fits, cfg)
    assert getattr(stats, 'parallel_snapped') >= 0


def test_cylinder_fitting_accuracy_and_inlier_ratio() -> None:
    mesh = _make_cylinder_mesh(radius=12.5, height=40.0, n_seg=36)
    cfg = PipelineConfig()
    regions, _, _ = segment_mesh(mesh, cfg)
    assert len(regions) == 3
    fits = {r.region_id: fit_region_primitive(mesh, r, cfg) for r in regions}
    cyls = [f for f in fits.values() if f.ptype == PrimitiveType.CYLINDER]
    planes = [f for f in fits.values() if f.ptype == PrimitiveType.PLANE]
    assert len(cyls) == 1 and len(planes) == 2
    assert abs(float(cyls[0].params["radius"]) - 12.5) < 0.05
    assert cyls[0].inlier_ratio > 0.99


def test_merge_coplanar_regions_fixed() -> None:
    # Two adjacent coplanar quads split artificially into two separate FaceRegions
    verts = np.array(
        [[0, 0, 0], [10, 0, 0], [20, 0, 0], [0, 10, 0], [10, 10, 0], [20, 10, 0]],
        dtype=np.float64,
    )
    faces = np.array([[0, 1, 4], [0, 4, 3], [1, 2, 5], [1, 5, 4]], dtype=np.int64)
    mesh = _build_meshdata(verts, faces)
    from mesh2step.core.types import FaceRegion

    r0_idx = np.array([0, 1], dtype=np.int64)
    r1_idx = np.array([2, 3], dtype=np.int64)
    r0 = FaceRegion(0, r0_idx, float(mesh.face_areas[r0_idx].sum()), np.array([0.0, 0.0, 1.0]), extract_boundary_loops(mesh, r0_idx), {1})
    r1 = FaceRegion(1, r1_idx, float(mesh.face_areas[r1_idx].sum()), np.array([0.0, 0.0, 1.0]), extract_boundary_loops(mesh, r1_idx), {0})
    cfg = PipelineConfig()
    fits = {0: fit_region_primitive(mesh, r0, cfg), 1: fit_region_primitive(mesh, r1, cfg)}
    merged_regions, merged_fits = merge_coplanar_regions(mesh, [r0, r1], fits)
    assert len(merged_regions) == 1
    assert len(merged_fits) == 1
    assert len(merged_regions[0].face_indices) == 4
    assert abs(merged_regions[0].area - 200.0) < 1e-6
    assert len(merged_regions[0].boundary_loops) == 1


def test_cli_no_las_and_flexible_convert_args() -> None:
    parser = build_parser()
    # Positional output works
    a1 = parser.parse_args(["convert", "part.stl", "part.stp", "--step-style", "editable_regions"])
    assert a1.input == "part.stl" and a1.output_pos == "part.stp"
    # Flag -o works
    a2 = parser.parse_args(["convert", "part.stl", "-o", "out.stp", "--preset", "precision_machined"])
    assert a2.output == "out.stp" and a2.preset == "precision_machined"
    # gui alias works
    a3 = parser.parse_args(["gui"])
    assert a3.command == "gui"
    # Preset labels contain no point-cloud wording
    assert all("点云" not in lbl for lbl in PRESET_LABELS.values())
    cfg_noisy = get_preset_config("noisy_scan")
    assert cfg_noisy.enable_denoising is True
