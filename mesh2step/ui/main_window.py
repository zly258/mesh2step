"""Mesh2STEP V3.0 — Single-Tab Multi-Group Fluent CAD Reverse Engineering Workbench."""

from __future__ import annotations

import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any, Callable


from ..safe_worker import safe_reconstruct_assembly_to_step
from ..core.occ_compat import BACKEND
from ..session import ReverseEngineeringSession
from ..core.types import PipelineConfig, PrimitiveType
from .batch_dialog import BatchConvertDialog
from .fluent_theme import configure_fluent_app, fixed_button
from .fluent_widgets import (
    ColorSwatch,
    FluentTreeWidget,
    LoadingOverlay,
    LogConsoleWidget,
    PropertyGridWidget,
    auto_fit_combo,
    auto_fit_spinbox,
    field_label,
    restore_window_state,
    save_window_state,
)
from .qt_compat import QtCore, QtGui, QtWidgets, Signal, Slot
from .. import __version__ as MESH2STEP_VERSION
from .viewport_common import PRIMITIVE_COLORS
from .viewport_3d import MeshViewport3D
from .vtk_viewport import create_viewport_3d

_PTYPE_LABELS: dict[PrimitiveType, str] = {
    PrimitiveType.PLANE: "平面",
    PrimitiveType.CYLINDER: "圆柱",
    PrimitiveType.CONE: "圆锥",
    PrimitiveType.SPHERE: "球面",
    PrimitiveType.TORUS: "圆环",
    PrimitiveType.FILLET: "倒角",
    PrimitiveType.FREEFORM: "自由曲面",
}


class _BackgroundWorker(QtCore.QObject):
    """Freeze-free QThread worker with live progress & full traceback reporting."""

    progress_changed = Signal(int, str)
    finished_ok = Signal(object)
    failed = Signal(str)

    def __init__(self, fn: Callable[[], Any]) -> None:
        super().__init__()
        self._fn = fn

    def run(self) -> None:
        try:
            self.finished_ok.emit(self._fn())
        except Exception as exc:
            tb = traceback.format_exc(limit=3).strip()
            self.failed.emit(f"{type(exc).__name__}: {exc}\n{tb}")


