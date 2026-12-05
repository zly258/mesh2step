"""Mesh segmentation, analytic primitive fitting, regularization, and complex topology."""

from __future__ import annotations

from typing import Any

from .fitting import fit_region_primitive, merge_coplanar_regions
from .regularization import RegularizationStats, regularize_primitives
from .segmentation import extract_boundary_loops, segment_mesh

__all__ = [
    "RegularizationStats",
    "build_plane_ellipse_wire",
    "build_smooth_3d_intersection_edge",
    "build_surface_intersection_wire_points",
    "extract_boundary_loops",
    "fit_2d_ellipse_check",
    "fit_region_primitive",
    "merge_coplanar_regions",
    "regularize_primitives",
    "segment_mesh",
    "split_tangent_plane_cylinder_regions",
]

_CT_EXPORTS = {
    "build_plane_ellipse_wire",
    "build_smooth_3d_intersection_edge",
    "build_surface_intersection_wire_points",
    "fit_2d_ellipse_check",
    "split_tangent_plane_cylinder_regions",
}


def __getattr__(name: str) -> Any:
    if name in _CT_EXPORTS:
        from . import complex_topology
        return getattr(complex_topology, name)
    raise AttributeError(f"module 'mesh2step.geometry' has no attribute {name!r}")
