"""Conservative repair of a verified open reference after native sewing.

Never replace a missing tessellation with invented triangles. A read-back
face which OCCT cannot tessellate may be restored only from one uniquely
matching pre-sew native face, and only if a fresh STEP audit accepts all
faces and the source geometry. These helpers do not create solids.
"""
from __future__ import annotations

from collections import defaultdict, deque
import numpy as np


def pack_orientable_reference(faces, max_isolated_conflicts=2):
    """Preserve safe connected OPEN_SHELL patches with original edge IDs.

    A face on an inconsistent orientation cycle may remain an independent
    reference face, never be deleted. Reject excessive conflicts. Every shell
    and the final candidate must still pass native validation.
    """
    from OCP.BRep import BRep_Builder, BRep_Tool
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FORWARD, TopAbs_REVERSED
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS_Compound, TopoDS_Shell
    from ..core.occ_compat import as_edge
    try:
        from OCP.TopTools import TopTools_IndexedMapOfShape as IndexedMap
    except ImportError:
        from OCP.collections import IndexedMap_TopoDS_Shape_TopTools_ShapeMapHasher as IndexedMap

    index = IndexedMap()
    occurrences = defaultdict(list)
    for i, face in enumerate(faces):
        exp = TopExp_Explorer(face, TopAbs_EDGE)
        while exp.More():
            edge = as_edge(exp.Current())
            if not BRep_Tool.Degenerated_s(edge):
                occurrences[index.Add(edge)].append((i, edge.Orientation()))
            exp.Next()
    graph = defaultdict(list)
    isolated = set()
    for uses in occurrences.values():
        if len(uses) == 1:
            continue
        if len(uses) != 2 or any(o not in (TopAbs_FORWARD, TopAbs_REVERSED) for _, o in uses):
            return None
        (a, oa), (b, ob) = uses
        if a == b:
            if oa == ob:
                return None
            continue
        graph[a].append((b, oa == ob))
        graph[b].append((a, oa == ob))

    def components():
        seen = set()
        groups = []
        conflicts = set()
        for root in range(len(faces)):
            if root in seen or root in isolated:
                continue
            parity = {root: False}
            queue = deque([root])
            while queue:
                a = queue.popleft()
                for b, opposite in graph[a]:
                    if b in isolated:
                        continue
                    value = parity[a] ^ opposite
                    if b in parity:
                        if parity[b] != value:
                            conflicts.add(tuple(sorted((a, b))))
                    else:
                        parity[b] = value
                        queue.append(b)
            seen.update(parity)
            groups.append(parity)
        return groups, sorted(conflicts)

    while True:
        groups, conflicts = components()
        if not conflicts:
            break
        if len(isolated) >= max_isolated_conflicts:
            return None
        a, b = conflicts[0]
        # Keep the more connected face in the shell. The other face is
        # still present and audited independently, not silently dropped.
        isolated.add(min((a, b), key=lambda i: (len(graph[i]), i)))

    builder = BRep_Builder()
    result = TopoDS_Compound()
    builder.MakeCompound(result)
    flipped = 0
    for parity in groups:
        if len(parity) == 1:
            builder.Add(result, faces[next(iter(parity))])
            continue
        if sum(parity.values()) > len(parity) / 2:
            parity = {i: not v for i, v in parity.items()}
        shell = TopoDS_Shell()
        builder.MakeShell(shell)
        for i, reverse in parity.items():
            builder.Add(shell, faces[i].Reversed() if reverse else faces[i])
        if not BRepCheck_Analyzer(shell).IsValid():
            return None
        flipped += sum(parity.values())
        builder.Add(result, shell)
    for i in sorted(isolated):
        builder.Add(result, faces[i])
    if not BRepCheck_Analyzer(result).IsValid():
        return None
    return result, {"isolated_orientation_conflicts": len(isolated), "reoriented_faces": flipped}


