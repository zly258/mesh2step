from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path
import numpy as np
from mesh2step.core.types import PipelineConfig
from mesh2step.export.delivery_recovery import recover_source_reference

def _audit(n, maxerr=0.,closed=True):
    return {"quality_grade":"A","brep_valid":True,"is_solid":closed,
            "num_faces":n,"num_solids":int(closed),"free_edges":0 if closed else 5,
            "invalid_faces":0,"deviation":{"mesh_to_step":{"max_mm":maxerr},
            "step_to_mesh":{"max_mm":maxerr},"bbox_max_difference_mm":maxerr,
            "brep_tessellation_deflection_mm":.01,"volume_relative_difference":0.}}

def test_large_exact_reference_transaction_is_strictly_c(tmp_path):
    n=13000;mesh=SimpleNamespace(vertices=np.zeros((3,3)),faces=np.zeros((n,3),dtype=int),is_watertight=True,preprocess_report={})
    cfg=PipelineConfig()
    out=tmp_path/"original.step";initial={"quality_grade":"F","brep_valid":False}
    def export(_shape,destination,**kwargs):Path(destination).write_bytes(b"verified exact source placeholder")
    for wrong,close,expected in [(0.,True,"C"),(.001,True,"F"),(0.,False,"F")]:
        out.write_bytes(b"old diagnostic")
        with patch("mesh2step.export.step_audit.mesh_source_metrics",return_value={"is_volume":True,"components":1}),              patch("mesh2step.reconstructors.brep_builder.build_ultra_safe_faceted_shape",return_value=(object(),{"source_triangle_coverage":n,"exact_faceted_reference_solid":True})) as builder,              patch("mesh2step.export.step_exporter.export_step",side_effect=export),              patch("mesh2step.export.delivery_recovery.audit_delivery",return_value=_audit(n,wrong,close)):
            q=recover_source_reference(out,mesh,cfg,dict(initial),[])
            assert q["quality_grade"]==expected
            assert builder.call_args.kwargs["max_exact_solid_tris"]==25000
            if expected=="C":
                assert q["large_exact_source_reference"] and q["exact_faceted_reference_solid"]
                assert out.read_bytes()==b"verified exact source placeholder"
            else:
                assert out.read_bytes()==b"old diagnostic"

def test_large_rescue_does_not_invent_single_source_volume(tmp_path):
    n=13000;mesh=SimpleNamespace(vertices=np.zeros((3,3)),faces=np.zeros((n,3),dtype=int),is_watertight=True,preprocess_report={})
    cfg=PipelineConfig()
    out=tmp_path/"original.step";out.write_bytes(b"old diagnostic")
    with patch("mesh2step.export.step_audit.mesh_source_metrics",return_value={"is_volume":False,"components":2}),          patch("mesh2step.reconstructors.brep_builder.build_ultra_safe_faceted_shape",side_effect=AssertionError("unverified source")):
        q=recover_source_reference(out,mesh,cfg,{"quality_grade":"F","brep_valid":False},[])
        assert q["quality_grade"]=="F" and out.read_bytes()==b"old diagnostic"
