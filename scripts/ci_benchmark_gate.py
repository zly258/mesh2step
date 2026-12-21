#!/usr/bin/env python3
"""CI benchmark regression gate.

Compares a freshly generated ``benchmark_results.csv`` (subset run) against the archived
baseline ``docs/benchmarks_extended.csv`` and fails when any tracked model regresses:

- conversion success flips from True to False
- ``is_solid`` flips from True to False
- ``brep_rms_mm`` worsens by more than 5 % (absolute tolerance 0.005 mm for near-zero baselines)
- ``elapsed_sec`` grows by more than 25 % (CI runners are slower than local hardware,
  so this is a loose ceiling rather than a tight budget)

Note: ``brep_max_mm`` is NOT gated here — v3.11 introduced hotspot residual sampling that
reports the true maximum (previously ``np.linspace`` subsampling systematically missed
localized spikes), so historical max baselines are under-reported by design.
Use ``--check-max`` for same-sampling-version strict comparisons.

Exit codes: 0 = pass, 1 = regression detected, 2 = missing inputs.
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

RMS_ABS_TOL_MM = 0.005
RMS_REL_TOL = 0.05
TIME_REL_TOL = 0.25
TIME_ABS_TOL_SEC = 0.10  # ignore sub-100ms scheduler jitter on tiny models


def load_rows(path: Path) -> dict[str, dict[str, str]]:
    with path.open("r", encoding="utf-8", newline="") as fh:
        return {row["model"]: row for row in csv.DictReader(fh)}


def _num(value: str | None) -> float | None:
    if value is None or value == "" or value.lower() == "none":
        return None
    try:
        return float(value)
    except ValueError:
        return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Benchmark regression gate")
    ap.add_argument("--results", required=True, help="Fresh benchmark_results.csv")
    ap.add_argument(
        "--baseline",
        default=str(Path(__file__).resolve().parent.parent / "docs" / "benchmarks_extended.csv"),
        help="Archived baseline CSV (default: docs/benchmarks_extended.csv)",
    )
    ap.add_argument(
        "--check-max",
        action="store_true",
        help="Also gate brep_max_mm (only valid when baseline used the same sampling version)",
    )
    args = ap.parse_args(argv)

    results_path = Path(args.results)
    baseline_path = Path(args.baseline)
    if not results_path.is_file():
        print(f"[GATE-FAIL] results not found: {results_path}")
        return 2
    if not baseline_path.is_file():
        print(f"[GATE-FAIL] baseline not found: {baseline_path}")
        return 2

    fresh = load_rows(results_path)
    base = load_rows(baseline_path)

    failures: list[str] = []
    checked = 0
    for model, base_row in base.items():
        fresh_row = fresh.get(model)
        if fresh_row is None:
            continue  # subset run: only compare models that were executed
        checked += 1

        for field, label in (("success", "success"), ("is_solid", "solid"), ("brep_valid", "valid")):
            if base_row.get(field, "").lower() == "true" and fresh_row.get(field, "").lower() != "true":
                failures.append(f"{model}: {label} regressed (baseline True, fresh {fresh_row.get(field)!r})")

        base_rms = _num(base_row.get("brep_rms_mm"))
        fresh_rms = _num(fresh_row.get("brep_rms_mm"))
        if base_rms is not None and fresh_rms is not None and base_rms >= 0:
            tol = max(RMS_ABS_TOL_MM, base_rms * RMS_REL_TOL)
            if fresh_rms > base_rms + tol:
                failures.append(
                    f"{model}: brep_rms_mm regressed {base_rms:.5f} -> {fresh_rms:.5f} (tol {tol:.5f})"
                )

        if args.check_max:
            base_max = _num(base_row.get("brep_max_mm"))
            fresh_max = _num(fresh_row.get("brep_max_mm"))
            if base_max is not None and fresh_max is not None and base_max >= 0:
                tol = max(RMS_ABS_TOL_MM, base_max * RMS_REL_TOL)
                if fresh_max > base_max + tol:
                    failures.append(
                        f"{model}: brep_max_mm regressed {base_max:.5f} -> {fresh_max:.5f} (tol {tol:.5f})"
                    )

        base_t = _num(base_row.get("elapsed_sec"))
        fresh_t = _num(fresh_row.get("elapsed_sec"))
        if base_t is not None and fresh_t is not None and base_t > 0:
            if fresh_t > base_t * (1 + TIME_REL_TOL) and (fresh_t - base_t) > TIME_ABS_TOL_SEC:
                failures.append(
                    f"{model}: elapsed_sec regressed {base_t:.3f}s -> {fresh_t:.3f}s (>{TIME_REL_TOL:.0%})"
                )

    print(f"[GATE] checked {checked} models against {baseline_path.name}")
    if failures:
        print(f"[GATE-FAIL] {len(failures)} regression(s):")
        for f in failures:
            print("  -", f)
        return 1
    print("[GATE-PASS] no regressions detected")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
