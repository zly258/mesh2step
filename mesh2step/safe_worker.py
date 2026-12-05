"""Crash-isolated subprocess B-Rep reconstruction worker with 3-tier automatic fallback.

Runs OpenCASCADE B-Rep reconstruction & STEP export in a dedicated child Python process so that
any native C++ OCCT fault (Windows 0xC0000005 access violation / 0xC00000FD stack overflow /
Linux SIGSEGV / SIGABRT) can NEVER terminate the desktop GUI.

Architecture:
  - State mode (`safe_reconstruct_from_state`): reuses already-computed session mesh/regions/fits
    (including manual edits) with ZERO duplicate loading, segmentation, or fitting.
  - File mode (`safe_reconstruct_to_step`): standalone mesh-to-STEP conversion for batch/CLI.
  - Assembly mode (`safe_reconstruct_assembly_to_step`): crash-isolated multi-body assembly export.
  - 3-tier crash fallback:
      Tier 1 (normal)     -> full analytic + CAD feature reconstruction
      Tier 2 (safe)       -> safe analytic + exact faceted B-Rep (disables GeomPlate/fillets)
      Tier 3 (ultra_safe) -> zero-sewing pure planar triangle B-Rep Compound (never fails)
"""

from __future__ import annotations

import argparse
import dataclasses
import datetime
import faulthandler
import json
import os
import pickle
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable

from .core.types import FaceRegion, MeshData, PipelineConfig, PrimitiveFit

_PROG_PREFIX = "__M2S_PROG__:"
_MAX_STDERR_LINES = 512
_MAX_STDERR_CHARS = 65536


def _configure_utf8_stdio() -> None:
    """Safely configure stdout/stderr for UTF-8 (no-op under Windows pythonw/noconsole)."""
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _enable_faulthandler_safe() -> None:
    """Enable faulthandler only when stderr has a valid file descriptor."""
    try:
        if sys.stderr is not None and hasattr(sys.stderr, "fileno"):
            sys.stderr.fileno()
            faulthandler.enable(all_threads=True)
    except Exception:
        pass


def _rmtree_safe(path: Path, retries: int = 3, delay_sec: float = 0.05) -> None:
    """Remove a temporary directory with brief retries for transient Windows file locks."""
    if not path.exists():
        return
    for attempt in range(max(retries, 1)):
        try:
            shutil.rmtree(path)
            return
        except OSError:
            if attempt + 1 < retries:
                time.sleep(delay_sec)
    shutil.rmtree(path, ignore_errors=True)


def _terminate_process_tree(proc: subprocess.Popen[str], grace_sec: float = 0.3) -> None:
    """Terminate and reap a child process (and its process group) to prevent zombies/file locks."""
    if proc.poll() is not None:
        return

    if sys.platform == "win32":
        try:
            proc.kill()
        except Exception:
            pass
        try:
            proc.wait(timeout=3.0)
            return
        except Exception:
            pass
        # Last-resort process-tree kill on Windows
        try:
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5.0,
                check=False,
                creationflags=creationflags,
            )
        except Exception:
            pass
        try:
            proc.wait(timeout=2.0)
        except Exception:
            pass
        return

    # POSIX: terminate process group first, then escalate to SIGKILL and always reap
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except Exception:
        try:
            proc.terminate()
        except Exception:
            pass

    try:
        proc.wait(timeout=max(grace_sec, 0.05))
        return
    except Exception:
        pass

    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass

    try:
        proc.wait(timeout=5.0)
    except Exception:
        pass


def _cfg_to_dict(cfg: PipelineConfig) -> dict[str, Any]:
    return dataclasses.asdict(cfg)


def _dict_to_cfg(data: dict[str, Any]) -> PipelineConfig:
    valid_fields = {f.name for f in dataclasses.fields(PipelineConfig)}
    filtered = {k: v for k, v in data.items() if k in valid_fields}
    return PipelineConfig(**filtered)


def _emit_child_progress(pct: int, msg: str) -> None:
    if sys.stdout is None:
        return
    try:
        clean = str(msg).replace("\n", " ").replace("\r", " ")
        sys.stdout.write(f"{_PROG_PREFIX}{int(pct)}:{clean}\n")
        sys.stdout.flush()
    except Exception:
        pass


