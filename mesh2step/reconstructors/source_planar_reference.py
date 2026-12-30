"""Topology-preserving, bounded source planar patch grouping.

This is a source-reference route, not inferred round-surface reconstruction.
Only connected, same-oriented source triangles on the same measured plane
may merge. Every original boundary edge and its source index survives.
"""
from __future__ import annotations
from collections import defaultdict, deque
import numpy as np


def _planar_source_groups(vertices, triangles, plane_tol=1e-7):
    """Partition exact source adjacency; never chain plane error across a group."""
    vertices=np.asarray(vertices,dtype=float)
    triangles=np.asarray(triangles,dtype=np.int64)
    tri=vertices[triangles]
    cross=np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0])
    area=np.linalg.norm(cross,axis=1)
    normals=cross/np.maximum(area[:,None],1e-30)
    incident=defaultdict(list)
    for i,ids in enumerate(triangles):
        for a,b in zip(ids,np.roll(ids,-1)):
            incident[tuple(sorted((int(a),int(b))))].append((i,int(a),int(b)))
    neighbors=[[] for _ in triangles]
    for ii in incident.values():
        if len(ii)!=2:continue
        i,a,b=ii[0];j,c,d=ii[1]
        if a!=d or b!=c or i==j:continue
        if float(normals[i]@normals[j])<1-1e-8:continue
        neighbors[i].append(j);neighbors[j].append(i)
    seen=np.zeros(len(triangles),bool);groups=[]
    # Large source triangles define numerically stable planes.
    for seed in np.argsort(-area,kind="stable"):
        if seen[seed]:continue
        seed=int(seed);seen[seed]=True;g=[seed];q=deque([seed])
        n=normals[seed];origin=tri[seed,0]
        while q:
            i=q.popleft()
            for j in neighbors[i]:
                if seen[j] or float(n@normals[j])<1-1e-8:continue
                if np.max(np.abs((tri[j]-origin)@n))>plane_tol:continue
                seen[j]=True;g.append(j);q.append(j)
        groups.append(g)
    return groups


def _oriented_boundary_loops(triangles):
    """Return source-indexed boundary cycles or reject a branched/invalid patch."""
    incidence=defaultdict(list)
    for t in triangles:
        for a,b in zip(t,np.roll(t,-1)):
            a,b=int(a),int(b);incidence[min(a,b),max(a,b)].append((a,b))
    directed=[]
    for es in incidence.values():
        if len(es)==1:directed.append(es[0])
        elif len(es)!=2 or es[0]!=(es[1][1],es[1][0]):return None
    succ={a:b for a,b in directed}
    if len(succ)!=len(directed) or len(set(succ.values()))!=len(succ) or set(succ)!=set(succ.values()):return None
    result=[];remaining=set(succ)
    while remaining:
        first=min(remaining);a=first;loop=[]
        while a in remaining:
            remaining.remove(a);loop.append(a);a=succ[a]
        if a!=first or len(loop)<3:return None
        result.append(tuple(loop))
    return result or None


