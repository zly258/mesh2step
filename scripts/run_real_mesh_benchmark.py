"""Reproducible public real-data benchmark; does not redistribute source CAD.

Run this from the candidate repository, using the same interpreter/config
for baseline and candidate. Public sources have pinned checksums. Use
--prepare to download source files; otherwise local inputs are required.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.request
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from mesh2step.export.step_audit import audit_delivery, audit_step
from mesh2step.io.mesh_loader import load_and_preprocess
from mesh2step.core.types import PipelineConfig


def checked_download(url, path, sha):
    import tempfile
    if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest()==sha:
        return
    path.parent.mkdir(parents=True,exist_ok=True)
    with urllib.request.urlopen(url,timeout=45) as response:
        data=response.read(200*1024*1024+1)
    if len(data)>200*1024*1024 or hashlib.sha256(data).hexdigest()!=sha:
        raise ValueError(f"Source size/checksum mismatch: {url}")
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as tmp:
        tmp.write(data);temp=Path(tmp.name)
    temp.replace(path)


def prepare_inputs(manifest,input_dir,dataset):
    input_dir.mkdir(parents=True,exist_ok=True)
    if dataset=="ros":
        for case in manifest["ros_industrial"]:
            checked_download(case["url"],input_dir/(case["name"]+".stl"),case["sha256"])
    else:
        from OCP.StlAPI import StlAPI_Writer
        from OCP.BRepMesh import BRepMesh_IncrementalMesh
        from mesh2step.export.step_audit import read_step_shape
        source=manifest[dataset]
        if dataset=="nist":
            archive=input_dir/"NIST-PMI-STEP-Files.zip"
            checked_download(source["archive_url"],archive,source["archive_sha256"])
        for case in source["cases"]:
            step=input_dir/(case["name"]+".source.step")
            if dataset=="nist":
                with zipfile.ZipFile(archive) as z:
                    data=z.read(case["source_zip_path"])
                    if hashlib.sha256(data).hexdigest()!=case["source_sha256"]:
                        raise ValueError("NIST STEP checksum mismatch")
                    step.write_bytes(data)
            else:
                checked_download(case["source_url"],step,case["source_sha256"])
            shape=read_step_shape(step)
            m=BRepMesh_IncrementalMesh(shape,case["deflection_mm"],False,case["angular_deflection_rad"],True)
            m.Perform()
            writer=StlAPI_Writer()
            if hasattr(writer,"SetASCIIMode"):writer.SetASCIIMode(False)
            else:writer.ASCIIMode=False
            writer.Write(shape,str(input_dir/(case["name"]+".stl")))


def compare_original_cad(source_step, delivered_step):
    """Separate geometry benchmark against the archived original B-Rep.

    Neither the converter nor its grade receives original CAD geometry.
    Two independently tessellated surfaces are compared with extra samples;
    this is still a sampled estimate, not a continuous Hausdorff certificate.
    """
    from mesh2step.export.step_audit import read_step_shape, _sample_surface, _surface_distances, _stats
    from mesh2step.geometry.brep_sampling import _extract_brep_triangulation
    d=.002
    av,af=_extract_brep_triangulation(read_step_shape(source_step),linear_deflection=d,angular_deflection=.08)
    bv,bf=_extract_brep_triangulation(read_step_shape(delivered_step),linear_deflection=d,angular_deflection=.08)
    a=_surface_distances(_sample_surface(av,af,512),bv,bf)
    b=_surface_distances(_sample_surface(bv,bf,512),av,af)
    return {"tessellation_deflection_each_mm":d,"source_cad_to_step":_stats(a),
            "step_to_source_cad":_stats(b),
            "sampled_max_plus_two_deflections_mm":float(max(a.max(),b.max())+2*d)}


def run_case(case,input_dir,out_dir,engine_root,timeout):
    n=case["name"];inp=input_dir/(n+".stl");out=out_dir/(n+".step")
    if not inp.is_file():
        return {"name":n,"status":"missing_input"}
    actual_sha=hashlib.sha256(inp.read_bytes()).hexdigest()
    source_step=input_dir/(n+".source.step")
    if "source_sha256" in case and (not source_step.exists() or hashlib.sha256(source_step.read_bytes()).hexdigest()!=case["source_sha256"]):
        return {"name":n,"status":"source_cad_checksum_mismatch"}
    if "sha256" in case and actual_sha!=case["sha256"]:
        return {"name":n,"status":"source_checksum_mismatch"}
    if "stl_sha256" in case and actual_sha!=case["stl_sha256"]:
        return {"name":n,"status":"derived_stl_checksum_mismatch"}
    config=out_dir/"conversion_config.json"
    cmd=[sys.executable,"-m","mesh2step","convert",str(inp),str(out),
         "--length-unit",case["unit"],"--config",str(config),"--json"]
    env={**os.environ,"OMP_NUM_THREADS":"1","OPENBLAS_NUM_THREADS":"1","MKL_NUM_THREADS":"1"}
    start=time.monotonic()
    import OCP
    row={"name":n,"source_sha256":actual_sha,"unit":case["unit"],"ocp_version":OCP.__version__,
         "derived_stl_matches_manifest":case.get("stl_sha256")==actual_sha if "stl_sha256" in case else None,
         "declared_source_watertight":case["watertight"]}
    try:
        p=subprocess.run(cmd,cwd=engine_root,env=env,capture_output=True,text=True,errors="replace",timeout=timeout)
        row.update(status="output" if out.exists() else "failed",returncode=p.returncode,wall_seconds=time.monotonic()-start)
        (out_dir/(n+".log")).write_text(p.stdout+"\n"+p.stderr,encoding="utf-8")
        # Native OCCT progress lines can precede JSON. Only accept the
        # complete report object, not an arbitrary nested JSON fragment.
        for i in (i for i,c in enumerate(p.stdout) if c=="{"):
            try:
                report,_=json.JSONDecoder().raw_decode(p.stdout[i:])
                if isinstance(report,dict) and "input_path" in report:
                    row["pipeline_quality_grade"]=report.get("quality_grade")
                    row["pipeline_warnings"]=report.get("warnings",[])
                    break
            except (ValueError,TypeError):
                continue
        if out.is_file():
            mesh=load_and_preprocess(inp,PipelineConfig(input_unit=case["unit"],fill_holes=False))
            row["actual_input_watertight"]=bool(mesh.is_watertight)
            row["independent_audit"]=audit_delivery(out,mesh)
            reported=row.get("pipeline_quality_grade")
            # The independent topology/source audit can give a readable
            # diagnostic STEP a C even when the conversion pipeline has
            # identified an unsafe or incomplete result. Never promote a
            # pipeline F, and never upgrade a declared C to A/B.
            raw_grade=row["independent_audit"].get("quality_grade")
            if (reported=="F" and raw_grade!="F") or (reported=="C" and raw_grade in ("A","B")):
                row["independent_audit"]["raw_independent_quality_grade"]=raw_grade
                row["independent_audit"]["quality_grade"]=reported
                row["independent_audit"].setdefault("quality_reasons",[]).append("pipeline declares reference-only or failed output")
            source_step=input_dir/(case["name"]+".source.step")
            if source_step.is_file():
                truth=audit_step(source_step)
                row["ground_truth"]=truth
                qa=row["independent_audit"]
                if truth.get("is_solid") and qa.get("is_solid"):
                    row["ground_truth_volume_error_ratio"]=abs(qa["volume_mm3"]-truth["volume_mm3"])/truth["volume_mm3"]
                    import numpy as np
                    row["ground_truth_bbox_error_mm"]=float(np.max(np.abs(np.asarray(qa["bbox_mm"])-np.asarray(truth["bbox_mm"]))))
                    row["ground_truth_sampled_geometry"]=compare_original_cad(source_step,out)
    except subprocess.TimeoutExpired:
        row.update(status="timeout",wall_seconds=time.monotonic()-start)
    except Exception as exc:
        row.update(status="audit_error",error=f"{type(exc).__name__}: {exc}")
    (out_dir/(n+".json")).write_text(json.dumps(row,indent=2,ensure_ascii=False),encoding="utf-8")
    print(n,row.get("status"),row.get("independent_audit",{}).get("quality_grade"),flush=True)
    return row


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dataset",choices=["ros","nist","nist_industry"],default="ros")
    p.add_argument("--input-dir",type=Path,required=True)
    p.add_argument("--out-dir",type=Path,required=True)
    p.add_argument("--engine-root",type=Path,default=ROOT)
    p.add_argument("--prepare",action="store_true")
    p.add_argument("--timeout",type=float,default=300)
    p.add_argument("--workers",type=int,default=1,help="Use 1 for reproducible timing")
    p.add_argument("--case",action="append",help="Exact case names; default full suite")
    args=p.parse_args()
    args.input_dir=args.input_dir.resolve();args.out_dir=args.out_dir.resolve()
    manifest=json.loads((ROOT/"docs/real_benchmark_sources.json").read_text(encoding="utf-8"))
    cases=manifest["ros_industrial"] if args.dataset=="ros" else manifest[args.dataset]["cases"]
    if args.case:
        cases=[c for c in cases if c["name"] in args.case]
        if len(cases)!=len(set(args.case)):p.error("Unknown case")
    if args.prepare:prepare_inputs(manifest,args.input_dir,args.dataset)
    args.out_dir.mkdir(parents=True,exist_ok=True)
    if any(args.out_dir.glob("*.step")) or (args.out_dir/"summary.json").exists():
        p.error("Use a fresh output directory; existing outputs are not overwritten")
    (args.out_dir/"conversion_config.json").write_text(json.dumps({"fill_holes":False,"enable_denoising":False,"enable_spike_removal":False}))
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1,args.workers)) as pool:
        rows=list(pool.map(lambda r:run_case(r,args.input_dir,args.out_dir,args.engine_root.resolve(),args.timeout),cases))
    (args.out_dir/"summary.json").write_text(json.dumps(rows,indent=2,ensure_ascii=False))
    grades={g:sum(r.get("independent_audit",{}).get("quality_grade")==g for r in rows) for g in ("A","B","C","F")}
    print(json.dumps({"cases":len(rows),"grades":grades,"closed_solids":sum(bool(r.get("independent_audit",{}).get("is_solid")) for r in rows)}))

if __name__=="__main__":
    main()
