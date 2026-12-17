"""Shared color palette and viewport constants decoupled from the legacy CPU viewport."""

from __future__ import annotations

from ..core.types import PrimitiveType

PRIMITIVE_COLORS: dict[PrimitiveType, tuple[int, int, int]] = {
    PrimitiveType.PLANE: (76, 145, 226),
    PrimitiveType.CYLINDER: (52, 184, 128),
    PrimitiveType.CONE: (242, 169, 59),
    PrimitiveType.SPHERE: (158, 108, 226),
    PrimitiveType.TORUS: (235, 96, 132),
    PrimitiveType.FILLET: (64, 196, 214),
    PrimitiveType.FREEFORM: (148, 163, 184),
}

__all__ = ["PRIMITIVE_COLORS"]
