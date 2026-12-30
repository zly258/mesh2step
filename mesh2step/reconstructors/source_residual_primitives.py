"""Recover measurable analytic surfaces from previously unclassified source facets.

No new source topology is invented. Every accepted component uses original
edge adjacency, observed cylindrical angular stations, and continuous
source-chord verification before the existing shared-edge builder runs.
"""
from __future__ import annotations
import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components


def _groups(indices, edges, total):
    if not len(indices):
        return []
    inv=np.full(total,-1,np.int64);inv[indices]=np.arange(len(indices))
    pairs=inv[edges];pairs=pairs[(pairs>=0).all(1)]
    graph=coo_matrix((np.ones(len(pairs)),(pairs[:,0],pairs[:,1])),shape=(len(indices),len(indices)))
    n,labels=connected_components(graph,directed=False)
    return [indices[labels==i] for i in range(n)]


def recover_residual_primitives(mesh, residual, tol, debug=False):
    from .source_analytic_charts import _cylinder_partition, _plane_spec
    from ..geometry.fitting import _fit_cylinder
    residual=np.asarray(residual,np.int64)
    if len(residual)<6 or len(residual)>6500:
        return [],residual,[]
    n=len(mesh.faces);normals=np.asarray(mesh.face_normals);areas=np.asarray(mesh.face_areas)
    v=mesh.vertices;tri=mesh.faces;edges=np.asarray(mesh.face_adjacency)
    # Crosses of original adjacent, differently directed source facets
    # support an axis hypothesis. A flat or isolated plane cannot vote.
    active=np.zeros(n,bool);active[residual]=True
    ee=edges[active[edges].all(1)]
    normals1,normals2=normals[ee[:,0]],normals[ee[:,1]]
    cross=np.cross(normals1,normals2);length=np.linalg.norm(cross,axis=1)
    ndot=np.einsum('ij,ij->i',normals1,normals2)
    valid=(length>np.sin(np.deg2rad(1.5)))&(ndot>np.cos(np.deg2rad(24)))
    dirs=cross[valid]/length[valid,None]
    # Deterministic unoriented-axis clusters, supported by real neighbors.
    hypotheses=[]
    for axis in dirs:
        i=int(np.argmax(np.abs(axis)))
        axis=axis*np.sign(axis[i])
        for item in hypotheses:
            if abs(float(axis@item[0]))>.99985:
                item[1]+=1
                break
        else:
            hypotheses.append([axis,1])
    hypotheses.sort(key=lambda x:x[1],reverse=True)
    diag=float(np.linalg.norm(np.ptp(v,axis=0)));proposals=[];tested=0
    for axis,votes in hypotheses[:32]:
        if votes<2:continue
        allowed=residual[np.abs(normals[residual]@axis)<.025]
        # Keep smooth original connectivity only, never bridge gaps.
        smooth=ee[ndot>np.cos(np.deg2rad(24))]
        for ix in _groups(allowed,smooth,n):
            if len(ix)<6 or tested>=180:continue
            tested+=1
            ids=np.unique(tri[ix]);points=v[ids]
            nn=normals[ix]
            # Require multiple observed angular stations, not a single
            # pair of flat facets labelled as a cylinder.
            rep=[]
            for no in nn:
                if not any(float(no@r)>.99995 for r in rep):rep.append(no)
            if len(rep)<4:continue
            fit=_fit_cylinder(points,v[tri[ix]].mean(1),nn,areas[ix],diag)
            if fit is None or fit.max_error>tol*.25:continue
            pp=fit.params;ax=np.asarray(pp['axis'])
            if abs(float(ax@axis))<.998 or np.max(np.abs(nn@ax))>.035:continue
            rel=v[tri[ix]].mean(1)-pp['origin'];rad=rel-(rel@ax)[:,None]*ax
            radial_norm=np.linalg.norm(rad,axis=1)
            if np.min(radial_norm)<1e-9:continue
            dot=np.einsum('ij,ij->i',rad/radial_norm[:,None],nn)
            if not (np.min(dot)>.95 or np.max(dot)<-.95):continue
            # Local exact angular stations and global continuous chord
            # bound are both required. Coarse polygon stock is rejected.
            specs=_cylinder_partition(mesh,ix,pp,tol)
            if specs is None or len(specs)>=len(ix)*.5:continue
            proposals.append((float(areas[ix].sum()),ix,specs,{"kind":"cylinder","source_triangles":int(len(ix)),"source_area_mm2":float(areas[ix].sum()),"radius_mm":float(pp['radius']),"observed_normal_stations":len(rep),"max_vertex_residual_mm":float(fit.max_error)}))
    result=[];proof=[];claimed=np.zeros(n,bool)
    # Prefer a measured cylinder covering actual source area. Discard
    # overlap rather than refit a disconnected subset after greedy choice.
    for _,ix,specs,p in sorted(proposals,key=lambda x:-x[0]):
        if claimed[ix].any():continue
        claimed[ix]=True;result+=specs;proof.append(p)
    remaining=residual[~claimed[residual]]
    # Broad exact source planes can be only two triangles. Group actual
    # coplanar source faces across region boundaries, then distinguish
    # broad stock faces from narrow angular cylinder chord strips using
    # the neighboring observed flat stations. A polygonal ring has no
    # substantially broader planar station bracketed by smaller groups.
    planar_edges=edges[np.einsum('ij,ij->i',normals[edges[:,0]],normals[edges[:,1]])>1.-1e-8]
    all_groups=_groups(np.arange(n),planar_edges,n)
    owner=np.zeros(n,np.int64)
    group_area=np.zeros(len(all_groups))
    for j,g in enumerate(all_groups):
        owner[g]=j;group_area[j]=areas[g].sum()
    remaining_mask=np.zeros(n,bool);remaining_mask[remaining]=True
    for j,g in enumerate(all_groups):
        ix=g[remaining_mask[g]]
        if len(ix)<2:continue
        for ix in _groups(ix,planar_edges,n):
            if len(ix)<2:continue
            points=v[np.unique(tri[ix])]
            _,sv,_=np.linalg.svd(points-points.mean(0),full_matrices=False)
            if len(sv)<3 or sv[0]<1e-9 or sv[1]/sv[0]<.16:continue
            if sv[1]<tol*8 or sv[2]>min(1e-4,tol*.01)*np.sqrt(len(points)):continue
            # Evidence at the measured boundary: at least two separate
            # neighboring coplanar groups are much narrower/smaller.
            a,b=edges.T
            border=edges[(owner[a]==j)^(owner[b]==j)]
            neighbors=np.unique(np.where(owner[border[:,0]]==j,owner[border[:,1]],owner[border[:,0]]))
            small=[]
            for k in neighbors:
                dot=float(normals[g[0]]@normals[all_groups[k][0]])
                if np.cos(np.deg2rad(35))<dot<.99999 and group_area[k]<group_area[j]*.22:small.append(k)
            if len(small)<2:continue
            spec=_plane_spec(v,tri[ix],min(tol*.01,1e-4))
            if spec is None:continue
            claimed[ix]=True;result.append((ix,spec));proof.append({"kind":"plane","source_triangles":int(len(ix)),"source_area_mm2":float(areas[ix].sum()),"smaller_adjacent_planar_stations":len(small)})
    if debug:print('RECOVERED_RESIDUAL_PRIMITIVES',len(residual),int(claimed.sum()),len(result),len(proof),flush=True)
    return result,residual[~claimed[residual]],proof


