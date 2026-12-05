#!/usr/bin/env python3
"""Mesh2STEP V7.0 一键全量自动化验证脚本 (scripts/verify_all.py).

执行以下 4 个阶段的端到端验证并输出中文结果评分表：
  1. Python 字节码语法检查 (py_compile)
  2. V7.0 全功能自动化测试套件 (pytest)
  3. 真实工业大模型基准测试 (球罐盘梯平台.stl，可选/未找到时自动跳过)
  4. 离屏 GUI 启动与渲染截图捕获 (QT_QPA_PLATFORM=offscreen)
"""

from __future__ import annotations

import argparse
import dataclasses
import os
import py_compile
import re
import subprocess
import sys
import tempfile
import time
import unicodedata
from pathlib import Path


@dataclasses.dataclass
class CheckResult:
    name: str
    status: str  # "PASS" | "FAIL" | "SKIP"
    elapsed_sec: float
    detail: str


def _display_width(text: str) -> int:
    """Calculate terminal display width accounting for East Asian wide characters."""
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
    env_root = os.environ.get("MESH2STEP_ROOT", "").strip()
    if env_root and Path(env_root).is_dir():
        return Path(env_root).resolve()
    script_dir = Path(__file__).resolve().parent
    if (script_dir.parent / "mesh2step").is_dir():
        return script_dir.parent
    if (Path.cwd() / "mesh2step").is_dir():
        return Path.cwd().resolve()
    return script_dir


def _resolve_suite_path(project_root: Path, explicit_suite: str | None) -> Path | None:
    if explicit_suite:
        p = Path(explicit_suite).resolve()
        return p if p.is_file() else None
    candidates = [
        project_root / "tests" / "test_v7_full_suite.py",
        Path(__file__).resolve().parent / "test_v7_full_suite.py",
        Path.cwd() / "tests" / "test_v7_full_suite.py",
        Path.cwd() / "test_v7_full_suite.py",
    ]
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def _locate_benchmark_stl(project_root: Path, explicit_stl: str | None) -> Path | None:
    if explicit_stl:
        p = Path(explicit_stl).resolve()
        return p if p.is_file() else None
    env_stl = os.environ.get("MESH2STEP_BENCHMARK_STL", "").strip()
    if env_stl and Path(env_stl).is_file():
        return Path(env_stl).resolve()
    candidates = [
        project_root / "球罐盘梯平台.stl",
        project_root / "data" / "球罐盘梯平台.stl",
        project_root / "samples" / "球罐盘梯平台.stl",
        Path.cwd() / "球罐盘梯平台.stl",
    ]
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def _build_env(project_root: Path) -> dict[str, str]:
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    existing_pp = env.get("PYTHONPATH", "")
    root_str = str(project_root)
    if root_str not in existing_pp.split(os.pathsep):
        env["PYTHONPATH"] = f"{root_str}{os.pathsep}{existing_pp}" if existing_pp else root_str
    return env


def run_py_compile(project_root: Path, suite_path: Path | None) -> CheckResult:
    """Stage 1: Compile all Python source files under mesh2step/, tests/, and scripts/."""
    t0 = time.perf_counter()
    py_files: set[Path] = set()
    for sub in ("mesh2step", "tests", "scripts"):
        d = project_root / sub
        if d.is_dir():
            for fp in d.rglob("*.py"):
                if "__pycache__" not in fp.parts:
                    py_files.add(fp)
    py_files.add(Path(__file__).resolve())
    if suite_path is not None:
        py_files.add(suite_path)

    errors: list[str] = []
    with tempfile.TemporaryDirectory(prefix="mesh2step_pyc_") as tmp_dir:
        for idx, fp in enumerate(sorted(py_files)):
            cfile = str(Path(tmp_dir) / f"m_{idx}.pyc")
            try:
                py_compile.compile(str(fp), cfile=cfile, doraise=True)
            except py_compile.PyCompileError as exc:
                errors.append(f"{fp.name}: {exc.msg}")

    elapsed = time.perf_counter() - t0
    if errors:
        return CheckResult(
            name="1. 语法编译检查 (py_compile)",
            status="FAIL",
            elapsed_sec=elapsed,
            detail=f"{len(errors)}/{len(py_files)} 个文件失败: {errors[0]}",
        )
    return CheckResult(
        name="1. 语法编译检查 (py_compile)",
        status="PASS",
        elapsed_sec=elapsed,
        detail=f"全部 {len(py_files)} 个 .py 文件零语法错误",
    )


