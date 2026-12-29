"""Comprehensive Fusion-only UI, 3-tier crash-resilience & loft self-tests (V8.9.2)."""

from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path

import numpy as np
import trimesh

from mesh2step.safe_worker import (
    safe_reconstruct_assembly_to_step,
    safe_reconstruct_from_state,
    safe_reconstruct_to_step,
)
from mesh2step.session import ReverseEngineeringSession
from mesh2step.core.types import PipelineConfig, PrimitiveType


def _make_box_stl(path: Path) -> None:
    m = trimesh.creation.box(extents=(40.0, 30.0, 20.0))
    m.export(str(path))


def _make_square_to_round_loft_stl(path: Path, n_z: int = 32, n_circ: int = 64) -> None:
    """Synthetic square-to-round variable-section loft transition (~4000-5500 faces)."""
    height = 80.0
    half_sq = 25.0
    radius = 16.0

    rings = []
    for iz in range(n_z + 1):
        t = iz / n_z
        z = t * height
        pts = []
        for ic in range(n_circ):
            ang = 2.0 * np.pi * ic / n_circ
            ca, sa = np.cos(ang), np.sin(ang)
            # Square profile parameterized by angle
            scale_sq = half_sq / max(abs(ca), abs(sa), 1e-6)
            sx, sy = ca * scale_sq, sa * scale_sq
            # Circle profile
            cx, cy = radius * ca, radius * sa
            # Smooth S-curve transition
            s = t * t * (3.0 - 2.0 * t)
            x = (1.0 - s) * sx + s * cx
            y = (1.0 - s) * sy + s * cy
            pts.append([x, y, z])
        rings.append(pts)

    verts = np.asarray(rings, dtype=np.float64).reshape(-1, 3)
    faces = []
    for iz in range(n_z):
        r0 = iz * n_circ
        r1 = (iz + 1) * n_circ
        for ic in range(n_circ):
            ic_next = (ic + 1) % n_circ
            faces.append([r0 + ic, r0 + ic_next, r1 + ic_next])
            faces.append([r0 + ic, r1 + ic_next, r1 + ic])

    # Cap bottom and top
    bot_center = len(verts)
    top_center = len(verts) + 1
    verts = np.vstack([verts, [[0.0, 0.0, 0.0], [0.0, 0.0, height]]])
    top_r = n_z * n_circ
    for ic in range(n_circ):
        ic_next = (ic + 1) % n_circ
        faces.append([bot_center, ic_next, ic])
        faces.append([top_center, top_r + ic, top_r + ic_next])

    m = trimesh.Trimesh(vertices=verts, faces=np.asarray(faces, dtype=np.int64), process=True)
    m.export(str(path))


def _make_two_body_stl(path: Path) -> None:
    b1 = trimesh.creation.box(extents=(20.0, 20.0, 20.0))
    b2 = trimesh.creation.cylinder(radius=8.0, height=24.0, sections=24)
    b2.apply_translation([45.0, 0.0, 0.0])
    comb = trimesh.util.concatenate([b1, b2])
    comb.export(str(path))


def _make_degenerate_sliver_stl(path: Path) -> None:
    """Create a nasty STL with duplicate vertices, zero-area slivers, and a valid tetrahedron."""
    verts = np.array(
        [
            [0.0, 0.0, 0.0],
            [20.0, 0.0, 0.0],
            [0.0, 20.0, 0.0],
            [0.0, 0.0, 20.0],
            [10.0, 0.0, 0.0],  # collinear sliver vertex
        ],
        dtype=np.float64,
    )
    faces = np.array(
        [
            [0, 2, 1],
            [0, 1, 3],
            [1, 2, 3],
            [2, 0, 3],
            [0, 4, 1],  # zero-area collinear sliver!
        ],
        dtype=np.int64,
    )
    m = trimesh.Trimesh(vertices=verts, faces=faces, process=False)
    m.export(str(path))


