"""Exact source-supported T-junction edge subdivision, not hole repair."""
from __future__ import annotations
import numpy as np


def conform_source_t_junctions(vertices, triangles, *, tolerance_mm=.05, max_boundary_edges=2048, serialized_coordinate_ulp_mm=0.0):
    """Subdivide a source triangle edge only along an observed opposite chain.

    No new positions, guessed surfaces or filled openings are introduced.
    All free edges must be matched in opposite winding, each exactly once.
    Geometry is unchanged up to a tightly bounded serialization roundoff
    tolerance. A real open boundary or ambiguous chain declines intact.
    """
    v=np.asarray(vertices,dtype=np.float64);f=np.asarray(triangles,dtype=np.int64)
    if (v.ndim!=2 or v.shape[1]!=3 or f.ndim!=2 or f.shape[1]!=3
            or not 4<=len(f)<=100000 or len(v)<4 or not np.isfinite(v).all()
            or np.min(f)<0 or np.max(f)>=len(v) or not np.isfinite(tolerance_mm)
            or tolerance_mm<=0):return None
    extent=float(np.linalg.norm(np.ptp(v,axis=0)))
    eps=min(1.e-5,tolerance_mm*.001,max(1.e-9,extent*1.e-7))
    # Binary STL stores IEEE-754 float32 coordinates. A collinear point
    # and the interpolation of its two endpoints each carry at most
    # half a quantization step per coordinate, even for a small part
    # far from the world origin. The caller supplies the measured file
    # ULP norm only when the encoding and mm scale are known. This is a
    # bounded serialization uncertainty, not a snapping/filling radius.
    if np.isfinite(serialized_coordinate_ulp_mm) and serialized_coordinate_ulp_mm>0:
        eps=max(eps,min(float(serialized_coordinate_ulp_mm),tolerance_mm*.001,5.e-5))
    raw=np.concatenate([f[:,[0,1]],f[:,[1,2]],f[:,[2,0]]])
    owners=np.tile(np.arange(len(f)),3)
    und=np.sort(raw,axis=1);order=np.lexsort((und[:,1],und[:,0]));sorted_edges=und[order]
    starts=np.r_[0,np.flatnonzero(np.any(sorted_edges[1:]!=sorted_edges[:-1],axis=1))+1,len(raw)]
    counts=np.diff(starts)
    if np.any(counts>2) or not np.any(counts==1):return None
    boundary=order[starts[:-1][counts==1]]
    if not 3<=len(boundary)<=max_boundary_edges:return None
    # Already connected on genuine shared edges. Do not join disconnected
    # STL objects merely because separate open shells happen to touch.
    pair=starts[:-1][counts==2]
    p0=order[pair];p1=order[pair+1]
    if np.any(np.all(raw[p0]==raw[p1],axis=1)):return None
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    graph=coo_matrix((np.ones(len(p0),np.uint8),(owners[p0],owners[p1])),shape=(len(f),len(f)))
    if connected_components(graph,directed=False,return_labels=False)!=1:return None
    b=raw[boundary];out={}
    for i,(a,z) in enumerate(b):out.setdefault(int(a),[]).append(i)
    lengths=np.linalg.norm(v[b[:,1]]-v[b[:,0]],axis=1)
    if np.any(lengths<=eps):return None
    used=set();split={};max_departure=0.;matched_chains=0
    for i in np.argsort(lengths)[::-1]:
        i=int(i)
        if i in used:continue
        a,z=map(int,b[i]);d=v[z]-v[a];ll=float(d@d);length=float(np.sqrt(ll))
        cur=z;last=1.;chain=[];nodes=[z];departures=[]
        # Walk backwards along exactly matching observed directed boundary
        # chain. The unique monotonically decreasing parameter path cannot
        # invent an edge or connect through a gap.
        for _ in range(len(b)):
            choices=[]
            for ei in out.get(cur,()):
                if ei==i or ei in used or ei in chain:continue
                nxt=int(b[ei,1]);q=v[nxt]-v[a];u=float(q@d/ll)
                err=float(np.linalg.norm(q-u*d))
                if err<=eps and -eps/length<=u<last-eps/length:
                    choices.append((ei,nxt,u,err))
            if len(choices)!=1:break
            ei,nxt,u,err=choices[0]
            chain.append(ei);nodes.append(nxt);departures.append(err);cur=nxt;last=u
            if cur==a:break
        if cur!=a or len(chain)<2:return None
        used.update([i,*chain]);matched_chains+=1
        max_departure=max(max_departure,max(departures))
        split.setdefault(int(owners[boundary[i]]),[]).append((a,z,list(reversed(nodes))))
    if len(used)!=len(boundary):return None
    result=[];added=0;max_area_delta=0.;max_face_departure=0.
    for fi,face in enumerate(f):
        original=tuple(map(int,face));pieces=[original]
        for a,z,nodes in split.get(fi,()):
            found=[(j,k) for j,r in enumerate(pieces) for k in range(3) if r[k]==a and r[(k+1)%3]==z]
            if len(found)!=1:return None
            j,k=found[0];r=pieces.pop(j);opposite=r[(k+2)%3]
            for u,w in zip(nodes,nodes[1:]):
                pieces.append((u,w,opposite))
        if len(pieces)>1:
            p=v[np.asarray(original)];normal=np.cross(p[1]-p[0],p[2]-p[0]);norm=float(np.linalg.norm(normal))
            if norm<=1e-12:return None
            sub=v[np.asarray(pieces)];nc=np.cross(sub[:,1]-sub[:,0],sub[:,2]-sub[:,0])
            if np.any(nc@normal<=0):return None
            delta=float(abs(np.linalg.norm(nc,axis=1).sum()-norm)*.5)
            max_area_delta=max(max_area_delta,delta)
            max_face_departure=max(max_face_departure,float(np.abs((sub-p[0])@(normal/norm)).max()))
            if max_face_departure>eps or delta>max(norm*.5*1e-5,eps*extent):return None
        result.extend(pieces);added+=len(pieces)-1
    if not added:return None
    r=np.asarray(result,dtype=np.int64)
    e=np.concatenate([r[:,[0,1]],r[:,[1,2]],r[:,[2,0]]]);ue=np.sort(e,axis=1);o=np.lexsort((ue[:,1],ue[:,0]));ue=ue[o]
    st=np.r_[0,np.flatnonzero(np.any(ue[1:]!=ue[:-1],axis=1))+1,len(e)]
    if not np.all(np.diff(st)==2) or np.any(np.all(e[o[st[:-1]]]==e[o[st[:-1]+1]],axis=1)):return None
    def measures(t):
        p=v[t]-v.mean(0);cross=np.cross(p[:,1]-p[:,0],p[:,2]-p[:,0])
        return float(np.linalg.norm(cross,axis=1).sum()*.5),float(np.einsum('ij,ij->i',p[:,0],cross).sum()/6.)
    a0,vol0=measures(f);a1,vol1=measures(r)
    if a0<=0 or abs(vol0)<1e-10 or vol0*vol1<=0 or abs(a1-a0)>a0*1e-7 or abs(vol1-vol0)>abs(vol0)*1e-7:return None
    return r,{"method":"source_opposite_collinear_boundary_chain_subdivision",
              "source_faces":len(f),"result_faces":len(r),"source_boundary_edges":len(boundary),
              "result_boundary_edges":0,"matched_boundary_chains":matched_chains,"added_subtriangles":added,
              "max_source_edge_departure_mm":max_departure,"max_source_face_departure_mm":max_face_departure,
              "bounded_geometry_change_mm":max(max_departure,max_face_departure),
              "chain_departure_limit_mm":eps,
              "serialized_coordinate_ulp_mm":float(serialized_coordinate_ulp_mm),
              "max_local_area_delta_mm2":max_area_delta,"area_relative_difference":abs(a1-a0)/a0,
              "signed_volume_relative_difference":abs(vol1-vol0)/abs(vol0),
              "new_vertices":0,"filled_holes":0,"source_winding_preserved":True}
