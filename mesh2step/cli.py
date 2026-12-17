"""Command-line interface for Mesh2STEP v2.0."""

from __future__ import annotations

import argparse
import dataclasses
import json
from pathlib import Path

from .core.presets import PRESET_LABELS, apply_preset_to_config
from .core.types import PipelineConfig


def _resolve_output_path(args: argparse.Namespace) -> str:
    out = args.output or args.output_pos
    if not out:
        inp = Path(args.input)
        out = str(inp.with_suffix(".stp"))
    return out


def _cmd_convert(args: argparse.Namespace) -> int:
    cfg = PipelineConfig()
    if args.preset:
        apply_preset_to_config(cfg, args.preset)
    if args.sharp_angle is not None:
        cfg.sharp_angle_deg = args.sharp_angle
    if args.rms_threshold is not None:
        cfg.rms_threshold_mm = args.rms_threshold
    if args.sewing_tol is not None:
        cfg.sewing_tolerance_mm = args.sewing_tol
    if args.denoise:
        cfg.enable_denoising = True
    if args.no_regularize:
        cfg.enable_regularization = False
    if args.no_fillet_strip:
        cfg.enable_fillet_stripping = False
    if args.no_freeform:
        cfg.enable_freeform_fallback = False
    if args.no_coplanar_merge:
        cfg.merge_coplanar_planes = False
    cfg.step_export_style = args.step_style
    cfg.step_schema = getattr(args, "step_schema", "AP214")
    cfg.segmentation_backend = args.backend

    out_path = _resolve_output_path(args)

    if args.assembly:
        from .reconstructors.multi_body import split_and_reconstruct_assembly
        asm = split_and_reconstruct_assembly(args.input, out_path, cfg)
        print(json.dumps(asm, indent=2, ensure_ascii=False))
        return 0 if asm.get("assembly_valid") else 1

    from .pipeline import convert_mesh_to_step
    report = convert_mesh_to_step(args.input, out_path, cfg, qa_report_path=args.qa_report)

    if args.json:
        print(json.dumps(dataclasses.asdict(report), indent=2, ensure_ascii=False))
    else:
        print(f"Input:        {report.input_path}")
        print(f"Output STEP:  {report.output_step}")
        print(f"OCCT Backend: {report.occ_backend}")
        print(f"Mesh:         {report.num_vertices} vertices, {report.num_faces_in} faces -> {report.num_regions} regions")
        print(f"Primitives:   {report.primitive_counts}")
        print(f"Fit RMS/Max:  {report.fit_rms_mm:.5f} mm / {report.fit_max_mm:.5f} mm")
        print(f"BRep RMS/Max: {report.brep_rms_mm:.5f} mm / {report.brep_max_mm:.5f} mm")
        print(f"BRep Valid:   {report.brep_valid} (Solid={report.is_solid}, Volume={report.volume_mm3:.2f} mm^3)")
        if report.regularization_summary:
            print(f"Regularized:  {report.regularization_summary}")
        if report.fillets_rebuilt or report.freeform_faces:
            print(f"Features:     fillets_rebuilt={report.fillets_rebuilt}, freeform_faces={report.freeform_faces}")
        print(f"Elapsed:      {report.elapsed_sec:.3f} s")
        if report.warnings:
            print("Warnings:")
            for w in report.warnings:
                print(f"  - {w}")
    return 0 if report.brep_valid else 1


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


def _cmd_train_ai(args: argparse.Namespace) -> int:
    from .ai.onnx_segmenter import DEFAULT_ONNX_PATH
    from .ai.train_export_onnx import train_and_export_onnx

    out_onnx = Path(args.out_onnx) if args.out_onnx else DEFAULT_ONNX_PATH
    stats = train_and_export_onnx(
        dataset_dir=args.out_dir,
        out_onnx=out_onnx,
        step_dir=args.step_dir,
        epochs=args.epochs,
    )
    print(json.dumps(stats, indent=2, ensure_ascii=False))
    return 0



