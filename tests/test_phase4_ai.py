"""Phase-4 tests: STEP->labeled mesh dataset gen, lightweight ONNX export (<30MB), and offline AI reconstruction."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

onnx = pytest.importorskip("onnx")

from mesh2step.ai.dataset_gen import generate_labeled_dataset
from mesh2step.ai.onnx_segmenter import DEFAULT_ONNX_PATH, OnnxFaceSegmenter
from mesh2step.ai.train_export_onnx import train_and_export_onnx
from mesh2step.benchmark import generate_benchmark_suite
from mesh2step.pipeline import convert_mesh_to_step
from mesh2step.core.types import PipelineConfig


def test_phase4_dataset_train_export_and_ai_pipeline(tmp_path: Path):
    """End-to-end Phase 4: generate labeled dataset -> train & export ONNX -> offline onnxruntime STL->STEP."""
    ds_dir = tmp_path / "ai_dataset"
    manifest = generate_labeled_dataset(ds_dir, deflections=(0.05,), noise_levels=(0.0, 0.015))
    assert len(manifest) >= 20

    onnx_path = tmp_path / "face_prim_net_test.onnx"
    stats = train_and_export_onnx(ds_dir, onnx_path, epochs=40)
    assert onnx_path.exists()
    # Must stay far under the 30 MB budget
    assert stats["model_size_kb"] < 30 * 1024
    assert stats["train_accuracy"] >= 0.85

    # Validate ONNX graph integrity
    model = onnx.load(str(onnx_path))
    onnx.checker.check_model(model)

    # Run offline AI-enhanced STL -> STEP conversion on benchmark parts (cylinder, bearing housing, frustum cone)
    bench_dir = tmp_path / "bench"
    bench = generate_benchmark_suite(bench_dir)
    selected = [b for b in bench if b["name"] in ("03_cylinder", "07_frustum_cone", "10_bearing_housing")]

    cfg = PipelineConfig(segmentation_backend="ai", onnx_model_path=str(onnx_path))
    for item in selected:
        out_step = tmp_path / f"{item['name']}_ai.step"
        rep = convert_mesh_to_step(item["stl"], out_step, cfg)
        assert out_step.exists() and out_step.stat().st_size > 0
        assert rep.brep_valid, f"{item['name']} AI BRep invalid: {rep.warnings}"
        assert rep.is_solid
        assert rep.fit_rms_mm < 0.05
        assert rep.elapsed_sec < 10.0


def test_phase4_bundled_pretrained_onnx_and_ui_toggle(tmp_path: Path):
    """Verify bundled pre-trained face_prim_net.onnx exists, loads in onnxruntime, and toggles cleanly in UI."""
    assert DEFAULT_ONNX_PATH.exists(), "Bundled pre-trained ONNX model missing!"
    assert DEFAULT_ONNX_PATH.stat().st_size < 30 * 1024 * 1024

    seg = OnnxFaceSegmenter(DEFAULT_ONNX_PATH)
    assert seg.session is not None

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from mesh2step.ui.fluent_theme import configure_fluent_app
    from mesh2step.ui.main_window import MainWindow
    from mesh2step.ui.qt_compat import QtWidgets

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    configure_fluent_app(app)
    win = MainWindow()
    # Switch combo to AI Enhanced (index 1) and load demo bearing housing
    win.cmb_backend.setCurrentIndex(1)
    assert win._collect_cfg().segmentation_backend == "ai"
    assert win.cmb_backend.currentIndex() == 1
    win.close()
