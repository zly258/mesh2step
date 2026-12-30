import numpy as np
import trimesh
from mesh2step.core.types import PipelineConfig
from mesh2step.io.mesh_loader import load_and_preprocess
from mesh2step.reconstructors.signed_shell_reference import _prove_positive_source_winding,build_signed_source_shell_reference

def test_minor_winding_correction_preserves_geometry_and_orientation():
    m=trimesh.creation.icosphere(subdivisions=4,radius=10)
    f=m.faces.copy();f[1]=f[1,::-1]
    ans=_prove_positive_source_winding(m.vertices,f)
    assert ans is not None
    fixed,proof=ans
    assert np.array_equal(np.sort(fixed,axis=1),np.sort(f,axis=1))
    assert proof['reoriented_source_triangles']==1 and proof['source_coordinates_unchanged']
    assert trimesh.Trimesh(m.vertices,fixed,process=False).is_volume

def test_negative_and_ambiguous_winding_are_not_promoted():
    m=trimesh.creation.icosphere(subdivisions=2)
    assert _prove_positive_source_winding(m.vertices,m.faces[:,::-1]) is None
    f=m.faces.copy();f[:len(f)//4]=f[:len(f)//4,::-1]
    assert _prove_positive_source_winding(m.vertices,f) is None

def test_failed_signed_mesh_shell_reference_retains_original_geometry(tmp_path):
    outer=trimesh.creation.box(extents=(20,20,20))
    inner=trimesh.creation.box(extents=(3,3,3));inner.invert()
    src=tmp_path/"source.stl";trimesh.util.concatenate([outer,inner]).export(src)
    cfg=PipelineConfig();mesh=load_and_preprocess(src,cfg)
    target=tmp_path/"out.step"
    assert build_signed_source_shell_reference(src,mesh,cfg,target,{"quality_grade":"B"},_min_triangles=1) is None
    assert not target.exists()
    q=build_signed_source_shell_reference(src,mesh,cfg,target,{"quality_grade":"F"},debug=True,_min_triangles=1)
    assert q is not None and target.exists(),q
    assert q["quality_grade"]=="C" and q["num_solids"]==0 and q["num_shells"]==2 and q["free_edges"]==0
    p=q["source_signed_shell_reference"]
    assert p["source_triangle_coverage"]==len(mesh.faces) and p["source_coordinates_unchanged"]
    assert p["reference_only"] and len(p["independent_step_shell_identity"])==2
    assert sorted(np.sign(x["readback_signed_volume_mm3"]) for x in p["independent_step_shell_identity"])==[-1,1]
    assert p["combined_error_mm"]<=.05
