"""Reuse measured radial side boundary curves on verified adjacent planar faces.

Only a unique complete source-loop match is eligible. Preserve existing
unmatched face wires (including holes); do not unite overlapping source
triangles or synthesize a missing cap. All replacements must pass local
trimmed geometry checks before whole-shape readback.
"""
from __future__ import annotations
import numpy as np


def matched_end_planes(mesh, region, plane_loops, tolerance):
    result={}
    for loop in region.boundary_loops:
        key=frozenset(map(int,loop))
        match=plane_loops.get(key,[])
        if len(match)!=1:continue
        rid,o,n=match[0]
        if rid==region.region_id:continue
        pts=np.asarray(mesh.vertices[loop],float)
        if np.max(np.abs((pts-o)@n))<=min(1e-4,tolerance*.002):
            result[key]=(rid,o,n)
    return result


def collect_plane_loops(regions,fits):
    from ..core.types import PrimitiveType
    result={}
    for reg in regions:
        fit=fits[reg.region_id]
        if fit.ptype!=PrimitiveType.PLANE:continue
        try:
            o=np.asarray(fit.params["origin"],float)
            n=np.asarray(fit.params["normal"],float).copy();n/=np.linalg.norm(n)
            if not np.isfinite(o).all() or not np.isfinite(n).all():continue
            for loop in reg.boundary_loops:
                key=frozenset(map(int,loop))
                if len(key)==len(loop):result.setdefault(key,[]).append((reg.region_id,o,n))
        except (ValueError,KeyError,TypeError):continue
    return result


def _planar_source_no_overlap(mesh,region,origin,normal):
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    from .analytic_faces import _orthonormal_axes
    x,y,_=_orthonormal_axes(normal)
    t=np.asarray(mesh.vertices[mesh.faces[region.face_indices]],float)-origin
    p=np.stack((t@x,t@y),axis=-1)
    polygons=[Polygon(q) for q in p]
    if any(not q.is_valid or q.area<=1e-12 for q in polygons):return False
    area=sum(q.area for q in polygons)
    return abs(area-unary_union(polygons).area)<=max(1e-8,area*1e-8)


def replace_matched_plane_wires(mesh,regions,region_faces,radial_matches,faceted_ids,cfg):
    from OCP.TopAbs import TopAbs_EDGE,TopAbs_WIRE
    from OCP.TopExp import TopExp_Explorer
    from OCP.BRepAdaptor import BRepAdaptor_Curve,BRepAdaptor_Surface
    from OCP.BRepTools import BRepTools
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeWire,BRepBuilderAPI_MakeFace
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.GeomAbs import GeomAbs_Plane
    from OCP.BRepBndLib import BRepBndLib
    from OCP.Bnd import Bnd_Box
    from ..core.occ_compat import as_edge,as_wire,as_face,bbox_bounds
    from ..geometry.brep_sampling import sampled_patch_matches_source
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from ..geometry.native_boundary_distance import _nearest_native_point

    def entities(shape,kind,cast):
        ex=TopExp_Explorer(shape,kind);out=[]
        while ex.More():
            item=cast(ex.Current())
            if not any(item.IsSame(q) for q in out):out.append(item)
            ex.Next()
        return out

    def bounds(shape):
        box=Bnd_Box();BRepBndLib.AddOptimal_s(shape,box,False,False)
        return np.asarray(bbox_bounds(box),float)

    def areas(face):
        props=GProp_GProps();BRepGProp.SurfaceProperties_s(face,props,1e-4)
        return abs(float(props.Mass()))

    tol=float(cfg.rms_threshold_mm)
    proposals={}
    for side_id, matches in radial_matches.items():
        side=region_faces.get(side_id,[])
        if len(side)!=1:continue
        for key,(plane_id,o,n) in matches.items():
            pts=np.asarray(mesh.vertices[sorted(key)],float)
            bb=np.r_[pts.min(axis=0),pts.max(axis=0)]
            try:
                edges=[]
                for e in entities(side[0],TopAbs_EDGE,as_edge):
                    ad=BRepAdaptor_Curve(e)
                    if ad.Value(ad.FirstParameter()).Distance(ad.Value(ad.LastParameter()))>1e-6:continue
                    if np.max(np.abs(bounds(e)-bb))>tol:continue
                    samples=np.asarray([ad.Value(float(u)).Coord() for u in np.linspace(ad.FirstParameter(),ad.LastParameter(),65)])
                    if np.max(np.abs((samples-o)@n))>1e-6:continue
                    if max(_nearest_native_point(p,e)[0] for p in pts)>tol:continue
                    edges.append(e)
                if len(edges)==1:proposals.setdefault(plane_id,[]).append((key,edges[0],o,n))
            except Exception:continue
    result={}
    for rid,items in proposals.items():
        old=region_faces.get(rid,[]);reg=regions[rid]
        if len(old)!=1 or rid in faceted_ids or len(items)>len(reg.boundary_loops):continue
        try:
            face=as_face(old[0]);ad=BRepAdaptor_Surface(face)
            if ad.GetType()!=GeomAbs_Plane:continue
            plane=ad.Plane();po=np.asarray(plane.Location().Coord());pn=np.asarray(plane.Axis().Direction().Coord())
            if not _planar_source_no_overlap(mesh,reg,po,pn):continue
            wires=entities(face,TopAbs_WIRE,as_wire)
            outer=BRepTools.OuterWire_s(face)
            if len(wires)!=len(reg.boundary_loops):continue
            replacements={}
            for key,edge,o,n in items:
                pts=np.asarray(mesh.vertices[sorted(key)],float);bb=np.r_[pts.min(axis=0),pts.max(axis=0)]
                if abs(float((o-po)@pn))>1e-6 or abs(float(n@pn))<1-1e-9:continue
                options=[i for i,w in enumerate(wires) if np.max(np.abs(bounds(w)-bb))<=tol and
                         max(_nearest_native_point(p,w)[0] for p in pts)<=tol]
                if len(options)!=1 or options[0] in replacements:continue
                wm=BRepBuilderAPI_MakeWire(edge)
                if wm.IsDone():replacements[options[0]]=wm.Wire()
            if not replacements:continue
            outer_id=next(i for i,w in enumerate(wires) if w.IsSame(outer))
            # Orient the new loop through two trials, preserving all unrelated
            # existing wire orientations. Reject any invalid/mismatched domain.
            for flip in (False,True):
                new_wires=[replacements.get(i,w) for i,w in enumerate(wires)]
                for i in replacements:
                    if i!=outer_id and flip:new_wires[i]=as_wire(new_wires[i].Reversed())
                mk=BRepBuilderAPI_MakeFace(plane,new_wires[outer_id],True)
                if not mk.IsDone():continue
                for i,w in enumerate(new_wires):
                    if i!=outer_id:mk.Add(w)
                if not mk.IsDone():continue
                new=mk.Face()
                if face.Orientation()!=new.Orientation():new.Reverse()
                if not BRepCheck_Analyzer(new).IsValid():continue
                if abs(areas(new)-reg.area)>max(1e-6,.02*reg.area):continue
                if not sampled_patch_matches_source([new],mesh.vertices,mesh.faces[reg.face_indices],tol,256):continue
                # Exact shared edge identity must still be present on the
                # rebuilt planar domain. No separate curve refit/duplicate.
                new_edges=entities(new,TopAbs_EDGE,as_edge)
                if not all(any(e.IsSame(k) for k in new_edges) for w in replacements.values()
                           for e in entities(w,TopAbs_EDGE,as_edge)):continue
                result[rid]=(new,len(replacements))
                break
        except Exception:continue
    return result
