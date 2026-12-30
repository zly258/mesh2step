import numpy as np
import trimesh
from mesh2step.core.types import PipelineConfig
from mesh2step.io.mesh_loader import load_and_preprocess
from mesh2step.geometry.revolution_profile import _region
from mesh2step.reconstructors.radial_nurbs import build_source_radial_nurbs
from mesh2step.geometry.brep_sampling import sampled_patch_matches_source
from mesh2step.export.step_audit import audit_shape


def test_source_nurbs_band_keeps_measured_coarse_profile(tmp_path):
    # Full ruled polygon band, no cap. Circle would exceed .05 mm
    # sagitta; source-following C1/C2 NURBS is a separate fallback.
    n=28;theta=np.arange(n)*2*np.pi/n
    radial=12.+.04*np.sin(3*theta)
    ring=np.c_[radial*np.cos(theta),radial*np.sin(theta)]
    v=np.vstack([np.c_[ring,np.zeros(n)],np.c_[ring+.02,np.full(n,8.)]])
    f=[]
    for i in range(n):
        j=(i+1)%n;f.extend([(i,j,j+n),(i,j+n,i+n)])
    p=tmp_path/"band.stl";trimesh.Trimesh(vertices=v,faces=np.asarray(f),process=False).export(p)
    m=load_and_preprocess(p,PipelineConfig());r=_region(m,np.arange(len(m.faces)))
    result=build_source_radial_nurbs(m,r,PipelineConfig(),max_seconds=20)
    assert result is not None
    face,info=result
    a=audit_shape(face);assert a["brep_valid"] and a["surface_types"]=={"GeomAbs_BSplineSurface":1}
    assert info["source_triangle_coverage"]==len(m.faces)
    assert sampled_patch_matches_source([face],m.vertices,m.faces,.05,256)


def test_exact_surface_witness_rejects_only_measured_outside_tolerance():
    from OCP.gp import gp_Pnt
    from mesh2step.reconstructors.radial_nurbs import _radial_surface_source_witness_reject
    class FlatCandidate:
        def __init__(self,z):self.z=z
        def Value(self,u,v):return gp_Pnt(u,v,self.z)
    v=np.array([[0,0,0],[1,0,0],[1,1,0],[0,1,0]],float)
    t=np.array([[0,1,2],[0,2,3]],int)
    # Candidate evaluated points belong to the full native side domain.
    # The cheap test only rules out exact witnesses outside tolerance,
    # including a clearly wrong offset, not borderline usable geometry.
    assert _radial_surface_source_witness_reject(FlatCandidate(.051),v,t,64,8,.05)
    assert not _radial_surface_source_witness_reject(FlatCandidate(.049),v,t,64,8,.05)


def test_sparse_radial_band_does_not_create_pathological_control_grid():
    from mesh2step.reconstructors.radial_nurbs import _radial_candidate_grids
    grids=_radial_candidate_grids(32,False,False)
    assert grids[0]==(64,4,2)
    assert max(u*v for u,v,_ in grids)<=4096
    assert any(u>=384 and v<=8 for u,v,_ in grids)
    assert all(u*v<=16384 for u,v,_ in _radial_candidate_grids(2500,False,True))


def test_exact_translated_source_ring_alignment_rejects_guesses():
    from mesh2step.reconstructors.radial_nurbs import _translated_source_ring_alignment
    n=16;theta=np.arange(n)*2*np.pi/n
    a=np.c_[13*np.cos(theta),13*np.sin(theta),np.zeros(n)]
    shift=np.array([.2,-.1,26.])
    v=np.vstack([a,a+shift])
    f=[]
    for i in range(n):
        j=(i+1)%n;f.extend([(i,j,j+n),(i,j+n,i+n)])
    t=np.asarray(f,np.int64)
    loops=[np.arange(n),np.arange(n,2*n)[::-1]]
    result=_translated_source_ring_alignment(v,t,loops,.05)
    assert result is not None and np.allclose(result[2],shift)
    bad=v.copy();bad[n,0]+=.001
    assert _translated_source_ring_alignment(bad,t,loops,.05) is None
    assert _translated_source_ring_alignment(v,t[:-1],loops,.05) is None
