import numpy as np
import trimesh
from dataclasses import replace
from mesh2step.core.types import PipelineConfig,PrimitiveFit,PrimitiveType
from mesh2step.geometry.source_annuli import recover_fragmented_source_annuli
from mesh2step.geometry.revolution_profile import _region
from mesh2step.io.mesh_loader import load_and_preprocess


def test_complete_measured_blind_side_annulus_across_fragmented_planes(tmp_path):
    p=tmp_path/"polygonal_ring.stl"
    n=10;a=np.arange(n)*2*np.pi/n
    vertices=np.vstack([np.c_[2*np.cos(a),2*np.sin(a),np.full(n,5.)],
                        np.c_[2*np.cos(a),2*np.sin(a),np.full(n,-5.)],
                        [0,0,5.],[0,0,-6.]])
    faces=[]
    for i in range(n):
        j=(i+1)%n
        faces.extend([[2*n,i,j],[2*n+1,n+j,n+i],[i,n+i,n+j],[i,n+j,j]])
    mesh=trimesh.Trimesh(vertices=vertices,faces=faces,process=True)
    trimesh.repair.fix_normals(mesh);mesh.export(p)
    cfg=PipelineConfig(input_unit="mm")
    m=load_and_preprocess(p,cfg)
    z=m.face_normals[:,2]
    groups=[np.flatnonzero(z>.99),np.flatnonzero(z<-.1)]
    # Each planar chord remains a distinct original region.
    side=np.flatnonzero(abs(z)<.01)
    for k in np.unique(np.round(m.face_normals[side,:2],5),axis=0):
        groups.append(side[np.all(np.isclose(m.face_normals[side,:2],k,atol=1e-5),axis=1)])
    r=[];fits={}
    for i,g in enumerate(groups):
        rr=replace(_region(m,g),region_id=i)
        r.append(rr);fits[i]=PrimitiveFit(i,PrimitiveType.CONE if i==1 else PrimitiveType.PLANE,{},0.,0.,1.)
    out,f=recover_fragmented_source_annuli(m,r,fits,cfg)
    merged=[q for q in out if f[q.region_id].params.get("source_fragmented_annulus")]
    assert len(merged)==1
    assert np.array_equal(np.sort(merged[0].face_indices),np.sort(side))
    assert len(merged[0].boundary_loops)==2
    assert len(out)==3
    assert np.array_equal(np.sort(np.concatenate([q.face_indices for q in out])),np.arange(len(m.faces)))
    # Without both explicit terminal source regions there is no guessed ring.
    # Keep source partition by declaring the second end unsupported.
    f2=dict(fits);f2[1]=replace(f2[1],ptype=PrimitiveType.FREEFORM)
    out2,_=recover_fragmented_source_annuli(m,r,f2,cfg)
    assert len(out2)==len(r)
