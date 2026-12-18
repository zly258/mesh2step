#!/usr/bin/env python3
"""Mesh2STEP 自动化综合验收脚本 (scripts/verify_all.py).

零外部数据依赖，可重复运行，覆盖 5 大质量保障维度并在结束时输出清晰汇总表：
  1. 编译与依赖规范检查 (compileall / 零顶层 vtk 导入 / spec AST / 零 Bnd_Box.Get())
  2. 多类三维几何逆向端到端实测 (8 类现场生成模型，检查 brep_valid / is_solid / 面数 / 曲面类型 / RMS / 耗时)
  3. 极端网格稳定性与沙箱隔离测试 (退化零面积面 / 孤立噪点 / 超小网格 / safe_reconstruct_to_step 子进程隔离与崩溃兜底)
  4. VTK 3D 渲染管线与 UI 静态完整性检查 (vtk 9.6.2 实际管线 + Layer-1 XYZ 同步 + MainWindow/BatchConvertDialog/VtkMeshViewport3D AST 检查)
  5. 开源发布规范检查 (LICENSE GPL v3 / .gitignore / README.md / CHANGELOG.md / pyproject.toml / package.ps1 / Git 仓库状态)

退出码：全部通过返回 0，任意检查失败返回 1。
"""

from __future__ import annotations

import argparse
import ast
import compileall
import dataclasses
import json
import subprocess
import sys
import tempfile
import time
import tomllib
import unicodedata
from pathlib import Path
from typing import Any


# ---------------------------------------------------------------------------
# 数据结构与终端表格排版
# ---------------------------------------------------------------------------

@dataclasses.dataclass
class CheckResult:
    dimension: str
    name: str
    status: str  # "PASS" | "FAIL"
    elapsed_sec: float
    detail: str


@dataclasses.dataclass
class GeometryModelResult:
    name: str
    passed: bool
    brep_valid: bool
    is_solid: bool
    num_faces: int
    analytic_faces: int
    bspline_faces: int
    other_faces: int
    brep_rms_mm: float
    elapsed_sec: float
    note: str = ""


def _display_width(text: str) -> int:
    w = 0
    for ch in text:
        eaw = unicodedata.east_asian_width(ch)
        w += 2 if eaw in ("W", "F") else 1
    return w


def _pad_cjk(text: str, width: int, align: str = "left") -> str:
    cur = _display_width(text)
    pad = max(0, width - cur)
    if align == "right":
        return " " * pad + text
    if align == "center":
        left = pad // 2
        return " " * left + text + " " * (pad - left)
    return text + " " * pad


def _resolve_project_root(explicit_root: str | None) -> Path:
    if explicit_root:
        return Path(explicit_root).resolve()
    script_dir = Path(__file__).resolve().parent
    if (script_dir.parent / "mesh2step").is_dir():
        return script_dir.parent
    if (Path.cwd() / "mesh2step").is_dir():
        return Path.cwd().resolve()
    return script_dir.parent


# ---------------------------------------------------------------------------
# 维度 1：编译与依赖规范检查
# ---------------------------------------------------------------------------

def _check_compileall(project_root: Path) -> CheckResult:
    t0 = time.perf_counter()
    target_dirs = [d for d in (project_root / "mesh2step", project_root / "tests", project_root / "scripts") if d.is_dir()]
    failed_dirs: list[str] = []
    py_count = 0
    for d in target_dirs:
        py_count += sum(1 for p in d.rglob("*.py") if "__pycache__" not in p.parts)
        ok = compileall.compile_dir(str(d), quiet=2, force=False)
        if not ok:
            failed_dirs.append(d.name)
    elapsed = time.perf_counter() - t0
    if failed_dirs:
        return CheckResult("1. 编译与依赖规范", "1.1 compileall 全量编译", "FAIL", elapsed, f"编译失败目录: {', '.join(failed_dirs)}")
    return CheckResult("1. 编译与依赖规范", "1.1 compileall 全量编译", "PASS", elapsed, f"全部 {py_count} 个 .py 文件编译通过")


def _check_no_top_level_vtk_import(project_root: Path) -> CheckResult:
    t0 = time.perf_counter()
    violations: list[str] = []
    scanned = 0
    for sub in ("mesh2step", "scripts"):
        base = project_root / sub
        if not base.is_dir():
            continue
        for fp in sorted(base.rglob("*.py")):
            if "__pycache__" in fp.parts:
                continue
            scanned += 1
            try:
                tree = ast.parse(fp.read_text(encoding="utf-8"), filename=str(fp))
            except SyntaxError as exc:
                violations.append(f"{fp.relative_to(project_root)}: SyntaxError({exc})")
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name == "vtk" or alias.name.startswith("vtk."):
                            violations.append(f"{fp.relative_to(project_root)}:{node.lineno} import {alias.name}")
                elif isinstance(node, ast.ImportFrom):
                    mod = node.module or ""
                    if node.level == 0 and (mod == "vtk" or mod.startswith("vtk.")):
                        violations.append(f"{fp.relative_to(project_root)}:{node.lineno} from {mod} import ...")
    elapsed = time.perf_counter() - t0
    if violations:
        return CheckResult(
            "1. 编译与依赖规范",
            "1.2 零顶层 import/from vtk 检查",
            "FAIL",
            elapsed,
            f"发现 {len(violations)} 处违规: {violations[0]}",
        )
    return CheckResult(
        "1. 编译与依赖规范",
        "1.2 零顶层 import/from vtk 检查",
        "PASS",
        elapsed,
        f"扫描 {scanned} 个文件，0 处顶层 vtk 导入（仅使用 vtkmodules.*）",
    )


def _check_spec_ast(project_root: Path) -> CheckResult:
    t0 = time.perf_counter()
    spec_path = project_root / "packaging" / "mesh2step.spec"
    if not spec_path.is_file():
        return CheckResult("1. 编译与依赖规范", "1.3 packaging/mesh2step.spec AST 检查", "FAIL", time.perf_counter() - t0, "未找到 packaging/mesh2step.spec")
    try:
        src = spec_path.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=str(spec_path))
    except SyntaxError as exc:
        return CheckResult("1. 编译与依赖规范", "1.3 packaging/mesh2step.spec AST 检查", "FAIL", time.perf_counter() - t0, f"AST 语法错误: {exc}")

    assigned_names: set[str] = set()
    excludes_vals: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    assigned_names.add(t.id)
                    if t.id == "excludes" and isinstance(node.value, (ast.List, ast.Tuple)):
                        for elt in node.value.elts:
                            if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                                excludes_vals.add(elt.value)

    missing_items: list[str] = []
    if "VTK_LEAN_HIDDENIMPORTS" not in assigned_names:
        missing_items.append("VTK_LEAN_HIDDENIMPORTS")
    if "vtk" not in excludes_vals:
        missing_items.append("excludes['vtk']")
    if "vtkmodules.all" not in excludes_vals:
        missing_items.append("excludes['vtkmodules.all']")
    if "a" not in assigned_names:
        missing_items.append("Analysis(a)")

    elapsed = time.perf_counter() - t0
    if missing_items:
        return CheckResult(
            "1. 编译与依赖规范",
            "1.3 packaging/mesh2step.spec AST 检查",
            "FAIL",
            elapsed,
            f"缺少关键配置: {', '.join(missing_items)}",
        )
    return CheckResult(
        "1. 编译与依赖规范",
        "1.3 packaging/mesh2step.spec AST 检查",
        "PASS",
        elapsed,
        f"AST 合法，已排除 vtk/vtkmodules.all，共 {len(excludes_vals)} 项排除规则",
    )


