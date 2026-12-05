"""Automated unit and end-to-end tests for Mesh2STEP Phase-1 MVP."""

from __future__ import annotations

from pathlib import Path

import pytest
import trimesh

from mesh2step.benchmark import generate_benchmark_suite
from mesh2step.pipeline import convert_mesh_to_step
from mesh2step.core.types import PipelineConfig


@pytest.fixture(scope="module")
def benchmark_data(tmp_path_factory: pytest.TempPathFactory):
    out_dir = tmp_path_factory.mktemp("mesh2step_bench")
    manifest = generate_benchmark_suite(out_dir)
    return out_dir, manifest


def test_obj_format_roundtrip(benchmark_data, tmp_path: Path):
    """Verify OBJ input support in addition to STL."""
    _out_dir, manifest = benchmark_data
    box_stl = manifest[0]["stl"]
    obj_path = tmp_path / "box.obj"
    mesh = trimesh.load(box_stl, force="mesh")
    mesh.export(obj_path)

    out_step = tmp_path / "box_from_obj.step"
    rep = convert_mesh_to_step(obj_path, out_step)
    assert out_step.exists() and out_step.stat().st_size > 0
    assert rep.brep_valid
    assert rep.is_solid
    assert rep.fit_rms_mm < 0.05
    assert rep.elapsed_sec < 10.0


def test_all_10_benchmark_parts_mvp_acceptance(benchmark_data):
    """All 10 mechanical parts must convert to valid closed Solid STEP with RMS < 0.05 mm and < 10s."""
    out_dir, manifest = benchmark_data
    assert len(manifest) == 10
    cfg = PipelineConfig()

    for item in manifest:
        name = item["name"]
        stl_path = item["stl"]
        gt_vol = item["gt_volume_mm3"]
        expected_prims = set(item["expected_primitives"])

        out_step = out_dir / f"{name}_test.step"
        rep = convert_mesh_to_step(stl_path, out_step, cfg)

        assert out_step.exists() and out_step.stat().st_size > 0, f"{name}: STEP not created"
        assert rep.brep_valid, f"{name}: BRepCheck_Analyzer failed (warnings={rep.warnings})"
        assert rep.is_solid, f"{name}: Result is not a closed Solid"
        assert rep.fit_rms_mm < 0.05, f"{name}: Fit RMS {rep.fit_rms_mm:.5f} >= 0.05 mm"
        assert rep.brep_rms_mm < 0.05, f"{name}: BRep RMS {rep.brep_rms_mm:.5f} >= 0.05 mm"
        assert rep.elapsed_sec < 10.0, f"{name}: Runtime {rep.elapsed_sec:.2f}s >= 10s"

        vol_err_pct = abs(rep.volume_mm3 - gt_vol) / (gt_vol + 1e-9) * 100.0
        assert vol_err_pct < 1.0, f"{name}: Volume err {vol_err_pct:.3f}% >= 1.0%"

        detected_prims = set(rep.primitive_counts.keys())
        assert expected_prims.issubset(detected_prims), (
            f"{name}: expected {expected_prims}, got {detected_prims}"
        )
