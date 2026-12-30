from pathlib import Path
import numpy as np
import trimesh
from mesh2step.core.types import PipelineConfig
from mesh2step.io.mesh_loader import load_and_preprocess
from mesh2step.pipeline import convert_mesh_to_step,_verified_positive_stl_components

def test_auto_stl_independent_positive_components(tmp_path):
    a=trimesh.creation.box(extents=(10,20,30)); b=trimesh.creation.box(extents=(7,9,12));b.apply_translation((30.,0.,0.))
    source=tmp_path/"two.stl";trimesh.util.concatenate([a,b]).export(source)
    cfg=PipelineConfig()
    report=convert_mesh_to_step(source,tmp_path/"two.step",cfg)
    q=report.delivery_audit
    assert report.quality_grade in ("A","B"),q
    assert q["num_solids"]==2 and q["free_edges"]==0 and q["stl_component_audit"]["verified"]
    assert q["stl_component_audit"]["actual"]==2

def test_inward_source_shell_not_split_into_positive_solid(tmp_path):
    outer=trimesh.creation.box(extents=(20,20,20)); inner=trimesh.creation.box(extents=(5,5,5));inner.invert()
    source=tmp_path/"void.stl";trimesh.util.concatenate([outer,inner]).export(source)
    cfg=PipelineConfig()
    mesh=load_and_preprocess(source,cfg)
    assert _verified_positive_stl_components(mesh,source,cfg) is None

def test_assembly_grade_from_complete_occurrence_proof_over_budget(tmp_path,monkeypatch):
    import mesh2step.reconstructors.multi_body as mb
    monkeypatch.setattr(mb,"_ASSEMBLY_AGGREGATE_TRIANGLE_BUDGET",1)
    a=trimesh.creation.box(extents=(10,20,30));b=trimesh.creation.box(extents=(4,7,9));b.apply_translation((30.,0.,0.))
    p=tmp_path/"two.stl";trimesh.util.concatenate([a,b]).export(p)
    rep=convert_mesh_to_step(p,tmp_path/"two.step")
    assert rep.quality_grade in ("A","B"),rep.delivery_audit
    assert rep.delivery_audit.get("occurrence_only_assembly_acceptance")
    assert rep.delivery_audit["deviation"]["source_connected_components"]==2


def test_bounded_closed_reference_is_not_strict_occurrence_acceptance():
    from mesh2step.reconstructors.multi_body import _bounded_closed_occurrence_reference
    row={"verified":False,"source_is_volume":True,"num_solids":1,"valid_solids":1,
         "free_edges":0,"invalid_faces":0,"num_faces":10,"native_face_witness_count":10,
         "volume_relative_difference":.002,"bbox_max_error_mm":.015,
         "mesh_to_step_max_mm":.06,"step_to_mesh_max_mm":.04,"tessellation_deflection_mm":.005}
    identity={"expected":1,"actual":1,"verified":False,"matches":[row],
              "errors":[{"reason":"geometry_or_topology_mismatch"}]}
    assert _bounded_closed_occurrence_reference(identity,1,.05)
    assert not identity["verified"]  # never A/B; source is only C
    row["free_edges"]=1
    assert not _bounded_closed_occurrence_reference(identity,1,.05)
    row["free_edges"]=0;row["mesh_to_step_max_mm"]=.5
    assert not _bounded_closed_occurrence_reference(identity,1,.05)


def test_complete_large_reference_proof_does_not_promote_to_success():
    from mesh2step.reconstructors.multi_body import _accept_verified_occurrence_assembly
    q={"brep_valid":True,"is_solid":True,"num_solids":1,"free_edges":0,"invalid_faces":0,"volume_mm3":100.}
    row={"verified":True,"source_is_volume":True,"num_solids":1,"valid_solids":1,"free_edges":0,"invalid_faces":0,
         "num_faces":10,"native_face_witness_count":10,"volume_relative_difference":.001,
         "bbox_max_error_mm":.01,"mesh_to_step_max_mm":.02,"step_to_mesh_max_mm":.03,
         "tessellation_deflection_mm":.01,"source_volume_mm3":100.1,"step_volume_mm3":100.}
    identity={"verified":True,"expected":1,"actual":1,"matches":[row]}
    bodies=[{"part_delivery_grade":"C"}]
    assert not _accept_verified_occurrence_assembly(q,identity,bodies,1,.05)
    assert _accept_verified_occurrence_assembly(q,identity,bodies,1,.05,reference_only=True)
    assert q["quality_grade"]=="C" and q["occurrence_only_reference_verification"]
    assert not q.get("occurrence_only_assembly_acceptance",False)
    row["mesh_to_step_max_mm"]=.06
    assert not _accept_verified_occurrence_assembly(q,identity,bodies,1,.05,reference_only=True)
