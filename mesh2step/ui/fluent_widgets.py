"""Clean, zero-QSS native Qt Fusion widget library (PySide6 & PyQt6 dual-compatible)."""

from __future__ import annotations

from .qt_compat import QtCore, QtGui, QtWidgets, Signal


def auto_fit_combo(cmb: QtWidgets.QComboBox, extra_px: int = 36, expand: bool = False) -> None:
    """Ensure QComboBox never clips item labels under its right dropdown arrow."""
    if expand:
        cmb.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        cmb.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
    else:
        cmb.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToContents)
    fm = cmb.fontMetrics()
    max_w = max((fm.horizontalAdvance(cmb.itemText(i)) for i in range(cmb.count())), default=0)
    if max_w > 0:
        cmb.setMinimumWidth(max(104, max_w + extra_px))


def auto_fit_spinbox(spin: QtWidgets.QAbstractSpinBox, extra_px: int = 38) -> None:
    """Ensure QSpinBox / QDoubleSpinBox never clips suffixed values under its right arrows."""
    fm = spin.fontMetrics()
    sample = spin.text() or "9999.99 mm"
    spin.setMinimumWidth(max(108, fm.horizontalAdvance(sample) + extra_px))


def field_label(text: str, width: int = 72, required: bool = False) -> QtWidgets.QLabel:
    lbl = QtWidgets.QLabel(f"{text} *" if required else text)
    lbl.setFixedWidth(width)
    lbl.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
    return lbl


class ColorSwatch(QtWidgets.QWidget):
    """Lightweight QPainter color chip (zero QSS) for legend bars."""

    def __init__(self, hex_color: str, size: int = 10, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._color = QtGui.QColor(hex_color)
        self.setFixedSize(size, size)

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        p.setBrush(self._color)
        p.setPen(QtGui.QPen(QtGui.QColor("#94A3B8"), 1.0))
        p.drawRoundedRect(QtCore.QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0), 2.0, 2.0)
        p.end()


class StatusPill(QtWidgets.QLabel):
    """Compact semantic status badge painted via QPainter (zero QSS)."""

    _STYLES = {
        "success": ("#DCFCE7", "#166534", "#86EFAC"),
        "info": ("#E6EFF8", "#1E293B", "#B6CBE2"),
        "warning": ("#FEF3C7", "#92400E", "#FCD34D"),
        "neutral": ("#ECEFF4", "#475569", "#CBD5E1"),
    }

    def __init__(self, text: str, tone: str = "neutral", parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(text, parent)
        self._bg = QtGui.QColor("#ECEFF4")
        self._fg = QtGui.QColor("#475569")
        self._bd = QtGui.QColor("#CBD5E1")
        self.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Fixed, QtWidgets.QSizePolicy.Policy.Fixed)
        self.setContentsMargins(7, 1, 7, 1)
        f = self.font()
        f.setBold(True)
        self.setFont(f)
        self.set_tone(tone, text)

    def set_tone(self, tone: str, text: str | None = None) -> None:
        if text is not None:
            self.setText(text)
        bg, fg, bd = self._STYLES.get(tone, self._STYLES["neutral"])
        self._bg = QtGui.QColor(bg)
        self._fg = QtGui.QColor(fg)
        self._bd = QtGui.QColor(bd)
        pal = self.palette()
        pal.setColor(QtGui.QPalette.ColorRole.WindowText, self._fg)
        self.setPalette(pal)
        self.update()

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        p.setBrush(self._bg)
        p.setPen(QtGui.QPen(self._bd, 1.0))
        p.drawRoundedRect(QtCore.QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0), 3.0, 3.0)
        p.end()
        super().paintEvent(event)


class FluentTreeWidget(QtWidgets.QTreeWidget):
    """Native Fusion QTreeWidget with clean alternating rows."""

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAlternatingRowColors(False)
        self.setUniformRowHeights(False)
        self.setIndentation(16)