def extend_source_charts(mesh,specs,residual,tol,debug=False):
    """Expand proven analytic charts only over real adjacent source facets.

    The original chart and new source triangles are reverified together.
    Greedy extension never replaces already covered source triangles.
    """
    from .source_analytic_charts import _cylinder_spec,_plane_spec
    from OCP.Geom import Geom_CylindricalSurface,Geom_Plane
    v=mesh.vertices;t=mesh.faces;n=len(t);normals=mesh.face_normals
    edges=np.asarray(mesh.face_adjacency);adj=[[] for _ in range(n)]
    for a,b in edges:
        adj[a].append(b);adj[b].append(a)
    left=np.zeros(n,bool);left[residual]=True
    out=[];proof=[]
    for ix,spec in specs:
        surface=spec[0]
        if not isinstance(surface,(Geom_CylindricalSurface,Geom_Plane)) or not len(ix):
            out.append((ix,spec));continue
        ids=set(map(int,ix));frontier=set(j for i in ids for j in adj[i] if left[j])
        # Restrict cylinder candidate vertices to independently measured
        # analytic support, and source orientation to a real radial normal.
        if isinstance(surface,Geom_CylindricalSurface):
            ax=np.asarray(surface.Axis().Direction().Coord());origin=np.asarray(surface.Location().Coord());radius=surface.Radius()
            f={'origin':origin,'axis':ax,'radius':radius}
            def eligible(i):
                rel=v[t[i]]-origin;rad=rel-(rel@ax)[:,None]*ax
                if np.max(np.abs(np.linalg.norm(rad,axis=1)-radius))>tol*.7:return False
                if abs(float(normals[i]@ax))>.25:return False
                c=rad.mean(0);cn=np.linalg.norm(c)
                return cn>1e-9 and abs(float(normals[i]@c/cn))>.8
            def build(indices):return _cylinder_spec(v,t[indices],f,tol)
            kind='cylinder_extension'
        else:
            normal=np.asarray(surface.Axis().Direction().Coord());origin=np.asarray(surface.Location().Coord())
            def eligible(i):
                return abs(float(normals[i]@normal))>.999999 and np.max(np.abs((v[t[i]]-origin)@normal))<min(tol*.01,1.e-4)
            def build(indices):return _plane_spec(v,t[indices],min(tol*.01,1.e-4))
            kind='plane_extension'
        added=set()
        for _ in range(8):
            candidates=sorted(i for i in frontier if left[i] and eligible(i))
            if not candidates:break
            # Reprove the whole chart with surviving boundary loops,
            # source orientation and continuous chord bounds.
            combined=np.array(sorted(ids|set(candidates)),np.int64)
            trial=build(combined)
            accepted=[]
            if trial is not None:
                accepted=candidates;spec=trial
            else:
                for i in candidates:
                    combined=np.array(sorted(ids|{i}),np.int64)
                    trial=build(combined)
                    if trial is not None:
                        accepted.append(i);ids.add(i);spec=trial
            if not accepted:break
            ids.update(accepted);added.update(accepted);left[accepted]=False
            frontier=set(j for i in ids for j in adj[i] if left[j])
        if added:
            proof.append({'kind':kind,'source_triangles':len(ids),'added_source_triangles':len(added)})
            out.append((np.asarray(sorted(ids),np.int64),spec))
        else:out.append((ix,spec))
    if debug:print('EXTENDED_MEASURED_ANALYTIC',len(proof),sum(p['added_source_triangles'] for p in proof),flush=True)
    return out,np.flatnonzero(left),proof


