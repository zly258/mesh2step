"""Telemetry and observability for Mesh2STEP B-Rep reconstruction."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ReconstructorStats:
    """Aggregated runtime statistics for a single reconstructor plugin."""

    name: str
    hits: int = 0
    attempts: int = 0
    rejections: int = 0
    source_triangles: int = 0
    output_faces: int = 0
    elapsed_ms: float = 0.0
    rejection_reasons: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serialize stats to a plain JSON-compatible dictionary."""
        return {
            "name": self.name,
            "hits": self.hits,
            "attempts": self.attempts,
            "rejections": self.rejections,
            "source_triangles": self.source_triangles,
            "output_faces": self.output_faces,
            "elapsed_ms": round(self.elapsed_ms, 3),
            "rejection_reasons": dict(self.rejection_reasons),
        }


@dataclass
class RebuildTelemetry:
    """Tracks per-reconstructor hits, triangle/face counts, timing, and rejections."""

    stats: dict[str, ReconstructorStats] = field(default_factory=dict)
    total_regions: int = 0
    rebuilt_regions: int = 0
    skipped_regions: int = 0
    total_source_triangles: int = 0
    total_output_faces: int = 0
    total_elapsed_ms: float = 0.0
    fallback_reasons: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    def _get_or_create(self, name: str) -> ReconstructorStats:
        entry = self.stats.get(name)
        if entry is None:
            entry = ReconstructorStats(name=name)
            self.stats[name] = entry
        return entry

    def record_hit(
        self,
        name: str,
        source_triangles: int,
        output_faces: int,
        elapsed_ms: float,
    ) -> None:
        """Record a successful region reconstruction."""
        entry = self._get_or_create(name)
        src_tris = max(0, int(source_triangles))
        out_faces = max(0, int(output_faces))
        dt_ms = max(0.0, float(elapsed_ms))

        entry.hits += 1
        entry.attempts += 1
        entry.source_triangles += src_tris
        entry.output_faces += out_faces
        entry.elapsed_ms += dt_ms

        self.rebuilt_regions += 1
        self.total_source_triangles += src_tris
        self.total_output_faces += out_faces
        self.total_elapsed_ms += dt_ms

    def record_rejection(
        self,
        name: str,
        reason: str,
        elapsed_ms: float = 0.0,
    ) -> None:
        """Record a failed or quality-gated reconstructor attempt."""
        entry = self._get_or_create(name)
        dt_ms = max(0.0, float(elapsed_ms))
        clean_reason = (reason or "unknown").strip()

        entry.attempts += 1
        entry.rejections += 1
        entry.elapsed_ms += dt_ms
        entry.rejection_reasons[clean_reason] = (
            entry.rejection_reasons.get(clean_reason, 0) + 1
        )

        self.total_elapsed_ms += dt_ms
        key = f"{name}:{clean_reason}"
        self.fallback_reasons[key] = self.fallback_reasons.get(key, 0) + 1

    def record_skip(self, reason: str, region_id: int | None = None) -> None:
        """Record a region that no reconstructor could handle."""
        clean_reason = (reason or "unhandled").strip()
        self.skipped_regions += 1
        self.fallback_reasons[clean_reason] = (
            self.fallback_reasons.get(clean_reason, 0) + 1
        )
        if region_id is not None:
            self.warnings.append(f"Region {region_id} skipped: {clean_reason}")

    def merge(self, other: RebuildTelemetry) -> None:
        """Merge telemetry from another body or sub-pipeline into this instance."""
        self.total_regions += other.total_regions
        self.rebuilt_regions += other.rebuilt_regions
        self.skipped_regions += other.skipped_regions
        self.total_source_triangles += other.total_source_triangles
        self.total_output_faces += other.total_output_faces
        self.total_elapsed_ms += other.total_elapsed_ms
        self.warnings.extend(other.warnings)

        for reason, count in other.fallback_reasons.items():
            self.fallback_reasons[reason] = self.fallback_reasons.get(reason, 0) + count

        for name, other_entry in other.stats.items():
            entry = self._get_or_create(name)
            entry.hits += other_entry.hits
            entry.attempts += other_entry.attempts
            entry.rejections += other_entry.rejections
            entry.source_triangles += other_entry.source_triangles
            entry.output_faces += other_entry.output_faces
            entry.elapsed_ms += other_entry.elapsed_ms
            for reason, count in other_entry.rejection_reasons.items():
                entry.rejection_reasons[reason] = (
                    entry.rejection_reasons.get(reason, 0) + count
                )

    def to_dict(self) -> dict[str, Any]:
        """Serialize telemetry to a plain JSON-compatible dictionary."""
        return {
            "total_regions": self.total_regions,
            "rebuilt_regions": self.rebuilt_regions,
            "skipped_regions": self.skipped_regions,
            "total_source_triangles": self.total_source_triangles,
            "total_output_faces": self.total_output_faces,
            "total_elapsed_ms": round(self.total_elapsed_ms, 3),
            "reconstructors": {
                name: entry.to_dict() for name, entry in self.stats.items()
            },
            "fallback_reasons": dict(self.fallback_reasons),
            "warnings": list(self.warnings),
        }

    def format_summary_zh(self) -> str:
        """Format a concise Chinese summary of reconstruction telemetry."""
        region_denom = self.total_regions or (self.rebuilt_regions + self.skipped_regions)
        time_str = (
            f"{self.total_elapsed_ms / 1000.0:.2f}s"
            if self.total_elapsed_ms >= 1000.0
            else f"{self.total_elapsed_ms:.1f}ms"
        )
        ratio_part = ""
        if self.total_source_triangles > 0 and self.total_output_faces > 0:
            ratio = self.total_source_triangles / self.total_output_faces
            ratio_part = f"（压缩比 {ratio:.1f}x）"

        lines = [
            (
                f"重建统计：区域 {self.rebuilt_regions}/{region_denom} 成功"
                f"（跳过 {self.skipped_regions}），"
                f"源三角面 {self.total_source_triangles} -> B-Rep 曲面 {self.total_output_faces}"
                f"{ratio_part}，耗时 {time_str}"
            )
        ]

        ordered_stats = sorted(
            self.stats.values(),
            key=lambda s: (-s.hits, -s.output_faces, s.name),
        )
        for entry in ordered_stats:
            rej_part = f"，拒绝/回退 {entry.rejections}" if entry.rejections > 0 else ""
            lines.append(
                f"  - {entry.name}: 命中 {entry.hits} 次，"
                f"三角面 {entry.source_triangles} -> 曲面 {entry.output_faces}，"
                f"耗时 {entry.elapsed_ms:.1f}ms{rej_part}"
            )

        if self.fallback_reasons:
            top_reasons = sorted(
                self.fallback_reasons.items(),
                key=lambda kv: (-kv[1], kv[0]),
            )[:5]
            reason_text = "；".join(f"{k}({v})" for k, v in top_reasons)
            lines.append(f"回退/拒绝原因：{reason_text}")

        return "\n".join(lines)