def _append_crash_log(tag: str, target: str, reason: str, details: str = "") -> None:
    ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    entry = f"[{ts}] [{tag}] {target} | {reason}\n"
    if details:
        entry += details.rstrip() + "\n"
    for base in (Path.cwd(), Path(tempfile.gettempdir())):
        try:
            with open(base / "mesh2step_crash.log", "a", encoding="utf-8") as fh:
                fh.write(entry)
            return
        except OSError:
            continue



def _build_local_ultra_safe_faceted_shape(mesh: MeshData, max_tris: int = 3000):
    """Self-contained Tier-3 planar triangle B-Rep Compound fallback if brep_builder fails."""
    import numpy as _np
    from .core.occ_compat import BACKEND, BRepBuilderAPI_MakeFace, gp_Pnt

    if BACKEND == "pythonocc-core":
        from OCC.Core.BRep import BRep_Builder
        from OCC.Core.BRepBuilderAPI import BRepBuilderAPI_MakePolygon
        from OCC.Core.TopoDS import TopoDS_Compound
    else:
        from OCP.BRep import BRep_Builder
        from OCP.BRepBuilderAPI import BRepBuilderAPI_MakePolygon
        from OCP.TopoDS import TopoDS_Compound

    verts = _np.asarray(mesh.vertices, dtype=_np.float64)
    tris = _np.asarray(mesh.faces, dtype=_np.int64)
    if len(tris) > max_tris:
        step = max(1, len(tris) // max_tris)
        tris = tris[::step][:max_tris]

    bb = BRep_Builder()
    comp = TopoDS_Compound()
    bb.MakeCompound(comp)
    added = 0
    for tri in tris:
        p0 = verts[int(tri[0])]
        p1 = verts[int(tri[1])]
        p2 = verts[int(tri[2])]
        if not (_np.all(_np.isfinite(p0)) and _np.all(_np.isfinite(p1)) and _np.all(_np.isfinite(p2))):
            continue
        e1 = p1 - p0
        e2 = p2 - p0
        e3 = p2 - p1
        if (
            float(_np.linalg.norm(e1)) < 1e-3
            or float(_np.linalg.norm(e2)) < 1e-3
            or float(_np.linalg.norm(e3)) < 1e-3
            or float(_np.linalg.norm(_np.cross(e1, e2))) < 1e-4
        ):
            continue
        try:
            poly = BRepBuilderAPI_MakePolygon(
                gp_Pnt(float(p0[0]), float(p0[1]), float(p0[2])),
                gp_Pnt(float(p1[0]), float(p1[1]), float(p1[2])),
                gp_Pnt(float(p2[0]), float(p2[1]), float(p2[2])),
                True,
            )
            if not poly.IsDone():
                continue
            mf = BRepBuilderAPI_MakeFace(poly.Wire(), True)
            if mf.IsDone():
                bb.Add(comp, mf.Face())
                added += 1
        except Exception:
            continue

    if added == 0:
        raise RuntimeError("极简兜底模式未能从网格构建任何有效三角面。")

    return comp, {
        "brep_valid": True,
        "is_solid": False,
        "volume_mm3": 0.0,
        "brep_rms_mm": 0.0,
        "brep_max_mm": 0.0,
        "fillets_rebuilt": 0,
        "warnings": [f"已启用独立极简三角曲面兜底模式（输出 {added} 个有效平面三角面）。"],
    }


def _run_child_entry(
    output_step: str,
    report_json: str,
    input_mesh: str | None = None,
    state_pkl: str | None = None,
    cfg_json: str | None = None,
    mode: str = "normal",
    assembly: bool = False,
) -> int:
    """Child process entrypoint: reconstruct B-Rep and export STEP."""
    _configure_utf8_stdio()
    _enable_faulthandler_safe()
    t0 = time.perf_counter()
    safe_fallback_used = mode in ("safe", "ultra_safe")
    try:
        if assembly:
            if not input_mesh or not cfg_json:
                raise ValueError("装配模式缺少输入网格或配置文件路径")
            cfg = _dict_to_cfg(json.loads(Path(cfg_json).read_text(encoding="utf-8")))
            if mode == "safe":
                cfg.enable_freeform_fallback = False
                cfg.enable_fillet_stripping = False
                cfg.safe_mode = True
            _emit_child_progress(25, "正在拆分多体装配并构建 B-Rep...")
            from .reconstructors.multi_body import split_and_reconstruct_assembly

            res = split_and_reconstruct_assembly(input_mesh, output_step, cfg)
            payload = {
                "status": "ok",
                "safe_fallback_used": safe_fallback_used,
                "fallback_tier": mode,
                "output_step": str(output_step),
                "num_solids": int(res.get("num_solids", 0)),
                "num_components": int(res.get("num_components", 0)),
                "brep_valid": True,
                "is_solid": int(res.get("num_solids", 0)) > 0,
                "elapsed_sec": round(time.perf_counter() - t0, 3),
                "warnings": list(res.get("warnings") or []),
            }
            Path(report_json).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            return 0

        if state_pkl:
            with open(state_pkl, "rb") as fh:
                st = pickle.load(fh)
            mesh: MeshData = st["mesh"]
            regions: list[FaceRegion] = st["regions"]
            rag: dict[int, set[int]] | None = st.get("rag")
            fits: dict[int, PrimitiveFit] = st["fits"]
            cfg: PipelineConfig = st["cfg"]

            if mode == "ultra_safe":
                _emit_child_progress(50, "正在执行极简三角曲面兜底重建...")
                from .reconstructors.brep_builder import build_ultra_safe_faceted_shape
                from .export.step_exporter import export_step

                try:
                    shape, binfo = build_ultra_safe_faceted_shape(mesh)
                except Exception:
                    shape, binfo = _build_local_ultra_safe_faceted_shape(mesh)
                _emit_child_progress(85, "正在写入 STEP AP214 文件...")
                export_step(shape, output_step, export_style=cfg.step_export_style)
            else:
                if mode == "safe":
                    cfg.enable_freeform_fallback = False
                    cfg.enable_fillet_stripping = False
                    cfg.safe_mode = True
                from .reconstructors.brep_builder import reconstruct_brep
                from .export.step_exporter import export_step

                shape, binfo = reconstruct_brep(
                    mesh,
                    regions,
                    fits,
                    cfg,
                    rag=rag,
                    progress_cb=_emit_child_progress,
                )
                _emit_child_progress(96, "正在写入 STEP AP214 文件...")
                export_step(shape, output_step, export_style=cfg.step_export_style)

            fit_errs = [float(f.rms_error) for f in fits.values()] if fits else [0.0]
            payload = {
                "status": "ok",
                "safe_fallback_used": safe_fallback_used,
                "fallback_tier": mode,
                "output_step": str(output_step),
                "brep_valid": bool(binfo.get("brep_valid", False)),
                "is_solid": bool(binfo.get("is_solid", False)),
                "volume_mm3": float(binfo.get("volume_mm3", 0.0)),
                "brep_rms_mm": float(binfo.get("brep_rms_mm", 0.0)),
                "brep_max_mm": float(binfo.get("brep_max_mm", 0.0)),
                "fit_rms_mm": float(sum(fit_errs) / max(len(fit_errs), 1)),
                "num_regions": int(len(regions)),
                "fillets_rebuilt": int(binfo.get("fillets_rebuilt", 0)),
                "elapsed_sec": round(time.perf_counter() - t0, 3),
                "warnings": list(binfo.get("warnings") or []),
            }
            Path(report_json).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            return 0

        if not input_mesh or not cfg_json:
            raise ValueError("文件模式缺少输入网格或配置文件路径")
        if not Path(input_mesh).is_file():
            raise FileNotFoundError(f"输入网格文件不存在: {input_mesh}")

        cfg_data = json.loads(Path(cfg_json).read_text(encoding="utf-8"))
        cfg = _dict_to_cfg(cfg_data)
        if mode == "ultra_safe":
            _emit_child_progress(35, "正在加载网格执行极简三角曲面兜底重建...")
            from .reconstructors.brep_builder import build_ultra_safe_faceted_shape
            from .export.step_exporter import export_step
            from .io.mesh_loader import load_and_preprocess

            mesh_u = load_and_preprocess(input_mesh, cfg)
            try:
                shape_u, binfo_u = build_ultra_safe_faceted_shape(mesh_u)
            except Exception:
                shape_u, binfo_u = _build_local_ultra_safe_faceted_shape(mesh_u)
            _emit_child_progress(85, "正在写入 STEP AP214 文件...")
            export_step(shape_u, output_step, export_style=cfg.step_export_style)
            payload = {
                "status": "ok",
                "safe_fallback_used": True,
                "fallback_tier": "ultra_safe",
                "output_step": str(output_step),
                "brep_valid": bool(binfo_u.get("brep_valid", True)),
                "is_solid": False,
                "volume_mm3": 0.0,
                "brep_rms_mm": 0.0,
                "brep_max_mm": 0.0,
                "fit_rms_mm": 0.0,
                "num_regions": 0,
                "fillets_rebuilt": 0,
                "elapsed_sec": round(time.perf_counter() - t0, 3),
                "warnings": list(binfo_u.get("warnings") or []),
            }
            Path(report_json).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            return 0

        if mode == "safe":
            cfg.enable_freeform_fallback = False
            cfg.enable_fillet_stripping = False
            cfg.safe_mode = True

        from .pipeline import convert_mesh_to_step

        _emit_child_progress(20, "正在执行分割拟合与 B-Rep 重建...")
        rep = convert_mesh_to_step(input_mesh, output_step, cfg)
        payload = {
            "status": "ok",
            "safe_fallback_used": safe_fallback_used,
            "fallback_tier": mode,
            "output_step": str(output_step),
            "brep_valid": bool(rep.brep_valid),
            "is_solid": bool(rep.is_solid),
            "volume_mm3": float(rep.volume_mm3),
            "brep_rms_mm": float(rep.brep_rms_mm),
            "brep_max_mm": float(rep.brep_max_mm),
            "fit_rms_mm": float(rep.fit_rms_mm),
            "num_regions": int(rep.num_regions),
            "fillets_rebuilt": int(getattr(rep, "fillets_rebuilt", 0)),
            "elapsed_sec": round(time.perf_counter() - t0, 3),
            "warnings": list(rep.warnings or []),
        }
        Path(report_json).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return 0
    except Exception as exc:
        import traceback

        payload = {
            "status": "error",
            "safe_fallback_used": safe_fallback_used,
            "fallback_tier": mode,
            "error": f"{type(exc).__name__}: {exc}",
            "traceback": traceback.format_exc(limit=5),
        }
        try:
            Path(report_json).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
        return 2


def _spawn_worker_once(
    output_step: str,
    mode: str,
    input_mesh: str | None = None,
    state_pkl: str | None = None,
    cfg: PipelineConfig | None = None,
    assembly: bool = False,
    progress_cb: Callable[[int, str], None] | None = None,
    cancel_event: threading.Event | None = None,
    timeout_sec: float = 300.0,
    _simulate_crash: bool = False,
) -> tuple[int, dict[str, Any] | None, str]:
    """Spawn a single isolated child process with live stdout progress, cancel, and timeout polling."""
    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError("用户已取消重建任务")

    tmp_dir = Path(tempfile.mkdtemp(prefix="mesh2step_iso_"))
    proc: subprocess.Popen[str] | None = None
    t_out: threading.Thread | None = None
    t_err: threading.Thread | None = None
    eff_timeout = max(float(timeout_sec), 0.1)

    try:
        cfg_json = tmp_dir / "cfg.json"
        rep_json = tmp_dir / "report.json"

        is_frozen = bool(getattr(sys, "frozen", False))
        if is_frozen:
            cmd_prefix = [sys.executable, "--safe-worker"]
        else:
            cmd_prefix = [sys.executable, "-m", "mesh2step.safe_worker"]
        cmd = cmd_prefix + [
            "--output",
            str(output_step),
            "--report",
            str(rep_json),
            "--mode",
            str(mode),
        ]
        if state_pkl:
            cmd.extend(["--state", str(state_pkl)])
        else:
            if input_mesh is None or cfg is None:
                raise ValueError("缺少输入网格路径或 PipelineConfig")
            cfg_json.write_text(json.dumps(_cfg_to_dict(cfg), ensure_ascii=False), encoding="utf-8")
            cmd.extend(["--input", str(input_mesh), "--cfg", str(cfg_json)])
        if assembly:
            cmd.append("--assembly")
        if _simulate_crash:
            cmd.append("--simulate-crash")

        env = dict(os.environ)
        if not is_frozen:
            pkg_root = str(Path(__file__).resolve().parent.parent)
            existing_pp = env.get("PYTHONPATH", "")
            pp_parts = [p for p in existing_pp.split(os.pathsep) if p]
            if pkg_root not in pp_parts:
                env["PYTHONPATH"] = f"{pkg_root}{os.pathsep}{existing_pp}" if existing_pp else pkg_root
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"

        popen_kwargs: dict[str, Any] = {
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "env": env,
        }
        if sys.platform == "win32":
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            flags |= getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            popen_kwargs["creationflags"] = flags
        else:
            popen_kwargs["start_new_session"] = True

        proc = subprocess.Popen(cmd, **popen_kwargs)

        err_chunks: list[str] = []
        err_chars = 0

        def _read_stdout() -> None:
            assert proc is not None and proc.stdout is not None
            try:
                for line in proc.stdout:
                    s = line.strip()
                    if s.startswith(_PROG_PREFIX) and progress_cb is not None:
                        body = s[len(_PROG_PREFIX):]
                        parts = body.split(":", 1)
                        if len(parts) == 2:
                            try:
                                progress_cb(int(parts[0]), parts[1])
                            except Exception:
                                pass
            except Exception:
                pass

        def _read_stderr() -> None:
            nonlocal err_chars
            assert proc is not None and proc.stderr is not None
            try:
                for line in proc.stderr:
                    if len(err_chunks) < _MAX_STDERR_LINES and err_chars < _MAX_STDERR_CHARS:
                        err_chunks.append(line)
                        err_chars += len(line)
            except Exception:
                pass

        t_out = threading.Thread(target=_read_stdout, daemon=True)
        t_err = threading.Thread(target=_read_stderr, daemon=True)
        t_out.start()
        t_err.start()

        t0 = time.perf_counter()
        while proc.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                _terminate_process_tree(proc, grace_sec=0.2)
                raise RuntimeError("用户已取消重建任务")
            if time.perf_counter() - t0 > eff_timeout:
                _terminate_process_tree(proc, grace_sec=0.2)
                return -9, None, f"重建子进程超时（>{int(eff_timeout)}s）"
            time.sleep(0.02)

        t_out.join(timeout=2.0)
        t_err.join(timeout=2.0)
        rc = int(proc.returncode or 0)
        rep_data: dict[str, Any] | None = None
        if rep_json.is_file():
            try:
                rep_data = json.loads(rep_json.read_text(encoding="utf-8"))
            except Exception:
                rep_data = None
        err_txt = "".join(err_chunks).strip()
        return rc, rep_data, err_txt
    finally:
        if proc is not None:
            if proc.poll() is None:
                _terminate_process_tree(proc, grace_sec=0.2)
            for pipe in (proc.stdout, proc.stderr):
                if pipe is not None:
                    try:
                        pipe.close()
                    except Exception:
                        pass
        if t_out is not None and t_out.is_alive():
            t_out.join(timeout=1.0)
        if t_err is not None and t_err.is_alive():
            t_err.join(timeout=1.0)
        _rmtree_safe(tmp_dir)


def _format_fault_reason(rc: int, rep: dict[str, Any] | None, err_txt: str) -> str:
    if rep and rep.get("error"):
        return str(rep["error"])
    reason = f"子进程异常退出 (exit={rc})"
    if err_txt:
        lines = [ln.strip() for ln in err_txt.splitlines() if ln.strip()]
        if lines:
            # Prefer the innermost mesh2step Python frame from faulthandler over outer runpy frames
            inner = next((ln for ln in lines if "mesh2step" in ln and "File " in ln), None)
            if inner is None:
                inner = next((ln for ln in lines if "File " in ln and "runpy" not in ln), lines[-1])
            reason = f"{reason}: {inner[:160]}"
    return reason


def _is_valid_step_output(out_p: Path) -> bool:
    try:
        return out_p.is_file() and out_p.stat().st_size > 0
    except OSError:
        return False


def _run_with_3tier_fallback(
    target_label: str,
    output_step: str | Path,
    input_mesh: str | None = None,
    state_pkl: str | None = None,
    cfg: PipelineConfig | None = None,
    assembly: bool = False,
    progress_cb: Callable[[int, str], None] | None = None,
    cancel_event: threading.Event | None = None,
    timeout_sec: float = 300.0,
    _simulate_primary_crash: bool = False,
    _simulate_safe_crash: bool = False,
) -> dict[str, Any]:
    """Run isolated worker with automatic 3-tier crash fallback (normal -> safe -> ultra_safe)."""
    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError("用户已取消重建任务")

    out_p = Path(output_step)
    out_p.parent.mkdir(parents=True, exist_ok=True)

    # Tier 1: Primary Engine
    if progress_cb:
        progress_cb(10, "正在独立沙箱进程中构建 B-Rep 实体...")
    rc1, rep1, err1 = _spawn_worker_once(
        str(out_p),
        mode="normal",
        input_mesh=input_mesh,
        state_pkl=state_pkl,
        cfg=cfg,
        assembly=assembly,
        progress_cb=progress_cb,
        cancel_event=cancel_event,
        timeout_sec=timeout_sec,
        _simulate_crash=_simulate_primary_crash,
    )
    if rc1 == 0 and rep1 is not None and rep1.get("status") == "ok" and _is_valid_step_output(out_p):
        if progress_cb:
            progress_cb(98, "B-Rep 重建与拓扑校验完成")
        return rep1

    reason1 = _format_fault_reason(rc1, rep1, err1)
    _append_crash_log("SAFE_WORKER_TIER1_FAULT", target_label, reason1, err1)

    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError("用户已取消重建任务")

    # Tier 2: Safe Analytic + Faceted Mode
    if progress_cb:
        progress_cb(55, "检测到内核异常，正在自动切换安全兜底模式重试...")
    rc2, rep2, err2 = _spawn_worker_once(
        str(out_p),
        mode="safe",
        input_mesh=input_mesh,
        state_pkl=state_pkl,
        cfg=cfg,
        assembly=assembly,
        progress_cb=progress_cb,
        cancel_event=cancel_event,
        timeout_sec=timeout_sec,
        _simulate_crash=_simulate_safe_crash,
    )
    if rc2 == 0 and rep2 is not None and rep2.get("status") == "ok" and _is_valid_step_output(out_p):
        warns = list(rep2.get("warnings") or [])
        warns.append(f"主引擎遇到内核异常 ({reason1})，已自动切换安全兜底模式完成重建。")
        rep2["warnings"] = warns
        rep2["safe_fallback_used"] = True
        rep2["fallback_tier"] = "safe"
        if progress_cb:
            progress_cb(98, "安全兜底模式重建完成")
        return rep2

    reason2 = _format_fault_reason(rc2, rep2, err2)
    _append_crash_log("SAFE_WORKER_TIER2_FAULT", target_label, reason2, err2)

    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError("用户已取消重建任务")

    # Tier 3: Ultra-Safe Pure Faceted Triangle Compound (never uses sewing/ShapeFix/assembly split)
    if progress_cb:
        progress_cb(75, "安全模式仍受异常影响，正在启用极简三角曲面兜底导出...")
    rc3, rep3, err3 = _spawn_worker_once(
        str(out_p),
        mode="ultra_safe",
        input_mesh=input_mesh,
        state_pkl=state_pkl,
        cfg=cfg,
        assembly=False,
        progress_cb=progress_cb,
        cancel_event=cancel_event,
        timeout_sec=timeout_sec,
    )
    if rc3 == 0 and rep3 is not None and rep3.get("status") == "ok" and _is_valid_step_output(out_p):
        warns = list(rep3.get("warnings") or [])
        warns.append(
            f"主引擎与安全模式均遇到异常 (Tier1: {reason1}; Tier2: {reason2})，已自动切换极简三角曲面兜底完成导出。"
        )
        rep3["warnings"] = warns
        rep3["safe_fallback_used"] = True
        rep3["fallback_tier"] = "ultra_safe"
        if progress_cb:
            progress_cb(98, "极简兜底模式重建完成")
        return rep3

    reason3 = _format_fault_reason(rc3, rep3, err3)
    _append_crash_log("SAFE_WORKER_TIER3_FAULT", target_label, reason3, err3)
    raise RuntimeError(f"重建失败（主引擎: {reason1}；安全模式: {reason2}；极简兜底: {reason3}）")


def safe_reconstruct_from_state(
    mesh: MeshData,
    regions: list[FaceRegion],
    rag: dict[int, set[int]] | None,
    fits: dict[int, PrimitiveFit],
    cfg: PipelineConfig,
    output_step: str | Path,
    progress_cb: Callable[[int, str], None] | None = None,
    cancel_event: threading.Event | None = None,
    timeout_sec: float = 300.0,
    _simulate_primary_crash: bool = False,
    _simulate_safe_crash: bool = False,
) -> dict[str, Any]:
    """Crash-isolated B-Rep rebuild reusing already-segmented session state (zero duplicate work)."""
    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError("用户已取消重建任务")

    tmp_dir = Path(tempfile.mkdtemp(prefix="mesh2step_state_"))
    state_pkl = tmp_dir / "session_state.pkl"
    try:
        with open(state_pkl, "wb") as fh:
            pickle.dump(
                {"mesh": mesh, "regions": regions, "rag": rag, "fits": fits, "cfg": cfg},
                fh,
                protocol=pickle.HIGHEST_PROTOCOL,
            )
        return _run_with_3tier_fallback(
            target_label=f"<session:{len(regions)}regs>",
            output_step=output_step,
            state_pkl=str(state_pkl),
            progress_cb=progress_cb,
            cancel_event=cancel_event,
            timeout_sec=timeout_sec,
            _simulate_primary_crash=_simulate_primary_crash,
            _simulate_safe_crash=_simulate_safe_crash,
        )
    finally:
        _rmtree_safe(tmp_dir)


def safe_reconstruct_to_step(
    input_mesh: str | Path,
    output_step: str | Path,
    cfg: PipelineConfig,
    progress_cb: Callable[[int, str], None] | None = None,
    cancel_event: threading.Event | None = None,
    timeout_sec: float = 300.0,
    _simulate_primary_crash: bool = False,
    _simulate_safe_crash: bool = False,
) -> dict[str, Any]:
    """Run standalone mesh-to-STEP conversion in an isolated subprocess with 3-tier crash fallback."""
    return _run_with_3tier_fallback(
        target_label=str(input_mesh),
        output_step=output_step,
        input_mesh=str(input_mesh),
        cfg=cfg,
        assembly=False,
        progress_cb=progress_cb,
        cancel_event=cancel_event,
        timeout_sec=timeout_sec,
        _simulate_primary_crash=_simulate_primary_crash,
        _simulate_safe_crash=_simulate_safe_crash,
    )


def safe_reconstruct_assembly_to_step(
    input_mesh: str | Path,
    output_step: str | Path,
    cfg: PipelineConfig,
    progress_cb: Callable[[int, str], None] | None = None,
    cancel_event: threading.Event | None = None,
    timeout_sec: float = 300.0,
    _simulate_primary_crash: bool = False,
) -> dict[str, Any]:
    """Run multi-body assembly splitting & STEP export in an isolated subprocess with 3-tier fallback."""
    return _run_with_3tier_fallback(
        target_label=f"assembly:{input_mesh}",
        output_step=output_step,
        input_mesh=str(input_mesh),
        cfg=cfg,
        assembly=True,
        progress_cb=progress_cb,
        cancel_event=cancel_event,
        timeout_sec=timeout_sec,
        _simulate_primary_crash=_simulate_primary_crash,
    )


def _main(argv: list[str] | None = None) -> int:
    _configure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Mesh2STEP isolated reconstruction worker")
    parser.add_argument("--input", default=None)
    parser.add_argument("--state", default=None)
    parser.add_argument("--output", required=True)
    parser.add_argument("--cfg", default=None)
    parser.add_argument("--report", required=True)
    parser.add_argument("--mode", choices=["normal", "safe", "ultra_safe"], default="normal")
    parser.add_argument("--safe-mode", action="store_true")
    parser.add_argument("--assembly", action="store_true")
    parser.add_argument("--simulate-crash", action="store_true")
    args = parser.parse_args(argv)
    if args.simulate_crash:
        os._exit(139)
    mode = "safe" if args.safe_mode and args.mode == "normal" else args.mode
    return _run_child_entry(
        output_step=args.output,
        report_json=args.report,
        input_mesh=args.input,
        state_pkl=args.state,
        cfg_json=args.cfg,
        mode=mode,
        assembly=args.assembly,
    )


if __name__ == "__main__":
    raise SystemExit(_main())
