"""Source-evidenced coaxial profile recovery for densely tessellated turned parts.

The axis must be supported by an independently fitted neighbouring analytic
region.  Projection into (axial position, radius) collapses thousands of
vertices on the same ring to a few profile samples.  Lines and circular arcs
are inferred from these observations, never from reference CAD or dimensions.
Every source triangle must belong to exactly one connected analytic patch.
"""
from __future__ import annotations

import numpy as np

from ..core.types import FaceRegion, PrimitiveFit, PrimitiveType
from .segmentation import extract_boundary_loops


def _profile(points, axis, origin):
    d = points - origin
    h = d @ axis
    radial = d - h[:, None] * axis
    return np.column_stack((h, np.linalg.norm(radial, axis=1))), radial


def _region(mesh, fids):
    fids = np.asarray(fids, dtype=np.int64)
    areas = mesh.face_areas[fids]
    n = (mesh.face_normals[fids] * areas[:, None]).sum(axis=0)
    n /= max(np.linalg.norm(n), 1e-12)
    return FaceRegion(-1, fids, float(areas.sum()), n, extract_boundary_loops(mesh, fids))


def _coaxial_boundary_axis(mesh,region,tol):
    from .measured_meridian import measured_ring
    if len(region.boundary_loops)!=2:return None
    rings=[]
    for loop in region.boundary_loops:
        points=mesh.vertices[loop]
        if len(points)<24:return None
        _,_,vt=np.linalg.svd(points-points.mean(axis=0),full_matrices=False)
        ring=measured_ring(points,vt[-1],tol)
        if ring is None:return None
        rings.append(ring)
    p,a,_=rings[0];o,b,_=rings[1]
    if abs(a@b)<1-1e-9 or np.linalg.norm(np.cross(o-p,a))>tol:return None
    return a,(p+o)*.5


def _axis_candidates(mesh, region, fits, cfg, min_samples=6):
    fids = region.face_indices
    ctr, normals, areas = mesh.face_centroids[fids], mesh.face_normals[fids], mesh.face_areas[fids]
    ranked = []
    source_vertices=mesh.vertices[np.unique(mesh.faces[fids])]
    tol=max(.0001,min(.0004,cfg.rms_threshold_mm*.004))
    quant=max(tol/40,1e-6)
    # Independently fitted precise axes, not a guessed global X/Y/Z axis.
    for f in fits.values():
        if f.region_id == region.region_id or f.ptype not in (PrimitiveType.CYLINDER, PrimitiveType.CONE, PrimitiveType.TORUS):
            continue
        if f.max_error > min(.003, cfg.rms_threshold_mm * .08):
            continue
        p = f.params
        axis = np.asarray(p["axis"], float).copy()
        axis /= max(np.linalg.norm(axis), 1e-12)
        origin = np.asarray(p.get("origin", p.get("center")), float).copy()
        # Align the local axial origin to the region centre for conditioning.
        origin += float(np.dot(ctr.mean(axis=0)-origin, axis))*axis
        _, radial = _profile(ctr, axis, origin)
        tangential = np.cross(axis, radial)
        tangential /= np.maximum(np.linalg.norm(tangential, axis=1)[:, None], 1e-12)
        err = np.abs(np.einsum("ij,ij->i", tangential, normals))
        support = float(areas[err < .05].sum()/max(region.area, 1e-12))
        if support < .96:
            continue
        # Near-identical axes can differ by a tiny tilt or offset:
        # tangential-normal support is almost unchanged, yet the wrong
        # axis turns a few hundred true profile rings into tens of
        # thousands of distinct samples. Do not let that candidate
        # erase the precise, measurable axis in deduplication.
        q,_=_profile(source_vertices,axis,origin)
        compact_count=len(np.unique(np.round(q/quant).astype(np.int64),axis=0))
        if not min_samples<=compact_count<=600:
            continue
        ranked.append((compact_count,support,f.max_error,axis,origin))
    boundary=_coaxial_boundary_axis(mesh,region,min(tol*.25,5e-5)) if len(fids)>=3000 else None
    if boundary is not None:
        a,origin=boundary
        q,_=_profile(source_vertices,a,origin)
        count=len(np.unique(np.round(q/quant).astype(np.int64),axis=0))
        if min_samples<=count<=600:
            _,radial=_profile(ctr,a,origin)
            tangential=np.cross(a,radial)
            tangential/=np.maximum(np.linalg.norm(tangential,axis=1)[:,None],1e-12)
            err=np.abs(np.einsum("ij,ij->i",tangential,normals))
            support=float(areas[err<.05].sum()/max(region.area,1e-12))
            if support>=.96:ranked.append((count,support,0.,a,origin))
    ranked.sort(key=lambda a: (a[0], a[2], -a[1]))
    distinct = []
    for _, _, _, a, o in ranked:
        if any(abs(np.dot(a, b)) > .99999 and np.linalg.norm(np.cross(o-p, b)) < .005 for b,p in distinct):
            continue
        distinct.append((a,o))
        if len(distinct) == 2:
            break
    return distinct


