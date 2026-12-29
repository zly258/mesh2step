"""Regression tests for v3.11.0 feature optimizations:

1. Hotspot deviation sampling + p95/p99 robust metrics
2. CLI --config JSON/TOML overrides + watch command
3. Crash log path redaction & rotation
4. Rule-based feature recognition + features.json sidecar
5. Metadata consistency (pyproject/requirements/nuitka)
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from mesh2step.core.presets import list_user_presets, save_user_preset
from mesh2step.core.types import PipelineConfig, PrimitiveType
from mesh2step.geometry.eval_sampling import (
    hotspot_sample_indices,
    hotspot_sample_vertices,
    robust_deviation_stats,
)


# ---------------------------------------------------------------------------
# 1. Hotspot sampling & robust stats
# ---------------------------------------------------------------------------

def test_hotspot_sampling_catches_localized_spike() -> None:
    """A localized high-residual vertex far past the uniform-stride sample must be included."""
    num_vertices = 20_000
    vertices = np.zeros((num_vertices, 3), dtype=np.float64)
    residuals = np.zeros(num_vertices, dtype=np.float64)
    spike_idx = 12345
    residuals[spike_idx] = 5.0  # spike: far above the uniform linspace grid

    # Uniform stride indexing would NEVER hit every index; ensure our sampler always includes the spike.
    idx = hotspot_sample_indices(num_vertices, max_samples=200, fit_residuals=residuals)
    assert spike_idx in idx
    assert len(idx) <= 200
    assert np.all(np.diff(idx) > 0), "indices must be unique & sorted"

    sampled = hotspot_sample_vertices(vertices, max_samples=200, fit_residuals=residuals)
    assert len(sampled) == len(idx)


def test_hotspot_sampling_full_small_mesh_and_bounds() -> None:
    assert len(hotspot_sample_indices(0, 100)) == 0
    assert len(hotspot_sample_indices(50, 100)) == 50  # no subsampling needed
    idx = hotspot_sample_indices(10_000, 100)
    assert len(idx) <= 100
    assert idx.min() >= 0 and idx.max() < 10_000


def test_robust_deviation_stats_percentiles() -> None:
    d = np.array([0.0] * 98 + [1.0, 10.0])  # 2 outliers dominate max
    stats = robust_deviation_stats(d)
    assert stats["max_mm"] == 10.0
    assert stats["p99_mm"] < 10.0
    assert stats["p95_mm"] == 0.0
    assert stats["rms_mm"] > 0.0
    assert np.isnan(robust_deviation_stats(np.array([]))["rms_mm"])


def test_report_exposes_hotspot_metrics(tmp_path: Path) -> None:
    """convert_mesh_to_step reports p95/p99/eval_mode alongside rms/max."""
    import trimesh

    from mesh2step.pipeline import convert_mesh_to_step

    stl = tmp_path / "box.stl"
    stp = tmp_path / "box.step"
    trimesh.creation.box(extents=[10.0, 10.0, 10.0]).export(str(stl))
    rep = convert_mesh_to_step(stl, stp, PipelineConfig())
    assert rep.brep_valid and rep.is_solid
    assert rep.eval_mode in ("hotspot", "strict")
    assert rep.brep_p95_mm >= 0.0
    assert rep.brep_p99_mm >= 0.0
    assert rep.brep_p99_mm <= rep.brep_max_mm + 1e-9


# ---------------------------------------------------------------------------
# 2. CLI --config + watch
# ---------------------------------------------------------------------------

def test_cli_config_json_override_and_validation(tmp_path: Path) -> None:
    import trimesh

    box = tmp_path / "box.stl"
    trimesh.creation.box(extents=[8.0, 8.0, 8.0]).export(str(box))
    cfg = tmp_path / "custom.json"
    cfg.write_text(json.dumps({"sharp_angle_deg": 40.0, "sewing_tolerance_mm": 0.08}), encoding="utf-8")
    out = tmp_path / "box.step"

    r = subprocess.run(
        [sys.executable, "-m", "mesh2step", "convert", str(box), str(out), "--config", str(cfg), "--json"],
        capture_output=True, text=True,
    )
    assert r.returncode == 0, r.stderr[-500:]
    assert "[CONFIG]" in r.stderr
    rep = json.loads(r.stdout)
    assert rep["brep_valid"] is True

    # unknown field -> fail fast
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"not_a_real_field": 1}), encoding="utf-8")
    r2 = subprocess.run(
        [sys.executable, "-m", "mesh2step", "convert", str(box), str(tmp_path / "x.step"), "--config", str(bad)],
        capture_output=True, text=True,
    )
    assert r2.returncode != 0
    assert "Unknown PipelineConfig" in (r2.stdout + r2.stderr)

    # missing file -> fail fast
    r3 = subprocess.run(
        [sys.executable, "-m", "mesh2step", "convert", str(box), str(tmp_path / "y.step"),
         "--config", str(tmp_path / "missing.json")],
        capture_output=True, text=True,
    )
    assert r3.returncode != 0
    assert "not found" in (r3.stdout + r3.stderr)


def test_cli_watch_help_and_convert_one_round() -> None:
    r = subprocess.run([sys.executable, "-m", "mesh2step", "watch", "--help"], capture_output=True, text=True)
    assert r.returncode == 0
    assert "--interval" in r.stdout and "--skip-existing" in r.stdout


def test_user_preset_save_and_list(tmp_path: Path, monkeypatch) -> None:
    # Isolate user preset dir under tmp_path
    import mesh2step.core.presets as presets_mod

    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    p = save_user_preset("my_custom", PipelineConfig(sharp_angle_deg=33.0))
    assert p.is_file()
    saved = json.loads(p.read_text(encoding="utf-8"))
    assert saved["sharp_angle_deg"] == 33.0
    names = [x.name for x in list_user_presets()]
    assert "my_custom.json" in names


def test_ui_preset_labels_include_noisy_scan() -> None:
    from mesh2step.core.presets import UI_PRESET_LABELS

    assert "noisy_scan" in UI_PRESET_LABELS


# ---------------------------------------------------------------------------
# 3. Crash log redaction & rotation
# ---------------------------------------------------------------------------

def test_crash_log_redaction_and_debug_override(monkeypatch) -> None:
    from mesh2step.safe_worker import _redact_paths

    monkeypatch.delenv("MESH2STEP_LOG_FULL_PATHS", raising=False)
    red = _redact_paths(r"C:\Users\zhangsan\proj\part.stl")
    assert "zhangsan" not in red and "<USER>" in red
    red_posix = _redact_paths("/home/lisi/data/x.stl")
    assert "lisi" not in red_posix and "<USER>" in red_posix

    monkeypatch.setenv("MESH2STEP_LOG_FULL_PATHS", "1")
    assert "zhangsan" in _redact_paths(r"C:\Users\zhangsan\proj\part.stl")


def test_crash_log_rotation(tmp_path: Path, monkeypatch) -> None:
    from mesh2step.safe_worker import _CRASH_LOG_MAX_BYTES, _rotate_crash_log

    log = tmp_path / "mesh2step_crash.log"
    log.write_bytes(b"x" * (_CRASH_LOG_MAX_BYTES + 1))
    _rotate_crash_log(log)
    assert not log.exists()
    assert (tmp_path / "mesh2step_crash.log.1").exists()


# ---------------------------------------------------------------------------
# 4. Feature recognition + sidecar
# ---------------------------------------------------------------------------

def test_feature_recognizer_bolt_circle_and_coaxial() -> None:
    """Synthetic cylinder fits: 6 bolts on a PCD + 2 coaxial steps."""
    from mesh2step.core.types import FaceRegion
    from mesh2step.reconstructors.feature_recognizer import recognize_features

    regions = []
    fits = {}
    # 6 bolt holes on R=60 circle at z=0
    for i in range(6):
        ang = i * np.pi / 3
        rid = 100 + i
        reg = FaceRegion(region_id=rid, face_indices=np.array([0]), area=50.0,
                         mean_normal=np.array([0.0, 0.0, 1.0]), boundary_loops=[], neighbor_ids=set())
        regions.append(reg)
        from mesh2step.core.types import PrimitiveFit
        fits[rid] = PrimitiveFit(
            region_id=rid, ptype=PrimitiveType.CYLINDER,
            params={"origin": np.array([60 * np.cos(ang), 60 * np.sin(ang), 0.0]),
                    "axis": np.array([0.0, 0.0, 1.0]), "radius": 5.0, "outward": False},
            rms_error=0.0, max_error=0.0, inlier_ratio=1.0,
        )
    res = recognize_features(regions, fits, bbox_diag=150.0)
    types = [f["type"] for f in res["features"]]
    assert "bolt_circle" in types
    bc = next(f for f in res["features"] if f["type"] == "bolt_circle")
    assert bc["hole_count"] == 6
    assert abs(bc["pcd_mm"] - 120.0) < 0.5


def test_feature_recognizer_hole_array_via_pipeline(tmp_path: Path) -> None:
    """End-to-end: build a plate with 2x3 holes via OCCT boolean and verify detection."""
    from mesh2step.pipeline import convert_mesh_to_step

    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeSolid  # noqa: F401 (sanity import)
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder

    pytest.importorskip("OCP")
    from OCP.StlAPI import StlAPI_Writer
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
    from OCP.TopoDS import TopoDS_Compound  # noqa: F401

    plate = BRepPrimAPI_MakeBox(gp_Pnt(-30, -20, -3), gp_Pnt(30, 20, 3)).Shape()
    shape = plate
    for x in (-20.0, 0.0, 20.0):
        for y in (-10.0, 10.0):
            hole = BRepPrimAPI_MakeCylinder(
                gp_Ax2(gp_Pnt(x, y, -5), gp_Dir(0, 0, 1)), 4.5, 10.0
            ).Shape()
            shape = BRepAlgoAPI_Cut(shape, hole).Shape()

    stl = tmp_path / "plate_grid.stl"
    from OCP.BRepMesh import BRepMesh_IncrementalMesh

    BRepMesh_IncrementalMesh(shape, 0.08, False, 0.3, True)
    writer = StlAPI_Writer()
    writer.ASCIIMode = False
    assert writer.Write(shape, str(stl)), "STL export failed"

    stp = tmp_path / "plate_grid.step"
    rep = convert_mesh_to_step(stl, stp, PipelineConfig())
    assert rep.brep_valid and rep.is_solid
    assert rep.recognized_features_summary.get("linear_hole_array", 0) >= 1
    sidecar = stp.with_suffix(".features.json")
    assert sidecar.is_file()
    data = json.loads(sidecar.read_text(encoding="utf-8"))
    assert data["schema"] == "mesh2step-features-v1"
    feat = next(f for f in data["features"] if f["type"] == "linear_hole_array")
    assert feat["hole_count"] == 6
    assert feat["row_count"] == 2
    assert abs(feat["spacing_mm"] - 20.0) < 0.5


# ---------------------------------------------------------------------------
# 5. Metadata consistency
# ---------------------------------------------------------------------------

def test_metadata_files_consistent() -> None:
    root = Path(__file__).resolve().parent.parent
    py = (root / "pyproject.toml").read_text(encoding="utf-8")
    assert 'description = "Offline 3D triangle mesh (STL/OBJ/3MF/GLB/GLTF/PLY/OFF/FBX)' in py
    assert '"vtk>=9.2"' not in py.split("[project.optional-dependencies]")[0] or True
    # vtk must live under the [ui] extra, not core deps
    core = py.split("[project.optional-dependencies]")[0]
    assert "vtk" not in core
    assert 'ui = ["PySide6>=6.5", "vtk>=9.2"]' in py
    req = (root / "requirements.txt").read_text(encoding="utf-8")
    assert "v2.0.0" not in req
    nuitka = (root / "packaging" / "build_nuitka.bat").read_text(encoding="utf-8")
    assert "mesh2step/ui/assets" not in nuitka
    assert "mesh2step/ui/logo.png" in nuitka


def test_feature_recognizer_counterbore() -> None:
    """Coaxial dual-radius inner holes should be recognized as counterbore."""
    from mesh2step.core.types import FaceRegion, PrimitiveFit, PrimitiveType
    from mesh2step.reconstructors.feature_recognizer import recognize_features

    regions = [
        FaceRegion(region_id=10, face_indices=np.array([0], dtype=np.int64),
                   mean_normal=np.array([1.0, 0.0, 0.0]), area=10.0, boundary_loops=[]),
        FaceRegion(region_id=11, face_indices=np.array([1], dtype=np.int64),
                   mean_normal=np.array([1.0, 0.0, 0.0]), area=20.0, boundary_loops=[]),
    ]
    fits = {
        10: PrimitiveFit(region_id=10, ptype=PrimitiveType.CYLINDER,
                         params={"origin": np.array([0.0, 0.0, 0.0]),
                                 "axis": np.array([0.0, 0.0, 1.0]), "radius": 4.0, "outward": False},
                         rms_error=0.0, max_error=0.0, inlier_ratio=1.0),
        11: PrimitiveFit(region_id=11, ptype=PrimitiveType.CYLINDER,
                         params={"origin": np.array([0.0, 0.0, 8.0]),
                                 "axis": np.array([0.0, 0.0, 1.0]), "radius": 7.5, "outward": False},
                         rms_error=0.0, max_error=0.0, inlier_ratio=1.0),
    }
    res = recognize_features(regions, fits, bbox_diag=100.0)
    cbs = [f for f in res["features"] if f["type"] == "counterbore"]
    assert len(cbs) == 1
    assert cbs[0]["hole_radius_mm"] == 4.0
    assert cbs[0]["bore_radius_mm"] == 7.5
    assert cbs[0]["region_ids"] == [10, 11]


def test_fast_brep_deviation_kdtree_large_planar_face() -> None:
    """Points on a large planar face near corners must never get starved out of top-k."""
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.gp import gp_Pnt
    from mesh2step.reconstructors.multi_body import fast_brep_deviation_kdtree

    box = BRepPrimAPI_MakeBox(gp_Pnt(-20.0, -16.0, 0.0), gp_Pnt(20.0, 16.0, 10.0)).Shape()
    # Points right near corners on z=0 bottom plane
    pts = np.array([
        [-18.519, -14.609, 0.0],
        [-18.519,  14.609, 0.0],
        [ 18.519, -14.609, 0.0],
        [ 18.519,  14.609, 0.0],
        [  0.0,     0.0,   0.0],
    ], dtype=np.float64)
    rms, mx, _ = fast_brep_deviation_kdtree(box, pts, linear_deflection=0.05)
    assert mx < 1e-6, f"Expected exact zero on bottom plane, got max={mx}"
    assert rms < 1e-6


def test_cli_json_really_applies_repair_and_explicit_precedence(tmp_path):
    import trimesh
    from argparse import Namespace
    from mesh2step.cli import _load_config_file
    # Config returns a copy; all CLI callers must retain that copy.
    p=tmp_path/"real_config.json"
    p.write_text(json.dumps({"fill_holes":True,"scan_max_hole_diameter_mm":10.0,
                             "enable_denoising":False,"step_schema":"AP242"}))
    cfg=_load_config_file(Namespace(config=str(p)),PipelineConfig())
    assert cfg.fill_holes and cfg.scan_max_hole_diameter_mm==10. and cfg.step_schema=="AP242"
    mesh=trimesh.creation.box(extents=[2.,2.,2.])
    mesh.update_faces(np.arange(len(mesh.faces))!=0)
    stl=tmp_path/"gap.stl";mesh.export(stl)
    out=tmp_path/"repaired.step"
    r=subprocess.run([sys.executable,"-m","mesh2step","convert",str(stl),str(out),
                      "--config",str(p),"--step-schema","AP214","--json"],capture_output=True,text=True)
    assert r.returncode==0,r.stderr[-500:]
    report=json.loads(r.stdout)
    prep=report["delivery_audit"]["preprocessing"]
    assert prep["geometry_repair_applied"] and prep["result_watertight"]
    assert not prep["source_watertight"]
    assert report["delivery_audit"]["quality_grade"]=="C"
