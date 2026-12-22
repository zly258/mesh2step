#!/usr/bin/env python3
"""Benchmark script for large multi-body equipment assembly conversion (307 bodies).

Runnable directly from the repository root:
    python scripts/benchmark_assembly_stress.py
    python scripts/benchmark_assembly_stress.py --scale 8 --profile
    python scripts/benchmark_assembly_stress.py --stl path/to/large_equipment_ultra.stl
"""

from __future__ import annotations

import argparse
import cProfile
import io
import math
import pstats
import struct
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from mesh2step.reconstructors.multi_body import split_and_reconstruct_assembly


def _box_tris(x0: float, y0: float, z0: float, x1: float, y1: float, z1: float) -> list[tuple]:
    v = np.array(
        [
            [x0, y0, z0],
            [x1, y0, z0],
            [x1, y1, z0],
            [x0, y1, z0],
            [x0, y0, z1],
            [x1, y0, z1],
            [x1, y1, z1],
            [x0, y1, z1],
        ],
        dtype=np.float64,
    )
    quads = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
    tris = []
    for a, b, c, d in quads:
        tris.append((v[a], v[b], v[c]))
        tris.append((v[a], v[c], v[d]))
    return tris


def _cylinder_tris(
    r: float, h: float, cx: float, cy: float, z0: float, n: int = 32, axis: str = "z"
) -> list[tuple]:
    tris = []
    for i in range(n):
        a0 = 2.0 * math.pi * i / n
        a1 = 2.0 * math.pi * (i + 1) / n

        def _pt(a: float, zz: float) -> tuple[float, float, float]:
            if axis == "z":
                return (cx + r * math.cos(a), cy + r * math.sin(a), zz)
            if axis == "y":
                return (cx + r * math.cos(a), zz, cy + r * math.sin(a))
            return (zz, cx + r * math.cos(a), cy + r * math.sin(a))

        p0, p1 = _pt(a0, z0), _pt(a1, z0)
        q0, q1 = _pt(a0, z0 + h), _pt(a1, z0 + h)
        tris.append((p0, p1, q1))
        tris.append((p0, q1, q0))
        bot = (cx, cy, z0) if axis == "z" else ((cx, z0, cy) if axis == "y" else (z0, cx, cy))
        top = (cx, cy, z0 + h) if axis == "z" else ((cx, z0 + h, cy) if axis == "y" else (z0 + h, cx, cy))
        tris.append((bot, p0, p1))
        tris.append((top, q0, q1))
    return tris


def _torus_tris(
    R: float,
    r: float,
    cx: float,
    cy: float,
    cz: float,
    n_major: int = 24,
    n_minor: int = 12,
    angle: float = math.pi / 2.0,
    a0: float = 0.0,
) -> list[tuple]:
    tris = []
    for i in range(n_major):
        t0 = a0 + angle * i / n_major
        t1 = a0 + angle * (i + 1) / n_major
        for j in range(n_minor):
            u0 = 2.0 * math.pi * j / n_minor
            u1 = 2.0 * math.pi * (j + 1) / n_minor

            def _pt(t: float, u: float) -> tuple[float, float, float]:
                return (
                    (R + r * math.cos(u)) * math.cos(t) + cx,
                    (R + r * math.cos(u)) * math.sin(t) + cy,
                    r * math.sin(u) + cz,
                )

            p00, p01, p10, p11 = _pt(t0, u0), _pt(t0, u1), _pt(t1, u0), _pt(t1, u1)
            tris.append((p00, p10, p11))
            tris.append((p00, p11, p01))
    return tris