class CollapsibleCard(QtWidgets.QFrame):
    """Collapsible section using native Qt Fusion QToolButton arrow (zero QSS)."""

    toggled = Signal(bool)

    def __init__(
        self, title: str, expanded: bool = True, parent: QtWidgets.QWidget | None = None, flat: bool = False
    ) -> None:
        super().__init__(parent)
        self.setFrameShape(QtWidgets.QFrame.Shape.StyledPanel if not flat else QtWidgets.QFrame.Shape.NoFrame)
        self._expanded = expanded

        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self._header = QtWidgets.QToolButton(self)
        self._header.setText(title)
        self._header.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self._header.setArrowType(
            QtCore.Qt.ArrowType.DownArrow if expanded else QtCore.Qt.ArrowType.RightArrow
        )
        self._header.setCheckable(True)
        self._header.setChecked(expanded)
        self._header.setAutoRaise(True)
        self._header.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed
        )
        f = self._header.font()
        f.setBold(True)
        self._header.setFont(f)
        self._header.clicked.connect(lambda: self.set_expanded(self._header.isChecked()))
        outer.addWidget(self._header)

        self.body = QtWidgets.QWidget(self)
        self.body_layout = QtWidgets.QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(8, 6, 8, 8)
        self.body_layout.setSpacing(6)
        self.body.setVisible(expanded)
        outer.addWidget(self.body)

    def set_expanded(self, state: bool) -> None:
        self._expanded = state
        self._header.setChecked(state)
        self._header.setArrowType(
            QtCore.Qt.ArrowType.DownArrow if state else QtCore.Qt.ArrowType.RightArrow
        )
        self.body.setVisible(state)
        self.toggled.emit(state)


class AccordionGroup(QtCore.QObject):
    """Coordinates CollapsibleCards (default exclusive=False for multi-expand panels)."""

    def __init__(self, exclusive: bool = False, parent: QtCore.QObject | None = None) -> None:
        super().__init__(parent)
        self._exclusive = exclusive
        self._cards: list[CollapsibleCard] = []

    def add_card(self, card: CollapsibleCard) -> None:
        self._cards.append(card)
        card.toggled.connect(lambda exp, c=card: self._on_toggled(c, exp))

    def _on_toggled(self, active: CollapsibleCard, expanded: bool) -> None:
        if self._exclusive and expanded:
            for c in self._cards:
                if c is not active:
                    c.set_expanded(False)


class PropertyGridWidget(FluentTreeWidget):
    """Categorized 2-column PropertyGrid with inline float editing (native Fusion)."""

    float_edited = Signal(str, float)

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.setColumnCount(2)
        self.setHeaderLabels(["属性", "数值"])
        hdr = self.header()
        hdr.setStretchLastSection(True)
        hdr.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Interactive)
        self.setColumnWidth(0, 118)

    def add_category(self, title: str) -> QtWidgets.QTreeWidgetItem:
        grp = QtWidgets.QTreeWidgetItem([title, ""])
        f = grp.font(0)
        f.setBold(True)
        grp.setFont(0, f)
        grp.setBackground(0, QtGui.QColor("#E5E7EB"))
        grp.setBackground(1, QtGui.QColor("#E5E7EB"))
        grp.setForeground(0, QtGui.QColor("#1F2937"))
        grp.setSizeHint(0, QtCore.QSize(0, 24))
        self.addTopLevelItem(grp)
        grp.setFirstColumnSpanned(True)
        grp.setExpanded(True)
        return grp

    def add_text_row(self, parent: QtWidgets.QTreeWidgetItem, label: str, value: str) -> QtWidgets.QTreeWidgetItem:
        item = QtWidgets.QTreeWidgetItem([label, value])
        item.setSizeHint(0, QtCore.QSize(0, 24))
        parent.addChild(item)
        return item

    def add_pill_row(self, parent: QtWidgets.QTreeWidgetItem, label: str, text: str, tone: str) -> QtWidgets.QTreeWidgetItem:
        item = QtWidgets.QTreeWidgetItem([label, ""])
        item.setSizeHint(0, QtCore.QSize(0, 28))
        parent.addChild(item)
        wrap = QtWidgets.QWidget()
        lay = QtWidgets.QHBoxLayout(wrap)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.addWidget(StatusPill(text, tone))
        lay.addStretch(1)
        self.setItemWidget(item, 1, wrap)
        return item

    def add_float_row(
        self,
        parent: QtWidgets.QTreeWidgetItem,
        key: str,
        label: str,
        value: float,
        suffix: str = " mm",
        min_val: float = 0.05,
        max_val: float = 10000.0,
    ) -> QtWidgets.QTreeWidgetItem:
        """Inline editable float row using native Fusion QDoubleSpinBox."""
        item = QtWidgets.QTreeWidgetItem([label, ""])
        item.setSizeHint(0, QtCore.QSize(0, 30))
        parent.addChild(item)
        spin = QtWidgets.QDoubleSpinBox()
        spin.setRange(min_val, max_val)
        spin.setDecimals(4)
        spin.setSingleStep(0.5)
        spin.setSuffix(suffix)
        spin.setValue(float(value))
        spin.setMinimumWidth(112)
        spin.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
        spin.editingFinished.connect(lambda k=key, s=spin: self.float_edited.emit(k, float(s.value())))
        self.setItemWidget(item, 1, spin)
        return item


