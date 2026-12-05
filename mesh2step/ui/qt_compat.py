"""PySide6 / PyQt6 dual-compatible Qt import shim (strict Qt6 scoped enums)."""

from __future__ import annotations

import os

_PREF = os.environ.get("QT_API", "").strip().lower()

if _PREF == "pyqt6":
    from PyQt6 import QtCore, QtGui, QtWidgets
    from PyQt6.QtCore import pyqtProperty as Property, pyqtSignal as Signal, pyqtSlot as Slot

    QT_BINDING = "PyQt6"
else:
    try:
        from PySide6 import QtCore, QtGui, QtWidgets
        from PySide6.QtCore import Property, Signal, Slot

        QT_BINDING = "PySide6"
    except ImportError:
        from PyQt6 import QtCore, QtGui, QtWidgets
        from PyQt6.QtCore import pyqtProperty as Property, pyqtSignal as Signal, pyqtSlot as Slot

        QT_BINDING = "PyQt6"

__all__ = ["QT_BINDING", "QtCore", "QtGui", "QtWidgets", "Property", "Signal", "Slot"]
