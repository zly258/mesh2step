"""Phase-3 tests: interactive ReverseEngineeringSession & headless PySide6 MainWindow audit."""

from __future__ import annotations

import os
from pathlib import Path

from mesh2step.benchmark import generate_benchmark_suite
from mesh2step.session import ReverseEngineeringSession
from mesh2step.core.types import PrimitiveType


def test_phase3_session_merge_split_force_heatmap(tmp_path: Path):
    """Verify manual merge, split, forced primitive override, heatmap computation, and STEP export."""
    manifest = generate_benchmark_suite(tmp_path / "bench")
    bearing_stl = [m["stl"] for m in manifest if m["name"] == "10_bearing_housing"][0]

    sess = ReverseEngineeringSession()
    regions = sess.load_mesh(bearing_stl)
    n0 = len(regions)
    assert n0 == 11

    # Region IDs depend on segmentation order. Choose an actual planar
    # region with enough source triangles for a meaningful manual split.
    rid = max((r for r in regions if sess.fits[r.region_id].ptype==PrimitiveType.PLANE
               and len(r.face_indices)>=4),key=lambda r:len(r.face_indices)).region_id
    fit_forced = sess.force_primitive_type(rid, PrimitiveType.FREEFORM)
    assert fit_forced.ptype == PrimitiveType.FREEFORM
    # Revert back to auto
    fit_auto = sess.force_primitive_type(rid, None)
    assert fit_auto.ptype == PrimitiveType.PLANE

    # Split the selected source region -> region count increases by 1
    r_a, r_b = sess.split_region(rid)
    assert len(sess.regions) == n0 + 1

    # 3. Merge the two split halves back -> region count restored to n0
    sess.merge_regions([r_a, r_b])
    assert len(sess.regions) == n0

    # 4. Rebuild B-Rep, compute per-vertex error heatmap, and export STEP
    info = sess.rebuild_brep()
    assert info["brep_valid"] and info["is_solid"]
    errs = sess.compute_error_heatmap()
    assert errs.shape == (len(sess.mesh.vertices),)
    assert float(errs.mean()) < 0.05

    out_step = tmp_path / "bearing_interactive.step"
    sess.export_current_step(out_step)
    assert out_step.exists() and out_step.stat().st_size > 0


def test_phase3_pyside6_mainwindow_offscreen_render(tmp_path: Path):
    """Verify PySide6 Fluent MainWindow launches offscreen, loads demo bearing housing, and renders cleanly."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from mesh2step.ui.fluent_theme import configure_fluent_app
    from mesh2step.ui.main_window import MainWindow
    from mesh2step.ui.qt_compat import QtWidgets
    from mesh2step.ui.viewport_3d import MeshViewport3D

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    configure_fluent_app(app)

    win = MainWindow()
    win.resize(1340, 820)
    win.show()
    bench_ui = generate_benchmark_suite(tmp_path / 'ui_bench')
    win.load_mesh_file(bench_ui[-1]['stl'], synchronous=True)
    win.session.rebuild_brep()
    win._refresh_property_grid()
    app.processEvents()

    assert win.region_tree.topLevelItemCount() == 2
    assert sum(win.region_tree.topLevelItem(i).childCount() for i in range(win.region_tree.topLevelItemCount())) == 11

    # Verify all 3 visual modes render cleanly to offscreen pixmap
    for mode in (MeshViewport3D.MODE_REGION, MeshViewport3D.MODE_PRIMITIVE, MeshViewport3D.MODE_HEATMAP):
        win._set_view_mode(mode)
        app.processEvents()
        pix = win.grab()
        assert pix.width() >= 1000 and pix.height() >= 700
        out_png = tmp_path / f"ui_{mode}.png"
        assert pix.save(str(out_png))
        assert out_png.stat().st_size > 10_000

    win.close()