class LogConsoleWidget(QtWidgets.QPlainTextEdit):
    """Compact level-colored log console (native OS default font & size)."""

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.setReadOnly(True)
        self.setMaximumBlockCount(400)
        self.setMinimumHeight(88)

    def log(self, msg: str, level: str = "INFO") -> None:
        colors = {"INFO": "#1F2937", "OK": "#166534", "WARN": "#92400E", "ERR": "#B91C1C"}
        c = colors.get(level, "#1F2937")
        safe = msg.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        self.appendHtml(f'<span style="color:{c};">[{level}] {safe}</span>')


class FluentSpinner(QtWidgets.QWidget):
    """Smooth 60-FPS animated circular progress ring."""

    def __init__(self, diameter: int = 24, color: str = "#2563EB", parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._color = QtGui.QColor(color)
        self._angle = 0
        self.setFixedSize(diameter, diameter)
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

    def start(self) -> None:
        if not self._timer.isActive():
            self._timer.start()

    def stop(self) -> None:
        self._timer.stop()

    def _tick(self) -> None:
        self._angle = (self._angle + 8) % 360
        self.update()

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        pen_w = 2.4
        r = QtCore.QRectF(pen_w, pen_w, self.width() - 2 * pen_w, self.height() - 2 * pen_w)
        p.setPen(QtGui.QPen(QtGui.QColor("#D1D5DB"), pen_w, QtCore.Qt.PenStyle.SolidLine, QtCore.Qt.PenCapStyle.RoundCap))
        p.drawEllipse(r)
        p.setPen(QtGui.QPen(self._color, pen_w, QtCore.Qt.PenStyle.SolidLine, QtCore.Qt.PenCapStyle.RoundCap))
        p.drawArc(r, int(-self._angle * 16), 250 * 16)
        p.end()


class LoadingOverlay(QtWidgets.QWidget):
    """Non-blocking frosted loading overlay with animated spinner for non-VTK viewports."""

    def __init__(self, parent: QtWidgets.QWidget) -> None:
        super().__init__(parent)
        self.setVisible(False)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)

        card = QtWidgets.QFrame()
        card.setFrameShape(QtWidgets.QFrame.Shape.StyledPanel)
        card.setAutoFillBackground(True)
        c_lay = QtWidgets.QHBoxLayout(card)
        c_lay.setContentsMargins(16, 10, 18, 10)
        c_lay.setSpacing(10)
        self.spinner = FluentSpinner(20, "#2563EB", card)
        self.label = QtWidgets.QLabel("正在处理...")
        c_lay.addWidget(self.spinner)
        c_lay.addWidget(self.label)
        lay.addWidget(card)

    def show_loading(self, message: str = "正在处理...") -> None:
        self.label.setText(message)
        if self.parentWidget() is not None:
            self.setGeometry(self.parentWidget().rect())
        self.spinner.start()
        self.raise_()
        self.show()

    def hide_loading(self) -> None:
        self.spinner.stop()
        self.hide()

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:
        p = QtGui.QPainter(self)
        p.setBrush(QtGui.QColor(226, 230, 236, 170))
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.drawRect(self.rect())
        p.end()


def save_window_state(win: QtWidgets.QMainWindow, app_name: str = "Mesh2STEP") -> None:
    s = QtCore.QSettings("Mesh2STEP", app_name)
    s.setValue("geometry", win.saveGeometry())
    s.setValue("windowState", win.saveState())


def restore_window_state(win: QtWidgets.QMainWindow, app_name: str = "Mesh2STEP") -> None:
    s = QtCore.QSettings("Mesh2STEP", app_name)
    geo = s.value("geometry")
    state = s.value("windowState")
    if geo is not None:
        win.restoreGeometry(geo)
    if state is not None:
        win.restoreState(state)
