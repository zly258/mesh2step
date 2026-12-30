"""Shared automatic region refinement before regularization and reconstruction.

Interactive edits intentionally keep their user-assigned region boundaries;
only the initial automatic fit uses these transformations.
"""
from __future__ import annotations

import numpy as np


def refine_automatic_regions(mesh, regions, fits, cfg):
    from .fitting import merge_coplanar_regions
    regions, fits = _recover_toroidal_fragments(mesh, regions, fits, cfg)
    if cfg.enable_compound_split:
        from .complex_topology import split_compound_curved_regions
        if len(regions)<=220:
            regions, fits, _ = split_compound_curved_regions(mesh, regions, fits, cfg)
        elif len(mesh.faces)>=100000 and any(len(r.face_indices)>=3000 for r in regions):
            regions, fits, _ = split_compound_curved_regions(mesh, regions, fits, cfg,profile_only=True)
    if cfg.merge_coplanar_planes and len(regions) > 1:
        regions, fits = merge_coplanar_regions(
            mesh, regions, fits, angle_tol_deg=cfg.coplanar_angle_tol_deg,
            offset_tol_mm=cfg.coplanar_offset_tol_mm,
        )
    if len(mesh.faces)>=5000 and len(regions)>=80:
        regions, fits = _recover_dense_cylindrical_strips(mesh,regions,fits,cfg)
    regions, fits = _recover_ring_supported_cylinders(mesh, regions, fits, cfg)
    regions, fits = _recover_precise_ring_cylinder_fragments(mesh,regions,fits,cfg)
    regions, fits = _recover_spherical_fragments(mesh, regions, fits, cfg)
    if cfg.recover_coarse_cylinders:
        regions, fits = _merge_coarse_cylinder_bands(mesh, regions, fits, cfg)
    from .measured_meridian import recover_measured_meridian_fragments
    regions,fits=recover_measured_meridian_fragments(mesh,regions,fits,cfg)
    labels = np.full(len(mesh.faces), -1, dtype=np.int64)
    for region in regions:
        ids = np.asarray(region.face_indices, dtype=np.int64)
        if np.any(labels[ids] != -1) or len(np.unique(ids)) != len(ids):
            raise ValueError("Automatic region refinement produced overlapping face assignments")
        labels[ids] = region.region_id
    if np.any(labels < 0):
        raise ValueError("Automatic region refinement omitted source faces")
    rag = {r.region_id: set(r.neighbor_ids) for r in regions}
    return regions, fits, rag, labels


