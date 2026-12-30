"""Local source-chart fitting regressions; complete STEP audit is separate."""
import numpy as np
from mesh2step.reconstructors.source_ls_surface import fit_measured_heightfield
from mesh2step.reconstructors.source_ruled_profile import measured_ruled_strip_spec

def test_measured_heightfield_native_spline_matches_source():
    u,v=np.meshgrid(np.linspace(-2,2,45),np.linspace(-3,3,51),indexing='ij')
    source=np.c_[u.ravel(),v.ravel(),(.25*u*u+.10*v*v+.01*u*v).ravel()]
    i=(abs(source[:,0])==2)|(abs(source[:,1])==3)
    got=fit_measured_heightfield(source,source[i],.01)
    assert got is not None
    surf,err,n=got
    assert err<.005 and n<=12
    real=np.array([surf.Value(float(x),float(y)).Coord() for x,y in source[:100,:2]])
    assert np.max(np.linalg.norm(real-source[:100],axis=1))<.005

def test_measured_heightfield_refuses_multivalued_sheet():
    x,y=np.meshgrid(np.linspace(0,1,15),np.linspace(0,1,15))
    z=np.zeros_like(x)
    a=np.c_[x.ravel(),y.ravel(),z.ravel()]
    b=a.copy();b[:,2]=1.
    assert fit_measured_heightfield(np.vstack([a,b]),a[:4],.05,sizes=(8,12)) is None

def test_ruled_strip_preserves_varying_axial_trim():
    theta=np.linspace(0,.8,50);xy=np.c_[10*np.cos(theta),10*np.sin(theta)]
    bottom=np.c_[xy,theta];top=np.c_[xy,theta+3]
    verts=np.vstack([bottom,top]);n=len(bottom);faces=[]
    for i in range(n-1):faces.extend([(i,i+1,n+i),(i+1,n+i+1,n+i)])
    t=np.asarray(faces)
    spec=measured_ruled_strip_spec(verts,t,.05)
    assert spec is not None
    surf,loop,uv=spec
    recovered=np.array([surf.Value(float(x),float(y)).Coord() for x,y in uv])
    assert np.max(np.linalg.norm(recovered-verts[loop],axis=1))<.01
    # Unmatched source station is not a valid source-backed strip.
    bad=verts.copy();bad[n+5,0]+=.1
    assert measured_ruled_strip_spec(bad,t,.05) is None


def test_indexed_multiloop_plane_preserves_hole():
    from mesh2step.reconstructors.dense_source_body import _planar_source_spec
    from mesh2step.reconstructors.organic_surface import _try_share_source_chart_edges
    v=np.array([[0.,0.,0.],[4.,0.,0.],[4.,4.,0.],[0.,4.,0.],
                [1.,1.,0.],[3.,1.,0.],[3.,3.,0.],[1.,3.,0.]])
    t=np.array([[0,1,5],[0,5,4],[1,2,6],[1,6,5],
                [2,3,7],[2,7,6],[3,0,4],[3,4,7]])
    spec=_planar_source_spec(v,t,tolerance_mm=.05)
    assert spec is not None and len(spec[1])==2
    q=_try_share_source_chart_edges([spec],np.empty((0,3),int),v,.035)
    assert q is not None
    faces,qa=q
    assert len(faces)==1 and qa["num_edges"]==8 and qa["free_edges"]==8
    assert abs(qa["surface_area_mm2"]-12.)<1e-8


def test_dense_native_spline_uses_bounded_sequential_tessellation():
    from mesh2step.geometry.brep_sampling import _requires_sequential_tessellation,_extract_brep_triangulation
    from mesh2step.reconstructors.organic_surface import _try_share_source_chart_edges
    theta=np.linspace(0,2*np.pi,300,endpoint=False)
    uv=np.c_[np.cos(theta),np.sin(theta)]
    points=np.c_[uv,np.zeros(len(uv))]
    x,y=np.meshgrid(np.linspace(-1,1,10),np.linspace(-1,1,10))
    witness=np.c_[x.ravel(),y.ravel(),np.zeros(x.size)]
    surf=fit_measured_heightfield(witness,points,.01)[0]
    got=_try_share_source_chart_edges([(surf,np.arange(len(uv)),uv)],np.empty((0,3),int),points,.035)
    assert got is not None and got[1]["num_edges"]==300
    face=got[0][0]
    assert _requires_sequential_tessellation(face)
    verts,tris=_extract_brep_triangulation(face,linear_deflection=.01)
    assert len(verts)>0 and len(tris)>0


def test_dense_source_body_guard_refuses_nonclosed_volume():
    from types import SimpleNamespace
    from mesh2step.core.types import PipelineConfig
    from mesh2step.reconstructors.dense_source_body import build_dense_measured_source_body
    mesh=SimpleNamespace(faces=np.zeros((100000,3),int),is_watertight=False)
    assert build_dense_measured_source_body(mesh,PipelineConfig()) is None


def test_small_source_patch_can_use_continuous_native_surface_proof():
    """A supported small patch must carry a proof before replacing facets."""
    from mesh2step.reconstructors.organic_surface import _fit_source_heightfield_patch
    from mesh2step.export.step_audit import audit_shape
    n=9;u,v=np.meshgrid(np.linspace(-1,1,n),np.linspace(-1,1,n),indexing='ij')
    vertices=np.c_[u.ravel(),v.ravel(),(.15*u*u+.05*v*v+.02*u*v).ravel()]
    tris=[]
    for i in range(n-1):
        for j in range(n-1):
            a=i*n+j;b=a+n
            tris.extend([(a,b,b+1),(a,b+1,a+1)])
    proof=[]
    result=_fit_source_heightfield_patch(np.asarray(tris),vertices,.035,grid_n=40,
        with_source_trim=True,multi_trim=True,dense=True,proof_records=proof,force_measured_small=True)
    assert result is not None and result[1] is not None
    assert proof and proof[0]['source_triangles']==len(tris)
    assert proof[0]['continuous_height_bound_mm']<=.035
    assert audit_shape(result[0])['invalid_faces']==0


def test_symmetric_coarse_measured_strip_chooses_topological_translation():
    from mesh2step.reconstructors.organic_surface import _try_share_source_chart_edges
    from mesh2step.geometry.brep_sampling import sampled_patch_matches_source
    # Symmetric arc has numeric vertex pairs along X as well as Z.
    # Only the original triangle graph proves the extrusion direction.
    x=np.linspace(-7,7,12)
    y=15.-np.sqrt(15.**2-x*x)
    a=np.c_[x,y,np.zeros(len(x))]
    v=np.vstack([a,a+[0,0,26.]])
    n=len(a)
    t=np.asarray([(i,i+1,i+1+n) for i in range(n-1)]+
                 [(i,i+1+n,i+n) for i in range(n-1)],dtype=int)
    spec=measured_ruled_strip_spec(v,t,.035)
    assert spec is not None and spec[0].NbVPoles()==2
    q=_try_share_source_chart_edges([spec],np.empty((0,3),dtype=int),v,.035)
    assert q is not None and q[1]["brep_valid"] and len(q[0])==1
    assert sampled_patch_matches_source(q[0],v,t,.05,192)
