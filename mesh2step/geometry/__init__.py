"""Mesh segmentation, analytic primitive fitting, regularization, and complex topology."""

from __future__ import annotations

import importlib
from typing import Any

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "fit_region_primitive": (".fitting", "fit_region_primitive"),
    "merge_coplanar_regions": (".fitting", "merge_coplanar_regions"),
    "RegularizationStats": (".regularization", "RegularizationStats"),
    "regularize_primitives": (".regularization", "regularize_primitives"),
    "extract_boundary_loops": (".segmentation", "extract_boundary_loops"),
    "segment_mesh": (".segmentation", "segment_mesh"),
    "build_plane_ellipse_wire": (".complex_topology", "build_plane_ellipse_wire"),
    "build_smooth_3d_intersection_edge": (".complex_topology", "build_smooth_3d_intersection_edge"),
    "build_surface_intersection_wire_points": (".complex_topology", "build_surface_intersection_wire_points"),
    "fit_2d_ellipse_check": (".complex_topology", "fit_2d_ellipse_check"),
    "split_tangent_plane_cylinder_regions": (".complex_topology", "split_tangent_plane_cylinder_regions"),
    "evaluate_analytic_brep_distances": (".analytic_distance", "evaluate_analytic_brep_distances"),
}

__all__ = [
    "RegularizationStats",
    "build_plane_ellipse_wire",
    "build_smooth_3d_intersection_edge",
    "build_surface_intersection_wire_points",
    "evaluate_analytic_brep_distances",
    "extract_boundary_loops",
    "fit_2d_ellipse_check",
    "fit_region_primitive",
    "merge_coplanar_regions",
    "regularize_primitives",
    "segment_mesh",
    "split_tangent_plane_cylinder_regions",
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
