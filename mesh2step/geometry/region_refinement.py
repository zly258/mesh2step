"""Shared automatic region refinement before regularization and reconstruction.

Interactive edits intentionally keep their user-assigned region boundaries;
only the initial automatic fit uses these transformations.
"""
from __future__ import annotations

import numpy as np


def refine_automatic_regions(mesh, regions, fits, cfg):
    from .fitting import merge_coplanar_regions
    from .global_measured_profile import recover_global_measured_profile
    regions, fits=recover_global_measured_profile(mesh,regions,fits,cfg)
    from .source_polygon_tangent import recover_polygon_tangent_regions
    regions, fits = recover_polygon_tangent_regions(mesh,regions,fits,cfg)
    regions, fits = _recover_toroidal_fragments(mesh, regions, fits, cfg)
    if cfg.enable_compound_split:
        regions, fits = _recover_dense_measured_ring_profiles(mesh, regions, fits, cfg)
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
    regions, fits = _split_source_plane_outliers(mesh, regions, fits, cfg)
    fits = _prefer_source_supported_chamfer(mesh,regions,fits,cfg)
    if len(mesh.faces)>=5000 and len(regions)>=80:
        regions, fits = _recover_dense_cylindrical_strips(mesh,regions,fits,cfg)
    regions, fits = _recover_ring_supported_cylinders(mesh, regions, fits, cfg)
    regions, fits = _recover_precise_ring_cylinder_fragments(mesh,regions,fits,cfg)
    regions, fits = _recover_anchored_dense_cylinder_fragments(mesh,regions,fits,cfg)
    regions, fits = _recover_precision_coaxial_profiles(mesh,regions,fits,cfg)
    regions, fits = _recover_spherical_fragments(mesh, regions, fits, cfg)
    if cfg.recover_coarse_cylinders:
        regions, fits = _merge_coarse_cylinder_bands(mesh, regions, fits, cfg)
    from .measured_meridian import recover_measured_meridian_fragments
    regions,fits=recover_measured_meridian_fragments(mesh,regions,fits,cfg)
    from .mixed_planar_source import split_dominant_planar_blends
    regions,fits=split_dominant_planar_blends(mesh,regions,fits,cfg)
    from .source_annuli import recover_fragmented_source_annuli
    regions,fits=recover_fragmented_source_annuli(mesh,regions,fits,cfg)
    from .source_cross_bore import recover_cross_bore_source
    regions,fits=recover_cross_bore_source(mesh,regions,fits,cfg)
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



def _recover_dense_measured_ring_profiles(mesh,regions,fits,cfg):
    """Exact dense tangential interfaces before generic compound splitting.

    Require two complete, independently fitted coaxial boundary circles.
    Every original triangle must be assigned to a validated analytic patch.
    This also catches dense thin fillets which carry few percent of area.
    """
    from dataclasses import replace
    from ..core.types import PrimitiveType
    from .measured_meridian import measured_ring
    from .revolution_profile import split_revolution_profile
    from .measured_bend import split_measured_bend
    if cfg.safe_mode or cfg.enable_denoising or len(mesh.faces)<10000:return regions,fits
    parts=[];changed=False
    for r in regions:
        f=fits[r.region_id]
        if (f.ptype not in (PrimitiveType.CYLINDER,PrimitiveType.CONE,PrimitiveType.TORUS,PrimitiveType.SPHERE,PrimitiveType.FREEFORM)
                or not 10000<=len(r.face_indices)<=50000
                or f.max_error<=.001 or len(r.boundary_loops)!=2):
            parts.append((r,f));continue
        rings=[]
        for loop in r.boundary_loops:
            points=mesh.vertices[loop]
            if len(points)<24:continue
            _,_,vt=np.linalg.svd(points-points.mean(axis=0),full_matrices=False)
            ring=measured_ring(points,vt[-1],5e-5)
            if ring is not None:rings.append(ring)
        if len(rings)!=2:
            parts.append((r,f));continue
        a,ax,_=rings[0];b,bx,_=rings[1]
        if abs(float(ax@bx))>=1-1e-9 and np.linalg.norm(np.cross(a-b,ax))<=5e-5:
            split=split_revolution_profile(mesh,r,fits,cfg)
        else:
            split=split_measured_bend(mesh,r,cfg)
        if not split:
            parts.append((r,f));continue
        if not np.array_equal(np.sort(np.concatenate([g.face_indices for g,_ in split])),np.sort(r.face_indices)):
            parts.append((r,f));continue
        changed=True
        parts.extend((g,replace(nf,params=dict(nf.params,source_dense_measured_profile=True))) for g,nf in split)
    if not changed:return regions,fits
    labels=np.full(len(mesh.faces),-1,dtype=np.int64);out=[];out_fits={}
    for i,(r,f) in enumerate(parts):
        rr=replace(r,region_id=i,neighbor_ids=set())
        labels[rr.face_indices]=i;out.append(rr);out_fits[i]=replace(f,region_id=i)
    adj=labels[mesh.face_adjacency]
    for a,b in np.unique(np.sort(adj[(adj[:,0]!=adj[:,1])&(adj>=0).all(axis=1)],axis=1),axis=0):
        out[int(a)].neighbor_ids.add(int(b));out[int(b)].neighbor_ids.add(int(a))
    return out,out_fits


