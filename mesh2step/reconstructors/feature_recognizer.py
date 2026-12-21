"""Rule-based geometric feature recognition for structured sidecar output.

Recognizes recurring CAD patterns from fitted analytic primitives without altering the
reconstructed B-Rep topology:

- ``coaxial_group``: coaxial cylinder/cone segments sharing an axis (stepped shafts, counterbores)
- ``bolt_circle``: >= 3 parallel equal-radius cylinder holes whose axes lie on a circle (PCD + uniform angles)
- ``linear_hole_array``: >= 3 parallel equal-radius holes whose axes lie on an equally-spaced line

Pure NumPy; consumed by ``export_step_features_json`` and ``ReconstructionReport``.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from ..core.types import FaceRegion, PrimitiveFit, PrimitiveType

ANGLE_TOL_DEG = 1.0
AXIS_DIST_TOL_MM = 0.1
RADIUS_EQUAL_TOL_MM = 0.05
CIRCLE_RESIDUAL_TOL_MM = 0.25
ANGLE_UNIFORM_TOL_DEG = 2.0
LINE_DIST_TOL_MM = 0.15


def _normalize(v: np.ndarray) -> np.ndarray:
    n = float(np.linalg.norm(v))
    if n < 1e-12:
        return np.array([0.0, 0.0, 1.0])
    return v / n


def _axis_angle_deg(a: np.ndarray, b: np.ndarray) -> float:
    dot = float(np.clip(abs(np.dot(_normalize(a), _normalize(b))), -1.0, 1.0))
    return math.degrees(math.acos(dot))


def _cylinder_entries(
    regions: list[FaceRegion], fits: dict[int, PrimitiveFit]
) -> list[dict[str, Any]]:
    """Extract normalized cylinder-like entries from fitted regions."""
    entries: list[dict[str, Any]] = []
    for reg in regions:
        fit = fits.get(reg.region_id)
        if fit is None or fit.ptype not in (PrimitiveType.CYLINDER, PrimitiveType.CONE):
            continue
        origin = np.asarray(fit.params.get("origin", np.zeros(3)), dtype=np.float64)
        axis = _normalize(np.asarray(fit.params.get("axis", np.array([0.0, 0.0, 1.0])), dtype=np.float64))
        if fit.ptype == PrimitiveType.CYLINDER:
            radius = float(fit.params.get("radius", 0.0))
        else:
            radius = float(fit.params.get("ref_radius", 0.0))
        if np.isfinite(radius) and radius > 1e-4:
            entries.append({
                "region_id": reg.region_id,
                "fit_type": fit.ptype.value,
                "origin": origin,
                "axis": axis,
                "radius": radius,
                "rms": float(fit.rms_error),
                "area": float(reg.area),
            })
    return entries


def _is_inner_hole(entry: dict[str, Any], fits: dict[int, PrimitiveFit]) -> bool:
    """Heuristic: cylinder is an inner hole when its fit is not flagged outward."""
    fit = fits.get(entry["region_id"])
    if fit is None:
        return False
    outward = fit.params.get("outward")
    if isinstance(outward, (bool, np.bool_)):
        return not bool(outward)
    return True


def _coaxial_groups(
    entries: list[dict[str, Any]], bbox_diag: float
) -> list[dict[str, Any]]:
    """Group coaxial cylinder/cone entries into stepped/coaxial groups (size >= 2)."""
    tol = max(AXIS_DIST_TOL_MM, bbox_diag * 1e-4)
    n = len(entries)
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i: int, j: int) -> None:
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[ri] = rj

    for i in range(n):
        ei = entries[i]
        for j in range(i + 1, n):
            ej = entries[j]
            if _axis_angle_deg(ei["axis"], ej["axis"]) > ANGLE_TOL_DEG:
                continue
            rel = ej["origin"] - ei["origin"]
            perp = rel - float(np.dot(rel, ei["axis"])) * ei["axis"]
            if float(np.linalg.norm(perp)) <= tol:
                union(i, j)

    groups: dict[int, list[int]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)

    out: list[dict[str, Any]] = []
    for idxs in groups.values():
        if len(idxs) < 2:
            continue
        members = [entries[i] for i in idxs]
        axis = _normalize(sum((m["axis"] if float(np.dot(m["axis"], members[0]["axis"])) >= 0 else -m["axis"] for m in members), np.zeros(3)))
        origin = np.mean([m["origin"] for m in members], axis=0)
        projections = [float(np.dot(m["origin"] - origin, axis)) for m in members]
        order = np.argsort(projections)
        radii = [round(float(members[i]["radius"]), 4) for i in order]
        out.append({
            "type": "coaxial_group",
            "axis": [round(float(x), 5) for x in axis],
            "radius_variants_mm": sorted(set(radii)),
            "segment_count": len(members),
            "region_ids": sorted(int(m["region_id"]) for m in members),
            "stepped": len(set(radii)) > 1,
        })
    return out


def _parallel_hole_groups(entries: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Cluster equal-radius parallel cylinders (potential hole arrays / bolt circles)."""
    n = len(entries)
    clusters: list[list[dict[str, Any]]] = []
    used = [False] * n
    for i in range(n):
        if used[i]:
            continue
        cluster = [entries[i]]
        used[i] = True
        for j in range(i + 1, n):
            if used[j]:
                continue
            if _axis_angle_deg(entries[i]["axis"], entries[j]["axis"]) > ANGLE_TOL_DEG:
                continue
            if abs(entries[i]["radius"] - entries[j]["radius"]) > max(RADIUS_EQUAL_TOL_MM, entries[i]["radius"] * 0.01):
                continue
            cluster.append(entries[j])
            used[j] = True
        if len(cluster) >= 3:
            clusters.append(cluster)
    return clusters


