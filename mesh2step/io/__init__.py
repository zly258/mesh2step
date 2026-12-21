"""Triangle mesh loading, FBX parsing, hole filling, and denoising."""

from __future__ import annotations

import importlib
from typing import Any

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "bilateral_denoise_mesh": (".denoising", "bilateral_denoise_mesh"),
    "fill_mesh_holes": (".denoising", "fill_mesh_holes"),
    "remove_outlier_spikes": (".denoising", "remove_outlier_spikes"),
    "load_fbx_native": (".fbx_loader", "load_fbx_native"),
    "extract_free_edge_segments": (".free_edges", "extract_free_edge_segments"),
    "StepComparisonResult": (".step_loader", "StepComparisonResult"),
    "load_step_for_comparison": (".step_loader", "load_step_for_comparison"),
    "FBXBackendNotFoundError": (".mesh_loader", "FBXBackendNotFoundError"),
    "SUPPORTED_FORMATS": (".mesh_loader", "SUPPORTED_FORMATS"),
    "SUPPORTED_MESH_EXTS": (".mesh_loader", "SUPPORTED_MESH_EXTS"),
    "detect_fbx_backend": (".mesh_loader", "detect_fbx_backend"),
    "load_and_preprocess": (".mesh_loader", "load_and_preprocess"),
    "load_mesh_with_fbx_bridge": (".mesh_loader", "load_mesh_with_fbx_bridge"),
}

__all__ = [
    "FBXBackendNotFoundError",
    "SUPPORTED_MESH_EXTS",
    "StepComparisonResult",
    "bilateral_denoise_mesh",
    "detect_fbx_backend",
    "extract_free_edge_segments",
    "fill_mesh_holes",
    "load_and_preprocess",
    "load_fbx_native",
    "load_mesh_with_fbx_bridge",
    "load_step_for_comparison",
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
