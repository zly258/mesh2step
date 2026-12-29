"""Run source-only geometric bore recognition against pinned CAD references.

This is independent of reconstruction/STEP delivery, and does not claim
hole feature-tree or manufacturing-termination recovery.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from mesh2step.core.types import PipelineConfig,PrimitiveType
from mesh2step.io.mesh_loader import load_and_preprocess
from mesh2step.geometry.segmentation import segment_mesh
from mesh2step.geometry.fitting import fit_region_primitive
from mesh2step.geometry.region_refinement import refine_automatic_regions
from mesh2step.geometry.regularization import regularize_primitives
from mesh2step.reconstructors.feature_recognizer import recognize_features
from scripts.benchmark_bore_candidates import evaluate


def run_case(case, directory, out):
    n=case["name"]
    src=directory/(n+".source.step")
    stl=directory/(n+".stl")
    if (hashlib.sha256(src.read_bytes()).hexdigest()!=case["source_sha256"]
            or hashlib.sha256(stl.read_bytes()).hexdigest()!=case["stl_sha256"]):
        raise ValueError("source checksum mismatch")
    if case["unit"]!="mm":
        raise ValueError("unverified metric source")
    cfg=PipelineConfig(input_unit="mm")
    t=time.monotonic()
    mesh=load_and_preprocess(stl,cfg)
    regions,rag,labels=segment_mesh(mesh,cfg)
    fits={}
    for r in regions:
        f=fit_region_primitive(mesh,r,cfg)
        if cfg.enable_freeform_fallback and f.rms_error>cfg.rms_threshold_mm*1.5:
            f.ptype=PrimitiveType.FREEFORM
        fits[r.region_id]=f
    regions,fits,rag,labels=refine_automatic_regions(mesh,regions,fits,cfg)
    if cfg.enable_regularization:
        regularize_primitives(mesh,regions,fits,cfg)
    evidence=recognize_features(regions,fits,mesh.bbox_diag,mesh=mesh)
    features=out/(n+".features.json")
    features.write_text(json.dumps(evidence,indent=2))
    result=evaluate(src,features)
    result["fit_and_evaluation_sec"]=time.monotonic()-t
    result["source_sha256"]=case["source_sha256"]
    result["stl_sha256"]=case["stl_sha256"]
    (out/(n+".json")).write_text(json.dumps(result,indent=2))
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--manifest",type=Path,action="append",required=True)
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    a.output.mkdir(parents=True,exist_ok=True)
    results={}
    for m in a.manifest:
        for case in json.loads(m.read_text()):
            name=case["name"]
            try:
                r=run_case(case,m.parent,a.output)
            except Exception as exc:
                r={"error":str(exc)}
            results[name]=r
            print(name,r.get("truth_count"),r.get("predicted_count"),r.get("matched"),r.get("error",""),flush=True)
            (a.output/"summary.json").write_text(json.dumps(results,indent=2))
    valid=[r for r in results.values() if "matched" in r]
    total={k:sum(r[k] for r in valid) for k in ("truth_count","predicted_count","matched")}
    total["successfully_measured_cases"]=len(valid)
    total["cases"]=len(results)
    print(json.dumps(total),flush=True)
if __name__=="__main__":
    main()
