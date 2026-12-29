"""Separate observed STL chord fidelity from inferred circular design intent."""
from __future__ import annotations
import numpy as np
from ..core.types import PrimitiveType


def circle_loop_resolution(points, tolerance_mm=.05):
    """Measure a candidate circular source loop, including actual chord midpoints.

    The inferred circle is not a verified design feature. Never infer a
    round nominal model from vertex residual alone.
    """
    p=np.asarray(points,dtype=float)
    if p.ndim!=2 or p.shape[1]!=3 or not 6<=len(p)<=512 or not np.isfinite(p).all() or tolerance_mm<=0:
        return None
    center=p.mean(axis=0)
    q=p-center
    _,s,axes=np.linalg.svd(q,full_matrices=False)
    if len(s)<3 or s[1]<1e-9:return None
    xy=q@axes[:2].T
    a=np.c_[2*xy,np.ones(len(xy))]
    c=np.linalg.lstsq(a,(xy**2).sum(axis=1),rcond=None)[0]
    r2=c[2]+float(c[:2]@c[:2])
    if r2<=0:return None
    radius=float(np.sqrt(r2))
    radial=xy-c[:2]
    r=np.linalg.norm(radial,axis=1)
    vr=float(np.max(np.abs(r-radius)))
    plane=float(np.max(np.abs(q@axes[-1])))
    # The loop must actually lie near a circle and a plane. A rounded
    # rectangle or a partial arc is not a complete circle hypothesis.
    if max(vr,plane)>min(tolerance_mm*.1,radius*1e-4):return None
    angle=np.arctan2(radial[:,1],radial[:,0])
    delta=np.arctan2(np.sin(np.roll(angle,-1)-angle),np.cos(np.roll(angle,-1)-angle))
    if abs(abs(float(delta.sum()))-2*np.pi)>1e-3 or np.any(delta*float(np.sign(delta.sum()))<=0):
        return None
    if np.max(np.abs(delta))>=np.pi/2+1e-6:return None
    middle=(radial+np.roll(radial,-1,axis=0))*.5
    midpoint_r=np.linalg.norm(middle,axis=1)
    breach=float(np.max(np.abs(midpoint_r-radius)))
    if breach<=tolerance_mm:return None
    return {"type":"circular_source_resolution_conflict",
            "verification":"source_chord_measurement_not_design_truth",
            "vertex_count":len(p),"fitted_radius_mm":radius,
            "center_mm":(center+c[:2]@axes[:2]).tolist(),"axis":axes[-1].tolist(),
            "ring_vertex_residual_mm":vr,"planarity_residual_mm":plane,
            "max_source_chord_deviation_mm":breach,
            "max_angle_gap_deg":float(np.degrees(np.max(np.abs(delta)))),
            "same_center_minimax_lower_bound_mm":float((max(r.max(),midpoint_r.max())-min(r.min(),midpoint_r.min()))*.5),
            "strict_source_tolerance_mm":float(tolerance_mm),
            "design_intent_verified":False}


