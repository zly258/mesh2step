"""Strict, file-based STEP topology and sampled geometry verification.

Topology is evaluated on the delivered STEP, not the pre-export shape.
Sampling is deliberately labelled: this is not a proof of continuous
Hausdorff distance or manufacturing tolerances.
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np

from ..core.occ_compat import as_edge, as_face, as_solid, bbox_bounds, ascii_temp_read_path


def _shape_map(shape, kind):
    from OCP.TopExp import TopExp
    try:
        from OCP.TopTools import TopTools_IndexedMapOfShape as IndexedShapeMap
    except ImportError:
        from OCP.collections import IndexedMap_TopoDS_Shape_TopTools_ShapeMapHasher as IndexedShapeMap

    result = IndexedShapeMap()
    TopExp.MapShapes_s(shape, kind, result)
    return result


def _map_items(index):
    return (index.FindKey(i) for i in range(1, index.Extent() + 1))


def audit_shape(shape) -> dict[str, Any]:
    """Audit topological closure, unique faces, actual solid count and bounds.

    A periodic seam has two occurrences even on the same face; collapsed
    pole edges have no meaningful free-boundary length and are excluded.
    """
    from OCP.BRep import BRep_Tool
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepGProp import BRepGProp
    from OCP.Bnd import Bnd_Box
    from OCP.GeomAbs import (
        GeomAbs_Plane, GeomAbs_Cylinder, GeomAbs_Cone, GeomAbs_Sphere, GeomAbs_Torus,
    )
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SHELL, TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer

    if shape is None or shape.IsNull():
        raise ValueError("STEP contains no shape")

    faces = _shape_map(shape, TopAbs_FACE)
    edges = _shape_map(shape, TopAbs_EDGE)
    solids = _shape_map(shape, TopAbs_SOLID)
    shells = _shape_map(shape, TopAbs_SHELL)
    if faces.Extent() == 0:
        raise ValueError("STEP contains no faces")

    # Cache one native topology analyzer for all face/solid queries. Creating
    # an analyzer for each subshape and again for the whole file repeats
    # geometric/edge checks; the native IsValid(subshape) uses the same
    # diagnostics in the actual assembly context.
    analyzer = BRepCheck_Analyzer(shape)
    incident = Counter()
    degenerate = set()
    counts = Counter()
    invalid_faces = 0
    area = 0.0
    analytic_area = 0.0
    triangular_planar_faces = 0
    analytic_types = {GeomAbs_Plane, GeomAbs_Cylinder, GeomAbs_Cone, GeomAbs_Sphere, GeomAbs_Torus}
    for sub in _map_items(faces):
        face = as_face(sub)
        if not analyzer.IsValid(face):
            invalid_faces += 1
        surface = BRepAdaptor_Surface(face).GetType()
        counts[str(surface).split(".")[-1]] += 1
        props = GProp_GProps()
        BRepGProp.SurfaceProperties_s(face, props)
        face_area = float(props.Mass())
        area += face_area
        if surface in analytic_types:
            analytic_area += face_area
        exp = TopExp_Explorer(face, TopAbs_EDGE)
        edge_occurrences = 0
        while exp.More():
            edge_occurrences += 1
            e = as_edge(exp.Current())
            key = edges.FindIndex(e)
            if BRep_Tool.Degenerated_s(e):
                degenerate.add(key)
            else:
                incident[key] += 1
            exp.Next()
        if surface == GeomAbs_Plane and edge_occurrences == 3:
            triangular_planar_faces += 1

    free_edges = sum(incident[i] == 1 for i in incident)
    nonmanifold = sum(incident[i] > 2 for i in incident)
    covered_faces = set()
    valid_solid_count = 0
    volume = 0.0
    for sub in _map_items(solids):
        solid = as_solid(sub)
        local_faces = _shape_map(solid, TopAbs_FACE)
        covered_faces.update(faces.FindIndex(f) for f in _map_items(local_faces))
        props = GProp_GProps()
        BRepGProp.VolumeProperties_s(solid, props, True)
        mass = float(props.Mass())
        if analyzer.IsValid(solid) and np.isfinite(mass) and mass > 0:
            valid_solid_count += 1
            volume += mass

    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, box, False, False)
    bounds = [float(x) for x in bbox_bounds(box)]
    valid = bool(analyzer.IsValid()) and invalid_faces == 0
    # The legacy loose_faces field counts all faces outside any solid,
    # including faces in open shells. Distinguish truly standalone faces.
    loose_faces = faces.Extent() - len(covered_faces)
    shell_faces = set()
    for shell in _map_items(shells):
        shell_faces.update(faces.FindIndex(f) for f in _map_items(_shape_map(shell, TopAbs_FACE)))
    standalone_faces = faces.Extent() - len(shell_faces | covered_faces)
    closed = bool(valid and solids.Extent() > 0 and
                  valid_solid_count == solids.Extent() and free_edges == 0 and
                  nonmanifold == 0 and loose_faces == 0)

    return {
        "readable": True, "brep_valid": valid, "is_solid": closed,
        "num_faces": faces.Extent(), "num_edges": edges.Extent(),
        "num_solids": solids.Extent(), "valid_solids": valid_solid_count,
        "num_shells": shells.Extent(), "loose_faces": loose_faces,
        "faces_outside_solids": loose_faces, "standalone_faces": standalone_faces,
        "invalid_faces": invalid_faces, "free_edges": free_edges,
        "nonmanifold_edges": nonmanifold, "degenerate_edges": len(degenerate),
        "volume_mm3": volume, "surface_area_mm2": area, "bbox_mm": bounds,
        "analytic_area_ratio": analytic_area / max(area, 1e-30),
        "surface_types": dict(counts),
        "triangular_planar_faces": triangular_planar_faces,
    }


def audit_independent_rigid_instances(shape) -> dict[str, Any] | None:
    """Reuse topology checks only for certified independent rigid placements.

    A STEP assembly can contain the exact same native prototype at many
    Locations. Validate one per native TShape and orientation. Establish
    that the direct groups share no located edges, faces, shells or solids
    before summing; otherwise use the standard whole-shape audit. Bounds
    are always evaluated in each actual placement. No geometric source
    checks are reused, and this optimization does not assert noninterference.
    """
    from OCP.TopoDS import TopoDS_Iterator
    from OCP.TopAbs import TopAbs_COMPOUND, TopAbs_FACE, TopAbs_EDGE, TopAbs_SOLID, TopAbs_SHELL
    from OCP.BRepBndLib import BRepBndLib
    from OCP.Bnd import Bnd_Box
    if shape.IsNull() or shape.ShapeType()!=TopAbs_COMPOUND:
        return None
    it=TopoDS_Iterator(shape)
    groups=[]
    while it.More():
        groups.append(it.Value());it.Next()
    if not 2<=len(groups)<=100:
        return None
    prototypes=[];assignments=[]
    for g in groups:
        t=g.Location().Transformation()
        if t.IsNegative() or abs(t.ScaleFactor()-1.)>1e-12:
            return None
        partner=next((i for i,p in enumerate(prototypes)
                      if p.IsPartner(g) and p.Orientation()==g.Orientation()),None)
        if partner is None:
            partner=len(prototypes);prototypes.append(g)
        assignments.append(partner)
    if len(prototypes)==len(groups):
        return None
    # Ensure additive topology accounting agrees with the ordinary
    # indexed-map semantics. Same shape at the same location, or shared
    # boundaries across direct components, fail this proof.
    multiplicities=Counter(assignments)
    for kind in (TopAbs_FACE,TopAbs_EDGE,TopAbs_SOLID,TopAbs_SHELL):
        expected=sum(_shape_map(p,kind).Extent()*multiplicities[i] for i,p in enumerate(prototypes))
        if _shape_map(shape,kind).Extent()!=expected:
            return None
    audited=[audit_shape(p) for p in prototypes]
    counts=("num_faces","num_edges","num_solids","valid_solids","num_shells",
            "loose_faces","faces_outside_solids","standalone_faces","invalid_faces",
            "free_edges","nonmanifold_edges","degenerate_edges",
            "triangular_planar_faces")
    result={key:sum(a[key]*multiplicities[i] for i,a in enumerate(audited)) for key in counts}
    result["readable"]=True
    result["brep_valid"]=all(a["brep_valid"] for a in audited)
    result["is_solid"]=(result["brep_valid"] and result["num_solids"]>0 and
        result["valid_solids"]==result["num_solids"] and result["free_edges"]==0
        and result["nonmanifold_edges"]==0 and result["loose_faces"]==0)
    for key in ("volume_mm3","surface_area_mm2"):
        result[key]=sum(a[key]*multiplicities[i] for i,a in enumerate(audited))
    area=sum(a["analytic_area_ratio"]*a["surface_area_mm2"]*multiplicities[i]
             for i,a in enumerate(audited))
    result["analytic_area_ratio"]=area/max(result["surface_area_mm2"],1e-30)
    st=Counter()
    for i,a in enumerate(audited):
        st.update({k:v*multiplicities[i] for k,v in a["surface_types"].items()})
    result["surface_types"]=dict(st)
    box=Bnd_Box()
    BRepBndLib.AddOptimal_s(shape,box,False,False)
    result["bbox_mm"]=[float(x) for x in bbox_bounds(box)]
    result["native_topology_instances"]={"direct_groups":len(groups),
        "unique_native_prototypes":len(prototypes),"located_topology_counts_verified":True}
    return result


def read_step_shape(path: str | Path):
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_Reader

    reader = STEPControl_Reader()
    with ascii_temp_read_path(path) as readable:
        if reader.ReadFile(str(readable)) != IFSelect_RetDone or not reader.TransferRoots():
            raise ValueError("STEP read or root transfer failed")
        return reader.OneShape()


def audit_step(path: str | Path) -> dict[str, Any]:
    """Return an explicit failed audit when readback cannot be completed."""
    try:
        return audit_shape(read_step_shape(path))
    except Exception as exc:
        return {"readable": False, "brep_valid": False, "is_solid": False,
                "error": f"{type(exc).__name__}: {exc}"}


def _sample_surface(vertices, faces, count=256):
    """Deterministic area-weighted sample plus spatial extrema and vertices."""
    vertices = np.asarray(vertices, dtype=float)
    faces = np.asarray(faces, dtype=np.int64)
    tri = vertices[faces]
    area = np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1)
    if not len(tri) or not np.isfinite(area.sum()) or area.sum() <= 0:
        raise ValueError("empty or degenerate surface")
    rng = np.random.default_rng(421)
    idx = rng.choice(len(tri), count, replace=True, p=area / area.sum())
    u = np.sqrt(rng.random(count))
    v = rng.random(count)
    p = tri[idx, 0] * (1-u)[:, None] + tri[idx, 1] * (u*(1-v))[:, None] + tri[idx, 2] * (u*v)[:, None]
    indices = np.unique(np.r_[np.linspace(0, len(vertices)-1, min(count, len(vertices)), dtype=int),
                               vertices.argmin(axis=0), vertices.argmax(axis=0)])
    return np.vstack([p, vertices[indices]])


def _spatial_triangle_witnesses(vertices, faces, limit=1024):
    """Bounded feature witnesses supplement, rather than replace, area sampling.

    Sample every centroid for small meshes. For larger meshes, select both
    small- and large-area triangles from spatially distributed occupied
    cells. Tiny features can have negligible probability in area-weighted
    samples; centroid witnesses also test triangle interiors that vertex
    sampling alone cannot verify. This is still sampled, not a continuous
    Hausdorff proof.
    """
    v=np.asarray(vertices,dtype=float)
    f=np.asarray(faces,dtype=np.int64)
    if not len(f) or limit<1:
        return np.empty((0,3),dtype=float)
    t=v[f]
    c=t.mean(axis=1)
    if len(f)<=limit:
        return c
    a=np.linalg.norm(np.cross(t[:,1]-t[:,0],t[:,2]-t[:,0]),axis=1)
    good=np.isfinite(a)&(a>0)&np.isfinite(c).all(axis=1)
    if not np.any(good):
        return np.empty((0,3),dtype=float)
    c=c[good];a=a[good]
    lo=c.min(axis=0);span=c.max(axis=0)-lo
    # At most 512 occupied cells can each contribute two distinct points
    # for the default budget. Degenerate dimensions use one cell.
    bins=max(1,int((max(1,limit//2))**(1/3)+1e-9))
    cell=np.minimum(bins-1,np.floor((c-lo)/np.where(span>0,span,1.)*bins).astype(np.int64))
    key=(cell[:,0]*bins+cell[:,1])*bins+cell[:,2]
    order=np.lexsort((a,key))
    keys=key[order]
    starts=np.r_[0,np.flatnonzero(keys[1:]!=keys[:-1])+1]
    ends=np.r_[starts[1:]-1,len(order)-1]
    ids=np.unique(np.r_[order[starts],order[ends]])
    return c[ids[:limit]]


def _component_surface_witnesses(vertices, faces, count=128):
    """Original component samples plus bounded interior detail witnesses."""
    return np.vstack([_sample_surface(vertices,faces,count=count),
                      _spatial_triangle_witnesses(vertices,faces,limit=256)])


def _optional_native_surface_distances(points, vertices, faces):
    """Use the existing optional desktop VTK native exact triangle locator.

    No mandatory dependency: return None if unavailable or if a small
    deterministic cross-check disagrees with the core exact triangle kernel.
    """
    if not 10000<=len(faces)<=1000000 or len(points)<64:return None
    try:
        from vtkmodules.vtkCommonCore import vtkPoints,reference
        from vtkmodules.vtkCommonDataModel import vtkCellArray,vtkPolyData,vtkStaticCellLocator
        from vtkmodules.util.numpy_support import numpy_to_vtk,numpy_to_vtkIdTypeArray
        from ..geometry.brep_sampling import _point_to_triangles_dist_vec
        if not np.isfinite(vertices).all() or not np.isfinite(points).all():
            return None
        pts=vtkPoints();pts.SetData(numpy_to_vtk(np.ascontiguousarray(vertices,dtype=np.float64),deep=True))
        cell=vtkCellArray()
        cell.SetData(numpy_to_vtkIdTypeArray(np.arange(0,3*len(faces)+1,3,dtype=np.int64),deep=True),
                     numpy_to_vtkIdTypeArray(np.ascontiguousarray(faces.ravel(),dtype=np.int64),deep=True))
        pd=vtkPolyData();pd.SetPoints(pts);pd.SetPolys(cell)
        locator=vtkStaticCellLocator();locator.SetDataSet(pd);locator.BuildLocator()
        cid=reference(0);sid=reference(0);dist=reference(0.);closest=[0.,0.,0.]
        values=np.empty(len(points),dtype=float)
        for i,p in enumerate(points):
            locator.FindClosestPoint(p,closest,cid,sid,dist)
            if int(cid)<0 or float(dist)<0:return None
            values[i]=float(dist)**.5
        if not np.isfinite(values).all():return None
        # Exact brute-force comparison of the largest reported deviation
        # and spatially separated deterministic samples. If backend-specific
        # numeric behavior is detected, run the existing core implementation.
        ix=np.unique([0,len(points)//2,len(points)-1,int(np.argmax(values))])
        for i in ix:
            best=float("inf")
            for start in range(0,len(faces),65536):
                tri=vertices[faces[start:start+65536]]
                repeated=np.broadcast_to(points[i],tri[:,0].shape)
                d=_point_to_triangles_dist_vec(repeated,tri[:,0],tri[:,1],tri[:,2])
                best=min(best,float(d.min()))
            if not np.isfinite(best) or abs(best-values[i])>max(1e-8,1e-8*best):
                return None
        return values
    except Exception:
        return None


def _surface_distances(points, vertices, faces):
    """Exact distance to target triangles, accelerated by an AABB hierarchy.

    A nearest referenced vertex supplies an upper bound. For each query
    prune subtrees whose bounding box lies farther than that bound. Unlike
    nearest triangle-centre heuristics, long thin triangles cannot be missed.
    """
    from scipy.spatial import cKDTree
    from ..geometry.brep_sampling import _point_to_triangles_dist_vec

    vertices = np.asarray(vertices, dtype=float)
    faces = np.asarray(faces, dtype=np.int64)
    points = np.asarray(points, dtype=float)
    accelerated=_optional_native_surface_distances(points,vertices,faces)
    if accelerated is not None:return accelerated
    tri = vertices[faces]
    if not len(tri):
        raise ValueError("empty target tessellation")
    lower, upper = tri.min(axis=1), tri.max(axis=1)
    nearest = cKDTree(vertices[np.unique(faces)])
    best, _ = nearest.query(points)
    best = np.asarray(best, dtype=float).copy()

    def leaf_eval(qids, ids):
        # Bound peak temporary storage, including for the dense small-mesh
        # path. Test every triangle whose exact AABB bound can beat the
        # nearest referenced vertex; no centroid heuristic is involved.
        for start in range(0, len(qids), 128):
            q = qids[start:start+128]
            p = points[q]
            gap = np.maximum(np.maximum(lower[ids][None,:,:]-p[:,None,:],
                                        p[:,None,:]-upper[ids][None,:,:]),0.)
            possible = np.einsum("ijk,ijk->ij",gap,gap) <= (best[q,None]+1e-9)**2
            pi,ti = np.nonzero(possible)
            if len(pi):
                t = tri[ids[ti]]
                d = _point_to_triangles_dist_vec(p[pi],t[:,0],t[:,1],t[:,2])
                np.minimum.at(best,q[pi],d)

    all_q = np.arange(len(points),dtype=np.int64)
    all_t = np.arange(len(tri),dtype=np.int64)
    if len(tri)<=512:
        leaf_eval(all_q,all_t)
        return best

    centers = (lower + upper) * .5
    nodes = []
    def build(indices):
        lo, hi = lower[indices].min(axis=0), upper[indices].max(axis=0)
        idx = len(nodes)
        nodes.append(None)
        if len(indices)<=64:
            nodes[idx]=(lo,hi,-1,-1,indices)
        else:
            axis=int(np.argmax(np.ptp(centers[indices],axis=0)))
            mid=len(indices)//2
            order=indices[np.argpartition(centers[indices,axis],mid)]
            left,right=build(order[:mid]),build(order[mid:])
            nodes[idx]=(lo,hi,left,right,None)
        return idx

    build(all_t)
    # Batched traversal: evaluate the same exact box lower bounds for
    # all surviving queries at each node. This avoids thousands of tiny
    # per-point heap/NumPy calls without changing the distance result.
    stack=[(0,all_q)]
    while stack:
        idx,q=stack.pop()
        if not len(q):
            continue
        lo,hi,left,right,ids=nodes[idx]
        p=points[q]
        gap=np.maximum(np.maximum(lo-p,p-hi),0.)
        keep=np.einsum("ij,ij->i",gap,gap)<=(best[q]+1e-9)**2
        q=q[keep]
        if not len(q):
            continue
        if ids is not None:
            leaf_eval(q,ids)
        else:
            stack.append((right,q))
            stack.append((left,q))
    return best


def _stats(values):
    return {"samples": len(values), "rms_mm": float(np.sqrt(np.mean(values**2))),
            "p95_mm": float(np.percentile(values, 95)), "p99_mm": float(np.percentile(values, 99)),
            "max_mm": float(np.max(values))}


def mesh_source_metrics(vertices, faces) -> dict[str, Any]:
    """Compute closure, winding, edge-connected bodies and signed volume.

    Pure NumPy/SciPy sparse path; avoids importing heavy modeling modules
    for simple planar STL verification.
    """
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    vertices = np.asarray(vertices, dtype=float)
    faces = np.asarray(faces, dtype=np.int64)
    if len(faces) == 0 or not np.isfinite(vertices).all():
        raise ValueError("invalid mesh input")
    a = np.concatenate([faces[:,0], faces[:,1], faces[:,2]])
    b = np.concatenate([faces[:,1], faces[:,2], faces[:,0]])
    lo, hi = np.minimum(a,b), np.maximum(a,b)
    keys = lo * (len(vertices)+1) + hi
    order = np.argsort(keys, kind="stable")
    starts = np.r_[0, np.flatnonzero(np.diff(keys[order]))+1, len(keys)]
    counts = np.diff(starts)
    slots = starts[:-1][counts==2]
    one, two = order[slots], order[slots+1]
    closed = bool(np.all(counts==2))
    consistent = bool(np.all((a[one] < b[one]) != (a[two] < b[two])))
    nf = len(faces)
    src, dst = one % nf, two % nf
    graph = coo_matrix((np.ones(len(src),dtype=np.int8),(src,dst)), shape=(nf,nf)).tocsr()
    n_components = int(connected_components(graph, directed=False, return_labels=False))
    # Shift origin for numerical stability; signed formula requires closure.
    q = vertices - vertices.mean(axis=0)
    xyz = q[faces]
    volume = float(np.einsum("ij,ij->", xyz[:,0], np.cross(xyz[:,1],xyz[:,2]))/6)
    is_volume = closed and consistent and np.isfinite(volume) and volume > 0
    return {"watertight": closed, "is_volume": bool(is_volume),
            "volume_mm3": volume if is_volume else None,
            "components": n_components}


def verify_source_solid_components(shape, vertices, faces, tolerance_mm):
    """Verify a bijection of separate positively oriented source bodies.

    Identical instances at different placements are independently checked.
    Ambiguous component bounds, mixed cavity/island orientations, missing
    solids, over-budget assemblies and geometry mismatches remain unverified.
    """
    from OCP.TopAbs import TopAbs_SOLID
    from ..reconstructors.void_shells import oriented_source_shells
    from ..geometry.brep_sampling import _extract_brep_triangulation
    if len(faces)>500000:
        return None
    source=oriented_source_shells(vertices,faces)
    targets=list(_map_items(_shape_map(shape,TopAbs_SOLID)))
    if not 2<=len(source)<=100 or len(source)!=len(targets) or any(x["volume"]<=0 for x in source):
        return None
    tol=float(tolerance_mm)
    if not np.isfinite(tol) or tol<=0:return None
    data=[audit_shape(s) for s in targets]
    if any(not a["is_solid"] or a["num_solids"]!=1 or a["num_shells"]!=1 for a in data):
        return None
    used=set();matches=[]
    for i,c in enumerate(source):
        options=[j for j,a in enumerate(data) if
                 np.max(np.abs(c["bbox"]-np.asarray(a["bbox_mm"])))<=tol
                 and abs(c["volume"]-a["volume_mm3"])<=.01*c["volume"]]
        if len(options)!=1 or options[0] in used:
            return None
        j=options[0]
        d=max(.0005,min(.005,tol/10))
        tv,tf=_extract_brep_triangulation(targets[j],linear_deflection=d,angular_deflection=.12)
        if not len(tf):return None
        ids=np.unique(c["faces"])
        sv=np.asarray(vertices)[ids];sf=np.searchsorted(ids,c["faces"])
        forward=_surface_distances(_component_surface_witnesses(sv,sf,count=128),tv,tf)
        reverse=_surface_distances(_component_surface_witnesses(tv,tf,count=128),sv,sf)
        worst=max(float(forward.max()),float(reverse.max()))
        if not np.isfinite(worst) or worst+d>tol:
            return None
        matches.append({"source_component":i,"step_solid":j,
                        "max_sampled_deviation_mm":worst,"tessellation_deflection_mm":d,
                        "mesh_to_step_samples":len(forward),"step_to_mesh_samples":len(reverse),
                        "volume_relative_difference":abs(c["volume"]-data[j]["volume_mm3"])/c["volume"]})
        used.add(j)
    return {"matched_components":len(matches),"components":matches,
            "method":"unique source bounds, signed volume, per-body bidirectional sampled geometry"}



def verify_open_assembly_source_components(shape, vertices, faces, tolerance_mm, *, explicit_mixed_reference=False):
    """Bounded geometric audit of explicit assemblies containing open bodies.

    A total-compound sample can miss a small misplaced or malformed body.
    Use direct STEP component groups only when their count and placement
    uniquely match the original positive source components. Do not guess
    group identity or upgrade an open reference to A/B.
    """
    from OCP.TopoDS import TopoDS_Iterator
    from OCP.BRepBndLib import BRepBndLib
    from OCP.Bnd import Bnd_Box
    from OCP.TopAbs import TopAbs_SOLID
    from ..reconstructors.void_shells import oriented_source_shells
    from ..geometry.brep_sampling import _extract_brep_triangulation
    if len(faces)>(500000 if explicit_mixed_reference else 150000):return None
    source=oriented_source_shells(vertices,faces)
    if not 2<=len(source)<=(50 if explicit_mixed_reference else 20):return None
    if not explicit_mixed_reference and any(c["volume"]<=0 for c in source):return None
    iterator=TopoDS_Iterator(shape)
    targets=[]
    while iterator.More():
        targets.append(iterator.Value());iterator.Next()
    if len(targets)!=len(source):return None
    tol=float(tolerance_mm)
    if not np.isfinite(tol) or tol<=0:return None
    boxes=[]
    for target in targets:
        box=Bnd_Box();BRepBndLib.AddOptimal_s(target,box,False,False)
        boxes.append(np.asarray(bbox_bounds(box)))
    # A unique approximate placement identity (within the gross bounds
    # band) is only a starting point; source geometry is verified next.
    options=[[j for j,b in enumerate(boxes) if np.max(np.abs(c["bbox"]-b))<=2*tol]
             for c in source]
    if any(not js for js in options):
        # Exact direct-group cardinality but no placement candidate within
        # the gross bounds band: at least one intended source component is
        # not represented at its correct location. Fail closed, rather
        # than letting a small missing body escape the global sample.
        return {"matched_components":0,"components":[],
                "all_sampled_geometry_within_tolerance":False,"gross_geometry_mismatch":True,
                "unmatched_source_components":[i for i,js in enumerate(options) if not js],
                "method":"one or more source components lack a direct STEP placement match"}
    if any(len(js)!=1 for js in options) or len({js[0] for js in options})!=len(source):
        return None
    result=[];gross=False
    d=max(.0005,min(.005,tol/10))
    for i,c in enumerate(source):
        j=options[i][0]
        ids=np.unique(c["faces"]);sv=np.asarray(vertices)[ids];sf=np.searchsorted(ids,c["faces"])
        tv,tf=_extract_brep_triangulation(targets[j],linear_deflection=d,angular_deflection=.12)
        if not len(tf):return None
        fwd=_surface_distances(_component_surface_witnesses(sv,sf,count=128),tv,tf)
        rev=_surface_distances(_component_surface_witnesses(tv,tf,count=128),sv,sf)
        forward,reverse=_stats(fwd),_stats(rev)
        bounds=float(np.max(np.abs(c["bbox"]-boxes[j])))
        inward_volume=None
        positive_volume=None
        positive_volume_error=None
        orientation_ok=True
        if c["volume"]>0 and targets[j].ShapeType()==TopAbs_SOLID:
            # Verify native material volume per placement, not just the
            # assembly total. A small missing internal cavity or a wrong
            # positive body must not disappear into the global sampling.
            from OCP.BRepGProp import BRepGProp
            from OCP.GProp import GProp_GProps
            props=GProp_GProps()
            BRepGProp.VolumeProperties_s(targets[j],props,True)
            positive_volume=float(props.Mass())
            positive_volume_error=abs(positive_volume-c["volume"])/c["volume"]
            orientation_ok=bool(np.isfinite(positive_volume) and positive_volume>0
                                and positive_volume_error<=.01)
        if c["volume"]<0:
            # A negative source is retained only as an independently
            # read-back inward closed shell, never positive material.
            from OCP.BRepGProp import BRepGProp
            from OCP.GProp import GProp_GProps
            props=GProp_GProps()
            BRepGProp.VolumeProperties_s(targets[j],props,False,False,False)
            inward_volume=float(props.Mass())
            topology=audit_shape(targets[j])
            orientation_ok=(topology["brep_valid"] and topology["num_solids"]==0
                and topology["free_edges"]==0 and topology["nonmanifold_edges"]==0
                and inward_volume<0
                and abs(inward_volume-c["volume"])<=1e-6*abs(c["volume"]))
        strict=max(forward["max_mm"],reverse["max_mm"])+d<=tol and bounds<=tol and orientation_ok
        unsafe=(max(forward["max_mm"],reverse["max_mm"])>4*tol
                or max(forward["p95_mm"],reverse["p95_mm"])>2*tol or bounds>2*tol or not orientation_ok)
        gross=gross or unsafe
        result.append({"source_component":i,"step_component":j,
                       "source_signed_volume_mm3":float(c["volume"]),
                       "inward_reference_signed_volume_mm3":inward_volume,
                       "positive_solid_volume_mm3":positive_volume,
                       "positive_solid_volume_relative_difference":positive_volume_error,
                       "top_level_solid":targets[j].ShapeType()==TopAbs_SOLID,
                       "source_triangle_count":len(sf),"bbox_max_difference_mm":bounds,
                       "mesh_to_step":forward,"step_to_mesh":reverse,
                       "sampled_geometry_within_tolerance":bool(strict),"gross_geometry_mismatch":bool(unsafe)})
    return {"matched_components":len(result),"components":result,
            "all_sampled_geometry_within_tolerance":all(c["sampled_geometry_within_tolerance"] for c in result),
            "gross_geometry_mismatch":gross,"tessellation_deflection_mm":d,
            "method":"unique direct STEP component bounds and independent per-body bidirectional sampled geometry"}


def audit_delivery(path, mesh=None, tolerance_mm=0.05) -> dict[str, Any]:
    """File-based topology and bidirectional mesh-to-tessellation checks.

    The input MeshData is the normalized/preprocessed mesh; callers that
    need raw-input verification must pass the raw normalized source instead.
    All errors or omitted measurements prevent A/B acceptance.
    """
    import math

    try:
        shape = read_step_shape(path)
        # Native shared topology is useful only after actual STEP readback;
        # per-source component geometry is still evaluated independently.
        source_meta=getattr(mesh,"preprocess_report",{}) or {}
        result=None
        if source_meta.get("source_component_count",0)>1:
            try:
                result=audit_independent_rigid_instances(shape)
            except Exception:
                # An unsupported topology/OCCT binding never weakens the
                # ordinary full-shape verification.
                result=None
        if result is None:
            result = audit_shape(shape)
    except Exception as exc:
        return {"readable": False, "brep_valid": False, "is_solid": False,
                "quality_grade": "F", "error": f"{type(exc).__name__}: {exc}"}

    result["quality_grade"] = "C" if result["brep_valid"] else "F"
    result["quality_reasons"] = []
    if not result["is_solid"]:
        result["quality_reasons"].append("not a fully valid closed solid or solid assembly")
    if result["num_faces"] > 8 and result["triangular_planar_faces"] / result["num_faces"] > 0.8:
        result["quality_reasons"].append("predominantly triangular planar facets; not reconstructed analytic geometry")
    if mesh is None or not result["brep_valid"]:
        result["quality_reasons"].append("source geometric deviation not verified")
        return result
    try:
        from ..geometry.brep_sampling import _extract_brep_triangulation

        preprocessing = getattr(mesh, "preprocess_report", {}) or {}
        result["preprocessing"] = preprocessing
        raw_v = getattr(mesh, "source_vertices", None)
        raw_f = getattr(mesh, "source_faces", None)
        if preprocessing.get("geometry_repair_applied"):
            result["quality_reasons"].append("scan geometry repair was applied; manual verification required")
            if raw_v is not None and raw_f is not None:
                from types import SimpleNamespace
                mesh = SimpleNamespace(vertices=raw_v, faces=raw_f)
            else:
                result["quality_reasons"].append("raw pre-repair reference unavailable")
        deflection = max(0.001, min(0.01, tolerance_mm / 5))
        tessellation_retries=[]
        face_witnesses=[] if result["num_faces"]<=300 else None
        try:
            bv,bf=_extract_brep_triangulation(shape,linear_deflection=deflection,face_witnesses=face_witnesses)
        except ValueError as exc:
            # A coarse OCCT display mesh can omit a genuine narrow
            # annular face although the STEP's exact topology is valid.
            # Retry from a fresh readback at finer resolution, never
            # ignore a missing face or substitute an invented triangle.
            bb=np.asarray(result["bbox_mm"],float)
            bounded=(result["brep_valid"] and result["num_faces"]<=300
                     and len(mesh.faces)<=500000 and np.linalg.norm(bb[3:]-bb[:3])<=100.)
            def recoverable(e):
                return "missing a face" in str(e) or "zero-area tessellation" in str(e)
            if not bounded or not recoverable(exc):raise
            last=exc
            for fine in (max(.0005,min(.001,tolerance_mm/50)),max(.00005,min(.0001,tolerance_mm/500))):
                if fine>=deflection:continue
                tessellation_retries.append({"deflection_mm":deflection,"error":str(last)})
                shape=read_step_shape(path)
                face_witnesses=[] if result["num_faces"]<=300 else None
                try:
                    bv,bf=_extract_brep_triangulation(shape,linear_deflection=fine,
                                                     face_witnesses=face_witnesses)
                    deflection=fine
                    break
                except ValueError as retry:
                    if not recoverable(retry):raise
                    last=retry;deflection=fine
            else:
                raise last
            result["tessellation_retries"]=tessellation_retries
        if not len(bf):
            raise ValueError("STEP tessellation empty")
        if face_witnesses is not None and len(face_witnesses)!=result["num_faces"]:
            raise ValueError("Native face witness count differs from STEP face count")
        m = mesh_source_metrics(mesh.vertices,mesh.faces)
        source_samples=_sample_surface(mesh.vertices,mesh.faces)
        source_detail=_spatial_triangle_witnesses(mesh.vertices,mesh.faces)
        source_samples=np.vstack([source_samples,source_detail])
        forward = _surface_distances(source_samples, bv, bf)
        reverse_detail=_spatial_triangle_witnesses(bv,bf)
        reverse_samples=np.vstack([_sample_surface(bv,bf),reverse_detail])
        if face_witnesses:
            reverse_samples=np.vstack([reverse_samples,np.asarray(face_witnesses)])
        reverse = _surface_distances(reverse_samples, mesh.vertices, mesh.faces)
        coarse=None
        refinements=[]
        bounds_in = np.r_[np.min(mesh.vertices, axis=0), np.max(mesh.vertices, axis=0)]
        bbox_diff=float(np.max(np.abs(bounds_in-np.asarray(result["bbox_mm"]))))
        measured=max(float(forward.max()),float(reverse.max()))
        # Geometry fidelity and topology are independent: a bounded
        # open source reference near the sampling allowance deserves the
        # same finer tessellation check, without becoming a solid grade.
        bounded_reference=(result["brep_valid"] and result["num_faces"]<=300
                           and len(mesh.faces)<=150000)
        if (((result["is_solid"] and not result["quality_reasons"]) or bounded_reference)
                and bbox_diff<=tolerance_mm and measured+deflection>tolerance_mm
                and measured<=tolerance_mm+deflection):
            # A borderline result is not a reason to relax the required
            # error. Resolve tessellation uncertainty with a finer mesh
            # and the exact same source samples; retain reverse witnesses
            # from all earlier meshes as a conservative check.
            limits=[(max(.0005,min(.002,tolerance_mm/25)),.08)]
            if result["num_faces"]<=100 and len(mesh.faces)<=20000:
                limits.append((max(.0001,min(.0005,tolerance_mm/100)),.04))
            for fine,angle in limits:
                measured=max(float(forward.max()),float(reverse.max()))
                if fine>=deflection or measured+deflection<=tolerance_mm or measured>tolerance_mm+deflection:
                    break
                stage={"deflection_mm":deflection,"mesh_to_step":_stats(forward),
                       "step_to_mesh":_stats(reverse)}
                fine_witnesses=[] if result["num_faces"]<=300 else None
                fv,ff=_extract_brep_triangulation(shape,linear_deflection=fine,angular_deflection=angle,
                                                 face_witnesses=fine_witnesses)
                if not len(ff):
                    break
                if coarse is None:
                    coarse=stage
                refinements.append(stage)
                forward=_surface_distances(source_samples,fv,ff)
                detail=_spatial_triangle_witnesses(fv,ff)
                refined_samples=np.vstack([_sample_surface(fv,ff),detail])
                if fine_witnesses:refined_samples=np.vstack([refined_samples,np.asarray(fine_witnesses)])
                reverse=np.concatenate([reverse,_surface_distances(refined_samples,mesh.vertices,mesh.faces)])
                deflection=fine
        bounds_in = np.r_[np.min(mesh.vertices, axis=0), np.max(mesh.vertices, axis=0)]
        result["deviation"] = {
            "method": "deterministic bidirectional sampled point-to-triangle; not continuous Hausdorff",
            "reference": "normalized source before optional repair" if raw_v is not None and raw_f is not None else "provided normalized mesh", "brep_tessellation_deflection_mm": deflection,
            "mesh_to_step": _stats(forward), "step_to_mesh": _stats(reverse),
            "native_face_witness_count":len(face_witnesses or []),
            "source_spatial_triangle_witness_count":len(source_detail),
            "step_spatial_triangle_witness_count":len(reverse_detail),
            "bbox_max_difference_mm": float(np.max(np.abs(bounds_in-np.asarray(result["bbox_mm"])))),
            "source_watertight": m["watertight"],
            "source_volume_mm3": m["volume_mm3"],
        }
        if coarse is not None:
            result["deviation"]["coarse_tessellation"]=coarse
            result["deviation"]["refinement_steps"]=refinements
        if m["is_volume"] and m["volume_mm3"] > 1e-12:
            result["deviation"]["volume_relative_difference"] = abs(result["volume_mm3"]-m["volume_mm3"])/m["volume_mm3"]
        else:
            result["deviation"]["volume_relative_difference"] = None
        errs = result["deviation"]
        source_conformance=preprocessing.get("source_topology_conformance") or {}
        conformance_allowance=float(source_conformance.get("bounded_geometry_change_mm",0.))
        limit=min(1.e-5,tolerance_mm*.001)
        if source_conformance:
            # For binary-STL float32 coordinates the original indexed
            # triangle positions carry a measured serialization ULP.
            # Each claimed departure still has to be bounded both by
            # that proof and the absolute tiny fraction of the original
            # requested tolerance. Charge the observed bound to the
            # same strict final delivery error, not a wider QA threshold.
            ulp=float(source_conformance.get("serialized_coordinate_ulp_mm",0.))
            chain_limit=float(source_conformance.get("chain_departure_limit_mm",limit))
            if not np.isfinite(ulp) or ulp<0 or not np.isfinite(chain_limit) or chain_limit<0:
                raise ValueError("unbounded source topology conformance")
            if ulp>0:
                if (source_conformance.get("method")!="source_opposite_collinear_boundary_chain_subdivision"
                    or source_conformance.get("new_vertices")!=0 or source_conformance.get("filled_holes")!=0
                    or source_conformance.get("result_boundary_edges")!=0 or not source_conformance.get("source_winding_preserved")):
                    raise ValueError("invalid source serialization proof")
                limit=max(limit,min(ulp,tolerance_mm*.001,5.e-5))
            limit=min(limit,chain_limit)
            foldback=source_conformance.get("serialized_foldback")
            if foldback is not None:
                # A second normalization has its own binary serialization
                # proof. Only an isolated, boundary-preserving diagonal
                # change is eligible; the full additive observed bound is
                # still charged to the *same* strict final STEP tolerance.
                old_bound=float(source_conformance.get("pre_foldback_bounded_geometry_change_mm",float("inf")))
                new_bound=float(foldback.get("bounded_geometry_change_mm",float("inf")))
                offset_limit=min(ulp,tolerance_mm*.0005,2.5e-5)
                patches=foldback.get("patches",[])
                if (ulp<=0 or not np.isfinite(old_bound) or not 0<=old_bound<=limit
                        or not np.isfinite(new_bound) or not 0<new_bound<=offset_limit
                        or foldback.get("method")!="isolated_serialized_foldback_diagonal_flip"
                        or foldback.get("new_vertices")!=0 or foldback.get("removed_faces")!=0
                        or foldback.get("filled_holes")!=0 or not foldback.get("preserved_oriented_patch_boundaries")
                        or not 1<=len(patches)<=32
                        or not 0<=float(foldback.get("area_relative_difference",float("inf")))<=1e-7
                        or not 0<=float(foldback.get("signed_volume_relative_difference",float("inf")))<=1e-7):
                    raise ValueError("invalid source foldback serialization proof")
                patch_bounds=[float(x.get("max_bidirectional_bound_mm",float("inf"))) for x in patches]
                if (not all(np.isfinite(x) and 0<x<=offset_limit for x in patch_bounds)
                        or abs(max(patch_bounds)-new_bound)>1e-12
                        or abs(conformance_allowance-old_bound-new_bound)>1e-12):
                    raise ValueError("unbounded source foldback serialization proof")
                limit=min(2*ulp,tolerance_mm*.001,5.e-5)
        if not np.isfinite(conformance_allowance) or conformance_allowance<0 or conformance_allowance>limit:
            raise ValueError("unbounded source topology conformance")
        if source_conformance:
            errs["source_topology_conformance_allowance_mm"]=conformance_allowance
            errs["reference"]="source edge subdivisions with bounded serialization roundoff; no filled source boundary"
            if source_conformance.get("serialized_foldback"):
                errs["reference"]+="; isolated source foldback diagonal flip, additive geometry bound"
        if not m["is_volume"]:
            result["quality_reasons"].append("source is not a closed oriented volume")
        # Conservative sampled gate; metrics remain distinct from proof of manufacturing accuracy.
        if not all(math.isfinite(x) for x in [float(forward.max()),float(reverse.max()),errs["bbox_max_difference_mm"]]):
            result["quality_reasons"].append("nonfinite deviation")
        elif max(forward.max(), reverse.max()) + deflection + conformance_allowance > tolerance_mm:
            result["quality_reasons"].append("sampled bidirectional deviation exceeds tolerance")
        if errs["bbox_max_difference_mm"] > tolerance_mm:
            result["quality_reasons"].append("bounding box exceeds tolerance")
        if errs["volume_relative_difference"] is None or errs["volume_relative_difference"] > 0.01:
            result["quality_reasons"].append("source volume unavailable or differs by more than 1%")
        # Multiple bodies require separate identity/quantity verification, not an aggregate grade.
        source_components = m["components"]
        errs["source_connected_components"] = source_components
        if source_components != 1 or result["num_solids"] != 1:
            identity=None
            if (result["is_solid"] and m["is_volume"] and result["num_solids"]==1
                    and source_components>1 and not preprocessing.get("geometry_repair_applied")):
                from ..reconstructors.void_shells import verify_source_void_shells
                identity=verify_source_void_shells(shape,mesh.vertices,mesh.faces,tolerance_mm)
            if identity is not None:
                result["source_shell_identity"]=identity
            elif (result["is_solid"] and m["is_volume"] and source_components==result["num_solids"]
                  and not preprocessing.get("geometry_repair_applied")):
                assembly=verify_source_solid_components(shape,mesh.vertices,mesh.faces,tolerance_mm)
                if assembly is not None:
                    identity=assembly
                    result["source_solid_identity"]=assembly
            if identity is None:
                result["quality_reasons"].append("multi-component identity has not been verified")
        if (not result["is_solid"] and m["is_volume"] and source_components>1
                and preprocessing.get("source_component_count")==source_components
                and not preprocessing.get("geometry_repair_applied")):
            reference_identity=verify_open_assembly_source_components(shape,mesh.vertices,mesh.faces,tolerance_mm,
                explicit_mixed_reference=bool(preprocessing.get("explicit_mixed_reference")))
            if reference_identity is not None:
                result["source_reference_component_identity"]=reference_identity
                if reference_identity["gross_geometry_mismatch"]:
                    result["quality_reasons"].append("one or more assembly reference components grossly mismatch the source")
            else:
                result["quality_reasons"].append("open assembly component identity could not be verified")
        if not result["quality_reasons"]:
            result["quality_grade"] = "A" if result["analytic_area_ratio"] >= 0.999999 else "B"
    except Exception as exc:
        result["quality_reasons"].append(f"deviation verification failed: {type(exc).__name__}: {exc}")
    # A direct audit must enforce the same diagnostic F status as the
    # assembly caller; aggregate samples cannot hide a failed prototype.
    if source_meta.get("explicit_mixed_reference"):
        identity=result.get("source_reference_component_identity") or result.get("source_solid_identity")
        if (not identity or identity.get("matched_components")!=source_meta.get("source_component_count")
                or identity.get("all_sampled_geometry_within_tolerance") is False):
            result["quality_grade"]="F"
            result["source_reference_unsafe"]=True
            result["quality_reasons"].append("explicit reference assembly failed independent per-component source verification")
    return result


def try_promote_closed_shell(path, mesh, cfg, *, verified_audit=None) -> bool:
    """Promote one already-closed source-backed shell, without closing a gap.

    No new faces, tolerances, sewing or Boolean operations are introduced.
    Commit the alternate STEP only after geometry and topology survive a
    second independent readback and the volume matches the source mesh.
    Named region/assembly exports are deliberately excluded.
    """
    if mesh is None or cfg.step_export_style != "single_solid":
        return False
    if getattr(mesh,"preprocess_report",{}).get("geometry_repair_applied"):
        return False
    try:
        import os
        import tempfile
        from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeSolid
        from OCP.BRepLib import BRepLib
        from OCP.TopAbs import TopAbs_FACE, TopAbs_SHELL
        from ..core.occ_compat import as_shell
        from .step_exporter import export_step

        shape = read_step_shape(path)
        original = audit_shape(shape)
        if (not original["brep_valid"] or original["num_solids"] != 0 or
                original["num_shells"] != 1 or original["free_edges"] != 0 or
                original["nonmanifold_edges"] != 0):
            return False
        shell = as_shell(next(_map_items(_shape_map(shape, TopAbs_SHELL))))
        if not shell.Closed() or _shape_map(shell,TopAbs_FACE).Extent() != original["num_faces"]:
            return False
        source = mesh_source_metrics(mesh.vertices, mesh.faces)
        if not source["is_volume"] or source["components"] != 1:
            return False
        solid = BRepBuilderAPI_MakeSolid(shell).Solid()
        if not BRepLib.OrientClosedSolid_s(solid):
            return False
        before = audit_shape(solid)
        if not before["is_solid"]:
            return False
        if abs(before["volume_mm3"] - source["volume_mm3"]) > source["volume_mm3"] * 0.01:
            return False
        path = Path(path)
        fd,tmp = tempfile.mkstemp(prefix="mesh2step_closed_",suffix=".step",dir=path.parent)
        os.close(fd)
        try:
            export_step(solid,tmp,use_xde=False,step_schema=cfg.step_schema)
            after = audit_step(tmp)
            if not after.get("is_solid"):
                return False
            if any(after[k] != original[k] for k in ("num_faces","num_edges","surface_types")):
                return False
            area_delta=abs(after["surface_area_mm2"]-original["surface_area_mm2"])
            volume_delta=abs(after["volume_mm3"]-before["volume_mm3"])
            if max(abs(a-b) for a,b in zip(after["bbox_mm"],original["bbox_mm"])) > 1e-5:
                return False
            if (area_delta > max(1e-7,original["surface_area_mm2"]*1e-6)
                    or volume_delta > max(1e-7,before["volume_mm3"]*1e-6)):
                # Complex trimmed surfaces can change their integration
                # results slightly during an otherwise geometric-equivalent
                # STEP roundtrip. Do not accept by mass tolerance alone:
                # retain the exact topology and verify both surfaces at a
                # finer deflection under a separate small error budget.
                if area_delta > max(1e-7,original["surface_area_mm2"]*1e-4):
                    return False
                from ..geometry.brep_sampling import _extract_brep_triangulation
                limit=min(.005,float(cfg.rms_threshold_mm)*.1)
                defl=min(.001,limit/5)
                a,af=_extract_brep_triangulation(shape,linear_deflection=defl,angular_deflection=.1)
                b,bf=_extract_brep_triangulation(read_step_shape(tmp),linear_deflection=defl,angular_deflection=.1)
                if not len(af) or not len(bf):
                    return False
                wa=np.vstack([_sample_surface(a,af,512),_spatial_triangle_witnesses(a,af)])
                wb=np.vstack([_sample_surface(b,bf,512),_spatial_triangle_witnesses(b,bf)])
                worst=max(_surface_distances(wa,b,bf).max(),
                          _surface_distances(wb,a,af).max())
                if not np.isfinite(worst) or worst+2*defl>limit:
                    return False
                # An accurately reconstructed complex trim can change
                # native volume integration during serialization even
                # when its actual roundtrip geometry is almost identical.
                # Do not simply widen a roundtrip mass tolerance. When
                # that mass gate fails, require a strictly better match
                # to the independently measured source volume AND a
                # complete final source A/B audit before replacing.
                if volume_delta > max(1e-7,before["volume_mm3"]*1e-4):
                    if abs(after["volume_mm3"]-source["volume_mm3"]) >= abs(before["volume_mm3"]-source["volume_mm3"]):
                        return False
                    final=audit_delivery(tmp,mesh,cfg.rms_threshold_mm)
                    if (final.get("quality_grade") not in ("A","B") or not final.get("is_solid")
                            or final.get("num_solids")!=1 or final.get("free_edges") or final.get("invalid_faces")
                            or any(final.get(k)!=original[k] for k in ("num_faces","num_edges","surface_types"))):
                        return False
                    final["closed_shell_source_roundtrip"]={
                        "initial_solid_native_volume_mm3":before["volume_mm3"],
                        "final_solid_native_volume_mm3":after["volume_mm3"],
                        "source_volume_mm3":source["volume_mm3"],
                        "roundtrip_sampled_max_mm":float(worst),
                        "roundtrip_tessellation_deflection_mm":defl,
                        "roundtrip_tolerance_mm":limit}
                    os.replace(tmp,path)
                    if verified_audit is not None:
                        verified_audit.update(final)
                    return True
            os.replace(tmp,path)
            return True
        finally:
            Path(tmp).unlink(missing_ok=True)
    except Exception:
        return False


def try_repair_source_intersection_readback(path, mesh, cfg, initial):
    """Normalize residual exact cylinder intersections after STEP roundtrip.

    Preserve the initial file unless an independently read-back candidate
    retains all faces, closes into a single valid source-supported solid,
    and passes the normal sampled delivery gate.
    """
    if (mesh is None or cfg.step_export_style != "single_solid"
            or getattr(mesh, "preprocess_report", {}).get("geometry_repair_applied")
            or not initial.get("brep_valid") or initial.get("num_solids")
            or not 0 < initial.get("free_edges", 0) <= 40
            or initial.get("nonmanifold_edges")):
        return None
    import os
    import tempfile
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Sewing, BRepBuilderAPI_MakeSolid
    from OCP.BRepLib import BRepLib
    from OCP.TopAbs import TopAbs_SHELL
    from ..core.occ_compat import as_shell
    from ..reconstructors.shared_edge import try_source_intersection_repair
    from .step_exporter import export_step
    try:
        source = mesh_source_metrics(mesh.vertices, mesh.faces)
        if not source["is_volume"] or source["components"] != 1:
            return None
        repaired = try_source_intersection_repair(read_step_shape(path), mesh, cfg)
        if repaired is None:
            return None
        faces, count = repaired
        sew = BRepBuilderAPI_Sewing(float(cfg.sewing_tolerance_mm))
        for face in faces:
            sew.Add(face)
        sew.Perform()
        shape = sew.SewedShape()
        intermediate = audit_shape(shape)
        if (not intermediate["brep_valid"] or intermediate["free_edges"]
                or intermediate["nonmanifold_edges"] or intermediate["num_shells"] != 1
                or intermediate["num_faces"] != initial["num_faces"]
                or intermediate["surface_types"] != initial["surface_types"]):
            return None
        shell = as_shell(next(_map_items(_shape_map(shape, TopAbs_SHELL))))
        solid = BRepBuilderAPI_MakeSolid(shell).Solid()
        if not BRepLib.OrientClosedSolid_s(solid):
            return None
        audit = audit_shape(solid)
        if (not audit["is_solid"] or audit["num_faces"] != initial["num_faces"]
                or abs(audit["volume_mm3"] - source["volume_mm3"]) > .01 * source["volume_mm3"]):
            return None
        path = Path(path)
        with tempfile.TemporaryDirectory(dir=path.parent) as root:
            temp = Path(root) / "source_intersection_repair.step"
            export_step(solid, temp, use_xde=False, step_schema=cfg.step_schema)
            final = audit_delivery(temp, mesh, cfg.rms_threshold_mm)
            if (final.get("quality_grade") not in ("A", "B")
                    or final.get("surface_types") != initial["surface_types"]
                    or final.get("num_faces") != initial["num_faces"]):
                return None
            os.replace(temp, path)
            final["source_intersection_repair"] = {"replaced_chains": count,
                "initial_free_edges": initial["free_edges"]}
            return final
    except Exception:
        return None
