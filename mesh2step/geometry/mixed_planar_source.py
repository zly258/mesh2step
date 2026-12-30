"""Recover genuine large planar strips hidden in densely tessellated blends."""
from __future__ import annotations
import numpy as np


def split_dominant_planar_blends(mesh,regions,fits,cfg):
    # A vertex-count fit can incorrectly absorb two large flat triangles
    # into the densely sampled adjacent fillets. A source-area and exact
    # plane witness must be tested independently, without filling a gap.
    from dataclasses import replace
    from ..core.types import PrimitiveType
    from .revolution_profile import _region
    from .fitting import fit_region_primitive
    from .source_resolution import cylinder_candidate_witness
    if cfg.enable_denoising or cfg.safe_mode or (getattr(mesh,"preprocess_report",{}) or {}).get("geometry_repair_applied"):
        return regions,fits
    tol=float(cfg.rms_threshold_mm);eps=min(1e-5,tol*.001)
    if eps<=0:return regions,fits
    staged={}
    for r in regions:
        fit=fits[r.region_id]
        if fit.ptype!=PrimitiveType.CYLINDER or not 8<=len(r.face_indices)<=3000:continue
        ids=np.asarray(r.face_indices,int);areas=np.asarray(mesh.face_areas[ids])
        if len(areas)<2 or float(areas.max())<.12*float(areas.sum()):continue
        witness=cylinder_candidate_witness(mesh,r,fit,tol)
        if witness is None or witness["max_source_witness_deviation_mm"]<=tol or witness["area_fraction_over_tolerance"]<.20:continue
        triangles=np.asarray(mesh.vertices[mesh.faces[ids]],float)
        normals=np.asarray(mesh.face_normals[ids],float)
        local={int(x):i for i,x in enumerate(ids)}
        graph=[[] for _ in ids]
        for a,b in mesh.face_adjacency:
            i,j=local.get(int(a)),local.get(int(b))
            if i is not None and j is not None:graph[i].append(j);graph[j].append(i)
        accepted=None
        for seed in np.argsort(areas)[-min(4,len(areas)):][::-1]:
            normal=normals[seed];origin=triangles[seed,0]
            mask=(np.max(np.abs((triangles-origin)@normal),axis=1)<=eps)&(normals@normal>=1-1e-8)
            comp={int(seed)};pending=[int(seed)]
            while pending:
                u=pending.pop()
                for v in graph[u]:
                    if mask[v] and v not in comp:comp.add(v);pending.append(v)
            group=np.array(sorted(comp),int)
            if len(group)<2 or len(group)==len(ids) or areas[group].sum()<.25*areas.sum():continue
            plane=_region(mesh,ids[group]);plane_fit=fit_region_primitive(mesh,plane,cfg)
            if plane_fit.ptype!=PrimitiveType.PLANE or plane_fit.max_error>eps:continue
            remaining=set(range(len(ids)))-comp;pairs=[(plane,plane_fit)]
            while remaining:
                start=min(remaining);remaining.remove(start);part=[start];q=[start]
                while q:
                    u=q.pop()
                    for v in graph[u]:
                        if v in remaining:remaining.remove(v);part.append(v);q.append(v)
                reg=_region(mesh,ids[np.asarray(sorted(part),int)])
                measured=fit_region_primitive(mesh,reg,cfg)
                if measured.rms_error>tol*1.5:measured.ptype=PrimitiveType.FREEFORM
                pairs.append((reg,measured))
            if not 2<=len(pairs)<=8:continue
            if not np.array_equal(np.sort(np.concatenate([p.face_indices for p,_ in pairs])),np.sort(ids)):continue
            for _,measured in pairs:
                measured.params=dict(measured.params,source_dominant_planar_split=True)
            accepted=pairs;break
        if accepted is not None:staged[r.region_id]=accepted
    if not staged:return regions,fits
    pairs=[]
    for r in regions:pairs.extend(staged.get(r.region_id,[(r,fits[r.region_id])]))
    labels=np.full(len(mesh.faces),-1,dtype=np.int64);out=[];outfits={}
    for i,(r,f) in enumerate(pairs):
        rr=replace(r,region_id=i,neighbor_ids=set())
        if np.any(labels[rr.face_indices]>=0):raise ValueError("mixed planar source overlap")
        labels[rr.face_indices]=i;out.append(rr);outfits[i]=replace(f,region_id=i)
    if np.any(labels<0):raise ValueError("mixed planar source omission")
    for a,b in mesh.face_adjacency:
        i,j=int(labels[a]),int(labels[b])
        if i!=j:out[i].neighbor_ids.add(j);out[j].neighbor_ids.add(i)
    return out,outfits
