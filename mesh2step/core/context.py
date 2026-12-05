"""Shared execution context for Mesh2STEP B-Rep reconstruction."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Sequence

import numpy as np

from .types import FaceRegion, MeshData, PipelineConfig, PrimitiveFit, PrimitiveType

try:
    from mesh2step.core.telemetry import RebuildTelemetry
except ImportError:  # pragma: no cover - flat workspace layout
    from .telemetry import RebuildTelemetry  # type: ignore[no-redef]


@dataclass
class RebuildContext:
    """Mutable shared state passed across feature reconstructors during a rebuild."""

    mesh: MeshData
    regions: list[FaceRegion]
    fits: dict[int, PrimitiveFit]
    refined_verts: np.ndarray
    vert_regions: dict[int, set[int]]
    cfg: PipelineConfig
    is_large_asm: bool = False
    telemetry: RebuildTelemetry = field(default_factory=RebuildTelemetry)
    region_fb_cap_fn: Callable[[FaceRegion], int] | None = None
    cancel_event: Any | None = None
    _region_index: dict[int, FaceRegion] = field(
        default_factory=dict, init=False, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        self._region_index = {reg.region_id: reg for reg in self.regions}
        if self.telemetry.total_regions == 0 and self.regions:
            self.telemetry.total_regions = len(self.regions)

    def is_cancelled(self) -> bool:
        """Return True if an attached cancellation event has been triggered."""
        return bool(self.cancel_event is not None and self.cancel_event.is_set())

    def check_cancelled(self, message: str = "用户已取消重建任务") -> None:
        """Raise RuntimeError if reconstruction has been cancelled."""
        if self.is_cancelled():
            raise RuntimeError(message)

    def get_region(self, region_id: int) -> FaceRegion | None:
        """Look up a FaceRegion by its region_id in O(1)."""
        return self._region_index.get(region_id)

    def get_fit(self, region_id: int) -> PrimitiveFit | None:
        """Look up the PrimitiveFit for a region_id."""
        return self.fits.get(region_id)

    def region_vertex_indices(self, region: FaceRegion) -> np.ndarray:
        """Return sorted unique vertex indices referenced by the region's triangles."""
        if len(region.face_indices) == 0:
            return np.empty((0,), dtype=np.int64)
        return np.unique(self.mesh.faces[region.face_indices])

    def region_points(self, region: FaceRegion) -> np.ndarray:
        """Return (N, 3) float64 refined vertex coordinates for the given region."""
        v_idx = self.region_vertex_indices(region)
        if len(v_idx) == 0:
            return np.empty((0, 3), dtype=np.float64)
        return np.asarray(self.refined_verts[v_idx], dtype=np.float64)

    def region_bbox_diag(self, region: FaceRegion) -> float:
        """Return the bounding-box diagonal length (mm) of the region's vertices."""
        pts = self.region_points(region)
        if len(pts) == 0:
            return 0.0
        return float(np.linalg.norm(pts.max(axis=0) - pts.min(axis=0)))

    def region_fb_cap(self, region: FaceRegion, default_cap: int = 1200) -> int:
        """Return the maximum faceted-fallback triangle budget for this region."""
        if self.region_fb_cap_fn is not None:
            return max(1, int(self.region_fb_cap_fn(region)))
        return max(1, int(default_cap))

    @staticmethod
    def build_default_fb_cap_fn(
        active_regions: Sequence[FaceRegion],
        fits: dict[int, PrimitiveFit],
        cfg: PipelineConfig,
        is_large_asm: bool,
        large_fb_budget: int = 2800,
    ) -> Callable[[FaceRegion], int]:
        """Build a triangle-budget allocator matching Mesh2STEP large-assembly caps."""
        total_regs = max(len(active_regions), 1)
        rms_limit = max(cfg.rms_threshold_mm * 3.0, 0.2)
        large_fb_total_tris = sum(
            len(r.face_indices)
            for r in active_regions
            if len(r.face_indices) > 120
            and r.region_id in fits
            and (
                fits[r.region_id].ptype == PrimitiveType.FREEFORM
                or fits[r.region_id].rms_error > rms_limit
            )
        )

        def _region_fb_cap(reg: FaceRegion) -> int:
            nf = len(reg.face_indices)
            if not is_large_asm:
                return 1200
            small_cap = 24 if total_regs > 300 else 60
            if nf <= small_cap:
                return max(1, nf)
            if large_fb_total_tris <= large_fb_budget:
                return min(nf, 180)
            scaled = int(round(large_fb_budget * (nf / max(large_fb_total_tris, 1))))
            return max(small_cap, scaled)

        return _region_fb_cap

    @classmethod
    def create(
        cls,
        mesh: MeshData,
        regions: list[FaceRegion],
        fits: dict[int, PrimitiveFit],
        refined_verts: np.ndarray,
        vert_regions: dict[int, set[int]],
        cfg: PipelineConfig,
        *,
        large_asm_threshold: int = 40,
        region_fb_cap_fn: Callable[[FaceRegion], int] | None = None,
        cancel_event: Any | None = None,
        telemetry: RebuildTelemetry | None = None,
    ) -> RebuildContext:
        """Factory helper that initializes large-assembly heuristics and default caps."""
        is_large_asm = len(regions) > large_asm_threshold
        cap_fn = region_fb_cap_fn or cls.build_default_fb_cap_fn(
            regions, fits, cfg, is_large_asm
        )
        tel = telemetry if telemetry is not None else RebuildTelemetry(total_regions=len(regions))
        return cls(
            mesh=mesh,
            regions=regions,
            fits=fits,
            refined_verts=refined_verts,
            vert_regions=vert_regions,
            cfg=cfg,
            is_large_asm=is_large_asm,
            telemetry=tel,
            region_fb_cap_fn=cap_fn,
            cancel_event=cancel_event,
        )
