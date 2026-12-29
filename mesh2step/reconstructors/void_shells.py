"""Source-backed reconstruction of internal void shells.

A watertight STL may contain an exterior and one or more *inward* oriented
closed components. These are real enclosed cavities, not spurious solids
to delete on the basis of size or centroid containment.
"""
from __future__ import annotations

import numpy as np


def oriented_source_shells(vertices, faces):
    """Return closed, consistently oriented source surface components.

    Empty means evidence is insufficient; no closed or void classification
    is inferred for non-manifold/open/inconsistently oriented input.
    """
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    v=np.asarray(vertices,float)
    f=np.asarray(faces,np.int64)
    if not len(f) or not np.isfinite(v).all():
        return []
    a=np.r_[f[:,0],f[:,1],f[:,2]]
    b=np.r_[f[:,1],f[:,2],f[:,0]]
    keys=np.minimum(a,b)*(len(v)+1)+np.maximum(a,b)
    order=np.argsort(keys,kind="stable")
    starts=np.r_[0,np.flatnonzero(np.diff(keys[order]))+1,len(order)]
    if not np.all(np.diff(starts)==2):
        return []
    one,two=order[starts[:-1]],order[starts[:-1]+1]
    if not np.all((a[one]<b[one])!=(a[two]<b[two])):
        return []
    n=len(f)
    graph=coo_matrix((np.ones(len(one),np.int8),(one%n,two%n)),shape=(n,n)).tocsr()
    count,labels=connected_components(graph,directed=False)
    shells=[]
    for i in range(count):
        part=f[labels==i]
        ids=np.unique(part)
        pts=v[ids]
        tri=v[part]-pts.mean(axis=0)
        volume=float(np.einsum("ij,ij->",tri[:,0],np.cross(tri[:,1],tri[:,2]))/6)
        if not np.isfinite(volume) or abs(volume)<=1e-12:
            return []
        shells.append(dict(faces=part,points=pts,volume=volume,
                           bbox=np.r_[pts.min(axis=0),pts.max(axis=0)]))
    return shells


def assemble_source_voids(solids, mesh, tolerance_mm):
    """Combine a uniquely matched outer shell and source-negative voids.

    All source components and rebuilt shells must match. No face is dropped,
    and a failed topology/geometry/volume check leaves the input unchanged.
    """
    from OCP.BRep import BRep_Builder
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepClass3d import BRepClass3d_SolidClassifier
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeSolid
    from OCP.TopAbs import TopAbs_FACE, TopAbs_SHELL, TopAbs_IN, TopAbs_OUT
    from OCP.TopoDS import TopoDS
    from OCP.gp import gp_Pnt
    from ..export.step_audit import audit_shape, _shape_map, _map_items, _component_surface_witnesses, _surface_distances
    from ..geometry.brep_sampling import _extract_brep_triangulation
    from ..core.occ_compat import GProp_GProps,volume_properties,as_solid,as_shell

    source=oriented_source_shells(mesh.vertices,mesh.faces)
    if len(source)!=len(solids) or len(source)<2 or sum(s["volume"]>0 for s in source)!=1:
        return None
    # Only the single-material-component case is handled here. Separate
    # positive components and nesting islands require an explicit assembly.
    tol=max(float(tolerance_mm),1e-5)
    data=[]
    for s in solids:
        a=audit_shape(s)
        if not a["is_solid"] or a["num_solids"]!=1 or a["num_shells"]!=1:
            return None
        data.append(a)
    matches={}
    unused=set(range(len(data)))
    for i,c in enumerate(source):
        opts=[j for j in unused if
              np.max(np.abs(c["bbox"]-np.asarray(data[j]["bbox_mm"])))<=tol
              and abs(abs(c["volume"])-data[j]["volume_mm3"])<=.02*abs(c["volume"])]
        if len(opts)!=1:
            return None
        j=opts[0]
        # Independent witnesses on *each* component prevent a small cavity
        # disappearing into an overall area-weighted sample.
        tv,tf=_extract_brep_triangulation(solids[j],linear_deflection=min(.01,tol/5))
        ids=np.unique(c["faces"])
        srcv=np.asarray(mesh.vertices)[ids]
        srcf=np.searchsorted(ids,c["faces"])
        sd=_surface_distances(_component_surface_witnesses(srcv,srcf,count=96),tv,tf)
        td=_surface_distances(_component_surface_witnesses(tv,tf,count=96),srcv,srcf)
        if max(sd.max(),td.max())>tol:
            return None
        matches[i]=j
        unused.remove(j)
    iouter=next(i for i,c in enumerate(source) if c["volume"]>0)
    outer=as_solid(solids[matches[iouter]])
    sh=next(iter(_map_items(_shape_map(outer,TopAbs_SHELL))))
    builder=BRepBuilderAPI_MakeSolid(as_shell(sh))
    witness=[]
    for i,c in enumerate(source):
        if i==iouter:
            continue
        inner=as_solid(solids[matches[i]])
        # Source points on cavity boundary must sit inside outer material.
        pts=c["points"][np.linspace(0,len(c["points"])-1,min(40,len(c["points"])),dtype=int)]
        for p in pts:
            if BRepClass3d_SolidClassifier(outer,gp_Pnt(*map(float,p)),1e-7).State()!=TopAbs_IN:
                return None
        props=GProp_GProps()
        volume_properties(inner,props,1e-3)
        center=props.CentreOfMass()
        if BRepClass3d_SolidClassifier(inner,center,1e-7).State()!=TopAbs_IN:
            return None
        witness.append(center)
        child=next(iter(_map_items(_shape_map(inner,TopAbs_SHELL))))
        builder.Add(as_shell(child.Reversed()))
    result=builder.Solid()
    a=audit_shape(result)
    if not BRepCheck_Analyzer(result).IsValid() or not a["is_solid"]:
        return None
    if a["num_faces"]!=sum(d["num_faces"] for d in data) or a["num_shells"]!=len(source):
        return None
    want=sum(c["volume"] for c in source)
    if want<=0 or abs(a["volume_mm3"]-want)>.01*want:
        return None
    for w in witness:
        if BRepClass3d_SolidClassifier(result,w,1e-7).State()!=TopAbs_OUT:
            return None
    return result