def _check_no_bnd_box_get(project_root: Path) -> CheckResult:
    t0 = time.perf_counter()
    mesh2step_dir = project_root / "mesh2step"
    occ_compat_path = (mesh2step_dir / "core" / "occ_compat.py").resolve()
    violations: list[str] = []
    scanned = 0

    for fp in sorted(mesh2step_dir.rglob("*.py")):
        if "__pycache__" in fp.parts:
            continue
        scanned += 1
        if fp.resolve() == occ_compat_path:
            continue
        src = fp.read_text(encoding="utf-8")
        try:
            tree = ast.parse(src, filename=str(fp))
        except SyntaxError as exc:
            violations.append(f"{fp.relative_to(project_root)}: SyntaxError({exc})")
            continue

        bnd_vars: set[str] = set()
        uses_bnd_box = "Bnd_Box" in src
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
                fn = node.value.func
                if (isinstance(fn, ast.Name) and fn.id == "Bnd_Box") or (isinstance(fn, ast.Attribute) and fn.attr == "Bnd_Box"):
                    for t in node.targets:
                        if isinstance(t, ast.Name):
                            bnd_vars.add(t.id)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "Get":
                recv = node.func.value
                if isinstance(recv, ast.Call):
                    rfn = recv.func
                    if (isinstance(rfn, ast.Name) and rfn.id == "Bnd_Box") or (isinstance(rfn, ast.Attribute) and rfn.attr == "Bnd_Box"):
                        violations.append(f"{fp.relative_to(project_root)}:{node.lineno} Bnd_Box().Get()")
                elif isinstance(recv, ast.Name):
                    if recv.id in bnd_vars or (uses_bnd_box and any(k in recv.id.lower() for k in ("box", "bb", "bnd"))):
                        violations.append(f"{fp.relative_to(project_root)}:{node.lineno} {recv.id}.Get()")

    bbox_ok = False
    try:
        from mesh2step.core.occ_compat import bbox_bounds
        bbox_ok = callable(bbox_bounds)
    except Exception:
        bbox_ok = False

    elapsed = time.perf_counter() - t0
    if violations:
        return CheckResult(
            "1. 编译与依赖规范",
            "1.4 零 Bnd_Box.Get() 直接调用检查",
            "FAIL",
            elapsed,
            f"发现 {len(violations)} 处直接调用: {violations[0]}",
        )
    if not bbox_ok:
        return CheckResult(
            "1. 编译与依赖规范",
            "1.4 零 Bnd_Box.Get() 直接调用检查",
            "FAIL",
            elapsed,
            "mesh2step.core.occ_compat.bbox_bounds 不可用",
        )
    return CheckResult(
        "1. 编译与依赖规范",
        "1.4 零 Bnd_Box.Get() 直接调用检查",
        "PASS",
        elapsed,
        f"扫描 {scanned} 个模块，0 处 Bnd_Box.Get() 违规，bbox_bounds 已就绪",
    )


# ---------------------------------------------------------------------------
# 维度 2：多类三维几何逆向端到端实测（8 类模型）
# ---------------------------------------------------------------------------

def _export_occ_shape_to_stl(shape, stl_path: Path, lin_defl: float = 0.05, ang_defl: float = 0.15) -> None:
    from mesh2step.core.occ_compat import BRepMesh_IncrementalMesh, StlAPI_Writer

    BRepMesh_IncrementalMesh(shape, lin_defl, False, ang_defl, True).Perform()
    writer = StlAPI_Writer()
    if hasattr(writer, "SetASCIIMode"):
        writer.SetASCIIMode(False)
    else:
        writer.ASCIIMode = False
    from mesh2step.core.occ_compat import ascii_temp_write_path
    with ascii_temp_write_path(stl_path, prefix="mesh2step_vfy_") as _tmp_stl:
        writer.Write(shape, str(_tmp_stl))


def _inspect_step_surfaces(step_path: Path) -> dict[str, Any]:
    """Read back an exported STEP file and inspect validity, solids, face count, and surface types."""
    from mesh2step.core.occ_compat import (
        BACKEND,
        BRepCheck_Analyzer,
        IFSelect_RetDone,
        TopAbs_FACE,
        TopAbs_SOLID,
        TopExp_Explorer,
        as_face,
    )

    if BACKEND == "pythonocc-core":
        from OCC.Core.BRepAdaptor import BRepAdaptor_Surface
        from OCC.Core.GeomAbs import (
            GeomAbs_BSplineSurface,
            GeomAbs_Cone,
            GeomAbs_Cylinder,
            GeomAbs_Plane,
            GeomAbs_Sphere,
            GeomAbs_Torus,
        )
        from OCC.Core.STEPControl import STEPControl_Reader
    else:
        from OCP.BRepAdaptor import BRepAdaptor_Surface
        from OCP.GeomAbs import (
            GeomAbs_BSplineSurface,
            GeomAbs_Cone,
            GeomAbs_Cylinder,
            GeomAbs_Plane,
            GeomAbs_Sphere,
            GeomAbs_Torus,
        )
        from OCP.STEPControl import STEPControl_Reader

    reader = STEPControl_Reader()
    from mesh2step.core.occ_compat import ascii_temp_read_path
    with ascii_temp_read_path(step_path, prefix="mesh2step_vfy_") as _tmp_stp:
        status = reader.ReadFile(str(_tmp_stp))
    if status != IFSelect_RetDone:
        return {"ok": False, "error": f"STEP ReadFile failed ({status})"}
    n_roots = reader.TransferRoots()
    if n_roots <= 0:
        return {"ok": False, "error": "STEP TransferRoots == 0"}
    shape = reader.OneShape()

    valid = bool(BRepCheck_Analyzer(shape).IsValid())
    sol_exp = TopExp_Explorer(shape, TopAbs_SOLID)
    num_solids = 0
    while sol_exp.More():
        num_solids += 1
        sol_exp.Next()

    analytic_types = {GeomAbs_Plane, GeomAbs_Cylinder, GeomAbs_Cone, GeomAbs_Sphere, GeomAbs_Torus}
    num_faces = 0
    analytic_faces = 0
    bspline_faces = 0
    other_faces = 0
    type_names: dict[str, int] = {}

    name_map = {
        GeomAbs_Plane: "Plane",
        GeomAbs_Cylinder: "Cylinder",
        GeomAbs_Cone: "Cone",
        GeomAbs_Sphere: "Sphere",
        GeomAbs_Torus: "Torus",
        GeomAbs_BSplineSurface: "BSpline",
    }

    f_exp = TopExp_Explorer(shape, TopAbs_FACE)
    while f_exp.More():
        num_faces += 1
        face = as_face(f_exp.Current())
        surf = BRepAdaptor_Surface(face, True)
        st = surf.GetType()
        tname = name_map.get(st, "Other")
        type_names[tname] = type_names.get(tname, 0) + 1
        if st in analytic_types:
            analytic_faces += 1
        elif st == GeomAbs_BSplineSurface:
            bspline_faces += 1
        else:
            other_faces += 1
        f_exp.Next()

    return {
        "ok": True,
        "step_valid": valid,
        "num_solids": num_solids,
        "num_faces": num_faces,
        "analytic_faces": analytic_faces,
        "bspline_faces": bspline_faces,
        "other_faces": other_faces,
        "type_names": type_names,
    }


def _generate_closed_organic_mesh():
    """Generate a smooth closed sculpted organic mesh (animal/figure-like smooth lobes, zero creases)."""
    import numpy as np
    import trimesh

    mesh = trimesh.creation.icosphere(subdivisions=3, radius=20.0)
    verts = mesh.vertices.copy()
    r = np.linalg.norm(verts, axis=1) + 1e-12
    x, y, z = verts[:, 0] / r, verts[:, 1] / r, verts[:, 2] / r
    scale = (
        1.0
        + 0.22 * np.sin(2.0 * np.arctan2(y, x)) * (1.0 - z * z)
        + 0.18 * np.cos(3.0 * z)
        + 0.12 * (x * y * z) * 2.5
    )
    verts[:, 0] = x * 20.0 * scale * 1.15
    verts[:, 1] = y * 20.0 * scale * 0.90
    verts[:, 2] = z * 24.0 * scale
    mesh.vertices = verts
    mesh.fix_normals()
    return mesh


