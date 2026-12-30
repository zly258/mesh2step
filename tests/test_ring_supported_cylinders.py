"""Measured complete end rings split an ambiguous curved source region."""
import numpy as np
import trimesh
from mesh2step.core.types import MeshData,PipelineConfig,PrimitiveFit,PrimitiveType
from mesh2step.geometry.revolution_profile import _region
from mesh2step.geometry.region_refinement import _recover_ring_supported_cylinders

def _fixture():
    n,h=96,35
    vertices=[];faces=[];side_ids=[];caps=[]
    for center in (np.array([0.,0.,0.]),np.array([5.,0.,0.])):
        start=len(vertices);theta=np.arange(n)*2*np.pi/n
        for z in np.linspace(0.,4.,h+1):
            vertices.extend(center+np.c_[np.cos(theta),np.sin(theta),np.full(n,z)])
        for j in range(h):
            for i in range(n):
                a=start+j*n+i;b=start+j*n+(i+1)%n
                side_ids.extend((len(faces),len(faces)+1));faces.extend(((a,b,b+n),(a,b+n,a+n)))
        for j,norm in ((0,-1.),(h,1.)):
            c=len(vertices);vertices.append(center+np.array([0.,0.,j*4./h]))
            ids=[]
            for i in range(n):
                a=start+j*n+i;b=start+j*n+(i+1)%n
                ids.append(len(faces));faces.append((c,b,a) if norm<0 else (c,a,b))
            caps.append((np.array(ids),np.array(vertices[c]),np.array([0.,0.,norm])))
    t=trimesh.Trimesh(np.array(vertices),np.array(faces),process=False)
    m=MeshData(np.asarray(t.vertices),np.asarray(t.faces),np.asarray(t.face_normals),np.asarray(t.area_faces),np.asarray(t.triangles_center),
               np.asarray(t.face_adjacency),np.asarray(t.face_adjacency_angles),np.asarray(t.face_adjacency_edges),
               np.zeros(len(t.face_adjacency),bool),float(np.linalg.norm(t.extents)),True)
    mixed=_region(m,np.asarray(side_ids));mixed.region_id=0;mixed.neighbor_ids=set(range(1,5))
    regs=[mixed];fits={0:PrimitiveFit(0,PrimitiveType.CYLINDER,{},.1,.2,0.5)}
    for i,(ids,org,norm) in enumerate(caps,1):
        r=_region(m,ids);r.region_id=i;r.neighbor_ids={0};regs.append(r)
        fits[i]=PrimitiveFit(i,PrimitiveType.PLANE,dict(origin=org,normal=norm),0.,0.,1.)
    return m,regs,fits

def test_independent_end_rings_partition_mixed_cylinders():
    m,r,f=_fixture()
    out,fit=_recover_ring_supported_cylinders(m,r,f,PipelineConfig())
    curves=[(a,fit[a.region_id]) for a in out if fit[a.region_id].ptype==PrimitiveType.CYLINDER]
    assert len(curves)==2
    assert all(g.params.get("source_end_ring_supported") and abs(g.params["radius"]-1.)<1e-7
               and g.max_error<1e-7 and len(a.boundary_loops)==2 for a,g in curves)
    all_ids=np.sort(np.concatenate([a.face_indices for a in out]))
    assert np.array_equal(all_ids,np.arange(len(m.faces)))

def test_unexplained_source_face_aborts_partition():
    m,r,f=_fixture()
    v=int(m.faces[r[0].face_indices[len(r[0].face_indices)//4],0])
    m.vertices=m.vertices.copy();m.vertices[v,0]+=.02
    out,fit=_recover_ring_supported_cylinders(m,r,f,PipelineConfig())
    assert len(out)==len(r)
    assert not fit[0].params.get("source_end_ring_supported")

def test_precise_ring_fragments_absorb_only_source_certified_cylinder():
    from dataclasses import replace
    from mesh2step.geometry.region_refinement import _recover_precise_ring_cylinder_fragments
    mesh,regs,fits=_fixture()
    regs,fits=_recover_ring_supported_cylinders(mesh,regs,fits,PipelineConfig())
    cyl=next(r for r in regs if fits[r.region_id].ptype==PrimitiveType.CYLINDER)
    cap=next(r for r in regs if fits[r.region_id].ptype==PrimitiveType.PLANE and cyl.region_id in r.neighbor_ids)
    parts=[];new_fits={}
    # An adjacent pair of actual non-coplanar chord strips near one end.
    # Preserve exact vertices and normals; only corrupt region labels.
    split_cyl=np.sort(cyl.face_indices)[:4]
    split_cap=np.sort(cap.face_indices)[:3]
    for r in regs:
        f=fits[r.region_id]
        split=split_cyl if r.region_id==cyl.region_id else split_cap if r.region_id==cap.region_id else None
        ids=np.setdiff1d(r.face_indices,split) if split is not None else r.face_indices
        parts.append((_region(mesh,ids),f))
        if split is not None:
            parts.append((_region(mesh,split),PrimitiveFit(-1,PrimitiveType.PLANE,{},.001,.001,1.)))
    labels=np.full(len(mesh.faces),-1,dtype=int);out=[]
    for i,(r,f) in enumerate(parts):
        rr=replace(r,region_id=i,neighbor_ids=set())
        labels[rr.face_indices]=i;out.append(rr);new_fits[i]=replace(f,region_id=i)
    for a,b in labels[mesh.face_adjacency]:
        if a!=b:out[a].neighbor_ids.add(int(b));out[b].neighbor_ids.add(int(a))
    refined,rr=_recover_precise_ring_cylinder_fragments(mesh,out,new_fits,PipelineConfig())
    cyl_part=next(r for r in refined if np.all(np.isin(split_cyl,r.face_indices)))
    true_plane=next(r for r in refined if np.all(np.isin(split_cap,r.face_indices)))
    assert rr[cyl_part.region_id].ptype==PrimitiveType.CYLINDER
    assert rr[true_plane.region_id].ptype==PrimitiveType.PLANE
    assert np.array_equal(np.sort(np.concatenate([a.face_indices for a in refined])),np.arange(len(mesh.faces)))
