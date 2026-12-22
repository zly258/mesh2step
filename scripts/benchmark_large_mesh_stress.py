#!/usr/bin/env python3
"""Large-mesh scalability & memory stress benchmark (100k / 300k triangles, deterministic).

Runnable directly from the repository root with zero network dependency:
    python scripts/benchmark_large_mesh_stress.py
    python scripts/benchmark_large_mesh_stress.py --cases single_100k single_300k asm_100k
    python scripts/benchmark_large_mesh_stress.py --json-out /tmp/large_stress.json
"""

from __future__ import annotations

import argparse
import json
import math
import os
import struct
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from mesh2step.core.types import PipelineConfig, PrimitiveType
from mesh2step.export.step_exporter import export_step
from mesh2step.geometry.fitting import fit_region_primitive, merge_coplanar_regions
from mesh2step.geometry.regularization import regularize_primitives
from mesh2step.geometry.segmentation import segment_mesh
from mesh2step.io.mesh_loader import load_and_preprocess
from mesh2step.reconstructors.brep_builder import reconstruct_brep
from mesh2step.reconstructors.multi_body import split_and_reconstruct_assembly


def _get_peak_rss_mb() -> float:
    """Return process peak RSS in MB (Linux/macOS via resource, Windows via psutil/ctypes fallback)."""
    try:
        import resource

        usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        # Linux reports KB; macOS reports bytes
        if sys.platform == "darwin":
            return float(usage) / (1024.0 * 1024.0)
        return float(usage) / 1024.0
    except Exception:
        pass
    try:
        import psutil

        return float(psutil.Process(os.getpid()).memory_info().rss) / (1024.0 * 1024.0)
    except Exception:
        return 0.0


def _write_binary_stl_fast(path: Path, tris: np.ndarray) -> int:
    """Write an (N, 3, 3) float32/float64 triangle array to binary STL using vectorized NumPy."""
    arr = np.asarray(tris, dtype=np.float32)
    n = int(len(arr))
    v0, v1, v2 = arr[:, 0], arr[:, 1], arr[:, 2]
    nrm = np.cross(v1 - v0, v2 - v0)
    ln = np.linalg.norm(nrm, axis=1, keepdims=True)
    nrm = np.where(ln > 1e-12, nrm / np.maximum(ln, 1e-12), np.array([0.0, 0.0, 1.0], dtype=np.float32))

    stl_dtype = np.dtype(
        [("n", "<3f4"), ("v0", "<3f4"), ("v1", "<3f4"), ("v2", "<3f4"), ("attr", "<u2")]
    )
    buf = np.empty(n, dtype=stl_dtype)
    buf["n"] = nrm
    buf["v0"] = v0
    buf["v1"] = v1
    buf["v2"] = v2
    buf["attr"] = 0

    with path.open("wb") as f:
        f.write(b"\0" * 80)
        f.write(struct.pack("<I", n))
        buf.tofile(f)
    return n


def build_dense_cylinder_stl(path: Path, n_circ: int, n_axial: int, n_rad: int) -> int:
    """Generate a deterministic high-density closed cylinder STL.

    Total triangles = 2 * n_circ * n_axial + 2 * n_circ * (2 * n_rad - 1).
    """
    R = 50.0
    H = 100.0
    angles = np.linspace(0.0, 2.0 * math.pi, n_circ, endpoint=False)
    ca = np.cos(angles)
    sa = np.sin(angles)
    zs = np.linspace(0.0, H, n_axial + 1)

    chunks: list[np.ndarray] = []
    # Cylindrical wall
    for iz in range(n_axial):
        z0, z1 = zs[iz], zs[iz + 1]
        p00 = np.stack([R * ca, R * sa, np.full(n_circ, z0)], axis=1)
        p01 = np.roll(p00, -1, axis=0)
        p10 = np.stack([R * ca, R * sa, np.full(n_circ, z1)], axis=1)
        p11 = np.roll(p10, -1, axis=0)
        chunks.append(np.stack([p00, p01, p11], axis=1))
        chunks.append(np.stack([p00, p11, p10], axis=1))

    # Top and bottom subdivided planar caps
    rs = np.linspace(0.0, R, n_rad + 1)
    for z, flip in ((0.0, True), (H, False)):
        r1 = rs[1]
        c = np.tile([0.0, 0.0, z], (n_circ, 1))
        p0 = np.stack([r1 * ca, r1 * sa, np.full(n_circ, z)], axis=1)
        p1 = np.roll(p0, -1, axis=0)
        chunks.append(np.stack([c, p1, p0] if flip else [c, p0, p1], axis=1))
        for ir in range(1, n_rad):
            ra, rb = rs[ir], rs[ir + 1]
            a0 = np.stack([ra * ca, ra * sa, np.full(n_circ, z)], axis=1)
            a1 = np.roll(a0, -1, axis=0)
            b0 = np.stack([rb * ca, rb * sa, np.full(n_circ, z)], axis=1)
            b1 = np.roll(b0, -1, axis=0)
            if flip:
                chunks.append(np.stack([a0, b1, b0], axis=1))
                chunks.append(np.stack([a0, a1, b1], axis=1))
            else:
                chunks.append(np.stack([a0, b0, b1], axis=1))
                chunks.append(np.stack([a0, b1, a1], axis=1))

    return _write_binary_stl_fast(path, np.concatenate(chunks, axis=0))