def _generate_open_organic_shell():
    """Generate a smooth open doubly-curved organic surface shell (ergonomic saddle)."""
    import numpy as np
    import trimesh

    nx, ny = 24, 24
    xs = np.linspace(-30.0, 30.0, nx)
    ys = np.linspace(-25.0, 25.0, ny)
    gx, gy = np.meshgrid(xs, ys, indexing="ij")
    gz = 6.5 * np.sin(gx / 11.0) * np.cos(gy / 10.0) + 0.006 * (gx ** 2 - 0.6 * gy ** 2)

    verts = np.column_stack([gx.ravel(), gy.ravel(), gz.ravel()])
    faces = []
    for i in range(nx - 1):
        for j in range(ny - 1):
            v00 = i * ny + j
            v10 = (i + 1) * ny + j
            v01 = i * ny + (j + 1)
            v11 = (i + 1) * ny + (j + 1)
            faces.append([v00, v10, v11])
            faces.append([v00, v11, v01])
    mesh = trimesh.Trimesh(vertices=verts, faces=np.asarray(faces, dtype=np.int64), process=False)
    mesh.fix_normals()
    return mesh


def _generate_multibody_assembly_mesh(tmp_dir: Path) -> Path:
    """Generate a 4-body assembly with repeated identical components (2 cylinders + 2 boxes)."""
    import trimesh
    from mesh2step.core.occ_compat import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder

    box_stl = tmp_dir / "_part_box.stl"
    cyl_stl = tmp_dir / "_part_cyl.stl"
    _export_occ_shape_to_stl(BRepPrimAPI_MakeBox(20.0, 20.0, 15.0).Shape(), box_stl, 0.05, 0.15)
    _export_occ_shape_to_stl(BRepPrimAPI_MakeCylinder(10.0, 30.0).Shape(), cyl_stl, 0.05, 0.15)

    m_box1 = trimesh.load_mesh(str(box_stl), force="mesh")
    m_box2 = m_box1.copy()
    m_box2.apply_translation([45.0, 0.0, 0.0])

    m_cyl1 = trimesh.load_mesh(str(cyl_stl), force="mesh")
    m_cyl1.apply_translation([0.0, 45.0, 0.0])
    m_cyl2 = m_cyl1.copy()
    m_cyl2.apply_translation([45.0, 0.0, 0.0])

    asm = trimesh.util.concatenate([m_box1, m_box2, m_cyl1, m_cyl2])
    asm_stl = tmp_dir / "multibody_assembly.stl"
    asm.export(str(asm_stl))
    return asm_stl


def run_geometry_e2e_suite() -> tuple[CheckResult, list[GeometryModelResult]]:
    """Dimension 2: End-to-end reverse engineering tests across 8 synthetic 3D model categories."""
    t_all = time.perf_counter()
    from mesh2step.core.occ_compat import (
        BRepAlgoAPI_Fuse,
        BRepPrimAPI_MakeBox,
        BRepPrimAPI_MakeCone,
        BRepPrimAPI_MakeCylinder,
        BRepPrimAPI_MakeSphere,
        gp_Ax2,
        gp_Dir,
        gp_Pnt,
    )
    from mesh2step.core.types import PipelineConfig
    from mesh2step.pipeline import convert_mesh_to_step
    from mesh2step.reconstructors.multi_body import split_and_reconstruct_assembly

    model_results: list[GeometryModelResult] = []

    with tempfile.TemporaryDirectory(prefix="mesh2step_geom_e2e_") as td:
        tmp = Path(td)

        def _make_tee_shape():
            main_cyl = BRepPrimAPI_MakeCylinder(15.0, 60.0).Shape()
            ax_branch = gp_Ax2(gp_Pnt(0.0, 0.0, 30.0), gp_Dir(1.0, 0.0, 0.0))
            branch_cyl = BRepPrimAPI_MakeCylinder(ax_branch, 10.0, 35.0).Shape()
            fuse = BRepAlgoAPI_Fuse(main_cyl, branch_cyl)
            fuse.Build()
            return fuse.Shape()

        single_body_specs = [
            ("机械方块 (Box)", lambda p: _export_occ_shape_to_stl(BRepPrimAPI_MakeBox(40.0, 30.0, 20.0).Shape(), p), True, "analytic", 0.20),
            ("圆柱 (Cylinder)", lambda p: _export_occ_shape_to_stl(BRepPrimAPI_MakeCylinder(15.0, 40.0).Shape(), p), True, "analytic", 0.20),
            ("圆锥 (Cone)", lambda p: _export_occ_shape_to_stl(BRepPrimAPI_MakeCone(18.0, 6.0, 35.0).Shape(), p), True, "analytic", 0.25),
            ("球体 (Sphere)", lambda p: _export_occ_shape_to_stl(BRepPrimAPI_MakeSphere(20.0).Shape(), p), True, "analytic", 0.20),
            ("相交三通柱面 (Tee)", lambda p: _export_occ_shape_to_stl(_make_tee_shape(), p, 0.06, 0.15), True, "analytic", 0.50),
            ("闭合有机曲面 (Closed Organic)", lambda p: _generate_closed_organic_mesh().export(str(p)), True, "bspline", 1.20),
            ("开放有机壳体 (Open Organic)", lambda p: _generate_open_organic_shell().export(str(p)), False, "bspline", 1.20),
        ]

        cfg_default = PipelineConfig()

        for idx, (label, builder, expect_solid, expect_kind, max_rms) in enumerate(single_body_specs):
            stl_p = tmp / f"model_{idx}.stl"
            stp_p = tmp / f"model_{idx}.stp"
            t0 = time.perf_counter()
            try:
                builder(stl_p)
                rep = convert_mesh_to_step(stl_p, stp_p, cfg_default)
                elapsed = time.perf_counter() - t0
                info = _inspect_step_surfaces(stp_p)
                if not info.get("ok"):
                    model_results.append(
                        GeometryModelResult(label, False, False, False, 0, 0, 0, 0, rep.brep_rms_mm, elapsed, info.get("error", "STEP 读回失败"))
                    )
                    continue

                brep_valid = bool(rep.brep_valid and info["step_valid"])
                is_solid = bool(rep.is_solid or info["num_solids"] > 0)
                solid_ok = is_solid if expect_solid else (not is_solid)
                kind_ok = (info["analytic_faces"] > 0) if expect_kind == "analytic" else (info["bspline_faces"] > 0)
                rms_ok = float(rep.brep_rms_mm) <= max_rms
                faces_ok = info["num_faces"] > 0

                passed = brep_valid and solid_ok and kind_ok and rms_ok and faces_ok
                top_types = ",".join(f"{k}:{v}" for k, v in sorted(info["type_names"].items()))
                notes: list[str] = []
                if not brep_valid:
                    notes.append("B-Rep无效")
                if not solid_ok:
                    notes.append(f"is_solid={is_solid}(期望{expect_solid})")
                if not kind_ok:
                    notes.append(f"期望{expect_kind}曲面")
                if not rms_ok:
                    notes.append(f"RMS={rep.brep_rms_mm:.4f}>{max_rms}")
                note_str = f"{'; '.join(notes)} [{top_types}]" if notes else top_types

                model_results.append(
                    GeometryModelResult(
                        name=label,
                        passed=passed,
                        brep_valid=brep_valid,
                        is_solid=is_solid,
                        num_faces=info["num_faces"],
                        analytic_faces=info["analytic_faces"],
                        bspline_faces=info["bspline_faces"],
                        other_faces=info["other_faces"],
                        brep_rms_mm=float(rep.brep_rms_mm),
                        elapsed_sec=elapsed,
                        note=note_str,
                    )
                )
            except Exception as exc:
                model_results.append(
                    GeometryModelResult(label, False, False, False, 0, 0, 0, 0, 999.0, time.perf_counter() - t0, f"异常: {type(exc).__name__}: {exc}")
                )

        # 第 8 类：多体重复组件装配体
        asm_label = "多体重复组件装配体 (4-Body)"
        t0 = time.perf_counter()
        try:
            asm_stl = _generate_multibody_assembly_mesh(tmp)
            asm_stp = tmp / "multibody_assembly.stp"
            asm_res = split_and_reconstruct_assembly(asm_stl, asm_stp, cfg_default)
            elapsed = time.perf_counter() - t0
            info = _inspect_step_surfaces(asm_stp)
            if not info.get("ok"):
                model_results.append(
                    GeometryModelResult(asm_label, False, False, False, 0, 0, 0, 0, 0.0, elapsed, info.get("error", "STEP 读回失败"))
                )
            else:
                num_solids = max(int(asm_res.get("num_solids", 0)), int(info["num_solids"]))
                brep_valid = bool(info["step_valid"])
                is_solid = num_solids >= 4
                rms_val = float(asm_res.get("brep_rms_mm", asm_res.get("mean_rms_mm", 0.0)) or 0.0)
                passed = brep_valid and is_solid and info["analytic_faces"] > 0 and info["num_faces"] > 0
                note = f"Solids={num_solids}/4, " + ",".join(f"{k}:{v}" for k, v in sorted(info["type_names"].items()))
                if not passed:
                    note = f"不达标({note})"
                model_results.append(
                    GeometryModelResult(
                        name=asm_label,
                        passed=passed,
                        brep_valid=brep_valid,
                        is_solid=is_solid,
                        num_faces=info["num_faces"],
                        analytic_faces=info["analytic_faces"],
                        bspline_faces=info["bspline_faces"],
                        other_faces=info["other_faces"],
                        brep_rms_mm=rms_val,
                        elapsed_sec=elapsed,
                        note=note,
                    )
                )
        except Exception as exc:
            model_results.append(
                GeometryModelResult(asm_label, False, False, False, 0, 0, 0, 0, 999.0, time.perf_counter() - t0, f"异常: {type(exc).__name__}: {exc}")
            )

    total_elapsed = time.perf_counter() - t_all
    n_pass = sum(1 for m in model_results if m.passed)
    n_tot = len(model_results)
    if n_pass == n_tot:
        res = CheckResult(
            "2. 三维几何逆向端到端",
            f"2.1 全 {n_tot} 类几何模型端到端实测",
            "PASS",
            total_elapsed,
            f"{n_pass}/{n_tot} 类模型全部通过（含机械/三通/装配体/闭合与开放有机曲面）",
        )
    else:
        failed_names = [m.name for m in model_results if not m.passed]
        res = CheckResult(
            "2. 三维几何逆向端到端",
            f"2.1 全 {n_tot} 类几何模型端到端实测",
            "FAIL",
            total_elapsed,
            f"{n_pass}/{n_tot} 通过，失败: {', '.join(failed_names)}",
        )
    return res, model_results


