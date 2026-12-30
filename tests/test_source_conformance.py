import numpy as np
import trimesh
from mesh2step.io.source_conformance import conform_source_t_junctions
from mesh2step.io.mesh_loader import load_and_preprocess
from mesh2step.core.types import PipelineConfig

def _tjunction(offset=0.):
    m=trimesh.creation.box(extents=[10.,20.,30.])
    v=np.array(m.vertices); f=np.array(m.faces);a,b,c=f[0]
    # The original neighbor retains its unsplit common edge. Add an
    # observed midpoint to only one side to simulate CAD tessellation.
    pt=(v[a]+v[b])*.5
    pt[0]+=offset
    j=len(v);v=np.vstack([v,pt]);f=np.vstack([f[1:],[[a,j,c],[j,b,c]]])
    return v,f

def test_collinear_source_tjunction_is_subdivided_with_no_new_vertices():
    v,f=_tjunction();m=trimesh.Trimesh(vertices=v,faces=f,process=False)
    assert not m.is_watertight
    r,proof=conform_source_t_junctions(v,f)
    n=trimesh.Trimesh(vertices=v,faces=r,process=False)
    assert n.is_volume and n.is_watertight
    assert proof['new_vertices']==proof['filled_holes']==0
    assert proof['matched_boundary_chains']==1
    assert proof['source_boundary_edges']==3
    assert proof['bounded_geometry_change_mm']<1e-10
    assert np.isclose(m.area,n.area) and np.isclose(m.volume,n.volume)

def test_real_open_boundary_and_noncollinear_chain_are_not_closed():
    v,f=_tjunction(.02)
    assert conform_source_t_junctions(v,f) is None
    v,f=_tjunction()
    assert conform_source_t_junctions(v,f[1:]) is None

def test_loader_retains_source_conformance_and_no_fill_claim(tmp_path):
    v,f=_tjunction()
    p=tmp_path/'source.stl'
    trimesh.Trimesh(vertices=v,faces=f,process=False).export(p)
    m=load_and_preprocess(p,PipelineConfig(input_unit='mm'))
    assert m.is_watertight
    r=m.preprocess_report
    assert not r['geometry_repair_applied'] and not r['source_watertight']
    assert r['source_topology_conformance']['filled_holes']==0
    assert r['result_faces']==r['source_faces']+1

def test_binary_stl_quantization_is_bounded_and_not_hole_repair(tmp_path):
    # A translated, rotated CAD face has exact collinearity before float32
    # serialization. Its observed midpoint departs from the rounded
    # endpoint line by ~10 micrometres / 1000 (0.0000105 mm).
    m=trimesh.creation.box(extents=[10.,20.,30.])
    v=np.array(m.vertices);f=np.array(m.faces);a,b,c=f[0]
    j=len(v);v=np.vstack([v,v[a]*.37+v[b]*.63])
    f=np.vstack([f[1:],[[a,j,c],[j,b,c]]])
    mat=trimesh.transformations.rotation_matrix(.11,[1.,2.,3.])[:3,:3]
    v=(v@mat.T+[150.39185158,.000103,28.1])
    rounded=v.astype(np.float32).astype(float)
    assert conform_source_t_junctions(rounded,f) is None
    p=tmp_path/'translated.stl'
    trimesh.Trimesh(vertices=v,faces=f,process=False).export(p)
    md=load_and_preprocess(p,PipelineConfig(input_unit='mm'))
    assert md.is_watertight
    proof=md.preprocess_report['source_topology_conformance']
    assert proof['serialized_coordinate_ulp_mm']>0
    assert 0<proof['bounded_geometry_change_mm']<=proof['chain_departure_limit_mm']<=.00005
    assert proof['filled_holes']==proof['new_vertices']==0
    assert not md.preprocess_report['geometry_repair_applied']
    # No binary-coordinate uncertainty is inferred for an ASCII STL.
    from trimesh.exchange.stl import export_stl_ascii
    ascii_path=tmp_path/'translated_ascii.stl'
    ascii_path.write_text(export_stl_ascii(trimesh.Trimesh(vertices=rounded,faces=f,process=False)))
    assert not load_and_preprocess(ascii_path,PipelineConfig(input_unit='mm')).is_watertight
    # A real gap remains open, even when serialized in binary.
    v[-1]+=[.02,0.,0.]
    bad=tmp_path/'real_gap.stl'
    trimesh.Trimesh(vertices=v,faces=f,process=False).export(bad)
    assert not load_and_preprocess(bad,PipelineConfig(input_unit='mm')).is_watertight

def test_binary_ulp_proof_counts_in_independent_delivery_gate(tmp_path):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.gp import gp_Pnt,gp_Trsf
    from mesh2step.export.step_exporter import export_step
    from mesh2step.export.step_audit import audit_delivery
    m=trimesh.creation.box(extents=[10.,20.,30.])
    v=np.array(m.vertices);f=np.array(m.faces);a,b,c=f[0];j=len(v)
    v=np.vstack([v,v[a]*.37+v[b]*.63]);f=np.vstack([f[1:],[[a,j,c],[j,b,c]]])
    mat=trimesh.transformations.rotation_matrix(.11,[1.,2.,3.])[:3,:3]
    shift=[150.39185158,.000103,28.1];v=v@mat.T+shift
    p=tmp_path/'source.stl';trimesh.Trimesh(vertices=v,faces=f,process=False).export(p)
    md=load_and_preprocess(p,PipelineConfig(input_unit='mm'))
    trsf=gp_Trsf();trsf.SetValues(*np.c_[mat,np.asarray(shift)].ravel())
    solid=BRepBuilderAPI_Transform(BRepPrimAPI_MakeBox(gp_Pnt(-5,-10,-15),10,20,30).Shape(),trsf,True).Shape()
    step=tmp_path/'native.step';export_step(solid,step)
    audit=audit_delivery(step,md,.05)
    assert audit['quality_grade']=='A'
    allowance=audit['deviation']['source_topology_conformance_allowance_mm']
    assert 1.e-5<allowance<=.00005
    # The same actual geometry without a documented binary encoding
    # precision proof must not be upgraded by weakening the QA check.
    md.preprocess_report['source_topology_conformance']['serialized_coordinate_ulp_mm']=0.0
    rejected=audit_delivery(step,md,.05)
    assert rejected['quality_grade']=='C'
    assert any('unbounded source topology conformance' in reason for reason in rejected['quality_reasons'])

