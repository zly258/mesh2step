"""Regression tests for the 48-model large-scale benchmark fixes & performance optimizations."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest

from mesh2step.core.types import PipelineConfig
from mesh2step.io.mesh_loader import load_and_preprocess
from mesh2step.pipeline import convert_mesh_to_step
from scripts.run_extended_benchmark import (
    MODEL_BUILDERS,
    MODEL_SPECS,
    _make_dense_mesh_60k,
    _make_helical_pipe,
    _make_noisy_spiked_cylinder,
    _make_twisted_bar,
    _make_unit_3mf_inch,
    _make_wavy_ripple_pad,
    inspect_step_file,
)


def test_benchmark_suite_has_at_least_40_models() -> None:
    assert len(MODEL_SPECS) >= 40
    assert len(MODEL_BUILDERS) == len(MODEL_SPECS)
    names = [m[0] for m in MODEL_SPECS]
    assert len(names) == len(set(names)), "Duplicate benchmark model names"


def test_noisy_spiked_cylinder_reconstructs_as_analytic_solid(tmp_path: Path) -> None:
    stl_path = tmp_path / "noisy_spiked_cyl.stl"
    step_path = tmp_path / "noisy_spiked_cyl.step"
    _make_noisy_spiked_cylinder(stl_path)

    rep = convert_mesh_to_step(stl_path, step_path, PipelineConfig(enable_spike_removal=True,enable_denoising=True,
        fill_holes=True,denoise_max_displacement_mm=.30))
    info = inspect_step_file(step_path)

    assert rep.brep_valid is True
    assert rep.is_solid is True
    assert info["step_read_ok"] is True
    assert info["step_faces"] == 3
    assert info["analytic_ratio"] == 1.0
    assert rep.brep_rms_mm < 0.30
    assert rep.quality_grade == "C"  # raw scan altered; manual review required
    prep=rep.delivery_audit["preprocessing"]
    assert prep["cylinder_rim_spikes_repaired"] == 3
    assert prep["denoising_method"] == "source_supported_capped_cylinder"
    assert prep["denoising_max_displacement_mm"] <= .30
    assert prep["raw_reference_retained"]


def test_twisted_bar_multi_section_loft_solid(tmp_path: Path) -> None:
    stl_path = tmp_path / "twisted_bar.stl"
    step_path = tmp_path / "twisted_bar.step"
    _make_twisted_bar(stl_path)

    rep = convert_mesh_to_step(stl_path, step_path, PipelineConfig())
    info = inspect_step_file(step_path)

    assert rep.brep_valid is True
    assert rep.is_solid is True
    assert info["step_read_ok"] is True
    assert info["step_faces"] <= 6
    assert rep.brep_rms_mm < 0.20


def test_wavy_ripple_pad_heightfield_bspline_accuracy(tmp_path: Path) -> None:
    stl_path = tmp_path / "wavy_pad.stl"
    step_path = tmp_path / "wavy_pad.step"
    _make_wavy_ripple_pad(stl_path)

    rep = convert_mesh_to_step(stl_path, step_path, PipelineConfig())
    info = inspect_step_file(step_path)

    assert rep.brep_valid is True
    assert rep.is_solid is True
    assert info["step_read_ok"] is True
    assert info["step_faces"] == 6
    assert rep.brep_rms_mm < 0.15


def test_helical_pipe_fast_deviation_eval(tmp_path: Path) -> None:
    stl_path = tmp_path / "helical_pipe.stl"
    step_path = tmp_path / "helical_pipe.step"
    _make_helical_pipe(stl_path)

    rep = convert_mesh_to_step(stl_path, step_path, PipelineConfig())
    info = inspect_step_file(step_path)

    assert rep.brep_valid is True
    assert rep.is_solid is True
    assert info["step_read_ok"] is True
    assert info["step_faces"] == 3
    assert rep.brep_rms_mm < 0.08
    assert rep.elapsed_sec < 2.5


def test_dense_subdivided_flange_solid_and_minimal_faces(tmp_path: Path) -> None:
    stl_path = tmp_path / "dense_60k.stl"
    step_path = tmp_path / "dense_60k.step"
    _make_dense_mesh_60k(stl_path)

    rep = convert_mesh_to_step(stl_path, step_path, PipelineConfig())
    info = inspect_step_file(step_path)

    assert rep.num_faces_in >= 50000
    assert rep.brep_valid is True
    assert rep.is_solid is True
    assert info["step_read_ok"] is True
    assert info["step_faces"] <= 16
    assert info["analytic_ratio"] == 1.0
    assert rep.brep_rms_mm < 0.05
    assert rep.elapsed_sec < 5.0


def test_non_ascii_path_and_3mf_inch_unit_scaling(tmp_path: Path) -> None:
    # 1. 3MF inch scaling (2 x 1.5 x 1 inch -> 50.8 x 38.1 x 25.4 mm)
    in_3mf = tmp_path / "box_inch.3mf"
    out_3mf_step = tmp_path / "box_inch.step"
    _make_unit_3mf_inch(in_3mf)

    md = load_and_preprocess(in_3mf, PipelineConfig())
    ext = np.sort(md.vertices.max(axis=0) - md.vertices.min(axis=0))
    assert np.allclose(ext, [25.4, 38.1, 50.8], atol=1e-2)

    rep_3mf = convert_mesh_to_step(in_3mf, out_3mf_step, PipelineConfig())
    assert rep_3mf.brep_valid is True
    assert rep_3mf.is_solid is True
    assert math.isclose(rep_3mf.volume_mm3, 50.8 * 38.1 * 25.4, rel_tol=1e-2)

    # 2. Non-ASCII directory and filename
    in_dir = tmp_path / "非ASCII目录"
    in_dir.mkdir(parents=True, exist_ok=True)
    in_stl = in_dir / "零件_测试_αβ.stl"
    out_step = in_dir / "输出_零件_αβ.step"
    _make_noisy_spiked_cylinder(in_stl)

    rep_u = convert_mesh_to_step(in_stl, out_step, PipelineConfig(
        enable_spike_removal=True,enable_denoising=True,fill_holes=True,
        denoise_max_displacement_mm=.30))
    assert rep_u.brep_valid is True
    assert rep_u.is_solid is True
    assert out_step.is_file() and out_step.stat().st_size > 0
def test_heightfield_bspline_face_passes_strict_brepcheck_directly(tmp_path: Path) -> None:
    from mesh2step.core.occ_compat import BRepCheck_Analyzer
    from mesh2step.geometry.fitting import fit_region_primitive
    from mesh2step.geometry.segmentation import segment_mesh
    from mesh2step.reconstructors.freeform import _sanitize_loop, _try_build_heightfield_bspline_face

    stl_path = tmp_path / "wavy_pad_direct.stl"
    _make_wavy_ripple_pad(stl_path)

    cfg = PipelineConfig()
    md = load_and_preprocess(stl_path, cfg)
    regions = segment_mesh(md, cfg)[0]
    fits = [fit_region_primitive(md, r, cfg) for r in regions]

    wavy_regions = [r for r, f in zip(regions, fits) if f.rms_error > 0.5]
    assert len(wavy_regions) == 1
    reg = wavy_regions[0]
    loops = [_sanitize_loop(lp, md.vertices) for lp in reg.boundary_loops]
    loops = [lp for lp in loops if len(lp) >= 3]
    assert len(loops) == 1
    outer_pts = md.vertices[loops[0]]
    diag = float(np.linalg.norm(outer_pts.max(axis=0) - outer_pts.min(axis=0)))

    face = _try_build_heightfield_bspline_face(reg, md, md.vertices, loops, diag)
    assert face is not None, "_try_build_heightfield_bspline_face unexpectedly fell back to None"
    assert BRepCheck_Analyzer(face, True).IsValid() is True