# ---------------------------------------------------------------------------
# 维度 3：极端网格稳定性与沙箱隔离测试
# ---------------------------------------------------------------------------

def _check_degenerate_triangles() -> CheckResult:
    t0 = time.perf_counter()
    import numpy as np
    import trimesh
    from mesh2step.core.types import PipelineConfig
    from mesh2step.pipeline import convert_mesh_to_step

    try:
        base = trimesh.creation.box(extents=[30.0, 20.0, 10.0])
        verts = np.vstack([base.vertices, [[5.0, 5.0, 5.0], [10.0, 5.0, 5.0], [7.5, 5.0, 5.0]]])
        n0 = len(base.vertices)
        degen_faces = np.array([
            [0, 0, 1],
            [2, 2, 2],
            [n0, n0 + 1, n0 + 2],
            [n0 + 2, n0 + 1, n0],
        ], dtype=np.int64)
        faces = np.vstack([base.faces, degen_faces])
        bad_mesh = trimesh.Trimesh(vertices=verts, faces=faces, process=False)

        with tempfile.TemporaryDirectory(prefix="mesh2step_degen_") as td:
            stl_p = Path(td) / "degenerate_box.stl"
            stp_p = Path(td) / "degenerate_box.stp"
            bad_mesh.export(str(stl_p))
            rep = convert_mesh_to_step(stl_p, stp_p, PipelineConfig())
            ok = stp_p.is_file() and stp_p.stat().st_size > 200 and rep.brep_valid
            elapsed = time.perf_counter() - t0
            return CheckResult(
                "3. 极端网格与沙箱隔离",
                "3.1 退化零面积三角面容错",
                "PASS" if ok else "FAIL",
                elapsed,
                f"brep_valid={rep.brep_valid}, is_solid={rep.is_solid}, RMS={rep.brep_rms_mm:.4f}mm",
            )
    except Exception as exc:
        return CheckResult("3. 极端网格与沙箱隔离", "3.1 退化零面积三角面容错", "FAIL", time.perf_counter() - t0, f"异常: {type(exc).__name__}: {exc}")


def _check_isolated_noise() -> CheckResult:
    t0 = time.perf_counter()
    import numpy as np
    import trimesh
    from mesh2step.core.types import PipelineConfig
    from mesh2step.pipeline import convert_mesh_to_step

    try:
        base = trimesh.creation.cylinder(radius=12.0, height=30.0, sections=36)
        rng = np.random.default_rng(42)
        stray_pts = rng.uniform(80.0, 120.0, size=(16, 3))
        verts = np.vstack([base.vertices, stray_pts])
        n0 = len(base.vertices)
        tiny_tri = np.array([
            [n0, n0 + 1, n0 + 2],
            [n0 + 3, n0 + 4, n0 + 5],
        ], dtype=np.int64)
        verts[n0 + 1] = verts[n0] + np.array([0.05, 0.0, 0.0])
        verts[n0 + 2] = verts[n0] + np.array([0.0, 0.05, 0.0])
        verts[n0 + 4] = verts[n0 + 3] + np.array([0.05, 0.0, 0.0])
        verts[n0 + 5] = verts[n0 + 3] + np.array([0.0, 0.05, 0.0])

        noisy_mesh = trimesh.Trimesh(vertices=verts, faces=np.vstack([base.faces, tiny_tri]), process=False)
        with tempfile.TemporaryDirectory(prefix="mesh2step_noise_") as td:
            stl_p = Path(td) / "noisy_cyl.stl"
            stp_p = Path(td) / "noisy_cyl.stp"
            noisy_mesh.export(str(stl_p))
            rep = convert_mesh_to_step(stl_p, stp_p, PipelineConfig())
            ok = stp_p.is_file() and stp_p.stat().st_size > 200 and rep.brep_valid
            elapsed = time.perf_counter() - t0
            return CheckResult(
                "3. 极端网格与沙箱隔离",
                "3.2 孤立噪点与微片容错",
                "PASS" if ok else "FAIL",
                elapsed,
                f"brep_valid={rep.brep_valid}, is_solid={rep.is_solid}, RMS={rep.brep_rms_mm:.4f}mm",
            )
    except Exception as exc:
        return CheckResult("3. 极端网格与沙箱隔离", "3.2 孤立噪点与微片容错", "FAIL", time.perf_counter() - t0, f"异常: {type(exc).__name__}: {exc}")


def _check_tiny_mesh() -> CheckResult:
    t0 = time.perf_counter()
    import numpy as np
    import trimesh
    from mesh2step.core.types import PipelineConfig
    from mesh2step.pipeline import convert_mesh_to_step

    try:
        tetra = trimesh.Trimesh(
            vertices=np.array([[0.0, 0.0, 0.0], [2.0, 0.0, 0.0], [1.0, 1.732, 0.0], [1.0, 0.577, 1.633]]),
            faces=np.array([[0, 2, 1], [0, 1, 3], [1, 2, 3], [2, 0, 3]]),
            process=False,
        )
        micro_box = trimesh.creation.box(extents=[0.5, 0.5, 0.5])

        with tempfile.TemporaryDirectory(prefix="mesh2step_tiny_") as td:
            t_stl, t_stp = Path(td) / "tetra.stl", Path(td) / "tetra.stp"
            m_stl, m_stp = Path(td) / "micro.stl", Path(td) / "micro.stp"
            tetra.export(str(t_stl))
            micro_box.export(str(m_stl))

            rep_t = convert_mesh_to_step(t_stl, t_stp, PipelineConfig())
            rep_m = convert_mesh_to_step(m_stl, m_stp, PipelineConfig())
            ok = (
                t_stp.is_file() and t_stp.stat().st_size > 200 and rep_t.brep_valid
                and m_stp.is_file() and m_stp.stat().st_size > 200 and rep_m.brep_valid
            )
            elapsed = time.perf_counter() - t0
            return CheckResult(
                "3. 极端网格与沙箱隔离",
                "3.3 超小/极简网格稳定性",
                "PASS" if ok else "FAIL",
                elapsed,
                f"4面四面体(valid={rep_t.brep_valid}) & 0.5mm微方块(valid={rep_m.brep_valid})",
            )
    except Exception as exc:
        return CheckResult("3. 极端网格与沙箱隔离", "3.3 超小/极简网格稳定性", "FAIL", time.perf_counter() - t0, f"异常: {type(exc).__name__}: {exc}")


