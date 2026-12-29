import numpy as np
import trimesh
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Pnt
from mesh2step.core.types import PipelineConfig
from mesh2step.io.mesh_loader import _build_meshdata_from_vf_fast
from mesh2step.reconstructors.assembly_reference import recover_explicit_prototype_reference,prototype_geometry_evidence
from mesh2step.export.step_audit import audit_shape

def test_explicit_bad_prototype_recovers_only_actual_source():
    source=trimesh.creation.box(extents=[2.,3.,4.])
    cfg=PipelineConfig(input_unit="mm",safe_mode=True,enable_verified_reduced_reference=True)
    m=_build_meshdata_from_vf_fast(source.vertices,source.faces,cfg,weld=False)
    wrong=BRepPrimAPI_MakeBox(gp_Pnt(-1,-1.5,-2),1.,3.,4.).Shape()
    replacement,info=recover_explicit_prototype_reference(wrong,{"warnings":[]},m,cfg)
    assert replacement is not wrong
    assert info["source_triangle_coverage"]==len(m.faces)
    assert info["assembly_reference_preflight"]["replacement"]["sampled_geometry_within_tolerance"]
    assert audit_shape(replacement)["is_solid"]
    assert abs(audit_shape(replacement)["volume_mm3"]-24.)<1e-9
    right=BRepPrimAPI_MakeBox(gp_Pnt(-1,-1.5,-2),2.,3.,4.).Shape()
    assert recover_explicit_prototype_reference(right,{},m,cfg)[0] is right
    off=PipelineConfig(input_unit="mm",safe_mode=True)
    assert recover_explicit_prototype_reference(wrong,{},m,off)[0] is wrong

def test_exact_inward_references_do_not_instance_similar_source_shells(tmp_path):
    from mesh2step.reconstructors.multi_body import split_and_reconstruct_assembly
    outer=trimesh.creation.box(extents=[20,20,20])
    left=trimesh.creation.box(extents=[2,2,2]);left.apply_translation([-4,0,0]);left.invert()
    right=trimesh.creation.box(extents=[2,2,2.00001]);right.apply_translation([4,0,0]);right.invert()
    p=tmp_path/"two-inward.stl";trimesh.util.concatenate([outer,left,right]).export(p)
    result=split_and_reconstruct_assembly(p,tmp_path/"two-inward.step",PipelineConfig(input_unit="mm"))
    inward=[b for b in result["bodies"] if b["inward_source_reference"]]
    assert len(inward)==2 and not any(b["is_reused_instance"] for b in inward)
    assert result["quality_grade"]=="C",result["delivery_audit"]
    identity=result["delivery_audit"]["source_reference_component_identity"]
    assert identity["all_sampled_geometry_within_tolerance"]
    positive=next(c for c in identity["components"] if c["source_signed_volume_mm3"]>0)
    assert abs(positive["positive_solid_volume_mm3"]-8000.)<1e-7
    assert positive["positive_solid_volume_relative_difference"]<1e-10

def test_direct_explicit_reference_audit_fails_for_wrong_component(tmp_path):
    from types import SimpleNamespace
    from mesh2step.export.step_audit import audit_delivery
    from mesh2step.export.step_exporter import export_step
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Compound
    from OCP.TopAbs import TopAbs_FACE
    from mesh2step.export.step_audit import _shape_map,_map_items
    a=trimesh.creation.box(extents=[100,100,100]);a.apply_translation([50,50,50])
    b=trimesh.creation.box(extents=[2,2,2]);b.apply_translation([201,1,1])
    src=trimesh.util.concatenate([a,b])
    builder=BRep_Builder();root=TopoDS_Compound();builder.MakeCompound(root)
    builder.Add(root,BRepPrimAPI_MakeBox(100,100,100).Shape())
    small=BRepPrimAPI_MakeBox(gp_Pnt(200,0,0),2,2,2).Shape()
    opened=TopoDS_Compound();builder.MakeCompound(opened)
    for i,face in enumerate(_map_items(_shape_map(small,TopAbs_FACE))):
        if i!=0:builder.Add(opened,face)
    builder.Add(root,opened)
    p=tmp_path/"missing-face.step";export_step(root,p,export_style="single_solid")
    m=SimpleNamespace(vertices=src.vertices,faces=src.faces,
        preprocess_report={"explicit_mixed_reference":True,"source_component_count":2})
    audit=audit_delivery(p,m,.05)
    assert audit["quality_grade"]=="F" and audit["source_reference_unsafe"]

def test_explicit_exact_reference_keeps_tiny_nondegenerate_source_triangle():
    from types import SimpleNamespace
    from mesh2step.reconstructors.brep_builder import build_ultra_safe_faceted_shape
    v=np.array([[0,0,0],[8.284e-5,0,0],[0,8.284e-5,0],[0,0,.2]])
    f=np.array([[0,2,1],[0,1,3],[1,2,3],[2,0,3]])
    m=SimpleNamespace(vertices=v,faces=f,is_watertight=True)
    assert np.linalg.norm(np.cross(v[2]-v[0],v[1]-v[0]))<1e-8
    _,old=build_ultra_safe_faceted_shape(m,max_tris=len(f),max_source_tris=12000)
    assert old["source_triangle_coverage"]==3 and not old["exact_faceted_reference_solid"]
    shape,new=build_ultra_safe_faceted_shape(m,max_tris=len(f),max_source_tris=12000,preserve_small_source_triangles=True)
    assert new["source_triangle_coverage"]==4
    assert new["exact_faceted_reference_solid"] and audit_shape(shape)["free_edges"]==0
