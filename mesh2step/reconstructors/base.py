"""Plugin protocol, priority registry, and quality-gated pipeline for B-Rep reconstructors."""

from __future__ import annotations

from collections.abc import Callable, Sequence
import time
from typing import Any, Protocol, runtime_checkable

import numpy as np

from ..core.types import FaceRegion, PrimitiveFit, PrimitiveType

try:
    from ..core.occ_compat import (
        BACKEND as _OCC_BACKEND,
        BRepCheck_Analyzer,
        ShapeFix_Face,
        TopAbs_EDGE,
        TopAbs_FACE,
        TopExp_Explorer,
        TopoDS_Shape,
    )
except ImportError:  # pragma: no cover - fallback when occ_compat is unavailable
    try:
        from OCC.Core.BRepCheck import BRepCheck_Analyzer
        from OCC.Core.ShapeFix import ShapeFix_Face
        from OCC.Core.TopAbs import TopAbs_EDGE, TopAbs_FACE
        from OCC.Core.TopExp import TopExp_Explorer
        from OCC.Core.TopoDS import TopoDS_Shape

        _OCC_BACKEND = "pythonocc-core"
    except ImportError:
        from OCP.BRepCheck import BRepCheck_Analyzer
        from OCP.ShapeFix import ShapeFix_Face
        from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
        from OCP.TopExp import TopExp_Explorer
        from OCP.TopoDS import TopoDS_Shape

        _OCC_BACKEND = "cadquery-ocp"

if _OCC_BACKEND == "pythonocc-core":  # pragma: no cover
    from OCC.Core.TopoDS import TopoDS_Face, topods_Face as _cast_face_raw

    def _as_face(shape: TopoDS_Shape) -> TopoDS_Face:
        return shape if isinstance(shape, TopoDS_Face) else _cast_face_raw(shape)
else:
    from OCP.TopoDS import TopoDS, TopoDS_Face

    def _as_face(shape: TopoDS_Shape) -> TopoDS_Face:
        if isinstance(shape, TopoDS_Face):
            return shape
        return TopoDS.Face_s(shape) if hasattr(TopoDS, "Face_s") else TopoDS.Face(shape)

try:
    from ..core.context import RebuildContext
except ImportError:  # pragma: no cover - flat workspace layout
    from ..core.context import RebuildContext  # type: ignore[no-redef]


BBoxGuardFn = Callable[[Any, np.ndarray, float], bool]

_CURVED_ANALYTIC_TYPES = frozenset(
    {
        PrimitiveType.CYLINDER,
        PrimitiveType.CONE,
        PrimitiveType.SPHERE,
        PrimitiveType.TORUS,
    }
)


@runtime_checkable
class FeatureReconstructor(Protocol):
    """Protocol implemented by every B-Rep feature reconstructor plugin."""

    name: str
    priority: int

    def can_handle(
        self,
        region: FaceRegion,
        fit: PrimitiveFit,
        ctx: RebuildContext,
    ) -> bool:
        """Return True if this reconstructor is eligible to process the region."""
        ...

    def build(
        self,
        region: FaceRegion,
        fit: PrimitiveFit,
        ctx: RebuildContext,
    ) -> list[TopoDS_Shape]:
        """Build one or more B-Rep faces for the region, or return [] to pass."""
        ...