def _cyl_tris_vec(r: float, h: float, cx: float, cy: float, z0: float, n: int, axis: str = "z") -> np.ndarray:
    angles = np.linspace(0.0, 2.0 * math.pi, n, endpoint=False)
    ca, sa = np.cos(angles), np.sin(angles)

    def _pts(zz: float) -> np.ndarray:
        z_arr = np.full(n, zz)
        if axis == "z":
            return np.stack([cx + r * ca, cy + r * sa, z_arr], axis=1)
        if axis == "y":
            return np.stack([cx + r * ca, z_arr, cy + r * sa], axis=1)
        return np.stack([z_arr, cx + r * ca, cy + r * sa], axis=1)

    p0 = _pts(z0)
    p1 = np.roll(p0, -1, axis=0)
    q0 = _pts(z0 + h)
    q1 = np.roll(q0, -1, axis=0)
    bot_c = [cx, cy, z0] if axis == "z" else ([cx, z0, cy] if axis == "y" else [z0, cx, cy])
    top_c = [cx, cy, z0 + h] if axis == "z" else ([cx, z0 + h, cy] if axis == "y" else [z0 + h, cx, cy])
    bot = np.tile(bot_c, (n, 1))
    top = np.tile(top_c, (n, 1))
    return np.concatenate(
        [
            np.stack([p0, p1, q1], axis=1),
            np.stack([p0, q1, q0], axis=1),
            np.stack([bot, p1, p0], axis=1),
            np.stack([top, q0, q1], axis=1),
        ],
        axis=0,
    )


def build_large_assembly_stl(path: Path, n_bodies_grid: tuple[int, int] = (20, 15), n_circ: int = 84) -> int:
    """Generate a deterministic ~100k-tri multi-body equipment assembly STL (300 bodies)."""
    nx, ny = n_bodies_grid
    chunks: list[np.ndarray] = []
    for ix in range(nx):
        for iy in range(ny):
            # 6 distinct industrial cylinder/fastener prototypes repeated across grid
            kind = (ix + iy) % 6
            r = 8.0 + kind * 3.0
            h = 30.0 + kind * 12.0
            cx = ix * 60.0
            cy = iy * 60.0
            chunks.append(_cyl_tris_vec(r, h, cx, cy, 0.0, n=n_circ, axis="z"))
    return _write_binary_stl_fast(path, np.concatenate(chunks, axis=0))


def run_single_part_case(label: str, stl_path: Path, step_path: Path) -> dict[str, Any]:
    cfg = PipelineConfig()
    t0 = time.perf_counter()
    mesh = load_and_preprocess(stl_path, cfg)
    t1 = time.perf_counter()
    regions, rag, _ = segment_mesh(mesh, cfg)
    t2 = time.perf_counter()
    fits = {}
    for reg in regions:
        fit = fit_region_primitive(mesh, reg, cfg)
        if cfg.enable_freeform_fallback and fit.rms_error > cfg.rms_threshold_mm * 1.5:
            fit.ptype = PrimitiveType.FREEFORM
        fits[reg.region_id] = fit
    t3 = time.perf_counter()
    if cfg.enable_compound_split and len(regions) <= 150:
        from mesh2step.geometry.complex_topology import split_compound_curved_regions

        regions, fits, rag = split_compound_curved_regions(mesh, regions, fits, cfg)
    if cfg.merge_coplanar_planes and len(regions) > 1:
        regions, fits = merge_coplanar_regions(
            mesh, regions, fits, cfg.coplanar_angle_tol_deg, cfg.coplanar_offset_tol_mm
        )
    if cfg.enable_regularization:
        regularize_primitives(mesh, regions, fits, cfg)
    t4 = time.perf_counter()
    shape, metrics = reconstruct_brep(mesh, regions, fits, cfg)
    t5 = time.perf_counter()
    export_step(shape, step_path)
    t6 = time.perf_counter()

    return {
        "case": label,
        "mode": "single_part",
        "in_tris": int(len(mesh.faces)),
        "regions": int(len(regions)),
        "load_sec": round(t1 - t0, 4),
        "segment_sec": round(t2 - t1, 4),
        "fit_sec": round(t3 - t2, 4),
        "post_sec": round(t4 - t3, 4),
        "reconstruct_sec": round(t5 - t4, 4),
        "export_sec": round(t6 - t5, 4),
        "total_sec": round(t6 - t0, 4),
        "brep_valid": bool(metrics.get("brep_valid", False)),
        "is_solid": bool(metrics.get("is_solid", False)),
        "brep_rms_mm": round(float(metrics.get("brep_rms_mm", 0.0)), 5),
        "brep_max_mm": round(float(metrics.get("brep_max_mm", 0.0)), 5),
        "peak_rss_mb": round(_get_peak_rss_mb(), 1),
    }