def run_pytest_suite(
    project_root: Path,
    suite_path: Path | None,
    env: dict[str, str],
    extra_args: list[str],
    skip_benchmark: bool,
) -> CheckResult:
    """Stage 2: Execute V7.0 full pytest verification suite."""
    t0 = time.perf_counter()
    if suite_path is None:
        return CheckResult(
            name="2. V7.0 全功能测试 (pytest)",
            status="FAIL",
            elapsed_sec=0.0,
            detail="未找到 test_v7_full_suite.py",
        )

    cmd = [sys.executable, "-m", "pytest", str(suite_path), "-v", "--tb=short", "-o", "markers=industrial_benchmark: real industrial STL benchmark"]
    if skip_benchmark:
        cmd.extend(["-m", "not industrial_benchmark"])
    cmd.extend(extra_args)

    proc = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)
    elapsed = time.perf_counter() - t0
    combined = (proc.stdout or "") + "\n" + (proc.stderr or "")

    # Parse pytest summary counts
    passed = sum(int(m) for m in re.findall(r"(\d+)\s+passed", combined))
    failed = sum(int(m) for m in re.findall(r"(\d+)\s+failed", combined))
    errors = sum(int(m) for m in re.findall(r"(\d+)\s+error", combined))
    skipped = sum(int(m) for m in re.findall(r"(\d+)\s+skipped", combined))

    summary = f"通过 {passed} / 失败 {failed + errors} / 跳过 {skipped}"
    if proc.returncode != 0:
        # Print concise diagnostic tail on failure
        tail_lines = [ln for ln in combined.strip().splitlines() if ln.strip()][-15:]
        print("\n[pytest 失败详情]")
        print("\n".join(tail_lines))
        return CheckResult(
            name="2. V7.0 全功能测试 (pytest)",
            status="FAIL",
            elapsed_sec=elapsed,
            detail=f"{summary} (退出码 {proc.returncode})",
        )
    return CheckResult(
        name="2. V7.0 全功能测试 (pytest)",
        status="PASS",
        elapsed_sec=elapsed,
        detail=summary,
    )