def build_indexed_planar_patches(vertices,triangles, *, plane_tol=1e-5, _groups=None):
    """Measured connected coplanar groups and shared original indexed edges.

    Works on closed or open source data. No solidification, guessed plane
    intersection, source omission or hole repair. Shape validity and
    independent geometric verification remain the caller's responsibility.
    """
    from OCP.BRepBuilderAPI import (BRepBuilderAPI_MakeWire,BRepBuilderAPI_MakeFace,
        BRepBuilderAPI_MakeEdge,BRepBuilderAPI_MakeVertex)
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.gp import gp_Pnt
    from ..core.occ_compat import as_edge
    from .feature_surfaces import _build_indexed_triangle_faces
    v=np.asarray(vertices,dtype=float);t=np.asarray(triangles,dtype=np.int64)
    if not len(t):return None
    plane_tol=min(1e-5,max(1e-7,float(plane_tol)))
    groups=_planar_source_groups(v,t,plane_tol) if _groups is None else _groups
    faces=[];points={};edges={};coverage=0;merged=0;merged_source=0;rejected=0
    def make_wire(loop):
        wire=BRepBuilderAPI_MakeWire()
        for a,b in zip(loop,loop[1:]+loop[:1]):
            key=(min(a,b),max(a,b))
            if key not in edges:
                for i in key:
                    if i not in points:points[i]=BRepBuilderAPI_MakeVertex(gp_Pnt(*map(float,v[i]))).Vertex()
                e=BRepBuilderAPI_MakeEdge(points[key[0]],points[key[1]])
                if not e.IsDone():return None
                edges[key]=e.Edge()
            edge=edges[key]
            wire.Add(edge if a<b else as_edge(edge.Reversed()))
            if not wire.IsDone():return None
        return wire.Wire() if wire.IsDone() else None
    for ids in groups:
        tris=t[ids];patch=None
        if len(ids)>1:
            loops=_oriented_boundary_loops(tris)
            if loops:
                try:
                    p=v[tris];n=np.cross(p[0,1]-p[0,0],p[0,2]-p[0,0])
                    n=n/np.linalg.norm(n)
                    origin=p[0,0]
                    def signed_area(loop):
                        q=v[list(loop)]-origin
                        return .5*float(np.sum(np.cross(q,np.roll(q,-1,axis=0))@n))
                    signed=[signed_area(loop) for loop in loops]
                    outer=[i for i,x in enumerate(signed) if x>0]
                    if len(outer)==1 and all(x<0 for i,x in enumerate(signed) if i!=outer[0]):
                        wires=[make_wire(loop) for loop in loops]
                        if all(w is not None for w in wires):
                            maker=BRepBuilderAPI_MakeFace(wires[outer[0]],True)
                            # OCCT Add() on an unfinished planar face can
                            # dereference a null native surface. A rejected
                            # outer wire must retain its exact triangles.
                            if maker.IsDone():
                                for i,w in enumerate(wires):
                                    if i!=outer[0]:
                                        maker.Add(w)
                                        if not maker.IsDone():break
                            if maker.IsDone():
                                candidate=maker.Face()
                                gp=GProp_GProps();BRepGProp.SurfaceProperties_s(candidate,gp)
                                expect=.5*float(np.linalg.norm(np.cross(p[:,1]-p[:,0],p[:,2]-p[:,0]),axis=1).sum())
                                if (BRepCheck_Analyzer(candidate).IsValid()
                                        and abs(float(gp.Mass())-expect)<=max(1e-9,expect*1e-6)):
                                    patch=candidate
                except Exception:
                    pass
            if patch is None:rejected+=1
        if patch is not None:
            faces.append(patch);coverage+=len(ids);merged+=1;merged_source+=len(ids)
        else:
            exact=_build_indexed_triangle_faces(v,tris,source_points=points,source_edges=edges)
            if exact.represented_triangles!=len(ids):return None
            faces.extend(exact);coverage+=len(ids)
    if coverage!=len(t):return None
    return faces,{"source_triangle_coverage":coverage,"source_triangles":len(t),
                  "native_faces":len(faces),"merged_source_triangles":merged_source,
                  "merged_planar_patches":merged,"rejected_patch_groups":rejected,
                  "plane_tolerance_mm":plane_tol,"reference_only":True}


def build_planar_source_reference(mesh, *, min_triangles=100, max_triangles=5000, plane_tol=1e-5):
    """Return (closed source-native solid, evidence) or None.

    No native unification/healing or reduced triangles. A rejected group
    retains its complete original triangle faces. The caller must export
    and independently verify the resulting STEP before publishing.
    """
    from OCP.BRep import BRep_Tool
    from OCP.BRepBuilderAPI import (BRepBuilderAPI_MakeWire,
        BRepBuilderAPI_MakeFace,BRepBuilderAPI_MakeEdge,BRepBuilderAPI_MakeVertex,
        BRepBuilderAPI_MakeSolid)
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepGProp import BRepGProp
    from OCP.BRepLib import BRepLib
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_SHELL
    from OCP.gp import gp_Pnt
    from ..core.occ_compat import as_edge,as_shell
    from ..export.step_audit import audit_shape,mesh_source_metrics
    from .feature_surfaces import _build_indexed_triangle_faces,_pack_connected_reference_patches

    v=np.asarray(mesh.vertices,dtype=float); t=np.asarray(mesh.faces,dtype=np.int64)
    if not min_triangles<=len(t)<=max_triangles or not getattr(mesh,"is_watertight",False):return None
    if (getattr(mesh,"preprocess_report",None) or {}).get("geometry_repair_applied"):return None
    src=mesh_source_metrics(v,t)
    if not src["is_volume"] or src["components"]!=1:return None
    plane_tol=min(1e-5,max(1e-7,float(plane_tol)))
    # Even assuming every proposed coplanar patch succeeds, at most
    # one native face per group remains. If this lower bound cannot
    # reduce the exact reference by 10%, do not allocate OCCT shapes.
    groups=_planar_source_groups(v,t,plane_tol)
    if len(groups)>=.9*len(t):return None
    result=build_indexed_planar_patches(v,t,plane_tol=plane_tol,_groups=groups)
    if result is None:return None
    faces,info=result
    if len(faces)>=len(t)*.9:return None
    patches=_pack_connected_reference_patches(faces,validate_native=False)
    if len(patches)!=1 or patches[0].ShapeType()!=TopAbs_SHELL:return None
    shell=as_shell(patches[0])
    if not BRep_Tool.IsClosed_s(shell):return None
    shell.Closed(True);solid=BRepBuilderAPI_MakeSolid(shell).Solid()
    if not BRepLib.OrientClosedSolid_s(solid):return None
    qa=audit_shape(solid)
    if not qa["is_solid"] or qa["num_faces"]!=len(faces) or abs(qa["volume_mm3"]-src["volume_mm3"])>1e-6*src["volume_mm3"]:return None
    return solid,info