def extend_measured_heightfields(mesh,specs,residual,tol,measured,debug=False):
    """Reprove a measured heightfield after absorbing its adjacent source slivers.

    Each added triangle must share two source edges with the same
    previously proven chart and align with both observed adjacent normals.
    Only original connected triangles are accepted. Every modified chart
    goes through the entire continuous-height proof again.
    """
    from .organic_surface import _fit_source_heightfield_patch
    if not measured or not 0<len(residual)<=200:
        return specs,residual,{},[]
    n=len(mesh.faces);adj=[[] for _ in range(n)]
    for a,b in mesh.face_adjacency:
        adj[a].append(b);adj[b].append(a)
    left=set(map(int,residual));out=[];updates={};proofs=[];attempts=0
    for ix,spec in specs:
        old=measured.get(id(spec[0]))
        if old is None or len(ix)>500 or not left or attempts>=24:
            out.append((ix,spec));continue
        base=set(map(int,ix));frontier={j for i in base for j in adj[i] if j in left}
        add=[]
        for j in sorted(frontier):
            neighbors=[i for i in adj[j] if i in base]
            if len(neighbors)<2:continue
            if min(float(mesh.face_normals[i]@mesh.face_normals[j]) for i in neighbors)<.97:continue
            add.append(j)
        if not add:
            out.append((ix,spec));continue
        combined=np.asarray(sorted(base|set(add)),np.int64)
        if len(combined)>500 or len(add)>max(4,len(ix)//4):
            out.append((ix,spec));continue
        ns=mesh.face_normals[combined]
        # Prefer the measured mean direction, followed by a true world
        # coordinate frame with aligned source normals. No extrapolation
        # outside the explicitly revalidated source-domain trim.
        mean=(ns*mesh.face_areas[combined,None]).sum(0)
        axes=(None,-1,int(np.argmax(np.abs(mean))))
        accepted=None
        for axis in axes:
            attempts+=1
            pp=[]
            try:
                result=_fit_source_heightfield_patch(mesh.faces[combined],mesh.vertices,tol,
                       grid_n=40,with_source_trim=True,multi_trim=True,dense=True,
                       axis_index=axis,proof_records=pp,force_measured_small=True,require_continuous_proof=True)
            except Exception:
                result=None
            if result is not None and result[1] is not None and pp:
                accepted=(result[1],pp[0]);break
            if attempts>=24:break
        if accepted is None:
            out.append((ix,spec));continue
        new_spec,p=accepted;left.difference_update(add)
        updated=dict(old);updated.update(p)
        updated['source_triangles']=int(len(combined))
        updated['added_source_triangles']=len(add)
        updated['previous_source_triangles']=int(len(ix))
        updates[id(old)]=updated
        proofs.append({'kind':'measured_heightfield_extension','source_triangles':int(len(combined)),
                       'added_source_triangles':len(add),'continuous_height_bound_mm':p['continuous_height_bound_mm']})
        out.append((combined,new_spec))
    if debug:print('EXTENDED_MEASURED_HEIGHTFIELD',len(proofs),sum(p['added_source_triangles'] for p in proofs),flush=True)
    return out,np.asarray(sorted(left),np.int64),updates,proofs

def extend_measured_heightfield_groups(mesh,specs,residual,tol,measured,debug=False):
    """Try connected, tiny residual groups supported by adjacent measured charts.
    This is a bounded diagnostic; complete old+new provenance is re-proved.
    """
    from .organic_surface import _fit_source_heightfield_patch
    if not measured or not 0<len(residual)<=200:return specs,residual,{},[]
    n=len(mesh.faces);adj=[[] for _ in range(n)]
    for a,b in mesh.face_adjacency:adj[a].append(b);adj[b].append(a)
    left=set(map(int,residual));out=list(specs);proofs=[];updates={};attempts=0
    # Existing chart owners, never split or move their source triangles.
    owner=np.full(n,-1,np.int64)
    original_proof={i:measured.get(id(spec[0])) for i,(_,spec) in enumerate(out)}
    for i,(ix,_) in enumerate(out):owner[ix]=i
    pending=set(left);groups=[]
    while pending:
        j=min(pending);pending.remove(j);stack=[j];g=[j]
        while stack:
            k=stack.pop()
            for q in adj[k]:
                if q in pending:pending.remove(q);stack.append(q);g.append(q)
        groups.append(g)
    # Prefer physically coherent larger patches rather than arbitrary singleton.
    for g in sorted(groups,key=lambda g:-float(mesh.face_areas[g].sum())):
        if len(g)>12 or attempts>=36:continue
        gs=set(g);contacts={}
        for j in g:
            for k in adj[j]:
                oi=int(owner[k])
                if oi>=0:contacts.setdefault(oi,[]).append((j,k))
        for i,edges in sorted(contacts.items(),key=lambda a:-len(a[1])):
            ix,spec=out[i];old=measured.get(id(spec[0]))
            if old is None or len(ix)+len(g)>500 or len(g)>max(4,len(ix)//4):continue
            contact_dot=min(float(mesh.face_normals[j]@mesh.face_normals[k]) for j,k in edges)
            # Only an isolated residual triangle with nearly aligned
            # actual normals may use a single true source-edge contact.
            # Complete trimmed-domain continuous proof remains required.
            if len(edges)<2 and not (len(g)==1 and contact_dot>=.995):continue
            if contact_dot<.97:continue
            if np.min(mesh.face_normals[g]@mesh.face_normals[g].T)<.97:continue
            combined=np.asarray(sorted(set(map(int,ix))|gs),np.int64)
            ns=mesh.face_normals[combined];mean=(ns*mesh.face_areas[combined,None]).sum(0)
            accepted=None
            for axis in (None,-1,int(np.argmax(np.abs(mean)))):
                if attempts>=36:break
                attempts+=1;pp=[]
                try:
                    r=_fit_source_heightfield_patch(mesh.faces[combined],mesh.vertices,tol,
                        grid_n=40,with_source_trim=True,multi_trim=True,dense=True,
                        axis_index=axis,proof_records=pp,force_measured_small=True,require_continuous_proof=True)
                except Exception:r=None
                if r is not None and r[1] is not None and pp:
                    accepted=(r[1],pp[0]);break
            if accepted is None:continue
            new,p=accepted;updated=dict(old);updated.update(p)
            updated['source_triangles']=len(combined);updated['added_source_triangles']=len(g)
            updated['previous_source_triangles']=len(ix)
            updates[id(original_proof[i])]=updated;measured[id(new[0])]=updated
            out[i]=(combined,new);owner[g]=i;left.difference_update(g)
            proofs.append({'kind':'measured_heightfield_connected_group_extension','source_triangles':len(combined),
                'added_source_triangles':len(g),'continuous_height_bound_mm':p['continuous_height_bound_mm']})
            break
    if debug:print('CONNECTED_HEIGHT_GROUPS',len(proofs),sum(p['added_source_triangles'] for p in proofs),'attempts',attempts,flush=True)
    return out,np.asarray(sorted(left),np.int64),updates,proofs


def extend_terminal_source_charts(mesh,specs,residual,tol,measured,debug=False):
    """Recover only a few source remnants against real adjacent, proved charts.

    All old and new source triangles are preserved and jointly re-proved.
    Failure leaves the prior charts untouched. A thin singleton may only
    join an already measured chart with two real source-edge contacts.
    """
    from OCP.Geom import Geom_CylindricalSurface
    from .source_analytic_charts import _cylinder_spec
    from .organic_surface import _fit_source_heightfield_patch
    from ..geometry.fitting import _fit_cylinder
    if not 0<len(residual)<=12:
        return specs,residual,{},[],[]
    v=mesh.vertices;t=mesh.faces;n=len(t);normals=mesh.face_normals;areas=mesh.face_areas
    edges=np.asarray(mesh.face_adjacency);adj=[[] for _ in range(n)]
    for a,b in edges:
        adj[a].append(b);adj[b].append(a)
    left=set(map(int,residual));out=list(specs);owner=np.full(n,-1,np.int64)
    converted_cylinders=set()
    for i,(ix,_) in enumerate(out):owner[ix]=i
    updates={};new_height=[];proofs=[];attempts=0
    diag=float(np.linalg.norm(np.ptp(v,axis=0)))
    def height(combined):
        nonlocal attempts
        mean=(normals[combined]*areas[combined,None]).sum(0)
        for axis in (None,-1,int(np.argmax(np.abs(mean)))):
            if attempts>=24:break
            attempts+=1;pp=[]
            try:
                r=_fit_source_heightfield_patch(t[combined],v,tol,grid_n=40,
                    with_source_trim=True,multi_trim=True,dense=True,axis_index=axis,
                    proof_records=pp,force_measured_small=True,require_continuous_proof=True)
            except Exception:r=None
            if r is not None and r[1] is not None and pp:
                return r[1],pp[0]
        return None
    # Stage one: source neighbors genuinely continue an existing cylinder.
    for g in sorted(_groups(np.asarray(sorted(left),np.int64),edges,n),key=lambda g:-float(areas[g].sum())):
        if len(g)>2 or attempts>=24 or np.min(normals[g]@normals[g].T)<.97:continue
        contacts={}
        for j in g:
            for k in adj[j]:
                if owner[k]>=0:contacts.setdefault(int(owner[k]),[]).append((j,k))
        for i,ee in sorted(contacts.items(),key=lambda a:-len(a[1])):
            ix,spec=out[i];s=spec[0]
            if not isinstance(s,Geom_CylindricalSurface) or not 8<=len(ix)<=150:continue
            cd=min(float(normals[j]@normals[k]) for j,k in ee)
            if cd<(.995 if len(ee)==1 else .97):continue
            ax=np.asarray(s.Axis().Direction().Coord());origin=np.asarray(s.Location().Coord());radius=s.Radius()
            rel=v[t[g]].mean(1)-origin;rad=rel-(rel@ax)[:,None]*ax;nr=np.linalg.norm(rad,axis=1)
            if np.max(np.abs(normals[g]@ax))>.12 or np.min(nr)<1e-9:continue
            if np.min(np.abs(np.einsum('ij,ij->i',normals[g],rad/nr[:,None])))<.95:continue
            combined=np.asarray(sorted(set(map(int,ix))|set(map(int,g))),np.int64)
            points=v[np.unique(t[combined])];cent=v[t[combined]].mean(1)
            attempts+=1;trial=None
            try:
                fit=_fit_cylinder(points,cent,normals[combined],areas[combined],diag)
                if fit is not None:
                    f=fit.params;newax=np.asarray(f['axis']);neworigin=np.asarray(f['origin'])
                    mean=points.mean(0);p=origin+float((mean-origin)@ax)*ax
                    q=neworigin+float((mean-neworigin)@newax)*newax
                    if abs(float(ax@newax))>=.9998 and np.linalg.norm(p-q)<=tol*2 and abs(f['radius']-radius)<=tol*2:
                        trial=_cylinder_spec(v,t[combined],f,tol)
            except Exception:trial=None
            proof={'kind':'terminal_cylinder_refit','source_triangles':len(combined),
                   'added_source_triangles':len(g),'contact_normal_dot':cd}
            if trial is None:
                h=height(combined)
                if h is None:continue
                trial,p=h;new_height.append(p);measured[id(trial[0])]=p;converted_cylinders.add(i)
                proof.update(kind='terminal_cylinder_measured_heightfield',continuous_height_bound_mm=p['continuous_height_bound_mm'])
            out[i]=(combined,trial);owner[g]=i;left.difference_update(map(int,g));proofs.append(proof)
            break
    # Stage two: a genuinely very narrow triangle has numerically sensitive
    # normal direction. Require two actual same-owner shared source edges,
    # positive strong contact, and full continuous trimmed height proof.
    for j in sorted(left):
        if attempts>=24:break
        data=v[t[j]];longest=float(np.max(np.linalg.norm(np.roll(data,-1,axis=0)-data,axis=1)))
        altitude=float(2*areas[j]/max(longest,1e-30))
        sliver=0<altitude<=tol*.1
        if any(k in left for k in adj[j]):continue
        contacts={}
        for k in adj[j]:
            if owner[k]>=0:contacts.setdefault(int(owner[k]),[]).append(k)
        for i,ee in contacts.items():
            ix,spec=out[i];old=measured.get(id(spec[0]))
            if old is None or len(ee)<2 or len(ix)+1>500:continue
            cd=min(float(normals[j]@normals[k]) for k in ee)
            # A chart newly converted from a proven cylinder may
            # now take its remaining singleton from the same original
            # smooth strip, if both real shared edges support it.
            if not sliver and i not in converted_cylinders:continue
            if cd<(.85 if sliver else .995):continue
            combined=np.asarray(sorted(set(map(int,ix))|{j}),np.int64)
            h=height(combined)
            if h is None:continue
            trial,p=h;updated=dict(old);updated.update(p)
            updated['source_triangles']=len(combined)
            updated['added_source_triangles']=1
            updated['previous_source_triangles']=len(ix)
            updates[id(old)]=updated;measured[id(trial[0])]=updated
            out[i]=(combined,trial);owner[j]=i;left.remove(j)
            proofs.append({'kind':'terminal_measured_sliver' if sliver else 'terminal_measured_cylinder_continuation','source_triangles':len(combined),
              'added_source_triangles':1,'continuous_height_bound_mm':p['continuous_height_bound_mm'],
              'source_triangle_altitude_mm':altitude,'contact_normal_dot':cd,'source_shared_edges':len(ee)})
            break
    if debug:print('TERMINAL_SOURCE_CHARTS',len(proofs),sum(p['added_source_triangles'] for p in proofs),flush=True)
    return out,np.asarray(sorted(left),np.int64),updates,new_height,proofs


def recover_connected_residual_cylinders(mesh,residual,tol,debug=False):
    """Measured normal-plane and radial witnesses on isolated source groups.

    On a tiny connected strip, pairwise normal cross-product voting can
    be too sparse. A well-separated measured normal SVD plus an actual
    cylinder fit and complete continuous source-domain proof supply an
    independent, conservative alternative. Flat or nearly degenerate
    angular stations cannot establish a cylinder.
    """
    from .source_analytic_charts import _cylinder_partition
    from ..geometry.fitting import _fit_cylinder
    residual=np.asarray(residual,np.int64)
    if not 6<=len(residual)<=120:return [],residual,[]
    n=len(mesh.faces);v=mesh.vertices;t=mesh.faces;normals=mesh.face_normals;areas=mesh.face_areas
    diag=float(np.linalg.norm(np.ptp(v,axis=0)))
    out=[];left=[];proof=[]
    for ix in _groups(residual,np.asarray(mesh.face_adjacency),n):
        if not 6<=len(ix)<=48:
            left.extend(ix);continue
        nn=normals[ix];rep=[]
        for no in nn:
            if not any(float(no@r)>.99995 for r in rep):rep.append(no)
        if len(rep)<4:
            left.extend(ix);continue
        try:
            _,sv,vh=np.linalg.svd(nn,full_matrices=False)
            if sv[1]<.025*sv[0] or sv[2]>.25*sv[1]:
                left.extend(ix);continue
            fit=_fit_cylinder(v[np.unique(t[ix])],v[t[ix]].mean(1),nn,areas[ix],diag)
            if fit is None or fit.max_error>tol*.25:
                left.extend(ix);continue
            f=fit.params;ax=np.asarray(f['axis'])
            if abs(float(ax@vh[-1]))<.995 or np.max(np.abs(nn@ax))>.035:
                left.extend(ix);continue
            rel=v[t[ix]].mean(1)-f['origin'];rad=rel-(rel@ax)[:,None]*ax;rn=np.linalg.norm(rad,axis=1)
            if np.min(rn)<1.e-9:
                left.extend(ix);continue
            dot=np.einsum('ij,ij->i',rad/rn[:,None],nn)
            if not (np.min(dot)>.95 or np.max(dot)<-.95):
                left.extend(ix);continue
            specs=_cylinder_partition(mesh,ix,f,tol)
            if specs is None or len(specs)>=len(ix)*.5:
                left.extend(ix);continue
            out.extend(specs)
            proof.append({'kind':'normal_svd_connected_cylinder','source_triangles':len(ix),
                'source_area_mm2':float(areas[ix].sum()),'radius_mm':float(f['radius']),
                'observed_normal_stations':len(rep),'max_vertex_residual_mm':float(fit.max_error),
                'normal_svd_ratio':float(sv[2]/sv[1]),'axis_agreement':abs(float(ax@vh[-1]))})
        except Exception:
            left.extend(ix)
    if debug:print('RESIDUAL_SVD_CYLINDERS',len(residual),len(left),len(proof),flush=True)
    return out,np.asarray(sorted(left),np.int64),proof


def extend_heightfield_frontier(mesh,specs,residual,tol,measured,debug=False):
    """Try bounded physically connected frontier packets, not entire groups.

    A residual connected group may span several measured surfaces. Each
    packet consists solely of source facets directly sharing an edge
    with the same previously proven height chart, with strong normal
    agreement. Reprove the entire combined source chart and trim.
    """
    from .organic_surface import _fit_source_heightfield_patch
    if not 0<len(residual)<=120 or not measured:return specs,residual,{},[]
    n=len(mesh.faces);edges=np.asarray(mesh.face_adjacency);adj=[[] for _ in range(n)]
    for a,b in edges:adj[a].append(b);adj[b].append(a)
    normals=mesh.face_normals;areas=mesh.face_areas
    out=list(specs);left=set(map(int,residual));owner=np.full(n,-1,np.int64)
    original={i:measured.get(id(s[0])) for i,(_,s) in enumerate(out)}
    for i,(ix,s) in enumerate(out):owner[ix]=i
    updates={};proof=[];tested=set();attempts=0
    for _ in range(4):
        proposals=[]
        for i,(ix,s) in enumerate(out):
            if original[i] is None or len(ix)>500:continue
            contacts={}
            for k in ix:
                for j in adj[k]:
                    if j in left:contacts.setdefault(j,[]).append(float(normals[j]@normals[k]))
            eligible=[j for j,x in contacts.items() if min(x)>=(.97 if len(x)>=2 else .995)]
            if not eligible:continue
            for packet in _groups(np.asarray(sorted(eligible),np.int64),edges,n):
                if 1<=len(packet)<=8:
                    proposals.append((float(areas[packet].sum()),i,tuple(sorted(map(int,packet)))))
                if len(packet)>1:
                    proposals.extend((float(areas[j]),i,(int(j),)) for j in packet)
        changed=False
        for _,i,packet in sorted(proposals,key=lambda q:(-q[0],-len(q[2]),q[1],q[2])):
            if attempts>=48:break
            if any(j not in left for j in packet):continue
            ix,s=out[i]
            if len(ix)+len(packet)>500:continue
            key=(i,len(ix),packet)
            if key in tested:continue
            tested.add(key)
            # Revalidate the actual contact after earlier packet updates.
            cd=[float(normals[j]@normals[k]) for j in packet for k in adj[j] if owner[k]==i]
            if not cd or min(cd)<.97:continue
            combined=np.asarray(sorted(set(map(int,ix))|set(packet)),np.int64)
            ns=normals[combined];mean=(ns*areas[combined,None]).sum(0)
            for axis in (None,-1,int(np.argmax(np.abs(mean)))):
                if attempts>=48:break
                attempts+=1;pp=[]
                try:
                    r=_fit_source_heightfield_patch(mesh.faces[combined],mesh.vertices,tol,grid_n=40,
                       with_source_trim=True,multi_trim=True,dense=True,axis_index=axis,
                       proof_records=pp,force_measured_small=True,require_continuous_proof=True)
                except Exception:r=None
                if r is None or r[1] is None or not pp:continue
                p=pp[0];updated={**original[i],**p,'source_triangles':len(combined),
                    'added_source_triangles':len(combined)-len(specs[i][0]),
                    'previous_source_triangles':len(specs[i][0])}
                updates[id(original[i])]=updated
                out[i]=(combined,r[1]);owner[list(packet)]=i;left.difference_update(packet);changed=True
                proof.append({'kind':'measured_heightfield_frontier_packet','source_triangles':len(combined),
                    'added_source_triangles':len(packet),'continuous_height_bound_mm':p['continuous_height_bound_mm'],
                    'source_contact_edges':len(cd),'minimum_normal_dot':min(cd)})
                break
        if not changed or not left or attempts>=48:break
    if debug:print('RESIDUAL_HEIGHTFIELD_FRONTIER',len(residual),len(left),len(proof),attempts,flush=True)
    return out,np.asarray(sorted(left),np.int64),updates,proof


def extend_shared_owner_terminal_packets(mesh,specs,residual,tol,measured,debug=False):
    """A terminal trim may need two separate edge packets in one re-fit.

    Each source triangle must directly touch the same independently proved
    height chart. Try the complete packet jointly, including existing
    chart triangles. Never infer cross-gap triangles or discard facets.
    """
    from .organic_surface import _fit_source_heightfield_patch
    if not 2<=len(residual)<=12:return specs,residual,{},[]
    out=list(specs);left=set(map(int,residual));n=len(mesh.faces)
    owner=np.full(n,-1,np.int64);adj=[[] for _ in range(n)]
    for i,(ix,_) in enumerate(out):owner[ix]=i
    for a,b in mesh.face_adjacency:adj[a].append(b);adj[b].append(a)
    normals=mesh.face_normals;areas=mesh.face_areas
    proposals={}
    for j in left:
        for k in adj[j]:
            i=int(owner[k])
            if i>=0 and measured.get(id(out[i][1][0])) is not None:
                proposals.setdefault(i,{}).setdefault(j,[]).append(float(normals[j]@normals[k]))
    updates={};proofs=[];attempts=0
    for i,contacts in sorted(proposals.items(),key=lambda item:-sum(areas[j] for j in item[1])):
        packet=sorted(j for j,dots in contacts.items() if j in left and min(dots)>=.985)
        if not 2<=len(packet)<=8:continue
        ix,spec=out[i];old=measured.get(id(spec[0]))
        if len(ix)+len(packet)>500:continue
        combined=np.sort(np.r_[ix,packet]);ns=normals[combined];mean=(ns*areas[combined,None]).sum(0)
        for axis in (None,-1,int(np.argmax(np.abs(mean)))):
            if attempts>=24:break
            attempts+=1;pp=[]
            try:r=_fit_source_heightfield_patch(mesh.faces[combined],mesh.vertices,tol,grid_n=40,with_source_trim=True,multi_trim=True,dense=True,axis_index=axis,proof_records=pp,force_measured_small=True,require_continuous_proof=True)
            except Exception:r=None
            if r is None or r[1] is None or not pp:continue
            p=pp[0];updates[id(old)]={**old,**p,'source_triangles':len(combined),'added_source_triangles':len(packet),'previous_source_triangles':len(ix)}
            out[i]=(combined,r[1]);owner[packet]=i;left.difference_update(packet)
            proofs.append({'kind':'shared_owner_terminal_packet','source_triangles':len(combined),'added_source_triangles':len(packet),'continuous_height_bound_mm':p['continuous_height_bound_mm'],'minimum_normal_dot':min(min(contacts[j]) for j in packet)})
            break
    if debug:print('SHARED_OWNER_TERMINAL_PACKETS',len(residual),len(left),len(proofs),attempts,flush=True)
    return out,np.asarray(sorted(left),np.int64),updates,proofs


def extend_terminal_connected_packets(mesh,specs,residual,tol,measured,debug=False):
    """Reprove small remaining source-connected packets against measured charts.

    Each candidate packet must be edge-connected into the original chart.
    Permit at most two further source-adjacency layers with near-identical
    measured normals. A numerically thin source triangle may try an existing
    actual cylinder only; every vertex, UV triangle and continuous source
    chord still has to pass the cylinder's complete proof.
    """
    from OCP.Geom import Geom_CylindricalSurface
    from .organic_surface import _fit_source_heightfield_patch
    from .source_analytic_charts import _cylinder_spec
    from ..geometry.fitting import _fit_cylinder
    if not 0<len(residual)<=32:return specs,residual,{},[]
    v=mesh.vertices;t=mesh.faces;n=len(t);normals=mesh.face_normals;areas=mesh.face_areas
    out=list(specs);left=set(map(int,residual));owner=np.full(n,-1,np.int64);adj=[[] for _ in range(n)]
    for a,b in mesh.face_adjacency:adj[a].append(b);adj[b].append(a)
    for i,(ix,s) in enumerate(out):owner[ix]=i
    original={i:measured.get(id(s[0])) for i,(_,s) in enumerate(out)}
    longest=lambda j:float(np.max(np.linalg.norm(np.roll(v[t[j]],-1,axis=0)-v[t[j]],axis=1)))
    slivers={j for j in left if 0<2*areas[j]/max(longest(j),1e-30)<=tol*.1}
    diag=float(np.linalg.norm(np.ptp(v,axis=0)))
    updates={};proofs=[];tested=set();attempts=0
    for _ in range(3):
        proposals=[]
        for i,(ix,spec) in enumerate(out):
            is_cyl=isinstance(spec[0],Geom_CylindricalSurface)
            if not is_cyl and original[i] is None:continue
            if len(ix)>500 or (is_cyl and len(ix)<8):continue
            contact={}
            for k in ix:
                for j in adj[k]:
                    if j in left:contact.setdefault(j,[]).append(float(normals[j]@normals[k]))
            seed={j for j,dots in contact.items() if min(dots)>=.985 or (is_cyl and j in slivers and min(dots)>=.5)}
            if not seed:continue
            extended=set(seed)
            for _ in range(2):
                expanded={j for k in extended for j in adj[k] if j in left and float(normals[j]@normals[k])>=.997}
                extended|=expanded
            packets={tuple(sorted(map(int,seed))),tuple(sorted(map(int,extended)))};packets|={(j,) for j in seed}
            for packet in packets:
                if not 1<=len(packet)<=8 or len(ix)+len(packet)>500:continue
                if any(j in slivers and j not in seed for j in packet):continue
                # Prefer analytic continuation over heightfield when both
                # cover comparable area, but prioritize genuinely broad source.
                proposals.append((float(areas[list(packet)].sum()),is_cyl,i,packet))
        changed=False
        for _,cyl,i,packet in sorted(proposals,key=lambda q:(-q[0],-q[1],-len(q[3]),q[2],q[3])):
            if attempts>=64:break
            if not set(packet)<=left:continue
            ix,spec=out[i];key=(i,len(ix),packet)
            if key in tested:continue
            tested.add(key);combined=np.asarray(sorted(set(map(int,ix))|set(packet)),np.int64)
            # Only directly measured adjacency can attach a packet.
            connected=set(j for j in packet if any(owner[k]==i for k in adj[j]))
            for _ in range(2):connected|={j for k in connected for j in adj[k] if j in packet and normals[j]@normals[k]>=.997}
            if connected!=set(packet):continue
            new=None;pp=[]
            if cyl:
                attempts+=1;s=spec[0]
                origin=np.asarray(s.Location().Coord());axis=np.asarray(s.Axis().Direction().Coord());radius=float(s.Radius())
                p={"origin":origin,"axis":axis,"radius":radius}
                try:new=_cylinder_spec(v,t[combined],p,tol)
                except Exception:new=None
                method="original_measured_cylinder"
                if new is None:
                    pts=v[np.unique(t[combined])]
                    try:
                        fit=_fit_cylinder(pts,v[t[combined]].mean(1),normals[combined],areas[combined],diag)
                        if fit is not None and fit.max_error<=tol*.8:
                            f=fit.params;ax=np.asarray(f['axis']);org=np.asarray(f['origin'])
                            mean=pts.mean(0);oldp=origin+float((mean-origin)@axis)*axis;newp=org+float((mean-org)@ax)*ax
                            if abs(float(ax@axis))>=.9998 and np.linalg.norm(oldp-newp)<=tol*2 and abs(float(f['radius'])-radius)<=tol*2:
                                new=_cylinder_spec(v,t[combined],f,tol)
                                method="refit_measured_cylinder"
                    except Exception:new=None
                if new is not None:proof={"kind":method,"source_triangles":len(combined),"added_source_triangles":len(packet),"sliver_source_triangles":sum(j in slivers for j in packet)}
            else:
                ns=normals[combined];mean=(ns*areas[combined,None]).sum(0)
                for axis_index in (None,-1,int(np.argmax(np.abs(mean)))):
                    if attempts>=64:break
                    attempts+=1;pp=[]
                    try:r=_fit_source_heightfield_patch(t[combined],v,tol,grid_n=40,with_source_trim=True,multi_trim=True,dense=True,axis_index=axis_index,proof_records=pp,force_measured_small=True,require_continuous_proof=True)
                    except Exception:r=None
                    if r is not None and r[1] is not None and pp:
                        new=r[1];p=pp[0];updated={**original[i],**p,'source_triangles':len(combined),'added_source_triangles':len(combined)-len(specs[i][0]),'previous_source_triangles':len(specs[i][0])};updates[id(original[i])]=updated
                        proof={'kind':'measured_connected_terminal_heightfield','source_triangles':len(combined),'added_source_triangles':len(packet),'continuous_height_bound_mm':p['continuous_height_bound_mm']}
                        break
            if new is not None:
                out[i]=(combined,new);owner[list(packet)]=i;left.difference_update(packet)
                proofs.append(proof);changed=True
                if debug:print('TERMINAL_PACKET',i,packet,proof,flush=True)
        if not changed or not left or attempts>=64:break
    if debug:print('TERMINAL_CONNECTED_PACKETS',len(residual),len(left),len(proofs),attempts,flush=True)
    return out,np.asarray(sorted(left),np.int64),updates,proofs


def recover_dense_terminal_source_groups(mesh,specs,residual,tol,measured,debug=False):
    """Diagnostic: prove complete small source groups with actual neighboring charts.

    Thin source facets can have unstable measured normals, so an internally
    coherent tiny group may try alternative coordinate-aligned continuous
    height charts. No change to global geometry tolerance or source domain.
    """
    from OCP.Geom import Geom_CylindricalSurface
    from .organic_surface import _fit_source_heightfield_patch
    from .source_analytic_charts import _cylinder_spec
    from ..geometry.fitting import _fit_cylinder
    if not 0<len(residual)<=32:return specs,residual,{},[],[]
    v=mesh.vertices;t=mesh.faces;n=len(t);normals=mesh.face_normals;areas=mesh.face_areas
    out=list(specs);left=set(map(int,residual));owner=np.full(n,-1,np.int64);adj=[[] for _ in range(n)]
    edges=np.asarray(mesh.face_adjacency)
    for a,b in edges:adj[a].append(b);adj[b].append(a)
    for i,(ix,s) in enumerate(out):owner[ix]=i
    originals={i:measured.get(id(s[0])) for i,(_,s) in enumerate(out)}
    current=originals.copy();updates={};new_height={};proofs=[];attempts=0
    for g in sorted(_groups(np.asarray(sorted(left),np.int64),edges,n),key=lambda g:-float(areas[g].sum())):
        if not 1<=len(g)<=8:continue
        gset=set(map(int,g))
        internal=[float(normals[j]@normals[k]) for j in g for k in adj[j] if k in gset]
        if internal and min(internal)<.93:continue
        altitude=[2*areas[j]/max(float(np.max(np.linalg.norm(np.roll(v[t[j]],-1,axis=0)-v[t[j]],axis=1))),1e-30) for j in g]
        slivers=all(0<x<=tol*.1 for x in altitude)
        contacts={}
        for j in g:
            for k in adj[j]:
                if owner[k]>=0:contacts.setdefault(int(owner[k]),[]).append(float(normals[j]@normals[k]))
        proposals=[]
        for i,cd in contacts.items():
            ix,s=out[i];cyl=isinstance(s[0],Geom_CylindricalSurface)
            if current[i] is None and not cyl:continue
            if len(ix)+len(g)>500:continue
            if max(cd)<.97 or min(cd)<(.75 if slivers else .90):continue
            proposals.append((i,cyl,len(cd),min(cd),max(cd)))
        for i,cyl,_,minimum,maximum in sorted(proposals,key=lambda p:(-p[2],-p[4],-p[1],p[0])):
            ix,spec=out[i];combined=np.asarray(sorted(set(map(int,ix))|gset),np.int64)
            new=None;pp=[]
            if cyl:
                surf=spec[0];origin=np.asarray(surf.Location().Coord());ax=np.asarray(surf.Axis().Direction().Coord());radius=float(surf.Radius())
                try:new=_cylinder_spec(v,t[combined],{'origin':origin,'axis':ax,'radius':radius},tol)
                except Exception:pass
                if new is not None:kind='dense_terminal_original_cylinder'
            if new is None:
                mean=(normals[combined]*areas[combined,None]).sum(0)
                axes=list(dict.fromkeys([None,-1,int(np.argmax(np.abs(mean))),0,1,2]))
                for grid in (28,40):
                    for axis in axes:
                        if attempts>=96:break
                        attempts+=1;pp=[]
                        try:r=_fit_source_heightfield_patch(t[combined],v,tol,grid_n=grid,with_source_trim=True,multi_trim=True,dense=True,axis_index=axis,proof_records=pp,force_measured_small=True,require_continuous_proof=True)
                        except Exception:r=None
                        if r is not None and r[1] is not None and pp:
                            new=r[1];kind='dense_terminal_measured_heightfield';break
                    if new is not None or attempts>=96:break
            if new is None:continue
            proof={'kind':kind,'source_triangles':len(combined),'added_source_triangles':len(g),'minimum_normal_dot':minimum,'maximum_normal_dot':maximum,'sliver_group':slivers}
            if pp:
                p={**(current[i] or {}),**pp[0],'source_triangles':len(combined),'added_source_triangles':len(g),'previous_source_triangles':len(ix)}
                if originals[i] is None:new_height[i]=p
                else:updates[id(originals[i])]=p
                current[i]=p;proof['continuous_height_bound_mm']=pp[0]['continuous_height_bound_mm']
            out[i]=(combined,new);owner[g]=i;left.difference_update(gset);proofs.append(proof)
            if debug:print('DENSE_TERMINAL_GROUP',i,g.tolist(),proof,flush=True)
            break
    if debug:print('DENSE_TERMINAL_GROUPS',len(residual),len(left),len(proofs),attempts,flush=True)
    return out,np.asarray(sorted(left),np.int64),updates,list(new_height.values()),proofs
