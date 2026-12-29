"""Evaluate fitted bore candidates against known engineering STEP B-Rep.

Matches cylindrical inward-facing full-wrap *axis/radius* evidence. This
does not classify blind/through semantics or proprietary feature history.
Partial cylinders and unresolved split patches are reported separately.
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import sys
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from mesh2step.export.step_audit import read_step_shape, _shape_map, _map_items
from mesh2step.core.occ_compat import as_face


def same_axis(a,b,angle_deg=1.0,dist_mm=.1):
    ax=np.asarray(a["axis"]); bx=np.asarray(b["axis"])
    if abs(float(np.dot(ax,bx))) < np.cos(np.deg2rad(angle_deg)):
        return False
    p=np.asarray(a["axis_point_mm"])-np.asarray(b["axis_point_mm"])
    return np.linalg.norm(p-np.dot(p,bx)*bx)<=dist_mm


def ground_truth_bores(path):
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Cylinder
    from OCP.TopAbs import TopAbs_FACE, TopAbs_EDGE, TopAbs_REVERSED
    from OCP.gp import gp_Pnt,gp_Vec
    shape=read_step_shape(path); patches=[]
    edges=_shape_map(shape, TopAbs_EDGE)
    for i,raw in enumerate(_map_items(_shape_map(shape,TopAbs_FACE))):
        face=as_face(raw);surf=BRepAdaptor_Surface(face)
        if surf.GetType()!=GeomAbs_Cylinder:continue
        c=surf.Cylinder();axis=np.asarray(c.Axis().Direction().Coord());origin=np.asarray(c.Axis().Location().Coord())
        u=(surf.FirstUParameter()+surf.LastUParameter())/2;v=(surf.FirstVParameter()+surf.LastVParameter())/2
        p=gp_Pnt();du=gp_Vec();dv=gp_Vec();surf.D1(u,v,p,du,dv)
        n=np.cross(du.Coord(),dv.Coord())
        if face.Orientation()==TopAbs_REVERSED:n=-n
        rel=np.asarray(p.Coord())-origin;radial=rel-np.dot(rel,axis)*axis
        if np.dot(n,radial)>=0:continue
        samples=np.array([surf.Value(float(u1),float(v1)).Coord() for u1 in np.linspace(surf.FirstUParameter(),surf.LastUParameter(),49) for v1 in (surf.FirstVParameter(),surf.LastVParameter())])
        edge_ids={edges.FindIndex(e) for e in _map_items(_shape_map(face,TopAbs_EDGE))}
        patches.append(dict(axis=axis.tolist(),axis_point_mm=origin.tolist(),diameter_mm=2*float(c.Radius()),source_face=i,samples=samples,edge_ids=edge_ids))
    used=set();truth=[];partial=0
    for idx,p in enumerate(patches):
        if idx in used:continue
        used.add(idx);group=[idx];queue=[idx]
        while queue:
            j=queue.pop()
            for k,q in enumerate(patches):
                if k in used or not (q["edge_ids"] & patches[j]["edge_ids"]):continue
                if same_axis(p,q) and abs(q["diameter_mm"]-p["diameter_mm"])<=.1:
                    used.add(k);group.append(k);queue.append(k)
        axis=np.asarray(p["axis"]);origin=np.asarray(p["axis_point_mm"])
        ref=np.array([1.,0.,0.]) if abs(axis[0])<.9 else np.array([0.,1.,0.])
        u=np.cross(axis,ref);u/=np.linalg.norm(u);v=np.cross(axis,u)
        points=np.vstack([patches[i]["samples"] for i in group])-origin
        ang=np.sort(np.arctan2(points@v,points@u))
        coverage=np.degrees(2*np.pi-np.max(np.diff(np.r_[ang,ang[0]+2*np.pi])))
        if coverage<270:
            partial+=len(group);continue
        axial=points@axis
        truth.append(dict(axis=p["axis"],axis_point_mm=p["axis_point_mm"],diameter_mm=p["diameter_mm"],source_faces=[patches[i]["source_face"] for i in group],angular_coverage_deg=float(coverage),axial_extent_mm=[float(axial.min()),float(axial.max())]))
    return truth,partial


def axial_overlap(a,b):
    if a.get("axial_extent_mm") is None or b.get("axial_extent_mm") is None:
        return False
    axis=np.asarray(b["axis"])
    def extent(x):
        origin=np.asarray(x["axis_point_mm"])
        ax=np.asarray(x["axis"])
        return sorted(float((origin+t*ax)@axis) for t in x["axial_extent_mm"])
    aa,bb=extent(a),extent(b)
    overlap=max(0.,min(aa[1],bb[1])-max(aa[0],bb[0]))
    return overlap>=.5*min(aa[1]-aa[0],bb[1]-bb[0]) and overlap>1e-6


def evaluate(step,features):
    truth,partial=ground_truth_bores(step)
    f=json.loads(Path(features).read_text(encoding="utf-8"))
    predicted=[x for x in f.get("features",[]) if x["type"]=="cylindrical_bore_candidate"]
    available=set(range(len(truth)));matches=[]
    for i,x in enumerate(predicted):
        options=[j for j in sorted(available) if same_axis(x,truth[j]) and abs(x["diameter_mm"]-truth[j]["diameter_mm"])<=.1 and axial_overlap(x,truth[j])]
        if options:
            j=min(options,key=lambda j:abs(x["diameter_mm"]-truth[j]["diameter_mm"]))
            available.remove(j);matches.append({"candidate_index":i,"truth_index":j,"diameter_error_mm":abs(x["diameter_mm"]-truth[j]["diameter_mm"])})
    return {"method":"one-to-one source-connected full-wrap inward cylindrical axis/radius and axial overlap evidence, not individual hole-termination truth",
            "truth_count":len(truth),"predicted_count":len(predicted),"partial_truth_faces_excluded":partial,
            "matched":len(matches),"precision":len(matches)/len(predicted) if predicted else None,
            "recall":len(matches)/len(truth) if truth else None,
            "ground_truth":truth,"matches":matches}


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("step",type=Path);p.add_argument("features",type=Path)
    p.add_argument("--output",type=Path)
    a=p.parse_args();result=evaluate(a.step,a.features)
    text=json.dumps(result,indent=2,ensure_ascii=False)
    if a.output:a.output.write_text(text,encoding="utf-8")
    print(text)
