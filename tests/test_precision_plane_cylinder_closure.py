"""Delivery acceptance guards for exact residual plane/cylinder repair.

The native geometry route is separately exercised by the real dense NIST
lens benchmark. These unit tests intentionally stub the native operation to
isolate the transactional file replacement and source-evidence gate.
"""
from copy import deepcopy
from types import SimpleNamespace
import numpy as np
import pytest
from mesh2step.core.types import PipelineConfig
from mesh2step.export import delivery_recovery as recovery


def _fixture():
    mesh=SimpleNamespace(faces=np.zeros((10500,3),dtype=np.int64),preprocess_report={})
    d={"quality_grade":"C","brep_valid":True,"is_solid":False,"num_faces":10,
       "free_edges":8,"invalid_faces":0,"nonmanifold_edges":0,
       "analytic_area_ratio":1.0,"surface_types":{"GeomAbs_Plane":6,"GeomAbs_Cylinder":4},
       "deviation":{"source_watertight":True,"source_connected_components":1,
                    "mesh_to_step":{"max_mm":.002},"step_to_mesh":{"max_mm":.002},
                    "brep_tessellation_deflection_mm":.001,"bbox_max_difference_mm":.001}}
    final=deepcopy(d)
    final.update(quality_grade="A",is_solid=True,num_solids=1,free_edges=0)
    final["deviation"]["volume_relative_difference"]=.0001
    return mesh,d,final

def _mock_native(monkeypatch,final):
    from mesh2step.reconstructors import shared_edge
    from mesh2step.export import step_audit,step_exporter
    called=[]
    face=object()
    monkeypatch.setattr(step_audit,"read_step_shape",lambda path:face)
    def native(shape,mesh,cfg):
        called.append(shape)
        return object(),{"initial_free_edges":8,"final_free_edges":0}
    monkeypatch.setattr(shared_edge,"try_source_plane_cylinder_residual_repair",native)
    monkeypatch.setattr(step_exporter,"export_step",lambda shape,path,**kw:path.write_bytes(b"candidate"))
    monkeypatch.setattr(recovery,"audit_delivery",lambda *args:final)
    return called

@pytest.mark.parametrize("bad",["volume","free","face_count","type","grade","deviation"])
def test_failed_final_readback_does_not_replace_original(tmp_path,monkeypatch,bad):
    mesh,d,final=_fixture()
    if bad=="volume":final["deviation"]["volume_relative_difference"]=.0101
    elif bad=="free":final["free_edges"]=1
    elif bad=="face_count":final["num_faces"]=9
    elif bad=="type":final["surface_types"]={"GeomAbs_Plane":10}
    elif bad=="grade":final["quality_grade"]="C"
    elif bad=="deviation":final["deviation"]["step_to_mesh"]["max_mm"]=.05
    called=_mock_native(monkeypatch,final)
    p=tmp_path/"output.step";p.write_bytes(b"original")
    assert recovery.try_precision_plane_cylinder_closure(p,mesh,PipelineConfig(),d) is None
    assert len(called)==1 and p.read_bytes()==b"original"

def test_verified_solid_replaces_original_atomically(tmp_path,monkeypatch):
    mesh,d,final=_fixture();called=_mock_native(monkeypatch,final)
    p=tmp_path/"output.step";p.write_bytes(b"original")
    r=recovery.try_precision_plane_cylinder_closure(p,mesh,PipelineConfig(),d)
    assert r["quality_grade"]=="A" and r["precision_plane_cylinder_closure"]["final_free_edges"]==0
    assert called and p.read_bytes()==b"candidate"

@pytest.mark.parametrize("bad",["source_open","source_multi","scan_repair","many_free","safe_mode"])
def test_ineligible_source_is_not_touched(tmp_path,monkeypatch,bad):
    mesh,d,final=_fixture();called=_mock_native(monkeypatch,final)
    cfg=PipelineConfig()
    if bad=="source_open":d["deviation"]["source_watertight"]=False
    elif bad=="source_multi":d["deviation"]["source_connected_components"]=2
    elif bad=="scan_repair":mesh.preprocess_report={"geometry_repair_applied":True}
    elif bad=="many_free":d["free_edges"]=25
    else:cfg.safe_mode=True
    p=tmp_path/"output.step";p.write_bytes(b"original")
    assert recovery.try_precision_plane_cylinder_closure(p,mesh,cfg,d) is None
    assert not called and p.read_bytes()==b"original"