def cylinder_candidate_witness(mesh,region,fit,tolerance_mm=.05):
    """Actual-source lower bound for one particular infinite cylinder.

    Every source edge midpoint and triangle centroid lies in the source
    mesh. Their distance to the support cylinder cannot exceed their
    distance to any trim of that cylinder. This proves a specific candidate
    incompatible; it does not prove another axis or freeform fit impossible.
    """
    if fit.ptype!=PrimitiveType.CYLINDER or not 3<=len(region.face_indices)<=20000 or tolerance_mm<=0:return None
    origin=np.asarray(fit.params.get("origin",[]),dtype=float)
    axis=np.asarray(fit.params.get("axis",[]),dtype=float)
    radius=float(fit.params.get("radius",0.))
    if origin.shape!=(3,) or axis.shape!=(3,) or not np.isfinite(origin).all() or not np.isfinite(axis).all() or not np.isfinite(radius) or radius<=0:return None
    norm=float(np.linalg.norm(axis))
    if norm<1e-12:return None
    axis=axis/norm
    tri=np.asarray(mesh.vertices,dtype=float)[mesh.faces[region.face_indices]]
    def radial(p):
        rel=p-origin
        return np.linalg.norm(rel-(rel@axis)[...,None]*axis,axis=-1)
    vertex_r=radial(tri)
    vert_res=float(np.max(np.abs(vertex_r-radius)))
    mids=(tri+np.roll(tri,-1,axis=1))*.5
    mid_r=radial(mids)
    center_r=radial(tri.mean(axis=1))
    interior=np.maximum(np.max(np.abs(mid_r-radius),axis=1),np.abs(center_r-radius))
    maximum=np.maximum(interior,np.max(np.abs(vertex_r-radius),axis=1))
    maxerr=float(maximum.max())
    if not np.isfinite(maxerr) or maxerr<=tolerance_mm:return None
    area=np.linalg.norm(np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0]),axis=1)
    if not np.isfinite(area).all() or area.sum()<=0:return None
    share=float(area[maximum>tolerance_mm].sum()/area.sum())
    gross_share=float(area[maximum>2*tolerance_mm].sum()/area.sum())
    radial_min=float(min(vertex_r.min(),mid_r.min(),center_r.min()))
    radial_max=float(max(vertex_r.max(),mid_r.max(),center_r.max()))
    return {"type":"cylindrical_candidate_incompatible",
            "verification":"specific_support_cylinder_witness_not_design_truth",
            "region_id":int(region.region_id),"source_triangles":len(tri),
            "fitted_radius_mm":radius,"axis":axis.tolist(),"axis_point_mm":origin.tolist(),
            "vertex_residual_mm":vert_res,"max_source_interior_deviation_mm":float(interior.max()),
            "max_source_witness_deviation_mm":maxerr,
            "same_axis_minimax_lower_bound_mm":.5*(radial_max-radial_min),
            "area_fraction_over_tolerance":share,"area_fraction_over_twice_tolerance":gross_share,
            "strict_source_tolerance_mm":float(tolerance_mm),"design_intent_verified":False}


def cylinder_source_resolution(mesh,region,fit,tolerance_mm=.05):
    """Strong chord evidence when source vertices themselves lie on a circle."""
    if not 12<=len(region.face_indices)<=20000:return None
    evidence=cylinder_candidate_witness(mesh,region,fit,tolerance_mm)
    if not evidence:return None
    radius=evidence["fitted_radius_mm"]
    if radius<.1 or evidence["vertex_residual_mm"]>min(tolerance_mm*.1,radius*1e-4):return None
    evidence["type"]="cylindrical_source_resolution_conflict"
    evidence["verification"]="source_triangle_interior_measurement_not_design_truth"
    return evidence

def source_resolution_conflicts(mesh,regions,fits,tolerance_mm=.05):
    if mesh is None or len(mesh.faces)>50000:return []
    out=[];seen=set()
    for region in regions:
        fit=fits.get(region.region_id)
        if fit is None:continue
        if fit.ptype==PrimitiveType.CYLINDER:
            evidence=cylinder_source_resolution(mesh,region,fit,tolerance_mm)
            if evidence:out.append(evidence)
        if fit.ptype not in (PrimitiveType.PLANE,PrimitiveType.CYLINDER):continue
        for loop in region.boundary_loops:
            key=tuple(sorted(map(int,loop)))
            if key in seen:continue
            seen.add(key)
            evidence=circle_loop_resolution(mesh.vertices[loop],tolerance_mm)
            if evidence:
                evidence["region_id"]=int(region.region_id);out.append(evidence)
    return out


def source_cylinder_candidate_rejections(mesh,regions,fits,tolerance_mm=.05):
    """Report plausible but rejected cylinder hypotheses separately from chord proof."""
    if mesh is None or len(mesh.faces)>50000:return []
    out=[]
    for region in regions:
        fit=fits.get(region.region_id)
        if fit is None or fit.ptype!=PrimitiveType.CYLINDER:continue
        ev=cylinder_candidate_witness(mesh,region,fit,tolerance_mm)
        if (ev and ev["vertex_residual_mm"]<=2*tolerance_mm
                and ev["same_axis_minimax_lower_bound_mm"]>tolerance_mm
                and ev["area_fraction_over_twice_tolerance"]>=.25):
            out.append(ev)
    return out