def build_equipment_stl(path: Path, scale: int = 4) -> int:
    """Generate the deterministic 307-body industrial equipment stress STL."""
    tris: list[tuple] = []
    S = scale
    W, D, H, t = 800.0, 400.0, 600.0, 20.0
    beams = [
        (0, 0, 0, W, t, t),
        (0, D - t, 0, W, D, t),
        (0, 0, 0, t, D, t),
        (W - t, 0, 0, W, D, t),
        (0, 0, H - t, W, t, H),
        (0, D - t, H - t, W, D, H),
        (0, 0, H - t, t, D, H),
        (W - t, 0, H - t, W, D, H),
    ]
    for x0, y0, z0, x1, y1, z1 in beams:
        tris += _box_tris(x0, y0, z0, x1, y1, z1)
    for pi in range(6):
        px = 100.0 + pi * 110.0
        tris += _box_tris(px, 60, H, px + 80, D - 60, H + 10)
        for hx in range(4):
            for hy in range(3):
                tris += _cylinder_tris(6.0, 12.0, px + 16 + hx * 20, 90 + hy * 70, H, n=max(16, 4 * S))
    for pi in range(5):
        base_y = 80.0 + pi * 60.0
        tris += _cylinder_tris(15.0, 300.0, 60.0 + pi * 8, base_y, 0.0, n=max(24, 6 * S))
        tris += _torus_tris(
            60.0, 15.0, 60.0 + pi * 8, base_y + 60.0, 300.0, n_major=max(16, 4 * S), n_minor=max(10, 3 * S)
        )
        tris += _cylinder_tris(
            15.0, 150.0 + pi * 20, 120.0 + pi * 8, base_y + 60.0, 300.0, n=max(24, 6 * S), axis="x"
        )
        for fz in (300.0, 450.0 + pi * 20):
            tris += _cylinder_tris(24.0, 8.0, 120.0 + pi * 8, base_y + 60.0, fz, n=max(28, 8 * S))
            for k in range(8):
                a = 2.0 * math.pi * k / 8
                tris += _cylinder_tris(
                    3.0,
                    10.0,
                    120.0 + pi * 8 + 21 * math.cos(a),
                    base_y + 60.0 + 21 * math.sin(a),
                    fz,
                    n=max(10, 2 * S),
                )
    for hi in range(4):
        hx0 = 380.0 + hi * 100.0
        tris += _box_tris(hx0, 100, 0, hx0 + 90, 300, 350)
        tris += _cylinder_tris(40.0, 200.0, hx0 + 45, 200, 350, n=max(32, 8 * S))
        for k in range(12):
            a = 2.0 * math.pi * k / 12
            tris += _cylinder_tris(
                4.0, 14.0, hx0 + 45 + 30 * math.cos(a), 200 + 30 * math.sin(a), 540.0, n=max(10, 2 * S)
            )
    for bi in range(30):
        tris += _cylinder_tris(5.0, 25.0, 40.0 + bi * 25.0, 10.0, 0.0, n=max(12, 3 * S))
        tris += _cylinder_tris(8.0, 6.0, 40.0 + bi * 25.0, 10.0, 0.0, n=max(14, 4 * S))

    n = len(tris)
    with path.open("wb") as f:
        f.write(b"\0" * 80)
        f.write(struct.pack("<I", n))
        for a, b, c in tris:
            pa = np.asarray(a, dtype=np.float64)
            pb = np.asarray(b, dtype=np.float64)
            pc = np.asarray(c, dtype=np.float64)
            nrm = np.cross(pb - pa, pc - pa)
            ln = float(np.linalg.norm(nrm))
            nrm = nrm / ln if ln > 1e-12 else np.array([0.0, 0.0, 1.0])
            f.write(struct.pack("<3f", float(nrm[0]), float(nrm[1]), float(nrm[2])))
            for p in (pa, pb, pc):
                f.write(struct.pack("<3f", float(p[0]), float(p[1]), float(p[2])))
            f.write(struct.pack("<H", 0))
    return n


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark multi-body equipment assembly conversion.")
    parser.add_argument("--stl", type=Path, default=None, help="Optional existing STL path to benchmark.")
    parser.add_argument(
        "--scale",
        type=int,
        nargs="+",
        default=[2, 8],
        help="Refinement scales to generate when --stl is omitted (2=~17.3k tris, 8=~37.5k tris).",
    )
    parser.add_argument("--profile", action="store_true", help="Print top 25 cProfile cumtime lines.")
    args = parser.parse_args()

    with tempfile.TemporaryDirectory(prefix="mesh2step_asm_bench_") as td:
        tmp_dir = Path(td)
        targets: list[tuple[str, Path]] = []
        if args.stl is not None:
            targets.append((args.stl.name, args.stl))
        else:
            for sc in args.scale:
                stl_p = tmp_dir / f"equipment_scale{sc}.stl"
                n_tris = build_equipment_stl(stl_p, scale=sc)
                targets.append((f"equipment_scale{sc} ({n_tris} tris)", stl_p))

        for label, stl_p in targets:
            out_stp = tmp_dir / f"{stl_p.stem}.step"
            pr = cProfile.Profile() if args.profile else None
            t0 = time.perf_counter()
            if pr is not None:
                pr.enable()
            res = split_and_reconstruct_assembly(stl_p, out_stp)
            if pr is not None:
                pr.disable()
            elapsed = time.perf_counter() - t0
            print(
                f"[{label}] elapsed={elapsed:.3f}s | valid={res['assembly_valid']} "
                f"| bodies={res['num_bodies']} | solids={res['num_solids']} "
                f"| prototypes={res['unique_prototypes']} | reuse={res['reuse_ratio']*100:.2f}% "
                f"| vol={res['total_volume_mm3']:.2f} mm3 | step_bytes={out_stp.stat().st_size}"
            )
            if pr is not None:
                buf = io.StringIO()
                pstats.Stats(pr, stream=buf).sort_stats("cumtime").print_stats(25)
                print(buf.getvalue())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