def _check_safe_worker_isolation() -> CheckResult:
    t0 = time.perf_counter()
    from mesh2step.core.occ_compat import BRepPrimAPI_MakeCylinder
    from mesh2step.core.types import PipelineConfig
    from mesh2step.safe_worker import safe_reconstruct_to_step

    try:
        with tempfile.TemporaryDirectory(prefix="mesh2step_sandbox_") as td:
            stl_p = Path(td) / "cyl.stl"
            stp_norm = Path(td) / "cyl_normal.stp"
            stp_crash = Path(td) / "cyl_crash_fallback.stp"
            _export_occ_shape_to_stl(BRepPrimAPI_MakeCylinder(12.0, 30.0).Shape(), stl_p)
            cfg = PipelineConfig()

            # 1) 正常子进程隔离执行
            r1 = safe_reconstruct_to_step(stl_p, stp_norm, cfg, timeout_sec=120.0)
            ok1 = (
                r1.get("status") == "ok"
                and stp_norm.is_file()
                and stp_norm.stat().st_size > 200
                and bool(r1.get("brep_valid"))
                and r1.get("fallback_tier") == "normal"
            )

            # 2) 模拟主引擎原生崩溃（SIGSEGV 139），验证自动切换 safe 兜底
            r2 = safe_reconstruct_to_step(
                stl_p, stp_crash, cfg, timeout_sec=120.0, _simulate_primary_crash=True
            )
            ok2 = (
                r2.get("status") == "ok"
                and stp_crash.is_file()
                and stp_crash.stat().st_size > 200
                and bool(r2.get("safe_fallback_used"))
                and r2.get("fallback_tier") == "safe"
            )

            elapsed = time.perf_counter() - t0
            ok = ok1 and ok2
            return CheckResult(
                "3. 极端网格与沙箱隔离",
                "3.4 safe_reconstruct_to_step 沙箱隔离",
                "PASS" if ok else "FAIL",
                elapsed,
                f"正常隔离({r1.get('fallback_tier')}, valid={r1.get('brep_valid')}) + 崩溃自愈({r2.get('fallback_tier')}, fallback={r2.get('safe_fallback_used')})",
            )
    except Exception as exc:
        return CheckResult("3. 极端网格与沙箱隔离", "3.4 safe_reconstruct_to_step 沙箱隔离", "FAIL", time.perf_counter() - t0, f"异常: {type(exc).__name__}: {exc}")


# ---------------------------------------------------------------------------
# 维度 4：VTK 3D 渲染管线与 UI 静态完整性检查
# ---------------------------------------------------------------------------

def _check_vtk_pipeline() -> CheckResult:
    t0 = time.perf_counter()
    try:
        import numpy as np
        import trimesh

        # 精确导入 vtk_viewport.py 使用的全部精简 VTK 模块与类
        import vtkmodules
        import vtkmodules.vtkRenderingOpenGL2  # noqa: F401
        import vtkmodules.vtkRenderingFreeType  # noqa: F401
        import vtkmodules.vtkRenderingUI  # noqa: F401
        from vtkmodules.vtkCommonCore import VTK_UNSIGNED_CHAR, vtkPoints
        from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPlane, vtkPolyData
        from vtkmodules.vtkFiltersCore import vtkClipPolyData, vtkFeatureEdges, vtkPolyDataNormals
        from vtkmodules.vtkFiltersSources import vtkLineSource, vtkSphereSource
        from vtkmodules.vtkInteractionStyle import vtkInteractorStyleTrackballCamera
        from vtkmodules.vtkRenderingCore import (
            vtkActor,
            vtkCellPicker,
            vtkPolyDataMapper,
            vtkRenderer,
        )
        from vtkmodules.util.numpy_support import numpy_to_vtk, numpy_to_vtkIdTypeArray

        vtk_ver = getattr(vtkmodules, "__version__", "unknown")

        # 1. 构建真实 PolyData（与 vtk_viewport.py 一致的 numpy -> VTK 矢量化管线）
        mesh = trimesh.creation.cylinder(radius=15.0, height=40.0, sections=32)
        verts = np.ascontiguousarray(mesh.vertices, dtype=np.float64)
        faces = np.ascontiguousarray(mesh.faces, dtype=np.int64)
        n_faces = len(faces)

        pts = vtkPoints()
        pts.SetData(numpy_to_vtk(verts, deep=True))

        conn = np.hstack([np.full((n_faces, 1), 3, dtype=np.int64), faces]).ravel()
        cells = vtkCellArray()
        id_arr = numpy_to_vtkIdTypeArray(conn, deep=True)
        if hasattr(cells, "ImportLegacyFormat"):
            cells.ImportLegacyFormat(id_arr)
        else:
            cells.SetCells(n_faces, id_arr)

        poly = vtkPolyData()
        poly.SetPoints(pts)
        poly.SetPolys(cells)

        rgb = np.full((n_faces, 3), 180, dtype=np.uint8)
        vtk_rgb = numpy_to_vtk(rgb, deep=True, array_type=VTK_UNSIGNED_CHAR)
        vtk_rgb.SetName("Colors")
        poly.GetCellData().SetScalars(vtk_rgb)

        # 2. vtkPolyDataNormals
        normals = vtkPolyDataNormals()
        normals.SetInputData(poly)
        normals.ComputePointNormalsOn()
        normals.ComputeCellNormalsOn()
        normals.SplittingOn()
        normals.SetFeatureAngle(35.0)
        normals.Update()
        norm_out = normals.GetOutput()
        assert norm_out.GetNumberOfCells() == n_faces, "Normals cell count mismatch"
        assert norm_out.GetPointData().GetNormals() is not None, "Point normals missing"

        # 3. vtkFeatureEdges
        fe = vtkFeatureEdges()
        fe.SetInputConnection(normals.GetOutputPort())
        fe.BoundaryEdgesOn()
        fe.FeatureEdgesOn()
        fe.ManifoldEdgesOff()
        fe.NonManifoldEdgesOff()
        fe.SetFeatureAngle(35.0)
        fe.Update()
        fe_out = fe.GetOutput()
        assert fe_out.GetNumberOfCells() > 0, "FeatureEdges produced 0 edges"

        # 4. vtkClipPolyData + vtkPlane 实时剖切管线
        orig_bounds = norm_out.GetBounds()  # (xmin, xmax, ymin, ymax, zmin, zmax)
        clip_plane = vtkPlane()
        clip_plane.SetOrigin(0.0, 0.0, 0.0)
        clip_plane.SetNormal(0.0, 0.0, 1.0)
        clipper = vtkClipPolyData()
        clipper.SetInputConnection(normals.GetOutputPort())
        clipper.SetClipFunction(clip_plane)
        clipper.Update()
        clip_out = clipper.GetOutput()
        clip_bounds = clip_out.GetBounds()
        assert clip_out.GetNumberOfCells() > 0, "ClipPolyData produced 0 cells"
        assert orig_bounds[4] < -10.0 and clip_bounds[4] >= -1e-6, (
            f"ClipPolyData did not clip Z<0: orig_zmin={orig_bounds[4]:.2f}, clip_zmin={clip_bounds[4]:.2f}"
        )

        # 5. Mapper / Actor / SphereSource / CellPicker / TrackballCamera
        mapper = vtkPolyDataMapper()
        mapper.SetInputConnection(clipper.GetOutputPort())
        actor = vtkActor()
        actor.SetMapper(mapper)

        sphere_src = vtkSphereSource()
        sphere_src.SetRadius(1.5)
        sphere_src.Update()
        assert sphere_src.GetOutput().GetNumberOfCells() > 0

        picker = vtkCellPicker()
        picker.SetTolerance(0.002)
        style = vtkInteractorStyleTrackballCamera()
        assert picker is not None and style is not None

        # 6. Layer-0 主渲染器 + Layer-1 XYZ 坐标轴渲染器相机同步实测
        main_renderer = vtkRenderer()
        main_renderer.SetLayer(0)
        main_renderer.AddActor(actor)

        axes_renderer = vtkRenderer()
        axes_renderer.SetLayer(1)
        axes_renderer.SetViewport(0.0, 0.0, 0.16, 0.22)
        axes_renderer.InteractiveOff()
        for end_pt, col in (((1.0, 0.0, 0.0), (0.86, 0.22, 0.20)), ((0.0, 1.0, 0.0), (0.16, 0.68, 0.32)), ((0.0, 0.0, 1.0), (0.18, 0.44, 0.88))):
            ln = vtkLineSource()
            ln.SetPoint1(0.0, 0.0, 0.0)
            ln.SetPoint2(*end_pt)
            ln.Update()
            mp = vtkPolyDataMapper()
            mp.SetInputConnection(ln.GetOutputPort())
            ac = vtkActor()
            ac.SetMapper(mp)
            ac.GetProperty().SetColor(*col)
            axes_renderer.AddActor(ac)

        sync_calls = {"count": 0}

        def _sync_axes_camera(_obj=None, _ev=None) -> None:
            sync_calls["count"] += 1
            mc = main_renderer.GetActiveCamera()
            ac = axes_renderer.GetActiveCamera()
            pos = np.array(mc.GetPosition(), dtype=float)
            fp = np.array(mc.GetFocalPoint(), dtype=float)
            v = pos - fp
            n = float(np.linalg.norm(v))
            if n > 1e-12:
                v = v / n * 4.0
                ac.SetPosition(float(v[0]), float(v[1]), float(v[2]))
            ac.SetFocalPoint(0.0, 0.0, 0.0)
            ac.SetViewUp(*mc.GetViewUp())
            ac.SetParallelScale(1.45)

        main_cam = main_renderer.GetActiveCamera()
        main_cam.ParallelProjectionOn()
        axes_renderer.GetActiveCamera().ParallelProjectionOn()
        main_cam.AddObserver("ModifiedEvent", _sync_axes_camera)

        main_cam.SetFocalPoint(10.0, -5.0, 20.0)
        main_cam.SetPosition(110.0, 95.0, 120.0)
        main_cam.SetViewUp(0.0, 0.0, 1.0)

        ax_cam = axes_renderer.GetActiveCamera()
        expected_dir = np.array([100.0, 100.0, 100.0], dtype=float)
        expected_dir = expected_dir / np.linalg.norm(expected_dir) * 4.0
        actual_pos = np.array(ax_cam.GetPosition(), dtype=float)
        err = float(np.linalg.norm(actual_pos - expected_dir))
        assert sync_calls["count"] >= 1, "ModifiedEvent did not trigger axes sync"
        assert err < 1e-6, f"Axes camera position mismatch: {err}"
        assert tuple(round(x, 6) for x in ax_cam.GetViewUp()) == (0.0, 0.0, 1.0), "Axes ViewUp mismatch"

        elapsed = time.perf_counter() - t0
        return CheckResult(
            "4. VTK 管线与 UI 完整性",
            "4.1 VTK 渲染管线与 Layer-1 坐标轴同步",
            "PASS",
            elapsed,
            f"VTK {vtk_ver} 全管线通过 (Normals={norm_out.GetNumberOfCells()}, Edges={fe_out.GetNumberOfCells()}, ClipZ=[{clip_bounds[4]:.1f},{clip_bounds[5]:.1f}], SyncErr={err:.1e})",
        )
    except Exception as exc:
        return CheckResult(
            "4. VTK 管线与 UI 完整性",
            "4.1 VTK 渲染管线与 Layer-1 坐标轴同步",
            "FAIL",
            time.perf_counter() - t0,
            f"异常: {type(exc).__name__}: {exc}",
        )


