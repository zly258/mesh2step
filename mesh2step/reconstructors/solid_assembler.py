"""Per-component adaptive sewing, UnifySameDomain, closed-solid upgrade, and component assembler."""

from __future__ import annotations

import math
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Sequence

from OCP.Bnd import Bnd_Box
from OCP.BRep import BRep_Builder
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeSolid, BRepBuilderAPI_Sewing
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepLib import BRepLib
from OCP.GProp import GProp_GProps
from OCP.ShapeFix import ShapeFix_Face, ShapeFix_Shell, ShapeFix_Solid
from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
from OCP.TopAbs import (
    TopAbs_FACE as _TOPABS_FACE,
    TopAbs_SHELL as _TOPABS_SHELL,
    TopAbs_SOLID as _TOPABS_SOLID,
)
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import (
    TopoDS,
    TopoDS_Compound,
    TopoDS_Face,
    TopoDS_Shape,
    TopoDS_Shell,
    TopoDS_Solid,
)

from ..core.occ_compat import bbox_bounds, volume_properties


def _to_shell(sh: TopoDS_Shape) -> TopoDS_Shell:
    return TopoDS.Shell_s(sh) if hasattr(TopoDS, "Shell_s") else TopoDS.Shell(sh)


def _to_face(sh: TopoDS_Shape) -> TopoDS_Face:
    return TopoDS.Face_s(sh) if hasattr(TopoDS, "Face_s") else TopoDS.Face(sh)


def _to_solid(sh: TopoDS_Shape) -> TopoDS_Solid:
    return TopoDS.Solid_s(sh) if hasattr(TopoDS, "Solid_s") else TopoDS.Solid(sh)