def _compact_measured_rings(q,tol):
    """Group repeated meridian samples without rounding-boundary splits."""
    q=np.asarray(q,float)
    def parts(values,ids):
        order=ids[np.argsort(values[ids],kind="stable")]
        return np.split(order,np.flatnonzero(np.diff(values[order])>tol)+1)
    ids=np.arange(len(q));labels=np.empty(len(q),np.int64);profile=[]
    for z in parts(q[:,0],ids):
        for r in parts(q[:,1],z):
            if len(profile)>=600 or len(r)<8:return None
            centre=q[r].mean(axis=0)
            if np.linalg.norm(q[r]-centre,axis=1).max()>tol:return None
            labels[r]=len(profile);profile.append(centre)
    if len(profile)<6:return None
    return np.asarray(profile),labels


def _hypotheses(uv, diag, tol):
    from scipy.spatial import cKDTree
    _, near = cKDTree(uv).query(uv, k=min(9, len(uv)))
    # Generate the identical ordered two-point lines and three-point
    # circles in NumPy batches, not thousands of tiny Python/LAPACK calls.
    diff=uv[near[:,1:]]-uv[:,None,:]
    lens=np.linalg.norm(diff,axis=2)
    safe=np.maximum(lens,1e-12)
    normal=np.stack((-diff[:,:,1],diff[:,:,0]),axis=2)/safe[:,:,None]
    flip=(normal[:,:,0]<0)|((np.abs(normal[:,:,0])<1e-10)&(normal[:,:,1]<0))
    normal=np.where(flip[:,:,None],-normal,normal)
    const=np.einsum("ijk,ik->ij",normal,uv)
    lines=np.concatenate([normal,const[:,:,None]],axis=2)[lens>=1e-4]
    j,k=np.triu_indices(diff.shape[1],k=1)
    a,b=diff[:,j,:],diff[:,k,:]
    det=a[:,:,0]*b[:,:,1]-a[:,:,1]*b[:,:,0]
    q1=np.sum(a*a,axis=2);q2=np.sum(b*b,axis=2)
    safe_det=np.where(np.abs(det)>=1e-8,2*det,1.)
    offset=np.stack(((q1*b[:,:,1]-q2*a[:,:,1])/safe_det,
                     (a[:,:,0]*q2-b[:,:,0]*q1)/safe_det),axis=2)
    centres=uv[:,None,:]+offset
    radius=np.linalg.norm(offset,axis=2)
    good=(np.abs(det)>=1e-8)&(radius>.005)&(radius<2*diag)&(centres[:,:,1]>=-tol)
    circles=np.concatenate([centres,radius[:,:,None]],axis=2)[good]
    def dedup(values, step):
        if not len(values):
            return np.empty((0,3))
        x = np.asarray(values)
        take = np.unique(np.round(x/step).astype(np.int64), axis=0, return_index=True)[1]
        return x[take]
    return dedup(lines, tol), dedup(circles, tol*2.5)


