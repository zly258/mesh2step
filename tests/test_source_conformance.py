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
