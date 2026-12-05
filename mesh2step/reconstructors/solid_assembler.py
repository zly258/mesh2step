"""Per-component local sewing, UnifySameDomain, closed-solid upgrade, and component assembler."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Sequence

from OCP.BRep import BRep_Builder
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeSolid, BRepBuilderAPI_Sewing
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.ShapeFix import ShapeFix_Face
from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
from OCP.TopAbs import TopAbs_FACE as _TOPABS_FACE, TopAbs_SHELL as _TOPABS_SHELL
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Compound, TopoDS_Shape, TopoDS_Shell


def _to_shell(sh: TopoDS_Shape) -> TopoDS_Shell:
    return TopoDS.Shell_s(sh) if hasattr(TopoDS, "Shell_s") else TopoDS.Shell(sh)


def _try_promote_to_solid_or_shell(shape: TopoDS_Shape) -> TopoDS_Shape | None:
    """If shape contains a single closed valid shell, promote to TopoDS_Solid; else return valid shell."""
    shells: list[TopoDS_Shell] = []
    exp = TopExp_Explorer(shape, _TOPABS_SHELL)
    while exp.More():
        shells.append(_to_shell(exp.Current()))
        exp.Next()

    free_faces_check = TopExp_Explorer(shape, _TOPABS_FACE, _TOPABS_SHELL)
    has_free = free_faces_check.More()
    if len(shells) == 1 and not has_free:
        sh = shells[0]
        if sh.Closed():
            try:
                ms = BRepBuilderAPI_MakeSolid(sh)
                if ms.IsDone():
                    solid = ms.Solid()
                    if BRepCheck_Analyzer(solid).IsValid():
                        return solid
            except Exception:
                pass
        if BRepCheck_Analyzer(sh).IsValid():
            return sh
    elif len(shells) >= 1:
        # Multi-shell sewed result: promote any closed shells to solids and keep valid shells
        builder = BRep_Builder()
        comp = TopoDS_Compound()
        builder.MakeCompound(comp)
        kept = 0
        for sh in shells:
            if sh.Closed():
                try:
                    ms = BRepBuilderAPI_MakeSolid(sh)
                    if ms.IsDone():
                        sol = ms.Solid()
                        if BRepCheck_Analyzer(sol).IsValid():
                            builder.Add(comp, sol)
                            kept += 1
                            continue
                except Exception:
                    pass
            if BRepCheck_Analyzer(sh).IsValid():
                builder.Add(comp, sh)
                kept += 1
        # Preserve any valid free faces (e.g. standalone sphere/torus) not absorbed into a shell
        f_exp = TopExp_Explorer(shape, _TOPABS_FACE, _TOPABS_SHELL)
        while f_exp.More():
            fc = f_exp.Current()
            if BRepCheck_Analyzer(fc).IsValid():
                builder.Add(comp, fc)
                kept += 1
            f_exp.Next()
        if kept > 0:
            return comp
    return None


def _assemble_single_component(
    comp_faces: list[TopoDS_Shape],
    sewing_tol: float = 0.05,
    max_sew_faces: int = 600,
) -> TopoDS_Shape:
    """Assemble one physical component's faces into closed Solid(s) or clean sewed Shell(s)."""
    builder = BRep_Builder()
    if 2 <= len(comp_faces) <= max_sew_faces:
        try:
            sew = BRepBuilderAPI_Sewing(max(sewing_tol, 0.08))
            sew.SetNonManifoldMode(False)
            for f in comp_faces:
                sew.Add(f)
            sew.Perform()
            sewed = sew.SewedShape()

            candidate = sewed
            if len(comp_faces) <= 100:
                try:
                    unify = ShapeUpgrade_UnifySameDomain(sewed, True, True, False)
                    unify.Build()
                    unified = unify.Shape()
                    if BRepCheck_Analyzer(unified).IsValid():
                        candidate = unified
                except Exception:
                    candidate = sewed

            promoted = _try_promote_to_solid_or_shell(candidate)
            if promoted is not None:
                return promoted
            if candidate is not sewed:
                promoted_fallback = _try_promote_to_solid_or_shell(sewed)
                if promoted_fallback is not None:
                    return promoted_fallback
        except Exception:
            pass

    shell = TopoDS_Shell()
    builder.MakeShell(shell)
    kept = 0
    for f in comp_faces:
        if BRepCheck_Analyzer(f).IsValid():
            builder.Add(shell, f)
            kept += 1
        else:
            try:
                sff = ShapeFix_Face(f)
                sff.FixOrientation()
                sff.Perform()
                ff = sff.Face()
                if BRepCheck_Analyzer(ff).IsValid():
                    builder.Add(shell, ff)
                    kept += 1
            except Exception:
                pass
    if kept > 0 and BRepCheck_Analyzer(shell).IsValid():
        return shell
    comp_fb = TopoDS_Compound()
    builder.MakeCompound(comp_fb)
    for f in comp_faces:
        if BRepCheck_Analyzer(f).IsValid():
            builder.Add(comp_fb, f)
    return comp_fb


def assemble_components_detailed(
    component_groups: Sequence[list[TopoDS_Shape]],
    sewing_tol: float = 0.05,
    max_workers: int = 1,
) -> list[TopoDS_Shape]:
    """Assemble physical component groups into a list of TopoDS_Shape."""
    non_empty = [g for g in component_groups if g]
    if not non_empty:
        return []

    if len(non_empty) >= 8 and max_workers > 1:
        with ThreadPoolExecutor(max_workers=min(max_workers, len(non_empty))) as ex:
            return list(ex.map(lambda g: _assemble_single_component(g, sewing_tol), non_empty))
    return [_assemble_single_component(g, sewing_tol) for g in non_empty]


def assemble_components_parallel(
    component_groups: Sequence[list[TopoDS_Shape]],
    sewing_tol: float = 0.05,
    max_workers: int = 1,
) -> TopoDS_Compound:
    """Assemble physical component groups into a structured TopoDS_Compound."""
    builder = BRep_Builder()
    comp = TopoDS_Compound()
    builder.MakeCompound(comp)

    assembled = assemble_components_detailed(
        component_groups,
        sewing_tol=sewing_tol,
        max_workers=max_workers,
    )
    for item in assembled:
        builder.Add(comp, item)
    return comp