def _foldback_closed_box(offset=1e-6):
    m=trimesh.creation.box(extents=[10.,10.,10.])
    v=np.array(m.vertices);f=np.array(m.faces);i,j=m.face_adjacency[np.argmax(m.face_adjacency_angles<1e-10)]
    common=set(map(int,f[i]))&set(map(int,f[j]))
    k=next(k for k in range(3) if int(f[i,k]) in common and int(f[i,(k+1)%3]) in common)
    a,b,c=map(int,f[i,[k,(k+1)%3,(k+2)%3]])
    d=next(int(x) for x in f[j] if x not in common)
    mid=(v[a]+v[b])*.5;delta=v[d]-mid;delta-=((delta@(v[b]-v[a]))/np.sum((v[b]-v[a])**2))*(v[b]-v[a])
    M=len(v);v=np.vstack([v,mid+offset*delta/np.linalg.norm(delta)])
    f=np.vstack([np.delete(f,i,axis=0),[[a,b,M],[b,c,M],[c,a,M]]])
    return v,f

def test_isolated_serialized_foldback_preserves_exact_boundary_and_vertex_set():
    from mesh2step.io.source_conformance import unfold_serialized_source_slivers
    v,f=_foldback_closed_box()
    before=trimesh.Trimesh(v,f,process=False)
    assert before.is_watertight and before.is_winding_consistent and before.volume>0
    result=unfold_serialized_source_slivers(v,f,serialized_coordinate_ulp_mm=1e-5,tolerance_mm=.05)
    assert result is not None
    g,proof=result;after=trimesh.Trimesh(v,g,process=False)
    assert after.is_watertight and after.is_winding_consistent and after.volume>0
    assert len(g)==len(f) and np.array_equal(np.unique(g),np.unique(f))
    assert np.isclose(before.volume,after.volume) and np.isclose(before.area,after.area)
    assert proof['bounded_geometry_change_mm']<=5.000001e-6
    assert proof['preserved_oriented_patch_boundaries'] and len(proof['patches'])==1

def test_foldback_does_not_repair_real_folds_or_unproven_serialization():
    from mesh2step.io.source_conformance import unfold_serialized_source_slivers
    v,f=_foldback_closed_box(.01)
    assert unfold_serialized_source_slivers(v,f,serialized_coordinate_ulp_mm=1e-5,tolerance_mm=.05) is None
    v,f=_foldback_closed_box()
    assert unfold_serialized_source_slivers(v,f,serialized_coordinate_ulp_mm=0,tolerance_mm=.05) is None
    assert unfold_serialized_source_slivers(v,f[:-1],serialized_coordinate_ulp_mm=1e-5,tolerance_mm=.05) is None
    v,f=_foldback_closed_box(-5e-6) # thin but correctly oriented triangle, not folded
    assert unfold_serialized_source_slivers(v,f,serialized_coordinate_ulp_mm=1e-5,tolerance_mm=.05) is None

def test_combined_serialized_foldback_bound_is_charged_to_final_step(tmp_path):
    from mesh2step.io.source_conformance import unfold_serialized_source_slivers
    from mesh2step.io.mesh_loader import _build_meshdata_from_vf_fast
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.gp import gp_Pnt
    from mesh2step.export.step_exporter import export_step
    from mesh2step.export.step_audit import audit_delivery
    v,f=_foldback_closed_box()
    # An unrelated original T-junction, with its own exact subdivision
    # proof on the same source, before the new foldback operation.
    sliver=f[-3];used=set(sliver)
    k=next(i for i,row in enumerate(f) if not (used&set(row)))
    a,b,c=map(int,f[k]);M=len(v);v=np.vstack([v,.5*(v[a]+v[b])]);f=np.vstack([np.delete(f,k,axis=0),[[a,M,c],[M,b,c]]])
    t,proof=conform_source_t_junctions(v,f,serialized_coordinate_ulp_mm=1e-5)
    g,flip=unfold_serialized_source_slivers(v,t,serialized_coordinate_ulp_mm=1e-5,tolerance_mm=.05)
    old=proof['bounded_geometry_change_mm'];proof['pre_foldback_bounded_geometry_change_mm']=old
    proof['serialized_foldback']=flip;proof['bounded_geometry_change_mm']=old+flip['bounded_geometry_change_mm']
    md=_build_meshdata_from_vf_fast(v,g,PipelineConfig(),weld=False)
    md.preprocess_report={'geometry_repair_applied':False,'source_topology_conformance':proof}
    step=tmp_path/'native.step';export_step(BRepPrimAPI_MakeBox(gp_Pnt(-5,-5,-5),10,10,10).Shape(),step)
    qa=audit_delivery(step,md,.05)
    assert qa['quality_grade']=='A'
    assert qa['deviation']['source_topology_conformance_allowance_mm']==proof['bounded_geometry_change_mm']
    proof['bounded_geometry_change_mm']=old # omit the new observed bound
    qa=audit_delivery(step,md,.05)
    assert qa['quality_grade']=='C'
    assert any('unbounded source foldback serialization proof' in r for r in qa['quality_reasons'])