def _bolt_circle(cluster: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Detect a bolt circle (axes on a circle, uniform angular spacing)."""
    axis = _normalize(cluster[0]["axis"])
    origin = np.mean([c["origin"] for c in cluster], axis=0)
    # Build an orthonormal basis on the plane perpendicular to the common axis
    ref = np.array([1.0, 0.0, 0.0]) if abs(axis[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
    u = _normalize(np.cross(axis, ref))
    v = _normalize(np.cross(axis, u))
    pts2d = np.array([[float(np.dot(c["origin"] - origin, u)), float(np.dot(c["origin"] - origin, v))] for c in cluster])
    center2d = pts2d.mean(axis=0)
    vectors = pts2d - center2d
    radii = np.linalg.norm(vectors, axis=1)
    mean_r = float(radii.mean())
    if mean_r < 1e-4:
        return None
    residual = float(np.max(np.abs(radii - mean_r)))
    if residual > max(CIRCLE_RESIDUAL_TOL_MM, mean_r * 0.01):
        return None
    angles = np.sort(np.degrees(np.arctan2(vectors[:, 1], vectors[:, 0])) % 360.0)
    gaps = np.diff(np.concatenate([angles, [angles[0] + 360.0]]))
    expected_gap = 360.0 / len(cluster)
    if float(np.max(np.abs(gaps - expected_gap))) > max(ANGLE_UNIFORM_TOL_DEG, expected_gap * 0.08):
        return None
    center3d = origin + center2d[0] * u + center2d[1] * v
    return {
        "type": "bolt_circle",
        "axis": [round(float(x), 5) for x in axis],
        "center_mm": [round(float(x), 4) for x in center3d],
        "pcd_mm": round(2.0 * mean_r, 4),
        "hole_count": len(cluster),
        "hole_radius_mm": round(float(cluster[0]["radius"]), 4),
        "region_ids": sorted(int(c["region_id"]) for c in cluster),
    }


def _extract_equal_gap_lines(pts2d: np.ndarray) -> list[list[int]]:
    """Greedy collinear-subset extraction with equal spacing (handles 2D grid arrays).

    Returns a list of index-lists; each list is one equally-spaced collinear row
    with >= 3 points. Rows are peeled off the point cloud one at a time.
    """
    remaining = list(range(len(pts2d)))
    rows: list[list[int]] = []
    while len(remaining) >= 3:
        best_row: list[int] | None = None
        best_score = -1.0
        # Try every pair as the seed line direction
        for a in range(len(remaining)):
            for b in range(a + 1, len(remaining)):
                pa, pb = pts2d[remaining[a]], pts2d[remaining[b]]
                dvec = pb - pa
                dist = float(np.linalg.norm(dvec))
                if dist < 1e-9:
                    continue
                dir2 = dvec / dist
                perp_dir = np.array([-dir2[1], dir2[0]])
                online = [
                    idx for idx in remaining
                    if abs(float(np.dot(pts2d[idx] - pa, perp_dir))) <= LINE_DIST_TOL_MM
                ]
                if len(online) < 3:
                    continue
                proj = np.array([float(np.dot(pts2d[idx] - pa, dir2)) for idx in online])
                proj_sorted = np.sort(proj)
                gaps = np.diff(proj_sorted)
                mean_gap = float(gaps.mean())
                if mean_gap < 1e-6:
                    continue
                if float(np.max(np.abs(gaps - mean_gap))) > max(LINE_DIST_TOL_MM, mean_gap * 0.02):
                    continue
                score = float(len(online))
                if score > best_score:
                    best_score = score
                    best_row = online
        if best_row is None or best_score < 3:
            break
        rows.append(best_row)
        remaining = [idx for idx in remaining if idx not in set(best_row)]
    return rows


def _linear_hole_array(cluster: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Detect a linear (or grid-of-lines) array of equally-spaced parallel equal-radius holes."""
    axis = _normalize(cluster[0]["axis"])
    origin = np.mean([c["origin"] for c in cluster], axis=0)
    ref = np.array([1.0, 0.0, 0.0]) if abs(axis[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
    u = _normalize(np.cross(axis, ref))
    v = _normalize(np.cross(axis, u))
    pts2d = np.array([[float(np.dot(c["origin"] - origin, u)), float(np.dot(c["origin"] - origin, v))] for c in cluster])

    rows = _extract_equal_gap_lines(pts2d)
    if not rows:
        return None
    covered = sum(len(r) for r in rows)
    if covered < 3 or covered < len(cluster) - 1:
        # Require at least (N-1) points to be explained by detected rows (allow 1 outlier)
        return None

    # Report the longest row as the representative array; grid rows share spacing/direction
    best_row = max(rows, key=len)
    row_pts = pts2d[best_row]
    mean = row_pts.mean(axis=0)
    centered = row_pts - mean
    _, _, vt = np.linalg.svd(centered, full_matrices=False)
    direction = vt[0]
    proj = centered @ direction
    order = np.argsort(proj)
    sorted_proj = proj[order]
    gaps = np.diff(sorted_proj)
    mean_gap = float(gaps.mean())
    start2d = mean + sorted_proj[0] * direction
    start3d = origin + start2d[0] * u + start2d[1] * v
    dir3d = _normalize(direction[0] * u + direction[1] * v)
    return {
        "type": "linear_hole_array",
        "axis": [round(float(x), 5) for x in axis],
        "direction": [round(float(x), 5) for x in dir3d],
        "start_mm": [round(float(x), 4) for x in start3d],
        "spacing_mm": round(mean_gap, 4),
        "hole_count": len(cluster),
        "row_count": len(rows),
        "row_sizes": sorted((len(r) for r in rows), reverse=True),
        "hole_radius_mm": round(float(cluster[0]["radius"]), 4),
        "region_ids": sorted(int(c["region_id"]) for c in cluster),
    }


def recognize_features(
    regions: list[FaceRegion],
    fits: dict[int, PrimitiveFit],
    bbox_diag: float,
) -> dict[str, Any]:
    """Run rule-based feature recognition and return a JSON-serializable summary dict."""
    entries = _cylinder_entries(regions, fits)
    features: list[dict[str, Any]] = []

    for group in _coaxial_groups(entries, bbox_diag):
        features.append(group)
        if group["stepped"] and len(group["radius_variants_mm"]) == 2:
            r_ids = group["region_ids"]
            entry_map = {int(e["region_id"]): e for e in entries}
            if all(rid in entry_map and _is_inner_hole(entry_map[rid], fits) for rid in r_ids):
                r_small, r_large = group["radius_variants_mm"]
                features.append({
                    "type": "counterbore",
                    "axis": group["axis"],
                    "hole_radius_mm": r_small,
                    "bore_radius_mm": r_large,
                    "segment_count": group["segment_count"],
                    "region_ids": r_ids,
                })

    holes = [e for e in entries if e["fit_type"] == PrimitiveType.CYLINDER.value]
    claimed: set[int] = set()
    for cluster in _parallel_hole_groups(holes):
        ids = {int(c["region_id"]) for c in cluster}
        if ids & claimed:
            continue
        bc = _bolt_circle(cluster)
        if bc is not None:
            features.append(bc)
            claimed |= ids
            continue
        la = _linear_hole_array(cluster)
        if la is not None:
            features.append(la)
            claimed |= ids

    counts: dict[str, int] = {}
    for feat in features:
        counts[feat["type"]] = counts.get(feat["type"], 0) + 1

    return {
        "schema": "mesh2step-features-v1",
        "feature_counts": counts,
        "features": features,
    }
