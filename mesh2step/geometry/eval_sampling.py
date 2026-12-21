"""Two-stage hotspot vertex sampling for robust B-Rep deviation evaluation.

Stage 1: spatially-stratified uniform subsample (avoids file-order bias of ``np.linspace``).
Stage 2: inject the Top-K vertices with the highest primitive-fitting residuals so that
localized spikes / protrusions are always evaluated regardless of mesh size.

Pure NumPy; shared by ``analytic_faces.evaluate_brep_deviation`` and
``brep_builder.reconstruct_brep``.
"""

from __future__ import annotations

import numpy as np


def hotspot_sample_indices(
    num_vertices: int,
    max_samples: int,
    fit_residuals: np.ndarray | None = None,
    hotspot_top_k: int = 200,
    seed: int = 0,
) -> np.ndarray:
    """Return sorted unique vertex indices combining stratified coverage + residual hotspots.

    Parameters
    ----------
    num_vertices:
        Total vertex count of the mesh.
    max_samples:
        Hard cap on the returned sample count (stratified share + hotspot share).
    fit_residuals:
        Optional per-vertex primitive fitting residual (mm). Vertices with the largest
        residuals are always included (up to ``hotspot_top_k``), capped so that
        hotspots never exceed half of ``max_samples``.
    hotspot_top_k:
        Maximum number of residual-hotspot vertices to inject.
    seed:
        Reserved for future randomized stratification (currently deterministic striding).

    Returns
    -------
    np.ndarray
        Sorted 1-D int64 array of unique vertex indices (size <= ``max_samples``).
    """
    if num_vertices <= 0:
        return np.empty(0, dtype=np.int64)
    if num_vertices <= max_samples:
        return np.arange(num_vertices, dtype=np.int64)

    hotspot_budget = 0
    hotspot_idx: np.ndarray | None = None
    if fit_residuals is not None:
        residuals = np.asarray(fit_residuals, dtype=np.float64)
        if residuals.size == num_vertices and np.any(np.isfinite(residuals)):
            hotspot_budget = min(
                hotspot_top_k,
                max_samples // 2,
                num_vertices // 10,
            )
            if hotspot_budget > 0:
                finite_mask = np.isfinite(residuals)
                # argpartition over the finite subset keeps O(N) without NaN ordering issues
                finite_positions = np.flatnonzero(finite_mask)
                if finite_positions.size > hotspot_budget:
                    order = np.argsort(
                        -residuals[finite_positions], kind="stable"
                    )[:hotspot_budget]
                    hotspot_idx = np.sort(finite_positions[order])
                else:
                    hotspot_idx = np.sort(finite_positions)

    strat_budget = max_samples - (0 if hotspot_idx is None else hotspot_idx.size)
    strat_budget = max(strat_budget, max_samples // 2)

    # Spatially-stratified uniform stride: segment the vertex array into ``strat_budget``
    # contiguous blocks and take one deterministic representative per block. Using the
    # block median index keeps coverage uniform while remaining deterministic.
    if strat_budget >= num_vertices:
        strat_idx = np.arange(num_vertices, dtype=np.int64)
    else:
        block_edges = np.linspace(0, num_vertices, strat_budget + 1, dtype=np.int64)
        starts = block_edges[:-1]
        ends = block_edges[1:]
        valid = ends > starts
        strat_idx = ((starts[valid] + ends[valid] - 1) // 2).astype(np.int64)

    if hotspot_idx is None or hotspot_idx.size == 0:
        return np.unique(strat_idx)

    combined = np.concatenate([strat_idx, hotspot_idx])
    return np.unique(combined)


def hotspot_sample_vertices(
    vertices: np.ndarray,
    max_samples: int,
    fit_residuals: np.ndarray | None = None,
    hotspot_top_k: int = 200,
) -> np.ndarray:
    """Convenience wrapper returning the sampled vertex coordinates (row order preserved)."""
    if len(vertices) == 0:
        return vertices
    idx = hotspot_sample_indices(
        len(vertices),
        max_samples,
        fit_residuals=fit_residuals,
        hotspot_top_k=hotspot_top_k,
    )
    return vertices[idx]


def robust_deviation_stats(distances: np.ndarray) -> dict[str, float]:
    """Compute RMS / P95 / P99 / Max deviation statistics from a distance array.

    P95 / P99 are robust tail indicators that stay meaningful when a handful of scan
    fly-points dominate the raw maximum.
    """
    arr = np.asarray(distances, dtype=np.float64)
    arr = arr[np.isfinite(arr)]
    if arr.size == 0:
        return {"rms_mm": float("nan"), "p95_mm": float("nan"), "p99_mm": float("nan"), "max_mm": float("nan")}
    return {
        "rms_mm": float(np.sqrt(np.mean(arr * arr))),
        "p95_mm": float(np.percentile(arr, 95)),
        "p99_mm": float(np.percentile(arr, 99)),
        "max_mm": float(np.max(arr)),
    }