class ReconstructorRegistry:
    """Stores feature reconstructor plugins and returns them in priority order."""

    def __init__(self) -> None:
        self._entries: dict[str, tuple[int, FeatureReconstructor]] = {}
        self._order_counter: int = 0

    def register(
        self,
        reconstructor: FeatureReconstructor,
        *,
        replace: bool = False,
    ) -> None:
        """Register a reconstructor plugin. Lower `priority` runs earlier."""
        if not isinstance(reconstructor, FeatureReconstructor):
            raise TypeError(
                f"{reconstructor!r} does not satisfy the FeatureReconstructor protocol."
            )
        name = reconstructor.name
        if not name or not isinstance(name, str):
            raise ValueError("Reconstructor 'name' must be a non-empty string.")
        if name in self._entries and not replace:
            raise ValueError(f"Reconstructor '{name}' is already registered.")
        self._entries[name] = (self._order_counter, reconstructor)
        self._order_counter += 1

    def unregister(self, name: str) -> bool:
        """Remove a reconstructor by name. Returns True if it existed."""
        return self._entries.pop(name, None) is not None

    def get(self, name: str) -> FeatureReconstructor | None:
        """Return a registered reconstructor by name, or None."""
        item = self._entries.get(name)
        return item[1] if item is not None else None

    def get_ordered(self) -> list[FeatureReconstructor]:
        """Return all registered reconstructors sorted by (priority, registration_order)."""
        ordered = sorted(
            self._entries.values(),
            key=lambda pair: (pair[1].priority, pair[0]),
        )
        return [rec for _, rec in ordered]

    @property
    def names(self) -> list[str]:
        """Return registered reconstructor names in execution priority order."""
        return [rec.name for rec in self.get_ordered()]

    def __len__(self) -> int:
        return len(self._entries)

    def __contains__(self, name: object) -> bool:
        return isinstance(name, str) and name in self._entries


def _count_shape_edges(shape: Any) -> int:
    count = 0
    explorer = TopExp_Explorer(shape, TopAbs_EDGE)
    while explorer.More():
        count += 1
        explorer.Next()
    return count


