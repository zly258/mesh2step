"""STEP AP214 exporters (standard & XDE assembly) and HTML QA report generator."""

from __future__ import annotations

import importlib
from typing import Any

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "export_step_compare_html": (".compare_report", "export_step_compare_html"),
    "export_qa_report_html": (".qa_report", "export_qa_report_html"),
    "remove_outlier_spikes": (".qa_report", "remove_outlier_spikes"),
    "export_step": (".step_exporter", "export_step"),
    "CATEGORY_COLORS": (".xde_step_writer", "CATEGORY_COLORS"),
    "XdePartSpec": (".xde_step_writer", "XdePartSpec"),
    "export_xde_step": (".xde_step_writer", "export_xde_step"),
}

__all__ = [
    "CATEGORY_COLORS",
    "XdePartSpec",
    "export_qa_report_html",
    "export_step",
    "export_step_compare_html",
    "export_xde_step",
    "remove_outlier_spikes",
]


def __getattr__(name: str) -> Any:
    target = _LAZY_EXPORTS.get(name)
    if target is not None:
        mod_name, attr_name = target
        mod = importlib.import_module(mod_name, __name__)
        val = getattr(mod, attr_name)
        globals()[name] = val
        return val
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