class MainWindow(QtWidgets.QMainWindow):
    """Mesh2STEP V3.6 — Classic CAD Workbench (QMenuBar + Flat QToolBar + 3 Movable Docks + Central 3D Viewport)."""

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Mesh2STEP")
        _logo_path = Path(__file__).resolve().parent / "logo.png"
        if _logo_path.is_file():
            self.setWindowIcon(QtGui.QIcon(str(_logo_path)))
        self.resize(1400, 860)
        self.setAcceptDrops(True)
        self.setDockOptions(
            QtWidgets.QMainWindow.DockOption.AllowTabbedDocks
            | QtWidgets.QMainWindow.DockOption.AnimatedDocks
        )

        self.session = ReverseEngineeringSession()
        self._active_thread: QtCore.QThread | None = None
        self._active_worker: _BackgroundWorker | None = None
        self._pending_done_cb: Callable[[Any], None] | None = None
        self._cancel_event = threading.Event()
        self._busy = False
        self._task_t0: float | None = None
        self._task_pct: int = 0
        self._closing = False
        self._default_state: QtCore.QByteArray | None = None
        self._settings = QtCore.QSettings("Mesh2STEP", "Mesh2STEP")
        self._hidden_regions: set[int] = set()
        self._step_compare: Any = None
        self._last_seg_sig: tuple[float, float] | None = None

        self._init_ui()
        self._init_menu_bar()
        self._init_tool_bar()
        self._init_status_bar()
        self._sync_workflow_buttons()
        self._default_state = self.saveState()
        restore_window_state(self)
        for _d in (self.dock_tree, self.dock_inspector, self.dock_log):
            _d.setFeatures(QtWidgets.QDockWidget.DockWidgetFeature.DockWidgetMovable)
            _d.setFloating(False)
        self.setCorner(QtCore.Qt.Corner.BottomLeftCorner, QtCore.Qt.DockWidgetArea.LeftDockWidgetArea)
        self.setCorner(QtCore.Qt.Corner.BottomRightCorner, QtCore.Qt.DockWidgetArea.RightDockWidgetArea)
        self.log_console.log("就绪：打开网格（或拖入文件）→ 一键重建 → 导出 STP。", "INFO")
        self.viewport.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
        QtCore.QTimer.singleShot(0, self.viewport.setFocus)

    def _show_message_box(self, text: str, tone: str = "info", title: str | None = None) -> None:
        """Show a CAD Engineering Light styled QMessageBox with Chinese neutral button."""
        icon_map = {
            "info": QtWidgets.QMessageBox.Icon.Information,
            "success": QtWidgets.QMessageBox.Icon.Information,
            "warning": QtWidgets.QMessageBox.Icon.Warning,
            "error": QtWidgets.QMessageBox.Icon.Critical,
        }
        title_map = {
            "info": "提示",
            "success": "完成",
            "warning": "警告",
            "error": "错误",
        }
        box = QtWidgets.QMessageBox(self)
        box.setWindowTitle(title or title_map.get(tone, "提示"))
        box.setIcon(icon_map.get(tone, QtWidgets.QMessageBox.Icon.Information))
        box.setText(text)
        btn_ok = box.addButton("确定", QtWidgets.QMessageBox.ButtonRole.AcceptRole)
        btn_ok.setSizePolicy(QtWidgets.QSizePolicy.Policy.Fixed, QtWidgets.QSizePolicy.Policy.Fixed)
        box.setDefaultButton(btn_ok)
        box.exec()

    def resizeEvent(self, event: QtGui.QResizeEvent) -> None:
        super().resizeEvent(event)
        if getattr(self, "loading_overlay", None) is not None and self.loading_overlay.isVisible():
            self.loading_overlay.setGeometry(self.viewport.rect())

    def dragEnterEvent(self, event: QtGui.QDragEnterEvent) -> None:
        if self._busy or not event.mimeData().hasUrls():
            return
        supported = {".stl", ".obj", ".ply", ".off", ".fbx", ".stp", ".step"}
        for url in event.mimeData().urls():
            if url.isLocalFile() and Path(url.toLocalFile()).suffix.lower() in supported:
                event.acceptProposedAction()
                return

    def dropEvent(self, event: QtGui.QDropEvent) -> None:
        if self._busy:
            self.log_console.log("当前任务正在执行，请等待完成或取消后再拖入文件。", "WARN")
            return
        supported = {".stl", ".obj", ".ply", ".off", ".fbx", ".stp", ".step"}
        for url in event.mimeData().urls():
            if not url.isLocalFile():
                continue
            p = Path(url.toLocalFile())
            suf = p.suffix.lower()
            if p.is_file() and suf in supported:
                if suf in (".stp", ".step"):
                    self._save_last_dir(str(p), "paths/last_export_dir")
                    self.load_step_comparison_file(p)
                else:
                    self.load_mesh_file(p)
                event.acceptProposedAction()
                return

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        self._closing = True
        self._cancel_event.set()
        self._pending_done_cb = None
        if self._active_worker is not None:
            for sig in (
                self._active_worker.progress_changed,
                self._active_worker.finished_ok,
                self._active_worker.failed,
            ):
                try:
                    sig.disconnect()
                except Exception:
                    pass
            self._active_worker = None
        if self._active_thread is not None:
            try:
                if self._active_thread.isRunning():
                    self._active_thread.quit()
                    self._active_thread.wait(5000)
            except Exception:
                pass
            self._active_thread = None
        if hasattr(self, "viewport") and hasattr(self.viewport, "cleanup"):
            try:
                self.viewport.cleanup()
            except Exception:
                pass
        save_window_state(self)
        super().closeEvent(event)

    def _init_ui(self) -> None:
        # Full-Height Tree Rule: left & right docks span down to status bar; bottom log stays under 3D viewport
        self.setCorner(QtCore.Qt.Corner.BottomLeftCorner, QtCore.Qt.DockWidgetArea.LeftDockWidgetArea)
        self.setCorner(QtCore.Qt.Corner.BottomRightCorner, QtCore.Qt.DockWidgetArea.RightDockWidgetArea)

        # Central 3D Viewport inside crisp CAD frame
        center_frame = QtWidgets.QFrame()
        center_frame.setObjectName("panelCard")
        c_lay = QtWidgets.QVBoxLayout(center_frame)
        c_lay.setContentsMargins(0, 0, 0, 0)
        c_lay.setSpacing(0)
        self._legend_bar = QtWidgets.QFrame()
        self._legend_bar.setObjectName("viewportLegend")
        self._legend_bar.setMinimumHeight(26)
        self._legend_lay = QtWidgets.QHBoxLayout(self._legend_bar)
        self._legend_lay.setContentsMargins(8, 2, 8, 2)
        self._legend_lay.setSpacing(10)
        c_lay.addWidget(self._legend_bar, 0)
        self._section_axis: int = 2
        self._section_enabled: bool = False

        self.viewport = create_viewport_3d()
        self.viewport.region_clicked.connect(self._on_viewport_region_clicked)
        if hasattr(self.viewport, "hover_deviation"):
            self.viewport.hover_deviation.connect(self._on_hover_deviation)
        self.loading_overlay: LoadingOverlay | None = (
            None if hasattr(self.viewport, 'vtk_widget') else LoadingOverlay(self.viewport)
        )
        c_lay.addWidget(self.viewport, 1)
        self._update_color_legend(MeshViewport3D.MODE_REGION)
        self.setCentralWidget(center_frame)

        # Dock 1 (Left): Full-height Categorized Feature Tree
        self.dock_tree = QtWidgets.QDockWidget("特征区域树", self)
        self.dock_tree.setObjectName("dockFeatureTree")
        self.dock_tree.setFeatures(QtWidgets.QDockWidget.DockWidgetFeature.DockWidgetMovable)
        self.dock_tree.setAllowedAreas(
            QtCore.Qt.DockWidgetArea.LeftDockWidgetArea | QtCore.Qt.DockWidgetArea.RightDockWidgetArea
        )
        self.dock_tree.setWidget(self._build_left_tree_panel())
        self.addDockWidget(QtCore.Qt.DockWidgetArea.LeftDockWidgetArea, self.dock_tree)

        # Dock 2 (Right): Full-height Reconstruction Parameters + Categorized PropertyGrid
        self.dock_inspector = QtWidgets.QDockWidget("工具与属性", self)
        self.dock_inspector.setObjectName("dockInspector")
        self.dock_inspector.setFeatures(QtWidgets.QDockWidget.DockWidgetFeature.DockWidgetMovable)
        self.dock_inspector.setAllowedAreas(
            QtCore.Qt.DockWidgetArea.RightDockWidgetArea | QtCore.Qt.DockWidgetArea.LeftDockWidgetArea
        )
        self.dock_inspector.setWidget(self._build_right_inspector_panel())
        self.addDockWidget(QtCore.Qt.DockWidgetArea.RightDockWidgetArea, self.dock_inspector)

        # Dock 3 (Bottom under 3D viewport): Command-Line Log Console
        self.dock_log = QtWidgets.QDockWidget("命令与日志", self)
        self.dock_log.setObjectName("dockLogConsole")
        self.dock_log.setFeatures(QtWidgets.QDockWidget.DockWidgetFeature.DockWidgetMovable)
        self.dock_log.setAllowedAreas(
            QtCore.Qt.DockWidgetArea.BottomDockWidgetArea | QtCore.Qt.DockWidgetArea.TopDockWidgetArea
        )
        log_body = QtWidgets.QFrame()
        log_body.setObjectName("dockBody")
        log_lay = QtWidgets.QVBoxLayout(log_body)
        log_lay.setContentsMargins(0, 0, 0, 0)
        self.log_console = LogConsoleWidget()
        self.log_console.setMinimumHeight(86)
        log_lay.addWidget(self.log_console)
        self.dock_log.setWidget(log_body)
        self.addDockWidget(QtCore.Qt.DockWidgetArea.BottomDockWidgetArea, self.dock_log)

        # Clean default CAD dock proportions
        self.resizeDocks([self.dock_tree, self.dock_inspector], [250, 326], QtCore.Qt.Orientation.Horizontal)
        self.resizeDocks([self.dock_log], [116], QtCore.Qt.Orientation.Vertical)

    def _init_menu_bar(self) -> None:
        mb = self.menuBar()

        # 文件(&F)
        m_file = mb.addMenu("文件(&F)")
        self._act_open = m_file.addAction("打开网格...", self._on_open_mesh_dialog)
        self._act_open.setShortcut("Ctrl+O")
        self._menu_recent = m_file.addMenu("最近打开")
        self._menu_recent.aboutToShow.connect(self._rebuild_recent_menu)
        self._rebuild_recent_menu()
        m_file.addSeparator()
        self._act_export = m_file.addAction("导出 STP...", self._on_export_step_dialog)
        self._act_export.setShortcut("Ctrl+S")
        self._act_export_assembly = m_file.addAction("导出装配体 STP...", self._on_export_assembly_dialog)
        self._act_export_mesh = m_file.addAction("导出中间网格 (STL/OBJ)...", self._on_export_intermediate_mesh_dialog)
        self._act_batch = m_file.addAction("批量自动转换...", self._on_open_batch_dialog)
        self._act_batch.setShortcut("Ctrl+B")
        self._act_compare = m_file.addAction("打开 STEP 对比...", self._on_open_step_compare_dialog)
        self._act_compare.setShortcut("Ctrl+Shift+O")
        m_file.addSeparator()
        act_exit = m_file.addAction("退出", self.close)
        act_exit.setShortcut("Ctrl+Q")

        # 视图(&V) — 3 种实用着色模式 + 停靠面板开关
        m_view = mb.addMenu("视图(&V)")
        for label, mode in [
            ("区域着色", MeshViewport3D.MODE_REGION),
            ("基元着色", MeshViewport3D.MODE_PRIMITIVE),
            ("误差热力图", MeshViewport3D.MODE_HEATMAP),
        ]:
            m_view.addAction(label, lambda _c=False, m=mode: self._set_view_mode(m))
        m_view.addSeparator()
        m_std = m_view.addMenu("标准视角")
        self._std_views_order = [
            ("等轴测", "iso", "7"),
            ("前视 (XZ)", "front", "1"),
            ("后视", "back", "2"),
            ("左视 (YZ)", "left", "3"),
            ("右视", "right", "4"),
            ("俯视 (XY)", "top", "5"),
            ("仰视", "bottom", "6"),
        ]
        for label, key, sc in self._std_views_order:
            act = m_std.addAction(label, lambda _c=False, k=key: self._set_standard_view(k))
            act.setShortcut(sc)
        act_rst = m_view.addAction("重置视角", lambda: self._set_standard_view("iso"))
        act_rst.setShortcut("R")
        m_view.addSeparator()
        act_hide = m_view.addAction("隐藏选中区域", self._on_hide_selected)
        act_hide.setShortcut("H")
        act_iso = m_view.addAction("仅显示选中 (孤立)", self._on_isolate_selected)
        act_iso.setShortcut("I")
        act_show_all = m_view.addAction("显示全部区域", self._on_show_all_regions)
        act_show_all.setShortcut("Shift+A")
        # 工具(&T) — 仅保留实用入口
        m_tool = mb.addMenu("工具(&T)")
        self._act_one_click = m_tool.addAction("一键重建", self._on_one_click_convert)
        self._act_one_click.setShortcut("F5")

        # 窗口(&W) — 停靠面板开关与布局重置 (Classic CAD Workbench Rule 0)
        m_win = mb.addMenu("窗口(&W)")
        m_win.addAction(self.dock_tree.toggleViewAction())
        m_win.addAction(self.dock_inspector.toggleViewAction())
        m_win.addAction(self.dock_log.toggleViewAction())
        m_win.addSeparator()
        m_win.addAction("重置窗口布局", self._on_reset_dock_layout)

        # 帮助(&H)
        m_help = mb.addMenu("帮助(&H)")
        m_help.addAction("关于 Mesh2STEP", self._on_about_dialog)

    def _make_tb_button(
        self,
        text: str,
        slot: Callable[[], None] | None = None,
        checkable: bool = False,
        tooltip: str = "",
    ) -> QtWidgets.QToolButton:
        btn = QtWidgets.QToolButton(self)
        btn.setText(text)
        btn.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextOnly)
        btn.setCheckable(checkable)
        if tooltip:
            btn.setToolTip(tooltip)
        if slot is not None:
            btn.clicked.connect(slot)
        return btn

    def _init_tool_bar(self) -> None:
        """Clean native CAD toolbar: 打开 | 一键重建 | 导出 STP | 批量转换 | STP 对比 | 显示 + 剖切 + 视角."""
        tb = QtWidgets.QToolBar("主工具栏", self)
        tb.setObjectName("mainCadToolBar")
        tb.setMovable(False)
        tb.setFloatable(False)
        self.addToolBar(QtCore.Qt.ToolBarArea.TopToolBarArea, tb)

        self.btn_open = self._make_tb_button("打开", self._on_open_mesh_dialog, tooltip="打开三维网格 STL / OBJ / PLY / OFF / FBX (Ctrl+O)")
        self.btn_rebuild = self._make_tb_button("一键重建", self._on_one_click_convert, tooltip="自动完成分割拟合与实体重建 (F5)")
        self.btn_export = self._make_tb_button("导出 STP", self._on_export_step_dialog, tooltip="导出 STEP AP214 (.stp) (Ctrl+S)")
        self.btn_batch = self._make_tb_button("批量转换", self._on_open_batch_dialog, tooltip="输入目录 → 输出目录批量转换 STEP (Ctrl+B)")
        self.btn_compare_stp = self._make_tb_button("STP 对比", self._on_open_step_compare_dialog, tooltip="打开 STEP 模型与当前网格叠加偏差对比 (Ctrl+Shift+O)")
        self.btn_rebuild.setEnabled(False)
        self.btn_export.setEnabled(False)

        tb.addWidget(self.btn_open)
        tb.addWidget(self.btn_rebuild)
        tb.addWidget(self.btn_export)
        tb.addSeparator()
        tb.addWidget(self.btn_batch)
        tb.addWidget(self.btn_compare_stp)
        tb.addSeparator()

        tb.addWidget(QtWidgets.QLabel("显示 "))
        self._view_modes_order = [
            ("区域着色", MeshViewport3D.MODE_REGION),
            ("基元着色", MeshViewport3D.MODE_PRIMITIVE),
            ("误差热力图", MeshViewport3D.MODE_HEATMAP),
        ]
        self.cmb_view_mode = QtWidgets.QComboBox(self)
        for label, _ in self._view_modes_order:
            self.cmb_view_mode.addItem(label)
        auto_fit_combo(self.cmb_view_mode)
        self.cmb_view_mode.currentIndexChanged.connect(
            lambda idx: self._set_view_mode(self._view_modes_order[idx][1]) if 0 <= idx < len(self._view_modes_order) else None
        )
        tb.addWidget(self.cmb_view_mode)

        self.btn_section = self._make_tb_button(
            "剖切", self._on_toggle_section_panel, checkable=True, tooltip="显示/隐藏 3D 实时剖切面"
        )
        tb.addWidget(self.btn_section)

        # Compact native dropdown for standard CAD views (replaces 8 separate buttons)
        self.btn_views = QtWidgets.QToolButton(self)
        self.btn_views.setText("视角")
        self.btn_views.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.btn_views.setPopupMode(QtWidgets.QToolButton.ToolButtonPopupMode.InstantPopup)
        self.btn_views.setToolTip("切换标准正交视角 (快捷键 1-7 / R)")
        view_menu = QtWidgets.QMenu(self.btn_views)
        for lbl, key in [
            ("等轴测 (7 / R)", "iso"),
            ("前视图 (1)", "front"),
            ("后视图 (2)", "back"),
            ("左视图 (3)", "left"),
            ("右视图 (4)", "right"),
            ("俯视图 (5)", "top"),
            ("仰视图 (6)", "bottom"),
        ]:
            view_menu.addAction(lbl, lambda _c=False, k=key: self._set_standard_view(k))
        self.btn_views.setMenu(view_menu)
        tb.addWidget(self.btn_views)

        # 参数预设 menu: apply built-in/user presets & save/load current parameters
        self.btn_presets = QtWidgets.QToolButton(self)
        self.btn_presets.setText("预设")
        self.btn_presets.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.btn_presets.setPopupMode(QtWidgets.QToolButton.ToolButtonPopupMode.InstantPopup)
        self.btn_presets.setToolTip("应用内置/用户参数预设，或保存当前参数")
        preset_menu = QtWidgets.QMenu(self.btn_presets)
        from ..core.presets import UI_PRESET_LABELS
        for key, label in UI_PRESET_LABELS.items():
            preset_menu.addAction(
                label,
                lambda _c=False, k=key: self._apply_named_preset(k),
            )
        preset_menu.addSeparator()
        preset_menu.addAction("保存当前参数为预设…", lambda _c=False: self._save_user_preset())
        preset_menu.addAction("导入预设 JSON…", lambda _c=False: self._import_user_preset())
        self.btn_presets.setMenu(preset_menu)
        tb.addWidget(self.btn_presets)


    def _apply_named_preset(self, preset_key: str) -> None:
        """Apply a built-in preset (incl. previously hidden noisy_scan) to the parameter panel."""
        from ..core.presets import apply_preset_to_config

        apply_preset_to_config(self.session.cfg, preset_key)
        self._sync_param_panel()
        self.status_label.setText(f"已应用预设：{preset_key}")

    def _sync_param_panel(self) -> None:
        """Push current session.cfg values back into the parameter spin boxes."""
        self.spin_sharp.setValue(self.session.cfg.sharp_angle_deg)
        self.spin_rms.setValue(self.session.cfg.rms_threshold_mm)
        self.spin_sew.setValue(self.session.cfg.sewing_tolerance_mm)

    def _save_user_preset(self) -> None:
        """Save current parameter-panel settings as a named user preset JSON."""
        from ..core.presets import export_config_json, get_user_presets_dir

        name, ok = QtWidgets.QInputDialog.getText(self, "保存预设", "预设名称：")
        if not ok or not name.strip():
            return
        name = name.strip()
        cfg = self._collect_cfg()
        target = get_user_presets_dir() / f"{name}.json"
        export_config_json(cfg, target)
        QtWidgets.QMessageBox.information(self, "预设已保存", f"已保存到：{target}")

    def _import_user_preset(self) -> None:
        """Import a preset JSON file and apply it to the parameter panel."""
        from ..core.presets import import_config_json

        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "导入预设 JSON", "", "Pipeline Config (*.json);;All Files (*)"
        )
        if not path:
            return
        try:
            import_config_json(path, base=self.session.cfg, strict=True)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "导入失败", str(exc))
            return
        self._sync_param_panel()
        self.status_label.setText(f"已导入预设：{path}")


    def _build_step_compare_group(self) -> QtWidgets.QGroupBox:
        """Compact STEP-vs-Mesh visual comparison controls (mode + opacity + clear)."""
        grp = QtWidgets.QGroupBox("STEP 对比视图")
        grid = QtWidgets.QGridLayout(grp)
        grid.setContentsMargins(8, 8, 8, 8)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)

        self.cmb_cmp_mode = QtWidgets.QComboBox(grp)
        self.cmb_cmp_mode.addItem("透明叠加 (网格 + STEP)", "overlay")
        self.cmb_cmp_mode.addItem("偏差热力图 (Mesh → STEP)", "heatmap")
        self.cmb_cmp_mode.addItem("仅显示 STEP", "step_only")
        self.cmb_cmp_mode.addItem("仅显示原始网格", "mesh_only")
        auto_fit_combo(self.cmb_cmp_mode, expand=True)
        self.cmb_cmp_mode.currentIndexChanged.connect(self._on_step_compare_mode_changed)

        self.sld_cmp_opacity = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal, grp)
        self.sld_cmp_opacity.setRange(10, 100)
        self.sld_cmp_opacity.setValue(50)
        self.sld_cmp_opacity.valueChanged.connect(self._on_step_opacity_changed)
        self.lbl_cmp_opacity = QtWidgets.QLabel("50%", grp)
        self.lbl_cmp_opacity.setMinimumWidth(34)

        op_row = QtWidgets.QHBoxLayout()
        op_row.setContentsMargins(0, 0, 0, 0)
        op_row.setSpacing(6)
        op_row.addWidget(self.sld_cmp_opacity, 1)
        op_row.addWidget(self.lbl_cmp_opacity, 0)

        self.chk_cmp_free_edges = QtWidgets.QCheckBox("高亮未闭壳自由边（红线）", grp)
        self.chk_cmp_free_edges.setChecked(False)
        self.chk_cmp_free_edges.toggled.connect(self._on_toggle_free_edges)

        cmp_btn_row = QtWidgets.QHBoxLayout()
        cmp_btn_row.setContentsMargins(0, 0, 0, 0)
        cmp_btn_row.setSpacing(6)
        self.btn_cmp_report = QtWidgets.QPushButton("导出对比报告", grp)
        self.btn_cmp_report.setToolTip("导出自包含 HTML 偏差质检报告")
        self.btn_cmp_report.clicked.connect(self._on_export_compare_html)
        self.btn_cmp_clear = QtWidgets.QPushButton("关闭对比", grp)
        self.btn_cmp_clear.clicked.connect(self._on_clear_step_compare)
        cmp_btn_row.addWidget(self.btn_cmp_report, 1)
        cmp_btn_row.addWidget(self.btn_cmp_clear, 1)

        grid.addWidget(field_label("对比模式", 64), 0, 0)
        grid.addWidget(self.cmb_cmp_mode, 0, 1)
        grid.addWidget(field_label("STEP 透明", 64), 1, 0)
        grid.addLayout(op_row, 1, 1)
        grid.addWidget(self.chk_cmp_free_edges, 2, 0, 1, 2)
        grid.addLayout(cmp_btn_row, 3, 0, 1, 2)
        grid.setColumnStretch(1, 1)
        return grp

    def _on_open_step_compare_dialog(self) -> None:
        start_dir = self._get_last_dir("paths/last_export_dir")
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "选择 STEP 文件与原始网格对比", start_dir, "STEP 模型 (*.stp *.step);;所有文件 (*)"
        )
        if path:
            self._save_last_dir(path, "paths/last_export_dir")
            self.load_step_comparison_file(path)

    def load_step_comparison_file(self, path: str | Path) -> None:
        from ..io.step_loader import load_step_for_comparison

        stp_path = Path(path)

        def _work():
            self._emit_prog(20, f"正在读取并离散化 STEP：{stp_path.name}...")
            res = load_step_for_comparison(stp_path, orig_mesh=self.session.mesh)
            self._emit_prog(95, "STEP 几何偏差计算完成")
            return res

        def _done(res) -> None:
            self._step_compare = res
            if res.mesh_vertex_errors_mm is not None:
                self.session.vertex_errors_mm = res.mesh_vertex_errors_mm
                if hasattr(self.viewport, "_vertex_errors"):
                    self.viewport._vertex_errors = res.mesh_vertex_errors_mm

            has_orig = self.session.mesh is not None
            default_mode = "overlay" if has_orig else "step_only"
            if hasattr(self.viewport, "set_step_comparison"):
                self.viewport.set_step_comparison(
                    res.vertices,
                    res.faces,
                    mode=default_mode,
                    opacity=self.sld_cmp_opacity.value() / 100.0,
                    reset_camera=not has_orig,
                )
            self._step_compare_group.setVisible(True)
            self.chk_cmp_free_edges.blockSignals(True)
            self.chk_cmp_free_edges.setChecked(False)
            self.chk_cmp_free_edges.blockSignals(False)
            idx = self.cmb_cmp_mode.findData(default_mode)
            if idx >= 0:
                self.cmb_cmp_mode.blockSignals(True)
                self.cmb_cmp_mode.setCurrentIndex(idx)
                self.cmb_cmp_mode.blockSignals(False)
            self._refresh_property_grid()

            if res.rms_mm is not None:
                vol_txt = f"，体积差 {res.volume_err_pct:.2f}%" if res.volume_err_pct is not None else ""
                self.log_console.log(
                    f"STEP 对比完成：{stp_path.name}（{res.num_faces} 面 / {res.num_solids} 实体）| "
                    f"RMS={res.rms_mm:.4f} mm，P95={res.p95_mm:.4f} mm，Max={res.max_mm:.4f} mm{vol_txt}。",
                    "OK",
                )
            else:
                self.log_console.log(
                    f"已打开 STEP 预览：{stp_path.name}（{res.num_faces} 面 / {res.num_solids} 实体），"
                    "可再点击“打开”加载原始网格进行叠加与偏差对比。",
                    "INFO",
                )

        self._run_async(f"正在加载 STEP 对比 {stp_path.name}...", _work, _done)

    def _on_step_compare_mode_changed(self, _idx: int) -> None:
        mode = str(self.cmb_cmp_mode.currentData() or "overlay")
        if mode == "heatmap" and self._step_compare is not None and self._step_compare.mesh_vertex_errors_mm is not None:
            self.session.vertex_errors_mm = self._step_compare.mesh_vertex_errors_mm
            self._set_view_mode(MeshViewport3D.MODE_HEATMAP)
        if hasattr(self.viewport, "set_step_compare_mode"):
            self.viewport.set_step_compare_mode(mode)

    def _on_step_opacity_changed(self, val: int) -> None:
        self.lbl_cmp_opacity.setText(f"{val}%")
        if hasattr(self.viewport, "set_step_overlay_opacity"):
            self.viewport.set_step_overlay_opacity(val / 100.0)

    def _on_toggle_free_edges(self, checked: bool) -> None:
        if not hasattr(self.viewport, "set_free_edges"):
            return
        if not checked:
            self.viewport.clear_free_edges()
            return
        if self._step_compare is None:
            return
        from ..io.free_edges import extract_free_edge_segments
        from ..io.step_loader import _read_step_shape

        try:
            shape = _read_step_shape(Path(self._step_compare.step_path))
            segs, n_open, n_closed = extract_free_edge_segments(shape)
            self.viewport.set_free_edges(segs)
            self.log_console.log(f"自由边检测完成：开放边 {n_open} 条，未缝合闭合环边 {n_closed} 条。", "INFO")
        except Exception as exc:
            self.log_console.log(f"自由边提取失败：{exc}", "WARN")

    def _on_export_compare_html(self) -> None:
        if self._step_compare is None:
            self.log_console.log("当前未加载 STEP 对比结果。", "WARN")
            return
        stem = f"{Path(self._step_compare.step_path).stem}_对比质检报告.html"
        base_dir = self._get_last_dir("paths/last_export_dir")
        default_path = str(Path(base_dir) / stem) if base_dir else stem
        out_path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "导出 STEP 对比质检报告", default_path, "HTML 报告 (*.html)"
        )
        if not out_path:
            return
        self._save_last_dir(out_path, "paths/last_export_dir")
        from ..export.compare_report import export_step_compare_html

        try:
            saved = export_step_compare_html(self._step_compare, self.session.mesh, out_path)
            self.log_console.log(f"已导出对比质检报告：{saved}", "OK")
        except Exception as exc:
            self.log_console.log(f"导出对比报告失败：{exc}", "ERR")

    def _on_clear_step_compare(self) -> None:
        self._step_compare = None
        self.chk_cmp_free_edges.blockSignals(True)
        self.chk_cmp_free_edges.setChecked(False)
        self.chk_cmp_free_edges.blockSignals(False)
        self._step_compare_group.setVisible(False)
        if hasattr(self.viewport, "clear_step_comparison"):
            self.viewport.clear_step_comparison()
        self._refresh_property_grid()
        self.log_console.log("已关闭 STEP 对比叠加视图。", "INFO")

    def _build_section_group(self) -> QtWidgets.QGroupBox:
        """Native Fusion checkable QGroupBox for real-time 3D section plane controls."""
        grp = QtWidgets.QGroupBox("实时剖切面")
        grp.setCheckable(True)
        grp.setChecked(False)
        grp.toggled.connect(self._on_section_checkbox_toggled)

        grid = QtWidgets.QGridLayout(grp)
        grid.setContentsMargins(8, 8, 8, 8)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)

        axis_row = QtWidgets.QHBoxLayout()
        axis_row.setContentsMargins(0, 0, 0, 0)
        axis_row.setSpacing(4)
        self._sec_axis_group = QtWidgets.QButtonGroup(grp)
        self._sec_axis_group.setExclusive(True)
        self._sec_axis_btns: dict[int, QtWidgets.QToolButton] = {}
        for ax_idx, ax_lbl in ((0, "X"), (1, "Y"), (2, "Z")):
            btn = QtWidgets.QToolButton(grp)
            btn.setText(ax_lbl)
            btn.setCheckable(True)
            btn.setChecked(ax_idx == self._section_axis)
            btn.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
            btn.clicked.connect(lambda _c=False, a=ax_idx: self._on_section_axis_clicked(a))
            self._sec_axis_group.addButton(btn, ax_idx)
            self._sec_axis_btns[ax_idx] = btn
            axis_row.addWidget(btn)
        self._btn_section_flip = QtWidgets.QToolButton(grp)
        self._btn_section_flip.setText("翻转")
        self._btn_section_flip.setCheckable(True)
        self._btn_section_flip.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
        self._btn_section_flip.toggled.connect(lambda _c: self._apply_section_plane())
        axis_row.addWidget(self._btn_section_flip)

        grid.addWidget(field_label("剖切轴向", 64), 0, 0)
        grid.addLayout(axis_row, 0, 1)

        pos_row = QtWidgets.QHBoxLayout()
        pos_row.setContentsMargins(0, 0, 0, 0)
        pos_row.setSpacing(6)
        self._slider_section = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal, grp)
        self._slider_section.setRange(0, 100)
        self._slider_section.setValue(50)
        self._slider_section.valueChanged.connect(self._on_section_slider_changed)
        self._lbl_section_pct = QtWidgets.QLabel("50%", grp)
        self._lbl_section_pct.setMinimumWidth(38)
        self._lbl_section_pct.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
        pos_row.addWidget(self._slider_section, 1)
        pos_row.addWidget(self._lbl_section_pct, 0)

        grid.addWidget(field_label("剖切位置", 64), 1, 0)
        grid.addLayout(pos_row, 1, 1)
        grid.setColumnStretch(1, 1)
        return grp

    def _on_toggle_section_panel(self, checked: bool) -> None:
        self._section_enabled = bool(checked)
        if hasattr(self, "_section_group"):
            self._section_group.setVisible(bool(checked))
            self._section_group.blockSignals(True)
            self._section_group.setChecked(bool(checked))
            self._section_group.blockSignals(False)
        if checked and hasattr(self, "dock_inspector"):
            self.dock_inspector.show()
        self._apply_section_plane()

    def _on_section_checkbox_toggled(self, checked: bool) -> None:
        self._section_enabled = bool(checked)
        if hasattr(self, "btn_section"):
            self.btn_section.blockSignals(True)
            self.btn_section.setChecked(bool(checked))
            self.btn_section.blockSignals(False)
        self._apply_section_plane()

    def _on_section_axis_clicked(self, axis: int) -> None:
        self._section_axis = int(axis)
        self._apply_section_plane()

    def _on_section_slider_changed(self, val: int) -> None:
        self._lbl_section_pct.setText(f"{int(val)}%")
        self._apply_section_plane()

    def _apply_section_plane(self) -> None:
        if hasattr(self.viewport, "set_section_plane"):
            self.viewport.set_section_plane(
                self._section_enabled,
                self._section_axis,
                self._slider_section.value() / 100.0,
                self._btn_section_flip.isChecked(),
            )

    def _on_hover_deviation(self, msg: str) -> None:
        if not self._busy and hasattr(self, "hover_label"):
            self.hover_label.setText(msg)

    def _set_standard_view(self, view_key: str) -> None:
        if hasattr(self.viewport, "set_standard_view"):
            self.viewport.set_standard_view(view_key)
        else:
            self.viewport.reset_view()

    def _on_reset_dock_layout(self) -> None:
        if self._default_state is not None:
            self.restoreState(self._default_state)
        self.dock_tree.show()
        self.dock_inspector.show()
        self.dock_log.show()

    def _build_left_tree_panel(self) -> QtWidgets.QWidget:
        panel = QtWidgets.QFrame()
        panel.setObjectName("dockBody")
        panel.setMinimumWidth(220)
        lay = QtWidgets.QVBoxLayout(panel)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        search_wrap = QtWidgets.QWidget(panel)
        sw_lay = QtWidgets.QHBoxLayout(search_wrap)
        sw_lay.setContentsMargins(6, 6, 6, 6)
        sw_lay.setSpacing(0)
        self.search_region = QtWidgets.QLineEdit()
        self.search_region.setPlaceholderText("筛选区域或基元...")
        self.search_region.setClearButtonEnabled(True)
        self.search_region.textChanged.connect(self._filter_region_tree)
        sw_lay.addWidget(self.search_region)
        lay.addWidget(search_wrap)

        self.region_tree = FluentTreeWidget()
        self.region_tree.setColumnCount(2)
        self.region_tree.setHeaderLabels(["特征区域", "RMS(mm)"])
        self.region_tree.setRootIsDecorated(True)
        self.region_tree.setIndentation(18)
        self.region_tree.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
        self.region_tree.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
        hdr = self.region_tree.header()
        hdr.setStretchLastSection(False)
        hdr.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.region_tree.itemSelectionChanged.connect(self._on_tree_selection_changed)
        self.region_tree.customContextMenuRequested.connect(self._show_region_context_menu)
        lay.addWidget(self.region_tree, 1)
        return panel

    def _build_right_inspector_panel(self) -> QtWidgets.QWidget:
        panel = QtWidgets.QWidget()
        panel.setMinimumWidth(280)
        lay = QtWidgets.QVBoxLayout(panel)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(6)

        # Compact native parameter group (replaces redundant single-tab QTabWidget)
        param_grp = QtWidgets.QGroupBox("逆向参数")
        form = QtWidgets.QFormLayout(param_grp)
        form.setContentsMargins(8, 8, 8, 8)
        form.setHorizontalSpacing(8)
        form.setVerticalSpacing(6)

        self.spin_sharp = QtWidgets.QDoubleSpinBox()
        self.spin_sharp.setRange(5.0, 80.0)
        self.spin_sharp.setDecimals(1)
        self.spin_sharp.setSingleStep(1.0)
        self.spin_sharp.setValue(self.session.cfg.sharp_angle_deg)
        self.spin_sharp.setSuffix(" °")

        self.spin_rms = QtWidgets.QDoubleSpinBox()
        self.spin_rms.setRange(0.005, 1.0)
        self.spin_rms.setDecimals(3)
        self.spin_rms.setSingleStep(0.01)
        self.spin_rms.setValue(self.session.cfg.rms_threshold_mm)
        self.spin_rms.setSuffix(" mm")

        self.spin_sew = QtWidgets.QDoubleSpinBox()
        self.spin_sew.setRange(0.005, 1.0)
        self.spin_sew.setDecimals(3)
        self.spin_sew.setSingleStep(0.01)
        self.spin_sew.setValue(self.session.cfg.sewing_tolerance_mm)
        self.spin_sew.setSuffix(" mm")
        auto_fit_spinbox(self.spin_sharp)
        auto_fit_spinbox(self.spin_rms)
        auto_fit_spinbox(self.spin_sew)

        form.addRow("尖锐角", self.spin_sharp)
        form.addRow("拟合阈值", self.spin_rms)
        form.addRow("缝合容差", self.spin_sew)

        self.cmb_unit = QtWidgets.QComboBox(param_grp)
        self.cmb_unit.addItem("自动（FBX 标注）", "auto")
        self.cmb_unit.addItem("毫米", "mm")
        self.cmb_unit.addItem("厘米", "cm")
        self.cmb_unit.addItem("米", "m")
        saved_unit = str(self._settings.value("ui/input_unit", "auto") or "auto")
        unit_idx = self.cmb_unit.findData(saved_unit)
        self.cmb_unit.setCurrentIndex(unit_idx if unit_idx >= 0 else 0)
        self.cmb_unit.setToolTip("打开和重建时把模型坐标换成毫米。自动只信任 FBX 文件头，其它格式按毫米。")
        auto_fit_combo(self.cmb_unit)
        self.cmb_unit.currentIndexChanged.connect(self._on_input_unit_changed)
        form.addRow("模型单位", self.cmb_unit)

        stp_btn_row = QtWidgets.QHBoxLayout()
        stp_btn_row.setContentsMargins(0, 2, 0, 0)
        stp_btn_row.setSpacing(6)
        self.btn_panel_rebuild = QtWidgets.QPushButton("一键重建 STP", param_grp)
        self.btn_panel_rebuild.clicked.connect(self._on_one_click_convert)
        self.btn_panel_export = QtWidgets.QPushButton("导出 STP", param_grp)
        self.btn_panel_export.clicked.connect(self._on_export_step_dialog)
        self.btn_panel_rebuild.setEnabled(False)
        self.btn_panel_export.setEnabled(False)
        stp_btn_row.addWidget(self.btn_panel_rebuild, 1)
        stp_btn_row.addWidget(self.btn_panel_export, 1)
        form.addRow(stp_btn_row)
        lay.addWidget(param_grp)

        # Optional contextual panels (hidden by default to keep right panel clean)
        self._section_group = self._build_section_group()
        self._section_group.setVisible(False)
        lay.addWidget(self._section_group)

        self._step_compare_group = self._build_step_compare_group()
        self._step_compare_group.setVisible(False)
        lay.addWidget(self._step_compare_group)

        prop_grp = QtWidgets.QGroupBox("属性与验收")
        prop_lay = QtWidgets.QVBoxLayout(prop_grp)
        prop_lay.setContentsMargins(6, 6, 6, 6)
        prop_lay.setSpacing(0)
        self.prop_tree = PropertyGridWidget()
        self.prop_tree.float_edited.connect(self._on_inline_property_edited)
        prop_lay.addWidget(self.prop_tree, 1)
        lay.addWidget(prop_grp, 1)
        return panel


    def _init_status_bar(self) -> None:
        """Minimal native QStatusBar: bottom-left progress bar + cancel + status; right hover/engine text."""
        sb = self.statusBar()
        self.status_spinner = None

        # Bottom-left native progress bar
        self.progress_bar = QtWidgets.QProgressBar()
        self.progress_bar.setFixedSize(140, 14)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(0)
        self.progress_bar.setVisible(False)
        sb.addWidget(self.progress_bar)

        self.status_pct = QtWidgets.QLabel("")
        self.status_pct.setVisible(False)
        sb.addWidget(self.status_pct)

        self.status_time = QtWidgets.QLabel("")
        self.status_time.setVisible(False)
        sb.addWidget(self.status_time)

        self._task_clock = QtCore.QTimer(self)
        self._task_clock.setInterval(500)
        self._task_clock.timeout.connect(self._refresh_task_clock)

        self.btn_cancel_task = QtWidgets.QPushButton("取消")
        self.btn_cancel_task.setVisible(False)
        self.btn_cancel_task.clicked.connect(self._on_cancel_task)
        sb.addWidget(self.btn_cancel_task)

        self.status_label = QtWidgets.QLabel("就绪")
        sb.addWidget(self.status_label, 1)

        self.hover_label = QtWidgets.QLabel("")
        sb.addPermanentWidget(self.hover_label)
        self.engine_label = QtWidgets.QLabel(f"VTK · OCCT ({BACKEND})")
        sb.addPermanentWidget(self.engine_label)


    def _collect_cfg(self) -> PipelineConfig:
        cfg = PipelineConfig()
        cfg.sharp_angle_deg = float(self.spin_sharp.value())
        cfg.rms_threshold_mm = float(self.spin_rms.value())
        cfg.sewing_tolerance_mm = float(self.spin_sew.value())
        cfg.enable_regularization = True
        cfg.enable_freeform_fallback = True
        cfg.step_export_style = "single_solid"
        if hasattr(self, "cmb_unit"):
            cfg.input_unit = str(self.cmb_unit.currentData() or "auto")
        return cfg

    def _on_input_unit_changed(self, _index: int = 0) -> None:
        """Remember the length unit and reload the open file so the scale is not stale."""
        unit = str(self.cmb_unit.currentData() or "auto")
        self._settings.setValue("ui/input_unit", unit)
        self._settings.sync()
        if self._busy or not self.session.input_path:
            return
        self.log_console.log(f"模型单位已改为 {self.cmb_unit.currentText()}，正在按新单位重新打开。", "INFO")
        self.load_mesh_file(self.session.input_path)


    def _set_busy(self, busy: bool, status_text: str = "") -> None:
        self._busy = busy
        self._sync_workflow_buttons()
        if busy:
            self._task_t0 = time.perf_counter()
            self._task_pct = 0
            if self.status_spinner is not None:
                self.status_spinner.setVisible(True)
                self.status_spinner.start()
            self.status_pct.setVisible(True)
            self.status_time.setVisible(True)
            self.progress_bar.setVisible(True)
            self.progress_bar.setRange(0, 0)
            self.status_pct.setText("...")
            self._refresh_task_clock()
            self._task_clock.start()
            self.status_label.setText(status_text or "正在处理...")
            self.btn_cancel_task.setEnabled(True)
            self.btn_cancel_task.setVisible(True)
            if self.loading_overlay is not None:
                self.loading_overlay.show_loading(status_text or "正在处理...")
        else:
            if self.status_spinner is not None:
                self.status_spinner.stop()
                self.status_spinner.setVisible(False)
            self._task_clock.stop()
            self._task_t0 = None
            self._task_pct = 0
            self.status_pct.setVisible(False)
            self.status_time.setVisible(False)
            self.status_time.setText("")
            self.progress_bar.setRange(0, 1)
            self.progress_bar.setValue(0)
            self.progress_bar.setVisible(False)
            self.status_pct.setText("")
            self.status_label.setText(status_text or "就绪")
            self.btn_cancel_task.setVisible(False)
            if self.loading_overlay is not None:
                self.loading_overlay.hide_loading()

    def _run_async(self, status_text: str, fn: Callable[[], Any], on_done: Callable[[Any], None]) -> None:
        if self._busy:
            return
        self._cancel_event.clear()
        self._set_busy(True, status_text)
        self._pending_done_cb = on_done
        thread = QtCore.QThread(self)
        worker = _BackgroundWorker(fn)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress_changed.connect(self._on_worker_progress, QtCore.Qt.ConnectionType.QueuedConnection)
        worker.finished_ok.connect(self._on_worker_ok, QtCore.Qt.ConnectionType.QueuedConnection)
        worker.failed.connect(self._on_worker_err, QtCore.Qt.ConnectionType.QueuedConnection)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        self._active_thread = thread
        self._active_worker = worker
        thread.setStackSize(32 * 1024 * 1024)
        thread.start()

    def _on_cancel_task(self) -> None:
        self._cancel_event.set()
        self.btn_cancel_task.setEnabled(False)
        self.status_label.setText("正在取消...")

    @Slot(int, str)
    def _on_worker_progress(self, pct: int, msg: str) -> None:
        if self._closing:
            return
        self._task_pct = max(0, min(100, int(pct)))
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(self._task_pct)
        self.status_pct.setText(f"{self._task_pct}%")
        self._refresh_task_clock()
        self.status_label.setText(msg)

    def _refresh_task_clock(self) -> None:
        """Show elapsed time and a linear ETA next to the rebuild progress."""
        if self._task_t0 is None:
            return
        elapsed = max(0.0, time.perf_counter() - self._task_t0)
        pct = self._task_pct
        if pct >= 3:
            remain = elapsed * (100.0 - pct) / float(pct)
            eta = self._format_duration(remain)
        else:
            eta = "计算中"
        self.status_time.setText(f"已用 {self._format_duration(elapsed)} · 剩余 {eta}")

    @staticmethod
    def _format_duration(seconds: float) -> str:
        total = max(0, int(round(seconds)))
        minutes, secs = divmod(total, 60)
        if minutes >= 60:
            hours, minutes = divmod(minutes, 60)
            return f"{hours}:{minutes:02d}:{secs:02d}"
        if minutes:
            return f"{minutes}:{secs:02d}"
        return f"{secs}s"

    @Slot(object)
    def _on_worker_ok(self, res: Any) -> None:
        if self._active_thread is not None:
            self._active_thread.quit()
            self._active_thread.wait(2000)
            self._active_thread = None
        self._active_worker = None
        cb = self._pending_done_cb
        self._pending_done_cb = None
        if self._closing:
            return
        self._set_busy(False, "就绪")
        if cb is not None:
            try:
                cb(res)
            except Exception as exc:
                self.log_console.log(f"界面更新异常：{type(exc).__name__}: {exc}", "ERR")

    @Slot(str)
    def _on_worker_err(self, err: str) -> None:
        if self._active_thread is not None:
            self._active_thread.quit()
            self._active_thread.wait(2000)
            self._active_thread = None
        self._active_worker = None
        self._pending_done_cb = None
        if self._closing:
            return
        self._set_busy(False, "执行失败")
        self.log_console.log(err, "ERR")

    def _emit_prog(self, pct: int, msg: str) -> None:
        if self._active_worker is not None:
            self._active_worker.progress_changed.emit(pct, msg)

    def _get_existing_recent_files(self) -> list[str]:
        """Return only real existing files from QSettings and automatically prune stale entries."""
        raw = [str(x) for x in (self._settings.value("paths/recent_files", [], type=list) or []) if str(x)]
        valid: list[str] = []
        seen: set[str] = set()
        for fp in raw:
            try:
                p = Path(fp)
                if p.is_file():
                    norm = str(p.resolve())
                    if norm not in seen:
                        seen.add(norm)
                        valid.append(norm)
            except OSError:
                continue
        if valid != raw:
            self._settings.setValue("paths/recent_files", valid[:10])
            self._settings.sync()
        return valid[:10]

    def _record_recent_file(self, path: str | Path) -> None:
        p = Path(path)
        if not p.is_file():
            return
        p_str = str(p.resolve())
        items = [x for x in self._get_existing_recent_files() if x != p_str]
        items.insert(0, p_str)
        items = items[:10]
        self._settings.setValue("paths/recent_files", items)
        self._settings.sync()
        if hasattr(self, "_menu_recent"):
            self._rebuild_recent_menu()

    def _rebuild_recent_menu(self) -> None:
        self._menu_recent.clear()
        items = self._get_existing_recent_files()
        if not items:
            act_empty = self._menu_recent.addAction("（暂无记录）")
            act_empty.setEnabled(False)
            return
        for fp in items:
            p = Path(fp)
            act = self._menu_recent.addAction(f"{p.name}   [{p.parent}]", lambda _c=False, f=fp: self._open_recent_file(f))
            act.setToolTip(fp)
        self._menu_recent.addSeparator()
        self._menu_recent.addAction("清空记录", self._clear_recent_files)

    def _open_recent_file(self, fp: str) -> None:
        if not Path(fp).is_file():
            self._rebuild_recent_menu()
            self.log_console.log(f"文件不存在，已从最近记录移除：{Path(fp).name}", "WARN")
            return
        self._save_last_dir(fp, "paths/last_open_dir")
        self.load_mesh_file(fp)

    def _clear_recent_files(self) -> None:
        self._settings.setValue("paths/recent_files", [])
        self._settings.sync()
        self._rebuild_recent_menu()

    def load_mesh_file(self, path: str | Path, synchronous: bool = False, preview_only: bool = True) -> None:
        self._save_last_dir(str(path), "paths/last_open_dir")
        self._record_recent_file(path)
        self._hidden_regions.clear()
        if self._step_compare is not None:
            self._on_clear_step_compare()
        self._last_seg_sig = None

        cfg = self._collect_cfg()

        if synchronous or not preview_only:
            def _work_full():
                self.session.load_mesh(
                    path, cfg,
                    progress_cb=None if synchronous else self._emit_prog,
                    cancel_event=None if synchronous else self._cancel_event,
                )
                self.session.compute_error_heatmap()
                return len(self.session.regions)

            def _done_full(n_reg: int) -> None:
                self._refresh_region_tree()
                self.viewport.set_scene(
                    self.session.mesh, self.session.face_labels, self.session.fits, self.session.vertex_errors_mm, reset_camera=True
                )
                self._refresh_property_grid()
                self._sync_workflow_buttons()
                self.log_console.log(f"分割拟合完成：{Path(path).name}（{n_reg} 个区域）。", "OK")

            if synchronous:
                _done_full(_work_full())
            else:
                self._run_async(f"正在分割与拟合 {Path(path).name}...", _work_full, _done_full)
            return

        def _work_preview():
            md = self.session.load_mesh_preview(path, cfg)
            return len(md.vertices), len(md.faces)

        def _done_preview(counts: tuple[int, int]) -> None:
            nv, nf = counts
            self._refresh_region_tree()
            self.viewport.set_scene(self.session.mesh, None, {}, None, reset_camera=True)
            self._refresh_property_grid()
            self._sync_workflow_buttons()
            self.log_console.log(f"已秒开预览 {Path(path).name}（{nv} 顶点 / {nf} 面），点击“一键重建”继续。", "OK")

        self._run_async(f"正在读取 {Path(path).name}...", _work_preview, _done_preview)



    def _get_last_dir(self, key: str = "paths/last_open_dir") -> str:
        d = str(self._settings.value(key, "", type=str) or "").strip()
        if d and Path(d).is_dir():
            return d
        # Fallback to last_open_dir if export dir not yet set
        if key != "paths/last_open_dir":
            d2 = str(self._settings.value("paths/last_open_dir", "", type=str) or "").strip()
            if d2 and Path(d2).is_dir():
                return d2
        return ""

    def _save_last_dir(self, file_path: str, key: str = "paths/last_open_dir") -> None:
        try:
            p = Path(file_path)
            folder = str(p if p.is_dir() else p.parent)
            if folder and Path(folder).is_dir():
                self._settings.setValue(key, folder)
                self._settings.sync()
        except Exception:
            pass

    def _on_open_mesh_dialog(self) -> None:
        start_dir = self._get_last_dir("paths/last_open_dir")
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "打开三维网格文件", start_dir, "三维网格与 STEP 文件 (*.stl *.obj *.ply *.off *.glb *.gltf *.3mf *.fbx *.stp *.step);;三维网格 (*.stl *.obj *.ply *.off *.glb *.gltf *.3mf *.fbx);;STEP 模型 (*.stp *.step);;所有文件 (*)"
        )
        if path:
            self._save_last_dir(path, "paths/last_open_dir")
            if Path(path).suffix.lower() in (".stp", ".step"):
                self.load_step_comparison_file(path)
            else:
                self.load_mesh_file(path)

    def _sync_workflow_buttons(self) -> None:
        idle = not self._busy
        has_mesh = self.session.mesh is not None
        has_input = bool(self.session.input_path)
        has_shape = self.session.has_rebuilt_result()
        for attr, state in (
            ("btn_open", idle),
            ("btn_rebuild", has_mesh and idle),
            ("btn_export", has_shape and idle),
            ("btn_batch", idle),
            ("btn_compare_stp", idle),
            ("btn_panel_rebuild", has_mesh and idle),
            ("btn_panel_export", has_shape and idle),
            ("_act_open", idle),
            ("_act_export", has_shape and idle),
            ("_act_export_assembly", has_input and idle),
            ("_act_export_mesh", has_mesh and idle),
            ("_act_batch", idle),
            ("_act_compare", idle),
            ("_act_one_click", has_mesh and idle),
        ):
            w = getattr(self, attr, None)
            if w is not None:
                w.setEnabled(state)

    def _on_one_click_convert(self) -> None:
        """One-click workflow: run segmentation + primitive fitting + OCCT B-Rep rebuild in one pass."""
        if self.session.mesh is None:
            self.log_console.log("请先点击“打开”加载三维网格文件。", "WARN")
            return
        cfg = self._collect_cfg()
        self.session.cfg = cfg

        seg_sig = (round(float(cfg.sharp_angle_deg), 4), round(float(cfg.rms_threshold_mm), 4))

        def _work() -> dict[str, Any]:
            need_seg = (
                not self.session.regions
                or not self.session.fits
                or (not self.session.has_manual_edits() and self._last_seg_sig is not None and self._last_seg_sig != seg_sig)
            )
            if need_seg:
                self._emit_prog(8, "步骤 1/2：分割特征区域与拟合解析面...")
                self.session.run_segment_and_fit(
                    progress_cb=lambda p, msg: self._emit_prog(int(8 + p * 0.42), f"步骤 1/2：{msg}"),
                    cancel_event=self._cancel_event,
                )
                self._last_seg_sig = seg_sig
            self._emit_prog(52, "步骤 2/2：在独立沙箱进程中构建 OCCT B-Rep 实体...")
            return self.session.rebuild_brep_isolated(
                progress_cb=lambda p, msg: self._emit_prog(int(50 + p * 0.48), f"步骤 2/2：{msg}"),
                cancel_event=self._cancel_event,
            )

        def _done(info: dict[str, Any]) -> None:
            if self.session.face_labels is not None:
                self.session.compute_error_heatmap()
            self.viewport.set_scene(
                self.session.mesh,
                self.session.face_labels,
                self.session.fits,
                self.session.vertex_errors_mm,
                reset_camera=False,
            )
            self._refresh_region_tree()
            self._refresh_property_grid()
            self._sync_workflow_buttons()
            rms = info.get("brep_rms_mm", float("nan"))
            n_reg = len(self.session.regions)
            fb_note = "（已自动启用安全兜底模式）" if info.get("safe_fallback_used") else ""
            for w_msg in (info.get("warnings") or [])[:3]:
                self.log_console.log(w_msg, "WARN")
            self.log_console.log(
                f"一键重建完成{fb_note}：共 {n_reg} 个区域，合法={info.get('brep_valid')}，RMS={rms:.3f} mm，现可点击“导出 STP”。",
                "OK",
            )
            self._show_message_box(f"重建完成{fb_note}，可点击“导出 STP”", "success")

        self._run_async("正在执行一键重建...", _work, _done)

    def _on_resegment(self) -> None:
        if self.session.input_path:
            self.load_mesh_file(self.session.input_path, preview_only=False)

    def _on_rebuild_brep(self) -> None:
        if self.session.mesh is None:
            return
        self.session.cfg = self._collect_cfg()

        def _work():
            if self.session.face_labels is None:
                self.session.run_segment_and_fit(
                    self.session.cfg, progress_cb=self._emit_prog, cancel_event=self._cancel_event
                )
            info = self.session.rebuild_brep_isolated(progress_cb=self._emit_prog, cancel_event=self._cancel_event)
            self._emit_prog(98, "正在计算误差色谱...")
            self.session.compute_error_heatmap()
            return info

        def _done(info: dict[str, Any]) -> None:
            self.viewport.set_scene(
                self.session.mesh, self.session.face_labels, self.session.fits, self.session.vertex_errors_mm, reset_camera=False
            )
            self._refresh_region_tree()
            self._refresh_property_grid()
            ok = info.get("brep_valid") and info.get("is_solid")
            self.log_console.log(
                f"重建完成：合法={info['brep_valid']}，实体={info['is_solid']}，体积={info['volume_mm3']:.2f} mm³，RMS={info['brep_rms_mm']:.4f} mm",
                "OK" if ok else "WARN",
            )
            self._show_message_box("B-Rep 实体重建完成" if ok else "多曲面 Compound 已重建", "success" if ok else "info")

        self._run_async("正在重建解析实体...", _work, _done)

    def _on_export_step_dialog(self) -> None:
        if not self.session.has_rebuilt_result():
            self.log_console.log("请先执行“一键重建”后再导出 STEP。", "WARN")
            return
        stem = f"{Path(self.session.input_path).stem}.stp" if self.session.input_path else "reconstructed.stp"
        base_dir = self._get_last_dir("paths/last_export_dir")
        default_path = str(Path(base_dir) / stem) if base_dir else stem
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "导出 STEP AP214", default_path, "STEP 文件 (*.stp);;所有 STEP (*.stp *.step)"
        )
        if not path:
            return
        self._save_last_dir(path, "paths/last_export_dir")
        self._run_async(
            f"正在导出 {Path(path).name}...",
            lambda: self.session.export_current_step(path),
            lambda _info: (
                self.log_console.log(f"已导出 STEP：{path}", "OK"),
                self._show_message_box(f"已导出 {Path(path).name}", "success"),
            ),
        )

    def _on_export_assembly_dialog(self) -> None:
        if not self.session.input_path:
            return
        stem = f"{Path(self.session.input_path).stem}_assembly.stp"
        base_dir = self._get_last_dir("paths/last_export_dir")
        default_path = str(Path(base_dir) / stem) if base_dir else stem
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "导出多体装配 STEP", default_path, "STEP 文件 (*.stp);;所有 STEP (*.stp *.step)"
        )
        if not path:
            return
        self._save_last_dir(path, "paths/last_export_dir")
        cfg = self._collect_cfg()
        self._run_async(
            f"正在拆分多体装配并导出 {Path(path).name}...",
            lambda: safe_reconstruct_assembly_to_step(
                self.session.input_path, path, cfg, progress_cb=self._emit_prog, cancel_event=self._cancel_event
            ),
            lambda res: (
                self.log_console.log(f"多体装配 STEP 已导出：{path}（{res.get('num_solids', 0)} 个实体）", "OK"),
                self._show_message_box(f"已导出多体装配（{res.get('num_solids', 0)} 实体）", "success"),
            ),
        )



    def _on_export_intermediate_mesh_dialog(self) -> None:
        if self.session.mesh is None:
            self.log_console.log("请先打开三维网格文件。", "WARN")
            return
        stem = f"{Path(self.session.input_path).stem}_mesh.stl" if self.session.input_path else "reconstructed_mesh.stl"
        base_dir = self._get_last_dir("paths/last_export_dir")
        default_path = str(Path(base_dir) / stem) if base_dir else stem
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "导出中间网格", default_path, "STL 网格 (*.stl);;OBJ 网格 (*.obj)"
        )
        if not path:
            return
        self._save_last_dir(path, "paths/last_export_dir")
        try:
            import trimesh

            m = trimesh.Trimesh(vertices=self.session.mesh.vertices, faces=self.session.mesh.faces, process=False)
            m.export(path)
            self.log_console.log(f"已导出中间网格：{path}", "OK")
        except Exception as exc:
            self.log_console.log(f"导出中间网格失败：{exc}", "ERR")

    def _on_open_batch_dialog(self) -> None:
        BatchConvertDialog(self._collect_cfg(), self).exec()

    def _add_legend_chip(self, hex_color: str, label: str) -> None:
        wrap = QtWidgets.QWidget(self._legend_bar)
        h = QtWidgets.QHBoxLayout(wrap)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(4)
        swatch = ColorSwatch(hex_color, 10, wrap)
        txt = QtWidgets.QLabel(label, wrap)
        h.addWidget(swatch)
        h.addWidget(txt)
        self._legend_lay.addWidget(wrap)

    def _update_color_legend(self, mode: str) -> None:
        while self._legend_lay.count():
            item = self._legend_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        if mode == MeshViewport3D.MODE_PRIMITIVE:
            for pt in (
                PrimitiveType.PLANE,
                PrimitiveType.CYLINDER,
                PrimitiveType.CONE,
                PrimitiveType.SPHERE,
                PrimitiveType.TORUS,
                PrimitiveType.FILLET,
                PrimitiveType.FREEFORM,
            ):
                r, g, b = PRIMITIVE_COLORS.get(pt, (165, 178, 194))
                self._add_legend_chip(f"#{int(r):02x}{int(g):02x}{int(b):02x}", _PTYPE_LABELS.get(pt, pt.value))
            self._add_legend_chip("#F59E0B", "选中高亮")
        elif mode == MeshViewport3D.MODE_HEATMAP:
            self._add_legend_chip("#2563EB", "0.00 mm 精准")
            self._add_legend_chip("#22C55E", "低偏差")
            self._add_legend_chip("#EAB308", "中等偏差")
            self._add_legend_chip("#EF4444", "≥ 阈值失真")
            self._add_legend_chip("#F59E0B", "选中高亮")
        else:
            lbl = QtWidgets.QLabel("区域着色 · 点击左侧特征树或模型高亮定位")
            self._legend_lay.addWidget(lbl)
            self._add_legend_chip("#F59E0B", "选中高亮")

        self._legend_lay.addStretch(1)

    def _on_about_dialog(self) -> None:
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle("关于")
        dlg.setMinimumWidth(480)
        _logo_p = Path(__file__).resolve().parent / "logo.png"
        if _logo_p.is_file():
            dlg.setWindowIcon(QtGui.QIcon(str(_logo_p)))

        outer = QtWidgets.QVBoxLayout(dlg)
        outer.setContentsMargins(22, 20, 22, 14)
        outer.setSpacing(16)

        body_row = QtWidgets.QHBoxLayout()
        body_row.setSpacing(18)
        body_row.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop)

        if _logo_p.is_file():
            lbl_ico = QtWidgets.QLabel(dlg)
            dpr = max(1.0, float(dlg.devicePixelRatioF()))
            px = int(round(96 * dpr))
            pix = QtGui.QPixmap(str(_logo_p)).scaled(
                px,
                px,
                QtCore.Qt.AspectRatioMode.KeepAspectRatio,
                QtCore.Qt.TransformationMode.SmoothTransformation,
            )
            pix.setDevicePixelRatio(dpr)
            lbl_ico.setPixmap(pix)
            lbl_ico.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop | QtCore.Qt.AlignmentFlag.AlignHCenter)
            body_row.addWidget(lbl_ico, 0, QtCore.Qt.AlignmentFlag.AlignTop)

        text_col = QtWidgets.QVBoxLayout()
        text_col.setSpacing(10)
        text_col.setContentsMargins(0, 0, 0, 0)

        title = QtWidgets.QLabel(f"Mesh2STEP 离线三维网格逆向 STEP 工作台 v{MESH2STEP_VERSION}", dlg)
        title_font = title.font()
        title_font.setBold(True)
        title_font.setPointSizeF(title_font.pointSizeF() + 1.0)
        title.setFont(title_font)
        title.setWordWrap(True)
        text_col.addWidget(title)

        def _about_line(html: str) -> QtWidgets.QLabel:
            lab = QtWidgets.QLabel(html, dlg)
            lab.setTextFormat(QtCore.Qt.TextFormat.RichText)
            lab.setWordWrap(True)
            lab.setOpenExternalLinks(True)
            lab.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextBrowserInteraction)
            return lab

        for html in (
            f"• 核心引擎：OpenCASCADE ({BACKEND}) 精确解析 B-Rep + 多片双三次 NURBS 有机曲面兜底",
            "• 支持格式：STL / OBJ / PLY / OFF / FBX 离线三角网格一键逆向 STEP AP214 (.stp)",
            "• 核心能力：解析基元拟合、相交柱面与螺旋管扫掠、装配体实例去重、人物/动物等有机自由曲面拟合、STEP 偏差对比、文件夹并发批量转换。",
        ):
            text_col.addWidget(_about_line(html))

        section = QtWidgets.QLabel("项目与作者信息：", dlg)
        section_font = section.font()
        section_font.setBold(True)
        section.setFont(section_font)
        text_col.addSpacing(6)
        text_col.addWidget(section)
        for html in (
            "• 作者：zly258 (zhangly1403)",
            "• 开源仓库：<a href='https://github.com/zly258/mesh2step'>https://github.com/zly258/mesh2step</a>",
            "• 联系邮箱：<a href='mailto:zhangly1403@qq.com'>zhangly1403@qq.com</a>",
            "• 开源协议：GNU General Public License v3.0 (GPL-3.0)",
            "• 赞助支持：<a href='https://ifdian.net/a/zhangly1403'>爱发电主页</a>",
        ):
            text_col.addWidget(_about_line(html))
        text_col.addSpacing(4)
        text_col.addWidget(_about_line("Copyright (c) 2026 zhangly1403 · 欢迎试用与提交 Issue 反馈！"))

        body_row.addLayout(text_col, 1)
        outer.addLayout(body_row)

        btn_row = QtWidgets.QHBoxLayout()
        btn_row.addStretch(1)
        btn_ok = fixed_button("确定", 84)
        btn_ok.setDefault(True)
        btn_ok.clicked.connect(dlg.accept)
        btn_row.addWidget(btn_ok)
        outer.addLayout(btn_row)

        dlg.adjustSize()
        dlg.exec()

    def _set_view_mode(self, mode: str) -> None:
        if hasattr(self, "cmb_view_mode"):
            for i, (_, m) in enumerate(self._view_modes_order):
                if m == mode and self.cmb_view_mode.currentIndex() != i:
                    self.cmb_view_mode.blockSignals(True)
                    self.cmb_view_mode.setCurrentIndex(i)
                    self.cmb_view_mode.blockSignals(False)
                    break
        if mode == MeshViewport3D.MODE_HEATMAP and self.session.mesh is not None and self.session.vertex_errors_mm is None:
            self.session.compute_error_heatmap()
            self.viewport.set_vertex_errors(self.session.vertex_errors_mm, max(self.session.cfg.rms_threshold_mm, 0.05))
        self.viewport.set_display_mode(mode)
        self._update_color_legend(mode)

    def _refresh_region_tree(self) -> None:
        self.region_tree.blockSignals(True)
        self.region_tree.clear()
        self._region_item_map: dict[int, QtWidgets.QTreeWidgetItem] = {}

        # Group regions by primitive category in canonical engineering order
        cat_order = [
            PrimitiveType.PLANE,
            PrimitiveType.CYLINDER,
            PrimitiveType.CONE,
            PrimitiveType.SPHERE,
            PrimitiveType.TORUS,
            PrimitiveType.FILLET,
            PrimitiveType.FREEFORM,
            None,
        ]
        grouped: dict[PrimitiveType | None, list] = {k: [] for k in cat_order}
        for reg in self.session.regions:
            fit = self.session.fits.get(reg.region_id)
            key = fit.ptype if fit is not None else None
            grouped.setdefault(key, []).append(reg)

        bold_font = QtGui.QFont(self.region_tree.font())
        bold_font.setBold(True)
        muted_brush = self.region_tree.palette().brush(
            QtGui.QPalette.ColorGroup.Disabled, QtGui.QPalette.ColorRole.Text
        )
        auto_expand_all = len(self.session.regions) <= 45
        first_expanded = False

        for cat_key in cat_order:
            regs = grouped.get(cat_key, [])
            if not regs:
                continue
            cat_label = _PTYPE_LABELS.get(cat_key, "未拟合") if cat_key is not None else "未拟合"
            total_faces = sum(len(r.face_indices) for r in regs)
            parent = QtWidgets.QTreeWidgetItem([f"{cat_label} ({len(regs)})", f"{total_faces} 面"])
            parent.setFont(0, bold_font)
            parent.setForeground(1, muted_brush)
            parent.setData(0, QtCore.Qt.ItemDataRole.UserRole, None)
            parent.setData(0, QtCore.Qt.ItemDataRole.UserRole + 1, [r.region_id for r in regs])
            parent.setSizeHint(0, QtCore.QSize(0, max(24, self.region_tree.fontMetrics().height() + 8)))
            self.region_tree.addTopLevelItem(parent)

            for reg in regs:
                fit = self.session.fits.get(reg.region_id)
                tag = " [手动]" if reg.region_id in self.session.forced_types else ""
                hid_tag = " [已隐藏]" if reg.region_id in self._hidden_regions else ""
                rms_str = f"{fit.rms_error:.4f}" if fit else "-"
                child = QtWidgets.QTreeWidgetItem([f"R{reg.region_id} · {cat_label}{tag}{hid_tag}", rms_str])
                if hid_tag:
                    child.setForeground(0, muted_brush)
                child.setToolTip(0, f"区域 R{reg.region_id} | {cat_label} | {len(reg.face_indices)} 个三角面 | RMS={rms_str} mm")
                child.setData(0, QtCore.Qt.ItemDataRole.UserRole, reg.region_id)
                child.setSizeHint(0, QtCore.QSize(0, 24))
                parent.addChild(child)
                self._region_item_map[reg.region_id] = child

            if auto_expand_all or not first_expanded:
                parent.setExpanded(True)
                first_expanded = True

        self.region_tree.blockSignals(False)
        self._filter_region_tree(self.search_region.text())

    def _filter_region_tree(self, query: str) -> None:
        q = query.strip().lower()
        for i in range(self.region_tree.topLevelItemCount()):
            parent = self.region_tree.topLevelItem(i)
            parent_matches = bool(q) and q in parent.text(0).lower()
            visible_children = 0
            for j in range(parent.childCount()):
                child = parent.child(j)
                show_child = (not q) or parent_matches or (q in child.text(0).lower())
                child.setHidden(not show_child)
                if show_child:
                    visible_children += 1
            parent.setHidden(visible_children == 0)
            if q and visible_children > 0:
                parent.setExpanded(True)

    def _selected_region_ids(self) -> list[int]:
        seen: set[int] = set()
        result: list[int] = []
        for item in self.region_tree.selectedItems():
            rid = item.data(0, QtCore.Qt.ItemDataRole.UserRole)
            if rid is not None:
                irid = int(rid)
                if irid not in seen:
                    seen.add(irid)
                    result.append(irid)
            else:
                group_rids = item.data(0, QtCore.Qt.ItemDataRole.UserRole + 1)
                if isinstance(group_rids, list):
                    for g_rid in group_rids:
                        irid = int(g_rid)
                        if irid not in seen:
                            seen.add(irid)
                            result.append(irid)
        return result

    def _on_tree_selection_changed(self) -> None:
        sel = set(self._selected_region_ids())
        self.viewport.set_selected_regions(sel)
        if sel and not getattr(self, "_selecting_from_viewport", False):
            if hasattr(self.viewport, "focus_regions"):
                self.viewport.focus_regions(sel)
        self._refresh_property_grid()

    def _on_viewport_region_clicked(self, rid: int, ctrl_held: bool) -> None:
        if rid < 0:
            self.region_tree.clearSelection()
            return
        self._selecting_from_viewport = True
        self.region_tree.blockSignals(True)
        if not ctrl_held:
            self.region_tree.clearSelection()
        item = getattr(self, "_region_item_map", {}).get(rid)
        if item is not None:
            parent = item.parent()
            if parent is not None:
                parent.setExpanded(True)
            item.setSelected(not item.isSelected() if ctrl_held else True)
            self.region_tree.setCurrentItem(item)
            self.region_tree.scrollToItem(item)
        self.region_tree.blockSignals(False)
        self._on_tree_selection_changed()
        self._selecting_from_viewport = False

    def _show_region_context_menu(self, pos: QtCore.QPoint) -> None:
        sel = self._selected_region_ids()
        if not sel:
            return
        menu = QtWidgets.QMenu(self)
        if len(sel) >= 2:
            menu.addAction(f"合并选中的 {len(sel)} 个区域", self._on_merge_selected)
        if len(sel) == 1:
            rid = sel[0]
            menu.addAction(f"拆分区域 R{rid}", self._on_split_selected)
            menu.addSeparator()
            sub = menu.addMenu("强制指定基元")
            sub.addAction("恢复自动识别", lambda: self._force_region_type(rid, None))
            sub.addSeparator()
            for pt in (
                PrimitiveType.PLANE,
                PrimitiveType.CYLINDER,
                PrimitiveType.CONE,
                PrimitiveType.SPHERE,
                PrimitiveType.TORUS,
                PrimitiveType.FREEFORM,
            ):
                sub.addAction(_PTYPE_LABELS[pt], lambda _c=False, p=pt: self._force_region_type(rid, p))
        menu.addSeparator()
        menu.addAction("隐藏选中区域 (H)", self._on_hide_selected)
        menu.addAction("仅显示选中 / 孤立 (I)", self._on_isolate_selected)
        if self._hidden_regions:
            menu.addAction(f"显示全部区域 ({len(self._hidden_regions)} 个已隐藏)", self._on_show_all_regions)
        menu.exec(self.region_tree.viewport().mapToGlobal(pos))

    def _on_hide_selected(self) -> None:
        sel = self._selected_region_ids()
        if not sel:
            return
        self._hidden_regions.update(sel)
        if hasattr(self.viewport, "set_hidden_regions"):
            self.viewport.set_hidden_regions(self._hidden_regions)
        self.region_tree.clearSelection()
        self._refresh_region_tree()
        self.log_console.log(f"已隐藏 {len(sel)} 个区域（共隐藏 {len(self._hidden_regions)} 个，按 Shift+A 恢复全部显示）。", "INFO")

    def _on_isolate_selected(self) -> None:
        sel = set(self._selected_region_ids())
        if not sel or not self.session.regions:
            return
        all_ids = {r.region_id for r in self.session.regions}
        self._hidden_regions = all_ids - sel
        if hasattr(self.viewport, "set_hidden_regions"):
            self.viewport.set_hidden_regions(self._hidden_regions)
        self._refresh_region_tree()
        if hasattr(self.viewport, "focus_regions"):
            self.viewport.focus_regions(sel)
        self.log_console.log(f"已孤立显示 {len(sel)} 个区域（按 Shift+A 恢复全部显示）。", "INFO")

    def _on_show_all_regions(self) -> None:
        if not self._hidden_regions:
            return
        self._hidden_regions.clear()
        if hasattr(self.viewport, "set_hidden_regions"):
            self.viewport.set_hidden_regions(set())
        self._refresh_region_tree()
        self.log_console.log("已恢复显示全部特征区域。", "INFO")

    def _force_region_type(self, rid: int, ptype: PrimitiveType | None) -> None:
        fit = self.session.force_primitive_type(rid, ptype)
        self.session.compute_error_heatmap()
        self._refresh_region_tree()
        self.viewport.set_scene(self.session.mesh, self.session.face_labels, self.session.fits, self.session.vertex_errors_mm)
        self._refresh_property_grid()
        self._sync_workflow_buttons()
        self.log_console.log(f"区域 R{rid} 切换为 {_PTYPE_LABELS[fit.ptype]}（RMS={fit.rms_error:.5f} mm）。", "INFO")

    def _on_merge_selected(self) -> None:
        sel = self._selected_region_ids()
        if len(sel) < 2:
            self.log_console.log("按住 Ctrl 选中至少 2 个区域后合并。", "WARN")
            return
        target = self.session.merge_regions(sel)
        self.session.compute_error_heatmap()
        self._refresh_region_tree()
        self.viewport.set_scene(self.session.mesh, self.session.face_labels, self.session.fits, self.session.vertex_errors_mm)
        self._refresh_property_grid()
        self._sync_workflow_buttons()
        self.log_console.log(f"已合并区域 {sel} -> R{target}。", "OK")

    def _on_split_selected(self) -> None:
        sel = self._selected_region_ids()
        if len(sel) != 1:
            self.log_console.log("请选择单个区域后拆分。", "WARN")
            return
        r1, r2 = self.session.split_region(sel[0])
        self.session.compute_error_heatmap()
        self._refresh_region_tree()
        self.viewport.set_scene(self.session.mesh, self.session.face_labels, self.session.fits, self.session.vertex_errors_mm)
        self._refresh_property_grid()
        self._sync_workflow_buttons()
        self.log_console.log(f"已拆分区域 R{sel[0]} -> R{r1}, R{r2}。", "OK")



    def _on_inline_property_edited(self, key: str, value: float) -> None:
        if key.startswith("radius:"):
            rid = int(key.split(":")[1])
            self.session.update_region_radius(rid, value)
            self.log_console.log(f"区域 R{rid} 半径锁定为 {value:.4f} mm，点击“一键重建”生效。", "INFO")

    def _refresh_property_grid(self) -> None:
        self.prop_tree.clear()

        if self._step_compare is not None:
            cmp_r = self._step_compare
            g_cmp = self.prop_tree.add_category("STEP 对比结果")
            self.prop_tree.add_text_row(g_cmp, "STEP 文件", Path(cmp_r.step_path).name)
            self.prop_tree.add_text_row(g_cmp, "实体 / 曲面", f"{cmp_r.num_solids} 实体 / {cmp_r.num_faces} 面")
            self.prop_tree.add_pill_row(
                g_cmp, "拓扑校验", "合法 B-Rep" if cmp_r.is_valid else "存在告警",
                "success" if cmp_r.is_valid else "warning",
            )
            if cmp_r.rms_mm is not None:
                self.prop_tree.add_text_row(g_cmp, "RMS 偏差", f"{cmp_r.rms_mm:.4f} mm")
                self.prop_tree.add_text_row(g_cmp, "P95 / 最大", f"{cmp_r.p95_mm:.4f} / {cmp_r.max_mm:.4f} mm")
            if cmp_r.volume_err_pct is not None:
                self.prop_tree.add_text_row(g_cmp, "体积差", f"{cmp_r.volume_err_pct:.2f}%")

        if self.session.mesh is not None:
            g_mesh = self.prop_tree.add_category("网格概览")
            self.prop_tree.add_text_row(g_mesh, "顶点 / 面片", f"{len(self.session.mesh.vertices)} / {len(self.session.mesh.faces)}")
            self.prop_tree.add_text_row(g_mesh, "分割区域", str(len(self.session.regions)))
            self.prop_tree.add_pill_row(
                g_mesh, "流形状态", "封闭流形" if self.session.mesh.is_watertight else "开放/多体",
                "success" if self.session.mesh.is_watertight else "neutral",
            )

        sel = self._selected_region_ids()
        if len(sel) == 1 and sel[0] in self.session.fits:
            rid = sel[0]
            reg = next((r for r in self.session.regions if r.region_id == rid), None)
            if reg is not None:
                fit = self.session.fits[rid]
                g_reg = self.prop_tree.add_category(f"区域 R{rid} 参数")
                self.prop_tree.add_text_row(g_reg, "基元类型", _PTYPE_LABELS.get(fit.ptype, fit.ptype.value))
                self.prop_tree.add_text_row(g_reg, "面片 / 面积", f"{len(reg.face_indices)} / {reg.area:.2f} mm²")
                self.prop_tree.add_text_row(g_reg, "拟合 RMS", f"{fit.rms_error:.5f} mm")
                if "radius" in fit.params:
                    self.prop_tree.add_float_row(g_reg, f"radius:{rid}", "拟合半径", float(fit.params["radius"]))
                elif "minor_radius" in fit.params:
                    self.prop_tree.add_float_row(g_reg, f"radius:{rid}", "管径 r", float(fit.params["minor_radius"]))
                    self.prop_tree.add_text_row(g_reg, "主半径 R", f"{fit.params['major_radius']:.4f} mm")
                if "normal" in fit.params:
                    n = fit.params["normal"]
                    self.prop_tree.add_text_row(g_reg, "法向", f"({n[0]:.3f}, {n[1]:.3f}, {n[2]:.3f})")
                if "axis" in fit.params:
                    a = fit.params["axis"]
                    self.prop_tree.add_text_row(g_reg, "轴向", f"({a[0]:.3f}, {a[1]:.3f}, {a[2]:.3f})")

        if self.session.brep_info:
            bi = self.session.brep_info
            g_br = self.prop_tree.add_category("B-Rep 验收")
            ok = bool(bi.get("brep_valid") and bi.get("is_solid"))
            self.prop_tree.add_pill_row(g_br, "实体状态", "合法 Solid" if ok else "多曲面体", "success" if ok else "info")
            self.prop_tree.add_text_row(g_br, "实体体积", f"{bi.get('volume_mm3', 0.0):.2f} mm³")
            self.prop_tree.add_text_row(g_br, "实体 RMS", f"{bi.get('brep_rms_mm', 0.0):.5f} mm")
            if bi.get("fillets_rebuilt", 0):
                self.prop_tree.add_text_row(g_br, "倒角回填", str(bi["fillets_rebuilt"]))


