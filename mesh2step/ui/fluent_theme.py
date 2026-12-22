"""Qt Fusion styling helpers for Mesh2STEP (Fusion style, zero custom QSS)."""

from __future__ import annotations

from pathlib import Path

from .qt_compat import QtCore, QtGui, QtWidgets


def ensure_svg_assets() -> Path:
    """Return UI assets directory (kept for API compatibility)."""
    assets_dir = Path(__file__).resolve().parent / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    return assets_dir


def build_fluent_stylesheet() -> str:
    """Return an empty stylesheet. The workbench uses Fusion with no custom QSS."""
    return ""


class NoWheelEventFilter(QtCore.QObject):
    """Prevent accidental mouse-wheel edits on ComboBoxes, SpinBoxes, and Sliders."""

    def eventFilter(self, watched: QtCore.QObject, event: QtCore.QEvent) -> bool:
        if event.type() == QtCore.QEvent.Type.Wheel and isinstance(
            watched, (QtWidgets.QComboBox, QtWidgets.QAbstractSpinBox, QtWidgets.QSlider)
        ):
            event.ignore()
            return True
        return super().eventFilter(watched, event)


def install_no_wheel_guard(app: QtWidgets.QApplication) -> NoWheelEventFilter:
    flt = NoWheelEventFilter(app)
    app.installEventFilter(flt)
    return flt


def install_qt_zh_cn_translator(app: QtWidgets.QApplication) -> QtCore.QTranslator | None:
    """Load Qt built-in Simplified Chinese translations for native dialogs and context menus."""
    trans = QtCore.QTranslator(app)
    tr_path = QtCore.QLibraryInfo.path(QtCore.QLibraryInfo.LibraryPath.TranslationsPath)
    for name in ("qtbase_zh_CN", "qt_zh_CN"):
        if trans.load(name, tr_path):
            app.installTranslator(trans)
            return trans
    return None


def configure_fluent_app(app: QtWidgets.QApplication) -> None:
    """Apply the Qt Fusion style with no custom QSS, plus zh_CN and the no-wheel guard."""
    fusion = QtWidgets.QStyleFactory.create("Fusion")
    if fusion is not None:
        app.setStyle(fusion)
    install_qt_zh_cn_translator(app)
    install_no_wheel_guard(app)


def fixed_button(text: str, width: int | None = None, primary: bool = False) -> QtWidgets.QPushButton:
    """Native OS fixed-policy push button."""
    btn = QtWidgets.QPushButton(text)
    if isinstance(width, int) and width > 0:
        btn.setMinimumWidth(width)
    btn.setSizePolicy(QtWidgets.QSizePolicy.Policy.Fixed, QtWidgets.QSizePolicy.Policy.Fixed)
    return btn
