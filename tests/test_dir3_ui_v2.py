"""V2.0 Direction-3 tests: Undo/Redo, direct radius edit, batch dialog scan, and V2.0 UI integration."""

from __future__ import annotations

import os
from pathlib import Path

from mesh2step.benchmark import generate_benchmark_suite
from mesh2step.session import ReverseEngineeringSession
from mesh2step.core.types import PipelineConfig, PrimitiveType


def test_dir3_session_undo_redo_and_radius_edit(tmp_path: Path):
    """Verify Undo/Redo stack and direct CAD radius override on cylinder region."""
    bench = generate_benchmark_suite(tmp_path / "bench")
    cyl_stl = [m["stl"] for m in bench if m["name"] == "03_cylinder"][0]

    sess = ReverseEngineeringSession()
    sess.load_mesh(cyl_stl)
    assert len(sess.regions) == 3
    assert not sess.can_undo()

    # Find cylinder region
    cyl_id = [rid for rid, f in sess.fits.items() if f.ptype == PrimitiveType.CYLINDER][0]
    orig_r = sess.fits[cyl_id].params["radius"]
    assert abs(orig_r - 15.0) < 0.05

    # Split + Undo + Redo
    r_a, r_b = sess.split_region(cyl_id)
    assert len(sess.regions) == 4
    assert sess.can_undo()

    assert sess.undo()
    assert len(sess.regions) == 3
    assert sess.can_redo()

    assert sess.redo()
    assert len(sess.regions) == 4

    assert sess.undo()
    assert len(sess.regions) == 3

    # Direct radius override (snap to exact 16.000 mm)
    cyl_id2 = [rid for rid, f in sess.fits.items() if f.ptype == PrimitiveType.CYLINDER][0]
    sess.update_region_radius(cyl_id2, 16.0)
    assert sess.fits[cyl_id2].params["radius"] == 16.0


def test_dir3_batch_dialog_and_mainwindow_v2_offscreen(tmp_path: Path):
    """Verify BatchConvertDialog scan and upgraded V2.0 MainWindow offscreen launch."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from mesh2step.ui.batch_dialog import BatchConvertDialog
    from mesh2step.ui.fluent_theme import configure_fluent_app
    from mesh2step.ui.main_window import MainWindow
    from mesh2step.ui.qt_compat import QtWidgets

    bench = generate_benchmark_suite(tmp_path / "bench")
    stl_dir = Path(bench[0]["stl"]).parent

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    configure_fluent_app(app)

    dlg = BatchConvertDialog(PipelineConfig())
    n_found = dlg.scan_directory(stl_dir)
    assert n_found == 10
    dlg.close()

    win = MainWindow()
    assert win.acceptDrops()
    bench_ui = generate_benchmark_suite(tmp_path / 'ui_bench')
    win.load_mesh_file(bench_ui[-1]['stl'], synchronous=True)
    assert win.region_tree.topLevelItemCount() == 2
    assert sum(win.region_tree.topLevelItem(i).childCount() for i in range(win.region_tree.topLevelItemCount())) == 11
    win.close()