def _prefer_source_supported_chamfer(mesh,regions,fits,cfg):
    """Reject a spherical interpolation of a measured linear meridian.

    Two sampled coaxial rings can exactly fit both a sphere and a cone.
    Use independently measured neighbouring axes or two complete ring
    boundaries, then prefer a cone only when actual source interiors
    provide better residuals and the oriented normals remain consistent.
    """
    from dataclasses import replace
    from ..core.types import PrimitiveType
    from .revolution_profile import _profile,_constrained_fit,_coaxial_boundary_axis
    if cfg.safe_mode or cfg.enable_denoising:return fits
    tol=min(1e-4,float(cfg.rms_threshold_mm)*.002)
    if tol<=1e-7:return fits
    out=dict(fits);rm={r.region_id:r for r in regions}
    anchors=[f for f in fits.values() if f.ptype in (PrimitiveType.CYLINDER,PrimitiveType.CONE) and f.max_error<=tol]
    for r in regions:
        f=fits[r.region_id]
        if f.ptype!=PrimitiveType.SPHERE or not 80<=len(r.face_indices)<=1000:continue
        vi=np.unique(mesh.faces[r.face_indices]);v=mesh.vertices[vi];axes=[]
        boundary=_coaxial_boundary_axis(mesh,r,tol*.5)
        if boundary is not None:axes.append(boundary)
        # Only nearby source-supported axes are meaningful candidates.
        nearby=set(r.neighbor_ids)
        for j in r.neighbor_ids:
            if j in rm:nearby.update(rm[j].neighbor_ids)
        for g in anchors:
            if g.region_id not in nearby:continue
            a=np.asarray(g.params['axis'],float);o=np.asarray(g.params['origin'],float)
            if any(abs(a@b)>1-1e-9 and np.linalg.norm(np.cross(o-p,b))<=tol for b,p in axes):continue
            axes.append((a,o))
        if not axes:continue
        tri=mesh.vertices[mesh.faces[r.face_indices]]
        samples=np.vstack((tri.mean(1),.5*(tri[:,0]+tri[:,1]),.5*(tri[:,1]+tri[:,2]),.5*(tri[:,2]+tri[:,0])))
        olderr=np.abs(np.linalg.norm(samples-f.params['center'],axis=1)-f.params['radius'])
        oldrms=float(np.sqrt(np.mean(olderr**2)))
        best=None
        for a,o in axes[:12]:
            q,_=_profile(v,a,o);c=q.mean(0);_,_,vt=np.linalg.svd(q-c,full_matrices=False);n=vt[-1];h=np.r_[n,n@c]
            if np.max(np.abs(q@n-h[2]))>tol:continue
            trial=_constrained_fit(mesh,r.face_indices,a,o,"line",h,tol)
            if trial is None or trial.ptype!=PrimitiveType.CONE or trial.max_error>tol:continue
            p=trial.params;qq,_=_profile(samples,p['axis'],p['origin']);alpha=p['half_angle']
            err=np.abs((qq[:,1]-p['ref_radius']-qq[:,0]*np.tan(alpha))*np.cos(alpha))
            rms=float(np.sqrt(np.mean(err**2)))
            if (rms>.95*oldrms or err.max()>.95*olderr.max() or err.max()>float(cfg.rms_threshold_mm)
                    or trial.params.get('normal_rms_deg',99)>f.params.get('normal_rms_deg',99)+.5):continue
            if best is None or rms<best[0]:best=(rms,trial)
        if best is not None:
            out[r.region_id]=replace(best[1],region_id=r.region_id,params=dict(best[1].params,source_linear_chamfer=True))
    return out


