"""Command-line interface for Mesh2STEP v2.0."""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import sys
from pathlib import Path

from .core.presets import PRESET_LABELS, apply_preset_to_config
from .core.types import PipelineConfig


def _resolve_output_path(args: argparse.Namespace) -> str:
    out = args.output or args.output_pos
    if not out:
        inp = Path(args.input)
        out = str(inp.with_suffix(".stp"))
    return out


def _load_config_file(args: argparse.Namespace, cfg: PipelineConfig) -> PipelineConfig:
    """Apply --config JSON/TOML overrides to *cfg*.

    Precedence: explicit CLI flags > --config file > --preset > PipelineConfig defaults.
    Unknown fields fail fast with a clear error; missing file raises SystemExit.
    """
    config_path = getattr(args, "config", None)
    if not config_path:
        return cfg
    from .core.presets import import_config_json

    path = Path(config_path)
    if not path.is_file():
        raise SystemExit(f"[ERROR] config file not found: {path}")
    if path.suffix.lower() in (".toml", ".tml"):
        try:
            import tomllib
        except ImportError:  # Python 3.10 fallback
            import tomli as tomllib  # type: ignore[no-redef]
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        data = data.get("pipeline", data)
        valid = {f.name for f in dataclasses.fields(PipelineConfig)}
        unknown = sorted(set(data) - valid)
        if unknown:
            raise SystemExit(
                f"[ERROR] Unknown PipelineConfig field(s) in {path.name}: {', '.join(unknown)}"
            )
        for key, value in data.items():
            setattr(cfg, key, value)
    else:
        cfg = import_config_json(path, base=cfg, strict=True)
    print(f"[CONFIG] loaded overrides from {path}",
          file=sys.stderr if getattr(args,"json",False) or getattr(args,"assembly",False) else sys.stdout)
    return cfg


def _cmd_convert(args: argparse.Namespace) -> int:
    cfg = PipelineConfig()
    if args.preset:
        apply_preset_to_config(cfg, args.preset)
    cfg = _load_config_file(args, cfg)
    if args.sharp_angle is not None:
        cfg.sharp_angle_deg = args.sharp_angle
    if args.rms_threshold is not None:
        cfg.rms_threshold_mm = args.rms_threshold
    if args.sewing_tol is not None:
        cfg.sewing_tolerance_mm = args.sewing_tol
    if args.denoise:
        cfg.enable_denoising = True
    if getattr(args, "repair_holes", False):
        cfg.fill_holes = True
    if getattr(args, "remove_spikes", False):
        cfg.enable_spike_removal = True
    if getattr(args, "verified_reduced_reference",False):
        cfg.enable_verified_reduced_reference=True
    if args.no_regularize:
        cfg.enable_regularization = False
    if args.no_fillet_strip:
        cfg.enable_fillet_stripping = False
    if args.no_freeform:
        cfg.enable_freeform_fallback = False
    if args.no_coplanar_merge:
        cfg.merge_coplanar_planes = False
    if getattr(args,"step_style",None) is not None:
        cfg.step_export_style = args.step_style
    if getattr(args,"step_schema",None) is not None:
        cfg.step_schema = args.step_schema
    if getattr(args, "length_unit", None):
        cfg.input_unit = args.length_unit

    out_path = _resolve_output_path(args)

    stage_cb = None
    if getattr(args, "stage_progress", False):
        def stage_cb(name, seconds):
            print(f"[STAGE] {name} {seconds:.6f}s", file=sys.stderr, flush=True)

    if args.assembly:
        from .reconstructors.multi_body import split_and_reconstruct_assembly
        asm = split_and_reconstruct_assembly(args.input, out_path, cfg, stage_callback=stage_cb)
        print(json.dumps(asm, indent=2, ensure_ascii=False),
              file=getattr(args,"report_stream",sys.stdout),flush=True)
        if getattr(args, "require_verified_solid", False):
            return 0 if asm.get("quality_grade") in ("A", "B") else 2
        return 0 if asm.get("quality_grade") in ("A","B","C") else 1

    from .pipeline import convert_mesh_to_step
    report = convert_mesh_to_step(args.input, out_path, cfg, qa_report_path=args.qa_report, stage_callback=stage_cb)

    if args.json:
        print(json.dumps(dataclasses.asdict(report), indent=2, ensure_ascii=False),
              file=getattr(args,"report_stream",sys.stdout),flush=True)
    else:
        print(f"Input:        {report.input_path}")
        print(f"Output STEP:  {report.output_step}")
        print(f"OCCT Backend: {report.occ_backend}")
        print(f"Mesh:         {report.num_vertices} vertices, {report.num_faces_in} faces -> {report.num_regions} regions")
        print(f"Primitives:   {report.primitive_counts}")
        print(f"Analytic fit RMS/Max: {report.fit_rms_mm:.5f} mm / {report.fit_max_mm:.5f} mm (area coverage={report.analytic_fit_area_ratio:.1%})")
        print(f"BRep RMS/Max: {report.brep_rms_mm:.5f} mm / {report.brep_max_mm:.5f} mm")
        print(f"BRep Valid:   {report.brep_valid} (Solid={report.is_solid}, Volume={report.volume_mm3:.2f} mm^3)")
        if report.regularization_summary:
            print(f"Regularized:  {report.regularization_summary}")
        if report.fillets_rebuilt or report.freeform_faces:
            print(f"Features:     fillets_rebuilt={report.fillets_rebuilt}, freeform_faces={report.freeform_faces}")
        print(f"Delivery:     grade={report.quality_grade}; actual STEP readback={report.delivery_audit.get('readable')}")
        print(f"Elapsed:      {report.elapsed_sec:.3f} s")
        if report.warnings:
            print("Warnings:")
            for w in report.warnings:
                print(f"  - {w}")
    if getattr(args, "require_verified_solid", False):
        return 0 if report.quality_grade in ("A", "B") else 2
    return 0 if report.quality_grade in ("A","B","C") else 1


