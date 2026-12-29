"""Industry engineering presets and JSON serialization helpers for PipelineConfig."""

from __future__ import annotations

from dataclasses import asdict, fields
import json
from pathlib import Path
from typing import Any

from .types import PipelineConfig


PRESET_LABELS: dict[str, str] = {
    "steel_piping": "钢结构/管道",
    "precision_machined": "精密机加",
    "noisy_scan": "扫描噪声网格",
}

# Simplified 2-mode desktop UI presets
UI_PRESET_LABELS: dict[str, str] = {
    "steel_piping": "工业建筑 / 厂房 / 钢结构 / 管道",
    "precision_machined": "精密机械零件",
    "noisy_scan": "扫描噪声网格（去噪+补洞）",
}

PRESET_DESCRIPTIONS: dict[str, str] = {
    "steel_piping": "适用于钢结构型材、管道、弯头、楼梯扶手等大尺寸工业装配体网格，适度放宽拟合与缝合公差，关闭小圆角剥离。",
    "precision_machined": "适用于 CNC 精密机加工零件与干净 CAD 导出的三角网格，采用紧公差拟合、精细棱边检测与小圆角剥离。",
    "noisy_scan": "适用于三维激光/结构光扫描网格，开启双边法向去噪与孔洞修补，并放宽分割、拟合与几何规整化公差。",
}

_PRESET_OVERRIDES: dict[str, dict[str, Any]] = {
    "steel_piping": {
        "sharp_angle_deg": 38.0,
        "plane_grow_angle_deg": 1.0,
        "normal_grow_angle_deg": 36.0,
        "min_region_faces": 2,
        "min_region_area_ratio": 1e-4,
        "rms_threshold_mm": 0.25,
        "plane_preference_rms_mm": 0.05,
        "plane_preference_margin": 1.3,
        "cone_min_half_angle_deg": 1.5,
        "sewing_tolerance_mm": 0.2,
        "vertex_snap_max_mm": 1.0,
        "enable_denoising": False,
        "fill_holes": False,
        "enable_regularization": True,
        "regularize_angle_tol_deg": 3.5,
        "regularize_coaxial_tol_mm": 0.5,
        "regularize_coplanar_tol_mm": 0.3,
        "enable_fillet_stripping": False,
        "enable_freeform_fallback": True,
    },
    "precision_machined": {
        "sharp_angle_deg": 30.0,
        "plane_grow_angle_deg": 0.35,
        "normal_grow_angle_deg": 28.0,
        "min_region_faces": 2,
        "min_region_area_ratio": 5e-5,
        "rms_threshold_mm": 0.02,
        "plane_preference_rms_mm": 0.008,
        "plane_preference_margin": 1.2,
        "cone_min_half_angle_deg": 1.0,
        "sewing_tolerance_mm": 0.02,
        "vertex_snap_max_mm": 0.2,
        "enable_denoising": False,
        "fill_holes": False,
        "enable_regularization": True,
        "regularize_angle_tol_deg": 1.5,
        "regularize_coaxial_tol_mm": 0.05,
        "regularize_coplanar_tol_mm": 0.05,
        "enable_fillet_stripping": True,
        "fillet_max_radius_mm": 6.0,
        "enable_freeform_fallback": True,
    },
    "noisy_scan": {
        "sharp_angle_deg": 42.0,
        "plane_grow_angle_deg": 2.5,
        "normal_grow_angle_deg": 40.0,
        "min_region_faces": 6,
        "min_region_area_ratio": 2e-4,
        "rms_threshold_mm": 0.35,
        "plane_preference_rms_mm": 0.12,
        "plane_preference_margin": 1.35,
        "cone_min_half_angle_deg": 2.5,
        "sewing_tolerance_mm": 0.3,
        "vertex_snap_max_mm": 1.5,
        "enable_denoising": True,
        "denoise_iterations": 6,
        "denoise_sigma_r_deg": 25.0,
        "denoise_max_displacement_mm": 0.3,
        "enable_spike_removal": True,
        "fill_holes": True,
        "enable_regularization": True,
        "regularize_angle_tol_deg": 4.5,
        "regularize_coaxial_tol_mm": 0.5,
        "regularize_coplanar_tol_mm": 0.4,
        "enable_fillet_stripping": True,
        "fillet_max_radius_mm": 10.0,
        "enable_freeform_fallback": True,
    },
}