def _estimate_faces_bbox_diag(comp_faces: list[TopoDS_Shape]) -> float:
    """Estimate component bounding-box diagonal safely in OCP 8.0 (never calls Bnd_Box.Get())."""
    if not comp_faces:
        return 0.0
    try:
        box = Bnd_Box()
        n = len(comp_faces)
        step = max(1, n // 64)
        for i in range(0, n, step):
            BRepBndLib.Add_s(comp_faces[i], box)
        if box.IsVoid():
            return 0.0
        xmin, ymin, zmin, xmax, ymax, zmax = bbox_bounds(box)
        dx, dy, dz = xmax - xmin, ymax - ymin, zmax - zmin
        diag = math.sqrt(dx * dx + dy * dy + dz * dz)
        return diag if math.isfinite(diag) else 0.0
    except Exception:
        return 0.0


def _build_tolerance_ladder(sewing_tol: float, bbox_diag: float, num_faces: int) -> list[float]:
    """Build an ascending, scale-aware sewing tolerance ladder.

    Starts tight for crisp mechanical analytic parts, and escalates for multi-patch
    B-Spline organic surfaces or slightly gapped boundaries.
    """
    base = max(float(sewing_tol), 1e-4)
    if bbox_diag > 1e-6:
        max_tol = max(base, min(1.0, bbox_diag * 0.02))
    else:
        max_tol = max(base, 0.5)

    if num_faces > 250:
        # Limit escalation steps on large face-count components to prevent slowdowns
        raw = [base, max(base * 4.0, 0.2)]
    else:
        raw = [
            base,
            max(base * 2.0, 0.08),
            max(base * 5.0, 0.2),
            max(base * 12.0, 0.5),
        ]

    ladder: list[float] = []
    for t in raw:
        tc = min(t, max_tol)
        if not ladder or tc > ladder[-1] * 1.15:
            ladder.append(tc)
    return ladder


def _orient_and_validate_solid(solid: TopoDS_Solid) -> TopoDS_Solid | None:
    """Orient a candidate TopoDS_Solid outward, repair with ShapeFix_Solid if needed, and verify validity."""
    try:
        if hasattr(BRepLib, "OrientClosedSolid_s"):
            BRepLib.OrientClosedSolid_s(solid)
    except Exception:
        pass

    try:
        if BRepCheck_Analyzer(solid).IsValid():
            props = GProp_GProps()
            volume_properties(solid, props)
            if float(props.Mass()) < 0.0:
                solid.Reverse()
                if not BRepCheck_Analyzer(solid).IsValid():
                    solid.Reverse()
            return solid
    except Exception:
        pass

    # Fallback repair via ShapeFix_Solid
    try:
        sfs = ShapeFix_Solid(solid)
        sfs.Perform()
        fixed = sfs.Solid()
        if fixed is not None and not fixed.IsNull():
            fixed_sol = _to_solid(fixed)
            if hasattr(BRepLib, "OrientClosedSolid_s"):
                try:
                    BRepLib.OrientClosedSolid_s(fixed_sol)
                except Exception:
                    pass
            if BRepCheck_Analyzer(fixed_sol).IsValid():
                props = GProp_GProps()
                volume_properties(fixed_sol, props)
                if float(props.Mass()) < 0.0:
                    fixed_sol.Reverse()
                    if not BRepCheck_Analyzer(fixed_sol).IsValid():
                        fixed_sol.Reverse()
                return fixed_sol
    except Exception:
        pass
    return None


def _promote_shell_to_solid(sh: TopoDS_Shell) -> TopoDS_Solid | None:
    """Attempt to promote a closed (or repairable-to-closed) TopoDS_Shell into a valid TopoDS_Solid."""
    candidate_shell = sh
    if not candidate_shell.Closed():
        # Try ShapeFix_Shell in case face orientations prevented closure recognition
        try:
            sfsh = ShapeFix_Shell(candidate_shell)
            sfsh.FixFaceOrientation(candidate_shell)
            sfsh.Perform()
            repaired = sfsh.Shell()
            if repaired is not None and not repaired.IsNull() and repaired.Closed():
                candidate_shell = repaired
        except Exception:
            pass

    if not candidate_shell.Closed():
        return None

    try:
        ms = BRepBuilderAPI_MakeSolid(candidate_shell)
        if ms.IsDone():
            valid_sol = _orient_and_validate_solid(ms.Solid())
            if valid_sol is not None:
                return valid_sol
    except Exception:
        pass
    return None


def _try_promote_to_solid_or_shell(shape: TopoDS_Shape) -> tuple[TopoDS_Shape | None, int]:
    """Promote sewed shape to Solid(s) or valid Shell(s), returning (shape, quality_tier).

    quality_tier:
      3 = All shells promoted to valid closed TopoDS_Solid with zero free faces
      2 = Compound containing at least one valid closed TopoDS_Solid (with remaining shells/faces)
      1 = Valid Shell(s) / faces only (no closed solid yet)
      0 = Invalid / empty
    """
    shells: list[TopoDS_Shell] = []
    exp = TopExp_Explorer(shape, _TOPABS_SHELL)
    while exp.More():
        shells.append(_to_shell(exp.Current()))
        exp.Next()

    free_faces: list[TopoDS_Shape] = []
    f_exp = TopExp_Explorer(shape, _TOPABS_FACE, _TOPABS_SHELL)
    while f_exp.More():
        free_faces.append(f_exp.Current())
        f_exp.Next()

    if len(shells) == 1 and not free_faces:
        sh = shells[0]
        solid = _promote_shell_to_solid(sh)
        if solid is not None:
            return solid, 3
        if BRepCheck_Analyzer(sh).IsValid():
            return sh, 1
        return None, 0

    if len(shells) >= 1:
        builder = BRep_Builder()
        comp = TopoDS_Compound()
        builder.MakeCompound(comp)
        kept = 0
        n_solids = 0
        for sh in shells:
            solid = _promote_shell_to_solid(sh)
            if solid is not None:
                builder.Add(comp, solid)
                kept += 1
                n_solids += 1
                continue
            if BRepCheck_Analyzer(sh).IsValid():
                builder.Add(comp, sh)
                kept += 1
        # Preserve any valid free faces (e.g. standalone sphere/torus) not absorbed into a shell
        n_valid_free = 0
        for fc in free_faces:
            if BRepCheck_Analyzer(fc).IsValid():
                builder.Add(comp, fc)
                kept += 1
                n_valid_free += 1
        if kept > 0:
            if n_solids == len(shells) and n_valid_free == 0:
                return comp, 3
            if n_solids > 0:
                return comp, 2
            return comp, 1
    return None, 0


def _try_single_face_solid(face_shape: TopoDS_Shape) -> TopoDS_Shape | None:
    """Promote a single closed analytic face (e.g. full Sphere or Torus) into a valid TopoDS_Solid."""
    face = face_shape
    if not BRepCheck_Analyzer(face).IsValid():
        try:
            sff = ShapeFix_Face(_to_face(face))
            sff.FixOrientation()
            sff.Perform()
            ff = sff.Face()
            if BRepCheck_Analyzer(ff).IsValid():
                face = ff
            else:
                return None
        except Exception:
            return None

    try:
        builder = BRep_Builder()
        sh = TopoDS_Shell()
        builder.MakeShell(sh)
        builder.Add(sh, face)
        ms = BRepBuilderAPI_MakeSolid(sh)
        if ms.IsDone():
            sol = _orient_and_validate_solid(ms.Solid())
            if sol is not None:
                props = GProp_GProps()
                volume_properties(sol, props)
                if float(props.Mass()) > 1e-9:
                    return sol
        if BRepCheck_Analyzer(sh).IsValid():
            return sh
    except Exception:
        pass
    return face


def _assemble_single_component(
    comp_faces: list[TopoDS_Shape],
    sewing_tol: float = 0.05,
    max_sew_faces: int = 600,
    timeout_sec: float = 30.0,
) -> TopoDS_Shape:
    """Assemble one physical component's faces into closed Solid(s) or clean sewed Shell(s).

    Uses an adaptive tolerance ladder with closed-solid promotion and wall-clock / face-count
    guards so both crisp mechanical parts and multi-patch B-Spline organic surfaces assemble
    reliably without hanging.
    """
    builder = BRep_Builder()
    n_faces = len(comp_faces)
    if n_faces == 0:
        empty = TopoDS_Compound()
        builder.MakeCompound(empty)
        return empty

    if n_faces == 1:
        single = _try_single_face_solid(comp_faces[0])
        if single is not None:
            return single

    t_start = time.perf_counter()
    deadline = t_start + max(float(timeout_sec), 1.0)

    best_shape: TopoDS_Shape | None = None
    best_tier = 0

    if 2 <= n_faces <= max_sew_faces:
        diag = _estimate_faces_bbox_diag(comp_faces)
        tol_ladder = _build_tolerance_ladder(sewing_tol, diag, n_faces)

        for step_idx, tol in enumerate(tol_ladder):
            if step_idx > 0 and time.perf_counter() >= deadline:
                break
            try:
                sew = BRepBuilderAPI_Sewing(tol)
                sew.SetNonManifoldMode(False)
                sew.SetMaxTolerance(max(tol * 2.0, tol + 1e-3))
                for f in comp_faces:
                    sew.Add(f)
                sew.Perform()
                sewed = sew.SewedShape()
                if sewed is None or sewed.IsNull():
                    continue

                promoted_sewed, tier_sewed = _try_promote_to_solid_or_shell(sewed)
                candidate_shape = promoted_sewed
                candidate_tier = tier_sewed

                # Only run UnifySameDomain on moderate face counts when time budget allows,
                # and never allow it to downgrade a valid closed Solid into an open Shell.
                if n_faces <= 80 and time.perf_counter() < deadline:
                    try:
                        unify = ShapeUpgrade_UnifySameDomain(sewed, True, True, False)
                        unify.Build()
                        unified = unify.Shape()
                        if unified is not None and not unified.IsNull() and BRepCheck_Analyzer(unified).IsValid():
                            promoted_u, tier_u = _try_promote_to_solid_or_shell(unified)
                            if promoted_u is not None and tier_u >= candidate_tier:
                                candidate_shape = promoted_u
                                candidate_tier = tier_u
                    except Exception:
                        pass

                if candidate_shape is not None and candidate_tier > best_tier:
                    best_shape = candidate_shape
                    best_tier = candidate_tier
                    if best_tier >= 3:
                        return best_shape
            except Exception:
                continue

        if best_shape is not None:
            return best_shape

    # Fallback for huge face-count components (> max_sew_faces) or unsewable faces
    shell = TopoDS_Shell()
    builder.MakeShell(shell)
    kept = 0
    fast_skip_check = n_faces > max_sew_faces
    for f in comp_faces:
        if fast_skip_check or time.perf_counter() >= deadline:
            if f is not None and not f.IsNull():
                builder.Add(shell, f)
                kept += 1
            continue
        if BRepCheck_Analyzer(f).IsValid():
            builder.Add(shell, f)
            kept += 1
        else:
            try:
                sff = ShapeFix_Face(_to_face(f))
                sff.FixOrientation()
                sff.Perform()
                ff = sff.Face()
                if BRepCheck_Analyzer(ff).IsValid():
                    builder.Add(shell, ff)
                    kept += 1
            except Exception:
                pass
    if kept > 0:
        if fast_skip_check or time.perf_counter() >= deadline or BRepCheck_Analyzer(shell).IsValid():
            return shell

    comp_fb = TopoDS_Compound()
    builder.MakeCompound(comp_fb)
    for f in comp_faces:
        if f is not None and not f.IsNull():
            if fast_skip_check or BRepCheck_Analyzer(f).IsValid():
                builder.Add(comp_fb, f)
    return comp_fb


def assemble_components_detailed(
    component_groups: Sequence[list[TopoDS_Shape]],
    sewing_tol: float = 0.05,
    max_workers: int = 1,
    max_sew_faces: int = 600,
    timeout_sec: float = 30.0,
) -> list[TopoDS_Shape]:
    """Assemble physical component groups into a list of TopoDS_Shape."""
    non_empty = [g for g in component_groups if g]
    if not non_empty:
        return []

    if len(non_empty) >= 8 and max_workers > 1:
        with ThreadPoolExecutor(max_workers=min(max_workers, len(non_empty))) as ex:
            return list(
                ex.map(
                    lambda g: _assemble_single_component(
                        g,
                        sewing_tol=sewing_tol,
                        max_sew_faces=max_sew_faces,
                        timeout_sec=timeout_sec,
                    ),
                    non_empty,
                )
            )
    return [
        _assemble_single_component(
            g,
            sewing_tol=sewing_tol,
            max_sew_faces=max_sew_faces,
            timeout_sec=timeout_sec,
        )
        for g in non_empty
    ]


def assemble_components_parallel(
    component_groups: Sequence[list[TopoDS_Shape]],
    sewing_tol: float = 0.05,
    max_workers: int = 1,
    max_sew_faces: int = 600,
    timeout_sec: float = 30.0,
) -> TopoDS_Compound:
    """Assemble physical component groups into a structured TopoDS_Compound."""
    builder = BRep_Builder()
    comp = TopoDS_Compound()
    builder.MakeCompound(comp)

    assembled = assemble_components_detailed(
        component_groups,
        sewing_tol=sewing_tol,
        max_workers=max_workers,
        max_sew_faces=max_sew_faces,
        timeout_sec=timeout_sec,
    )
    for item in assembled:
        builder.Add(comp, item)
    return comp