def _split_source_plane_outliers(mesh, regions, fits, cfg):
    """Keep a measured plane without projecting attached non-planar faces.

    Robust fitting can correctly identify a dominant flange plane despite
    an erroneously grown bore/chamfer triangle. A single rejected vertex
    must not force the entire flange into triangular reference geometry.
    Split via *source* adjacency, retain and refit every outlier component.
    """
    from dataclasses import replace
    from collections import deque
    from ..core.types import PrimitiveType
    from .fitting import fit_region_primitive
    from .revolution_profile import _region

    if cfg.enable_denoising or getattr(mesh,"preprocess_report",{}).get("geometry_repair_applied"):
        return regions,fits
    tol=float(cfg.rms_threshold_mm)
    if tol<=0:return regions,fits
    candidates=[]
    for r in regions:
        f=fits[r.region_id]
        if f.ptype!=PrimitiveType.PLANE or len(r.face_indices)<8 or f.max_error<=tol:continue
        p=np.asarray(mesh.vertices[mesh.faces[r.face_indices]],float); o=np.asarray(f.params["origin"]);n=np.asarray(f.params["normal"]);n=n/np.linalg.norm(n)
        d=np.max(np.abs((p-o)@n),axis=1)
        normal=np.abs(mesh.face_normals[r.face_indices]@n)
        good=(d<=tol*.5)&(normal>=.995)
        areas=mesh.face_areas[r.face_indices]
        if not np.any(~good) or np.count_nonzero(good)<4:continue
        if float(areas[good].sum())<.70*float(areas.sum()):continue
        candidates.append((r,f,good))
    if not candidates:return regions,fits
    # Build only the boundary adjacency for the regions which need a split.
    # Global adjacency is traversed once, not once per plane.
    candidate_map={r.region_id:(r,f,good) for r,f,good in candidates}
    affected={int(i):r.region_id for r,_,_ in candidates for i in r.face_indices}
    graph={i:[] for i in affected}
    for a,b in np.asarray(mesh.face_adjacency,int):
        a=int(a);b=int(b)
        if a in affected and b in affected and affected[a]==affected[b]:
            graph[a].append(b);graph[b].append(a)
    staged=[]
    for r in regions:
        f=fits[r.region_id]
        if r.region_id not in candidate_map:
            staged.append((r,f));continue
        _,_,good=candidate_map[r.region_id]
        parts=[]
        for mask in (good,~good):
            remaining=set(map(int,r.face_indices[mask]))
            while remaining:
                seed=min(remaining);remaining.remove(seed);q=deque([seed]);component=[seed]
                while q:
                    u=q.popleft()
                    for v in graph.get(u,()):
                        if v in remaining:
                            remaining.remove(v);component.append(v);q.append(v)
                ids=np.asarray(sorted(component),dtype=np.int64)
                rg=_region(mesh,ids)
                ft=fit_region_primitive(mesh,rg,cfg)
                if cfg.enable_freeform_fallback and ft.rms_error>tol*1.5:
                    ft.ptype=PrimitiveType.FREEFORM
                parts.append((rg,ft))
        # Verify exact partition before accepting the recovery.
        ff=np.concatenate([rr.face_indices for rr,_ in parts])
        if len(ff)!=len(r.face_indices) or not np.array_equal(np.sort(ff),np.sort(r.face_indices)):
            staged.append((r,f));continue
        staged.extend(parts)
    out=[];out_fits={};labels=np.full(len(mesh.faces),-1,np.int64)
    for rid,(r,f) in enumerate(staged):
        rr=replace(r,region_id=rid,neighbor_ids=set())
        if np.any(labels[rr.face_indices]!=-1):raise ValueError("source plane split overlap")
        labels[rr.face_indices]=rid;out.append(rr);out_fits[rid]=replace(f,region_id=rid)
    if np.any(labels<0):raise ValueError("source plane split omitted triangles")
    for a,b in np.asarray(mesh.face_adjacency,int):
        i,j=int(labels[a]),int(labels[b])
        if i!=j:out[i].neighbor_ids.add(j);out[j].neighbor_ids.add(i)
    return out,out_fits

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
    if len(mesh.faces)<5000:return regions,fits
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