def run_real_benchmark(
    project_root: Path,
    stl_path: Path | None,
    env: dict[str, str],
    skip_benchmark: bool,
) -> CheckResult:
    """Stage 3: Optional real industrial model benchmark (球罐盘梯平台.stl)."""
    if skip_benchmark:
        return CheckResult(
            name="3. 真实工业模型基准 (球罐盘梯)",
            status="SKIP",
            elapsed_sec=0.0,
            detail="已通过 --skip-benchmark 跳过",
        )
    if stl_path is None:
        return CheckResult(
            name="3. 真实工业模型基准 (球罐盘梯)",
            status="SKIP",
            elapsed_sec=0.0,
            detail="未检测到 球罐盘梯平台.stl（可用 --stl 指定）",
        )

    t0 = time.perf_counter()
    bench_code = r"""
import os, shutil, sys, tempfile, time
from pathlib import Path
from mesh2step.export.step_exporter import export_step
from mesh2step.reconstructors.brep_builder import reconstruct_brep
from mesh2step.core.occ_compat import BACKEND, BRepCheck_Analyzer, IFSelect_RetDone, ShapeFix_Shape
from mesh2step.session import ReverseEngineeringSession
from mesh2step.core.types import PipelineConfig

if BACKEND == "pythonocc-core":
    from OCC.Core.STEPControl import STEPControl_Reader
else:
    from OCP.STEPControl import STEPControl_Reader

stl_path = Path(sys.argv[1])
cfg = PipelineConfig.from_preset("steel_piping") if hasattr(PipelineConfig, "from_preset") else PipelineConfig(
    sharp_angle_deg=36.0, rms_threshold_mm=0.15, sewing_tolerance_mm=0.2
)

with tempfile.TemporaryDirectory(prefix="mesh2step_bench_") as td:
    out_stp = Path(td) / "bench_out.stp"
    t0 = time.perf_counter()
    sess = ReverseEngineeringSession(cfg)
    sess.load_mesh(stl_path, cfg)
    shape, _info = reconstruct_brep(sess.mesh, sess.regions, sess.fits, cfg, rag=sess.rag)
    export_step(shape, out_stp)
    pipe_sec = time.perf_counter() - t0

    t1 = time.perf_counter()
    reader = STEPControl_Reader()
    st = reader.ReadFile(str(out_stp))
    assert st == IFSelect_RetDone, f"ReadFile failed: {st}"
    assert reader.TransferRoots() > 0, "TransferRoots == 0"
    sh = reader.OneShape()
    sf = ShapeFix_Shape(sh)
    sf.Perform()
    sh = sf.Shape()
    mayo_sec = time.perf_counter() - t1
    whole_valid = bool(BRepCheck_Analyzer(sh).IsValid())
    print(f"RESULT|{whole_valid}|{pipe_sec:.2f}|{mayo_sec:.2f}|{len(sess.regions)}")
    ok = whole_valid and pipe_sec < 15.0 and mayo_sec < 5.0
    raise SystemExit(0 if ok else 2)
"""
    proc = subprocess.run(
        [sys.executable, "-c", bench_code, str(stl_path)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    elapsed = time.perf_counter() - t0
    m = re.search(r"RESULT\|(True|False)\|([\d.]+)\|([\d.]+)\|(\d+)", proc.stdout or "")
    if proc.returncode == 0 and m:
        whole_valid, pipe_s, mayo_s, n_reg = m.groups()
        return CheckResult(
            name="3. 真实工业模型基准 (球罐盘梯)",
            status="PASS",
            elapsed_sec=elapsed,
            detail=f"WholeValid={whole_valid}, 管线={pipe_s}s(<15s), Read+Fix={mayo_s}s(<5s), 区域={n_reg}",
        )
    detail = (
        f"WholeValid={m.group(1)}, 管线={m.group(2)}s, Read+Fix={m.group(3)}s"
        if m
        else ((proc.stderr or proc.stdout or "未知错误").strip().splitlines()[-1][:80])
    )
    return CheckResult(
        name="3. 真实工业模型基准 (球罐盘梯)",
        status="FAIL",
        elapsed_sec=elapsed,
        detail=detail,
    )


def run_gui_screenshot(
    project_root: Path,
    screenshot_dir: Path,
    env: dict[str, str],
    skip_gui: bool,
) -> CheckResult:
    """Stage 4: Offscreen PySide6 MainWindow smoke launch & PNG screenshot capture."""
    if skip_gui:
        return CheckResult(
            name="4. 离屏 GUI 渲染截图捕获",
            status="SKIP",
            elapsed_sec=0.0,
            detail="已通过 --skip-gui 跳过",
        )

    t0 = time.perf_counter()
    screenshot_dir.mkdir(parents=True, exist_ok=True)
    out_png = screenshot_dir / "gui_v7_verify.png"

    gui_code = r"""
import os, sys, tempfile
from pathlib import Path
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from mesh2step.core.occ_compat import BRepMesh_IncrementalMesh, BRepPrimAPI_MakeCylinder, StlAPI_Writer
from mesh2step.ui.fluent_theme import configure_fluent_app
from mesh2step.ui.main_window import MainWindow
from mesh2step.ui.qt_compat import QtWidgets

out_png = Path(sys.argv[1])
app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
configure_fluent_app(app)

with tempfile.TemporaryDirectory(prefix="mesh2step_gui_") as td:
    stl_path = Path(td) / "demo_cyl.stl"
    shp = BRepPrimAPI_MakeCylinder(15.0, 40.0).Shape()
    BRepMesh_IncrementalMesh(shp, 0.05, False, 0.15, True).Perform()
    w = StlAPI_Writer()
    if hasattr(w, "SetASCIIMode"):
        w.SetASCIIMode(False)
    else:
        w.ASCIIMode = False
    w.Write(shp, str(stl_path))

    win = MainWindow()
    win.resize(1340, 820)
    win.show()
    win.load_mesh_file(stl_path, synchronous=True)
    app.processEvents()
    pix = win.grab()
    ok = pix.save(str(out_png))
    w_px, h_px = pix.width(), pix.height()
    ortho = win.viewport.is_parallel_projection()
    win.close()
    app.processEvents()
    assert ok and out_png.exists() and out_png.stat().st_size > 10_000, "Screenshot save failed"
    assert w_px >= 1000 and h_px >= 700, f"Unexpected size {w_px}x{h_px}"
    assert ortho is True, "Viewport not orthographic"
    print(f"SCREENSHOT|{w_px}x{h_px}|{out_png.stat().st_size}|{out_png}")
"""
    proc = subprocess.run(
        [sys.executable, "-c", gui_code, str(out_png)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    elapsed = time.perf_counter() - t0
    m = re.search(r"SCREENSHOT\|(\d+x\d+)\|(\d+)\|(.+)", proc.stdout or "")
    if proc.returncode == 0 and m:
        dims, n_bytes, png_path = m.groups()
        kb = int(n_bytes) / 1024.0
        return CheckResult(
            name="4. 离屏 GUI 渲染截图捕获",
            status="PASS",
            elapsed_sec=elapsed,
            detail=f"{dims} ({kb:.1f} KB) -> {Path(png_path).name}",
        )
    err_tail = ((proc.stderr or proc.stdout or "未知错误").strip().splitlines() or ["未知错误"])[-1][:80]
    return CheckResult(
        name="4. 离屏 GUI 渲染截图捕获",
        status="FAIL",
        elapsed_sec=elapsed,
        detail=err_tail,
    )


def print_scorecard(results: list[CheckResult], total_sec: float) -> None:
    """Render a crisp CJK-aligned Chinese pass/fail scorecard table."""
    status_labels = {"PASS": "通过 (PASS)", "FAIL": "失败 (FAIL)", "SKIP": "跳过 (SKIP)"}
    rows = [
        (r.name, status_labels.get(r.status, r.status), f"{r.elapsed_sec:.2f}s", r.detail)
        for r in results
    ]
    headers = ("检验项目", "状态", "耗时", "详情")

    col_w = [
        max(_display_width(headers[i]), *( _display_width(row[i]) for row in rows )) + 2
        for i in range(4)
    ]

    def _hline(left: str, mid: str, right: str, fill: str = "─") -> str:
        return left + mid.join(fill * w for w in col_w) + right

    def _fmt_row(cols: tuple[str, str, str, str]) -> str:
        c0 = " " + _pad_cjk(cols[0], col_w[0] - 2, "left") + " "
        c1 = " " + _pad_cjk(cols[1], col_w[1] - 2, "center") + " "
        c2 = " " + _pad_cjk(cols[2], col_w[2] - 2, "right") + " "
        c3 = " " + _pad_cjk(cols[3], col_w[3] - 2, "left") + " "
        return f"│{c0}│{c1}│{c2}│{c3}│"

    print("\nMesh2STEP V7.0 全量自动化验证评分表")
    print(_hline("┌", "┬", "┐"))
    print(_fmt_row(headers))
    print(_hline("├", "┼", "┤"))
    for row in rows:
        print(_fmt_row(row))
    print(_hline("└", "┴", "┘"))

    n_pass = sum(1 for r in results if r.status == "PASS")
    n_fail = sum(1 for r in results if r.status == "FAIL")
    n_skip = sum(1 for r in results if r.status == "SKIP")
    verdict = "全部通过" if n_fail == 0 else "存在失败项"
    print(f"总计结论: {verdict} | 通过: {n_pass} | 失败: {n_fail} | 跳过: {n_skip} | 总耗时: {total_sec:.2f}s\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="verify_all.py",
        description="Mesh2STEP V7.0 一键自动化验证脚本（语法检查 + pytest + 工业基准 + 离屏 GUI 截图）",
    )
    parser.add_argument("--project-root", default=None, help="Mesh2STEP 项目根目录（默认自动检测）")
    parser.add_argument("--suite", default=None, help="test_v7_full_suite.py 路径（默认自动检测）")
    parser.add_argument("--stl", default=None, help="可选：指定 球罐盘梯平台.stl 路径用于工业基准测试")
    parser.add_argument(
        "--screenshot-dir",
        default=None,
        help="离屏 GUI 截图输出目录（默认使用系统临时目录）",
    )
    parser.add_argument("--skip-benchmark", action="store_true", help="跳过真实工业模型基准测试")
    parser.add_argument("--skip-gui", action="store_true", help="跳过离屏 GUI 截图捕获")
    parser.add_argument("--pytest-args", nargs=argparse.REMAINDER, default=[], help="透传给 pytest 的附加参数")
    args = parser.parse_args(argv)

    t_start = time.perf_counter()
    project_root = _resolve_project_root(args.project_root)
    suite_path = _resolve_suite_path(project_root, args.suite)
    stl_path = _locate_benchmark_stl(project_root, args.stl)
    env = _build_env(project_root)
    if stl_path is not None:
        env["MESH2STEP_BENCHMARK_STL"] = str(stl_path)

    shot_dir = (
        Path(args.screenshot_dir).resolve()
        if args.screenshot_dir
        else Path(tempfile.gettempdir()) / "mesh2step_v7_verify_screenshots"
    )

    results = [
        run_py_compile(project_root, suite_path),
        run_pytest_suite(project_root, suite_path, env, args.pytest_args, args.skip_benchmark),
        run_real_benchmark(project_root, stl_path, env, args.skip_benchmark),
        run_gui_screenshot(project_root, shot_dir, env, args.skip_gui),
    ]
    total_sec = time.perf_counter() - t_start
    print_scorecard(results, total_sec)
    return 0 if all(r.status != "FAIL" for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
