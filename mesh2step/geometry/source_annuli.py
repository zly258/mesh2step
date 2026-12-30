"""Recover complete coarse source annuli across fragmented region boundaries.

Use exact source boundary loops and actual face adjacency. No nominal circle
or hole diameter inference. The merged annular patch remains source-only
freeform and is independently verified before B-rep delivery.
"""
from __future__ import annotations
import numpy as np


def recover_fragmented_source_annuli(mesh,regions,fits,cfg):
    from dataclasses import replace
    from ..core.types import PrimitiveType
    from .revolution_profile import _region
    from .segmentation import extract_boundary_loops
    from .fitting import _fit_circle_2d_kasa,_orthonormal_basis,fit_region_primitive
    if not (len(mesh.faces)<=5000 and cfg.enable_freeform_fallback and not cfg.safe_mode
            and not cfg.enable_denoising):return regions,fits
    tol=float(cfg.rms_threshold_mm)
    loops=[]
    for r in regions:
        # Complete source plane or blind-hole cone end only. The original
        # end regions are never consumed in this pass.
        if fits[r.region_id].ptype not in (PrimitiveType.PLANE,PrimitiveType.CONE):continue
        for loop in r.boundary_loops:
            if not 6<=len(loop)<=128:continue
            p=np.asarray(mesh.vertices[loop],float);c=p.mean(0)
            _,_,vh=np.linalg.svd(p-c,full_matrices=False);ax=vh[-1]
            if np.ptp((p-c)@ax)>tol*.5:continue
            # Circle centre is used only as a broad search anchor. An
            # unevenly sampled source loop's vertex mean is biased.
            # Exact source loops, never this circle, define the new patch.
            x,y=_orthonormal_basis(ax)
            xy=np.c_[(p-c)@x,(p-c)@y]
            try:center,_=_fit_circle_2d_kasa(xy)
            except Exception:continue
            c=c+center[0]*x+center[1]*y
            radius=np.linalg.norm(xy-center,axis=1)
            if not np.isfinite(radius).all():continue
            if radius.min()<=tol*3 or radius.max()>radius.min()*1.4:continue
            loops.append((r.region_id,np.asarray(loop,int),c,ax,float(radius.min()),float(radius.max())))
    if len(loops)>80:return regions,fits
    labels=np.full(len(mesh.faces),-1,np.int64);rm={r.region_id:r for r in regions}
    for r in regions:labels[r.face_indices]=r.region_id
    source_edges={}
    for i,tri in enumerate(mesh.faces):
        for a,b in zip(tri,np.roll(tri,-1)):source_edges.setdefault(tuple(sorted((int(a),int(b)))),[]).append(i)
    graph=[[] for _ in mesh.faces]
    for a,b in mesh.face_adjacency:
        graph[int(a)].append(int(b));graph[int(b)].append(int(a))
    used=set();staged={}
    triangles=np.asarray(mesh.vertices[mesh.faces],float)
    for i,(ra,la,ca,axis,amin,amax) in enumerate(loops):
        for rb,lb,cb,other,bmin,bmax in loops[i+1:]:
            # Scope this recovery to fragmented blind-hole side bands
            # with a measured conical termination. Existing through-hole
            # native reconstruction is unaffected.
            if {fits[ra].ptype,fits[rb].ptype}!={PrimitiveType.PLANE,PrimitiveType.CONE}:continue
            if ra==rb or ra in used or rb in used or abs(float(axis@other))<.995:continue
            delta=cb-ca;h=float(delta@axis);offset=np.linalg.norm(delta-h*axis)
            if abs(h)<tol or offset>min(amax,bmax)*.25:continue
            if max(amax,bmax)>min(amin,bmin)*1.6:continue
            axis0=axis if h>0 else -axis;h=abs(h)
            p=triangles-ca;z=p@axis0
            radial=np.linalg.norm(p-z[...,None]*axis0,axis=2)
            # Broad geometric admission only; topology and actual native
            # two-way local source verification are decisive.
            admitted=(z.min(1)>=-tol*.5)&(z.max(1)<=h+tol*.5)&(
                np.max(radial,axis=1)<=max(amax,bmax)*1.35)&(
                np.min(radial,axis=1)>=min(amin,bmin)*.65)&(
                np.abs(mesh.face_normals@axis0)<.9)&(~np.isin(labels,[ra,rb,*used]))
            boundary_a={tuple(sorted((int(a),int(b)))) for a,b in zip(la,np.roll(la,-1))}
            boundary_b={tuple(sorted((int(a),int(b)))) for a,b in zip(lb,np.roll(lb,-1))}
            if boundary_a&boundary_b:continue
            seeds={j for e in boundary_a for j in source_edges.get(e,[]) if admitted[j]}
            if not seeds:continue
            comp=set(seeds);pending=list(seeds)
            while pending:
                q=pending.pop()
                for k in graph[q]:
                    if admitted[k] and k not in comp:comp.add(k);pending.append(k)
            fi=np.array(sorted(comp),dtype=np.int64)
            if not 12<=len(fi)<=2500:continue
            ids=set(map(int,labels[fi]))
            if len(ids)<2 or -1 in ids or ids&used:continue
            if any(fits[k].ptype not in (PrimitiveType.PLANE,PrimitiveType.CYLINDER,PrimitiveType.FREEFORM) for k in ids):continue
            original=np.sort(np.concatenate([rm[k].face_indices for k in ids]))
            if not np.array_equal(fi,original):continue
            b=extract_boundary_loops(mesh,fi)
            if len(b)!=2 or {frozenset(map(int,l)) for l in b}!={frozenset(map(int,la)),frozenset(map(int,lb))}:continue
            # Edge-level multiplicity check, not just vertex coincidence.
            edge_count={}
            for j in fi:
                t=mesh.faces[j]
                for a,c in zip(t,np.roll(t,-1)):
                    e=tuple(sorted((int(a),int(c))));edge_count[e]=edge_count.get(e,0)+1
            if any(v>2 for v in edge_count.values()) or {e for e,v in edge_count.items() if v==1}!=boundary_a|boundary_b:continue
            verts=np.unique(mesh.faces[fi])
            if len(verts)-len(edge_count)+len(fi)!=0:continue
            reg=_region(mesh,fi)
            measured=fit_region_primitive(mesh,reg,cfg)
            fit=replace(measured,region_id=-1,ptype=PrimitiveType.FREEFORM,params={"source_fragmented_annulus":True})
            staged[min(ids)]=(reg,fit);used.update(ids)
    if not staged:return regions,fits
    pairs=[]
    for r in regions:
        if r.region_id in staged:pairs.append(staged[r.region_id])
        elif r.region_id not in used:pairs.append((r,fits[r.region_id]))
    out=[];outfits={};labels.fill(-1)
    for i,(r,f) in enumerate(pairs):
        new=replace(r,region_id=i,neighbor_ids=set())
        labels[new.face_indices]=i;out.append(new);outfits[i]=replace(f,region_id=i)
    if np.any(labels<0):raise ValueError("source annulus merge lost triangles")
    for a,b in mesh.face_adjacency:
        x,y=int(labels[a]),int(labels[b])
        if x!=y:out[x].neighbor_ids.add(y);out[y].neighbor_ids.add(x)
    return out,outfits