def _qt_inherited_members(base_kind: str) -> set[str]:
    """Return standard Qt inherited method/property names (live from PySide6 if present, else curated set)."""
    try:
        from PySide6 import QtWidgets
        cls_map = {
            "QMainWindow": QtWidgets.QMainWindow,
            "QDialog": QtWidgets.QDialog,
            "QWidget": QtWidgets.QWidget,
        }
        return set(dir(cls_map[base_kind]))
    except Exception:
        pass

    qwidget_api = {
        "acceptDrops", "activateWindow", "addAction", "adjustSize", "blockSignals",
        "children", "close", "closeEvent", "contentsRect", "cursor", "deleteLater",
        "dragEnterEvent", "dropEvent", "ensurePolished", "event", "eventFilter",
        "findChild", "findChildren", "focusPolicy", "font", "geometry", "grab",
        "height", "hide", "installEventFilter", "isEnabled", "isHidden", "isVisible",
        "keyPressEvent", "layout", "mapFromGlobal", "mapToGlobal", "maximumSize",
        "minimumSize", "mouseMoveEvent", "mousePressEvent", "mouseReleaseEvent",
        "move", "objectName", "paintEvent", "palette", "parent", "parentWidget",
        "pos", "raise_", "rect", "repaint", "resize", "resizeEvent", "sender",
        "setAcceptDrops", "setAttribute", "setContentsMargins", "setCursor",
        "setEnabled", "setFixedHeight", "setFixedSize", "setFixedWidth",
        "setFocus", "setFocusPolicy", "setFont", "setGeometry", "setLayout",
        "setMaximumHeight", "setMaximumSize", "setMaximumWidth", "setMinimumHeight",
        "setMinimumSize", "setMinimumWidth", "setMouseTracking", "setObjectName",
        "setPalette", "setSizePolicy", "setStatusTip", "setStyleSheet", "setToolTip",
        "setUpdatesEnabled", "setVisible", "setWindowFlags", "setWindowIcon",
        "setWindowModality", "setWindowTitle", "show", "showEvent", "showMaximized",
        "showNormal", "signalsBlocked", "size", "sizeHint", "startTimer", "style",
        "tr", "unsetCursor", "update", "updateGeometry", "wheelEvent", "width",
        "window", "windowFlags", "windowTitle",
    }
    if base_kind == "QDialog":
        return qwidget_api | {"accept", "done", "exec", "open", "reject", "result", "setModal", "setResult"}
    if base_kind == "QMainWindow":
        return qwidget_api | {
            "addDockWidget", "addToolBar", "addToolBarBreak", "centralWidget",
            "corner", "dockOptions", "menuBar", "removeDockWidget", "removeToolBar",
            "resizeDocks", "restoreGeometry", "restoreState", "saveGeometry",
            "saveState", "setCentralWidget", "setCorner", "setDockOptions",
            "setMenuBar", "setStatusBar", "setUnifiedTitleAndToolBarOnMac",
            "splitDockWidget", "statusBar", "tabifyDockWidget",
        }
    return qwidget_api


def _check_ui_ast_integrity(project_root: Path) -> CheckResult:
    t0 = time.perf_counter()
    targets = [
        ("mesh2step/ui/main_window.py", "MainWindow", "QMainWindow"),
        ("mesh2step/ui/batch_dialog.py", "BatchConvertDialog", "QDialog"),
        ("mesh2step/ui/vtk_viewport.py", "VtkMeshViewport3D", "QWidget"),
    ]
    issues: list[str] = []
    stats: list[str] = []

    for rel, cls_name, qt_base in targets:
        fp = project_root / rel
        if not fp.is_file():
            issues.append(f"缺少文件 {rel}")
            continue
        tree = ast.parse(fp.read_text(encoding="utf-8"), filename=str(fp))
        cls_node = next((n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == cls_name), None)
        if cls_node is None:
            issues.append(f"{rel} 中未找到类 {cls_name}")
            continue

        defined: set[str] = set(_qt_inherited_members(qt_base))
        used: dict[str, int] = {}

        for item in cls_node.body:
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                defined.add(item.name)
            elif isinstance(item, ast.Assign):
                for t in item.targets:
                    if isinstance(t, ast.Name):
                        defined.add(t.id)
            elif isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                defined.add(item.target.id)

        for node in ast.walk(cls_node):
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "self":
                if isinstance(node.ctx, ast.Store):
                    defined.add(node.attr)
                elif isinstance(node.ctx, ast.Load):
                    used.setdefault(node.attr, node.lineno)
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "setattr":
                if len(node.args) >= 2 and isinstance(node.args[0], ast.Name) and node.args[0].id == "self":
                    if isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, str):
                        defined.add(node.args[1].value)

        undefined = sorted((attr, line) for attr, line in used.items() if attr not in defined)
        if undefined:
            sample = ", ".join(f"self.{a}(L{ln})" for a, ln in undefined[:4])
            issues.append(f"{cls_name}: {len(undefined)} 处未定义引用 [{sample}]")
        else:
            stats.append(f"{cls_name}({len(used)}项)")

    elapsed = time.perf_counter() - t0
    if issues:
        return CheckResult(
            "4. VTK 管线与 UI 完整性",
            "4.2 UI 类 AST self.* 完整性检查",
            "FAIL",
            elapsed,
            " | ".join(issues),
        )
    return CheckResult(
        "4. VTK 管线与 UI 完整性",
        "4.2 UI 类 AST self.* 完整性检查",
        "PASS",
        elapsed,
        f"零未定义 self.* 引用: {', '.join(stats)}",
    )