def test_zero_qss_and_global_fusion_style() -> None:
    """The main workbench keeps pure Fusion; the optional welcome dialog is separately styled."""
    pkg_root = Path(__file__).resolve().parent.parent / "mesh2step"
    offenders: list[str] = []
    for py_file in pkg_root.rglob("*.py"):
        txt = py_file.read_text(encoding="utf-8")
        relative=py_file.relative_to(pkg_root).as_posix()
        if "setStyleSheet" in txt and relative!="ui/startup_notice.py":
            offenders.append(relative)
    assert not offenders, f"Found forbidden setStyleSheet calls in: {offenders}"

    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from mesh2step.ui.fluent_theme import build_fluent_stylesheet, configure_fluent_app
    from mesh2step.ui.main_window import MainWindow
    from mesh2step.ui.qt_compat import QtWidgets

    assert build_fluent_stylesheet() == ""
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    configure_fluent_app(app)
    assert app.style().objectName().lower() == "fusion"
    assert app.styleSheet() == ""

    win = MainWindow()
    win.show()
    app.processEvents()
    for w in win.findChildren(QtWidgets.QWidget):
        assert w.styleSheet() == "", f"Widget {w} has non-empty QSS: {w.styleSheet()}"
    win.close()


def test_isolated_rebuild_3tier_crash_fallback() -> None:
    with tempfile.TemporaryDirectory() as td:
        stl = Path(td) / "box.stl"
        stp_ok = Path(td) / "box_ok.stp"
        stp_t2 = Path(td) / "box_t2.stp"
        stp_t3 = Path(td) / "box_t3.stp"
        _make_box_stl(stl)

        # Tier 1: Normal isolated subprocess rebuild
        rep1 = safe_reconstruct_to_step(stl, stp_ok, PipelineConfig())
        assert rep1["status"] == "ok"
        assert rep1["safe_fallback_used"] is False
        assert rep1["brep_valid"] is True
        assert rep1["is_solid"] is True
        assert stp_ok.is_file() and stp_ok.stat().st_size > 200

        # Tier 2: Simulated C++ SIGSEGV (exit 139) in primary worker -> auto-fallback to safe mode
        rep2 = safe_reconstruct_to_step(
            stl, stp_t2, PipelineConfig(), _simulate_primary_crash=True
        )
        assert rep2["status"] == "ok"
        assert rep2["safe_fallback_used"] is True
        assert rep2["fallback_tier"] == "safe"
        assert rep2["brep_valid"] is True
        assert stp_t2.is_file() and stp_t2.stat().st_size > 200

        # Tier 3: Both primary AND safe workers segfault -> auto-fallback to ultra_safe pure faceted mode
        rep3 = safe_reconstruct_to_step(
            stl,
            stp_t3,
            PipelineConfig(),
            _simulate_primary_crash=True,
            _simulate_safe_crash=True,
        )
        assert rep3["status"] == "ok"
        assert rep3["safe_fallback_used"] is True
        assert rep3["fallback_tier"] == "ultra_safe"
        assert rep3["brep_valid"] is True
        assert stp_t3.is_file() and stp_t3.stat().st_size > 200


def test_state_mode_zero_duplicate_and_manual_edit_isolation() -> None:
    """Verify state-mode isolated rebuild reuses session regions/fits (including manual edits)."""
    with tempfile.TemporaryDirectory() as td:
        stl = Path(td) / "box_state.stl"
        stp = Path(td) / "box_state.stp"
        _make_box_stl(stl)

        sess = ReverseEngineeringSession()
        sess.load_mesh(stl, PipelineConfig())
        assert len(sess.regions) >= 6
        # Apply a manual edit so has_manual_edits() is True
        sess.force_primitive_type(sess.regions[0].region_id, PrimitiveType.PLANE)
        assert sess.has_manual_edits()

        prog_events: list[tuple[int, str]] = []
        rep = safe_reconstruct_from_state(
            sess.mesh,
            sess.regions,
            sess.rag,
            sess.fits,
            sess.cfg,
            stp,
            progress_cb=lambda p, m: prog_events.append((p, m)),
        )
        assert rep["status"] == "ok"
        assert rep["brep_valid"] is True
        assert rep["is_solid"] is True
        assert len(prog_events) >= 2
        assert stp.is_file() and stp.stat().st_size > 200