_VALID_CONFIG_FIELDS: frozenset[str] = frozenset(f.name for f in fields(PipelineConfig))


def _resolve_preset_overrides(name: str) -> dict[str, Any]:
    overrides = _PRESET_OVERRIDES.get(name)
    if overrides is None:
        valid = ", ".join(sorted(_PRESET_OVERRIDES))
        raise ValueError(f"Unknown preset '{name}'. Available presets: {valid}")
    return overrides


def get_user_presets_dir() -> Path:
    """Return (and create) the user preset directory (~/.mesh2step/presets)."""
    base = Path.home() / ".mesh2step" / "presets"
    base.mkdir(parents=True, exist_ok=True)
    return base


def list_user_presets() -> list[Path]:
    """List saved user preset JSON files (sorted by name)."""
    return sorted(get_user_presets_dir().glob("*.json"))


def save_user_preset(name: str, cfg: PipelineConfig) -> Path:
    """Save a PipelineConfig as a named user preset; returns the written path."""
    if not name.strip():
        raise ValueError("预设名称不能为空")
    target = get_user_presets_dir() / f"{name.strip()}.json"
    export_config_json(cfg, target)
    return target


def apply_preset_to_config(cfg: PipelineConfig, name: str) -> PipelineConfig:
    """Apply an industry preset's parameters in-place to an existing PipelineConfig."""
    overrides = _resolve_preset_overrides(name)
    for key, value in overrides.items():
        if key in _VALID_CONFIG_FIELDS:
            setattr(cfg, key, value)
    return cfg


def get_preset_config(name: str) -> PipelineConfig:
    """Return a new PipelineConfig initialized with the specified industry preset."""
    return apply_preset_to_config(PipelineConfig(), name)


def export_config_json(
    cfg: PipelineConfig,
    path: str | Path | None = None,
    *,
    indent: int = 2,
) -> str:
    """Serialize a PipelineConfig to a JSON string and optionally write it to disk."""
    payload = asdict(cfg)
    text = json.dumps(payload, ensure_ascii=False, indent=indent)
    if path is not None:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text + "\n", encoding="utf-8")
    return text


def import_config_json(
    source: str | Path,
    *,
    base: PipelineConfig | None = None,
    strict: bool = False,
) -> PipelineConfig:
    """Load a PipelineConfig from a JSON file path or a raw JSON string.

    Args:
        source: Path to a JSON file, or a raw JSON object string.
        base: Optional base PipelineConfig to copy before applying loaded fields.
        strict: If True, raise ValueError when unknown keys appear in the JSON.
    """
    raw_text: str
    if isinstance(source, Path):
        raw_text = source.read_text(encoding="utf-8")
    else:
        stripped = source.lstrip()
        if stripped.startswith("{"):
            raw_text = source
        else:
            raw_text = Path(source).read_text(encoding="utf-8")

    data = json.loads(raw_text)
    if not isinstance(data, dict):
        raise ValueError("PipelineConfig JSON root must be a JSON object.")

    unknown = sorted(set(data) - _VALID_CONFIG_FIELDS)
    if strict and unknown:
        raise ValueError(f"Unknown PipelineConfig field(s): {', '.join(unknown)}")

    cfg = PipelineConfig(**asdict(base)) if base is not None else PipelineConfig()
    for key, value in data.items():
        if key in _VALID_CONFIG_FIELDS:
            setattr(cfg, key, value)
    return cfg