def _cmd_batch(args: argparse.Namespace) -> int:
    from concurrent.futures import ThreadPoolExecutor
    from .io.mesh_loader import SUPPORTED_MESH_EXTS
    from .safe_worker import safe_reconstruct_to_step

    in_dir = Path(args.input_dir)
    if not in_dir.is_dir():
        print(f"Input directory not found: {in_dir}")
        return 1
    out_dir = Path(args.output_dir) if args.output_dir else (in_dir / "step_out")
    out_dir.mkdir(parents=True, exist_ok=True)

    cfg = PipelineConfig()
    if args.preset:
        apply_preset_to_config(cfg, args.preset)
    cfg.step_export_style = args.step_style
    cfg.step_schema = getattr(args, "step_schema", "AP214")
    if args.denoise:
        cfg.enable_denoising = True

    it = in_dir.rglob("*") if args.recursive else in_dir.iterdir()
    files = sorted(f for f in it if f.is_file() and f.suffix.lower() in SUPPORTED_MESH_EXTS)
    if not files:
        print(f"No supported mesh files found in {in_dir}")
        return 0

    print(f"Batch converting {len(files)} mesh files -> {out_dir} (style={cfg.step_export_style}, workers={args.workers})")

    def _run_one(src: Path) -> dict:
        rel = src.relative_to(in_dir)
        dst = out_dir / rel.with_suffix(".stp")
        if args.skip_existing and dst.is_file() and dst.stat().st_size > 0:
            return {"input": str(src), "output": str(dst), "status": "skipped", "brep_valid": True}
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            rep = safe_reconstruct_to_step(src, dst, cfg)
            return {
                "input": str(src),
                "output": str(dst),
                "status": "ok" if rep.get("brep_valid") else "warn",
                "brep_valid": bool(rep.get("brep_valid")),
                "is_solid": bool(rep.get("is_solid")),
                "fit_rms_mm": float(rep.get("fit_rms_mm", 0.0)),
                "elapsed_sec": float(rep.get("elapsed_sec", 0.0)),
            }
        except Exception as exc:
            return {"input": str(src), "output": str(dst), "status": "failed", "brep_valid": False, "error": str(exc)}

    if args.workers > 1:
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            results = list(ex.map(_run_one, files))
    else:
        results = [_run_one(f) for f in files]

    n_ok = sum(1 for r in results if r.get("brep_valid"))
    n_skip = sum(1 for r in results if r.get("status") == "skipped")
    n_fail = sum(1 for r in results if r.get("status") == "failed")
    report_path = out_dir / "batch_report.json"
    report_path.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Batch done: total={len(files)}, valid={n_ok}, skipped={n_skip}, failed={n_fail} | report={report_path}")
    return 0 if n_fail == 0 else 1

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
    p_conv.add_argument("--sharp-angle", type=float, default=None, help="Sharp feature dihedral angle threshold (deg)")
    p_conv.add_argument("--rms-threshold", type=float, default=None, help="Primitive fitting RMS threshold (mm)")
    p_conv.add_argument("--sewing-tol", type=float, default=None, help="OCCT sewing tolerance (mm)")
    p_conv.add_argument("--denoise", action="store_true", help="Enable feature-preserving bilateral denoising")
    p_conv.add_argument("--no-regularize", action="store_true", help="Disable global parallel/orthogonal/coaxial regularization")
    p_conv.add_argument("--no-fillet-strip", action="store_true", help="Disable automatic fillet stripping and re-filleting")
    p_conv.add_argument("--no-freeform", action="store_true", help="Disable GeomPlate freeform surface fallback")
    p_conv.add_argument("--no-coplanar-merge", action="store_true", help="Disable merging adjacent coplanar plane regions")
    p_conv.add_argument(
        "--step-style",
        choices=["editable_regions", "split_bodies", "single_solid"],
        default="single_solid",
        help="STEP export style: editable_regions | split_bodies | single_solid",
    )
    p_conv.add_argument(
        "--step-schema",
        choices=["AP214", "AP203", "AP242"],
        default="AP214",
        help="STEP schema protocol: AP214 (default) | AP203 | AP242",
    )
    p_conv.add_argument("--backend", choices=("traditional", "ai"), default="traditional", help="Segmentation backend")
    p_conv.add_argument("--assembly", action="store_true", help="Auto-split disconnected multi-body mesh into STEP assembly")
    p_conv.add_argument("--qa-report", default=None, help="Export self-contained HTML QA inspection report")
    p_conv.add_argument("--json", action="store_true", help="Output report as JSON")
    p_conv.set_defaults(func=_cmd_convert)

    p_bench = sub.add_parser("benchmark", help="Generate ground-truth mechanical parts and run full verification")
    p_bench.add_argument("--out-dir", default="benchmark_out", help="Output directory")
    p_bench.add_argument("--sharp-angle", type=float, default=28.0)
    p_bench.add_argument("--rms-threshold", type=float, default=0.05)
    p_bench.add_argument("--sewing-tol", type=float, default=0.05)
    p_bench.add_argument("--no-regularize", action="store_true")
    p_bench.add_argument("--no-fillet-strip", action="store_true")
    p_bench.set_defaults(func=_cmd_benchmark)

    p_ui = sub.add_parser("ui", aliases=["gui"], help="Launch Qt Fusion desktop workbench")
    p_ui.add_argument("input", nargs="?", default=None, help="Optional initial mesh file to open")
    p_ui.set_defaults(func=_cmd_ui)

    p_ai = sub.add_parser("train-ai", help="Generate labeled STEP->mesh dataset, train FacePrimNet, and export ONNX")
    p_ai.add_argument("--step-dir", default=None, help="Optional directory of STEP files (e.g. ABC Dataset)")
    p_ai.add_argument("--out-dir", default="ai_dataset", help="Dataset output directory")
    p_ai.add_argument("--out-onnx", default=None, help="Output ONNX path (defaults to bundled model path)")
    p_ai.add_argument("--epochs", type=int, default=80)
    p_ai.set_defaults(func=_cmd_train_ai)

    p_batch = sub.add_parser("batch", help="Batch auto-convert a folder of triangle meshes into STEP AP214")
    p_batch.add_argument("input_dir", help="Input folder containing STL/OBJ/PLY/OFF/FBX files")
    p_batch.add_argument("-o", "--output-dir", default=None, help="Output folder (defaults to <input_dir>/step_out)")
    p_batch.add_argument("-r", "--recursive", action="store_true", help="Recursively scan subdirectories")
    p_batch.add_argument("--preset", choices=tuple(PRESET_LABELS.keys()), default=None, help="Engineering preset")
    p_batch.add_argument(
        "--step-style",
        choices=["editable_regions", "split_bodies", "single_solid"],
        default="editable_regions",
        help="STEP export style",
    )
    p_batch.add_argument(
        "--step-schema",
        choices=["AP214", "AP203", "AP242"],
        default="AP214",
        help="STEP schema protocol: AP214 | AP203 | AP242",
    )
    p_batch.add_argument("--denoise", action="store_true", help="Enable bilateral denoising")
    p_batch.add_argument("--skip-existing", action="store_true", help="Skip files whose output .stp already exists")
    p_batch.add_argument("--workers", type=int, default=1, help="Number of parallel isolated worker processes")
    p_batch.set_defaults(func=_cmd_batch)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
