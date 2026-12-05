"""Core data types, OCCT compatibility, presets, context, and telemetry."""

from .context import RebuildContext
from .presets import (
    PRESET_DESCRIPTIONS,
    PRESET_LABELS,
    UI_PRESET_LABELS,
    apply_preset_to_config,
    export_config_json,
    get_preset_config,
    import_config_json,
)
from .telemetry import RebuildTelemetry, ReconstructorStats
from .types import (
    FaceRegion,
    MeshData,
    PipelineConfig,
    PrimitiveFit,
    PrimitiveType,
    ReconstructionReport,
)

__all__ = [
    "FaceRegion",
    "MeshData",
    "PipelineConfig",
    "PrimitiveFit",
    "PrimitiveType",
    "ReconstructionReport",
    "PRESET_DESCRIPTIONS",
    "PRESET_LABELS",
    "UI_PRESET_LABELS",
    "RebuildContext",
    "RebuildTelemetry",
    "ReconstructorStats",
    "apply_preset_to_config",
    "export_config_json",
    "get_preset_config",
    "import_config_json",
]