def _recover_anchored_dense_cylinder_fragments(mesh,regions,fits,cfg):
    """Recover measured dense bore/wall fragments with ill-conditioned small fits.

    Thin strips may fit a wildly different cylinder with tiny algebraic RMS.
    Only a broad, already measured dense-strip cylinder is a support anchor.
    Reclassify connected source triangles using actual vertices, normals,
    and chord interiors, never the unreliable small-cylinder parameters.
    Genuine flat ledges and disjoint or ambiguous supports are preserved.
    """
    from dataclasses import replace
    from ..core.types import PrimitiveType,PrimitiveFit
    from .revolution_profile import _region
    from .complex_topology import _connected_components_in_subset
    from .fitting import _orthonormal_basis
    if len(mesh.faces)<10000 or cfg.safe_mode or cfg.enable_denoising:
        return regions,fits
    tol=min(.0003,float(cfg.rms_threshold_mm)*.006)
    if tol<=0:return regions,fits
    rm={r.region_id:r for r in regions}
    def radial(points,o,ax):
        d=points-o
        return d-(d@ax)[...,None]*ax
    def same(p,q):
        a=np.asarray(p["axis"]);b=np.asarray(q["axis"])
        return (abs(float(a@b))>1.-1e-8 and
            abs(float(p["radius"])-float(q["radius"]))<=tol and
            np.linalg.norm(np.cross(np.asarray(p["origin"])-np.asarray(q["origin"]),a))<=tol and
            bool(p["outward"])==bool(q["outward"]))
    anchors=[]
    for r in sorted(regions,key=lambda g:-g.area):
        f=fits[r.region_id];p=f.params
        if (f.ptype!=PrimitiveType.CYLINDER or not p.get("source_dense_strips")
                or len(r.face_indices)<40 or f.max_error>tol or p["radius"]<.02):
            continue
        ax=np.asarray(p["axis"]);o=np.asarray(p["origin"]);u,v=_orthonormal_basis(ax)
        xy=radial(mesh.vertices[np.unique(mesh.faces[r.face_indices])],o,ax)
        ang=np.sort(np.mod(np.arctan2(xy@v,xy@u),2*np.pi))
        if 2*np.pi-max(np.diff(np.r_[ang,ang[0]+2*np.pi]))<np.deg2rad(60):continue
        if not any(same(p,fits[i].params) for i in anchors):anchors.append(r.region_id)
    if not anchors:return regions,fits
    # The sparse candidates are bounded. Same-support broad patches can
    # also join, but only through real source adjacency.
    support={}
    for i in anchors:
        p=fits[i].params;o=np.asarray(p["origin"]);ax=np.asarray(p["axis"]);R=float(p["radius"])
        eligible=set();unstable=set()
        for r in regions:
            f=fits[r.region_id];rid=r.region_id
            if f.ptype not in (PrimitiveType.PLANE,PrimitiveType.CYLINDER):continue
            equivalent=f.ptype==PrimitiveType.CYLINDER and same(p,f.params)
            if not equivalent and len(r.face_indices)>180:continue
            if f.ptype==PrimitiveType.PLANE and f.max_error<=max(5e-6,tol*.03):continue
            t=mesh.vertices[mesh.faces[r.face_indices]]
            e=float(np.max(np.abs(np.linalg.norm(radial(t,o,ax),axis=2)-R)))
            if e>tol:continue
            # A true plane remains preferable when its measured residual
            # is at least as good as the independent cylinder witness.
            if f.ptype==PrimitiveType.PLANE and f.max_error<=max(5e-6,2*e):continue
            c=t.mean(axis=1);cr=radial(c,o,ax);rr=np.linalg.norm(cr,axis=1)
            d=np.einsum("ij,ij->i",mesh.face_normals[r.face_indices],cr/np.maximum(rr,1e-12)[:,None])
            if not p["outward"]:d=-d
            if np.min(d)<.995:continue
            witnesses=np.stack((c,(t[:,0]+t[:,1])*.5,(t[:,1]+t[:,2])*.5,(t[:,2]+t[:,0])*.5),axis=1)
            if np.max(np.abs(np.linalg.norm(radial(witnesses,o,ax),axis=2)-R))>min(.005,R*.02,float(cfg.rms_threshold_mm)*.25):continue
            eligible.add(rid)
            if f.ptype==PrimitiveType.CYLINDER and not equivalent:
                unstable.add(rid)
        if unstable:support[i]=(eligible,unstable)
    if not support:return regions,fits
    # Reject ambiguous non-equivalent supports, then recover only actual
    # connected source components containing a broad anchor and an
    # independently demonstrated ill-conditioned curved fragment.
    assignments={}
    for i,(eligible,_) in support.items():
        for j in eligible:assignments.setdefault(j,[]).append(i)
    replacements={};used=set()
    for i,(eligible,unstable) in support.items():
        p=fits[i].params
        keep={j for j in eligible if j not in used and all(same(p,fits[k].params) for k in assignments[j])}
        if i not in keep:continue
        remaining=set(keep)
        while remaining:
            seed=min(remaining);remaining.remove(seed);g={seed};pending=[seed]
            while pending:
                for n in rm[pending.pop()].neighbor_ids:
                    if n in remaining:remaining.remove(n);g.add(n);pending.append(n)
            if not g&unstable or not any(fits[j].params.get("source_dense_strips") and
                fits[j].ptype==PrimitiveType.CYLINDER and same(p,fits[j].params) for j in g):
                continue
            ids=np.sort(np.concatenate([rm[j].face_indices for j in g]))
            comp=list(_connected_components_in_subset(mesh,ids))
            if len(comp)!=1 or len(comp[0])!=len(ids):continue
            rr=_region(mesh,ids)
            if not rr.boundary_loops:continue
            ax=np.asarray(p["axis"]);o=np.asarray(p["origin"])
            radii=np.linalg.norm(radial(mesh.vertices[np.unique(mesh.faces[ids])],o,ax),axis=1)
            R=float(np.median(radii));err=np.abs(radii-R)
            if err.max()>tol:continue
            prm=dict(p,radius=R,source_anchored_cylinder_fragments=len(g)-1)
            fit=PrimitiveFit(-1,PrimitiveType.CYLINDER,prm,float(np.sqrt(np.mean(err*err))),float(err.max()),1.)
            replacements[min(g)]=(rr,fit);used.update(g)
    if not replacements:return regions,fits
    staged=[replacements[r.region_id] if r.region_id in replacements else (r,fits[r.region_id])
            for r in regions if r.region_id in replacements or r.region_id not in used]
    labels=np.full(len(mesh.faces),-1,dtype=np.int64);out=[];out_fits={}
    for rid,(r,f) in enumerate(staged):
        rr=replace(r,region_id=rid,neighbor_ids=set());labels[rr.face_indices]=rid
        out.append(rr);out_fits[rid]=replace(f,region_id=rid)
    adj=labels[mesh.face_adjacency];bound=adj[(adj[:,0]!=adj[:,1])&(adj>=0).all(axis=1)]
    for a,b in np.unique(np.sort(bound,axis=1),axis=0):
        out[int(a)].neighbor_ids.add(int(b));out[int(b)].neighbor_ids.add(int(a))
    return out,out_fits