# ---------------------------------------------------------------------------
# 维度 5：开源发布规范检查
# ---------------------------------------------------------------------------

def _check_runtime_ui_io_qa_smoke() -> CheckResult:
    """4.3 真实运行时冒烟：离屏实例化 MainWindow、去噪、热力图与无依赖 QA 报告。"""
    t0 = time.perf_counter()
    try:
        import os
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        import trimesh
        from mesh2step.io.denoising import remove_outlier_spikes
        from mesh2step.io.mesh_loader import detect_fbx_backend, load_mesh_with_fbx_bridge
        from mesh2step.export.qa_report import export_qa_report_html
        from mesh2step.pipeline import convert_mesh_to_step
        from mesh2step.session import ReverseEngineeringSession
        from mesh2step.ui.main_window import MainWindow
        from mesh2step.ui.qt_compat import QtWidgets

        _ = detect_fbx_backend()
        box = trimesh.creation.box(extents=(20.0, 20.0, 20.0))
        cleaned, _ = remove_outlier_spikes(box)
        assert len(cleaned.faces) == len(box.faces)

        with tempfile.TemporaryDirectory(prefix="mesh2step_smoke43_") as td:
            td_p = Path(td)
            stl_p = td_p / "box.stl"
            glb_p = td_p / "box.glb"
            stp_p = td_p / "box_ap242.stp"
            qa_p = td_p / "qa.html"
            box.export(str(stl_p))
            box.export(str(glb_p))
            glb_loaded = load_mesh_with_fbx_bridge(glb_p)
            assert len(glb_loaded.faces) == len(box.faces)

            from mesh2step.core.types import PipelineConfig
            rep = convert_mesh_to_step(stl_p, stp_p, PipelineConfig(step_schema="AP242"))
            assert rep.brep_valid and rep.is_solid
            assert "AP242" in stp_p.read_text(encoding="utf-8", errors="ignore").upper()

            sess = ReverseEngineeringSession()
            sess.load_mesh(stl_p)
            sess.rebuild_brep()
            errs = sess.compute_error_heatmap(max_eval_verts=100)
            assert len(errs) == len(sess.mesh.vertices)
            export_qa_report_html(rep, sess.regions, sess.fits, errs, qa_p)
            assert qa_p.is_file() and "data:image/png;base64," in qa_p.read_text(encoding="utf-8")

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        win = MainWindow()
        assert hasattr(win, "btn_views")
        win.close()

        elapsed = time.perf_counter() - t0
        return CheckResult(
            "4. VTK 管线与 UI 完整性",
            "4.3 离屏 UI / IO / QA / AP242 真实冒烟",
            "PASS",
            elapsed,
            "MainWindow 离屏启动 + GLB + AP242 + 去噪 + 热力图 + HTML QA 全部通过",
        )
    except Exception as exc:
        return CheckResult(
            "4. VTK 管线与 UI 完整性",
            "4.3 离屏 UI / IO / QA / AP242 真实冒烟",
            "FAIL",
            time.perf_counter() - t0,
            f"异常: {type(exc).__name__}: {exc}",
        )


def _check_license_and_gitignore(project_root: Path) -> CheckResult:
    t0 = time.perf_counter()
    issues: list[str] = []

    lic_p = project_root / "LICENSE"
    if not lic_p.is_file():
        issues.append("缺少 LICENSE")
    else:
        lic_txt = lic_p.read_text(encoding="utf-8", errors="replace")
        if "GNU GENERAL PUBLIC LICENSE" not in lic_txt or "Version 3" not in lic_txt:
            issues.append("LICENSE 非 GNU GPL v3 全文")
        if len(lic_txt) < 10_000:
            issues.append(f"LICENSE 篇幅过短({len(lic_txt)}B)")

    gi_p = project_root / ".gitignore"
    if not gi_p.is_file():
        issues.append("缺少 .gitignore")
    else:
        gi_lines = {ln.strip() for ln in gi_p.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip() and not ln.strip().startswith("#")}
        required_patterns = ["__pycache__/", "build/", "dist/", "*.7z"]
        missing_gi = [pat for pat in required_patterns if pat not in gi_lines]
        if missing_gi:
            issues.append(f".gitignore 缺少 {', '.join(missing_gi)}")

    elapsed = time.perf_counter() - t0
    if issues:
        return CheckResult("5. 开源发布规范", "5.1 LICENSE (GPL v3) 与 .gitignore", "FAIL", elapsed, "; ".join(issues))
    return CheckResult("5. 开源发布规范", "5.1 LICENSE (GPL v3) 与 .gitignore", "PASS", elapsed, "GPL-3.0 协议全文完备，.gitignore 覆盖缓存/构建/打包产物")


def _check_docs_and_metadata(project_root: Path) -> CheckResult:
    t0 = time.perf_counter()
    issues: list[str] = []
    version = ""

    pyproj_p = project_root / "pyproject.toml"
    if not pyproj_p.is_file():
        issues.append("缺少 pyproject.toml")
    else:
        try:
            data = tomllib.loads(pyproj_p.read_text(encoding="utf-8"))
            proj = data.get("project", {})
            version = str(proj.get("version", "")).strip()
            name = str(proj.get("name", "")).strip()
            lic = proj.get("license", {})
            lic_str = lic.get("text", "") if isinstance(lic, dict) else str(lic)
            if not name or not version:
                issues.append("pyproject.toml 缺少 name/version")
            if "GPL-3.0" not in lic_str:
                issues.append(f"pyproject.toml license 非 GPL-3.0 ({lic_str})")
            if not proj.get("dependencies"):
                issues.append("pyproject.toml 缺少 dependencies")
        except Exception as exc:
            issues.append(f"pyproject.toml 解析失败: {exc}")

    readme_p = project_root / "README.md"
    if not readme_p.is_file() or readme_p.stat().st_size < 500:
        issues.append("README.md 缺失或内容过短")
    else:
        rd_txt = readme_p.read_text(encoding="utf-8", errors="replace")
        if "Mesh2STEP" not in rd_txt:
            issues.append("README.md 未提及 Mesh2STEP")
        if "GPL" not in rd_txt and "LICENSE" not in rd_txt:
            issues.append("README.md 未声明许可证")

    cl_p = project_root / "CHANGELOG.md"
    if not cl_p.is_file() or cl_p.stat().st_size < 200:
        issues.append("CHANGELOG.md 缺失或内容过短")
    else:
        cl_txt = cl_p.read_text(encoding="utf-8", errors="replace")
        if version and version not in cl_txt:
            issues.append(f"CHANGELOG.md 未记录当前版本 {version}")

    ps1_p = project_root / "package.ps1"
    if not ps1_p.is_file() or ps1_p.stat().st_size < 200:
        issues.append("package.ps1 缺失或内容过短")
    else:
        ps1_txt = ps1_p.read_text(encoding="utf-8", errors="replace")
        for kw in ("mesh2step.spec", "PyInstaller", "7z"):
            if kw not in ps1_txt:
                issues.append(f"package.ps1 缺少关键字 {kw}")
        if ps1_txt.count("{") != ps1_txt.count("}"):
            issues.append("package.ps1 花括号不配对")

    elapsed = time.perf_counter() - t0
    if issues:
        return CheckResult("5. 开源发布规范", "5.2 文档、pyproject.toml 与 package.ps1", "FAIL", elapsed, "; ".join(issues))
    return CheckResult(
        "5. 开源发布规范",
        "5.2 文档、pyproject.toml 与 package.ps1",
        "PASS",
        elapsed,
        f"v{version} 元数据、README、CHANGELOG、package.ps1 全部一致且合规",
    )


