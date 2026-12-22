"""Regression tests for v3.11.0 Round 3 optimizations (W1 speed, W2 large-mesh, W3 accuracy)."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest

from mesh2step.core.occ_compat import (
    BRepPrimAPI_MakeBox,
    GProp_GProps,
    surface_properties,
    volume_properties,
)
from mesh2step.core.types import PipelineConfig
from mesh2step.geometry.segmentation import segment_mesh
from mesh2step.io.mesh_loader import load_and_preprocess
from mesh2step.pipeline import convert_mesh_to_step
from mesh2step.reconstructors.helical_pipe import _extract_bfs_spine
from mesh2step.reconstructors.organic_surface import _smooth_chain_points


def test_occ_compat_eps_surface_and_volume_properties():
    """W1: Optional eps parameter on surface_properties / volume_properties remains accurate."""
    box = BRepPrimAPI_MakeBox(10.0, 20.0, 30.0).Shape()
    gp_area_exact = GProp_GProps()
    gp_area_fast = GProp_GProps()
    surface_properties(box, gp_area_exact)
    surface_properties(box, gp_area_fast, 1e-2)
    assert abs(float(gp_area_fast.Mass()) - float(gp_area_exact.Mass())) < 1e-2

    gp_vol_exact = GProp_GProps()
    gp_vol_fast = GProp_GProps()
    volume_properties(box, gp_vol_exact)
    volume_properties(box, gp_vol_fast, 1e-3)
    assert abs(float(gp_vol_fast.Mass()) - float(gp_vol_exact.Mass())) < 1e-2


def test_helical_pipe_vectorized_bfs_spine():
    """W1: Vectorized CSR BFS spine extraction recovers ordered centerline on a tubular mesh."""
    n_rings = 16
    n_circ = 12
    r = 4.0
    angles = np.linspace(0.0, 2.0 * math.pi, n_circ, endpoint=False)
    verts = []
    for k in range(n_rings):
        z = k * 3.0
        cx = 2.0 * math.sin(k * 0.25)
        for a in angles:
            verts.append([cx + r * math.cos(a), r * math.sin(a), z])
    verts_arr = np.asarray(verts, dtype=np.float64)
    tris = []
    for k in range(n_rings - 1):
        for j in range(n_circ):
            jn = (j + 1) % n_circ
            v00 = k * n_circ + j
            v01 = k * n_circ + jn
            v10 = (k + 1) * n_circ + j
            v11 = (k + 1) * n_circ + jn
            tris.append([v00, v01, v11])
            tris.append([v00, v11, v10])
    tris_arr = np.asarray(tris, dtype=np.int64)
    loop0 = np.arange(0, n_circ, dtype=np.int64)
    loop1 = np.arange((n_rings - 1) * n_circ, n_rings * n_circ, dtype=np.int64)
    c0 = verts_arr[loop0].mean(axis=0)
    c1 = verts_arr[loop1].mean(axis=0)

    spine = _extract_bfs_spine(loop0, loop1, tris_arr, verts_arr, c0, c1)
    assert spine is not None
    assert len(spine) >= 10
    assert np.allclose(spine[0], c0, atol=1e-6)
    assert np.allclose(spine[-1], c1, atol=1e-6)
    assert np.all(np.diff(spine[:, 2]) > 0.0)


def test_dense_segmentation_avoids_face_graph_build(tmp_path: Path):
    """W1/W2: Dense csgraph segmentation skips _build_face_graph on clean multi-region cylinders."""
    from scripts.benchmark_large_mesh_stress import build_dense_cylinder_stl

    stl_path = tmp_path / "dense_cyl.stl"
    n_tris = build_dense_cylinder_stl(stl_path, n_circ=64, n_axial=16, n_rad=4)
    assert n_tris == 2 * 64 * 16 + 2 * 64 * (2 * 4 - 1)

    cfg = PipelineConfig()
    mesh = load_and_preprocess(stl_path, cfg)
    regions, rag, labels = segment_mesh(mesh, cfg)
    assert len(regions) == 3
    assert len(labels) == len(mesh.faces)
    assert getattr(mesh, "_cached_face_graph", None) is None


def test_large_mesh_stress_generators_roundtrip(tmp_path: Path):
    """W2: Large-mesh stress benchmark generators convert cleanly to valid solids."""
    from scripts.benchmark_large_mesh_stress import (
        build_dense_cylinder_stl,
        build_large_assembly_stl,
        run_assembly_case,
        run_single_part_case,
    )

    stl_single = tmp_path / "single_small.stl"
    build_dense_cylinder_stl(stl_single, n_circ=48, n_axial=12, n_rad=3)
    res_s = run_single_part_case("single_test", stl_single, tmp_path / "single_small.step")
    assert res_s["brep_valid"] is True
    assert res_s["is_solid"] is True
    assert res_s["regions"] == 3

    stl_asm = tmp_path / "asm_small.stl"
    n_tris = build_large_assembly_stl(stl_asm, n_bodies_grid=(3, 2), n_circ=24)
    res_a = run_assembly_case("asm_test", stl_asm, tmp_path / "asm_small.step", n_tris)
    assert res_a["brep_valid"] is True
    assert res_a["num_bodies"] == 6
    assert res_a["num_solids"] == 6


def test_tangential_seam_smoothing_preserves_radius():
    """W3: Tangential-only seam smoothing prevents inward radial shrinkage on curved arcs."""
    R = 16.0
    t = np.linspace(0.0, math.pi / 2.0, 12)
    pts = np.column_stack([R * np.cos(t), R * np.sin(t), np.zeros_like(t)])
    normals = np.column_stack([np.cos(t), np.sin(t), np.zeros_like(t)])

    shrunk = _smooth_chain_points(pts, is_shared_interior=True, vertex_normals=None)
    preserved = _smooth_chain_points(pts, is_shared_interior=True, vertex_normals=normals)

    r_shrunk = np.linalg.norm(shrunk[1:-1], axis=1)
    r_preserved = np.linalg.norm(preserved[1:-1], axis=1)
    # Normal-projected tangential smoothing keeps radial error much smaller than isotropic Laplacian
    assert float(np.max(np.abs(r_preserved - R))) < float(np.max(np.abs(r_shrunk - R))) * 0.25


def test_twisted_bar_phase_aligned_loft_accuracy(tmp_path: Path):
    """W3: PCA phase-aligned loft reduces twisted_bar RMS and max deviation while staying solid."""
    from scripts.run_extended_benchmark import _make_twisted_bar

    stl_path = tmp_path / "twisted_bar.stl"
    step_path = tmp_path / "twisted_bar.step"
    _make_twisted_bar(stl_path)

    rep = convert_mesh_to_step(stl_path, step_path, PipelineConfig())
    assert rep.brep_valid is True
    assert rep.is_solid is True
    assert rep.brep_rms_mm < 0.08
    assert rep.brep_max_mm < 0.21


def test_elbow_90deg_closed_form_torus_accuracy(tmp_path: Path):
    """W3: 90-deg torus elbow reconstructs deterministically with low max deviation."""
    from scripts.run_extended_benchmark import _make_elbow_90deg

    stl_path = tmp_path / "elbow_90deg.stl"
    step_path = tmp_path / "elbow_90deg.step"
    _make_elbow_90deg(stl_path)

    rep = convert_mesh_to_step(stl_path, step_path, PipelineConfig())
    assert rep.brep_valid is True
    assert rep.is_solid is True
    assert rep.brep_max_mm < 0.05