def _connected(mask, edges):
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    ids = np.flatnonzero(mask)
    if not len(ids):
        return []
    aa = edges[mask[edges[:,0]] & mask[edges[:,1]]]
    graph = coo_matrix((np.ones(len(aa)),(np.searchsorted(ids,aa[:,0]),np.searchsorted(ids,aa[:,1]))), shape=(len(ids),len(ids)))
    count, labels = connected_components(graph, directed=False)
    return [ids[labels==i] for i in range(count)]


def _shallow_arc_source_mask(profile_centroids, hypothesis, profile_span, tol):
    """Reject underdetermined shallow arcs that bow away from source chords.

    Vertices at only two distant axial rings also lie on many circles.
    An enormous-radius fitted ring torus can interpolate those vertices
    and still recess a real cylindrical wall between the rings. Test the
    barycentres of each source triangle in the radial/axial profile.
    This removes the angular STL chord sag from the radial coordinate
    while retaining its measured linear axial/radial interpolation.
    Only circles much larger than the measured patch are subject to the
    extra evidence test; ordinary well-sampled toroidal fillets retain
    the existing exact source-vertex and normal gates.
    """
    h=np.asarray(hypothesis,float)
    q=np.asarray(profile_centroids,float)
    if h[2]<=2.*max(float(profile_span),1e-6):
        return np.ones(len(q),dtype=bool)
    residual=np.abs(np.linalg.norm(q-h[:2],axis=1)-h[2])
    return residual<=max(1e-5,20.*float(tol))


def _constrained_fit(mesh, fids, axis, origin, kind, hypothesis, tol):
    """Refit measured profile points, lift the exact line/arc into 3D."""
    from scipy.optimize import least_squares
    vertex_ids=np.unique(mesh.faces[fids])
    points = mesh.vertices[vertex_ids]
    q,_ = _profile(points, axis, origin)
    cq,radial = _profile(mesh.face_centroids[fids],axis,origin)
    rd = radial/np.maximum(cq[:,1,None],1e-12)
    normals, areas = mesh.face_normals[fids], mesh.face_areas[fids]
    if kind == "line":
        centre = q.mean(axis=0)
        _,_,vt = np.linalg.svd(q-centre,full_matrices=False)
        n = vt[-1]; c = float(n@centre)
        if np.linalg.norm(np.ptp(q,axis=0)) <= 1e-4:
            return None
        # Sign only affects orientation; cone direction is chosen so radius increases.
        if abs(n[1]) <= 1e-5:
            height = c/n[0]
            ptype=PrimitiveType.PLANE
            params={"origin":origin+height*axis,"normal":axis.copy()}
            pred=np.broadcast_to(axis,normals.shape)
            residual=np.abs(q[:,0]-height)
        elif abs(n[0]) <= 1e-5:
            radius=float(q[:,1].mean())
            ptype=PrimitiveType.CYLINDER
            params={"origin":origin.copy(),"axis":axis.copy(),"radius":radius}
            pred=rd; residual=np.abs(q[:,1]-radius)
        else:
            slope=-float(n[0]/n[1]); sign=1.0 if slope>0 else -1.0
            h=float(q[:,0].min() if sign>0 else q[:,0].max())
            radius=float(c/n[1]+slope*h)
            if radius<0:
                return None
            alpha=float(np.arctan(abs(slope)))
            if not 1e-4<alpha<np.pi/2-1e-4:
                return None
            ptype=PrimitiveType.CONE
            params={"origin":origin+h*axis,"axis":sign*axis,"half_angle":alpha,"ref_radius":radius}
            pred=rd*np.cos(alpha)-sign*axis*np.sin(alpha)
            residual=np.abs((q[:,1]-radius-sign*(q[:,0]-h)*np.tan(alpha))*np.cos(alpha))
    else:
        opt=least_squares(lambda p:np.linalg.norm(q-p[:2],axis=1)-p[2], hypothesis,
                          max_nfev=25, ftol=1e-10, xtol=1e-10)
        h,major,minor=map(float,opt.x)
        if minor<=.005 or major<-tol or not np.isfinite(opt.x).all():
            return None
        profile_centroids=q[np.searchsorted(vertex_ids,mesh.faces[fids])].mean(axis=1)
        if not _shallow_arc_source_mask(profile_centroids,opt.x,
                np.linalg.norm(np.ptp(q,axis=0)),tol).all():
            return None
        if abs(major)<tol:
            ptype=PrimitiveType.SPHERE
            centre=origin+h*axis
            params={"center":centre,"radius":minor}
            pred=mesh.face_centroids[fids]-centre
            residual=np.abs(np.linalg.norm(q-[h,0],axis=1)-minor)
        else:
            # A partial spindle-torus sector can be a legitimate fillet.
            # The face builder must still prove trim never crosses its axis.
            if q[:,1].min()<=tol:
                return None
            ptype=PrimitiveType.TORUS
            params={"center":origin+h*axis,"axis":axis.copy(),"major_radius":major,"minor_radius":minor}
            pred=(cq[:,0]-h)[:,None]*axis+(cq[:,1]-major)[:,None]*rd
            residual=np.abs(np.linalg.norm(q-[h,major],axis=1)-minor)
    pred=pred/np.maximum(np.linalg.norm(pred,axis=1)[:,None],1e-12)
    dots=np.einsum("ij,ij->i",pred,normals)
    outward=float(np.dot(dots,areas))>=0
    nr=float(np.sqrt(np.average(np.rad2deg(np.arccos(np.clip(abs(dots),0,1)))**2,weights=areas)))
    if ptype==PrimitiveType.PLANE and not outward:
        params["normal"]=-params["normal"]
    params.update(outward=outward,normal_rms_deg=nr)
    if nr>5.5 or float(residual.max())>tol*2:
        return None
    return PrimitiveFit(-1,ptype,params,float(np.sqrt(np.mean(residual**2))),float(residual.max()),1.0)


