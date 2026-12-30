from pathlib import Path
import numpy as np
import trimesh
from mesh2step.io.fbx_loader import load_fbx_parts,load_fbx_native
from mesh2step.core.types import PipelineConfig
from mesh2step.reconstructors.multi_body import split_and_reconstruct_assembly

def fixture(path):
    m=trimesh.creation.box(extents=[2,2,2]);m.apply_translation([1,1,1])
    v=','.join(map(str,m.vertices.ravel()))
    f=m.faces.copy();f[:,-1]=-f[:,-1]-1
    inds=','.join(map(str,f.ravel()))
    path.write_text(f'''Objects: {{
 Geometry: 101, "Geometry::Box", "Mesh" {{
  Vertices: *{len(m.vertices)*3} {{ a: {v} }}
  PolygonVertexIndex: *{len(f)*3} {{ a: {inds} }}
 }}
 Model: 200, "Model::Assembly", "Null" {{
  Properties70: {{
   P: "Lcl Translation", "Lcl Translation", "", "A", 10,20,30
  }}
 }}
 Model: 201, "Model::First", "Mesh" {{
  Properties70: {{
   P: "Lcl Translation", "Lcl Translation", "", "A", 0,0,0
  }}
 }}
 Model: 202, "Model::Second", "Mesh" {{
  Properties70: {{
   P: "Lcl Translation", "Lcl Translation", "", "A", 2,0,0
  }}
 }}
}}
Connections: {{
 C: "OO",101,201
 C: "OO",101,202
 C: "OO",201,200
 C: "OO",202,200
 C: "OO",200,0
}}
''')

def test_preserve_explicit_model_occurrences_and_placement(tmp_path):
    p=tmp_path/"scene.fbx";fixture(p)
    parts=load_fbx_parts(p)
    assert len(parts)==2
    assert parts[0].model_path==("Assembly","First")
    assert parts[1].model_path==("Assembly","Second")
    assert parts[0].geometry_id==parts[1].geometry_id==101
    assert np.allclose(parts[0].vertices.min(0),[10,20,30])
    assert np.allclose(parts[1].vertices.min(0),[12,20,30])
    assert np.allclose(parts[1].world_transform_mm[:3,3],[12,20,30])
    assert np.allclose(load_fbx_native(p).bounds,np.array([[10,20,30],[14,22,32]]))
    larger=load_fbx_parts(p,scale_to_mm=1000)
    assert np.allclose(larger[1].vertices.min(0),[12000,20000,30000])

def test_touching_fbx_occurrences_remain_two_independent_bodies(tmp_path):
    p=tmp_path/"scene.fbx";fixture(p)
    q=split_and_reconstruct_assembly(p,tmp_path/"scene.step",PipelineConfig(input_unit="mm"))
    assert q["structure_source"]=="fbx_model_occurrences"
    assert q["explicit_source_occurrences"]==2
    assert q["raw_components"]==2 and q["num_bodies"]==2
    assert q["num_solids"]==2 and q["quality_grade"] in ("A","B")
    assert sorted(b["source_node_path"][-1] for b in q["bodies"])==["First","Second"]

def test_nested_names_and_per_occurrence_readback(tmp_path):
    p=tmp_path/"scene.fbx";fixture(p)
    step=tmp_path/"scene.step"
    q=split_and_reconstruct_assembly(p,step,PipelineConfig(input_unit="mm"))
    a=q["delivery_audit"]["fbx_occurrence_audit"]
    assert a["verified"],a
    assert a["actual"]==2
    paths=[e["path"] for e in a["matches"]]
    assert sorted(p[:2] for p in paths)==[["Assembly","First"],["Assembly","Second"]]
    assert all(m["num_solids"]==1 and m["verified"] for m in a["matches"])
    assert q["unique_prototypes"]==1

def test_default_cli_fbx_preserves_hierarchy(tmp_path):
    import sys,subprocess,json,os
    p=tmp_path/"scene.fbx";fixture(p)
    step=tmp_path/"scene.step"
    run=subprocess.run([sys.executable,"-m","mesh2step.cli","convert",str(p),"-o",str(step),
                        "--length-unit","mm","--json","--require-verified-solid"],
                       capture_output=True, text=True,timeout=60)
    assert run.returncode==0,run.stderr
    q=json.loads(run.stdout)
    assert q["delivery_audit"]["fbx_occurrence_audit"]["verified"]
    assert q["structure_source"]=="fbx_model_occurrences"

def test_python_api_and_isolated_worker_preserve_source_objects(tmp_path):
    from mesh2step.pipeline import convert_mesh_to_step
    from mesh2step.safe_worker import safe_reconstruct_to_step
    p=tmp_path/"scene.fbx";fixture(p);cfg=PipelineConfig(input_unit="mm")
    rep=convert_mesh_to_step(p,tmp_path/"api.step",cfg)
    assert rep.quality_grade in ("A","B")
    assert rep.delivery_audit["fbx_occurrence_audit"]["actual"]==2
    q=safe_reconstruct_to_step(p,tmp_path/"isolated.step",cfg,timeout_sec=60)
    assert q["quality_grade"] in ("A","B")
    assert q["delivery_audit"]["fbx_occurrence_audit"]["actual"]==2
    assert q["num_components"]==2

def test_local_pivot_and_transform_order():
    from mesh2step.io.fbx_loader import _structured_local_properties
    props={"Lcl Translation":[10.,0.,0.],"RotationPivot":[1.,0.,0.],
           "Lcl Rotation":[0.,0.,90.],"ScalingPivot":[0.,0.,0.],
           "InheritType":[1]}
    tf,g,inherit=_structured_local_properties(props)
    assert inherit==1
    assert np.allclose(tf@np.array([1.,0.,0.,1.]),[11.,0.,0.,1.])
    assert np.allclose(tf@np.array([2.,0.,0.,1.]),[11.,1.,0.,1.])

def test_concave_source_polygon_triangulates_without_inventing_material():
    from mesh2step.io.fbx_loader import _triangulate_polygon_vertex_indices
    # L-shaped n-gon. A fan can cross its re-entrant corner.
    v=np.array([[0,0,0],[3,0,0],[3,1,0],[1,1,0],[1,3,0],[0,3,0]],float)
    g=_triangulate_polygon_vertex_indices(np.array([0,1,2,3,4,-6]),v)
    assert len(g)==4
    xyz=v[g];area=np.linalg.norm(np.cross(xyz[:,1]-xyz[:,0],xyz[:,2]-xyz[:,0]),axis=1).sum()/2
    assert np.isclose(area,5.)
    assert not any((p[:,0]>1).all() and (p[:,1]>1).all() for p in xyz)
    # Badly nonplanar quad has no unique source polygon tessellation.
    import pytest
    with pytest.raises(ValueError,match="nonplanar"):
        _triangulate_polygon_vertex_indices(np.array([0,1,2,-4]),np.array([[0,0,0],[1,0,0],[1,1,.5],[0,1,0]]))
