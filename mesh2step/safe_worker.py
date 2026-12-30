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
      Tier 3 (ultra_safe) -> bounded zero-sewing planar source reference (may refuse unsafe inputs)
"""

from __future__ import annotations

import argparse
import dataclasses
import datetime
import faulthandler
import json
import os
import pickle
import re
import queue
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable

from .core.types import FaceRegion, MeshData, PipelineConfig, PrimitiveFit, PrimitiveType

_PROG_PREFIX = "__M2S_PROG__:"
_DONE_PREFIX = "__M2S_DONE__:"
_READY_MARKER = "__M2S_WORKER_READY__"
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


_CRASH_LOG_MAX_BYTES = 2 * 1024 * 1024  # 2 MB per file, one .1 backup


def _redact_paths(text: str) -> str:
    """Redact user-identifying path prefixes from crash log text.

    Enabled by default; set MESH2STEP_LOG_FULL_PATHS=1 to temporarily log full
    paths for local debugging. Home directory, Windows user-profile and POSIX
    home prefixes are replaced with <HOME>/<USER>.
    """
    if os.environ.get("MESH2STEP_LOG_FULL_PATHS", "").strip() == "1":
        return text
    redacted = text
    try:
        home = str(Path.home())
        if home and len(home) > 3:
            redacted = redacted.replace(home, "<HOME>")
    except Exception:
        pass
    # Windows user profile pattern: X:\Users\<name>\  (drive letter kept)
    redacted = re.sub(
        r"([A-Za-z]:\\Users\\)[^\\/:*?\"<>|,\s]+",
        r"\1<USER>",
        redacted,
    )
    # POSIX home pattern: /home/<name>/
    redacted = re.sub(r"(/home/)[^/\s]+", r"\1<USER>", redacted)
    return redacted


def _rotate_crash_log(log_path: Path) -> None:
    """Rotate the crash log when it exceeds the size cap (keep one .1 backup)."""
    try:
        if log_path.is_file() and log_path.stat().st_size >= _CRASH_LOG_MAX_BYTES:
            backup = log_path.with_suffix(log_path.suffix + ".1")
            if backup.exists():
                backup.unlink()
            log_path.replace(backup)
    except OSError:
        pass


def _append_crash_log(tag: str, target: str, reason: str, details: str = "") -> None:
    ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    entry = f"[{ts}] [{tag}] {_redact_paths(target)} | {_redact_paths(reason)}\n"
    if details:
        entry += _redact_paths(details.rstrip()) + "\n"
    for base in (Path.cwd(), Path(tempfile.gettempdir())):
        log_path = base / "mesh2step_crash.log"
        try:
            _rotate_crash_log(log_path)
            with open(log_path, "a", encoding="utf-8") as fh:
                fh.write(entry)
            return
        except OSError:
            continue



def _build_local_ultra_safe_faceted_shape(mesh: MeshData, max_tris: int = 3000, max_source_tris: int = 150000):
    """Self-contained Tier-3 planar triangle B-Rep Compound fallback if brep_builder fails."""
    import numpy as _np
    from .core.occ_compat import BRepBuilderAPI_MakeFace, gp_Pnt
    from OCP.BRep import BRep_Builder
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakePolygon
    from OCP.TopoDS import TopoDS_Compound

    if len(mesh.faces)>max(1000,int(max_source_tris)):
        raise ValueError(f"Emergency triangle reference exceeds source budget ({len(mesh.faces)} > {max_source_tris}); no faces omitted.")
    verts = _np.asarray(mesh.vertices, dtype=_np.float64)
    tris = _np.asarray(mesh.faces, dtype=_np.int64)
    if len(tris) > max_tris:
        from .reconstructors.feature_surfaces import _simplify_region_tris_vertex_cluster
        verts, tris = _simplify_region_tris_vertex_cluster(verts, tris, target_tris=max_tris,
                                                          max_sampled_deviation_mm=.1)
        if len(tris) > max(12000, max_tris):
            raise ValueError("Topology-preserving reference exceeds face budget; reduce mesh externally")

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

    if added == 0 or added != len(tris):
        raise RuntimeError(f"极简兜底未完整保留源三角面：{added}/{len(tris)}；拒绝缺面输出。")

    return comp, {
        "brep_valid": True,
        "is_solid": False,
        "volume_mm3": 0.0,
        "brep_rms_mm": 0.0,
        "brep_max_mm": 0.0,
        "fillets_rebuilt": 0,
        "warnings": [f"已启用独立极简三角曲面兜底模式（输出 {added} 个有效平面三角面）。"],
    }


def _apply_delivery_audit(payload, output_step, mesh=None, cfg=None, existing_audit=None,
                          freeform_fraction=0.,resolution_conflicts=None):
    """Populate common final-file facts in both isolated worker paths."""
    from .export.step_audit import audit_delivery, try_promote_closed_shell
    promoted = False
    audit = existing_audit if existing_audit else audit_delivery(
        output_step, mesh, (cfg or PipelineConfig()).rms_threshold_mm)
    if not existing_audit:
        if resolution_conflicts:audit["source_resolution_conflicts"]=resolution_conflicts
        if mesh is not None and cfg is not None:
            from .export.delivery_recovery import recover_source_reference
            audit=recover_source_reference(output_step,mesh,cfg,audit,payload.setdefault("warnings",[]),
                       freeform_fraction,allow_recovery=payload.get("fallback_tier")!="ultra_safe")
        if (mesh is not None and cfg is not None and payload.get("fallback_tier") != "ultra_safe"
                and audit.get("brep_valid") and not audit.get("is_solid") and audit.get("free_edges") == 0
                and not audit.get("source_reference_recovery") and not audit.get("source_reference_unsafe")):
            verified_promotion={}
            promoted = try_promote_closed_shell(output_step, mesh, cfg,verified_audit=verified_promotion)
            if promoted:
                audit = verified_promotion or audit_delivery(output_step, mesh, cfg.rms_threshold_mm)
        audit["closed_shell_promoted"] = promoted
    if payload.get("fallback_tier") == "ultra_safe":
        audit["quality_grade"] = "C" if audit.get("brep_valid") and not audit.get("source_reference_unsafe") else "F"
        audit["exact_faceted_reference_solid"]=bool(payload.get("exact_faceted_reference_solid") and audit.get("is_solid"))
        audit.setdefault("quality_reasons", []).append("faceted emergency fallback")
    degraded = [w for w in payload.get("warnings", [])
                if str(w).startswith(("FACETED_REFERENCE", "FACETED_REDUCED", "FACETED_INCOMPLETE", "REGION_UNREPRESENTED"))]
    if degraded:
        audit["quality_grade"] = "C" if audit.get("brep_valid") and not audit.get("source_reference_unsafe") and audit.get("quality_grade")!="F" else "F"
        audit.setdefault("quality_reasons", []).append("source region includes a faceted reference fallback, reduction or omission")
        audit["degraded_regions"] = degraded
    if resolution_conflicts:audit["source_resolution_conflicts"]=resolution_conflicts
    payload["delivery_audit"] = audit
    payload["quality_grade"] = audit.get("quality_grade", "F")
    payload["is_solid"] = bool(audit.get("is_solid"))
    payload["brep_valid"] = bool(audit.get("brep_valid"))
    payload["volume_mm3"] = float(audit.get("volume_mm3", 0))
    if "num_solids" in audit:
        payload["num_solids"] = int(audit["num_solids"])
    return payload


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
                "num_components": int(res.get("num_bodies", 0)),
                "structure_source":res.get("structure_source"),
                "bodies":res.get("bodies",[]),
                "brep_valid": True,
                "is_solid": int(res.get("num_solids", 0)) > 0,
                "elapsed_sec": round(time.perf_counter() - t0, 3),
                "warnings": list(res.get("warnings") or []),
            }
            _apply_delivery_audit(payload, output_step, cfg=cfg,
                                  existing_audit=res.get("delivery_audit"))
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

                if len(mesh.faces)>max(1000,int(cfg.max_speculative_region_faces)):
                    raise ValueError("Emergency triangle reference exceeds configured source budget; no source faces omitted.")
                from .reconstructors.feature_surfaces import ReferenceBudgetExceeded
                try:
                    shape, binfo = build_ultra_safe_faceted_shape(mesh,max_source_tris=cfg.max_speculative_region_faces)
                except ReferenceBudgetExceeded:
                    raise
                except Exception:
                    shape, binfo = _build_local_ultra_safe_faceted_shape(mesh,max_source_tris=cfg.max_speculative_region_faces)
                _emit_child_progress(85, "正在写入 STEP AP214 文件...")
                export_step(shape, output_step, export_style=cfg.step_export_style, step_schema=cfg.step_schema)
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
                export_step(shape, output_step, export_style=cfg.step_export_style, step_schema=cfg.step_schema)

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
                "exact_faceted_reference_solid":bool(binfo.get("exact_faceted_reference_solid")),
            }
            freeform_fraction=sum(float(r.area) for r in regions
                 if fits.get(r.region_id) is not None and fits[r.region_id].ptype==PrimitiveType.FREEFORM
                 )/max(sum(float(r.area) for r in regions),1e-12)
            try:
                from .geometry.source_resolution import source_resolution_conflicts,source_cylinder_candidate_rejections
                conflicts=source_resolution_conflicts(mesh,regions,fits,cfg.rms_threshold_mm)
                rejections=source_cylinder_candidate_rejections(mesh,regions,fits,cfg.rms_threshold_mm)
            except Exception:
                conflicts=[];rejections=[]
            _apply_delivery_audit(payload, output_step, mesh=mesh, cfg=cfg,freeform_fraction=freeform_fraction,
                                  resolution_conflicts=conflicts)
            if rejections:payload["delivery_audit"]["cylinder_candidate_rejections"]=rejections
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
            if len(mesh_u.faces)>max(1000,int(cfg.max_speculative_region_faces)):
                raise ValueError("Emergency triangle reference exceeds configured source budget; no source faces omitted.")
            from .reconstructors.feature_surfaces import ReferenceBudgetExceeded
            try:
                shape_u, binfo_u = build_ultra_safe_faceted_shape(mesh_u,max_source_tris=cfg.max_speculative_region_faces)
            except ReferenceBudgetExceeded:
                raise
            except Exception:
                shape_u, binfo_u = _build_local_ultra_safe_faceted_shape(mesh_u,max_source_tris=cfg.max_speculative_region_faces)
            _emit_child_progress(85, "正在写入 STEP AP214 文件...")
            export_step(shape_u, output_step, export_style=cfg.step_export_style, step_schema=cfg.step_schema)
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
                "exact_faceted_reference_solid":bool(binfo_u.get("exact_faceted_reference_solid")),
            }
            _apply_delivery_audit(payload, output_step, mesh=mesh_u, cfg=cfg)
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
        _apply_delivery_audit(payload, output_step, cfg=cfg, existing_audit=rep.delivery_audit)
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
    if rep and rep.get("quality_grade") == "F":
        audit = rep.get("delivery_audit") or {}
        return "STEP 回读校验失败：" + "; ".join(audit.get("quality_reasons") or [audit.get("error") or "invalid B-Rep"])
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


def _valid_reconstruction_reply(rc, rep, output):
    """A readable nonempty file alone does not establish geometric validity.

    Tier selection must use the child's independent STEP readback, including
    for a C reference. An invalid F file is not a successful worker result.
    """
    return bool(rc == 0 and rep and rep.get("status") == "ok"
                and rep.get("brep_valid") is True
                and rep.get("quality_grade") in ("A", "B", "C")
                and _is_valid_step_output(output))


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

    deadline = time.monotonic() + float(timeout_sec)

    def remaining():
        seconds = deadline - time.monotonic()
        if seconds <= 0:
            raise TimeoutError("Total reconstruction timeout")
        return seconds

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
        timeout_sec=remaining(),
        _simulate_crash=_simulate_primary_crash,
    )
    if _valid_reconstruction_reply(rc1, rep1, out_p):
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
        timeout_sec=remaining(),
        _simulate_crash=_simulate_safe_crash,
    )
    if _valid_reconstruction_reply(rc2, rep2, out_p):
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

    if input_mesh and Path(input_mesh).suffix.lower()==".fbx":
        raise RuntimeError(f"FBX source assembly reconstruction failed; refusing flattened emergency output: {reason1}; {reason2}")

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
        timeout_sec=remaining(),
    )
    if _valid_reconstruction_reply(rc3, rep3, out_p):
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
        assembly=Path(input_mesh).suffix.lower()==".fbx",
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



def _run_batch_worker_loop() -> int:
    """Persistent single-threaded OCCT worker loop reading JSONL tasks from stdin.

    Each OS process imports mesh2step/OCP once and serves multiple tasks sequentially,
    preserving full OS-level crash & timeout isolation without per-file import overhead.
    """
    _configure_utf8_stdio()
    _enable_faulthandler_safe()

    # Pre-warm pipeline dependencies once per worker process
    from .pipeline import convert_mesh_to_step
    from .export.step_exporter import export_step
    from .io.mesh_loader import load_and_preprocess
    from .reconstructors.brep_builder import build_ultra_safe_faceted_shape

    if sys.stdout is not None:
        sys.stdout.write(f"\n{_READY_MARKER}\n")
        sys.stdout.flush()

    if sys.stdin is None:
        return 0

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception:
            continue

        if req.get("cmd") == "shutdown":
            return 0

        task_id = int(req.get("task_id", 0))
        if req.get("simulate_crash"):
            os._exit(139)
        hang_sec = float(req.get("simulate_hang_sec", 0.0) or 0.0)
        if hang_sec > 0.0:
            time.sleep(hang_sec)

        input_mesh = str(req["input"])
        output_step = str(req["output"])
        report_json = str(req["report"])
        mode = str(req.get("mode", "normal"))
        cfg = _dict_to_cfg(req.get("cfg") or {})
        safe_fallback_used = mode in ("safe", "ultra_safe")
        t0 = time.perf_counter()

        try:
            if not Path(input_mesh).is_file():
                raise FileNotFoundError(f"输入网格文件不存在: {input_mesh}")

            if mode == "ultra_safe":
                if Path(input_mesh).suffix.lower()==".fbx":
                    raise RuntimeError("Refusing flattened FBX emergency reference")
                mesh_u = load_and_preprocess(input_mesh, cfg)
                if len(mesh_u.faces)>max(1000,int(cfg.max_speculative_region_faces)):
                    raise ValueError("Emergency triangle reference exceeds configured source budget; no source faces omitted.")
                from .reconstructors.feature_surfaces import ReferenceBudgetExceeded
                try:
                    shape_u, binfo_u = build_ultra_safe_faceted_shape(mesh_u,max_source_tris=cfg.max_speculative_region_faces)
                except ReferenceBudgetExceeded:
                    raise
                except Exception:
                    shape_u, binfo_u = _build_local_ultra_safe_faceted_shape(mesh_u,max_source_tris=cfg.max_speculative_region_faces)
                export_step(shape_u, output_step, export_style=cfg.step_export_style, step_schema=cfg.step_schema)
                payload = {
                    "status": "ok",
                    "safe_fallback_used": True,
                    "fallback_tier": "ultra_safe",
                    "output_step": output_step,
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
            else:
                if mode == "safe":
                    cfg.enable_freeform_fallback = False
                    cfg.enable_fillet_stripping = False
                    cfg.safe_mode = True
                rep = convert_mesh_to_step(input_mesh, output_step, cfg)
                payload = {
                    "status": "ok",
                    "safe_fallback_used": safe_fallback_used,
                    "fallback_tier": mode,
                    "output_step": output_step,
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
            _apply_delivery_audit(payload, output_step, cfg=cfg,
                                  mesh=mesh_u if mode == "ultra_safe" else None,
                                  existing_audit=None if mode == "ultra_safe" else rep.delivery_audit)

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

        if sys.stdout is not None:
            try:
                sys.stdout.write(f"\n{_DONE_PREFIX}{task_id}\n")
                sys.stdout.flush()
            except Exception:
                return 0
    return 0


class _PersistentWorker:
    """Single crash-isolated persistent OS subprocess serving sequential OCCT tasks."""

    def __init__(self, worker_idx: int, startup_timeout_sec: float = 60.0) -> None:
        self.worker_idx = worker_idx
        self.startup_timeout_sec = startup_timeout_sec
        self._tmp_dir = Path(tempfile.mkdtemp(prefix=f"mesh2step_bpool_{worker_idx}_"))
        self._proc: subprocess.Popen[str] | None = None
        self._done_q: queue.Queue[int | None] = queue.Queue()
        self._err_chunks: list[str] = []
        self._err_chars = 0
        self._t_out: threading.Thread | None = None
        self._t_err: threading.Thread | None = None
        self._task_seq = 0
        self._closed = False

    def _build_env(self) -> dict[str, str]:
        env = dict(os.environ)
        if not bool(getattr(sys, "frozen", False)):
            pkg_root = str(Path(__file__).resolve().parent.parent)
            existing_pp = env.get("PYTHONPATH", "")
            pp_parts = [p for p in existing_pp.split(os.pathsep) if p]
            if pkg_root not in pp_parts:
                env["PYTHONPATH"] = f"{pkg_root}{os.pathsep}{existing_pp}" if existing_pp else pkg_root
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        return env

    def _ensure_started(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            return
        self._kill_proc()
        self._done_q = queue.Queue()
        self._err_chunks = []
        self._err_chars = 0

        is_frozen = bool(getattr(sys, "frozen", False))
        cmd = (
            [sys.executable, "--safe-worker", "--batch-worker"]
            if is_frozen
            else [sys.executable, "-m", "mesh2step.safe_worker", "--batch-worker"]
        )
        popen_kwargs: dict[str, Any] = {
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "env": self._build_env(),
        }
        if sys.platform == "win32":
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            flags |= getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            popen_kwargs["creationflags"] = flags
        else:
            popen_kwargs["start_new_session"] = True

        proc = subprocess.Popen(cmd, **popen_kwargs)
        self._proc = proc
        ready_evt = threading.Event()
        done_q = self._done_q
        err_chunks = self._err_chunks

        def _read_stdout() -> None:
            assert proc.stdout is not None
            try:
                for line in proc.stdout:
                    s = line.strip()
                    if s == _READY_MARKER:
                        ready_evt.set()
                    elif s.startswith(_DONE_PREFIX):
                        try:
                            done_q.put(int(s[len(_DONE_PREFIX):]))
                        except ValueError:
                            pass
            except Exception:
                pass
            finally:
                ready_evt.set()
                done_q.put(None)

        def _read_stderr() -> None:
            assert proc.stderr is not None
            chars = 0
            try:
                for line in proc.stderr:
                    if len(err_chunks) < _MAX_STDERR_LINES and chars < _MAX_STDERR_CHARS:
                        err_chunks.append(line)
                        chars += len(line)
            except Exception:
                pass

        self._t_out = threading.Thread(target=_read_stdout, daemon=True)
        self._t_err = threading.Thread(target=_read_stderr, daemon=True)
        self._t_out.start()
        self._t_err.start()

        if not ready_evt.wait(timeout=self.startup_timeout_sec) or proc.poll() is not None:
            self._kill_proc()
            raise RuntimeError("常驻隔离工作进程启动失败")

    def _kill_proc(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is not None:
            if proc.poll() is None:
                _terminate_process_tree(proc, grace_sec=0.2)
            for pipe in (proc.stdin, proc.stdout, proc.stderr):
                if pipe is not None:
                    try:
                        pipe.close()
                    except Exception:
                        pass
        if self._t_out is not None and self._t_out.is_alive():
            self._t_out.join(timeout=1.0)
        if self._t_err is not None and self._t_err.is_alive():
            self._t_err.join(timeout=1.0)
        self._t_out = None
        self._t_err = None

    def run_once(
        self,
        input_mesh: str,
        output_step: str,
        cfg: PipelineConfig,
        mode: str = "normal",
        timeout_sec: float = 300.0,
        _simulate_crash: bool = False,
        _simulate_hang_sec: float = 0.0,
    ) -> tuple[int, dict[str, Any] | None, str]:
        self._ensure_started()
        assert self._proc is not None and self._proc.stdin is not None
        self._task_seq += 1
        task_id = self._task_seq
        rep_json = self._tmp_dir / f"report_{task_id}.json"
        if rep_json.exists():
            try:
                rep_json.unlink()
            except OSError:
                pass
        self._err_chunks.clear()

        req = {
            "task_id": task_id,
            "input": str(input_mesh),
            "output": str(output_step),
            "report": str(rep_json),
            "cfg": _cfg_to_dict(cfg),
            "mode": str(mode),
            "simulate_crash": bool(_simulate_crash),
            "simulate_hang_sec": float(_simulate_hang_sec),
        }
        try:
            self._proc.stdin.write(json.dumps(req, ensure_ascii=False) + "\n")
            self._proc.stdin.flush()
        except Exception as exc:
            self._kill_proc()
            return -1, None, f"向工作进程发送任务失败: {exc}"

        deadline = time.perf_counter() + max(float(timeout_sec), 0.1)
        while True:
            rem = deadline - time.perf_counter()
            if rem <= 0.0:
                self._kill_proc()
                return -9, None, f"重建子进程超时（>{timeout_sec:.1f}s）"
            try:
                got = self._done_q.get(timeout=min(rem, 0.25))
            except queue.Empty:
                if self._proc is None or self._proc.poll() is not None:
                    rc = int(self._proc.returncode) if self._proc is not None and self._proc.returncode is not None else -1
                    err_txt = "".join(self._err_chunks).strip()
                    self._kill_proc()
                    return (rc if rc != 0 else -1), None, err_txt
                continue

            if got is None:
                # Worker process exited unexpectedly (crash / segfault)
                rc = int(self._proc.returncode) if self._proc is not None and self._proc.returncode is not None else -1
                if self._proc is not None and self._proc.poll() is None:
                    try:
                        rc = int(self._proc.wait(timeout=1.0))
                    except Exception:
                        rc = -1
                err_txt = "".join(self._err_chunks).strip()
                self._kill_proc()
                return (rc if rc != 0 else -1), None, err_txt

            if got == task_id:
                rep_data: dict[str, Any] | None = None
                if rep_json.is_file():
                    try:
                        rep_data = json.loads(rep_json.read_text(encoding="utf-8"))
                    except Exception:
                        rep_data = None
                    try:
                        rep_json.unlink()
                    except OSError:
                        pass
                err_txt = "".join(self._err_chunks).strip()
                if rep_data is not None and rep_data.get("status") == "ok":
                    return 0, rep_data, err_txt
                return 2, rep_data, err_txt

    def run_with_fallback(
        self,
        input_mesh: str | Path,
        output_step: str | Path,
        cfg: PipelineConfig,
        timeout_sec: float = 300.0,
        _simulate_primary_crash: bool = False,
        _simulate_safe_crash: bool = False,
        _simulate_hang_sec: float = 0.0,
    ) -> dict[str, Any]:
        out_p = Path(output_step)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        in_str = str(input_mesh)
        out_str = str(out_p)

        deadline = time.monotonic() + float(timeout_sec)

        def remaining():
            seconds = deadline - time.monotonic()
            if seconds <= 0:
                raise TimeoutError("Total reconstruction timeout")
            return seconds

        rc1, rep1, err1 = self.run_once(
            in_str, out_str, cfg, mode="normal", timeout_sec=remaining(),
            _simulate_crash=_simulate_primary_crash, _simulate_hang_sec=_simulate_hang_sec,
        )
        if _valid_reconstruction_reply(rc1, rep1, out_p):
            return rep1

        reason1 = _format_fault_reason(rc1, rep1, err1)
        _append_crash_log("BATCH_WORKER_TIER1_FAULT", in_str, reason1, err1)
        if rc1 == -9:
            # On timeout, do not stall the batch with two more long fallback timeouts
            raise TimeoutError(reason1)

        rc2, rep2, err2 = self.run_once(
            in_str, out_str, cfg, mode="safe", timeout_sec=remaining(),
            _simulate_crash=_simulate_safe_crash,
        )
        if _valid_reconstruction_reply(rc2, rep2, out_p):
            warns = list(rep2.get("warnings") or [])
            warns.append(f"主引擎遇到内核异常 ({reason1})，已自动切换安全兜底模式完成重建。")
            rep2["warnings"] = warns
            rep2["safe_fallback_used"] = True
            rep2["fallback_tier"] = "safe"
            return rep2

        reason2 = _format_fault_reason(rc2, rep2, err2)
        _append_crash_log("BATCH_WORKER_TIER2_FAULT", in_str, reason2, err2)

        if Path(in_str).suffix.lower()==".fbx":
            raise RuntimeError(f"FBX source assembly reconstruction failed; refusing flattened emergency output: {reason1}; {reason2}")
        rc3, rep3, err3 = self.run_once(
            in_str, out_str, cfg, mode="ultra_safe", timeout_sec=remaining(),
        )
        if _valid_reconstruction_reply(rc3, rep3, out_p):
            warns = list(rep3.get("warnings") or [])
            warns.append(
                f"主引擎与安全模式均遇到异常 (Tier1: {reason1}; Tier2: {reason2})，已自动切换极简三角曲面兜底完成导出。"
            )
            rep3["warnings"] = warns
            rep3["safe_fallback_used"] = True
            rep3["fallback_tier"] = "ultra_safe"
            return rep3

        reason3 = _format_fault_reason(rc3, rep3, err3)
        _append_crash_log("BATCH_WORKER_TIER3_FAULT", in_str, reason3, err3)
        raise RuntimeError(f"重建失败（主引擎: {reason1}；安全模式: {reason2}；极简兜底: {reason3}）")

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        proc = self._proc
        if proc is not None and proc.poll() is None and proc.stdin is not None:
            try:
                proc.stdin.write(json.dumps({"cmd": "shutdown"}) + "\n")
                proc.stdin.flush()
                proc.wait(timeout=1.5)
            except Exception:
                pass
        self._kill_proc()
        _rmtree_safe(self._tmp_dir)


class BatchWorkerPool:
    """Pool of persistent crash-isolated OCCT worker subprocesses for high-throughput batch conversion.

    Each worker runs in its own OS process (single-threaded OCCT, zero shared Interface_Static or
    TopoDS_Shape across threads), imports dependencies once, and auto-respawns on crash or timeout.
    """

    def __init__(self, num_workers: int = 1, timeout_sec: float = 300.0) -> None:
        self.num_workers = max(1, int(num_workers))
        self.timeout_sec = max(0.1, float(timeout_sec))
        self._workers: list[_PersistentWorker] = []
        self._avail: queue.Queue[_PersistentWorker] = queue.Queue()
        self._closed = False
        for idx in range(self.num_workers):
            w = _PersistentWorker(idx)
            self._workers.append(w)
            self._avail.put(w)

    def __enter__(self) -> BatchWorkerPool:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def submit_file(
        self,
        input_mesh: str | Path,
        output_step: str | Path,
        cfg: PipelineConfig,
        timeout_sec: float | None = None,
        _simulate_primary_crash: bool = False,
        _simulate_safe_crash: bool = False,
        _simulate_hang_sec: float = 0.0,
    ) -> dict[str, Any]:
        worker = self._avail.get()
        try:
            return worker.run_with_fallback(
                input_mesh=input_mesh,
                output_step=output_step,
                cfg=cfg,
                timeout_sec=self.timeout_sec if timeout_sec is None else timeout_sec,
                _simulate_primary_crash=_simulate_primary_crash,
                _simulate_safe_crash=_simulate_safe_crash,
                _simulate_hang_sec=_simulate_hang_sec,
            )
        finally:
            self._avail.put(worker)

    def map_files(
        self,
        tasks: list[tuple[Path, Path]],
        cfg: PipelineConfig,
        timeout_sec: float | None = None,
    ) -> list[tuple[dict[str, Any] | None, str | None]]:
        """Convert a list of (src, dst) pairs preserving input order across persistent workers."""
        if not tasks:
            return []
        eff_timeout = self.timeout_sec if timeout_sec is None else timeout_sec

        def _exec(pair: tuple[Path, Path]) -> tuple[dict[str, Any] | None, str | None]:
            src, dst = pair
            try:
                rep = self.submit_file(src, dst, cfg, timeout_sec=eff_timeout)
                return rep, None
            except Exception as exc:
                return None, str(exc)

        if self.num_workers == 1 or len(tasks) == 1:
            return [_exec(pair) for pair in tasks]

        from concurrent.futures import ThreadPoolExecutor

        # Parent threads only perform JSON pipe IPC to independent OS worker processes;
        # OCCT never runs in multiple threads within any process.
        with ThreadPoolExecutor(max_workers=min(self.num_workers, len(tasks))) as ex:
            return list(ex.map(_exec, tasks))

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        for w in self._workers:
            w.close()


def _main(argv: list[str] | None = None) -> int:
    _configure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Mesh2STEP isolated reconstruction worker")
    parser.add_argument("--input", default=None)
    parser.add_argument("--state", default=None)
    parser.add_argument("--output", default=None)
    parser.add_argument("--cfg", default=None)
    parser.add_argument("--report", default=None)
    parser.add_argument("--mode", choices=["normal", "safe", "ultra_safe"], default="normal")
    parser.add_argument("--safe-mode", action="store_true")
    parser.add_argument("--assembly", action="store_true")
    parser.add_argument("--simulate-crash", action="store_true")
    parser.add_argument("--batch-worker", action="store_true")
    args = parser.parse_args(argv)
    if args.batch_worker:
        return _run_batch_worker_loop()
    if args.simulate_crash:
        os._exit(139)
    if not args.output or not args.report:
        parser.error("--output and --report are required unless --batch-worker is specified")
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
