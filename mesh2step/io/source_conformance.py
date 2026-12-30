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

def unfold_serialized_source_slivers(vertices,triangles,*,serialized_coordinate_ulp_mm,tolerance_mm):
    """Flip a source diagonal only across an isolated near-collinear foldback.

    The sliver's middle source vertex is within one measured binary STL
    coordinate ULP of its long edge. Replacing the two triangles with the
    other diagonal preserves their exact oriented boundary and all source
    vertices. Both triangulations have an exact common limit: the main
    triangle split at the orthogonal projection of the middle vertex onto
    the old diagonal. The old sliver lies between that diagonal and the
    new two-edge chain. Matching the same axial coordinate gives a distance
    bound equal to that middle-vertex offset in both directions.
    """
    v=np.asarray(vertices,float);f=np.asarray(triangles,np.int64)
    eps=min(float(serialized_coordinate_ulp_mm),float(tolerance_mm)*.0005,2.5e-5)
    if not np.isfinite(eps) or eps<=0 or len(f)<4 or len(f)>100000:return None
    p=v[f];cross=np.cross(p[:,1]-p[:,0],p[:,2]-p[:,0]);length=np.linalg.norm(cross,axis=1)
    if np.any(length<=0):return None
    normals=cross/length[:,None]
    lens=np.linalg.norm(p-np.roll(p,-1,axis=1),axis=2)
    major=np.argmax(lens,axis=1);longest=lens[np.arange(len(f)),major]
    height=length/longest
    suspects=np.flatnonzero((height<=eps)&(longest>=1000*eps))
    if not len(suspects) or len(suspects)>32:return None
    edges={}
    for i,t in enumerate(f):
        for a,b in zip(t,np.roll(t,-1)):
            k=tuple(sorted((int(a),int(b))))
            edges.setdefault(k,[]).append((i,int(a),int(b)))
    if any(len(x)!=2 or x[0][1:]==x[1][1:] for x in edges.values()):return None
    used=set();patches=[];out=f.copy()
    for i in suspects:
        j=major[i];A,B,M=map(int,f[i,[(j)%3,(j+1)%3,(j+2)%3]])
        ab=v[B]-v[A];u=float((v[M]-v[A])@ab/(ab@ab));h=float(np.linalg.norm(v[M]-(v[A]+u*ab)))
        if not .05<u<.95 or h>eps:continue
        ne=[]
        for a,b in ((A,B),(B,M),(M,A)):
            z=edges[tuple(sorted((a,b)))];ne.append(z[0][0] if z[1][0]==i else z[1][0])
        if len(set(ne))!=3 or any(x in used for x in [i,*ne]):continue
        if np.max(normals[ne]@normals[i])>-.95:continue
        K=ne[0];oth=[int(x) for x in f[K] if x not in (A,B)]
        if len(oth)!=1:continue
        D=oth[0]
        if M==D or tuple(sorted((M,D))) in edges:continue
        if np.min(normals[ne[1:]]@normals[K])<.95 or height[K]<100*eps:continue
        nt=np.asarray([[B,M,D],[M,A,D]],np.int64);q=v[nt];nc=np.cross(q[:,1]-q[:,0],q[:,2]-q[:,0]);nl=np.linalg.norm(nc,axis=1)
        if np.min(nl)<=0 or np.min(nc@normals[K]/nl)<.99:continue
        if abs(float(nl.sum()-length[i]-length[K]))*.5>eps*longest[i]*2:continue
        # Exact oriented external boundary, no new position, same face count.
        def boundary(tt):
            ll=[(int(a),int(b)) for row in tt for a,b in zip(row,np.roll(row,-1))]
            return sorted(x for x in ll if x[::-1] not in ll)
        if boundary(f[[i,K]])!=boundary(nt):continue
        out[i],out[K]=nt;used.update([i,*ne]);patches.append({'old_source_faces':[int(i),int(K)],'original_long_edge':[A,B],'middle_vertex':M,'diagonal_opposite_vertex':D,'projected_parameter':u,'max_bidirectional_bound_mm':h})
    if not patches:return None
    # All flipped patches are disjoint; maximum bound covers the union.
    ed=np.concatenate([out[:,[0,1]],out[:,[1,2]],out[:,[2,0]]]);ue=np.sort(ed,axis=1);o=np.lexsort((ue[:,1],ue[:,0]));ue=ue[o]
    st=np.r_[0,np.flatnonzero(np.any(ue[1:]!=ue[:-1],axis=1))+1,len(ed)]
    if not np.all(np.diff(st)==2) or np.any(np.all(ed[o[st[:-1]]]==ed[o[st[:-1]+1]],axis=1)):return None
    if not np.array_equal(np.unique(f),np.unique(out)):return None
    def metrics(t):
        p=v[t]-v.mean(0);nc=np.cross(p[:,1]-p[:,0],p[:,2]-p[:,0])
        return float(np.linalg.norm(nc,axis=1).sum()*.5),float(np.einsum('ij,ij->i',p[:,0],nc).sum()/6.)
    a0,w0=metrics(f);a1,w1=metrics(out)
    if a0<=0 or w0<=0 or w1<=0:return None
    da=abs(a1-a0)/a0;dw=abs(w1-w0)/w0
    if da>1e-7 or dw>1e-7:return None
    return out,{'area_relative_difference':da,'signed_volume_relative_difference':dw,'method':'isolated_serialized_foldback_diagonal_flip','patches':patches,'bounded_geometry_change_mm':max(x['max_bidirectional_bound_mm'] for x in patches),'max_patch_offset_mm':eps,'new_vertices':0,'removed_faces':0,'filled_holes':0,'preserved_oriented_patch_boundaries':True}