def recover_missing_native_faces(path, original_faces, precision, max_faces=3):
    """Restore uniquely identified native faces on a failed read-back reference."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepGProp import BRepGProp
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.Bnd import Bnd_Box
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopLoc import TopLoc_Location
    from ..core.occ_compat import as_face, bbox_bounds
    from ..geometry.brep_sampling import _get_triangulation
    from .step_audit import _shape_map, _map_items, read_step_shape

    shape = read_step_shape(path)
    faces = [as_face(f) for f in _map_items(_shape_map(shape, TopAbs_FACE))]
    if len(faces) != len(original_faces):
        return None
    mesher = BRepMesh_IncrementalMesh(shape, 0.01, False, 0.18, True)
    if not mesher.IsDone():
        return None
    missing = []
    for i, face in enumerate(faces):
        tri = _get_triangulation(face, TopLoc_Location())
        if tri is None or tri.NbNodes() < 3 or tri.NbTriangles() <= 0:
            missing.append(i)
    if not 1 <= len(missing) <= max_faces:
        return None

    def metrics(face):
        box = Bnd_Box()
        BRepBndLib.AddOptimal_s(face, box, False, False)
        props = GProp_GProps()
        BRepGProp.SurfaceProperties_s(face, props, 1e-4)
        adap = BRepAdaptor_Surface(face)
        kind = str(adap.GetType()).split(".")[-1]
        def xyz(p):
            return np.array([p.X(),p.Y(),p.Z()],dtype=float)
        def axis(s):
            a=s.Axis()
            return xyz(a.Location()),xyz(a.Direction())
        # Bounds and area alone are not a proof of identical support.
        # Match the actual analytic surface in addition to the trim metrics.
        if kind=="GeomAbs_Plane":
            pt,d=axis(adap.Plane())
            support=(pt,d)
        elif kind=="GeomAbs_Cylinder":
            cylinder=adap.Cylinder();pt,d=axis(cylinder)
            support=(pt,d,float(cylinder.Radius()))
        elif kind=="GeomAbs_Cone":
            cone=adap.Cone();_,d=axis(cone)
            support=(xyz(cone.Apex()),d,abs(float(cone.SemiAngle())))
        elif kind=="GeomAbs_Sphere":
            sphere=adap.Sphere()
            support=(xyz(sphere.Location()),float(sphere.Radius()))
        elif kind=="GeomAbs_Torus":
            torus=adap.Torus();pt,d=axis(torus)
            support=(pt,d,float(torus.MajorRadius()),float(torus.MinorRadius()))
        else:
            return kind,np.asarray(bbox_bounds(box)),abs(float(props.Mass())),None
        return kind,np.asarray(bbox_bounds(box)),abs(float(props.Mass())),support

    def same_support(kind,a,b):
        if a is None or b is None:
            return False
        # Sewing can update edge tolerances, not the analytic support.
        # Require a much tighter support identity than trim-envelope match.
        tol=max(1e-7,min(1e-5,precision*.01))
        if kind=="GeomAbs_Sphere":
            return np.linalg.norm(a[0]-b[0])<=tol and abs(a[1]-b[1])<=tol
        if abs(float(a[1]@b[1]))<1-1e-10:
            return False
        if kind=="GeomAbs_Plane":
            return abs(float((a[0]-b[0])@b[1]))<=tol
        if kind=="GeomAbs_Cylinder":
            return np.linalg.norm(np.cross(a[0]-b[0],b[1]))<=tol and abs(a[2]-b[2])<=tol
        if kind=="GeomAbs_Cone":
            return np.linalg.norm(a[0]-b[0])<=tol and abs(a[2]-b[2])<=1e-8
        if kind=="GeomAbs_Torus":
            return np.linalg.norm(a[0]-b[0])<=tol and max(abs(a[2]-b[2]),abs(a[3]-b[3]))<=tol
        return False

    before = [metrics(f) for f in original_faces]
    after = [metrics(f) for f in faces]
    def compatible(a, b):
        return (a[0] == b[0] and b[2] > 0 and abs(a[2] - b[2]) < .01 * b[2]
                and np.max(np.abs(a[1] - b[1])) < 10 * precision
                and same_support(a[0],a[3],b[3]))
    used = set()
    for i in missing:
        matches = [j for j, a in enumerate(before) if compatible(after[i], a)]
        if len(matches) != 1 or matches[0] in used:
            return None
        j = matches[0]
        # Do not duplicate a pre-sew face that also matches a surviving
        # read-back face; the restoration has to be one-to-one.
        if [k for k, a in enumerate(after) if compatible(a, before[j])] != [i]:
            return None
        used.add(j)
        faces[i] = original_faces[j]

    packed = pack_orientable_reference(faces)
    if packed is None:
        return None
    shape, evidence = packed
    evidence["restored_unmeshed_faces"] = len(missing)
    return shape, evidence