class ReconstructorPipeline:
    """Runs registered reconstructors in priority order with unified quality gating."""

    def __init__(
        self,
        registry: ReconstructorRegistry,
        *,
        bbox_guard_fn: BBoxGuardFn | None = None,
        enable_shape_fix: bool = True,
        enable_brep_check: bool = True,
        check_cylinder_seam: bool = True,
        bbox_margin_min_mm: float = 15.0,
        bbox_margin_ratio: float = 0.25,
    ) -> None:
        self.registry = registry
        self.bbox_guard_fn = bbox_guard_fn
        self.enable_shape_fix = enable_shape_fix
        self.enable_brep_check = enable_brep_check
        self.check_cylinder_seam = check_cylinder_seam
        self.bbox_margin_min_mm = float(bbox_margin_min_mm)
        self.bbox_margin_ratio = float(bbox_margin_ratio)

    def _gate_faces(
        self,
        raw_faces: Sequence[Any],
        region: FaceRegion,
        fit: PrimitiveFit,
        ctx: RebuildContext,
    ) -> tuple[list[Any] | None, str | None]:
        """Apply bbox guard, ShapeFix_Face, BRepCheck_Analyzer, and seam checks."""
        if not raw_faces:
            return None, "empty_result"

        reg_pts = ctx.region_points(region)
        reg_diag = (
            float(np.linalg.norm(reg_pts.max(axis=0) - reg_pts.min(axis=0)))
            if len(reg_pts) > 0
            else 0.0
        )
        margin = max(self.bbox_margin_min_mm, reg_diag * self.bbox_margin_ratio)

        validated: list[Any] = []
        for face in raw_faces:
            if face is None:
                return None, "null_face"
            if hasattr(face, "IsNull") and face.IsNull():
                return None, "null_face"

            if self.bbox_guard_fn is not None and len(reg_pts) > 0:
                try:
                    if not self.bbox_guard_fn(face, reg_pts, margin):
                        return None, "bbox_guard_failed"
                except Exception as exc:
                    return None, f"bbox_guard_error:{type(exc).__name__}"

            is_occ_shape = isinstance(face, TopoDS_Shape)
            if is_occ_shape and self.enable_shape_fix and face.ShapeType() == TopAbs_FACE:
                face_cast = _as_face(face)
                needs_fix = fit.ptype in _CURVED_ANALYTIC_TYPES
                if not needs_fix and self.enable_brep_check:
                    needs_fix = not bool(BRepCheck_Analyzer(face_cast).IsValid())
                if needs_fix:
                    try:
                        fixer = ShapeFix_Face(face_cast)
                        fixer.FixOrientation()
                        fixer.Perform()
                        fixed = fixer.Face()
                        if fixed is not None and not fixed.IsNull():
                            face = fixed
                    except Exception as exc:
                        return None, f"shape_fix_error:{type(exc).__name__}"

            if is_occ_shape and self.enable_brep_check:
                try:
                    if not bool(BRepCheck_Analyzer(face).IsValid()):
                        return None, "brep_check_invalid"
                except Exception as exc:
                    return None, f"brep_check_error:{type(exc).__name__}"

            if (
                is_occ_shape
                and self.check_cylinder_seam
                and fit.ptype == PrimitiveType.CYLINDER
                and len(raw_faces) == 1
            ):
                if _count_shape_edges(face) < 3:
                    return None, "cylinder_missing_seam"

            validated.append(face)

        return validated, None

    def reconstruct_region(
        self,
        region: FaceRegion,
        fit: PrimitiveFit,
        ctx: RebuildContext,
    ) -> tuple[list[Any], str | None]:
        """Try reconstructors in priority order until one passes quality gating."""
        ctx.check_cancelled()
        ordered = self.registry.get_ordered()
        src_tris = len(region.face_indices)

        for rec in ordered:
            ctx.check_cancelled()
            try:
                if not rec.can_handle(region, fit, ctx):
                    continue
            except Exception as exc:
                ctx.telemetry.record_rejection(
                    rec.name, f"can_handle_error:{type(exc).__name__}", 0.0
                )
                continue

            t0 = time.perf_counter()
            try:
                raw_faces = rec.build(region, fit, ctx)
            except Exception as exc:
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                ctx.telemetry.record_rejection(
                    rec.name, f"build_error:{type(exc).__name__}", elapsed_ms
                )
                continue

            validated, reject_reason = self._gate_faces(raw_faces, region, fit, ctx)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0

            if validated is None:
                ctx.telemetry.record_rejection(
                    rec.name, reject_reason or "rejected", elapsed_ms
                )
                continue

            ctx.telemetry.record_hit(rec.name, src_tris, len(validated), elapsed_ms)
            return validated, rec.name

        ctx.telemetry.record_skip("no_reconstructor_succeeded", region_id=region.region_id)
        return [], None

    def reconstruct_all(
        self,
        ctx: RebuildContext,
        regions: Sequence[FaceRegion] | None = None,
        *,
        progress_cb: Callable[[int, str], None] | None = None,
    ) -> tuple[list[Any], dict[int, list[Any]]]:
        """Reconstruct all target regions, returning flat face list and per-region map."""
        target_regions = list(regions) if regions is not None else list(ctx.regions)
        total = max(len(target_regions), 1)
        if ctx.telemetry.total_regions == 0:
            ctx.telemetry.total_regions = len(target_regions)

        all_faces: list[Any] = []
        region_faces_map: dict[int, list[Any]] = {}

        for idx, reg in enumerate(target_regions):
            ctx.check_cancelled()
            if progress_cb is not None and (
                idx % max(1, total // 25) == 0 or idx == len(target_regions) - 1
            ):
                pct = 55 + int(30 * (idx + 1) / total)
                progress_cb(pct, f"正在构建 B-Rep 曲面 ({idx + 1}/{total})...")

            fit = ctx.get_fit(reg.region_id)
            if fit is None:
                ctx.telemetry.record_skip("missing_fit", region_id=reg.region_id)
                continue

            rebuilt_faces, _ = self.reconstruct_region(reg, fit, ctx)
            if rebuilt_faces:
                all_faces.extend(rebuilt_faces)
                region_faces_map[reg.region_id] = rebuilt_faces

        return all_faces, region_faces_map