def run_assembly_case(label: str, stl_path: Path, step_path: Path, n_tris: int) -> dict[str, Any]:
    t0 = time.perf_counter()
    res = split_and_reconstruct_assembly(stl_path, step_path)
    elapsed = time.perf_counter() - t0
    return {
        "case": label,
        "mode": "assembly",
        "in_tris": int(n_tris),
        "num_bodies": int(res["num_bodies"]),
        "num_solids": int(res["num_solids"]),
        "unique_prototypes": int(res["unique_prototypes"]),
        "reuse_ratio": round(float(res["reuse_ratio"]), 4),
        "total_sec": round(elapsed, 4),
        "brep_valid": bool(res["assembly_valid"]),
        "is_solid": bool(res["num_solids"] == res["num_bodies"]),
        "peak_rss_mb": round(_get_peak_rss_mb(), 1),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark large-mesh scalability (100k / 300k tris).")
    parser.add_argument(
        "--cases",
        nargs="+",
        default=["single_100k", "single_300k", "asm_100k"],
        choices=["single_100k", "single_300k", "asm_100k"],
        help="Stress cases to execute.",
    )
    parser.add_argument("--json-out", type=Path, default=None, help="Optional JSON output path.")
    args = parser.parse_args()

    results: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="mesh2step_large_stress_") as td:
        tmp_dir = Path(td)

        if "single_100k" in args.cases:
            stl_p = tmp_dir / "single_100k.stl"
            build_dense_cylinder_stl(stl_p, n_circ=360, n_axial=100, n_rad=20)
            r = run_single_part_case("single_100k", stl_p, tmp_dir / "single_100k.step")
            results.append(r)
            print(
                f"[single_100k] tris={r['in_tris']} total={r['total_sec']:.3f}s "
                f"(load={r['load_sec']:.3f} seg={r['segment_sec']:.3f} fit={r['fit_sec']:.3f} "
                f"rec={r['reconstruct_sec']:.3f}) valid={r['brep_valid']} solid={r['is_solid']} "
                f"rms={r['brep_rms_mm']:.5f} max={r['brep_max_mm']:.5f} rss={r['peak_rss_mb']:.1f}MB"
            )

        if "single_300k" in args.cases:
            stl_p = tmp_dir / "single_300k.stl"
            build_dense_cylinder_stl(stl_p, n_circ=600, n_axial=200, n_rad=26)
            r = run_single_part_case("single_300k", stl_p, tmp_dir / "single_300k.step")
            results.append(r)
            print(
                f"[single_300k] tris={r['in_tris']} total={r['total_sec']:.3f}s "
                f"(load={r['load_sec']:.3f} seg={r['segment_sec']:.3f} fit={r['fit_sec']:.3f} "
                f"rec={r['reconstruct_sec']:.3f}) valid={r['brep_valid']} solid={r['is_solid']} "
                f"rms={r['brep_rms_mm']:.5f} max={r['brep_max_mm']:.5f} rss={r['peak_rss_mb']:.1f}MB"
            )

        if "asm_100k" in args.cases:
            stl_p = tmp_dir / "asm_100k.stl"
            n_tris = build_large_assembly_stl(stl_p, n_bodies_grid=(20, 15), n_circ=84)
            r = run_assembly_case("asm_100k", stl_p, tmp_dir / "asm_100k.step", n_tris)
            results.append(r)
            print(
                f"[asm_100k   ] tris={r['in_tris']} bodies={r['num_bodies']} solids={r['num_solids']} "
                f"prototypes={r['unique_prototypes']} reuse={r['reuse_ratio']*100:.1f}% "
                f"total={r['total_sec']:.3f}s valid={r['brep_valid']} rss={r['peak_rss_mb']:.1f}MB"
            )

    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
