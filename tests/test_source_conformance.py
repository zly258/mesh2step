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
