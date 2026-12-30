"""Bounded projected-extrusion and exact planar mixed source reference.

This deliberately does not claim complete reverse engineering. The
remaining measured source facets are kept exact, including their shared
source-indexed edges. A caller must independently read the actual STEP.
"""
from __future__ import annotations
import numpy as np


def build_projected_source_reference(mesh,tolerance_mm,*,debug=False):
    from .source_planar_reference import _planar_source_groups
    from .dense_source_body import _planar_source_spec
    from .source_measured_extrusion import recover_projected_extrusion_charts
    from .organic_surface import _try_share_source_chart_edges
    from .feature_surfaces import _pack_connected_reference_patches
    from ..export.step_audit import audit_shape,mesh_source_metrics
    from ..core.occ_compat import as_shell
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeSolid
    from OCP.BRepLib import BRepLib
    n=len(mesh.faces);v=mesh.vertices;t=mesh.faces
    def reject(*a):
        if debug:print('PROJECTED_REFERENCE_REJECT',*a,flush=True)
        return None
    if not 10000<=n<=25000 or not getattr(mesh,'is_watertight',False):return None
    if (getattr(mesh,'preprocess_report',None) or {}).get('geometry_repair_applied'):return None
    source=mesh_source_metrics(v,t)
    if not source['is_volume'] or source['components']!=1:return None
    # Preserve broad measured exact planes, instead of replacing them by
    # an unnecessarily complex spline. Candidate search is based on
    # actual original adjacency and projected trim, not fitted region IDs.
    groups=_planar_source_groups(v,t,1e-5)
    eligible=np.ones(n,bool)
    for g in groups:
        if len(g)>6:eligible[g]=False
    projected,left,proofs=recover_projected_extrusion_charts(mesh,np.flatnonzero(eligible),tolerance_mm,debug=debug,
                                          max_attempts=480,require_measured_curvature=True)
    if not projected:return reject("no measured source projected charts")
    claimed=np.concatenate([g for g,_ in projected])
    area=float(mesh.face_areas[claimed].sum()/mesh.face_areas.sum())
    if len(claimed)<500 or area<.035:return reject("insufficient meaningful projected support",len(claimed),area)
    remaining_mask=np.ones(n,bool);remaining_mask[claimed]=False
    remaining=np.flatnonzero(remaining_mask)
    # Exact coplanar groups are still source-reference coverage. Count
    # them separately from the actual recovered nonplanar surfaces.
    plane_groups=_planar_source_groups(v,t[remaining],1e-5)
    if len(projected)+len(plane_groups)>.93*n:return reject("insufficient compactness lower bound")
    planar=[];exact=[]
    for group in plane_groups:
        ix=remaining[np.asarray(group)]
        if len(ix)>1:
            spec=_planar_source_spec(v,t[ix],tolerance_mm=tolerance_mm)
            if spec is not None:
                planar.append((ix,spec));continue
        exact.extend(map(int,ix))
    specs=projected+planar;exact=np.asarray(exact,np.int64)
    if not np.array_equal(np.sort(np.concatenate([g for g,_ in specs]+[exact])),np.arange(n)):return reject("source coverage")
    # Prefer this mixed alternate only when it is more compact even
    # than the exact planar-group theoretical lower bound. Do not
    # replace a potentially smaller, faithful planar rescue.
    if len(specs)+len(exact)>.93*n or len(specs)+len(exact)>=.99*len(groups):
        return reject("insufficient compactness",len(specs)+len(exact),len(groups))
    if debug:print("PROJECTED_REFERENCE_BUILD",n,len(projected),len(claimed),area,len(planar),len(exact),flush=True)
    shared=_try_share_source_chart_edges([s for _,s in specs],t[exact],v,tolerance_mm)
    if shared is None:return reject("native shared edge check")
    faces,qa=shared
    if not qa['brep_valid'] or qa['free_edges'] or qa['invalid_faces'] or qa['nonmanifold_edges']:return reject("shell audit",qa)
    shells=_pack_connected_reference_patches(faces)
    if len(shells)!=1:return reject("source component identity",len(shells))
    solid=BRepBuilderAPI_MakeSolid(as_shell(shells[0])).Solid()
    if not BRepLib.OrientClosedSolid_s(solid):return reject("solid orientation")
    a=audit_shape(solid)
    if not a['brep_valid'] or not a['is_solid'] or a['num_solids']!=1 or a['free_edges'] or a['invalid_faces'] or a['num_faces']!=len(specs)+len(exact):return reject("solid audit",a)
    if np.max(np.abs(np.asarray(a['bbox_mm'])-np.r_[v.min(0),v.max(0)]))>tolerance_mm:return reject("bbox")
    if abs(a['volume_mm3']-source['volume_mm3'])/source['volume_mm3']>.01:return reject("volume")
    return solid,{"source_triangle_coverage":n,"native_faces":a["num_faces"],
                  "projected_source_triangles":len(claimed),"projected_source_area_ratio":area,
                  "projected_charts":len(projected),"measured_projected_extrusion_proofs":proofs,
                  "exact_planar_group_lower_bound":len(groups),"merged_reference_planes":len(planar),"exact_reference_triangles":len(exact),
                  "faceted_source_triangles":len(remaining),"faceted_source_area_ratio":1.-area,
                  "reference_grade":"C","pre_export":a}