def split_revolution_profile(mesh, region, fits, cfg):
    """Return exact connected partition and constrained fits, or decline.

    Bound the hypothesis bank by profile sample count and require a
    near-exact fit for *all* subregions, including residual triangles.
    This stronger source-evidence gate is deliberately separate from
    generic compound splitting, which must reject arbitrary over-splits.
    """
    from .fitting import fit_region_primitive
    fids=np.asarray(region.face_indices,dtype=np.int64)
    if not 300<=len(fids)<=max(50000,int(cfg.max_speculative_region_faces)):
        return None
    areas=mesh.face_areas[fids]
    vertex_ids=np.unique(mesh.faces[fids])
    compact=np.searchsorted(vertex_ids,mesh.faces[fids])
    lookup=np.full(len(mesh.faces),-1,dtype=np.int64)
    lookup[fids]=np.arange(len(fids))
    edges=lookup[mesh.face_adjacency]
    edges=edges[(edges>=0).all(axis=1)]
    if not len(edges):
        return None
    tol=max(.0001,min(.0004,cfg.rms_threshold_mm*.004))
    boundary=_coaxial_boundary_axis(mesh,region,min(tol*.25,5e-5)) if len(fids)>=10000 else None
    for axis,origin in _axis_candidates(mesh,region,fits,cfg):
        q,_=_profile(mesh.vertices[vertex_ids],axis,origin)
        quant=max(tol/40,1e-6)
        witnessed=(boundary is not None and abs(float(axis@boundary[0]))>1-1e-9
                   and np.linalg.norm(np.cross(origin-boundary[1],axis))<=tol*.25)
        grouped=_compact_measured_rings(q,max(tol*.10,2e-6)) if witnessed else None
        if grouped is None:
            uv,inv=np.unique(np.round(q/quant).astype(np.int64),axis=0,return_inverse=True)
            uv=uv*quant
        else:
            uv,inv=grouped
        if not 6<=len(uv)<=600:
            continue
        ids=inv[compact]
        profile_centroids=q[compact].mean(axis=1)
        profile_span=float(np.linalg.norm(np.ptp(q,axis=0)))
        # This is an upper bound on the area and count of fully supported
        # triangles. Reject insufficient hypotheses before allocating
        # any per-face candidate arrays, particularly on dense sweeps.
        vertex_weight=np.bincount(ids.ravel(),weights=np.repeat(areas/3,3),minlength=len(uv))
        vertex_count=np.bincount(ids.ravel(),minlength=len(uv))
        lines,circles=_hypotheses(uv,mesh.bbox_diag,tol)
        ctr,radial=_profile(mesh.face_centroids[fids],axis,origin)
        rn=radial/np.maximum(ctr[:,1,None],1e-12)
        fn=mesh.face_normals[fids]
        pn=np.column_stack((fn@axis,np.einsum("ij,ij->i",fn,rn)))
        pn/=np.maximum(np.linalg.norm(pn,axis=1)[:,None],1e-12)
        candidates=[]
        seen_support=set()
        for kind,models in (("line",lines),("circle",circles)):
            for h in models:
                if kind=="line":
                    dist=np.abs(uv@h[:2]-h[2])
                else:
                    dist=np.abs(np.linalg.norm(uv-h[:2],axis=1)-h[2])
                support=dist<tol
                min_area=max(.003,region.area*.00005)
                if (np.count_nonzero(support)<(2 if kind=="line" else 4)
                    or vertex_weight[support].sum()<min_area
                    or vertex_count[support].sum()<18):
                    continue
                # Restrict exact source-normal evaluation to triangles whose
                # all three measured profile vertices already meet the fit.
                if grouped is not None:
                    key=(kind,support.tobytes())
                    if key in seen_support:continue
                pos=np.flatnonzero(support[ids].all(axis=1))
                if len(pos)<6:continue
                if kind=="line":
                    good=abs(pn[pos]@h[:2])>.992
                else:
                    v=ctr[pos]-h[:2]
                    nd=v/np.maximum(np.linalg.norm(v,axis=1)[:,None],1e-12)
                    good=abs(np.einsum("ij,ij->i",pn[pos],nd))>.992
                    good &= _shallow_arc_source_mask(profile_centroids[pos],h,profile_span,tol)
                if grouped is not None:
                    # Dense measured ring geometry is more reliable than
                    # individual normals of very skinny fan triangles.
                    # Use complete source-vertex assignment, not a subset
                    # with selected triangles missing. The constrained fit
                    # checks weighted normals and the actual native patch
                    # and final STEP undergo independent source QA.
                    good=np.ones(len(pos),dtype=bool)
                    if kind=="circle":
                        good &= _shallow_arc_source_mask(profile_centroids[pos],h,profile_span,tol)
                mask=np.zeros(len(fids),dtype=bool)
                mask[pos[good]]=True
                weight=float(areas[mask].sum())
                if weight>=max(.003,region.area*.00005) and np.count_nonzero(mask)>=6:
                    candidates.append((weight,kind,h,mask))
                    if grouped is not None:seen_support.add(key)
        remaining=np.ones(len(fids),dtype=bool)
        result=[]; profile_area=0.
        for _,kind,h,mask in sorted(candidates,key=lambda x:-x[0]):
            support=mask&remaining
            if float(areas[support].sum())<.003:
                continue
            for ff in _connected(support,edges):
                if len(ff)<6 or float(areas[ff].sum())<.003:
                    continue
                fit=_constrained_fit(mesh,fids[ff],axis,origin,kind,h,tol)
                if fit is None:
                    continue
                remaining[ff]=False
                r=_region(mesh,fids[ff]);result.append((r,fit));profile_area+=r.area
            if len(result)>24:
                break
        # A long analytic cylinder can carry most of the surface area while
        # a dense adjacent fillet carries nearly all triangles. Permit a
        # single strong partial hypothesis only if every remaining connected
        # region independently passes the same strict source fit below.
        def complete_partition(parts, remainder):
            parts=list(parts)
            for ff in _connected(remainder,edges):
                r=_region(mesh,fids[ff]); fit=fit_region_primitive(mesh,r,cfg)
                if (fit.ptype==PrimitiveType.FREEFORM or fit.max_error>tol*2
                        or fit.params.get("normal_rms_deg",99)>5.5):
                    return None
                parts.append((r,fit))
            if not 2<=len(parts)<=24 or not any(f.ptype in (PrimitiveType.CONE,PrimitiveType.TORUS) for _,f in parts):
                return None
            source=np.concatenate([r.face_indices for r,_ in parts])
            rms=np.sqrt(sum(r.area*f.rms_error**2 for r,f in parts)/region.area)
            if np.array_equal(np.sort(source),np.sort(fids)) and rms<tol and rms<fits[region.region_id].rms_error*.1:
                return parts
            return None

        if result and len(result)<=24 and profile_area>=(.02 if grouped is not None else .20)*region.area:
            finished=complete_partition(result,remaining)
            if finished is not None:
                return finished
        # A dominant fitted primitive plus one independently recoverable
        # adjacent primitive is preferred to fragmenting the remaining
        # source with locally accidental circles. Only try the strongest
        # evidence, and keep the exact full partition gate.
        if len(fids)>=3000:
            for weight,kind,h,mask in sorted(candidates,key=lambda x:-x[0])[:8]:
                if weight<.20*region.area:break
                parts=[];rest=np.ones(len(fids),dtype=bool)
                for ff in _connected(mask,edges):
                    if len(ff)<6 or float(areas[ff].sum())<.003:continue
                    fit=_constrained_fit(mesh,fids[ff],axis,origin,kind,h,tol)
                    if fit is None:continue
                    parts.append((_region(mesh,fids[ff]),fit))
                    rest[ff]=False
                if parts:
                    finished=complete_partition(parts,rest)
                    if finished is not None:
                        return finished
    return None