def test_square_to_round_variable_loft_never_crashes() -> None:
    """Test a high-density square-to-round transition loft (~4200 faces) end-to-end."""
    with tempfile.TemporaryDirectory() as td:
        stl = Path(td) / "14_square_to_round_loft.stl"
        stp = Path(td) / "14_square_to_round_loft.stp"
        _make_square_to_round_loft_stl(stl)
        rep = safe_reconstruct_to_step(stl, stp, PipelineConfig())
        assert rep["status"] == "ok"
        assert rep["brep_valid"] is True
        assert stp.is_file() and stp.stat().st_size > 500


def test_assembly_isolated_export_and_crash_fallback() -> None:
    with tempfile.TemporaryDirectory() as td:
        stl = Path(td) / "two_body.stl"
        stp1 = Path(td) / "two_body_ok.stp"
        stp2 = Path(td) / "two_body_fb.stp"
        _make_two_body_stl(stl)

        rep1 = safe_reconstruct_assembly_to_step(stl, stp1, PipelineConfig())
        assert rep1["status"] == "ok"
        assert stp1.is_file() and stp1.stat().st_size > 200

        rep2 = safe_reconstruct_assembly_to_step(
            stl, stp2, PipelineConfig(), _simulate_primary_crash=True
        )
        assert rep2["status"] == "ok"
        assert rep2["safe_fallback_used"] is True
        assert stp2.is_file() and stp2.stat().st_size > 200


def test_degenerate_sliver_stl_never_crashes() -> None:
    with tempfile.TemporaryDirectory() as td:
        stl = Path(td) / "sliver.stl"
        stp = Path(td) / "sliver.stp"
        _make_degenerate_sliver_stl(stl)
        rep = safe_reconstruct_to_step(stl, stp, PipelineConfig())
        assert rep["status"] == "ok"
        assert stp.is_file() and stp.stat().st_size > 100


def test_gui_one_click_isolated_rebuild_and_export(monkeypatch) -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    # This is a reconstruction/export test, not an interactive sponsorship
    # or network update prompt test. Keep the actual window and worker,
    # but disable the unrelated startup modal in headless automation.
    from mesh2step.ui.startup_notice import StartupNoticeController
    monkeypatch.setattr(StartupNoticeController, "schedule_startup_check", lambda *_a, **_kw: None)
    # Earlier widget/style tests may already have scheduled a controller
    # timer; patch the actual background entry and dialog as well.
    monkeypatch.setattr(StartupNoticeController, "_begin", lambda *_a, **_kw: None)
    monkeypatch.setattr(StartupNoticeController, "show_dialog", lambda *_a, **_kw: None)
    from mesh2step.ui.fluent_theme import configure_fluent_app
    from mesh2step.ui.main_window import MainWindow
    from mesh2step.ui.qt_compat import QtWidgets

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    configure_fluent_app(app)
    win = MainWindow()
    msgs: list[str] = []
    win._show_message_box = lambda text, tone="info", title=None: msgs.append(f"{tone}:{text}")
    win.show()

    with tempfile.TemporaryDirectory() as td:
        stl = Path(td) / "gui_box.stl"
        out_stp = Path(td) / "gui_box_out.stp"
        _make_box_stl(stl)

        win.load_mesh_file(str(stl))
        t0 = time.perf_counter()
        while win._busy and time.perf_counter() - t0 < 20:
            app.processEvents()
            time.sleep(0.03)
        assert win.session.mesh is not None
        assert win.btn_rebuild.isEnabled()

        win._on_one_click_convert()
        t0 = time.perf_counter()
        while win._busy and time.perf_counter() - t0 < 40:
            app.processEvents()
            time.sleep(0.03)
        assert win.session.has_rebuilt_result()
        assert win.btn_export.isEnabled()
        assert any("重建完成" in m for m in msgs)

        # Instant export from isolated cache
        info = win.session.export_current_step(out_stp)
        assert info.get("brep_valid") is True
        assert out_stp.is_file() and out_stp.stat().st_size > 200

    win.close()


