"""Native Qt GUI batch auto-conversion dialog (input folder -> output folder, Mesh -> STEP AP214)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import copy
import json
import os
from pathlib import Path
import threading

from ..core.types import PipelineConfig
from .fluent_theme import fixed_button
from .fluent_widgets import field_label
from .qt_compat import QtCore, QtGui, QtWidgets, Signal, Slot

SUPPORTED_EXTS = {".stl", ".obj", ".ply", ".off", ".fbx"}


def _dedup_dst_paths(srcs: list[Path], out_root: Path, input_root: Path | None) -> list[tuple[Path, Path]]:
    """Map source meshes to unique output .stp paths without silent stem collisions."""
    items: list[tuple[Path, Path]] = []
    used: set[str] = set()
    for src in srcs:
        if input_root is not None:
            try:
                rel = src.relative_to(input_root)
                cand = out_root / rel.with_suffix(".stp")
            except ValueError:
                cand = out_root / f"{src.stem}.stp"
        else:
            cand = out_root / f"{src.stem}.stp"

        key = os.path.normcase(str(cand))
        if key in used:
            idx = 2
            while True:
                alt = cand.with_name(f"{cand.stem}_{idx}{cand.suffix}")
                alt_key = os.path.normcase(str(alt))
                if alt_key not in used:
                    cand = alt
                    key = alt_key
                    break
                idx += 1
        used.add(key)
        items.append((src, cand))
    return items


class _BatchWorker(QtCore.QObject):
    """Concurrent crash-isolated batch converter backed by safe_reconstruct_to_step."""

    row_updated = Signal(int, str, str, str, str)
    progress_updated = Signal(int, int, str)
    finished_all = Signal(int, int, int, int)  # passed, skipped, failed, total

    def __init__(
        self,
        items: list[tuple[Path, Path]],
        cfg: PipelineConfig,
        out_root: Path,
        skip_existing: bool = True,
        max_workers: int = 2,
        cancel_event: threading.Event | None = None,
    ) -> None:
        super().__init__()
        self._items = list(items)
        self._cfg = cfg
        self._out_root = out_root
        self._skip_existing = skip_existing
        self._max_workers = max(1, min(int(max_workers), 4))
        self._cancel_event = cancel_event

    def _convert_one(self, row: int, src: Path, dst: Path) -> tuple[str, dict]:
        if self._cancel_event is not None and self._cancel_event.is_set():
            self.row_updated.emit(row, "已取消", "-", "-", "-")
            return "cancelled", {"input": str(src), "output": str(dst), "status": "cancelled"}

        if self._skip_existing and dst.is_file() and dst.stat().st_size > 0:
            self.row_updated.emit(row, "已跳过", "-", "已存在", "0.00s")
            return "skipped", {"input": str(src), "output": str(dst), "status": "skipped"}

        dst.parent.mkdir(parents=True, exist_ok=True)
        self.row_updated.emit(row, "转换中...", "-", "-", "-")

        try:
            from ..safe_worker import safe_reconstruct_to_step

            rep = safe_reconstruct_to_step(src, dst, self._cfg, cancel_event=self._cancel_event)
            if self._cancel_event is not None and self._cancel_event.is_set():
                self.row_updated.emit(row, "已取消", "-", "-", "-")
                return "cancelled", {"input": str(src), "output": str(dst), "status": "cancelled"}

            valid = bool(rep.get("brep_valid"))
            is_solid = bool(rep.get("is_solid"))
            if rep.get("safe_fallback_used"):
                status_txt = "兜底完成"
            elif valid and is_solid:
                status_txt = "通过"
            elif valid:
                status_txt = "曲面完成"
            else:
                status_txt = "警告"

            topo_txt = "闭合 Solid" if (valid and is_solid) else ("有效曲面" if valid else "需复核")
            rms_val = float(rep.get("fit_rms_mm", 0.0))
            sec_val = float(rep.get("elapsed_sec", 0.0))
            self.row_updated.emit(row, status_txt, f"{rms_val:.4f}", topo_txt, f"{sec_val:.2f}s")
            outcome = "passed" if valid else "failed"
            return outcome, {
                "input": str(src),
                "output": str(dst),
                "status": status_txt,
                "brep_valid": valid,
                "is_solid": is_solid,
                "fit_rms_mm": rms_val,
                "elapsed_sec": sec_val,
            }
        except Exception as exc:
            self.row_updated.emit(row, f"失败: {str(exc)[:28]}", "-", "失败", "-")
            return "failed", {"input": str(src), "output": str(dst), "status": "failed", "error": str(exc)}

    def run(self) -> None:
        passed = 0
        skipped = 0
        failed = 0
        done = 0
        total = len(self._items)
        summary: list[dict | None] = [None] * total

        workers = min(self._max_workers, max(total, 1))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            future_map = {
                pool.submit(self._convert_one, row, src, dst): (row, src)
                for row, (src, dst) in enumerate(self._items)
            }
            for fut in as_completed(future_map):
                row, src = future_map[fut]
                try:
                    outcome, rec = fut.result()
                except Exception as exc:
                    outcome = "failed"
                    rec = {"input": str(src), "status": "failed", "error": str(exc)}
                    self.row_updated.emit(row, f"失败: {str(exc)[:28]}", "-", "失败", "-")

                summary[row] = rec
                done += 1
                if outcome == "passed":
                    passed += 1
                elif outcome == "skipped":
                    skipped += 1
                elif outcome == "failed":
                    failed += 1

                self.progress_updated.emit(
                    done,
                    total,
                    f"进度 {done}/{total} | 通过 {passed} · 跳过 {skipped} · 失败 {failed} | 最近：{src.name}",
                )

        # Write batch_report.json to top-level output directory
        records = [r for r in summary if r is not None]
        if records:
            try:
                self._out_root.mkdir(parents=True, exist_ok=True)
                (self._out_root / "batch_report.json").write_text(
                    json.dumps(records, indent=2, ensure_ascii=False), encoding="utf-8"
                )
            except OSError:
                pass

        self.finished_all.emit(passed, skipped, failed, total)


class BatchConvertDialog(QtWidgets.QDialog):
    """GUI batch auto-conversion dialog: select input folder & output folder -> batch STEP AP214."""

    def __init__(self, cfg: PipelineConfig, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("批量自动转换 (输入目录 → 输出目录)")
        self.resize(860, 560)
        self.setAcceptDrops(True)
        _logo_p = Path(__file__).resolve().parent / "logo.png"
        if _logo_p.is_file():
            self.setWindowIcon(QtGui.QIcon(str(_logo_p)))

        self._base_cfg = copy.deepcopy(cfg)
        self._items: list[tuple[Path, Path]] = []
        self._input_root: Path | None = None
        self._auto_out_dir: str = ""
        self._thread: QtCore.QThread | None = None
        self._worker: _BatchWorker | None = None
        self._running = False
        self._closing = False
        self._cancel_event = threading.Event()
        self._build_ui()

    def _build_ui(self) -> None:
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        top_grp = QtWidgets.QGroupBox("批量转换目录与选项")
        grid = QtWidgets.QGridLayout(top_grp)
        grid.setContentsMargins(10, 10, 10, 10)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)

        self.ed_in = QtWidgets.QLineEdit()
        self.ed_in.setPlaceholderText("选择或粘贴输入目录路径（也可直接拖入文件夹或多个 STL/OBJ/PLY/OFF/FBX 文件）...")
        self.ed_in.editingFinished.connect(self._on_in_path_edited)
        self.btn_browse_in = fixed_button("选择目录...", 100)
        self.btn_browse_in.clicked.connect(self._on_browse_in)
        self.btn_add_files = fixed_button("添加文件...", 96)
        self.btn_add_files.clicked.connect(self._on_add_files)

        self.ed_out = QtWidgets.QLineEdit()
        self.ed_out.setPlaceholderText("输出 STEP (.stp) 目录（默认在输入目录下自动创建 step_out）")
        self.ed_out.editingFinished.connect(self._on_out_path_edited)
        self.btn_browse_out = fixed_button("选择目录...", 100)
        self.btn_browse_out.clicked.connect(self._on_browse_out)
        self.btn_open_out = fixed_button("打开输出", 96)
        self.btn_open_out.clicked.connect(self._on_open_out_dir)

        # Row 2: batch options (recursive, skip-existing, concurrency)
        opt_row = QtWidgets.QHBoxLayout()
        opt_row.setContentsMargins(0, 0, 0, 0)
        opt_row.setSpacing(14)

        self.chk_recursive = QtWidgets.QCheckBox("包含子文件夹（保持目录结构）")
        self.chk_recursive.setChecked(True)
        self.chk_recursive.toggled.connect(self._rescan_if_dir)

        self.chk_skip = QtWidgets.QCheckBox("跳过已存在的 .stp（断点续转）")
        self.chk_skip.setChecked(True)

        lbl_workers = QtWidgets.QLabel("并发任务数:")
        self.spin_workers = QtWidgets.QSpinBox()
        self.spin_workers.setRange(1, 4)
        default_workers = min(2, max(1, (os.cpu_count() or 2) // 2))
        self.spin_workers.setValue(default_workers)
        self.spin_workers.setToolTip("同时运行的独立转换子进程数（1-4，每个文件进程隔离，互不影响）")
        self.spin_workers.setMinimumWidth(64)

        opt_row.addWidget(self.chk_recursive)
        opt_row.addWidget(self.chk_skip)
        opt_row.addSpacing(8)
        opt_row.addWidget(lbl_workers)
        opt_row.addWidget(self.spin_workers)
        opt_row.addStretch(1)

        grid.addWidget(field_label("输入目录", 64), 0, 0)
        grid.addWidget(self.ed_in, 0, 1, 1, 2)
        grid.addWidget(self.btn_browse_in, 0, 3)
        grid.addWidget(self.btn_add_files, 0, 4)

        grid.addWidget(field_label("输出目录", 64), 1, 0)
        grid.addWidget(self.ed_out, 1, 1, 1, 2)
        grid.addWidget(self.btn_browse_out, 1, 3)
        grid.addWidget(self.btn_open_out, 1, 4)

        grid.addLayout(opt_row, 2, 1, 1, 4)
        grid.setColumnStretch(1, 2)
        grid.setColumnStretch(2, 1)
        root.addWidget(top_grp)

        self.table = QtWidgets.QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["网格文件", "状态", "拟合 RMS (mm)", "拓扑结果", "耗时"])
        self.table.horizontalHeader().setStretchLastSection(False)
        self.table.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        for col in (1, 2, 3, 4):
            self.table.horizontalHeader().setSectionResizeMode(col, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.cellDoubleClicked.connect(self._on_table_double_clicked)
        root.addWidget(self.table, 1)

        self.progress_bar = QtWidgets.QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("%v / %m (%p%)")
        root.addWidget(self.progress_bar)

        bot = QtWidgets.QHBoxLayout()
        bot.setSpacing(8)
        self.lbl_summary = QtWidgets.QLabel("请选择输入目录与输出目录，或直接拖入文件夹/网格文件开始批量转换（双击行可打开所在目录）。")
        self.btn_clear = fixed_button("清空列表", 84)
        self.btn_clear.clicked.connect(self._on_clear)
        self.btn_start = fixed_button("开始批量转换", 116)
        self.btn_start.clicked.connect(self._on_start)
        self.btn_stop = fixed_button("停止", 76)
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self._on_stop)
        self.btn_close = fixed_button("关闭", 76)
        self.btn_close.clicked.connect(self.close)
        bot.addWidget(self.lbl_summary, 1)
        bot.addWidget(self.btn_clear)
        bot.addWidget(self.btn_start)
        bot.addWidget(self.btn_stop)
        bot.addWidget(self.btn_close)
        root.addLayout(bot)

    def scan_directory(self, folder: str | Path) -> int:
        """Scan a directory for supported mesh files and return the queued file count."""
        self._load_folder(Path(folder))
        return len(self._items)

    def dragEnterEvent(self, event) -> None:
        if not self._running and event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        if self._running:
            return
        urls = event.mimeData().urls()
        paths = [Path(u.toLocalFile()) for u in urls if u.isLocalFile()]
        dirs = [p for p in paths if p.is_dir()]
        files = [p for p in paths if p.is_file() and p.suffix.lower() in SUPPORTED_EXTS]
        if dirs:
            self._load_folder(dirs[0])
        elif files:
            self._add_explicit_files(files)

    def _on_in_path_edited(self) -> None:
        if self._running:
            return
        txt = self.ed_in.text().strip()
        if not txt:
            return
        p = Path(txt)
        if p.is_dir() and (self._input_root is None or p.resolve() != self._input_root.resolve()):
            self._load_folder(p)

    def _on_out_path_edited(self) -> None:
        if self._running:
            return
        txt = self.ed_out.text().strip()
        if not txt:
            return
        self._auto_out_dir = ""
        if not self._items:
            return
        out_root = Path(txt)
        self._items = _dedup_dst_paths([src for src, _ in self._items], out_root, self._input_root)
        self._refresh_item_tooltips()

    def _rescan_if_dir(self) -> None:
        if self._input_root is not None and self._input_root.is_dir() and not self._running:
            self._load_folder(self._input_root)

    def _on_browse_in(self) -> None:
        start = self.ed_in.text().strip()
        start_dir = start if (start and Path(start).is_dir()) else ""
        d = QtWidgets.QFileDialog.getExistingDirectory(self, "选择包含网格文件的输入目录", start_dir)
        if d:
            self._load_folder(Path(d))

    def _on_add_files(self) -> None:
        files, _ = QtWidgets.QFileDialog.getOpenFileNames(
            self, "选择要批量转换的网格文件", "", "三维网格文件 (*.stl *.obj *.ply *.off *.fbx);;所有文件 (*)"
        )
        if files:
            self._add_explicit_files([Path(f) for f in files])

    def _load_folder(self, folder: Path) -> None:
        self._input_root = folder
        self.ed_in.setText(str(folder))
        cur_out = self.ed_out.text().strip()
        if not cur_out or cur_out == self._auto_out_dir:
            self._auto_out_dir = str(folder / "step_out")
            self.ed_out.setText(self._auto_out_dir)
        out_root = Path(self.ed_out.text().strip())
        try:
            it = folder.rglob("*") if self.chk_recursive.isChecked() else folder.iterdir()
            found = sorted(p for p in it if p.is_file() and p.suffix.lower() in SUPPORTED_EXTS)
        except OSError as exc:
            self._items = []
            self._populate_table()
            self.lbl_summary.setText(f"扫描目录失败：{exc}")
            return
        self._items = _dedup_dst_paths(found, out_root, folder)
        self._populate_table()

    def _add_explicit_files(self, files: list[Path]) -> None:
        existing = {src.resolve() for src, _ in self._items}
        if not self.ed_out.text().strip() and files:
            self._auto_out_dir = str(files[0].parent / "step_out")
            self.ed_out.setText(self._auto_out_dir)
        out_root = Path(self.ed_out.text().strip())
        srcs = [src for src, _ in self._items]
        for src in files:
            if src.suffix.lower() in SUPPORTED_EXTS and src.resolve() not in existing:
                srcs.append(src)
                existing.add(src.resolve())
        self._input_root = None
        self._items = _dedup_dst_paths(srcs, out_root, None)
        self.ed_in.setText(f"已手动添加 {len(self._items)} 个网格文件")
        self._populate_table()

    def _refresh_item_tooltips(self) -> None:
        for r, (src, dst) in enumerate(self._items):
            it = self.table.item(r, 0)
            if it is not None:
                it.setToolTip(f"源文件: {src}\n输出文件: {dst}")

    def _populate_table(self) -> None:
        self.table.setRowCount(len(self._items))
        for r, (src, dst) in enumerate(self._items):
            try:
                disp = str(src.relative_to(self._input_root)) if self._input_root else src.name
            except ValueError:
                disp = src.name
            item0 = QtWidgets.QTableWidgetItem(disp)
            item0.setToolTip(f"源文件: {src}\n输出文件: {dst}")
            self.table.setItem(r, 0, item0)
            self.table.setItem(r, 1, QtWidgets.QTableWidgetItem("待转换"))
            self.table.setItem(r, 2, QtWidgets.QTableWidgetItem("-"))
            self.table.setItem(r, 3, QtWidgets.QTableWidgetItem("-"))
            self.table.setItem(r, 4, QtWidgets.QTableWidgetItem("-"))
        self.progress_bar.setRange(0, max(len(self._items), 1))
        self.progress_bar.setValue(0)
        self.lbl_summary.setText(f"队列就绪：共 {len(self._items)} 个网格文件。")

    def _on_browse_out(self) -> None:
        start = self.ed_out.text().strip()
        start_dir = start if (start and Path(start).is_dir()) else ""
        d = QtWidgets.QFileDialog.getExistingDirectory(self, "选择输出 STEP 目录", start_dir)
        if d:
            self._auto_out_dir = ""
            self.ed_out.setText(d)
            if self._input_root is not None and self._input_root.is_dir():
                self._load_folder(self._input_root)
            else:
                out_root = Path(d)
                self._items = _dedup_dst_paths([src for src, _ in self._items], out_root, None)
                self._refresh_item_tooltips()

    def _on_open_out_dir(self) -> None:
        out_txt = self.ed_out.text().strip()
        if not out_txt:
            QtWidgets.QMessageBox.information(self, "提示", "请先指定输出 STEP 目录。")
            return
        out_p = Path(out_txt)
        try:
            out_p.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            QtWidgets.QMessageBox.warning(self, "打开目录失败", f"无法创建或访问输出目录：\n{exc}")
            return
        QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(out_p)))

    def _on_table_double_clicked(self, row: int, _col: int) -> None:
        if not (0 <= row < len(self._items)):
            return
        src, dst = self._items[row]
        target_dir = dst.parent if dst.is_file() else (dst.parent if dst.parent.is_dir() else src.parent)
        if target_dir.is_dir():
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(target_dir)))
        else:
            self.lbl_summary.setText(f"目录尚未创建：{target_dir}")

    def _on_clear(self) -> None:
        if self._running:
            return
        self._items.clear()
        self._input_root = None
        self.ed_in.clear()
        self._populate_table()

    def _build_run_cfg(self) -> PipelineConfig:
        return copy.deepcopy(self._base_cfg)

    def _set_controls_enabled(self, enabled: bool) -> None:
        for w in (
            self.ed_in,
            self.ed_out,
            self.btn_browse_in,
            self.btn_add_files,
            self.btn_browse_out,
            self.chk_recursive,
            self.chk_skip,
            self.spin_workers,
            self.btn_clear,
            self.btn_start,
        ):
            w.setEnabled(enabled)
        self.btn_stop.setEnabled(not enabled)

    def _on_start(self) -> None:
        if self._running:
            return
        # If user pasted a new input folder without pressing Enter, scan it now
        in_txt = self.ed_in.text().strip()
        if in_txt and Path(in_txt).is_dir():
            p_in = Path(in_txt)
            if not self._items or self._input_root is None or p_in.resolve() != self._input_root.resolve():
                self._load_folder(p_in)
        if not self._items:
            QtWidgets.QMessageBox.warning(self, "提示", "输入目录中未找到支持的网格文件 (.stl/.obj/.ply/.off/.fbx)。")
            return

        out_txt = self.ed_out.text().strip()
        if not out_txt:
            QtWidgets.QMessageBox.warning(self, "提示", "请先指定输出 STEP 目录。")
            return
        out_root = Path(out_txt)
        try:
            out_root.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            QtWidgets.QMessageBox.warning(self, "输出目录无效", f"无法创建输出目录：\n{exc}")
            return

        self._items = _dedup_dst_paths([src for src, _ in self._items], out_root, self._input_root)
        self._refresh_item_tooltips()

        self._running = True
        self._cancel_event.clear()
        self._set_controls_enabled(False)
        self.progress_bar.setRange(0, len(self._items))
        self.progress_bar.setValue(0)
        workers = int(self.spin_workers.value())
        self.lbl_summary.setText(f"正在批量转换 {len(self._items)} 个文件（并发数: {workers}）...")

        cfg = self._build_run_cfg()
        thread = QtCore.QThread(self)
        worker = _BatchWorker(
            self._items,
            cfg,
            out_root=out_root,
            skip_existing=self.chk_skip.isChecked(),
            max_workers=workers,
            cancel_event=self._cancel_event,
        )
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.row_updated.connect(self._on_row_updated, QtCore.Qt.ConnectionType.QueuedConnection)
        worker.progress_updated.connect(self._on_progress_updated, QtCore.Qt.ConnectionType.QueuedConnection)
        worker.finished_all.connect(self._on_finished_all, QtCore.Qt.ConnectionType.QueuedConnection)
        worker.finished_all.connect(thread.quit)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        self._thread = thread
        self._worker = worker
        thread.start()

    def _on_stop(self) -> None:
        if self._running:
            self._cancel_event.set()
            self.btn_stop.setEnabled(False)
            self.lbl_summary.setText("正在停止当前批次，请稍候...")

    @Slot(int, str, str, str, str)
    def _on_row_updated(self, row: int, status: str, rms: str, topo: str, elapsed: str) -> None:
        if self._closing or not (0 <= row < self.table.rowCount()):
            return
        status_item = QtWidgets.QTableWidgetItem(status)
        if status == "通过":
            status_item.setForeground(QtGui.QColor("#15803d"))
        elif status in ("曲面完成", "兜底完成", "警告"):
            status_item.setForeground(QtGui.QColor("#b45309"))
        elif status.startswith("失败"):
            status_item.setForeground(QtGui.QColor("#b91c1c"))
        elif status in ("已跳过", "已取消"):
            status_item.setForeground(
                self.table.palette().color(QtGui.QPalette.ColorGroup.Disabled, QtGui.QPalette.ColorRole.Text)
            )

        self.table.setItem(row, 1, status_item)
        self.table.setItem(row, 2, QtWidgets.QTableWidgetItem(rms))
        self.table.setItem(row, 3, QtWidgets.QTableWidgetItem(topo))
        self.table.setItem(row, 4, QtWidgets.QTableWidgetItem(elapsed))
        item0 = self.table.item(row, 0)
        if item0 is not None:
            self.table.scrollToItem(item0)

    @Slot(int, int, str)
    def _on_progress_updated(self, done: int, total: int, msg: str) -> None:
        if self._closing:
            return
        self.progress_bar.setValue(done)
        self.lbl_summary.setText(msg)

    @Slot(int, int, int, int)
    def _on_finished_all(self, passed: int, skipped: int, failed: int, total: int) -> None:
        if self._thread is not None:
            try:
                self._thread.quit()
                self._thread.wait(2000)
            except Exception:
                pass
            self._thread = None
        self._worker = None
        self._running = False
        if self._closing:
            return
        self._set_controls_enabled(True)
        if self._cancel_event.is_set():
            cancelled = max(0, total - passed - skipped - failed)
            self.lbl_summary.setText(
                f"批量转换已停止：通过 {passed} · 跳过 {skipped} · 失败 {failed} · 取消 {cancelled} · 总计 {total}。"
            )
        else:
            self.lbl_summary.setText(
                f"批量转换完成：通过 {passed} · 跳过 {skipped} · 失败 {failed} · 总计 {total}（已生成 batch_report.json）。"
            )

    def closeEvent(self, event) -> None:
        self._closing = True
        self._cancel_event.set()
        if self._worker is not None:
            for sig in (self._worker.row_updated, self._worker.progress_updated, self._worker.finished_all):
                try:
                    sig.disconnect()
                except Exception:
                    pass
        if self._thread is not None:
            try:
                if self._thread.isRunning():
                    self._thread.quit()
                    self._thread.wait(5000)
            except Exception:
                pass
            self._thread = None
        self._worker = None
        self._running = False
        super().closeEvent(event)
