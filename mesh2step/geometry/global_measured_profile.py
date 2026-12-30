"""Bounded whole-source measured axial linear profile for fragmented dense parts."""
from __future__ import annotations
import numpy as np

def recover_global_measured_profile(mesh,regions,fits,cfg):
    from dataclasses import replace
    from .measured_meridian import measured_ring
    from .revolution_profile import _profile,_region,_connected,_constrained_fit,_compact_measured_rings
    from .fitting import fit_region_primitive
    from ..core.types import PrimitiveType
    if (cfg.safe_mode or not cfg.enable_compound_split or cfg.enable_denoising
            or not 10000 <= len(mesh.faces) <= min(150000, cfg.max_speculative_region_faces)
            or len(regions) < 120 or mesh.bbox_diag < 100):
        return regions, fits
    if (not getattr(mesh, "is_watertight", False)
            or getattr(mesh, "preprocess_report", {}).get("geometry_repair_applied")):
        return regions, fits
    tol=min(.0003,float(cfg.rms_threshold_mm)*.006)
    if tol<=0:return regions,fits
    rings=[]
    for r in regions:
        f=fits[r.region_id]
        if f.ptype!=PrimitiveType.PLANE or f.max_error>tol:continue
        for loop in r.boundary_loops:
            p=mesh.vertices[loop]
            if len(p)<100:continue
            _,_,vt=np.linalg.svd(p-p.mean(axis=0),full_matrices=False)
            ring=measured_ring(p,vt[-1],tol*.5)
            if ring is not None:rings.append(ring)
    if len(rings)<2:return regions,fits
    rings.sort(key=lambda q:-q[2])
    for origin,axis,_ in rings[:2]:
        if any(abs(a@axis)>1-1e-9
               and np.linalg.norm(np.cross(p-origin,axis))<=tol
               and abs((p-origin)@axis)>tol for p,a,_ in rings):
            break
    else:return regions,fits
    q,_=_profile(mesh.vertices,axis,origin)
    compact=_compact_measured_rings(q,tol*.5)
    if compact is None:return regions,fits
    uv,inv=compact
    if not 6<=len(uv)<=80:return regions,fits
    # Complete supported line hypotheses include planar disk caps with a
    # single observed peripheral ring; actual triangles must all lie on
    # the corresponding plane, and the constrained fit validates normals.
    i,j=np.triu_indices(len(uv),1);d=uv[j]-uv[i];l=np.linalg.norm(d,axis=1);keep=l>tol;d=d[keep];i=i[keep];l=l[keep]
    n=np.c_[-d[:,1],d[:,0]]/l[:,None];h=np.c_[n,np.einsum('ij,ij->i',n,uv[i])]
    h=np.vstack((h,np.c_[np.ones(len(uv)),np.zeros(len(uv)),uv[:,0]]))
    ids=inv[mesh.faces];areas=mesh.face_areas;seen=set();candidates=[]
    same_ring=np.all(ids==ids[:,0,None],axis=1)
    for line in h:
        support=np.abs(uv@line[:2]-line[2])<=tol
        plane=abs(line[1])<1e-5
        key=(plane,support.tobytes())
        if key in seen:continue
        seen.add(key);mask=support[ids].all(axis=1)
        if not plane:mask &= ~same_ring
        if mask.any():candidates.append((float(areas[mask].sum()),line,mask))
    remaining=np.ones(len(mesh.faces),bool);parts=[]
    for _,line,mask in sorted(candidates,key=lambda x:-x[0]):
        for ff in _connected(mask&remaining,mesh.face_adjacency):
            if len(ff)<3:continue
            fit=_constrained_fit(mesh,ff,axis,origin,"line",line,tol)
            if fit is None and abs(line[1])<1e-5:
                # A disk's triangulation may have all three vertices on
                # one peripheral ring; independently fit its actual plane.
                fit=fit_region_primitive(mesh,_region(mesh,ff),cfg)
                if fit.ptype!=PrimitiveType.PLANE:fit=None
            if fit is None or fit.max_error>tol:continue
            parts.append((_region(mesh,ff),fit));remaining[ff]=False
        if not remaining.any():break
    for ff in _connected(remaining,mesh.face_adjacency):
        r=_region(mesh,ff);f=fit_region_primitive(mesh,r,cfg)
        if f.ptype not in (PrimitiveType.PLANE,PrimitiveType.CYLINDER,PrimitiveType.CONE) or f.max_error>tol or f.params.get("normal_rms_deg",99)>5.5:return regions,fits
        parts.append((r,f))
    if not 3<=len(parts)<min(100,len(regions)//2):return regions,fits
    if not np.array_equal(np.sort(np.concatenate([r.face_indices for r,_ in parts])),np.arange(len(mesh.faces))):return regions,fits
    # Vertex support alone is insufficient: a triangle spanning distant
    # points of a circle may have a large interior chord displacement.
    # Verify every original triangle at its centroid and edge midpoints.
    for region, fit in parts:
        t=mesh.vertices[mesh.faces[region.face_indices]]
        points=np.concatenate((t.mean(axis=1),(t[:,0]+t[:,1])*.5,
                               (t[:,1]+t[:,2])*.5,(t[:,2]+t[:,0])*.5))
        p=fit.params
        if fit.ptype==PrimitiveType.PLANE:
            error=np.abs((points-p["origin"])@p["normal"])
        else:
            qr,_=_profile(points,p["axis"],p["origin"])
            if fit.ptype==PrimitiveType.CYLINDER:
                error=np.abs(qr[:,1]-p["radius"])
            elif fit.ptype==PrimitiveType.CONE:
                error=np.abs((qr[:,1]-p["ref_radius"]-qr[:,0]*np.tan(p["half_angle"]))*np.cos(p["half_angle"]))
            else:return regions,fits
        if not np.all(np.isfinite(error)) or float(error.max())>cfg.rms_threshold_mm:
            return regions,fits
    labels=np.full(len(mesh.faces),-1,dtype=np.int64);out=[];outfit={}
    for i,(r,f) in enumerate(parts):
        rr=replace(r,region_id=i,neighbor_ids=set());labels[rr.face_indices]=i;out.append(rr)
        outfit[i]=replace(f,region_id=i,params=dict(f.params,source_global_measured_profile=True))
    a=labels[mesh.face_adjacency];a=a[a[:,0]!=a[:,1]]
    for i,j in np.unique(np.sort(a,axis=1),axis=0):out[i].neighbor_ids.add(int(j));out[j].neighbor_ids.add(int(i))
    return out,outfit
