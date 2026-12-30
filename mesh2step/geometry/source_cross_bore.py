"""Recover a dominant measured cross bore without losing foreign sliver faces."""
from __future__ import annotations
import numpy as np


def recover_cross_bore_source(mesh,regions,fits,cfg):
    from dataclasses import replace
    from .revolution_profile import _region,_profile,_constrained_fit,_connected
    from ..core.types import PrimitiveType
    if cfg.safe_mode or cfg.enable_denoising or len(mesh.faces)>25000:return regions,fits
    tol=min(.0003,float(cfg.rms_threshold_mm)*.006)
    if tol<=1e-7:return regions,fits
    rm={r.region_id:r for r in regions}
    adj=mesh.face_adjacency
    labels=np.full(len(mesh.faces),-1,np.int64)
    for r in regions:labels[r.face_indices]=r.region_id
    def cylinder_support(ids,axis,origin,radius):
        tri=mesh.vertices[mesh.faces[ids]]
        q,rad=_profile(tri.reshape(-1,3),axis,origin)
        vertex=np.abs(q[:,1]-radius).reshape(-1,3).max(axis=1)
        samples=np.vstack((tri.mean(1),.5*(tri[:,0]+tri[:,1]),.5*(tri[:,1]+tri[:,2]),.5*(tri[:,2]+tri[:,0])))
        ss,_=_profile(samples,axis,origin);chord=np.abs(ss[:,1]-radius).reshape(4,-1).max(axis=0)
        cq,cr=_profile(mesh.face_centroids[ids],axis,origin);n=cr/np.maximum(cq[:,1,None],1e-12)
        normal=np.abs(np.einsum("ij,ij->i",n,mesh.face_normals[ids]))
        return (vertex<=tol)&(chord<=float(cfg.rms_threshold_mm)*.5)&(normal>=.95)
    for r in regions:
        f=fits[r.region_id]
        if (f.ptype not in (PrimitiveType.CYLINDER,PrimitiveType.FREEFORM)
                or f.max_error<=max(.2,4*cfg.rms_threshold_mm) or not 100<=len(r.face_indices)<=3000):continue
        near=set(r.neighbor_ids)
        for j in list(near):near.update(rm[j].neighbor_ids)
        near.discard(r.region_id)
        # Independently precise neighbouring source cylinder or cone
        # supplies a measured axis; infer major support from source radii.
        candidates=[]
        for j in sorted(r.neighbor_ids):
            g=fits[j]
            if g.ptype not in (PrimitiveType.CYLINDER,PrimitiveType.CONE) or g.max_error>tol:continue
            axis=np.asarray(g.params["axis"],float);origin=np.asarray(g.params["origin"],float)
            q,_=_profile(mesh.vertices[mesh.faces[r.face_indices]].reshape(-1,3),axis,origin)
            radius=float(np.median(q[:,1]))
            if radius<=.001:continue
            mask=cylinder_support(r.face_indices,axis,origin,radius)
            if .95<=mask.mean()<1. and mesh.face_areas[r.face_indices[mask]].sum()>=.9*r.area:
                candidates.append((int(mask.sum()),axis,origin,radius,mask))
        if not candidates:continue
        _,axis,origin,radius,mask=max(candidates,key=lambda x:x[0])
        main=r.face_indices[mask];left=r.face_indices[~mask]
        if len(left)>16:continue
        primary=_region(mesh,main)
        fit=_constrained_fit(mesh,main,axis,origin,"line",np.array([0.,1.,radius]),tol)
        if fit is None or fit.ptype!=PrimitiveType.CYLINDER or fit.max_error>tol:continue
        # Remaining source triangles must attach to an independently
        # measured nonparallel second cylinder through actual source
        # adjacency. Eligible full neighbouring regions may be joined only
        # when every source triangle is supported, never deleted.
        for seed in sorted(near):
            g=fits[seed]
            if g.ptype!=PrimitiveType.CYLINDER or g.max_error>tol:continue
            p=g.params;ax=np.asarray(p["axis"],float);o=np.asarray(p["origin"],float);rad=float(p["radius"])
            if abs(float(ax@axis))>.95 or not cylinder_support(left,ax,o,rad).all():continue
            selected={seed}
            for j in near:
                if j==seed:continue
                other=rm[j]
                if len(other.face_indices)<=1000 and cylinder_support(other.face_indices,ax,o,rad).all():
                    selected.add(j)
            pool=np.sort(np.concatenate([left]+[rm[j].face_indices for j in sorted(selected)]))
            loc=np.full(len(mesh.faces),-1,np.int64);loc[pool]=np.arange(len(pool))
            edge=loc[adj];edge=edge[(edge>=0).all(axis=1)]
            parts=[];used=set();covered=[]
            for comp in _connected(np.ones(len(pool),bool),edge):
                ids=pool[comp]
                if not np.intersect1d(ids,left).size:continue
                covered.extend(np.intersect1d(ids,left).tolist())
                if not np.intersect1d(ids,rm[seed].face_indices).size:break
                member=set(int(j) for j in labels[ids] if j!=r.region_id)
                if any(not np.isin(rm[j].face_indices,ids).all() for j in member):break
                cf=_constrained_fit(mesh,ids,ax,o,"line",np.array([0.,1.,rad]),tol)
                if cf is None or cf.ptype!=PrimitiveType.CYLINDER or cf.max_error>tol:break
                parts.append((_region(mesh,ids),cf));used.update(member)
            else:
                if set(covered)!=set(left.tolist()) or not parts:continue
                new=[(primary,fit)]+parts+[(q,fits[q.region_id]) for q in regions if q.region_id!=r.region_id and q.region_id not in used]
                all_ids=np.sort(np.concatenate([q.face_indices for q,_ in new]))
                if not np.array_equal(all_ids,np.arange(len(mesh.faces))):continue
                newlabels=np.full(len(mesh.faces),-1,np.int64);out=[];outfit={}
                for i,(q,gf) in enumerate(new):
                    rr=replace(q,region_id=i,neighbor_ids=set())
                    newlabels[q.face_indices]=i;out.append(rr)
                    outfit[i]=replace(gf,region_id=i,params=dict(gf.params,source_cross_bore_partition=True)) if i<=len(parts) else replace(gf,region_id=i)
                aa=newlabels[adj];aa=aa[(aa[:,0]!=aa[:,1])&(aa>=0).all(axis=1)]
                for x,y in np.unique(np.sort(aa,axis=1),axis=0):
                    out[int(x)].neighbor_ids.add(int(y));out[int(y)].neighbor_ids.add(int(x))
                return out,outfit
    return regions,fits