def test_configurable_step_export_styles_decomposed_and_solid() -> None:
    """Verify editable_regions decomposes STEP into independent named faces, while single_solid stays unified."""
    with tempfile.TemporaryDirectory() as td:
        stl = Path(td) / "box_styles.stl"
        stp_edit = Path(td) / "box_editable.stp"
        stp_split = Path(td) / "box_split.stp"
        stp_solid = Path(td) / "box_solid.stp"
        _make_box_stl(stl)

        rep_e = safe_reconstruct_to_step(stl, stp_edit, PipelineConfig(step_export_style="editable_regions"))
        assert rep_e["status"] == "ok" and stp_edit.is_file()
        edit_txt = stp_edit.read_text(encoding="utf-8", errors="ignore")
        # Editable decomposed STEP must contain multiple named feature faces (e.g. F001_Plane..F006_Plane)
        assert "F001_Plane" in edit_txt and "F002_Plane" in edit_txt
        assert edit_txt.count("PRODUCT(") >= 6

        rep_s = safe_reconstruct_to_step(stl, stp_solid, PipelineConfig(step_export_style="single_solid"))
        assert rep_s["status"] == "ok" and rep_s["is_solid"] is True and stp_solid.is_file()
        solid_txt = stp_solid.read_text(encoding="utf-8", errors="ignore")
        assert "ISO-10303-21" in solid_txt

        # Multi-body split_bodies style
        stl2 = Path(td) / "two_body_style.stl"
        _make_two_body_stl(stl2)
        rep_sp = safe_reconstruct_to_step(stl2, stp_split, PipelineConfig(step_export_style="split_bodies"))
        assert rep_sp["status"] == "ok" and stp_split.is_file()


def test_release_v1_0_0_hygiene_and_gui_default_export_style() -> None:
    """Verify packaging hygiene and supported GUI STEP export style."""
    import mesh2step

    parts = mesh2step.__version__.split(".")
    assert len(parts) == 3 and all(p.isdigit() for p in parts)
    repo_root = Path(__file__).resolve().parent.parent
    assert not (repo_root / "ai_dataset_cache").exists()
    assert not (repo_root / "benchmark_out").exists()
    # The current startup notice explicitly uses these packaged PNG assets.
    assets=repo_root / "mesh2step" / "ui" / "assets"
    assert (assets / "alipay_qr.png").is_file()
    assert (assets / "check_white.png").is_file()
    assert all(p.is_file() and p.suffix.lower()==".png" for p in assets.iterdir())

    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from mesh2step.ui.fluent_theme import configure_fluent_app
    from mesh2step.ui.main_window import MainWindow
    from mesh2step.ui.qt_compat import QtWidgets

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    configure_fluent_app(app)
    win = MainWindow()
    assert win._collect_cfg().step_export_style in ("editable_regions", "split_bodies", "single_solid")
    assert win.region_tree.alternatingRowColors() is False
    assert win.prop_tree.alternatingRowColors() is False
    win.close()



def test_invalid_step_readback_retries_instead_of_reporting_success(tmp_path, monkeypatch):
    from mesh2step import safe_worker
    from mesh2step.core.types import PipelineConfig
    path=tmp_path/"candidate.step"
    attempts=[]
    def fake_spawn(output_step, mode, **kwargs):
        attempts.append(mode)
        path.write_text("ISO-10303-21; diagnostic test")
        if mode=="normal":
            return 0,{"status":"ok","brep_valid":False,"quality_grade":"F",
                      "delivery_audit":{"quality_reasons":["invalid face on STEP readback"]}},""
        return 0,{"status":"ok","brep_valid":True,"quality_grade":"C","warnings":[]},""
    monkeypatch.setattr(safe_worker,"_spawn_worker_once",fake_spawn)
    monkeypatch.setattr(safe_worker,"_append_crash_log",lambda *_a,**_kw:None)
    result=safe_worker._run_with_3tier_fallback("test", path, input_mesh="fixture.stl",
                                              cfg=PipelineConfig(),timeout_sec=5.)
    assert attempts==["normal","safe"]
    assert result["fallback_tier"]=="safe" and result["quality_grade"]=="C"
    assert any("STEP 回读校验失败" in w for w in result["warnings"])