def _merge_coarse_cylinder_bands(mesh, regions, fits, cfg):
    """Complete a partial cylindrical fit with adjoining co-circular plane facets.

    Requires a connected, full-wrap ring with two source axial end loops
    and small radial vertex residual. The polygon may be intentional, so
    the caller must opt in and final bidirectional QA still applies.
    """
    from dataclasses import replace
    from ..core.types import FaceRegion, PrimitiveType
    from .fitting import _fit_cylinder, _orthonormal_basis
    from .segmentation import extract_boundary_loops

    region_map = {r.region_id: r for r in regions}
    consumed = set()
    groups = {}
    for r in regions:
        f = fits[r.region_id]
        if r.region_id in consumed or f.ptype != PrimitiveType.CYLINDER or len(r.boundary_loops) not in (1, 2):
            continue
        origin = np.asarray(f.params["origin"],dtype=float)
        axis = np.asarray(f.params["axis"],dtype=float)
        axis /= max(np.linalg.norm(axis), 1e-12)
        radius = float(f.params["radius"])
        if radius <= 1e-3 or f.max_error > cfg.rms_threshold_mm:
            continue
        seed_pts = mesh.vertices[np.unique(mesh.faces[r.face_indices])]
        seed_axial = (seed_pts-origin) @ axis
        a0,a1 = seed_axial.min(),seed_axial.max()
        tol = cfg.rms_threshold_mm
        if a1-a0 < max(10*tol, radius * 0.25):
            continue
        group = {r.region_id}
        pending = list(r.neighbor_ids)
        visited = set(group)
        while pending:
            rid = pending.pop()
            if rid in visited or rid in consumed:
                continue
            visited.add(rid)
            other = region_map[rid]
            other_fit = fits[rid]
            if other_fit.ptype != PrimitiveType.PLANE:
                continue
            if abs(np.dot(other_fit.params["normal"],axis)) > 0.02:
                continue
            pts = mesh.vertices[np.unique(mesh.faces[other.face_indices])]
            axial = (pts-origin) @ axis
            radial = pts-origin-axial[:,None]*axis
            if (len(pts)<4 or max(abs(axial.min()-a0),abs(axial.max()-a1))>2*tol
                or np.max(np.abs(np.linalg.norm(radial,axis=1)-radius))>tol):
                continue
            group.add(rid)
            pending.extend(other.neighbor_ids)
        if len(group)<3:
            continue
        ff = np.sort(np.concatenate([region_map[i].face_indices for i in group]))
        loops = extract_boundary_loops(mesh, ff)
        if len(loops)!=2:
            continue
        end_ax = [(mesh.vertices[l]-origin)@axis for l in loops]
        if any(np.ptp(a)>2*tol for a in end_ax) or abs(np.mean(end_ax[0])-np.mean(end_ax[1]))<a1-a0-2*tol:
            continue
        u,v=_orthonormal_basis(axis)
        full_wrap=True
        for loop in loops:
            p=mesh.vertices[loop]-origin
            angles=np.sort(np.mod(np.arctan2(p@v,p@u),2*np.pi))
            diff=np.diff(np.r_[angles,angles[0]+2*np.pi])
            # Dense enough to rule out squares, hexagonal bar stock, and
            # partial sectors; still an inference, not exact original CAD.
            if len(loop)<8 or max(diff)>np.deg2rad(46):
                full_wrap=False
                break
        if not full_wrap:
            continue
        points=mesh.vertices[np.unique(mesh.faces[ff])]
        result=_fit_cylinder(points,mesh.face_centroids[ff],mesh.face_normals[ff],mesh.face_areas[ff],mesh.bbox_diag)
        if result is None or result.max_error>tol or abs(result.params["radius"]-radius)>tol:
            continue
        result.params["coarse_ring_inferred"]=True
        areas=mesh.face_areas[ff]
        mean=(mesh.face_normals[ff]*areas[:,None]).sum(axis=0)
        mean=mean/max(np.linalg.norm(mean),1e-12)
        groups[r.region_id]=(FaceRegion(r.region_id,ff,float(areas.sum()),mean,loops,set()),result)
        consumed.update(group)
    if not groups:
        return regions,fits
    staged=[]
    for r in regions:
        if r.region_id in groups:
            staged.append(groups[r.region_id])
        elif r.region_id not in consumed:
            staged.append((r,fits[r.region_id]))
    labels=np.full(len(mesh.faces),-1,dtype=np.int64)
    out=[];out_fits={}
    for new_id,(r,f) in enumerate(staged):
        rr=replace(r,region_id=new_id,neighbor_ids=set())
        labels[rr.face_indices]=new_id
        out.append(rr);out_fits[new_id]=replace(f,region_id=new_id)
    for i,j in mesh.face_adjacency:
        a,b=labels[i],labels[j]
        if a>=0 and b>=0 and a!=b:
            out[a].neighbor_ids.add(int(b));out[b].neighbor_ids.add(int(a))
    return out,out_fits


