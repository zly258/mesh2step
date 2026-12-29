"""Gate tests: >8 sub-region splits need overwhelming absolute evidence.

Reference measurements (rms_threshold = 0.05 mm):
- capsule over-split: 19 fragments, orig 1.545 mm, new 0.035 mm -> reject
- flanged valve body: 13 true cylinders, orig 5.846 mm, new ~0 -> accept
"""

from mesh2step.geometry.complex_topology import _compound_split_acceptable

THR = 0.05


def _gate(**over):
    kw = dict(
        n_regions=13,
        n_analytic=13,
        analytic_area=100.0,
        total_area=100.0,
        orig_rms=5.846,
        new_rms=0.0,
        rms_threshold=THR,
    )
    kw.update(over)
    return _compound_split_acceptable(**kw)


def test_valve_like_large_split_accepted():
    assert _gate()


def test_capsule_like_over_split_rejected():
    assert not _gate(n_regions=19, n_analytic=19, orig_rms=1.545, new_rms=0.035)


def test_large_split_rejected_when_subfit_only_marginal():
    # Original fit is terrible but pieces do not fit well inside tolerance:
    # fragments of a smooth surface, not true analytic pieces.
    assert not _gate(orig_rms=5.0, new_rms=0.04)


def test_large_split_rejected_when_original_fit_not_catastrophic():
    assert not _gate(orig_rms=1.0, new_rms=0.0)


def test_large_split_rejected_when_freeform_area_significant():
    assert not _gate(analytic_area=90.0)


def test_split_above_hard_cap_rejected():
    assert not _gate(n_regions=25, n_analytic=25)


def test_small_split_keeps_historical_criteria():
    assert _gate(n_regions=3, n_analytic=3, orig_rms=1.545, new_rms=0.0)
    assert _gate(
        n_regions=8, n_analytic=7, analytic_area=86.0,
        orig_rms=0.4, new_rms=0.07,
    )
    assert not _gate(n_regions=8, n_analytic=7, analytic_area=80.0,
                     orig_rms=0.4, new_rms=0.07)
    assert not _gate(n_regions=3, n_analytic=3, orig_rms=0.4, new_rms=0.2)


def test_split_partition_never_drops_or_duplicates_source_faces():
    import numpy as np
    from mesh2step.geometry.complex_topology import _partition_covers_region
    source=np.array([11,22,33,44,55,66])
    assert _partition_covers_region(source, [np.array([44,11,22]),np.array([66,33,55])])
    assert not _partition_covers_region(source, [[11,22,33],[44,55]])
    assert not _partition_covers_region(source, [[11,22,33],[33,44,55]])
    assert not _partition_covers_region(source, [[11,22,33],[44,55,77]])