def _recover_precision_coaxial_profiles(mesh,regions,fits,cfg):
    """Topology needs a more precise source support than global fitting RMS.

    At the interface of two measured coaxial surfaces, a single loose cone,
    torus or sphere fit may meet .05 mm yet create hundreds of unsewable
    edges. Use independent precise axes and exact meridian line/arc
    partitions; every original triangle is covered. Already precise
    untouched profiles are not repartitioned.
    """
    from dataclasses import replace
    from ..core.types import PrimitiveType
    from .revolution_profile import (_region,_axis_candidates,_profile,
                                    _constrained_fit,split_revolution_profile)
    from .complex_topology import _connected_components_in_subset
    if (len(mesh.faces)<10000 or mesh.bbox_diag>100. or cfg.safe_mode
            or cfg.enable_denoising):return regions,fits
    tol=max(.0001,min(.0004,float(cfg.rms_threshold_mm)*.004))
    allowable=(PrimitiveType.CYLINDER,PrimitiveType.CONE,PrimitiveType.TORUS,PrimitiveType.SPHERE)
    def rebuild(parts):
        labels=np.full(len(mesh.faces),-1,dtype=np.int64);out=[];out_fits={}
        for rid,(r,f) in enumerate(parts):
            rr=replace(r,region_id=rid,neighbor_ids=set());labels[rr.face_indices]=rid
            out.append(rr);out_fits[rid]=replace(f,region_id=rid)
        adj=labels[mesh.face_adjacency]
        for a,b in np.unique(np.sort(adj[(adj[:,0]!=adj[:,1])&(adj>=0).all(axis=1)],axis=1),axis=0):
            out[int(a)].neighbor_ids.add(int(b));out[int(b)].neighbor_ids.add(int(a))
        return out,out_fits
    parts=[];changed=False
    for r in regions:
        f=fits[r.region_id]
        if (f.ptype not in allowable or not 300<=len(r.face_indices)<=40000
                or f.max_error<=max(.0005,2.5*tol)):
            parts.append((r,f));continue
        # This routine already has compact-profile, independent-axis,
        # source-adjacency, full-partition and precise residual gates.
        split=split_revolution_profile(mesh,r,fits,cfg)
        if split is None:
            # A whole near-tangent segment can be fitted to the wrong
            # primitive (e.g. a sphere in place of a ring-torus fillet).
            # Refit its entire observed meridian, with both line and arc
            # hypotheses, and only keep a substantially more precise fit.
            best=None
            for ax,o in _axis_candidates(mesh,r,fits,cfg):
                q,_=_profile(mesh.vertices[np.unique(mesh.faces[r.face_indices])],ax,o)
                c=q.mean(axis=0)
                _,_,vt=np.linalg.svd(q-c,full_matrices=False);n=vt[-1]
                choices=[("line",np.r_[n,n@c])]
                # Center before algebraic circle fitting for conditioning.
                qq=q-c;A=np.c_[2*qq,np.ones(len(qq))];b=np.einsum("ij,ij->i",qq,qq)
                try:
                    sol=np.linalg.lstsq(A,b,rcond=None)[0];radius2=sol[2]+sol[:2]@sol[:2]
                    if radius2>0. and np.isfinite(radius2):
                        choices.append(("circle",np.r_[c+sol[:2],np.sqrt(radius2)]))
                except np.linalg.LinAlgError:pass
                for kind,h in choices:
                    try:trial=_constrained_fit(mesh,r.face_indices,ax,o,kind,h,tol)
                    except Exception:continue
                    if (trial is not None and trial.ptype in allowable and trial.max_error<=tol*2
                            and trial.rms_error<f.rms_error*.1
                            and (best is None or trial.rms_error<best.rms_error)):
                        best=trial
            if best is not None:split=[(r,best)]
        if not split:
            parts.append((r,f));continue
        candidate_ids=np.sort(np.concatenate([g.face_indices for g,_ in split]))
        if not np.array_equal(candidate_ids,np.sort(r.face_indices)):
            parts.append((r,f));continue
        changed=True
        for g,nf in split:
            parts.append((g,replace(nf,params=dict(nf.params,source_precision_profile_recovered=True))))
    if not changed:return regions,fits
    regions,fits=rebuild(parts);rm={r.region_id:r for r in regions}
    # Merge same actual source support after exact partition. This is
    # necessary when one physical cone/torus was previously split into
    # multiple neighbouring segmentation fragments.
    used=set();replacement={}
    for r in sorted(regions,key=lambda g:-g.area):
        rid=r.region_id;f=fits[rid];p=f.params
        if rid in used or f.ptype not in (PrimitiveType.CONE,PrimitiveType.TORUS) or f.max_error>tol*2:
            continue
        ax=np.asarray(p["axis"],float)
        if f.ptype==PrimitiveType.CONE:
            o=np.asarray(p["origin"],float);slope=float(np.tan(p["half_angle"]))
            n=np.array([-slope,1.]);n/=np.linalg.norm(n)
            h=np.r_[n,n[1]*float(p["ref_radius"])];kind="line"
        else:
            o=np.asarray(p["center"],float);h=np.r_[0.,p["major_radius"],p["minor_radius"]];kind="circle"
        def source_supported(other):
            of=fits[other]
            plane_strip=of.ptype==PrimitiveType.PLANE
            if of.ptype not in allowable and not plane_strip:return False
            ids=rm[other].face_indices
            if plane_strip and len(ids)>64:return False
            t=mesh.vertices[mesh.faces[ids]]
            q,_=_profile(t.reshape(-1,3),ax,o)
            dist=(np.abs(q@h[:2]-h[2]) if kind=="line" else np.abs(np.linalg.norm(q-h[:2],axis=1)-h[2]))
            if dist.max()>(min(1e-5,tol*.05) if plane_strip else tol*2):return False
            if plane_strip:
                # A narrow original facet strip can be exactly planar
                # even though all its vertices belong to a cone. Require
                # independent source support, bounded chord and normal;
                # exact planar strips must be surrounded by a single
                # analytic region and occupy at most three meridians.
                if of.max_error<=1e-5:
                    if not rm[other].neighbor_ids or not rm[other].neighbor_ids<=group:return False
                    from .fitting import _orthonormal_basis
                    u,v=_orthonormal_basis(ax)
                    rel=t.reshape(-1,3)-o
                    a=np.sort(np.mod(np.arctan2(rel@v,rel@u),2*np.pi))
                    gaps=np.diff(np.r_[a,a[0]+2*np.pi]);cut=int(np.argmax(gaps))
                    width=2*np.pi-gaps[cut]
                    if width>.12 or np.count_nonzero(gaps>5e-5)>3:return False
                elif of.max_error<=max(2*float(dist.max()),1e-5):
                    return False
            cq,rad=_profile(mesh.face_centroids[ids],ax,o)
            rd=rad/np.maximum(cq[:,1,None],1e-12)
            if kind=="line":pred=n[1]*rd+n[0]*ax
            else:pred=(cq[:,0]-h[0])[:,None]*ax+(cq[:,1]-h[1])[:,None]*rd
            pred/=np.maximum(np.linalg.norm(pred,axis=1)[:,None],1e-12)
            dots=np.einsum("ij,ij->i",mesh.face_normals[ids],pred)
            if not p.get("outward",True):dots=-dots
            if np.min(dots)<(.995 if plane_strip else .94):return False
            # Chord interiors remain bounded by actual requested tolerance;
            # no adjacent planar trim or unrelated material is swallowed.
            qmid,_=_profile(t.mean(axis=1),ax,o)
            mid=(np.abs(qmid@h[:2]-h[2]) if kind=="line" else np.abs(np.linalg.norm(qmid-h[:2],axis=1)-h[2]))
            return mid.max()<=min(.005,float(cfg.rms_threshold_mm)*.25)
        group={rid};pending=[rid];seen={rid}
        while pending:
            for nb in rm[pending.pop()].neighbor_ids:
                if nb in seen or nb in used:continue
                seen.add(nb)
                if source_supported(nb):group.add(nb);pending.append(nb)
        # A planar chord strip may initially border several pieces of
        # the same cone. Once those pieces have been joined, reconsider
        # that enclosed strip against the now-complete source support.
        for nb in sorted({n for i in group for n in rm[i].neighbor_ids}-group-used):
            if fits[nb].ptype==PrimitiveType.PLANE and source_supported(nb):
                group.add(nb)
        if len(group)<2 or not any(fits[i].params.get("source_precision_profile_recovered") for i in group):
            continue
        ids=np.sort(np.concatenate([rm[i].face_indices for i in group]))
        comp=list(_connected_components_in_subset(mesh,ids))
        if len(comp)!=1 or len(comp[0])!=len(ids):continue
        try:trial=_constrained_fit(mesh,ids,ax,o,kind,h,tol)
        except Exception:continue
        if trial is None or trial.ptype!=f.ptype or trial.max_error>tol*2:continue
        g=_region(mesh,ids)
        if not g.boundary_loops:continue
        trial=replace(trial,params=dict(trial.params,source_precision_profile_recovered=True,
                                       source_profile_fragments=len(group)-1))
        replacement[min(group)]=(g,trial);used.update(group)
    if not replacement:return regions,fits
    return rebuild([replacement[r.region_id] if r.region_id in replacement else (r,fits[r.region_id])
                    for r in regions if r.region_id in replacement or r.region_id not in used])