def _check_git_repo(project_root: Path) -> CheckResult:
    t0 = time.perf_counter()
    try:
        r_top = subprocess.run(
            ["git", "rev-parse", "--is-inside-work-tree"],
            cwd=str(project_root),
            capture_output=True,
            text=True,
            check=False,
        )
        if r_top.returncode != 0 or r_top.stdout.strip() != "true":
            return CheckResult("5. 开源发布规范", "5.3 Git 仓库状态检查", "FAIL", time.perf_counter() - t0, "当前目录不是有效的 Git 仓库")

        branch = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=str(project_root),
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
        head = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(project_root),
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
        tracked = subprocess.run(
            ["git", "ls-files"],
            cwd=str(project_root),
            capture_output=True,
            text=True,
            check=False,
        ).stdout.splitlines()
        status_lines = [
            ln for ln in subprocess.run(
                ["git", "status", "--porcelain"],
                cwd=str(project_root),
                capture_output=True,
                text=True,
                check=False,
            ).stdout.splitlines()
            if ln.strip()
        ]

        forbidden_tracked = [
            p for p in tracked
            if p.startswith(("dist/", "build/", "__pycache__/"))
            or "/__pycache__/" in p
            or p.endswith((".pyc", ".exe", ".7z"))
        ]
        elapsed = time.perf_counter() - t0
        if not head:
            return CheckResult("5. 开源发布规范", "5.3 Git 仓库状态检查", "FAIL", elapsed, "Git 仓库尚无有效提交 (HEAD 为空)")
        if forbidden_tracked:
            return CheckResult(
                "5. 开源发布规范",
                "5.3 Git 仓库状态检查",
                "FAIL",
                elapsed,
                f"仓库误追踪了 {len(forbidden_tracked)} 个构建/缓存文件: {forbidden_tracked[0]}",
            )
        dirty_desc = "工作区干净" if not status_lines else f"{len(status_lines)} 项待提交变更"
        return CheckResult(
            "5. 开源发布规范",
            "5.3 Git 仓库状态检查",
            "PASS",
            elapsed,
            f"分支={branch}, HEAD={head}, 已追踪 {len(tracked)} 文件, {dirty_desc}",
        )
    except Exception as exc:
        return CheckResult("5. 开源发布规范", "5.3 Git 仓库状态检查", "FAIL", time.perf_counter() - t0, f"异常: {type(exc).__name__}: {exc}")


# ---------------------------------------------------------------------------
# 汇总表输出
# ---------------------------------------------------------------------------

def _print_geometry_table(models: list[GeometryModelResult]) -> None:
    headers = ("模型类别", "结论", "Valid", "Solid", "面数", "解析/BSpline", "RMS(mm)", "耗时", "曲面分布 / 备注")
    rows = []
    for m in models:
        surf_str = f"{m.analytic_faces} / {m.bspline_faces}"
        if m.other_faces:
            surf_str += f" (+{m.other_faces})"
        rows.append((
            m.name,
            "PASS" if m.passed else "FAIL",
            "是" if m.brep_valid else "否",
            "是" if m.is_solid else "否",
            str(m.num_faces),
            surf_str,
            f"{m.brep_rms_mm:.4f}",
            f"{m.elapsed_sec:.2f}s",
            m.note,
        ))

    col_w = [
        max(_display_width(headers[i]), *(_display_width(r[i]) for r in rows)) + 2
        for i in range(len(headers))
    ]

    def _hline(l: str, m: str, r: str) -> str:
        return l + m.join("─" * w for w in col_w) + r

    aligns = ("left", "center", "center", "center", "right", "center", "right", "right", "left")

    def _fmt(cols: tuple[str, ...]) -> str:
        cells = [" " + _pad_cjk(cols[i], col_w[i] - 2, aligns[i]) + " " for i in range(len(cols))]
        return "│" + "│".join(cells) + "│"

    print("\n[维度 2 明细] 多类三维几何逆向端到端实测结果")
    print(_hline("┌", "┬", "┐"))
    print(_fmt(headers))
    print(_hline("├", "┼", "┤"))
    for r in rows:
        print(_fmt(r))
    print(_hline("└", "┴", "┘"))


def _print_summary_table(results: list[CheckResult], total_sec: float) -> None:
    headers = ("验收维度", "检查项目", "状态", "耗时", "详情")
    rows = [
        (r.dimension, r.name, "通过 (PASS)" if r.status == "PASS" else "失败 (FAIL)", f"{r.elapsed_sec:.2f}s", r.detail)
        for r in results
    ]
    col_w = [
        max(_display_width(headers[i]), *(_display_width(r[i]) for r in rows)) + 2
        for i in range(len(headers))
    ]
    aligns = ("left", "left", "center", "right", "left")

    def _hline(l: str, m: str, r: str) -> str:
        return l + m.join("─" * w for w in col_w) + r

    def _fmt(cols: tuple[str, ...]) -> str:
        cells = [" " + _pad_cjk(cols[i], col_w[i] - 2, aligns[i]) + " " for i in range(len(cols))]
        return "│" + "│".join(cells) + "│"

    print("\nMesh2STEP 自动化综合验收汇总表")
    print(_hline("┌", "┬", "┐"))
    print(_fmt(headers))
    print(_hline("├", "┼", "┤"))
    for r in rows:
        print(_fmt(r))
    print(_hline("└", "┴", "┘"))

    n_pass = sum(1 for r in results if r.status == "PASS")
    n_fail = sum(1 for r in results if r.status == "FAIL")
    verdict = "全部通过 (ALL PASS)" if n_fail == 0 else f"存在 {n_fail} 项失败 (FAILED)"
    print(f"总计结论: {verdict} | 通过: {n_pass}/{len(results)} | 失败: {n_fail} | 总耗时: {total_sec:.2f}s\n")


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="verify_all.py",
        description="Mesh2STEP 零外部依赖 5 维度自动化综合验收脚本",
    )
    parser.add_argument("--project-root", default=None, help="项目根目录（默认自动检测）")
    parser.add_argument("--json-out", default=None, help="可选：输出结构化 JSON 验收报告路径")
    args = parser.parse_args(argv)

    project_root = _resolve_project_root(args.project_root)
    if str(project_root) not in sys.path:
        sys.path.insert(0, str(project_root))

    t_start = time.perf_counter()
    results: list[CheckResult] = []

    # 维度 1：编译与依赖规范检查
    results.append(_check_compileall(project_root))
    results.append(_check_no_top_level_vtk_import(project_root))
    results.append(_check_spec_ast(project_root))
    results.append(_check_no_bnd_box_get(project_root))

    # 维度 2：多类三维几何逆向端到端实测
    geom_summary, geom_models = run_geometry_e2e_suite()
    results.append(geom_summary)

    # 维度 3：极端网格稳定性与沙箱隔离测试
    results.append(_check_degenerate_triangles())
    results.append(_check_isolated_noise())
    results.append(_check_tiny_mesh())
    results.append(_check_safe_worker_isolation())

    # 维度 4：VTK 3D 渲染管线与 UI 静态完整性检查
    results.append(_check_vtk_pipeline())
    results.append(_check_ui_ast_integrity(project_root))
    results.append(_check_runtime_ui_io_qa_smoke())

    # 维度 5：开源发布规范检查
    results.append(_check_license_and_gitignore(project_root))
    results.append(_check_docs_and_metadata(project_root))
    results.append(_check_git_repo(project_root))

    total_sec = time.perf_counter() - t_start

    sys.stdout.flush()
    _print_geometry_table(geom_models)
    _print_summary_table(results, total_sec)
    sys.stdout.flush()

    if args.json_out:
        out_p = Path(args.json_out).resolve()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "passed": all(r.status == "PASS" for r in results),
            "total_elapsed_sec": round(total_sec, 3),
            "checks": [dataclasses.asdict(r) for r in results],
            "geometry_models": [dataclasses.asdict(m) for m in geom_models],
        }
        out_p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    return 0 if all(r.status == "PASS" for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