def _cmd_benchmark(args: argparse.Namespace) -> int:
    out_dir = Path(args.out_dir)
    from .benchmark import generate_benchmark_suite
    from .pipeline import convert_mesh_to_step
    manifest = generate_benchmark_suite(out_dir)
    recon_dir = out_dir / "reconstructed_step"
    recon_dir.mkdir(parents=True, exist_ok=True)

    cfg = PipelineConfig(
        sharp_angle_deg=args.sharp_angle,
        rms_threshold_mm=args.rms_threshold,
        sewing_tolerance_mm=args.sewing_tol,
        enable_regularization=not args.no_regularize,
        enable_fillet_stripping=not args.no_fillet_strip,
    )

    results = []
    all_passed = True
    header = f"{'Part':<20} {'Reg':>4} {'FitRMS':>9} {'BRepRMS':>9} {'VolErr%':>8} {'Valid':>6} {'Solid':>6} {'Time(s)':>8}"
    print(header)
    print("-" * len(header))

    for item in manifest:
        name = item["name"]
        stl_path = item["stl"]
        out_step = recon_dir / f"{name}_recon.step"
        gt_vol = item["gt_volume_mm3"]
        rep = convert_mesh_to_step(stl_path, out_step, cfg)
        vol_err_pct = abs(rep.volume_mm3 - gt_vol) / (gt_vol + 1e-9) * 100.0
        passed = (
            rep.brep_valid
            and rep.is_solid
            and rep.fit_rms_mm < 0.05
            and rep.elapsed_sec < 10.0
            and vol_err_pct < 1.0
        )
        all_passed = all_passed and passed
        print(
            f"{name:<20} {rep.num_regions:>4} {rep.fit_rms_mm:>9.5f} {rep.brep_rms_mm:>9.5f} "
            f"{vol_err_pct:>7.3f}% {str(rep.brep_valid):>6} {str(rep.is_solid):>6} {rep.elapsed_sec:>8.3f}"
        )
        entry = dataclasses.asdict(rep)
        entry["name"] = name
        entry["gt_volume_mm3"] = gt_vol
        entry["volume_err_pct"] = round(vol_err_pct, 4)
        entry["passed"] = passed
        results.append(entry)

    report_path = out_dir / "benchmark_report.json"
    report_path.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nBenchmark summary saved to {report_path} | All passed: {all_passed}")
    return 0 if all_passed else 1




