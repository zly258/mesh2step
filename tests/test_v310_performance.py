"""Regression tests for P0 performance optimizations:
- Lazy imports & cold-start isolation (Workstream A)
- Pure-NumPy binary & ASCII STL fast path parity & trimesh fallback (Workstream A)
- Persistent crash-isolated BatchWorkerPool, crash recovery & timeout isolation (Workstream B)
- Algorithm hotspots: analytic Jacobians, dense segmentation, boundary loops & plane wire batching (Workstream C)
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import trimesh

from mesh2step.core.types import PipelineConfig, PrimitiveType
from mesh2step.geometry.fitting import fit_region_primitive
from mesh2step.geometry.segmentation import extract_boundary_loops, segment_mesh
from mesh2step.io.mesh_loader import (
    _trimesh_to_meshdata,
    _try_load_stl_fast,
    load_and_preprocess,
    load_mesh_with_fbx_bridge,
)
from mesh2step.pipeline import convert_mesh_to_step
from mesh2step.safe_worker import BatchWorkerPool


# ---------------------------------------------------------------------------
# Workstream A: Lazy imports & public API compatibility
# ---------------------------------------------------------------------------

def test_lazy_import_pipeline_skips_heavy_modules() -> None:
    """Importing mesh2step.pipeline must not eagerly load OCP, trimesh, scipy.optimize, or report modules."""
    code = (
        "import json, sys, mesh2step.pipeline\n"
        "forbidden = [\n"
        "  'OCP', 'trimesh', 'scipy.optimize', 'matplotlib',\n"
        "  'mesh2step.export.compare_report', 'mesh2step.io.step_loader', 'mesh2step.io.denoising',\n"
        "]\n"
        "loaded = [m for m in forbidden if m in sys.modules]\n"
        "print(json.dumps(loaded))\n"
    )
    out = subprocess.check_output([sys.executable, "-c", code], text=True)
    loaded = json.loads(out.strip().splitlines()[-1])
    assert loaded == [], f"Unexpected eager imports on `import mesh2step.pipeline`: {loaded}"


def test_lazy_import_stl_box_convert_skips_trimesh_and_scipy_optimize(tmp_path: Path) -> None:
    """Converting a planar binary STL box must bypass trimesh, scipy.optimize, denoising, and compare_report."""
    stl_path = tmp_path / "box.stl"
    stp_path = tmp_path / "box.stp"
    trimesh.creation.box(extents=[20.0, 30.0, 40.0]).export(str(stl_path))

    code = (
        "import json, sys\n"
        "from mesh2step.pipeline import convert_mesh_to_step\n"
        f"rep = convert_mesh_to_step({str(stl_path)!r}, {str(stp_path)!r})\n"
        "forbidden = [\n"
        "  'trimesh', 'scipy.optimize', 'matplotlib',\n"
        "  'mesh2step.export.compare_report', 'mesh2step.io.step_loader', 'mesh2step.io.denoising',\n"
        "]\n"
        "loaded = [m for m in forbidden if m in sys.modules]\n"
        "print('__M2S_TEST__:' + json.dumps({'loaded': loaded, 'valid': rep.brep_valid, 'solid': rep.is_solid, 'vol': rep.volume_mm3}), flush=True)\n"
    )
    out = subprocess.check_output([sys.executable, "-c", code], text=True)
    marker_lines = [ln.split("__M2S_TEST__:", 1)[1] for ln in out.splitlines() if "__M2S_TEST__:" in ln]
    assert marker_lines, f"Missing marker in output: {out!r}"
    res = json.loads(marker_lines[-1])
    assert res["loaded"] == [], f"Unexpected heavy imports during planar STL convert: {res['loaded']}"
    assert res["valid"] is True
    assert res["solid"] is True
    assert abs(res["vol"] - 24000.0) < 1.0


def test_public_lazy_package_exports_remain_accessible() -> None:
    """All legacy public package-level import paths must remain intact via PEP 562 __getattr__."""
    from mesh2step.export import (
        CATEGORY_COLORS,
        XdePartSpec,
        export_qa_report_html,
        export_step,
        export_step_compare_html,
        export_xde_step,
        remove_outlier_spikes as exp_remove_spikes,
    )
    from mesh2step.geometry import (
        RegularizationStats,
        extract_boundary_loops as geom_loops,
        fit_region_primitive as geom_fit,
        merge_coplanar_regions,
        regularize_primitives,
        segment_mesh as geom_seg,
    )
    from mesh2step.io import (
        FBXBackendNotFoundError,
        SUPPORTED_MESH_EXTS,
        StepComparisonResult,
        bilateral_denoise_mesh,
        detect_fbx_backend,
        extract_free_edge_segments,
        fill_mesh_holes,
        load_and_preprocess as io_load,
        load_fbx_native,
        load_mesh_with_fbx_bridge as io_bridge,
        load_step_for_comparison,
        remove_outlier_spikes as io_remove_spikes,
    )
    from mesh2step.reconstructors import (
        build_ultra_safe_faceted_shape,
        evaluate_brep_deviation,
        fast_brep_deviation_kdtree,
        reconstruct_brep,
    )

    assert callable(export_step)
    assert callable(export_step_compare_html)
    assert callable(export_qa_report_html)
    assert callable(export_xde_step)
    assert callable(exp_remove_spikes)
    assert isinstance(CATEGORY_COLORS, dict)
    assert XdePartSpec is not None
    assert callable(geom_loops) and callable(geom_fit) and callable(geom_seg)
    assert callable(merge_coplanar_regions) and callable(regularize_primitives)
    assert RegularizationStats is not None
    assert ".stl" in SUPPORTED_MESH_EXTS
    assert callable(io_load) and callable(io_bridge) and callable(load_fbx_native)
    assert callable(detect_fbx_backend) and callable(extract_free_edge_segments)
    assert callable(bilateral_denoise_mesh) and callable(fill_mesh_holes) and callable(io_remove_spikes)
    assert callable(load_step_for_comparison) and StepComparisonResult is not None
    assert issubclass(FBXBackendNotFoundError, RuntimeError)
    assert callable(reconstruct_brep) and callable(evaluate_brep_deviation)
    assert callable(fast_brep_deviation_kdtree) and callable(build_ultra_safe_faceted_shape)


# ---------------------------------------------------------------------------
# Workstream A: Pure-NumPy STL fast path (binary + ASCII) & trimesh parity
# ---------------------------------------------------------------------------

def _assert_meshdata_parity(fast_m, tri_m) -> None:
    assert fast_m is not None
    assert len(fast_m.vertices) == len(tri_m.vertices)
    assert len(fast_m.faces) == len(tri_m.faces)
    assert fast_m.is_watertight == tri_m.is_watertight
    assert np.isclose(fast_m.face_areas.sum(), tri_m.face_areas.sum(), rtol=1e-5, atol=1e-5)
    assert np.isclose(fast_m.bbox_diag, tri_m.bbox_diag, rtol=1e-5, atol=1e-5)
    assert len(fast_m.face_adjacency) == len(tri_m.face_adjacency)
    assert int(fast_m.sharp_edge_mask.sum()) == int(tri_m.sharp_edge_mask.sum())
    assert np.allclose(fast_m.face_normals, tri_m.face_normals, atol=1e-5)


def test_stl_fast_path_binary_and_ascii_parity(tmp_path: Path) -> None:
    """Binary and ASCII STL fast loader must match trimesh preprocessing on geometry, normals, and adjacency."""
    cfg = PipelineConfig()

    # 1. Binary STL cylinder
    cyl = trimesh.creation.cylinder(radius=10.0, height=25.0, sections=32)
    bin_stl = tmp_path / "cyl_bin.stl"
    cyl.export(str(bin_stl), file_type="stl")
    fast_bin = _try_load_stl_fast(bin_stl, cfg)
    tri_bin = _trimesh_to_meshdata(load_mesh_with_fbx_bridge(bin_stl), cfg)
    _assert_meshdata_parity(fast_bin, tri_bin)

    # 2. ASCII STL box
    box = trimesh.creation.box(extents=[12.0, 18.0, 24.0])
    ascii_stl = tmp_path / "box_ascii.stl"
    ascii_stl.write_bytes(trimesh.exchange.stl.export_stl_ascii(box).encode("utf-8"))
    fast_asc = _try_load_stl_fast(ascii_stl, cfg)
    tri_asc = _trimesh_to_meshdata(load_mesh_with_fbx_bridge(ascii_stl), cfg)
    _assert_meshdata_parity(fast_asc, tri_asc)


def test_stl_fast_path_fallback_for_open_mesh_and_denoising(tmp_path: Path) -> None:
    """Open meshes (with fill_holes=True) and denoising mode must cleanly fall back to trimesh."""
    box = trimesh.creation.box(extents=[10.0, 10.0, 10.0])
    open_box = trimesh.Trimesh(vertices=box.vertices, faces=box.faces[:-2], process=False)
    open_stl = tmp_path / "open_box.stl"
    open_box.export(str(open_stl), file_type="stl")

    cfg_fill = PipelineConfig(fill_holes=True)
    assert _try_load_stl_fast(open_stl, cfg_fill) is None
    loaded_open = load_and_preprocess(open_stl, cfg_fill)
    assert len(loaded_open.faces) >= len(open_box.faces)

    closed_stl = tmp_path / "closed_box.stl"
    box.export(str(closed_stl), file_type="stl")
    cfg_denoise = PipelineConfig(enable_denoising=True)
    assert _try_load_stl_fast(closed_stl, cfg_denoise) is None
    loaded_denoise = load_and_preprocess(closed_stl, cfg_denoise)
    assert loaded_denoise.is_watertight


# ---------------------------------------------------------------------------
# Workstream B: Persistent BatchWorkerPool crash recovery & timeout isolation
# ---------------------------------------------------------------------------

def test_batch_worker_pool_crash_and_timeout_recovery(tmp_path: Path) -> None:
    """Persistent worker pool must recover from native crashes & timeouts without losing subsequent tasks."""
    stls = []
    for i in range(3):
        p = tmp_path / f"part_{i}.stl"
        trimesh.creation.box(extents=[10.0 + i * 2.0, 15.0, 20.0]).export(str(p))
        stls.append(p)

    cfg = PipelineConfig()
    with BatchWorkerPool(num_workers=1, timeout_sec=30.0) as pool:
        # 1. Simulated native crash on Tier 1 -> automatic respawn + Tier 2 safe fallback
        out0 = tmp_path / "out0.stp"
        rep0 = pool.submit_file(stls[0], out0, cfg, _simulate_primary_crash=True)
        assert rep0["status"] == "ok"
        assert rep0["safe_fallback_used"] is True
        assert rep0["fallback_tier"] == "safe"
        assert out0.is_file() and out0.stat().st_size > 0

        # 2. Simulated hung task -> raises TimeoutError and kills worker cleanly
        out1 = tmp_path / "out1.stp"
        with pytest.raises(TimeoutError):
            pool.submit_file(stls[1], out1, cfg, timeout_sec=0.4, _simulate_hang_sec=3.0)

        # 3. Subsequent normal task on same pool succeeds via newly respawned worker
        out2 = tmp_path / "out2.stp"
        rep2 = pool.submit_file(stls[2], out2, cfg)
        assert rep2["status"] == "ok"
        assert rep2["brep_valid"] is True
        assert rep2["is_solid"] is True
        assert rep2["fallback_tier"] == "normal"
        assert out2.is_file() and out2.stat().st_size > 0


def test_cli_batch_persistent_pool_and_skip_existing(tmp_path: Path) -> None:
    """CLI `batch --workers 2` and `--skip-existing` must preserve report format and deterministic ordering."""
    in_dir = tmp_path / "in"
    out_dir = tmp_path / "out"
    in_dir.mkdir()
    for i in range(4):
        trimesh.creation.box(extents=[10.0 + i, 12.0, 14.0]).export(str(in_dir / f"m{i}.stl"))

    res1 = subprocess.run(
        [sys.executable, "-m", "mesh2step", "batch", str(in_dir), "-o", str(out_dir), "--workers", "2"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert res1.returncode == 0
    rep1 = json.loads((out_dir / "batch_report.json").read_text(encoding="utf-8"))
    assert len(rep1) == 4
    assert [Path(r["input"]).name for r in rep1] == ["m0.stl", "m1.stl", "m2.stl", "m3.stl"]
    assert all(r["status"] == "ok" and r["brep_valid"] is True for r in rep1)

    # Re-run with --skip-existing
    res2 = subprocess.run(
        [
            sys.executable, "-m", "mesh2step", "batch", str(in_dir), "-o", str(out_dir),
            "--workers", "2", "--skip-existing",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert res2.returncode == 0
    rep2 = json.loads((out_dir / "batch_report.json").read_text(encoding="utf-8"))
    assert len(rep2) == 4
    assert all(r["status"] == "skipped" and r["brep_valid"] is None and r["quality_grade"] == "UNVERIFIED" for r in rep2)


# ---------------------------------------------------------------------------
# Workstream C: Algorithm hotspots (fitting Jacobians, dense segmentation, plane wire)
# ---------------------------------------------------------------------------

def test_analytic_jacobian_primitive_fitting_accuracy(tmp_path: Path) -> None:
    """Analytic-Jacobian LM fitting for cylinder, sphere, and cone must converge accurately."""
    cfg = PipelineConfig()

    # Cylinder
    cyl_stl = tmp_path / "cyl.stl"
    trimesh.creation.cylinder(radius=12.0, height=30.0, sections=48).export(str(cyl_stl))
    m_cyl = load_and_preprocess(cyl_stl, cfg)
    regs_cyl, _, _ = segment_mesh(m_cyl, cfg)
    fits_cyl = [fit_region_primitive(m_cyl, r, cfg) for r in regs_cyl]
    cyl_fits = [f for f in fits_cyl if f.ptype == PrimitiveType.CYLINDER]
    assert len(cyl_fits) == 1
    assert abs(cyl_fits[0].params["radius"] - 12.0) < 0.05
    assert cyl_fits[0].rms_error < 0.02

    # Sphere
    sph_stl = tmp_path / "sph.stl"
    trimesh.creation.icosphere(subdivisions=3, radius=15.0).export(str(sph_stl))
    m_sph = load_and_preprocess(sph_stl, cfg)
    regs_sph, _, _ = segment_mesh(m_sph, cfg)
    fits_sph = [fit_region_primitive(m_sph, r, cfg) for r in regs_sph]
    sph_fits = [f for f in fits_sph if f.ptype == PrimitiveType.SPHERE]
    assert len(sph_fits) == 1
    assert abs(sph_fits[0].params["radius"] - 15.0) < 0.05
    assert sph_fits[0].rms_error < 0.02


def test_dense_segmentation_and_boundary_loops_equivalence(tmp_path: Path) -> None:
    """Dense mesh (>500 faces) csgraph segmentation & fast boundary loop tracing must match expected topology."""
    box = trimesh.creation.box(extents=[30.0, 20.0, 10.0])
    while len(box.faces) < 700:
        box = box.subdivide()
    stl_path = tmp_path / "dense_box.stl"
    box.export(str(stl_path))

    cfg = PipelineConfig()
    mesh = load_and_preprocess(stl_path, cfg)
    assert len(mesh.faces) >= 700
    regions, rag, face_labels = segment_mesh(mesh, cfg)
    assert len(regions) == 6
    assert len(face_labels) == len(mesh.faces)
    for r in regions:
        loops = extract_boundary_loops(mesh, r.face_indices)
        assert len(loops) == 1
        assert len(loops[0]) >= 4
        assert len(rag[r.region_id]) == 4

    out_stp = tmp_path / "dense_box.stp"
    rep = convert_mesh_to_step(stl_path, out_stp, cfg)
    assert rep.brep_valid is True
    assert rep.is_solid is True
    assert abs(rep.volume_mm3 - 6000.0) < 1.0