def launch_desktop_app(initial_file: str | None = None) -> int:
    """Launch the Mesh2STEP Fluent PySide6/PyQt6 desktop application."""
    import faulthandler

    import tempfile

    log_path = Path.cwd() / "mesh2step_crash.log"
    _crash_fh = None
    for candidate in (log_path, Path(tempfile.gettempdir()) / "mesh2step_crash.log"):
        try:
            _crash_fh = open(candidate, "a", encoding="utf-8")
            log_path = candidate
            faulthandler.enable(file=_crash_fh, all_threads=True)
            break
        except OSError:
            _crash_fh = None

    def _excepthook(exc_type, exc_val, exc_tb):
        txt = "".join(traceback.format_exception(exc_type, exc_val, exc_tb))
        sys.stderr.write(txt)
        try:
            with open(log_path, "a", encoding="utf-8") as fh:
                fh.write(txt + "\n")
        except OSError:
            pass

    def _thread_excepthook(args):
        _excepthook(args.exc_type, args.exc_value, args.exc_traceback)

    sys.excepthook = _excepthook
    threading.excepthook = _thread_excepthook
    QtWidgets.QApplication.setHighDpiScaleFactorRoundingPolicy(
        QtCore.Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
    configure_fluent_app(app)
    win = MainWindow()
    win.show()
    if initial_file:
        win.load_mesh_file(initial_file)
    try:
        return int(app.exec())
    finally:
        if _crash_fh is not None:
            try:
                faulthandler.disable()
                _crash_fh.close()
            except Exception:
                pass
