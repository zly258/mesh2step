"""Mesh2STEP v4.1.0 — Offline 3D triangle mesh to editable STEP AP214/AP242 reverse engineering engine."""

from __future__ import annotations

from typing import Any

from .core.types import (
    FaceRegion,
    MeshData,
    PipelineConfig,
    PrimitiveFit,
    PrimitiveType,
    ReconstructionReport,
)

__version__ = "4.1.0"

__all__ = [
    "__version__",
    "FaceRegion",
    "MeshData",
    "PipelineConfig",
    "PrimitiveFit",
    "PrimitiveType",
    "ReconstructionReport",
    "ReverseEngineeringSession",
    "convert_mesh_to_step",
]


def __getattr__(name: str) -> Any:
    if name == "convert_mesh_to_step":
        from .pipeline import convert_mesh_to_step
        return convert_mesh_to_step
    if name == "ReverseEngineeringSession":
        from .session import ReverseEngineeringSession
        return ReverseEngineeringSession
    raise AttributeError(f"module 'mesh2step' has no attribute {name!r}")