def split_exact_linear_profile(mesh,region,fits,cfg):
    """Recover exact coaxial cylindrical/conical parts from a partial trim.

    This narrow route permits irregularly sampled (not full-ring) profiles,
    using an independently fitted source axis and exact vertex support.
    No circular arc is inferred. Each connected part must pass exact
    constrained fit, observed normals and complete triangle assignment.
    """
    fids=np.asarray(region.face_indices,dtype=np.int64)
    if cfg.safe_mode or cfg.enable_denoising or not 80<=len(fids)<=3000:return None
    original=fits[region.region_id]
    if (original.max_error<=cfg.rms_threshold_mm and original.ptype not in
            (PrimitiveType.SPHERE,PrimitiveType.TORUS)):return None
    tol=max(.0001,min(.0004,cfg.rms_threshold_mm*.004))
    vi=np.unique(mesh.faces[fids]);vertices=mesh.vertices[vi];compact=np.searchsorted(vi,mesh.faces[fids])
    lookup=np.full(len(mesh.faces),-1,dtype=np.int64);lookup[fids]=np.arange(len(fids))
    edges=lookup[mesh.face_adjacency];edges=edges[(edges>=0).all(axis=1)]
    if not len(edges):return None
    areas=mesh.face_areas[fids]
    for axis,origin in _axis_candidates(mesh,region,fits,cfg,min_samples=3):
        q,_=_profile(vertices,axis,origin)
        quant=max(tol/40,1e-6)
        uv,inv=np.unique(np.round(q/quant).astype(np.int64),axis=0,return_inverse=True);uv=uv*quant
        if not 3<=len(uv)<=300:continue
        ids=inv[compact]
        lines,_=_hypotheses(uv,mesh.bbox_diag,tol)
        candidates=[];seen=set()
        for h in lines:
            support=np.abs(uv@h[:2]-h[2])<tol
            if np.count_nonzero(support)<2:continue
            key=support.tobytes()
            if key in seen:continue
            seen.add(key)
            mask=support[ids].all(axis=1)
            if mask.sum()<12 or areas[mask].sum()<.003:continue
            candidates.append((float(areas[mask].sum()),h,mask))
        rem=np.ones(len(fids),bool);parts=[]
        for _,h,mask in sorted(candidates,key=lambda c:-c[0]):
            for ff in _connected(mask&rem,edges):
                if len(ff)<6:continue
                fit=_constrained_fit(mesh,fids[ff],axis,origin,"line",h,tol)
                if fit is None or fit.ptype not in (PrimitiveType.CYLINDER,PrimitiveType.CONE) or fit.max_error>tol:continue
                # Independently test actual triangle interiors against
                # the fitted analytic line, not only measured vertices.
                p=fit.params;tri=mesh.vertices[mesh.faces[fids[ff]]]
                samples=np.vstack((tri.mean(1),.5*(tri[:,0]+tri[:,1]),.5*(tri[:,1]+tri[:,2]),.5*(tri[:,2]+tri[:,0])))
                uv2,_=_profile(samples,p["axis"],p["origin"])
                if fit.ptype==PrimitiveType.CYLINDER:
                    errors=np.abs(uv2[:,1]-p["radius"])
                else:
                    alpha=p["half_angle"];errors=np.abs((uv2[:,1]-p["ref_radius"]-uv2[:,0]*np.tan(alpha))*np.cos(alpha))
                if np.max(errors)>2*cfg.rms_threshold_mm or np.percentile(errors,95)>cfg.rms_threshold_mm:continue
                parts.append((_region(mesh,fids[ff]),fit));rem[ff]=False
            if not rem.any():break
            if len(parts)>12:break
        if not rem.any() and 2<=len(parts)<=12 and any(f.ptype==PrimitiveType.CONE for _,f in parts):
            if not np.array_equal(np.sort(np.concatenate([r.face_indices for r,_ in parts])),np.sort(fids)):continue
            if original.ptype in (PrimitiveType.SPHERE,PrimitiveType.TORUS) and original.max_error<=cfg.rms_threshold_mm:
                # Three measured rings can also interpolate a spurious
                # curved surface. Prefer the two actual linear segments
                # only when source interiors support them substantially
                # better, not merely because their vertices coincide.
                old_sq=new_sq=weight=0.
                for patch,fit in parts:
                    tri=mesh.vertices[mesh.faces[patch.face_indices]]
                    pts=np.vstack((tri.mean(1),.5*(tri[:,0]+tri[:,1]),.5*(tri[:,1]+tri[:,2]),.5*(tri[:,2]+tri[:,0])))
                    pp=original.params
                    if original.ptype==PrimitiveType.SPHERE:
                        old=np.abs(np.linalg.norm(pts-pp['center'],axis=1)-pp['radius'])
                    else:
                        qo,_=_profile(pts,pp['axis'],pp['center'])
                        old=np.abs(np.linalg.norm(qo-[0.,pp['major_radius']],axis=1)-pp['minor_radius'])
                    pp=fit.params;qnew,_=_profile(pts,pp['axis'],pp['origin'])
                    if fit.ptype==PrimitiveType.CYLINDER:new=np.abs(qnew[:,1]-pp['radius'])
                    else:
                        aa=pp['half_angle'];new=np.abs((qnew[:,1]-pp['ref_radius']-qnew[:,0]*np.tan(aa))*np.cos(aa))
                    w=np.tile(mesh.face_areas[patch.face_indices],4)
                    old_sq+=float(np.dot(w,old**2));new_sq+=float(np.dot(w,new**2));weight+=float(w.sum())
                if weight<=0 or new_sq>.80*old_sq:continue
            return parts
    return None