def _cmd_batch(args: argparse.Namespace) -> int:
    from .io.mesh_loader import SUPPORTED_MESH_EXTS
    from .safe_worker import BatchWorkerPool

    in_dir = Path(args.input_dir)
    if not in_dir.is_dir():
        print(f"Input directory not found: {in_dir}")
        return 1
    out_dir = Path(args.output_dir) if args.output_dir else (in_dir / "step_out")
    out_dir.mkdir(parents=True, exist_ok=True)

    cfg = PipelineConfig()
    if args.preset:
        apply_preset_to_config(cfg, args.preset)
    cfg = _load_config_file(args, cfg)
    if getattr(args,"step_style",None) is not None:
        cfg.step_export_style = args.step_style
    if getattr(args,"step_schema",None) is not None:
        cfg.step_schema = args.step_schema
    if args.denoise:
        cfg.enable_denoising = True
    if getattr(args, "repair_holes", False):
        cfg.fill_holes = True
    if getattr(args, "remove_spikes", False):
        cfg.enable_spike_removal = True

    it = in_dir.rglob("*") if args.recursive else in_dir.iterdir()
    files = sorted(f for f in it if f.is_file() and f.suffix.lower() in SUPPORTED_MESH_EXTS)
    if not files:
        print(f"No supported mesh files found in {in_dir}")
        return 0

    num_workers = max(1, int(args.workers))
    timeout_sec = float(getattr(args, "timeout", 300.0))
    print(f"Batch converting {len(files)} mesh files -> {out_dir} (style={cfg.step_export_style}, workers={num_workers})")

    results: list[dict | None] = [None] * len(files)
    pending_indices: list[int] = []
    pending_tasks: list[tuple[Path, Path]] = []

    for idx, src in enumerate(files):
        rel = src.relative_to(in_dir)
        dst = out_dir / rel.with_suffix(".stp")
        if args.skip_existing and dst.is_file() and dst.stat().st_size > 0:
            results[idx] = {"input": str(src), "output": str(dst), "status": "skipped", "brep_valid": None, "quality_grade": "UNVERIFIED"}
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            pending_indices.append(idx)
            pending_tasks.append((src, dst))

    if pending_tasks:
        eff_workers = min(num_workers, len(pending_tasks))
        with BatchWorkerPool(num_workers=eff_workers, timeout_sec=timeout_sec) as pool:
            outcomes = pool.map_files(pending_tasks, cfg, timeout_sec=timeout_sec)

        for idx, (src, dst), (rep, err) in zip(pending_indices, pending_tasks, outcomes):
            if rep is not None and err is None:
                results[idx] = {
                    "input": str(src),
                    "output": str(dst),
                    "status": "ok" if rep.get("quality_grade") in ("A", "B") else ("reference" if rep.get("quality_grade")=="C" else "failed"),
                    "quality_grade": rep.get("quality_grade", "F"),
                    "delivery_audit": rep.get("delivery_audit", {}),
                    "brep_valid": bool(rep.get("brep_valid")),
                    "is_solid": bool(rep.get("is_solid")),
                    "fit_rms_mm": float(rep.get("fit_rms_mm", 0.0)),
                    "elapsed_sec": float(rep.get("elapsed_sec", 0.0)),
                }
            else:
                results[idx] = {
                    "input": str(src),
                    "output": str(dst),
                    "status": "failed",
                    "brep_valid": False,
                    "error": err or "Unknown worker error",
                }

    final_results = [r for r in results if r is not None]
    n_ok = sum(1 for r in final_results if r.get("quality_grade") in ("A", "B"))
    n_ref = sum(1 for r in final_results if r.get("status") == "reference")
    n_skip = sum(1 for r in final_results if r.get("status") == "skipped")
    n_fail = sum(1 for r in final_results if r.get("status") == "failed")
    report_path = out_dir / "batch_report.json"
    report_path.write_text(json.dumps(final_results, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Batch done: total={len(files)}, accepted={n_ok}, reference={n_ref}, skipped={n_skip}, failed={n_fail} | report={report_path}")
    if getattr(args, "require_verified_solid", False) and (n_ref or n_skip):
        return 2
    return 0 if n_fail == 0 else 1

def _cmd_watch(args: argparse.Namespace) -> int:
    """Unattended folder watcher: convert new mesh files as they appear (polling based)."""
    import time as _time

    from .io.mesh_loader import SUPPORTED_MESH_EXTS

    in_dir = Path(args.input_dir)
    if not in_dir.is_dir():
        print(f"Input directory not found: {in_dir}")
        return 1
    out_dir = Path(args.output_dir) if args.output_dir else (in_dir / "step_out")
    out_dir.mkdir(parents=True, exist_ok=True)

    cfg = PipelineConfig()
    if args.preset:
        apply_preset_to_config(cfg, args.preset)
    cfg = _load_config_file(args, cfg)
    if getattr(args,"step_style",None) is not None:
        cfg.step_export_style = args.step_style
    if getattr(args,"step_schema",None) is not None:
        cfg.step_schema = args.step_schema

    it = in_dir.rglob("*") if args.recursive else in_dir.iterdir()
    initial = sorted(f for f in it if f.is_file() and f.suffix.lower() in SUPPORTED_MESH_EXTS)
    seen: set[Path] = {f.resolve() for f in initial}
    print(
        f"Watching {in_dir} -> {out_dir} (interval={args.interval}s, "
        f"initial={len(seen)} files, skip_existing={args.skip_existing}). Ctrl+C to stop."
    )

    from .safe_worker import safe_reconstruct_to_step

    def _scan_new() -> list[Path]:
        it = in_dir.rglob("*") if args.recursive else in_dir.iterdir()
        return sorted(
            f for f in it
            if f.is_file() and f.suffix.lower() in SUPPORTED_MESH_EXTS and f.resolve() not in seen
        )

    def _convert_one(src: Path) -> bool:
        rel = src.relative_to(in_dir)
        dst = out_dir / rel.with_suffix(".stp")
        if args.skip_existing and dst.is_file() and dst.stat().st_size > 0:
            return True
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            rep = safe_reconstruct_to_step(src, dst, cfg)
            ok = bool(rep.get("brep_valid"))
            print(f"[WATCH] {rel} -> {'OK' if ok else 'WARN'} ({float(rep.get('elapsed_sec', 0.0)):.2f}s)")
            return ok
        except Exception as exc:
            print(f"[WATCH] {rel} -> FAILED: {exc}")
            return False

    for src in initial:
        if args.skip_existing:
            rel = src.relative_to(in_dir)
            dst = out_dir / rel.with_suffix(".stp")
            if dst.is_file() and dst.stat().st_size > 0:
                continue
        _convert_one(src)

    try:
        while True:
            _time.sleep(max(0.5, float(args.interval)))
            for src in _scan_new():
                seen.add(src.resolve())
                _convert_one(src)
    except KeyboardInterrupt:
        print("[WATCH] stopped by user")
        return 0


def _cmd_ui(args: argparse.Namespace) -> int:
    from .ui import launch_desktop_app
    return launch_desktop_app(args.input)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mesh2step",
        description="Offline Triangle Mesh (STL/OBJ/PLY/OFF/FBX) to Editable STEP AP214 Reverse Engineering CLI",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_conv = sub.add_parser("convert", help="Convert a triangle mesh (STL/OBJ/PLY/OFF/FBX) into STEP AP214")
    p_conv.add_argument("input", help="Input STL, OBJ, PLY, OFF, or FBX file path")
    p_conv.add_argument("output_pos", nargs="?", default=None, help="Optional positional output STEP file path")
    p_conv.add_argument("-o", "--output", default=None, help="Output STEP file path (defaults to <input>.stp)")
    p_conv.add_argument("--preset", choices=tuple(PRESET_LABELS.keys()), default=None, help="Engineering preset")
    p_conv.add_argument("--config", default=None, help="JSON/TOML PipelineConfig override file (CLI flags take precedence)")
    p_conv.add_argument("--sharp-angle", type=float, default=None, help="Sharp feature dihedral angle threshold (deg)")
    p_conv.add_argument("--rms-threshold", type=float, default=None, help="Primitive fitting RMS threshold (mm)")
    p_conv.add_argument("--sewing-tol", type=float, default=None, help="OCCT sewing tolerance (mm)")
    p_conv.add_argument("--denoise", action="store_true", help="Enable feature-preserving bilateral denoising")
    p_conv.add_argument("--repair-holes", action="store_true", help="Opt in to scan hole repair; output remains subject to source QA")
    p_conv.add_argument("--remove-spikes", action="store_true", help="Opt in to scan spike removal")
    p_conv.add_argument("--verified-reduced-reference", action="store_true", help="Opt in to independently source-verified reduced faceted C reference after failed reconstruction; optional VTK")
    p_conv.add_argument("--require-verified-solid", action="store_true", help="Exit nonzero for reference-only or unverified STEP")
    p_conv.add_argument("--no-regularize", action="store_true", help="Disable global parallel/orthogonal/coaxial regularization")
    p_conv.add_argument("--no-fillet-strip", action="store_true", help="Disable automatic fillet stripping and re-filleting")
    p_conv.add_argument("--no-freeform", action="store_true", help="Disable GeomPlate freeform surface fallback")
    p_conv.add_argument("--no-coplanar-merge", action="store_true", help="Disable merging adjacent coplanar plane regions")
    p_conv.add_argument(
        "--step-style",
        choices=["editable_regions", "split_bodies", "single_solid"],
        default=None,
        help="STEP export style: editable_regions | split_bodies | single_solid",
    )
    p_conv.add_argument(
        "--step-schema",
        choices=["AP214", "AP203", "AP242"],
        default=None,
        help="STEP schema protocol: AP214 (default) | AP203 | AP242",
    )
    p_conv.add_argument(
        "--length-unit",
        choices=["auto", "mm", "cm", "m"],
        default=None,
        help="Input length unit. auto reads the FBX header; mm/cm/m override it. STL/OBJ auto means millimeters.",
    )
    p_conv.add_argument("--assembly", action="store_true", help="Auto-split disconnected multi-body mesh into STEP assembly")
    p_conv.add_argument("--qa-report", default=None, help="Export self-contained HTML QA inspection report")
    p_conv.add_argument("--json", action="store_true", help="Output report as JSON")
    p_conv.add_argument("--stage-progress", action="store_true", help="Emit completed conversion stage timings to stderr")
    p_conv.set_defaults(func=_cmd_convert)

    p_bench = sub.add_parser("benchmark", help="Generate ground-truth mechanical parts and run full verification")
    p_bench.add_argument("--out-dir", default="benchmark_out", help="Output directory")
    p_bench.add_argument("--sharp-angle", type=float, default=28.0)
    p_bench.add_argument("--rms-threshold", type=float, default=0.05)
    p_bench.add_argument("--sewing-tol", type=float, default=0.05)
    p_bench.add_argument("--no-regularize", action="store_true")
    p_bench.add_argument("--no-fillet-strip", action="store_true")
    p_bench.set_defaults(func=_cmd_benchmark)

    p_watch = sub.add_parser("watch", help="Watch an input folder and auto-convert new mesh files to STEP")
    p_watch.add_argument("input_dir", help="Folder to watch for mesh files")
    p_watch.add_argument("-o", "--output-dir", default=None, help="Output folder (defaults to <input_dir>/step_out)")
    p_watch.add_argument("--interval", type=float, default=2.0, help="Polling interval in seconds")
    p_watch.add_argument("-r", "--recursive", action="store_true", help="Recursively watch subfolders")
    p_watch.add_argument("--preset", choices=tuple(PRESET_LABELS.keys()), default=None, help="Engineering preset")
    p_watch.add_argument("--config", default=None, help="JSON/TOML PipelineConfig override file")
    p_watch.add_argument("--skip-existing", action="store_true", help="Skip files whose output .stp already exists")
    p_watch.add_argument(
        "--step-style",
        choices=["editable_regions", "split_bodies", "single_solid"],
        default=None,
        help="STEP export style",
    )
    p_watch.add_argument(
        "--step-schema",
        choices=["AP214", "AP203", "AP242"],
        default=None,
        help="STEP schema protocol",
    )
    p_watch.set_defaults(func=_cmd_watch)

    p_ui = sub.add_parser("ui", aliases=["gui"], help="Launch Qt Fusion desktop workbench")
    p_ui.add_argument("input", nargs="?", default=None, help="Optional initial mesh file to open")
    p_ui.set_defaults(func=_cmd_ui)


    p_batch = sub.add_parser("batch", help="Batch auto-convert a folder of triangle meshes into STEP AP214")
    p_batch.add_argument("input_dir", help="Input folder containing STL/OBJ/PLY/OFF/FBX files")
    p_batch.add_argument("-o", "--output-dir", default=None, help="Output folder (defaults to <input_dir>/step_out)")
    p_batch.add_argument("-r", "--recursive", action="store_true", help="Recursively scan subdirectories")
    p_batch.add_argument("--preset", choices=tuple(PRESET_LABELS.keys()), default=None, help="Engineering preset")
    p_batch.add_argument("--config", default=None, help="JSON/TOML PipelineConfig override file (CLI flags take precedence)")
    p_batch.add_argument(
        "--step-style",
        choices=["editable_regions", "split_bodies", "single_solid"],
        default=None,
        help="STEP export style",
    )
    p_batch.add_argument(
        "--step-schema",
        choices=["AP214", "AP203", "AP242"],
        default=None,
        help="STEP schema protocol: AP214 | AP203 | AP242",
    )
    p_batch.add_argument("--denoise", action="store_true", help="Enable bilateral denoising")
    p_batch.add_argument("--repair-holes", action="store_true", help="Opt in to scan hole repair; output remains subject to source QA")
    p_batch.add_argument("--remove-spikes", action="store_true", help="Opt in to scan spike removal")
    p_batch.add_argument("--require-verified-solid", action="store_true", help="Exit nonzero for reference-only or unverified STEP")
    p_batch.add_argument("--skip-existing", action="store_true", help="Skip files whose output .stp already exists")
    p_batch.add_argument("--workers", type=int, default=1, help="Number of parallel isolated worker processes")
    p_batch.set_defaults(func=_cmd_batch)

    return parser


def _ensure_utf8_stdio() -> None:
    """Avoid UnicodeEncodeError when CLI output is redirected under a non-UTF-8 locale."""
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def main(argv: list[str] | None = None) -> int:
    _ensure_utf8_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    # FBX carries scene objects; preserve them by default in all CLI conversions.
    if args.command=="convert" and Path(args.input).suffix.lower()==".fbx":
        args.assembly=True
    # The complete machine-readable stdout contract applies to the real
    # CLI process, not only Python print calls. OCCT/C++ may write or flush
    # diagnostics to native stdout *after* Python prints the JSON report.
    # Preserve the actual report pipe and send all native stdout to stderr
    # for the remainder of this process, including static destructors.
    if (argv is None and args.command=="convert"
            and (args.json or args.assembly)):
        sys.stdout.flush()
        sys.stderr.flush()
        with os.fdopen(os.dup(sys.stdout.fileno()),"w",encoding="utf-8") as report:
            os.dup2(sys.stderr.fileno(),sys.stdout.fileno())
            if os.name=="nt":
                # Windows native libraries can also address the standard
                # Win32 handle rather than Python's CRT file descriptor.
                import ctypes,msvcrt
                kernel=ctypes.WinDLL("kernel32",use_last_error=True)
                kernel.SetStdHandle.argtypes=[ctypes.c_ulong,ctypes.c_void_p]
                kernel.SetStdHandle.restype=ctypes.c_int
                if not kernel.SetStdHandle(-11 & 0xffffffff,msvcrt.get_osfhandle(sys.stdout.fileno())):
                    raise ctypes.WinError(ctypes.get_last_error())
            args.report_stream=report
            return int(args.func(args))
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
