"""Bounded source-measured freeform reconstruction for dense closed CAD meshes."""
from __future__ import annotations

import time
import numpy as np


def _connected_components(edges, count):
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    graph=coo_matrix((np.ones(len(edges),np.uint8),(edges[:,0],edges[:,1])),shape=(count,count))
    return connected_components(graph,directed=False)


def _planar_source_spec(vertices, triangles, *, tolerance_mm):
    """Exact plane and original winding, including genuine source holes."""
    from shapely.geometry import Polygon
    from OCP.Geom import Geom_Plane
    from OCP.gp import gp_Ax3,gp_Pnt,gp_Dir
    from .organic_surface import _trace_patch_boundary_loops
    p=vertices[triangles];q=vertices[np.unique(triangles)]
    crosses=np.cross(p[:,1]-p[:,0],p[:,2]-p[:,0]);norm=np.linalg.norm(crosses,axis=1)
    if np.any(norm<=1e-12):return None
    normal=crosses.sum(0);length=np.linalg.norm(normal)
    if length<1e-12:return None
    normal/=length
    center=q.mean(0)
    if np.max(np.abs((q-center)@normal))>min(1e-4,tolerance_mm*.01):return None
    if np.min(crosses@normal/norm)<1-1e-5:return None
    k=np.eye(3)[np.argmin(np.abs(normal))];u=np.cross(k,normal);u/=np.linalg.norm(u)
    v=np.cross(normal,u);basis=np.column_stack((u,v))
    loops=_trace_patch_boundary_loops(triangles)
    if not loops:return None
    xy=[(vertices[np.asarray(loop)]-center)@basis for loop in loops]
    signed=np.array([.5*np.sum(a[:,0]*np.roll(a[:,1],-1)-a[:,1]*np.roll(a[:,0],-1)) for a in xy])
    outer=np.flatnonzero(signed>0)
    if len(outer)!=1 or np.any(np.abs(signed)<1e-10):return None
    order=[int(outer[0])]+[i for i in range(len(loops)) if i!=outer[0]]
    poly=Polygon(xy[order[0]],holes=[xy[i] for i in order[1:]])
    if not poly.is_valid or abs(poly.area-.5*norm.sum())>max(1e-5,poly.area*1e-6):return None
    surface=Geom_Plane(gp_Ax3(gp_Pnt(*center),gp_Dir(*normal),gp_Dir(*u)))
    return surface,[(np.asarray(loops[i]),xy[i]) for i in order]


def _split_normal_connected(mesh, ix):
    """Split by measured normal variation, keeping actual mesh adjacency."""
    p=mesh.vertices[mesh.faces[ix]].mean(1);p-=p.mean(0)
    n=mesh.face_normals[ix];n=n-n.mean(0)
    axis=np.linalg.svd(p.T@n)[0][:,0]
    value=p@axis;side=value>np.median(value)
    inverse=np.full(len(mesh.faces),-1,np.int64);inverse[ix]=np.arange(len(ix))
    a=inverse[mesh.face_adjacency];a=a[(a>=0).all(1)]
    a=a[side[a[:,0]]==side[a[:,1]]]
    count,labels=_connected_components(a,len(ix))
    return [ix[labels==j] for j in range(count)]


