"""Regression tests for v4.1.0 deviation evaluation optimizations.

Covers:
1. Closed-form vectorized analytic distance (Plane/Cylinder/Cone/Sphere/Torus, trimmed
   holes, edge/vertex-closest exterior points, solid interior points, degenerate axis/center)
   vs exact ``BRepExtrema_DistShapeShape`` (point-by-point tolerance <= 1e-5 mm).
2. Two-stage hybrid deviation evaluation on freeform B-Spline shapes vs exact
   ``BRepExtrema_DistShapeShape`` (eliminates chord-sagitta inflation without under-reporting).
3. Fallback paths (non-analytic faces, face-count cap, empty inputs, degenerate shapes).
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeVertex
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepPrimAPI import (
    BRepPrimAPI_MakeBox,
    BRepPrimAPI_MakeCone,
    BRepPrimAPI_MakeCylinder,
    BRepPrimAPI_MakeSphere,
    BRepPrimAPI_MakeTorus,
)
from OCP.GeomAPI import GeomAPI_PointsToBSplineSurface
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
try:
    from OCP.collections import Array2_gp_Pnt as TColgp_Array2OfPnt
except ImportError:
    from OCP.TColgp import TColgp_Array2OfPnt
from OCP.TopoDS import TopoDS_Shape

from mesh2step.geometry.analytic_distance import evaluate_analytic_brep_distances
from mesh2step.geometry.eval_sampling import robust_deviation_stats
from mesh2step.reconstructors.analytic_faces import evaluate_brep_deviation
from mesh2step.reconstructors.multi_body import fast_brep_deviation_kdtree


def _exact_brep_extrema_dists(shape: TopoDS_Shape, pts: np.ndarray) -> np.ndarray:
    ext = BRepExtrema_DistShapeShape()
    ext.LoadS2(shape)
    out = np.empty(len(pts), dtype=np.float64)
    for i, p in enumerate(pts):
        vtx = BRepBuilderAPI_MakeVertex(gp_Pnt(float(p[0]), float(p[1]), float(p[2]))).Vertex()
        ext.LoadS1(vtx)
        ext.Perform()
        assert ext.IsDone()
        out[i] = float(ext.Value())
    return out


def _make_bspline_wave_face(nx: int = 12, ny: int = 12, size: float = 40.0, amp: float = 2.5):
    """Build a smooth wavy B-Spline face on [-size/2, size/2]^2."""
    grid = TColgp_Array2OfPnt(1, nx, 1, ny)
    xs = np.linspace(-size / 2.0, size / 2.0, nx)
    ys = np.linspace(-size / 2.0, size / 2.0, ny)
    for ix, x in enumerate(xs, start=1):
        for iy, y in enumerate(ys, start=1):
            z = amp * math.sin(2.0 * math.pi * x / size) * math.cos(2.0 * math.pi * y / size)
            grid.SetValue(ix, iy, gp_Pnt(float(x), float(y), float(z)))
    surf = GeomAPI_PointsToBSplineSurface(grid).Surface()
    return BRepBuilderAPI_MakeFace(surf, 1e-6).Face()


class TestAnalyticClosedFormDistance:
    """Point-by-point equivalence (<= 1e-5 mm) between closed-form analytic engine and BRepExtrema."""

    def test_plane_box_and_holed_plate(self) -> None:
        """Plane + Cylinder trimmed by inner circular hole, including rim, hole-center, corner, and interior points."""
        plate = BRepPrimAPI_MakeBox(gp_Pnt(-20.0, -20.0, 0.0), gp_Pnt(20.0, 20.0, 10.0)).Solid()
        hole = BRepPrimAPI_MakeCylinder(
            gp_Ax2(gp_Pnt(0.0, 0.0, -1.0), gp_Dir(0.0, 0.0, 1.0)), 6.0, 12.0
        ).Solid()
        shape = BRepAlgoAPI_Cut(plate, hole).Shape()

        pts = np.array(
            [
                [15.0, 15.0, 10.0],       # on top planar face
                [15.0, 15.0, 12.5],       # above top planar face
                [0.0, 0.0, 5.0],          # on cylinder hole axis (degenerate r=0)
                [0.0, 0.0, 11.0],         # above hole center (outside trimmed plane, closest to rim!)
                [3.0, 0.0, 10.0],         # inside hole opening on top plane z=10
                [6.0, 0.0, 10.0],         # exactly on hole rim edge
                [25.0, 25.0, 15.0],       # outside corner vertex
                [25.0, 0.0, 15.0],        # outside sharp box edge
                [12.0, 12.0, 5.0],        # strictly inside solid (must match BRepExtrema == 0.0)
                [-20.0, -20.0, 0.0],      # exact box corner vertex
            ],
            dtype=np.float64,
        )

        fast_d = evaluate_analytic_brep_distances(shape, pts)
        assert fast_d is not None
        exact_d = _exact_brep_extrema_dists(shape, pts)
        np.testing.assert_allclose(fast_d, exact_d, atol=1e-5, rtol=0.0)

    def test_cone_frustum(self) -> None:
        """Frustum cone covering side wall, caps, apex-axis points, and exterior rim points."""
        ax = gp_Ax2(gp_Pnt(1.0, -2.0, 3.0), gp_Dir(0.0, 0.0, 1.0))
        cone = BRepPrimAPI_MakeCone(ax, 12.0, 4.0, 20.0).Solid()

        rng = np.random.default_rng(7)
        pts = np.vstack(
            [
                rng.uniform([-16.0, -18.0, -2.0], [18.0, 14.0, 28.0], size=(60, 3)),
                np.array(
                    [
                        [1.0, -2.0, 3.0],    # bottom center on axis
                        [1.0, -2.0, 13.0],   # interior on axis
                        [1.0, -2.0, 30.0],   # above top cap on axis (past apex)
                        [13.0, -2.0, 3.0],   # bottom rim
                        [5.0, -2.0, 23.0],   # top rim
                    ]
                ),
            ]
        )

        fast_d = evaluate_analytic_brep_distances(cone, pts)
        assert fast_d is not None
        exact_d = _exact_brep_extrema_dists(cone, pts)
        np.testing.assert_allclose(fast_d, exact_d, atol=1e-5, rtol=0.0)

    def test_sphere_and_trimmed_hemisphere(self) -> None:
        """Full sphere and trimmed hemisphere including center, poles, and exterior points."""
        sph = BRepPrimAPI_MakeSphere(gp_Pnt(2.0, -3.0, 1.0), 15.0).Solid()
        hemi_box = BRepPrimAPI_MakeBox(gp_Pnt(-30.0, -30.0, -30.0), gp_Pnt(30.0, 30.0, 1.0)).Solid()
        hemi = BRepAlgoAPI_Cut(sph, hemi_box).Shape()

        rng = np.random.default_rng(11)
        pts = np.vstack(
            [
                rng.uniform([-18.0, -22.0, -16.0], [22.0, 16.0, 20.0], size=(60, 3)),
                np.array(
                    [
                        [2.0, -3.0, 1.0],    # sphere center (rho=0)
                        [2.0, -3.0, 16.0],   # north pole
                        [2.0, -3.0, 20.0],   # above north pole
                        [2.0, -3.0, -10.0],  # below flat hemisphere base
                    ]
                ),
            ]
        )

        for shape in (sph, hemi):
            fast_d = evaluate_analytic_brep_distances(shape, pts)
            assert fast_d is not None
            exact_d = _exact_brep_extrema_dists(shape, pts)
            np.testing.assert_allclose(fast_d, exact_d, atol=1e-5, rtol=0.0)

    def test_full_and_partial_torus(self) -> None:
        """Full torus and 90-degree trimmed torus elbow including spine, major axis, and end caps."""
        ax = gp_Ax2(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 0.0, 1.0))
        tor_full = BRepPrimAPI_MakeTorus(ax, 25.0, 8.0).Solid()
        tor_90 = BRepPrimAPI_MakeTorus(ax, 25.0, 8.0, math.pi / 2.0).Solid()

        rng = np.random.default_rng(19)
        pts = np.vstack(
            [
                rng.uniform([-36.0, -36.0, -12.0], [36.0, 36.0, 12.0], size=(60, 3)),
                np.array(
                    [
                        [0.0, 0.0, 0.0],     # on major axis (r=0)
                        [25.0, 0.0, 0.0],    # on spine circle (rho_tube=0)
                        [33.0, 0.0, 0.0],    # outer equator on u=0 cap
                        [0.0, 33.0, 0.0],    # outer equator on u=pi/2 cap
                    ]
                ),
            ]
        )

        for shape in (tor_full, tor_90):
            fast_d = evaluate_analytic_brep_distances(shape, pts)
            assert fast_d is not None
            exact_d = _exact_brep_extrema_dists(shape, pts)
            np.testing.assert_allclose(fast_d, exact_d, atol=1e-5, rtol=0.0)

    def test_evaluate_brep_deviation_multi_hole_analytic_parity(self) -> None:
        """evaluate_brep_deviation on a 10-face holed block uses closed-form path and matches BRepExtrema."""
        block = BRepPrimAPI_MakeBox(gp_Pnt(-30.0, -20.0, 0.0), gp_Pnt(30.0, 20.0, 10.0)).Solid()
        shape: TopoDS_Shape = block
        for cx in (-18.0, -6.0, 6.0, 18.0):
            cyl = BRepPrimAPI_MakeCylinder(
                gp_Ax2(gp_Pnt(cx, 0.0, -1.0), gp_Dir(0.0, 0.0, 1.0)), 3.0, 12.0
            ).Solid()
            shape = BRepAlgoAPI_Cut(shape, cyl).Shape()

        rng = np.random.default_rng(23)
        pts = rng.uniform([-32.0, -22.0, -2.0], [32.0, 22.0, 12.0], size=(120, 3))
        exact_d = _exact_brep_extrema_dists(shape, pts)
        exact_stats = robust_deviation_stats(exact_d)

        stats = evaluate_brep_deviation(
            shape, pts, max_samples=200, fit_residuals=np.zeros(len(pts)), strict=False
        )
        assert isinstance(stats, dict)
        assert stats.get("eval_mode") == "analytic_exact"
        for key in ("rms_mm", "p95_mm", "p99_mm", "max_mm"):
            assert abs(stats[key] - exact_stats[key]) <= 1e-5


class TestHybridFreeformEvaluation:
    """Two-stage hybrid evaluation on B-Spline shapes eliminates chord sagitta without under-reporting."""

    def test_bspline_wave_hybrid_vs_strict_exact(self) -> None:
        face = _make_bspline_wave_face(nx=14, ny=14, size=40.0, amp=3.0)

        # Sample points directly on the analytical wave plus small controlled Z perturbation
        rng = np.random.default_rng(42)
        u_grid = np.linspace(-18.0, 18.0, 20)
        v_grid = np.linspace(-18.0, 18.0, 20)
        xx, yy = np.meshgrid(u_grid, v_grid)
        xx, yy = xx.ravel(), yy.ravel()
        zz = 3.0 * np.sin(2.0 * np.pi * xx / 40.0) * np.cos(2.0 * np.pi * yy / 40.0)
        zz += rng.uniform(-0.005, 0.005, size=zz.shape)
        pts = np.column_stack([xx, yy, zz])

        exact_d = _exact_brep_extrema_dists(face, pts)
        exact_stats = robust_deviation_stats(exact_d)

        # Coarse unrefined KDTree suffers noticeable chord-sagitta inflation
        raw_rms, raw_max, _ = fast_brep_deviation_kdtree(face, pts, linear_deflection=0.08, refine_tail=False)

        # Hybrid refined KDTree eliminates chord-sagitta inflation and matches exact stats closely
        hyb_rms, hyb_max, hyb_dists = fast_brep_deviation_kdtree(
            face, pts, linear_deflection=0.08, refine_tail=True, refine_top_k=32
        )
        assert hyb_dists.shape == (len(pts),)
        hyb_stats = robust_deviation_stats(hyb_dists)

        # Must dramatically reduce chord-sagitta inflation relative to raw KDTree
        assert hyb_max < raw_max
        assert hyb_rms < raw_rms
        # Must stay close to exact ground truth and never materially under-report
        assert hyb_max >= exact_stats["max_mm"] - 1e-4
        assert hyb_rms >= exact_stats["rms_mm"] - 1e-4
        assert abs(hyb_max - exact_stats["max_mm"]) <= 5e-3
        assert abs(hyb_rms - exact_stats["rms_mm"]) <= 5e-3
        assert abs(hyb_stats["p99_mm"] - exact_stats["p99_mm"]) <= 5e-3
        assert abs(hyb_stats["p95_mm"] - exact_stats["p95_mm"]) <= 5e-3

        # Through evaluate_brep_deviation API (backward-compatible dict & tuple returns)
        res_tuple = evaluate_brep_deviation(face, pts, max_samples=200)
        assert isinstance(res_tuple, tuple) and len(res_tuple) == 2
        res_dict = evaluate_brep_deviation(face, pts, max_samples=200, fit_residuals=np.zeros(len(pts)))
        assert isinstance(res_dict, dict)
        assert res_dict.get("eval_mode") == "hybrid_exact_tail"
        assert abs(res_dict["max_mm"] - exact_stats["max_mm"]) <= 5e-3

    def test_hybrid_eval_strictly_deterministic(self, monkeypatch) -> None:
        """Repeated calls (even under huge simulated wall-clock jumps) must be bit-for-bit identical."""
        import time

        face = _make_bspline_wave_face()
        rng = np.random.default_rng(2026)
        xs = rng.uniform(-24.0, 24.0, size=240)
        ys = rng.uniform(-24.0, 24.0, size=240)
        zs = 4.0 * np.sin(0.25 * xs) * np.cos(0.25 * ys) + rng.normal(0.0, 0.12, size=240)
        pts = np.column_stack([xs, ys, zs])

        ref_rms, ref_max, ref_dists = fast_brep_deviation_kdtree(
            face, pts, linear_deflection=0.10, refine_tail=True, refine_top_k=8
        )
        ref_stats = robust_deviation_stats(ref_dists)

        # Simulate arbitrary CPU load / wall-clock jumps via monkeypatched perf_counter
        clock = [0.0]

        def _jumping_clock() -> float:
            clock[0] += 10.0
            return clock[0]

        monkeypatch.setattr(time, "perf_counter", _jumping_clock)

        for _ in range(4):
            rms, mx, dists = fast_brep_deviation_kdtree(
                face, pts, linear_deflection=0.10, refine_tail=True, refine_top_k=8
            )
            stats = robust_deviation_stats(dists)
            assert rms == ref_rms
            assert mx == ref_max
            assert stats["p95_mm"] == ref_stats["p95_mm"]
            assert stats["p99_mm"] == ref_stats["p99_mm"]
            assert np.array_equal(dists, ref_dists)

    def test_hybrid_never_under_reports_on_organic_and_concave_bsplines(self) -> None:
        """Hybrid evaluation must satisfy hybrid >= exact - 1e-4 across concave/organic B-Splines."""
        from OCP.BRep import BRep_Builder
        from OCP.GeomAPI import GeomAPI_PointsToBSplineSurface
        from OCP.TopoDS import TopoDS_Compound

        def _make_organic_patch(z_fn, x0=-20.0, x1=20.0, y0=-20.0, y1=20.0, n=13):
            try:
                from OCP.collections import Array2_gp_Pnt as _Arr2
            except ImportError:
                from OCP.TColgp import TColgp_Array2OfPnt as _Arr2
            xs = np.linspace(x0, x1, n)
            ys = np.linspace(y0, y1, n)
            arr = _Arr2(1, n, 1, n)
            for i, x in enumerate(xs, start=1):
                for j, y in enumerate(ys, start=1):
                    arr.SetValue(i, j, gp_Pnt(float(x), float(y), float(z_fn(x, y))))
            surf = GeomAPI_PointsToBSplineSurface(arr, 3, 3).Surface()
            return BRepBuilderAPI_MakeFace(surf, 1e-6).Face()

        # Shape 1: High-curvature organic dome + concave valleys (prone to secant chord under-report)
        dome_fn = lambda x, y: (
            6.0 * np.exp(-(x * x + y * y) / 260.0)
            + 2.8 * np.sin(0.28 * x) * np.cos(0.28 * y)
            - 1.5 * np.cos(0.18 * (x + y))
        )
        dome_face = _make_organic_patch(dome_fn)

        # Shape 2: Saddle / hyperbolic paraboloid
        saddle_fn = lambda x, y: 0.018 * (x * x - y * y) + 1.8 * np.sin(0.22 * x)
        saddle_face = _make_organic_patch(saddle_fn)

        # Shape 3: Two-patch B-Spline compound with a seam at x=0
        p1 = _make_organic_patch(lambda x, y: 3.0 * np.sin(0.22 * x) * np.cos(0.20 * y), x0=-20.0, x1=0.0, n=9)
        p2 = _make_organic_patch(lambda x, y: 3.0 * np.sin(0.22 * x) * np.cos(0.20 * y), x0=0.0, x1=20.0, n=9)
        comp = TopoDS_Compound()
        builder = BRep_Builder()
        builder.MakeCompound(comp)
        builder.Add(comp, p1)
        builder.Add(comp, p2)

        rng = np.random.default_rng(77)
        cases = [
            ("organic_dome", dome_face, dome_fn),
            ("saddle", saddle_face, saddle_fn),
            ("two_patch_seam", comp, lambda x, y: 3.0 * np.sin(0.22 * x) * np.cos(0.20 * y)),
        ]
        for label, shp, fn in cases:
            xs = rng.uniform(-19.0, 19.0, size=220)
            ys = rng.uniform(-19.0, 19.0, size=220)
            # Sample on both sides of the surface (including concave valleys)
            zs = np.array([fn(x, y) for x, y in zip(xs, ys)]) + rng.uniform(-0.35, 0.35, size=220)
            pts = np.column_stack([xs, ys, zs])

            exact_d = _exact_brep_extrema_dists(shp, pts)
            ex = robust_deviation_stats(exact_d)

            hyb_rms, hyb_max, hyb_d = fast_brep_deviation_kdtree(
                shp, pts, linear_deflection=0.10, refine_tail=True, refine_top_k=8
            )
            hy = robust_deviation_stats(hyb_d)

            assert hyb_rms >= ex["rms_mm"] - 1e-4, f"{label}: RMS under-reported ({hyb_rms} < {ex['rms_mm']})"
            assert hy["p95_mm"] >= ex["p95_mm"] - 1e-4, f"{label}: P95 under-reported ({hy['p95_mm']} < {ex['p95_mm']})"
            assert hy["p99_mm"] >= ex["p99_mm"] - 1e-4, f"{label}: P99 under-reported ({hy['p99_mm']} < {ex['p99_mm']})"
            assert hyb_max >= ex["max_mm"] - 1e-4, f"{label}: Max under-reported ({hyb_max} < {ex['max_mm']})"
            # And must not suffer chord-sagitta max inflation
            assert hyb_max <= ex["max_mm"] + 5e-3, f"{label}: Max inflated ({hyb_max} vs {ex['max_mm']})"


class TestFallbackAndEdgeCases:
    """Non-analytic, high-face-count, and empty/null inputs cleanly fall back."""

    def test_non_analytic_returns_none(self) -> None:
        face = _make_bspline_wave_face()
        pts = np.array([[0.0, 0.0, 0.0], [5.0, 5.0, 1.0]], dtype=np.float64)
        assert evaluate_analytic_brep_distances(face, pts) is None

    def test_max_faces_cap_returns_none(self) -> None:
        box = BRepPrimAPI_MakeBox(10.0, 10.0, 10.0).Solid()
        pts = np.array([[0.0, 0.0, 0.0]], dtype=np.float64)
        assert evaluate_analytic_brep_distances(box, pts, max_faces=4) is None

    def test_empty_vertices_and_null_shape(self) -> None:
        box = BRepPrimAPI_MakeBox(10.0, 10.0, 10.0).Solid()
        empty = np.zeros((0, 3), dtype=np.float64)
        res = evaluate_analytic_brep_distances(box, empty)
        assert res is not None and len(res) == 0
        assert evaluate_analytic_brep_distances(TopoDS_Shape(), np.array([[1.0, 2.0, 3.0]])) is None
        assert evaluate_brep_deviation(box, empty) == (0.0, 0.0)