def verify_source_void_shells(shape, vertices, faces, tolerance_mm):
    """Independent readback identity of one material body with enclosed voids."""
    from OCP.TopAbs import TopAbs_SHELL
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib
    from ..core.occ_compat import GProp_GProps, volume_properties, bbox_bounds
    from ..export.step_audit import _shape_map, _map_items, _component_surface_witnesses, _surface_distances
    from ..geometry.brep_sampling import _extract_brep_triangulation

    source=oriented_source_shells(vertices,faces)
    if len(source)<2 or sum(s["volume"]>0 for s in source)!=1:
        return None
    target=list(_map_items(_shape_map(shape,TopAbs_SHELL)))
    if len(target)!=len(source):
        return None
    tol=max(float(tolerance_mm),1e-5)
    d=max(.0005,min(.002,tol/25))
    data=[]
    for sh in target:
        props=GProp_GProps()
        volume_properties(sh,props,1e-3)
        box=Bnd_Box()
        BRepBndLib.AddOptimal_s(sh,box,False,False)
        data.append((float(props.Mass()),np.asarray(bbox_bounds(box))))
    unused=set(range(len(target)))
    witnesses=[]
    for c in source:
        opts=[j for j in unused if np.sign(c["volume"])==np.sign(data[j][0])
              and np.max(np.abs(c["bbox"]-data[j][1]))<=tol
              and abs(c["volume"]-data[j][0])<=.02*abs(c["volume"])]
        if len(opts)!=1:
            return None
        j=opts[0]
        tv,tf=_extract_brep_triangulation(target[j],linear_deflection=d,angular_deflection=.08)
        ids=np.unique(c["faces"])
        sv=np.asarray(vertices)[ids];sf=np.searchsorted(ids,c["faces"])
        a=_surface_distances(_component_surface_witnesses(sv,sf,count=128),tv,tf)
        b=_surface_distances(_component_surface_witnesses(tv,tf,count=128),sv,sf)
        maxerr=float(max(a.max(),b.max()))
        if not np.isfinite(maxerr) or maxerr+d>tol:
            return None
        witnesses.append(dict(source_signed_volume_mm3=c["volume"],
                              readback_signed_volume_mm3=data[j][0],
                              max_sampled_deviation_mm=maxerr,
                              mesh_to_step_samples=len(a),step_to_mesh_samples=len(b),
                              tessellation_deflection_mm=d))
        unused.remove(j)
    return dict(material_components=1,void_shells=len(source)-1,
                source_connected_surface_components=len(source),shell_witnesses=witnesses)
