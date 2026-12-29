"""Regression: keyway/flat-milled rims must not be inflated into full circles/cylinders.

A bore rim interrupted by a keyway slot (or an outer rim interrupted by a
milled flat) used to pass the outlier-tolerant circle check and the fixed
45-degree full-revolution check, erasing the notch and leaving the shell
unsewable (9 free edges, no closed solid) on precision_coupling,
toothed_gear_with_bores and centrifugal_impeller showcase models.
"""

from __future__ import annotations

import numpy as np

from mesh2step.reconstructors.analytic_faces import _fit_2d_circle_check, _is_full_revolution


def _circle_pts(r: float = 22.0, n: int = 78) -> np.ndarray:
    ang = np.linspace(0.0, 2.0 * np.pi, n, endpoint=False)
    return np.column_stack([r * np.cos(ang), r * np.sin(ang)])


def test_plain_circle_still_detected():
    ok, _c, r = _fit_2d_circle_check(_circle_pts(), tol=0.08)
    assert ok and abs(r - 22.0) < 0.01


def test_circle_with_single_spike_still_detected():
    pts = _circle_pts()
    pts[10] *= 1.05  # isolated scan spike
    ok, _c, _r = _fit_2d_circle_check(pts, tol=0.08)
    assert ok


def test_flat_milled_rim_not_a_circle():
    # Rim with a milled flat: chord points replace the arc near angle 0.
    pts = _circle_pts()
    keep = pts[:, 0] < 21.9
    chord = np.array([[22.0, 4.0], [22.0, 0.0], [22.0, -4.0]])
    pts = np.vstack([pts[keep], chord])
    ok, _c, _r = _fit_2d_circle_check(pts, tol=0.08)
    assert not ok


def test_keyway_notch_rim_not_a_circle():
    pts = _circle_pts(r=16.0, n=72)
    keep = ~((pts[:, 0] > 15.4) & (np.abs(pts[:, 1]) < 4.2))
    notch = np.array(
        [[15.49, 4.0], [19.0, 4.0], [19.0, -4.0], [15.49, -4.0]], dtype=np.float64
    )
    pts = np.vstack([pts[keep], notch])
    ok, _c, _r = _fit_2d_circle_check(pts, tol=0.08)
    assert not ok


def test_full_revolution_fine_tessellation():
    gaps = np.full(78, 2.0 * np.pi / 78)
    assert _is_full_revolution(gaps)


def test_full_revolution_coarse_tessellation():
    gaps = np.full(12, 2.0 * np.pi / 12)
    assert _is_full_revolution(gaps)


def test_keyway_gap_not_full_revolution():
    # Fine tessellation (~4.6 deg steps) with a ~29 deg keyway interruption.
    gaps = np.concatenate([np.full(72, np.deg2rad(4.6)), [np.deg2rad(29.0)]])
    assert not _is_full_revolution(gaps)


def test_thin_open_annulus_is_not_a_closed_circle_or_ellipse():
    from mesh2step.geometry.complex_topology import fit_2d_ellipse_check
    ang=np.linspace(.035,2*np.pi-.035,360)
    outer=np.c_[.755*np.cos(ang),.755*np.sin(ang)]
    inner=np.c_[.745*np.cos(ang[::-1]),.745*np.sin(ang[::-1])]
    loop=np.vstack((outer,inner))
    assert not _fit_2d_circle_check(loop)[0]
    assert not fit_2d_ellipse_check(loop*np.array([1.4,1.0]))[0]