def _recover_dense_cylindrical_strips(mesh,regions,fits,cfg):
    """Recover exact high-density coaxial arcs fragmented into tiny planes.

    Existing precise analytic axes supply independent evidence. Every
    candidate triangle must have measured near-constant radius and radial
    normals; groups must be source-adjacent and demonstrate a real angular
    arc. A nearby planar slot or non-coaxial feature cannot be absorbed.
    """
    from dataclasses import replace
    from collections import defaultdict
    from ..core.types import PrimitiveType,PrimitiveFit
    from .revolution_profile import _region
    from .fitting import _orthonormal_basis
    rm={r.region_id:r for r in regions}
    tol=max(.00005,min(.0003,cfg.rms_threshold_mm*.006))
    axes=[]
    # Large, precisely measured cylinder patches are reliable independent
    # anchors. Distinct axes are kept separate even when nearly parallel.
    for r in sorted(regions,key=lambda x:-x.area):
        f=fits[r.region_id]
        if f.ptype!=PrimitiveType.CYLINDER or f.max_error>tol*.15 or len(r.face_indices)<40:
            continue
        a=np.asarray(f.params['axis'],dtype=float);a=a/np.linalg.norm(a)
        o=np.asarray(f.params['origin'],dtype=float)
        if any(abs(a@b)>.999999 and np.linalg.norm(np.cross(o-p,b))<tol for b,p in axes):
            continue
        axes.append((a,o))
        if len(axes)>=min(32,max(8,len(regions)//4)):break
    if not axes:return regions,fits
    used=set();groups={}
    for axis,origin in axes:
        candidates={}
        for r in regions:
            rid=r.region_id;f=fits[rid]
            if rid in used:continue
            if f.ptype==PrimitiveType.PLANE:
                if len(r.face_indices)>160:continue
            elif f.ptype==PrimitiveType.CYLINDER:
                if f.max_error>tol or abs(np.dot(f.params["axis"],axis))<.999999:continue
                if np.linalg.norm(np.cross(f.params["origin"]-origin,axis))>tol:continue
            else:continue
            p=mesh.vertices[np.unique(mesh.faces[r.face_indices])]-origin
            rad=np.linalg.norm(p-(p@axis)[:,None]*axis,axis=1)
            radius=float(rad.mean())
            if radius<.02 or np.max(abs(rad-radius))>tol:continue
            cent=mesh.face_centroids[r.face_indices]-origin
            radial=cent-(cent@axis)[:,None]*axis
            radial/=np.maximum(np.linalg.norm(radial,axis=1)[:,None],1e-12)
            dots=np.einsum("ij,ij->i",mesh.face_normals[r.face_indices],radial)
            if np.min(abs(dots))<.998 or not (np.all(dots>0) or np.all(dots<0)):continue
            candidates[rid]=(radius,bool(dots.mean()>0))
        remaining=set(candidates)
        while remaining:
            seed=min(remaining);remaining.remove(seed)
            rad,outward=candidates[seed];group={seed};pending=[seed]
            while pending:
                cur=pending.pop()
                for nb in rm[cur].neighbor_ids:
                    if nb not in remaining:continue
                    rr,oo=candidates[nb]
                    if abs(rr-rad)>tol or oo!=outward:continue
                    remaining.remove(nb);group.add(nb);pending.append(nb)
            # A single tiny planar strip may also be annexed to its
            # independently fitted cylinder; require precise measured
            # cylindrical evidence, not a pair of unrelated planes.
            if (len(group)<2 or not any(fits[i].ptype==PrimitiveType.PLANE for i in group)
                    or (len(group)==2 and not any(fits[i].ptype==PrimitiveType.CYLINDER
                                                   and len(rm[i].face_indices)>=40 for i in group))):continue
            ff=np.sort(np.concatenate([rm[i].face_indices for i in group]))
            pts=mesh.vertices[np.unique(mesh.faces[ff])]-origin
            h=pts@axis;rr=pts-h[:,None]*axis
            radii=np.linalg.norm(rr,axis=1);radius=float(radii.mean())
            errors=abs(radii-radius)
            if errors.max()>tol:continue
            u,v=_orthonormal_basis(axis)
            theta=np.sort(np.mod(np.arctan2(rr@v,rr@u),2*np.pi))
            span=2*np.pi-max(np.diff(np.r_[theta,theta[0]+2*np.pi]))
            if span<np.deg2rad(10):continue
            region=_region(mesh,ff)
            if not region.boundary_loops:continue
            c=mesh.face_centroids[ff]-origin;radial=c-(c@axis)[:,None]*axis
            radial/=np.maximum(np.linalg.norm(radial,axis=1)[:,None],1e-12)
            dots=np.einsum("ij,ij->i",mesh.face_normals[ff],radial)
            nr=float(np.sqrt(np.average(np.rad2deg(np.arccos(np.clip(abs(dots),0,1)))**2,
                                        weights=mesh.face_areas[ff])))
            if nr>3.5:continue
            fit=PrimitiveFit(seed,PrimitiveType.CYLINDER,{"origin":origin.copy(),"axis":axis.copy(),
                "radius":radius,"outward":outward,"normal_rms_deg":nr,"source_dense_strips":True},
                float(np.sqrt(np.mean(errors**2))),float(errors.max()),1.)
            groups[seed]=(replace(region,region_id=seed),fit)
            used.update(group)
    if not groups:return regions,fits
    staged=[groups[r.region_id] if r.region_id in groups else (r,fits[r.region_id])
            for r in regions if r.region_id not in used or r.region_id in groups]
    labels=np.full(len(mesh.faces),-1,dtype=np.int64)
    out=[];out_fits={}
    for rid,(r,f) in enumerate(staged):
        rr=replace(r,region_id=rid,neighbor_ids=set())
        labels[rr.face_indices]=rid;out.append(rr);out_fits[rid]=replace(f,region_id=rid)
    adj=labels[mesh.face_adjacency]
    boundary=adj[(adj[:,0]!=adj[:,1])&(adj>=0).all(axis=1)]
    for a,b in np.unique(np.sort(boundary,axis=1),axis=0):
        out[int(a)].neighbor_ids.add(int(b));out[int(b)].neighbor_ids.add(int(a))
    return out,out_fits


def _recover_spherical_fragments(mesh, regions, fits, cfg):
    """Reattach tiny adjacent planar/cylindrical misclassifications to a
    precisely anchored sphere only when every vertex and triangle normal
    supports the same oriented sphere. No face is synthesized or omitted.
    """
    from dataclasses import replace
    from ..core.types import PrimitiveType, PrimitiveFit
    from .revolution_profile import _region
    rm={r.region_id:r for r in regions}
    tol=min(.0001,max(.00001,float(cfg.rms_threshold_mm)*.002))
    used=set();groups={}
    anchors=[r for r in regions if fits[r.region_id].ptype==PrimitiveType.SPHERE
             and len(r.face_indices)>=100 and fits[r.region_id].max_error<=tol]
    for r in sorted(anchors,key=lambda r:-len(r.face_indices)):
        rid=r.region_id;f=fits[rid]
        if rid in used:continue
        center=np.asarray(f.params["center"],float);radius=float(f.params["radius"])
        outward=1. if f.params["outward"] else -1.
        if not np.isfinite(radius) or radius<=tol:continue
        group={rid};pending=list(r.neighbor_ids);visited={rid}
        while pending:
            nb=pending.pop()
            if nb in visited or nb in used:continue
            visited.add(nb)
            rr=rm[nb];nf=fits[nb]
            if nf.ptype not in (PrimitiveType.PLANE,PrimitiveType.CYLINDER) or len(rr.face_indices)>32:continue
            pts=mesh.vertices[np.unique(mesh.faces[rr.face_indices])]-center
            if np.max(np.abs(np.linalg.norm(pts,axis=1)-radius))>tol:continue
            # Radial normals reject actual plane or bore-wall features
            # even when all their corner vertices touch the sphere.
            radial=mesh.face_centroids[rr.face_indices]-center
            radial/=np.maximum(np.linalg.norm(radial,axis=1)[:,None],1e-12)
            dots=np.einsum("ij,ij->i",mesh.face_normals[rr.face_indices],radial)*outward
            if np.min(dots)<.998:continue
            # Bound actual source facet sag, not only vertex residual.
            tri=mesh.vertices[mesh.faces[rr.face_indices]]-center
            samples=np.vstack([tri.mean(1),.5*(tri[:,0]+tri[:,1]),.5*(tri[:,1]+tri[:,2]),.5*(tri[:,2]+tri[:,0])])
            if np.max(np.abs(np.linalg.norm(samples,axis=1)-radius))>float(cfg.rms_threshold_mm)*.5:continue
            group.add(nb);pending.extend(rr.neighbor_ids)
        if len(group)==1:continue
        ff=np.sort(np.concatenate([rm[i].face_indices for i in group]))
        region=_region(mesh,ff)
        if not region.boundary_loops:continue
        p=mesh.vertices[np.unique(mesh.faces[ff])]-center
        errors=np.abs(np.linalg.norm(p,axis=1)-radius)
        params=dict(f.params,source_spherical_fragments=len(group)-1)
        merged=PrimitiveFit(rid,PrimitiveType.SPHERE,params,float(np.sqrt(np.mean(errors**2))),float(errors.max()),f.inlier_ratio)
        groups[rid]=(replace(region,region_id=rid),merged);used.update(group)
    if not groups:return regions,fits
    staged=[groups[r.region_id] if r.region_id in groups else (r,fits[r.region_id]) for r in regions
            if r.region_id not in used or r.region_id in groups]
    labels=np.full(len(mesh.faces),-1,dtype=np.int64);out=[];out_fits={}
    for i,(r,f) in enumerate(staged):
        rr=replace(r,region_id=i,neighbor_ids=set())
        labels[rr.face_indices]=i;out.append(rr);out_fits[i]=replace(f,region_id=i)
    adj=labels[mesh.face_adjacency]
    boundary=adj[(adj[:,0]!=adj[:,1])&(adj>=0).all(axis=1)]
    for a,b in np.unique(np.sort(boundary,axis=1),axis=0):
        out[int(a)].neighbor_ids.add(int(b));out[int(b)].neighbor_ids.add(int(a))
    return out,out_fits


def _recover_toroidal_fragments(mesh, regions, fits, cfg):
    """Recover dense thin fillet fragments misclassified by skinny facets.

    Require a precise, independently fitted dense ring-torus seed. A
    fragment must be source-adjacent, have the same oriented torus at
    all vertices, and be no worse than the measured seed's own interior
    chord residual and oriented facet normal distribution. This is a
    source segmentation repair, not invented fillet geometry.
    """
    from dataclasses import replace
    from ..core.types import PrimitiveType,PrimitiveFit
    from .revolution_profile import _region
    rm={r.region_id:r for r in regions}
    if len(mesh.faces)<10000:return regions,fits
    anchors=[r for r in regions if fits[r.region_id].ptype==PrimitiveType.TORUS
             and len(r.face_indices)>=5000 and fits[r.region_id].max_error<=1e-5]
    if not anchors:return regions,fits
    used=set();groups={}
    for r in sorted(anchors,key=lambda x:-len(x.face_indices)):
        rid=r.region_id;f=fits[rid]
        if rid in used:continue
        center=np.asarray(f.params["center"],float);ax=np.asarray(f.params["axis"],float)
        ax=ax/np.linalg.norm(ax);R=float(f.params["major_radius"]);rr=float(f.params["minor_radius"])
        if not 0<rr<R or R/rr<8.:continue
        tol=min(1e-5,rr*.001,float(cfg.rms_threshold_mm)*.001)
        if f.max_error>tol:continue
        orient=1. if f.params["outward"] else -1.
        def errors(p):
            rel=p-center;h=rel@ax;rad=np.linalg.norm(rel-h[:,None]*ax,axis=1)
            return np.abs(np.hypot(rad-R,h)-rr)
        def witnesses(ids):
            tri=mesh.vertices[mesh.faces[ids]]
            p=np.vstack((tri.mean(1),.5*(tri[:,0]+tri[:,1]),.5*(tri[:,1]+tri[:,2]),.5*(tri[:,2]+tri[:,0])))
            e=errors(p)
            rel=mesh.face_centroids[ids]-center;h=rel@ax;rv=rel-h[:,None]*ax;rad=np.linalg.norm(rv,axis=1)
            n=rv*((rad-R)/np.maximum(rad,1e-12))[:,None]+h[:,None]*ax
            n/=np.maximum(np.linalg.norm(n,axis=1)[:,None],1e-12)
            dots=orient*np.einsum("ij,ij->i",mesh.face_normals[ids],n)
            return float(e.max()),float(dots.min())
        seed_error,seed_normal=witnesses(r.face_indices)
        # For this anisotropic thin fillet, use the actual mesh's own
        # measured chord quality as an upper bound, capped at a quarter
        # of the minor radius and half the user's tolerance.
        if seed_normal<.5 or seed_error>min(rr*.25,float(cfg.rms_threshold_mm)*.5):continue
        group={rid};pending=list(r.neighbor_ids);visited={rid}
        while pending:
            nb=pending.pop()
            if nb in used or nb in visited:continue
            visited.add(nb);other=rm[nb];of=fits[nb]
            if of.ptype not in (PrimitiveType.PLANE,PrimitiveType.CYLINDER,PrimitiveType.CONE) or len(other.face_indices)>160:continue
            p=mesh.vertices[np.unique(mesh.faces[other.face_indices])]
            if errors(p).max()>tol:continue
            e,n=witnesses(other.face_indices)
            if e>min(rr*.25,float(cfg.rms_threshold_mm)*.5,max(seed_error*1.02,1e-6)) or n<max(.5,seed_normal-.01):continue
            group.add(nb);pending.extend(other.neighbor_ids)
        if len(group)==1:continue
        ff=np.sort(np.concatenate([rm[i].face_indices for i in group]))
        reg=_region(mesh,ff)
        if not reg.boundary_loops:continue
        errs=errors(mesh.vertices[np.unique(mesh.faces[ff])])
        params=dict(f.params,source_toroidal_fragments=len(group)-1)
        merged=PrimitiveFit(rid,PrimitiveType.TORUS,params,float(np.sqrt(np.mean(errs**2))),float(errs.max()),f.inlier_ratio)
        groups[rid]=(replace(reg,region_id=rid),merged);used.update(group)
    if not groups:return regions,fits
    staged=[groups[r.region_id] if r.region_id in groups else (r,fits[r.region_id]) for r in regions
            if r.region_id not in used or r.region_id in groups]
    labels=np.full(len(mesh.faces),-1,dtype=np.int64);out=[];out_fits={}
    for i,(r,f) in enumerate(staged):
        rr=replace(r,region_id=i,neighbor_ids=set())
        labels[rr.face_indices]=i;out.append(rr);out_fits[i]=replace(f,region_id=i)
    adj=labels[mesh.face_adjacency]
    boundary=adj[(adj[:,0]!=adj[:,1])&(adj>=0).all(axis=1)]
    for a,b in np.unique(np.sort(boundary,axis=1),axis=0):
        out[int(a)].neighbor_ids.add(int(b));out[int(b)].neighbor_ids.add(int(a))
    return out,out_fits


def _recover_ring_supported_cylinders(mesh,regions,fits,cfg):
    """Split mixed intersecting bore regions using exact measured end rings.

    A plane/cylinder intersection that forms a complete source circle
    gives an independent normal, axis origin and radius. Require a
    complete assignment to these cylinders, including triangle interior
    and normals. Keep unproven regions unchanged.
    """
    from dataclasses import replace
    from ..core.types import PrimitiveType,PrimitiveFit
    from .revolution_profile import _region
    from .fitting import _fit_circle_2d_kasa,_orthonormal_basis
    from .complex_topology import _connected_components_in_subset
    if len(mesh.faces)<10000:return regions,fits
    tol=min(1e-4,float(cfg.rms_threshold_mm)*.002)
    rm={r.region_id:r for r in regions}
    bad={r.region_id for r in regions if len(r.face_indices)>=100
         and fits[r.region_id].ptype in (PrimitiveType.CYLINDER,PrimitiveType.TORUS,PrimitiveType.FREEFORM)
         and fits[r.region_id].max_error>max(.01,float(cfg.rms_threshold_mm)*.35)}
    if not bad:return regions,fits
    # Limit search to the actual source-neighbourhood of the mixed patch.
    groups=[];pending=set(bad)
    while pending:
        seed=min(pending);pending.remove(seed);g={seed};q=[seed]
        while q:
            j=q.pop()
            for k in rm[j].neighbor_ids:
                if k in pending:pending.remove(k);g.add(k);q.append(k)
        groups.append(g)
    used=set();replacements={}
    for badgroup in groups:
        near=set(badgroup)
        for j in list(near):near.update(rm[j].neighbor_ids)
        for j in list(near):near.update(rm[j].neighbor_ids)
        candidates=[]
        for rid in sorted(near):
            reg=rm[rid];f=fits[rid]
            if f.ptype!=PrimitiveType.PLANE or f.max_error>tol:continue
            ax=np.asarray(f.params["normal"],float);ax=ax/np.linalg.norm(ax)
            org=np.asarray(f.params["origin"],float);x,y=_orthonormal_basis(ax)
            for loop in reg.boundary_loops:
                if len(loop)<32:continue
                p=mesh.vertices[loop]-org
                if np.max(np.abs(p@ax))>tol:continue
                xy=np.c_[p@x,p@y]
                try:c,r=_fit_circle_2d_kasa(xy)
                except Exception:continue
                if not np.isfinite(r) or not .001<r<mesh.bbox_diag*2:continue
                rel=xy-c
                if np.max(np.abs(np.linalg.norm(rel,axis=1)-r))>tol:continue
                a=np.arctan2(rel[:,1],rel[:,0]);d=np.arctan2(np.sin(np.roll(a,-1)-a),np.cos(np.roll(a,-1)-a))
                if abs(abs(float(d.sum()))-2*np.pi)>1e-3 or np.any(d*d.sum()<=1e-10):continue
                if r*(1.-np.cos(np.max(np.abs(d))/2.))>min(r*.01,float(cfg.rms_threshold_mm)*.5):continue
                center=org+c[0]*x+c[1]*y
                if any(abs(ax@a)>1.-1e-8 and np.linalg.norm(np.cross(center-o,a))<=tol
                       and abs(r-rr)<=tol for o,a,rr in candidates):continue
                candidates.append((center,ax,float(r)))
        if not 2<=len(candidates)<=48:continue
        def classify(r):
            ids=r.face_indices;t=mesh.vertices[mesh.faces[ids]];cent=t.mean(1);scores=[];signs=[]
            for org,ax,rad in candidates:
                p=t-org;radial=p-(p@ax)[...,None]*ax
                err=np.max(np.abs(np.linalg.norm(radial,axis=2)-rad),axis=1)
                c=cent-org;cr=c-(c@ax)[:,None]*ax;cn=np.linalg.norm(cr,axis=1)
                dots=np.sum(mesh.face_normals[ids]*cr/np.maximum(cn,1e-12)[:,None],axis=1)
                # Original chord interiors retain the configured global
                # tolerance, additionally capped by the bore scale.
                s=np.stack((cent,.5*(t[:,0]+t[:,1]),.5*(t[:,1]+t[:,2]),.5*(t[:,2]+t[:,0])),axis=1)-org
                ss=s-(s@ax)[...,None]*ax
                interior=np.max(np.abs(np.linalg.norm(ss,axis=2)-rad),axis=1)
                ok=(err<=tol)&(np.abs(dots)>=.94)&(interior<=min(rad*.035,float(cfg.rms_threshold_mm)*.5))
                scores.append(np.where(ok,err+1e-8*(1.-abs(dots)),np.inf));signs.append(dots>0.)
            scores=np.asarray(scores);which=np.argmin(scores,axis=0);ok=np.isfinite(scores[which,np.arange(len(ids))])
            return which,ok,np.asarray(signs)[which,np.arange(len(ids))]
        assignment={};chosen=set()
        for rid in sorted(badgroup):
            if rid in used:break
            rr=rm[rid];k,ok,d=classify(rr)
            if not np.all(ok):break
            assignment[rid]=(k,d);chosen.update(k.tolist())
        else:
            if len(chosen)<2:continue
            # Include adjacent existing precisely supported cylinders to
            # get continuous source boundary loops, not fragmented seams.
            pool=set(badgroup);q=list(pool)
            while q:
                rid=q.pop()
                for nb in rm[rid].neighbor_ids:
                    if nb in pool or nb in used or nb not in near:continue
                    rr=rm[nb];ff=fits[nb]
                    if ff.ptype!=PrimitiveType.CYLINDER or ff.max_error>tol:continue
                    k,ok,d=classify(rr)
                    if np.all(ok) and set(k.tolist())<=chosen:
                        assignment[nb]=(k,d);pool.add(nb);q.append(nb)
            staged=[];complete=[]
            for j,(org,ax,rad) in enumerate(candidates):
                for outward in (False,True):
                    vals=[rm[rid].face_indices[(k==j)&(d==outward)] for rid,(k,d) in assignment.items()]
                    ff=np.sort(np.concatenate(vals))
                    if not len(ff):continue
                    for comp in _connected_components_in_subset(mesh,ff):
                        reg=_region(mesh,comp)
                        if not reg.boundary_loops or len(comp)<2:break
                        p=mesh.vertices[np.unique(mesh.faces[comp])]-org
                        er=np.abs(np.linalg.norm(p-(p@ax)[:,None]*ax,axis=1)-rad)
                        prm={"origin":org.copy(),"axis":ax.copy(),"radius":rad,"outward":outward,
                             "source_end_ring_supported":True}
                        fit=PrimitiveFit(-1,PrimitiveType.CYLINDER,prm,float(np.sqrt(np.mean(er**2))),float(er.max()),1.)
                        staged.append((reg,fit));complete.extend(comp.tolist())
            source=np.sort(np.concatenate([rm[rid].face_indices for rid in pool]))
            if len(complete)!=len(source) or not np.array_equal(np.sort(complete),source):continue
            if not staged or len(staged)>len(pool)+12:continue
            key=min(pool);replacements[key]=staged;used.update(pool)
    if not replacements:return regions,fits
    staged=[]
    for r in regions:
        if r.region_id in replacements:staged.extend(replacements[r.region_id])
        elif r.region_id not in used:staged.append((r,fits[r.region_id]))
    labels=np.full(len(mesh.faces),-1,dtype=np.int64);out=[];out_fits={}
    for i,(r,f) in enumerate(staged):
        rr=replace(r,region_id=i,neighbor_ids=set())
        labels[rr.face_indices]=i;out.append(rr);out_fits[i]=replace(f,region_id=i)
    adj=labels[mesh.face_adjacency];boundary=adj[(adj[:,0]!=adj[:,1])&(adj>=0).all(axis=1)]
    for a,b in np.unique(np.sort(boundary,axis=1),axis=0):
        out[int(a)].neighbor_ids.add(int(b));out[int(b)].neighbor_ids.add(int(a))
    return out,out_fits

def _recover_precise_ring_cylinder_fragments(mesh,regions,fits,cfg):
    """Merge tiny false plane assignments into independently ring-supported cylinders.

    Only exact source vertices, consistent source normals, bounded source
    chord error and evidence against a genuine planar assignment admit a
    fragment. Preserve actual planar ledges and ambiguous intersections.
    """
    from dataclasses import replace
    from ..core.types import PrimitiveType,PrimitiveFit
    from .revolution_profile import _region
    from .complex_topology import _connected_components_in_subset
    tol=min(1e-6,float(cfg.rms_threshold_mm)*.001)
    if len(mesh.faces)<10000 or tol<=0:return regions,fits
    rm={r.region_id:r for r in regions}
    cylinders={r.region_id for r in regions if
        fits[r.region_id].ptype==PrimitiveType.CYLINDER and
        fits[r.region_id].params.get("source_end_ring_supported") and
        fits[r.region_id].max_error<=tol}
    if not cylinders:return regions,fits
    def equivalent(a,b):
        x,y=fits[a].params,fits[b].params
        ax=np.asarray(x["axis"]);bx=np.asarray(y["axis"])
        return (abs(float(ax@bx))>1-1e-10 and
                abs(float(x["radius"])-float(y["radius"]))<=tol and
                np.linalg.norm(np.cross(np.asarray(x["origin"])-np.asarray(y["origin"]),ax))<=tol and
                bool(x["outward"])==bool(y["outward"]))
    assigned={}
    for r in regions:
        rid=r.region_id;f=fits[rid]
        # Sparse exact coplanar trim faces are legitimate. A cylinder
        # hypothesis must fit markedly better than the local plane.
        if f.ptype!=PrimitiveType.PLANE or not 3<=len(r.face_indices)<=32 or f.max_error<=5*tol:continue
        candidates=sorted(r.neighbor_ids&cylinders)
        if not candidates:continue
        ids=r.face_indices;t=mesh.vertices[mesh.faces[ids]];cent=t.mean(axis=1)
        samples=np.stack((cent,.5*(t[:,0]+t[:,1]),.5*(t[:,1]+t[:,2]),.5*(t[:,2]+t[:,0])),axis=1)
        accepted=[]
        for nb in candidates:
            b=fits[nb];p=b.params;o=np.asarray(p["origin"]);a=np.asarray(p["axis"]);R=float(p["radius"])
            def radial(x):
                q=x-o
                return q-(q@a)[...,None]*a
            vr=np.linalg.norm(radial(t),axis=2)
            if np.max(np.abs(vr-R))>tol:continue
            cr=radial(cent);cl=np.linalg.norm(cr,axis=1)
            if np.any(cl<1e-12):continue
            d=np.einsum("ij,ij->i",mesh.face_normals[ids],cr/cl[:,None])
            if not p["outward"]:d=-d
            if np.min(d)<.98:continue
            if np.max(np.abs(np.linalg.norm(radial(samples),axis=2)-R))>min(.005,float(cfg.rms_threshold_mm)*.25,R*.02):continue
            accepted.append(nb)
        if accepted and all(equivalent(accepted[0],n) for n in accepted):
            assigned[rid]=accepted[0]
    if not assigned:return regions,fits
    # Only grow from certified fragments. Include neighbouring cylinder
    # patches on precisely the same support, never across disconnected
    # material or onto a different axis.
    pool=set(assigned)|set(assigned.values());pending=list(pool)
    while pending:
        rid=pending.pop()
        seed=assigned.get(rid,rid)
        for n in rm[rid].neighbor_ids:
            if n in pool:continue
            if n in cylinders and equivalent(seed,n):
                pool.add(n);pending.append(n)
    groups=[]
    remaining=set(pool)
    while remaining:
        start=min(remaining);remaining.remove(start);g={start};q=[start]
        seed=assigned.get(start,start)
        while q:
            for n in rm[q.pop()].neighbor_ids:
                if n in remaining and equivalent(seed,assigned.get(n,n)):
                    remaining.remove(n);g.add(n);q.append(n)
        groups.append(g)
    replacements={};used=set()
    for g in groups:
        if not any(n in assigned for n in g):continue
        seed=next(n for n in sorted(g) if n in cylinders)
        base=fits[seed];p=base.params;o=np.asarray(p["origin"]);a=np.asarray(p["axis"]);R=float(p["radius"])
        ff=np.sort(np.concatenate([rm[n].face_indices for n in g]))
        comps=list(_connected_components_in_subset(mesh,ff))
        if len(comps)!=1 or len(comps[0])!=len(ff):continue
        reg=_region(mesh,ff)
        if not reg.boundary_loops:continue
        v=mesh.vertices[np.unique(mesh.faces[ff])]-o
        e=np.abs(np.linalg.norm(v-(v@a)[:,None]*a,axis=1)-R)
        if np.max(e)>tol:continue
        fit=PrimitiveFit(-1,PrimitiveType.CYLINDER,dict(p),float(np.sqrt(np.mean(e*e))),float(e.max()),1.)
        replacements[min(g)]=(reg,fit);used.update(g)
    if not replacements:return regions,fits
    staged=[]
    for r in regions:
        if r.region_id in replacements:staged.append(replacements[r.region_id])
        elif r.region_id not in used:staged.append((r,fits[r.region_id]))
    labels=np.full(len(mesh.faces),-1,dtype=np.int64);out=[];out_fits={}
    for i,(r,f) in enumerate(staged):
        rr=replace(r,region_id=i,neighbor_ids=set());labels[rr.face_indices]=i
        out.append(rr);out_fits[i]=replace(f,region_id=i)
    adj=labels[mesh.face_adjacency];boundary=adj[(adj[:,0]!=adj[:,1])&(adj>=0).all(axis=1)]
    for a,b in np.unique(np.sort(boundary,axis=1),axis=0):
        out[int(a)].neighbor_ids.add(int(b));out[int(b)].neighbor_ids.add(int(a))
    return out,out_fits
