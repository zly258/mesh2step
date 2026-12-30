"""Exact cylindrical patches supported by independently measured rim planes.

Rounded polygonal ends can be incorrectly clustered as one approximate sphere.
For each straight rim edge use its independently fitted adjacent plane to
locate viable tangent cylinders. All original vertices, triangle interior
witnesses, connectivity and source normals must support the partition.
"""
from __future__ import annotations

import numpy as np


def recover_polygon_tangent_regions(mesh, regions, fits, cfg):
    from dataclasses import replace
    from .revolution_profile import _region,_connected
    from .fitting import fit_region_primitive
    from ..core.types import PrimitiveFit,PrimitiveType
    if (not cfg.enable_compound_split or cfg.safe_mode or cfg.enable_denoising
            or getattr(mesh,"preprocess_report",{}).get("geometry_repair_applied")):
        return regions,fits
    tol=min(1e-4,cfg.rms_threshold_mm*.004)
    if tol<=0:return regions,fits
    rm={r.region_id:r for r in regions}
    replacements={}
    for r in regions:
        initial=fits[r.region_id]
        if (initial.ptype not in (PrimitiveType.SPHERE,PrimitiveType.FREEFORM,PrimitiveType.TORUS)
                or initial.max_error<=cfg.rms_threshold_mm or not 100<=len(r.face_indices)<=5000
                or len(r.boundary_loops)!=1 or not 3<=len(r.boundary_loops[0])<=12):
            continue
        loop=np.asarray(r.boundary_loops[0],dtype=int)
        rim=mesh.vertices[loop]
        centre=rim.mean(axis=0);_,_,vt=np.linalg.svd(rim-centre,full_matrices=False)
        plane=vt[-1]
        if np.max(np.abs((rim-centre)@plane))>tol:continue
        ids=r.face_indices;tri=mesh.vertices[mesh.faces[ids]]
        points=mesh.vertices[np.unique(mesh.faces[ids])]
        centers=mesh.face_centroids[ids];normals=mesh.face_normals[ids];areas=mesh.face_areas[ids]
        witnesses=np.stack((centers,(tri[:,0]+tri[:,1])*.5,(tri[:,1]+tri[:,2])*.5,(tri[:,2]+tri[:,0])*.5),axis=1)
        index=np.full(len(mesh.faces),-1,dtype=int);index[ids]=np.arange(len(ids))
        edges=index[mesh.face_adjacency];edges=edges[(edges>=0).all(axis=1)]
        choices=[]
        for u,v in zip(rim,np.roll(rim,-1,axis=0)):
            axis=v-u;length=float(np.linalg.norm(axis))
            if length<tol*10:break
            axis/=length
            support=[]
            for j in sorted(r.neighbor_ids):
                f=fits[j]
                if f.ptype!=PrimitiveType.PLANE or f.max_error>tol:continue
                # Require an actual shared rim edge, not a nearby guessed plane.
                source=mesh.faces[rm[j].face_indices]
                nv=mesh.vertices[np.unique(source)]
                if min(np.linalg.norm(nv-u,axis=1))>tol or min(np.linalg.norm(nv-v,axis=1))>tol:continue
                no=np.asarray(f.params["normal"],float);origin=f.params["origin"]
                if (abs(no@plane)>1e-4 or abs(no@axis)>1e-4
                        or np.max(np.abs((np.array([u,v])-origin)@no))>tol):continue
                support.append(no)
            if len(support)!=1:break
            normal=support[0]
            q=points-u;q-=np.outer(q@axis,axis)
            dot=q@normal
            valid=np.abs(dot)>tol*4
            rr=np.einsum("ij,ij->i",q[valid],q[valid])/(2*dot[valid])
            rr=rr[np.isfinite(rr)&(np.abs(rr)>tol*10)&(np.abs(rr)<mesh.bbox_diag*2)]
            if not len(rr):break
            keys,counts=np.unique(np.round(rr/tol).astype(np.int64),return_counts=True)
            best=None
            def radial(d,origin):
                z=d-origin;return z-(z@axis)[...,None]*axis
            for key in keys[np.argsort(counts)[::-1][:8]]:
                close=rr[np.abs(rr-key*tol)<=tol*2]
                signed=float(np.median(close))
                origin=u+signed*normal
                e=np.max(np.abs(np.linalg.norm(radial(tri,origin),axis=2)-abs(signed)),axis=1)
                t=radial(centers,origin);pred=t/np.maximum(np.linalg.norm(t,axis=1)[:,None],1e-12)
                dots=np.einsum("ij,ij->i",pred,normals)
                mask=(e<=tol)&(np.abs(dots)>=np.cos(np.deg2rad(5.5)))
                if mask.sum()<8:continue
                # Refit the signed radius from all independent supported
                # source vertices, keeping the measured rim tangency exact.
                q=mesh.vertices[np.unique(mesh.faces[ids[mask]])]-u;q-=np.outer(q@axis,axis)
                x=2*(q@normal);y=np.einsum("ij,ij->i",q,q)
                den=float(x@x)
                if den<=1e-12:continue
                signed=float(x@y/den);origin=u+signed*normal
                if abs(signed)<tol*10:continue
                ee=np.abs(np.linalg.norm(radial(tri[mask],origin),axis=2)-abs(signed))
                chord=np.abs(np.linalg.norm(radial(witnesses[mask],origin),axis=2)-abs(signed))
                if ee.max()>tol or chord.max()>cfg.rms_threshold_mm:continue
                radial_norm=radial(centers,origin)
                pred=radial_norm/np.maximum(np.linalg.norm(radial_norm,axis=1)[:,None],1e-12)
                dots=np.einsum("ij,ij->i",pred,normals)
                if np.min(np.abs(dots[mask]))<np.cos(np.deg2rad(5.5)):continue
                score=float(areas[mask].sum())
                if best is None or score>best[0]:
                    best=(score,mask,origin,signed,ee,dots)
            if best is None:break
            _,mask,origin,signed,ee,dots=best
            components=_connected(mask,edges)
            if len(components)!=1:break
            if len(np.unique(np.round(radial(mesh.vertices[np.unique(mesh.faces[ids[mask]])],origin),8),axis=0))<8:break
            face=_region(mesh,ids[mask]);outward=float(np.dot(dots[mask],areas[mask]))>=0
            nr=float(np.sqrt(np.average(np.rad2deg(np.arccos(np.clip(abs(dots[mask]),0,1)))**2,weights=areas[mask])))
            fit=PrimitiveFit(-1,PrimitiveType.CYLINDER,dict(axis=axis,origin=origin,radius=abs(signed),outward=outward,normal_rms_deg=nr),float(np.sqrt(np.mean(ee**2))),float(ee.max()),1.)
            choices.append((mask,face,fit))
        if len(choices)!=len(loop):continue
        masks=np.stack([a for a,_,_ in choices])
        coverage=masks.sum(axis=0)
        if np.any(coverage>1):continue
        parts=[(b,c) for _,b,c in choices]
        # The closed rim can terminate in a true planar cap. A residual
        # curved/missing region is not invented or lost.
        leftover=coverage==0
        if leftover.any():
            groups=_connected(leftover,edges)
            if len(groups)!=1:continue
            cap=_region(mesh,ids[groups[0]])
            f=fit_region_primitive(mesh,cap,cfg)
            if f.ptype!=PrimitiveType.PLANE or f.max_error>tol:continue
            parts.append((cap,f))
        if not np.array_equal(np.sort(np.concatenate([s.face_indices for s,_ in parts])),np.sort(ids)):continue
        replacements[r.region_id]=parts
    if not replacements:return regions,fits
    out=[];outfits={};labels=np.full(len(mesh.faces),-1,dtype=int)
    for r in regions:
        parts=replacements.get(r.region_id,[(r,fits[r.region_id])])
        for sub,fit in parts:
            j=len(out)
            rr=replace(sub,region_id=j,neighbor_ids=set())
            out.append(rr);labels[rr.face_indices]=j
            params=dict(fit.params)
            if r.region_id in replacements:params["source_polygon_tangent_partition"]=True
            outfits[j]=replace(fit,region_id=j,params=params)
    adj=labels[mesh.face_adjacency];adj=adj[adj[:,0]!=adj[:,1]]
    for a,b in np.unique(np.sort(adj,axis=1),axis=0):out[a].neighbor_ids.add(int(b));out[b].neighbor_ids.add(int(a))
    return out,outfits
