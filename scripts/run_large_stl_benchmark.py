"""Bounded end-to-end benchmark of explicitly sourced large binary STL inputs.

Run one conversion per invocation for unambiguous Linux peak RSS. The
original asset is not simplified by this runner. Timeouts and invalid output
are failures, not accepted models. All metric claims use the manifest's
explicit length units; printable assets are not manufacturing CAD.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import resource
import struct
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def run_bounded(cmd, cwd, env, stdout, timeout, rss_limit):
    """Measure peak child RSS; abort at an explicit process memory/time ceiling."""
    import signal
    t=time.monotonic()
    peak=0.
    status=None
    with subprocess.Popen(cmd,cwd=cwd,env=env,stdout=stdout,stderr=subprocess.STDOUT,
                          start_new_session=True) as p:
        while p.poll() is None:
            try:
                stat=Path(f"/proc/{p.pid}/status").read_text()
                rss=next(float(line.split()[1])/1024 for line in stat.splitlines() if line.startswith("VmHWM:"))
                peak=max(peak,rss)
            except (OSError,StopIteration,ValueError):
                pass
            if rss_limit and peak>rss_limit:
                status="memory_limit"
            elif time.monotonic()-t>timeout:
                status="timeout"
            if status:
                try:os.killpg(p.pid,signal.SIGKILL)
                except ProcessLookupError:pass
                break
            time.sleep(.25)
        rc=p.wait()
    # Linux RUSAGE_CHILDREN high-water RSS is measured independently;
    # the runner invokes only one conversion child before this point.
    peak=max(peak,resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss/1024)
    return rc,status,peak


def run_case(args):
    input_path = args.input.resolve()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    name = input_path.stem
    report = output / (name + ".json")
    destination = output / (name + ".step")
    log = output / (name + ".log")
    if report.exists() or destination.exists():
        raise FileExistsError("Use a fresh output directory; never overwrite an existing result")
    with input_path.open("rb") as f:
        header = f.read(84)
    count = struct.unpack_from("<I", header, 80)[0]
    if input_path.stat().st_size != 84 + 50 * count:
        # Some archived original STL models use ASCII. Do not remesh or
        # rewrite those files: require a manifest triangle count and
        # inspect the original bytes through the STL reader.
        if args.expected_triangles is None:
            raise ValueError("Expected complete binary STL, or a manifest triangle count for ASCII STL")
        import trimesh
        raw=trimesh.load_mesh(input_path,process=False)
        count=len(raw.faces)
    if args.expected_triangles is not None and count!=args.expected_triangles:
        raise ValueError("STL triangle count differs from source manifest")
    with input_path.open("rb") as f:
        sha = hashlib.file_digest(f, "sha256").hexdigest()
    if sha != args.sha256:
        raise ValueError("Input SHA256 differs from source manifest")
    config = output / "conversion_config.json"
    config.write_text(json.dumps({"fill_holes": False, "enable_denoising": False,
                                  "enable_spike_removal": False}))
    row = {"source": name, "triangles": count, "input_bytes": input_path.stat().st_size,
           "sha256": sha, "explicit_unit": args.unit, "timeout_sec": args.timeout,
           "engine_root": str(args.engine_root.resolve()),"rss_limit_mib":args.rss_limit_mib}
    cmd = [sys.executable, "-m", "mesh2step", "convert", str(input_path),
           str(destination), "--length-unit", args.unit, "--config", str(config), "--json"]
    if args.assembly:
        cmd.append("--assembly")
    if "stage-progress" in (args.engine_root / "mesh2step" / "cli.py").read_text(encoding="utf-8"):
        cmd.append("--stage-progress")
    env = {**os.environ, "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1",
           "MKL_NUM_THREADS": "1"}
    t = time.monotonic()
    with log.open("wb") as fh:
        rc,fault,peak=run_bounded(cmd,args.engine_root,env,fh,args.timeout,args.rss_limit_mib)
    row["returncode"]=rc
    row["status"]=fault or ("output" if destination.is_file() else "failed")
    row["conversion_wall_sec"] = time.monotonic() - t
    row["completed_stage_times"] = [line for line in log.read_text(encoding="utf-8",errors="replace").splitlines() if line.startswith("[STAGE]")]
    row["conversion_peak_rss_mib"] = peak
    # Persist the conversion result before any expensive secondary readback.
    report.write_text(json.dumps(row, indent=2))
    if row["status"] == "output":
        raw = log.read_text(encoding="utf-8", errors="replace")
        for i, char in enumerate(raw):
            if char != "{":
                continue
            try:
                result, _ = json.JSONDecoder().raw_decode(raw[i:])
            except ValueError:
                continue
            if isinstance(result, dict) and ("input_path" in result or ("num_components" in result and "delivery_audit" in result)):
                row["pipeline_grade"] = result.get("quality_grade")
                row["pipeline_audit"] = result.get("delivery_audit")
                row["stage_seconds"] = result.get("stage_seconds")
                row["warnings"] = result.get("warnings")
                break
        row["output_bytes"] = destination.stat().st_size
        row["independent_readback_pending"] = True
        report.write_text(json.dumps(row, indent=2))
        # Audit in a separate bounded child. Never count an output as verified
        # just because it exists or because the conversion exits normally.
        audit_path=output/(name+".audit.json")
        script = """
import json,sys
from mesh2step.core.types import PipelineConfig
from mesh2step.io.mesh_loader import load_and_preprocess
from mesh2step.export.step_audit import audit_delivery
p,out,unit,report=sys.argv[1:]
m=load_and_preprocess(p,PipelineConfig(input_unit=unit,fill_holes=False))
a=audit_delivery(out,m)
with open(report,'w') as f:json.dump(a,f,indent=2)
"""
        audit_start=time.monotonic()
        try:
            subprocess.run([sys.executable,"-c",script,str(input_path),str(destination),args.unit,str(audit_path)],
                           cwd=ROOT,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                           timeout=args.audit_timeout,check=True)
            row["independent_audit"]=json.loads(audit_path.read_text())
            pipeline_grade=row.get("pipeline_grade")
            raw_grade=row["independent_audit"].get("quality_grade")
            if (pipeline_grade=="F" and raw_grade!="F") or (pipeline_grade=="C" and raw_grade in ("A","B")):
                row["independent_audit"]["raw_independent_quality_grade"]=raw_grade
                row["independent_audit"]["quality_grade"]=pipeline_grade
                row["independent_audit"].setdefault("quality_reasons",[]).append("pipeline identified reference-only or failed output")
            row["independent_readback_pending"]=False
        except subprocess.TimeoutExpired:
            row["independent_audit_status"]="timeout"
        except Exception as exc:
            row["independent_audit_status"]=f"{type(exc).__name__}: {exc}"
        row["independent_audit_wall_sec"]=time.monotonic()-audit_start
    report.write_text(json.dumps(row,indent=2))
    print(json.dumps({k:v for k,v in row.items() if k not in ("pipeline_audit","warnings","independent_audit")},ensure_ascii=False))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--input",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("--sha256",required=True)
    p.add_argument("--expected-triangles",type=int,help="Manifest count, required for an ASCII STL input")
    p.add_argument("--unit",choices=["mm","m","cm","in","ft"],required=True)
    p.add_argument("--timeout",type=int,default=300)
    p.add_argument("--audit-timeout",type=int,default=120)
    p.add_argument("--rss-limit-mib",type=int,default=5000,help="Stop the conversion child above this peak RSS; 0 disables")
    p.add_argument("--engine-root",type=Path,default=ROOT)
    p.add_argument("--assembly",action="store_true")
    run_case(p.parse_args())

if __name__=="__main__":
    main()