def build_dense_measured_source_body(mesh,cfg, *, max_seconds=270., stage_callback=None):
    """Return a native source-covered solid candidate, or decline intact.

    This route is deliberately limited to dense, positively oriented, single
    source volumes. A bounded, explicitly counted original facet residual
    is allowed only as a reference, never promoted to native A/B.
    The caller must export and independently audit before selecting the result.
    """
    from .organic_surface import _fit_source_heightfield_patch,_try_share_source_chart_edges
    from .source_ruled_profile import measured_ruled_strip_spec
    from .source_ruled_unpaired import measured_unpaired_ruled_spec
    from .source_smooth_strip_partition import measured_smooth_strip_partition
    from .feature_surfaces import _pack_connected_reference_patches
    from ..export.step_audit import audit_shape,mesh_source_metrics
    from ..core.occ_compat import as_shell
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeSolid
    from OCP.BRepLib import BRepLib

    import os
    def reject(reason,*details):
        if os.environ.get("MESH2STEP_DENSE_DEBUG"):print("DENSE_SOURCE_REJECT",reason,*details,file=__import__("sys").stderr,flush=True)
        return None
    nv=len(mesh.faces);tol=float(cfg.rms_threshold_mm)
    if not 100000<=nv<=500000 or not cfg.enable_freeform_fallback or cfg.safe_mode or tol<=0:
        return None
    if not getattr(mesh,"is_watertight",False) or (getattr(mesh,"preprocess_report",None) or {}).get("geometry_repair_applied"):
        return None
    if cfg.step_export_style!="single_solid":return None
    source=mesh_source_metrics(mesh.vertices,mesh.faces)
    if not source["is_volume"] or source["components"]!=1:return None
    # Measured sharp discontinuities define true source component patches.
    e=mesh.face_adjacency[mesh.face_adjacency_angles<=np.deg2rad(3.)]
    count,labels=_connected_components(e,nv)
    if not 4<=count<=96:return None
    counts=np.bincount(labels)
    if max(counts)<5000:return None
    deadline=time.monotonic()+max_seconds
    trials=0
    import hashlib
    proof_records={}
    def source_key(ix):
        return hashlib.sha256(np.sort(np.asarray(ix,dtype="<i8")).tobytes()).hexdigest()
    exact_residual=[]
    alternate_groups=set()
    source_area=float(mesh.face_areas.sum())
    def fallback(ix):
        # Explicit last-resort original triangles. No model can silently
        # become a native A/B result when any such facets are retained.
        if len(exact_residual)+len(ix)>3500:return reject("facet count",len(exact_residual),len(ix))
        exact_residual.extend(map(int,ix))
        if float(mesh.face_areas[exact_residual].sum())>source_area*.05:return reject("facet area",float(mesh.face_areas[exact_residual].sum())/source_area)
        return []
    def fit(ix,depth=0):
        nonlocal trials
        trials+=1
        if time.monotonic()>=deadline or trials>160 or depth>7:return fallback(ix)
        t=mesh.faces[ix]
        plane=_planar_source_spec(mesh.vertices,t,tolerance_mm=tol)
        if plane is not None:
            # An initial true planar region is accepted, including real
            # triangular ends. A triangle leaf created during recursive
            # smooth splitting would be a faceted reference, not recovery.
            return [(ix,plane,False)] if not depth or len(ix)>1 else fallback(ix)
        original_group=int(labels[ix[0]])
        ruled=None
        if original_group not in alternate_groups:
            ruled=measured_ruled_strip_spec(mesh.vertices,t,tol)
            if ruled is None:ruled=measured_unpaired_ruled_spec(mesh.vertices,t,tol)
        if ruled is not None:return [(ix,ruled,True)]
        if len(ix)>5000 and depth==0 and original_group not in alternate_groups:
            strip=measured_smooth_strip_partition(mesh.vertices,t,tol*.7)
            if strip is not None:
                found,rem=strip;items=[(ix[i],spec,True) for i,spec in found]
                if len(rem):
                    rest=fit(ix[rem],depth+1)
                    if rest is None:return None
                    items+=rest
                return items
        normals=mesh.face_normals[ix]
        if len(ix)>=12 and (depth or len(ix)<5000 or np.min(normals@normals.mean(0))>.9):
            # Chart orientation changes numerical support, not the source
            # geometry. Keep the stricter candidate first, with bounded
            # alternatives for difficult source subsets.
            options=[(tol*.5,None)]
            if depth:options = [(tol*.7,int(np.argmax(np.abs(normals.mean(0))))),(tol*.5,None),(tol*.7,-1)]
            for local_tol,ax in options:
                if time.monotonic()>=deadline:return None
                local_proofs=[]
                q=_fit_source_heightfield_patch(t,mesh.vertices,local_tol,
                            grid_n=60,with_source_trim=True,multi_trim=True,dense=True,axis_index=ax,proof_records=local_proofs)
                if q is not None and q[1] is not None:
                    if local_proofs:
                        proof_records[source_key(ix)]=local_proofs[0]
                    return [(ix,q[1],False)]
        if depth>=7 or len(ix)<100:return fallback(ix)
        parts=_split_normal_connected(mesh,ix)
        if not 2<=len(parts)<=20:return fallback(ix)
        recovered=[]
        for p in parts:
            r=fit(p,depth+1)
            if r is None:return None
            recovered.extend(r)
        return recovered
    recovered=[]
    for j in np.argsort(counts)[::-1]:
        start=time.monotonic()
        r=fit(np.flatnonzero(labels==j))
        if stage_callback is not None:
            stage_callback(f"dense_source_patch_{int(j)}_{int(counts[j])}tri",time.monotonic()-start)
        if r is None:return reject("group failed",int(j),len(exact_residual))
        recovered.extend(r)
        if len(recovered)>160:return None
    # A shared-edge operation may invalidate a local source-supported
    # trim even though it was valid alone. Retry only its own source
    # region with a different native chart, not the already solved body.
    for attempt in range(3):
        if not recovered or not np.array_equal(np.sort(np.concatenate([i for i,_,_ in recovered]+[np.asarray(exact_residual,dtype=np.int64)])),np.arange(nv)):return None
        shared=_try_share_source_chart_edges([spec for _,spec,_ in recovered],
                  mesh.faces[np.asarray(exact_residual,dtype=np.int64)],mesh.vertices,tol*.7)
        if shared is None:return reject("indexed shared edges",len(recovered),len(exact_residual))
        faces,q=shared
        if not q["brep_valid"] or q["free_edges"] or q["nonmanifold_edges"] or q["num_faces"]!=len(recovered)+len(exact_residual):return reject("shared audit",q)
        from ..geometry.brep_sampling import sampled_patch_matches_source
        bad=set()
        for face,(ix,_,check) in zip(faces,recovered):
            if check and not sampled_patch_matches_source([face],mesh.vertices,mesh.faces[ix],tol,sample_count=96):
                bad.add(int(labels[ix[0]]))
        if not bad:break
        if attempt==2 or bad&alternate_groups:return reject("local source audit retry",bad)
        if os.environ.get("MESH2STEP_DENSE_DEBUG"):print("DENSE_SOURCE_LOCAL_RETRY",bad,file=__import__("sys").stderr,flush=True)
        alternate_groups.update(bad)
        recovered=[entry for entry in recovered if int(labels[entry[0][0]]) not in bad]
        exact_residual[:]=[i for i in exact_residual if int(labels[i]) not in bad]
        deadline=max(deadline,time.monotonic()+75.)
        for j in sorted(bad):
            replacement=fit(np.flatnonzero(labels==j))
            if replacement is None:return reject("alternate local source group",j)
            recovered.extend(replacement)
    else:return None
    parts=_pack_connected_reference_patches(faces)
    if len(parts)!=1:return reject("not one shell",len(parts))
    solid=BRepBuilderAPI_MakeSolid(as_shell(parts[0])).Solid()
    BRepLib.OrientClosedSolid_s(solid)
    qa=audit_shape(solid)
    if not qa["is_solid"] or not qa["brep_valid"] or qa["num_solids"]!=1 or qa["num_faces"]!=len(recovered)+len(exact_residual):return reject("solid audit",qa)
    if np.max(np.abs(np.asarray(qa["bbox_mm"])-np.r_[mesh.vertices.min(0),mesh.vertices.max(0)]))>tol:return None
    if abs(qa["volume_mm3"]-source["volume_mm3"])/source["volume_mm3"]>.01:return None
    if os.environ.get("MESH2STEP_DENSE_DEBUG"):print("DENSE_SOURCE_CANDIDATE",len(recovered),len(exact_residual),file=__import__("sys").stderr,flush=True)
    return solid,{"source_triangles":nv,"source_triangle_coverage":nv,"source_sharp_regions":count,
                 "native_faces":len(recovered)+len(exact_residual),"native_shared_edges":qa["num_edges"],
                 "native_region_faces":len(recovered),"faceted_source_triangles":len(exact_residual),
                 "faceted_source_area_ratio":float(mesh.face_areas[exact_residual].sum()/source_area),"candidate_fit_trials":trials,"continuous_height_proofs":[proof_records[source_key(ix)] for ix,_,_ in recovered if source_key(ix) in proof_records],
                 "pre_export":qa}
