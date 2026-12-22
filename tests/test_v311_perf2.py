"""Regression tests for mesh2step v3.11.0 round-2 efficiency & quality optimizations."""

from __future__ import annotations

import csv
from pathlib import Path

import numpy as np
import trimesh

from mesh2step.core.occ_compat import (
    BRepCheck_Analyzer,
    GProp_GProps,
    volume_properties,
)
from mesh2step.core.presets import get_preset_config
from mesh2step.core.types import PipelineConfig
from mesh2step.io.denoising import remove_outlier_spikes
from mesh2step.io.mesh_loader import load_and_preprocess
from mesh2step.pipeline import convert_mesh_to_step
from mesh2step.reconstructors.organic_surface import _partition_organic_region


def test_enable_spike_removal_default_and_preset() -> None:
    cfg_default = PipelineConfig()
    assert cfg_default.enable_spike_removal is False
    assert cfg_default.spike_mad_thresh == 4.5

    cfg_noisy = get_preset_config("noisy_scan")
    assert cfg_noisy.enable_spike_removal is True


def test_remove_outlier_spikes_anisotropic_interior_spike() -> None:
    # Doubly subdivided cylinder has interior lateral vertices truly away from top/bottom rims.
    mesh = trimesh.creation.cylinder(radius=14.0, height=34.0, sections=32).subdivide().subdivide()
    verts = np.asarray(mesh.vertices, dtype=np.float64).copy()

    interior_idx = np.flatnonzero(np.abs(verts[:, 2]) < 2.0)
    assert len(interior_idx) > 0
    spike_v = int(interior_idx[0])
    radial = verts[spike_v, :2].copy()
    radial /= max(float(np.linalg.norm(radial)), 1e-9)
    verts[spike_v, :2] += radial * 2.5

    spiked = trimesh.Trimesh(vertices=verts, faces=mesh.faces, process=False)
    cleaned, n_repaired = remove_outlier_spikes(spiked, mad_thresh=4.5, iterations=2)

    assert n_repaired >= 1
    r_after = float(np.linalg.norm(cleaned.vertices[spike_v, :2]))
    assert abs(r_after - 14.0) < 0.6


def test_organic_surface_patch_count_bounded_and_solid(tmp_path: Path) -> None:
    rng = np.random.default_rng(20261221)
    sphere = trimesh.creation.icosphere(subdivisions=3, radius=18.0)
    verts = np.asarray(sphere.vertices, dtype=np.float64).copy()
    dirs = verts / np.linalg.norm(verts, axis=1, keepdims=True)
    verts += dirs * rng.normal(0.0, 0.12, size=(len(verts), 1))
    noisy = trimesh.Trimesh(vertices=verts, faces=sphere.faces, process=True)

    labels, _ = _partition_organic_region(
        np.asarray(noisy.faces, dtype=np.int64),
        np.asarray(noisy.vertices, dtype=np.float64),
        np.asarray(noisy.face_normals, dtype=np.float64),
        np.asarray(noisy.area_faces, dtype=np.float64),
    )
    n_patches = int(len(np.unique(labels)))
    assert 10 <= n_patches <= 22

    in_stl = tmp_path / "organic_sphere.stl"
    out_stp = tmp_path / "organic_sphere.step"
    noisy.export(str(in_stl))
    rep = convert_mesh_to_step(in_stl, out_stp)
    assert rep.brep_valid is True
    assert rep.is_solid is True
    assert rep.brep_rms_mm < 0.25


def test_brep_builder_cached_volume_matches_occt(tmp_path: Path) -> None:
    box = trimesh.creation.box(extents=(20.0, 30.0, 40.0))
    in_stl = tmp_path / "box.stl"
    out_stp = tmp_path / "box.step"
    box.export(str(in_stl))

    rep = convert_mesh_to_step(in_stl, out_stp)
    assert rep.brep_valid is True
    assert rep.is_solid is True

    from OCP.STEPControl import STEPControl_Reader

    reader = STEPControl_Reader()
    reader.ReadFile(str(out_stp))
    reader.TransferRoots()
    shape = reader.OneShape()

    gp = GProp_GProps()
    volume_properties(shape, gp)
    fresh_vol = abs(float(gp.Mass()))
    assert abs(rep.volume_mm3 - fresh_vol) < 1e-3
    assert bool(BRepCheck_Analyzer(shape).IsValid()) is True


def test_benchmark_csv_46_refreshed() -> None:
    csv_path = Path("docs/benchmarks_extended.csv")
    assert csv_path.is_file()
    with csv_path.open("r", encoding="utf-8", newline="") as f:
        rows = {r["model"]: r for r in csv.DictReader(f)}
    assert "46_wavy_ripple_pad" in rows
    row46 = rows["46_wavy_ripple_pad"]
    assert float(row46["brep_rms_mm"]) < 0.03
    assert float(row46["brep_max_mm"]) < 0.10
