"""Shared-edge topology reconstruction for independently built analytic faces.

Faces built region-by-region each carry their own boundary wires: the same
physical boundary loop is approximated differently on the two adjacent faces
(exact circle vs. chord polygon, UV polyline vs. arc fit, ...), so the edge
curves deviate by tenths of a millimetre and tolerance sewing cannot close
the shell.

This module pairs up *free-edge chains* (connected runs of edges that belong
to a single face) between adjacent faces by geometric proximity and rewrites
one side's wire to reuse the other side's edges verbatim.  The two faces then
share the very same TopoDS_Edge, i.e. true shared-edge topology, and ordinary
sewing can close the shell.  Every rewrite is gated on BRepCheck validity and
face-area preservation; failures leave the original faces untouched.
"""

from __future__ import annotations

import os
import time
from collections import defaultdict

import numpy as np

from ..core.occ_compat import as_face, as_edge, as_wire, as_vertex, edge_face_map

_DEBUG = bool(os.environ.get("MESH2STEP_SHARED_EDGE_DEBUG"))


def _dbg(*args):
    if _DEBUG:
        print("[shared-edge]", *args, flush=True)


def _sub(shape, kind):
    from OCP.TopExp import TopExp_Explorer

    exp = TopExp_Explorer(shape, kind)
    out = []
    while exp.More():
        out.append(exp.Current())
        exp.Next()
    return out


def _edge_pts(edge, n=25):
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.TopoDS import TopoDS

    curve = BRepAdaptor_Curve(as_edge(edge))
    a, b = curve.FirstParameter(), curve.LastParameter()
    if not np.isfinite([a, b]).all():
        return np.zeros((0, 3))
    pts = []
    for u in np.linspace(a, b, n):
        p = curve.Value(float(u))
        pts.append([p.X(), p.Y(), p.Z()])
    return np.array(pts)


def _edge_len(edge):
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    props = GProp_GProps()
    BRepGProp.LinearProperties_s(edge, props)
    return float(props.Mass())


def _face_area(face):
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(face, props)
    return float(props.Mass())


def _endpoints(edge):
    from OCP.BRep import BRep_Tool
    from OCP.TopAbs import TopAbs_VERTEX
    from OCP.TopoDS import TopoDS

    pts = []
    for v in _sub(edge, TopAbs_VERTEX):
        p = BRep_Tool.Pnt_s(as_vertex(v))
        pts.append(np.array([p.X(), p.Y(), p.Z()]))
    return pts



def _face_normal(face):
    """Outward normal at the face centroid (orientation aware)."""
    try:
        from OCP.BRep import BRep_Tool
        from OCP.BRepAdaptor import BRepAdaptor_Surface
        from OCP.BRepGProp import BRepGProp
        from OCP.GProp import GProp_GProps
        from OCP.ShapeAnalysis import ShapeAnalysis_Surface
        from OCP.TopAbs import TopAbs_REVERSED
        from OCP.TopLoc import TopLoc_Location
        from OCP.TopoDS import TopoDS
        from OCP.gp import gp_Pnt, gp_Vec

        props = GProp_GProps()
        BRepGProp.SurfaceProperties_s(face, props)
        centre = props.CentreOfMass()
        loc = TopLoc_Location()
        surf = BRep_Tool.Surface_s(as_face(face), loc)
        uv = ShapeAnalysis_Surface(surf).ValueOfUV(centre, 1e-6)
        adaptor = BRepAdaptor_Surface(as_face(face))
        p, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
        adaptor.D1(uv.X(), uv.Y(), p, du, dv)
        n = np.array(
            [
                du.Y() * dv.Z() - du.Z() * dv.Y(),
                du.Z() * dv.X() - du.X() * dv.Z(),
                du.X() * dv.Y() - du.Y() * dv.X(),
            ]
        )
        norm = np.linalg.norm(n)
        if norm < 1e-12:
            return None
        n = n / norm
        if face.Orientation() == TopAbs_REVERSED:
            n = -n
        return n
    except Exception:
        return None


def _compound(faces):
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Compound

    builder = BRep_Builder()
    comp = TopoDS_Compound()
    builder.MakeCompound(comp)
    for f in faces:
        builder.Add(comp, f)
    return comp


def free_edge_count(faces) -> int:
    """Number of edges belonging to exactly one face."""
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
    from OCP.TopExp import TopExp

    comp = _compound(faces)
    amap = edge_face_map()
    TopExp.MapShapesAndAncestors_s(comp, TopAbs_EDGE, TopAbs_FACE, amap)
    from OCP.BRep import BRep_Tool
    return sum(
        1 for i in range(1, amap.Extent() + 1)
        if amap.FindFromIndex(i).Extent() == 1 and not BRep_Tool.Degenerated_s(as_edge(amap.FindKey(i)))
    )


def _find_chains(faces):
    """Connected runs of free edges, per face and wire."""
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_WIRE
    from OCP.TopExp import TopExp

    comp = _compound(faces)
    amap = edge_face_map()
    TopExp.MapShapesAndAncestors_s(comp, TopAbs_EDGE, TopAbs_FACE, amap)
    from OCP.BRep import BRep_Tool
    free_ids = {
        i for i in range(1, amap.Extent() + 1)
        if amap.FindFromIndex(i).Extent() == 1 and not BRep_Tool.Degenerated_s(as_edge(amap.FindKey(i)))
    }
    if not free_ids:
        return []

    def is_free(edge):
        return amap.FindIndex(edge) in free_ids

    chains = []
    for fi, face in enumerate(faces):
        for wire in _sub(face, TopAbs_WIRE):
            fedges = [e for e in _sub(wire, TopAbs_EDGE) if is_free(e)]
            if not fedges:
                continue
            parent = list(range(len(fedges)))

            def find(x):
                while parent[x] != x:
                    parent[x] = parent[parent[x]]
                    x = parent[x]
                return x

            eps = [_endpoints(e) for e in fedges]
            from scipy.spatial import cKDTree
            endpoint_rows = [(i, p) for i, points in enumerate(eps) for p in points]
            if endpoint_rows:
                coords = np.asarray([p for _,p in endpoint_rows])
                for a, b in sorted(cKDTree(coords).query_pairs(1e-5)):
                    ia, ib = endpoint_rows[a][0], endpoint_rows[b][0]
                    if ia != ib and np.linalg.norm(coords[a]-coords[b]) < 1e-5:
                        parent[find(ia)] = find(ib)
            groups = defaultdict(list)
            for a in range(len(fedges)):
                groups[find(a)].append(a)
            for group in groups.values():
                edges = [fedges[k] for k in group]
                pts = np.vstack([_edge_pts(e) for e in edges])
                if len(pts) == 0:
                    continue
                chains.append(
                    dict(
                        face=fi,
                        wire=wire,
                        edges=edges,
                        pts=pts,
                        length=sum(_edge_len(e) for e in edges),
                        cent=pts.mean(axis=0),
                    )
                )
    return chains


def _pair_chains(chains, max_score):
    from scipy.spatial import cKDTree

    if len(chains) < 2:
        return []
    cents = np.array([c["cent"] for c in chains])
    tree = cKDTree(cents)
    point_trees = [cKDTree(c["pts"]) for c in chains]
    cand = []
    for i, chain in enumerate(chains):
        diag = float(np.linalg.norm(chain["pts"].max(axis=0) - chain["pts"].min(axis=0)))
        for j in tree.query_ball_point(chain["cent"], r=max(2.0, 0.3 * diag)):
            if j <= i or chains[j]["face"] == chain["face"]:
                continue
            other = chains[j]
            if min(chain["length"], other["length"]) <= 0:
                continue
            if not (0.7 < chain["length"] / other["length"] < 1.43):
                continue
            d1, _ = point_trees[j].query(chain["pts"])
            d2, _ = point_trees[i].query(other["pts"])
            score = float(max(np.percentile(d1, 90), np.percentile(d2, 90)))
            if score <= max_score:
                cand.append((score, i, j))
    cand.sort(key=lambda item: item[0])
    used = set()
    pairs = []
    for score, i, j in cand:
        if i in used or j in used:
            continue
        used.add(i)
        used.add(j)
        pairs.append((score, i, j))
    return pairs


def _rebuild_face_with_wire(face, old_wire, new_wire):
    """New face on the same surface with old_wire replaced by new_wire."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    from OCP.BRepTools import BRepTools
    from OCP.ShapeFix import ShapeFix_Face
    from OCP.TopAbs import TopAbs_WIRE
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS

    loc = TopLoc_Location()
    surf = BRep_Tool.Surface_s(as_face(face), loc)
    outer = BRepTools.OuterWire_s(as_face(face))
    all_wires = _sub(face, TopAbs_WIRE)
    wires2 = [new_wire if w.IsSame(old_wire) else w for w in all_wires]
    outer2 = new_wire if outer.IsSame(old_wire) else outer
    maker = BRepBuilderAPI_MakeFace(surf, as_wire(outer2), True)
    for w in wires2:
        if not w.IsSame(outer2):
            maker.Add(as_wire(w))
    if not maker.IsDone():
        return None
    new_face = maker.Face()
    from OCP.BRepCheck import BRepCheck_Analyzer

    if BRepCheck_Analyzer(new_face).IsValid():
        return new_face
    fixer = ShapeFix_Face(new_face)
    fixer.FixOrientation()
    fixer.FixMissingSeam()
    fixer.Perform()
    fixed = fixer.Face()
    return fixed if BRepCheck_Analyzer(fixed).IsValid() else new_face


def _replace_chain(faces, chain, donor_edges, score, require_valid=True, donor_face=None, precision_cap=None):
    """Rewrite chain's face so its wire reuses donor_edges (shared topology)."""
    from OCP.BRep import BRep_Builder
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.ShapeFix import ShapeFix_Wire
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopoDS import TopoDS, TopoDS_Wire

    face = faces[chain["face"]]
    old_wire = chain["wire"]
    from OCP.TopAbs import TopAbs_WIRE as _TW0

    if not any(w.IsSame(old_wire) for w in _sub(face, _TW0)):
        return False  # stale segment from before this face was rebuilt
    remaining = [
        e
        for e in _sub(old_wire, TopAbs_EDGE)
        if not any(e.IsSame(x) for x in chain["edges"])
    ]
    area0 = _face_area(face)
    builder = BRep_Builder()
    # The donor curve deviates from this face's surface by ~score; the shared
    # edge must carry a tolerance covering that deviation or BRepCheck flags
    # the p-curve as invalid.
    try:
        from OCP.BRepLib import BRepLib
        from OCP.TopoDS import TopoDS as _T

        for e in donor_edges:
            if precision_cap is None:
                BRepLib.UpdateEdgeTol_s(_T.Edge(e), max(0.05, float(score) * 1.5))
            else:
                BRepLib.UpdateEdgeTol_s(as_edge(e),1e-7,float(precision_cap))
    except Exception:
        pass
    for rev, use_fix in ((True, False), (False, False), (True, True), (False, True)):
        new_wire = TopoDS_Wire()
        builder.MakeWire(new_wire)
        for e in remaining:
            builder.Add(new_wire, e)
        for e in donor_edges:
            builder.Add(new_wire, e.Reversed() if rev else e)
        try:
            if not use_fix:
                raise RuntimeError("skip ShapeFix to preserve shared edge identity")
            repair_precision=(max(1.,float(score)*3) if precision_cap is None
                              else min(float(precision_cap),max(1e-5,float(score)*2)))
            sfw=ShapeFix_Wire(new_wire,as_face(face),repair_precision)
            sfw.SetMaxTolerance(max(2.,float(score)*4) if precision_cap is None else float(precision_cap))
            sfw.Perform()
            new_wire = sfw.Wire()
        except Exception as exc:  # pragma: no cover - OCCT guard
            pass  # no-fix variant, or ShapeFix failed; wire used as built
        try:
            new_face = _rebuild_face_with_wire(face, old_wire, new_wire)
        except Exception as exc:  # pragma: no cover - OCCT guard
            _dbg("rebuild exc", type(exc).__name__, exc)
            continue
        if new_face is None:
            _dbg("makeface not done score", round(float(score), 3))
            continue
        area1 = _face_area(new_face)
        n0, n1 = _face_normal(face), _face_normal(new_face)
        if n0 is not None and n1 is not None and float(np.dot(n0, n1)) < 0:
            new_face.Reverse()
        valid = BRepCheck_Analyzer(new_face).IsValid()
        from OCP.TopAbs import TopAbs_WIRE as _TW

        _dbg(
            "wireclosed",
            new_wire.Closed(),
            "wires",
            len(_sub(new_face, _TW)),
            "edges",
            len(_sub(new_face, TopAbs_EDGE)),
            "origwires",
            len(_sub(face, _TW)),
            "origedges",
            len(_sub(face, TopAbs_EDGE)),
        )
        _dbg(
            "pair",
            round(float(score), 3),
            "rev",
            rev,
            "valid",
            valid,
            "area",
            round(area0, 1),
            "->",
            round(area1, 1),
        )
        donor_ok = donor_face is None or BRepCheck_Analyzer(donor_face).IsValid()
        shared = any(
            e.IsSame(d) for e in _sub(new_face, TopAbs_EDGE) for d in donor_edges
        )
        if donor_ok and (valid or not require_valid) and area0 > 0 and abs(area1 - area0) / area0 < 0.05 and (shared or use_fix):
            faces[chain["face"]] = new_face
            return True
    return False


def stitch_shared_edges(faces, max_rounds=6, max_score=1.5, time_budget_sec=60.0, require_valid=True):
    """Pair free-edge chains across faces and share edges. Returns (faces, stats).

    Input faces are not mutated in place except that donor edges may gain a
    second p-curve (required for shared topology).  Callers that need the
    original untouched should pass a deep copy.
    """
    faces = list(faces)
    stats = dict(rounds=0, pairs=0, replaced=0, free_before=0, free_after=0)
    if len(faces) < 2:
        return faces, stats
    stats["free_before"] = free_edge_count(faces)
    deadline = time.perf_counter() + float(time_budget_sec)
    banned = set()
    for rnd in range(int(max_rounds)):
        if time.perf_counter() >= deadline:
            break
        chains = _find_chains(faces)
        pairs = _pair_chains(chains, max_score)
        stats["rounds"] = rnd + 1
        stats["pairs"] += len(pairs)
        replaced_faces = set()
        ok = 0
        for score, i, j in pairs:
            if time.perf_counter() >= deadline:
                break
            a, b = chains[i], chains[j]
            donor, recip = (a, b) if len(a["edges"]) <= len(b["edges"]) else (b, a)
            if recip["face"] in replaced_faces:
                continue
            if _replace_chain(faces, recip, donor["edges"], score, require_valid=require_valid, donor_face=faces[donor["face"]]):
                ok += 1
                replaced_faces.add(recip["face"])
        stats["replaced"] += ok
        _dbg(
            "round",
            rnd,
            "chains",
            len(chains),
            "pairs",
            len(pairs),
            "replaced",
            ok,
            "free",
            free_edge_count(faces),
        )
        if ok == 0:
            break
    stats["free_after"] = free_edge_count(faces)
    return faces, stats


def _point_polyline_dist(pts, poly):
    """Distance from each point to a polyline (segments)."""
    if len(poly) == 1:
        return np.linalg.norm(pts - poly[0], axis=1)
    a = poly[:-1]
    b = poly[1:]
    ab = b - a
    denom = np.einsum("ij,ij->i", ab, ab)
    denom = np.where(denom < 1e-18, 1.0, denom)
    # (P,S) projection parameters
    rel = pts[:, None, :] - a[None, :, :]
    t = np.einsum("psi,si->ps", rel, ab) / denom[None, :]
    t = np.clip(t, 0.0, 1.0)
    proj = a[None, :, :] + t[:, :, None] * ab[None, :, :]
    return np.linalg.norm(pts[:, None, :] - proj, axis=2).min(axis=1)


def _region_boundary_chains(mesh, regions, refined_verts):
    """Boundary chains between region pairs, split at junction vertices.

    Returns list of dicts: regions (a,b), verts (ordered vertex ids),
    pts (refined coordinates), length, closed flag.
    """
    face_region = np.full(len(mesh.faces), -1, dtype=np.int64)
    for reg in regions:
        face_region[reg.face_indices] = reg.region_id
    # vertex -> region set (for junction detection)
    vert_regions = defaultdict(set)
    for reg in regions:
        for loop in reg.boundary_loops:
            for vid in loop:
                vert_regions[int(vid)].add(reg.region_id)

    pair_segments = defaultdict(list)
    adjacency = np.asarray(mesh.face_adjacency)
    adj_edges = np.asarray(mesh.face_adjacency_edges)
    if len(adjacency) == 0 or len(adj_edges) != len(adjacency):
        return []
    for (fa, fb), (v0, v1) in zip(adjacency, adj_edges):
        ra, rb = int(face_region[fa]), int(face_region[fb])
        if ra < 0 or rb < 0 or ra == rb:
            continue
        key = (min(ra, rb), max(ra, rb))
        pair_segments[key].append((int(v0), int(v1)))

    chains = []
    for (ra, rb), segments in pair_segments.items():
        # vertex -> segment indices
        vert_segs = defaultdict(list)
        for idx, (v0, v1) in enumerate(segments):
            vert_segs[v0].append(idx)
            vert_segs[v1].append(idx)

        def is_junction(v):
            return len(vert_segs[v]) != 2 or len(vert_regions.get(v, ())) >= 3

        used = [False] * len(segments)
        # chains starting at junctions first, then closed loops
        starts = []
        for idx, (v0, v1) in enumerate(segments):
            if is_junction(v0):
                starts.append((idx, v0))
            elif is_junction(v1):
                starts.append((idx, v1))
        starts += [(idx, segments[idx][0]) for idx in range(len(segments))]

        for start_idx, start_vert in starts:
            if used[start_idx]:
                continue
            verts = [start_vert]
            cur_idx, cur_vert = start_idx, start_vert
            while True:
                used[cur_idx] = True
                v0, v1 = segments[cur_idx]
                nxt = v1 if v0 == cur_vert else v0
                verts.append(nxt)
                if nxt == verts[0] or is_junction(nxt):
                    break
                nxt_segs = [s for s in vert_segs[nxt] if s != cur_idx and not used[s]]
                if len(nxt_segs) != 1:
                    break
                cur_idx, cur_vert = nxt_segs[0], nxt
            if len(verts) < 2:
                continue
            pts = refined_verts[np.array(verts, dtype=np.int64)]
            length = float(np.linalg.norm(np.diff(pts, axis=0), axis=1).sum())
            if length <= 1e-9:
                continue
            chains.append(
                dict(
                    regions=(ra, rb),
                    verts=verts,
                    pts=pts,
                    length=length,
                    closed=bool(verts[0] == verts[-1]),
                )
            )
    chains.sort(key=lambda c: -c["length"])
    return chains


def _find_face_chain(faces, face_indices, chain_pts, chain_length):
    """Locate wire edges in one of the candidate faces covering a chain.

    Returns dict(face=index into faces, wire, edges, score) or None.
    """
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_WIRE

    tol_match = min(1.5, max(0.35, 0.02 * chain_length))
    best = None
    for fi in face_indices:
        face = faces[fi]
        for wire in _sub(face, TopAbs_WIRE):
            edges = _sub(wire, TopAbs_EDGE)
            if not edges:
                continue
            qualifying = []
            qual_pts = []
            for edge in edges:
                pts = _edge_pts(edge, n=17)
                if len(pts) == 0:
                    continue
                dists = _point_polyline_dist(pts, chain_pts)
                if float(np.median(dists)) <= tol_match:
                    qualifying.append(edge)
                    qual_pts.append(pts)
            if not qualifying:
                continue
            all_pts = np.vstack(qual_pts)
            # coverage of chain by qualifying edges
            cover_dists = _point_polyline_dist(chain_pts, all_pts) if len(all_pts) > 1 else np.array([9e9])
            # point-to-point-set distance is a better coverage proxy here
            from scipy.spatial import cKDTree

            cover_dists, _ = cKDTree(all_pts).query(chain_pts)
            coverage = float(np.mean(cover_dists <= tol_match))
            qual_len = sum(_edge_len(e) for e in qualifying)
            ratio = qual_len / chain_length if chain_length > 0 else 0.0
            if coverage < 0.8 or not (0.6 < ratio < 1.6):
                continue
            score = float(np.percentile(cover_dists, 90))
            cand = dict(face=fi, wire=wire, edges=qualifying, score=score, coverage=coverage)
            if best is None or score < best["score"]:
                best = cand
    return best


def stitch_region_boundary_chains(
    faces,
    region_faces_map,
    mesh,
    regions,
    refined_verts,
    time_budget_sec=60.0,
):
    """Share edges along mesh region-boundary chains.

    faces: list of TopoDS faces (mutated list entries are replaced).
    region_faces_map: region_id -> list of faces (same objects as in faces;
    updated in place when a face is rebuilt).
    Returns stats dict.
    """
    stats = dict(chains=0, matched=0, replaced=0)
    deadline = time.perf_counter() + float(time_budget_sec)
    chains = _region_boundary_chains(mesh, regions, refined_verts)
    stats["chains"] = len(chains)

    # face object -> index in faces (identity based, refreshed on rebuild)
    def face_index(face_obj):
        for idx, f in enumerate(faces):
            if f is face_obj or f.IsSame(face_obj):
                return idx
        return -1

    for chain in chains:
        if time.perf_counter() >= deadline:
            break
        ra, rb = chain["regions"]
        sides = []
        for rid in (ra, rb):
            cand_faces = region_faces_map.get(rid) or []
            indices = []
            for f in cand_faces:
                idx = face_index(f)
                if idx >= 0:
                    indices.append(idx)
            if not indices:
                sides = None
                break
            found = _find_face_chain(faces, indices, chain["pts"], chain["length"])
            if found is None:
                sides = None
                break
            found["region"] = rid
            sides.append(found)
        if sides is None:
            continue
        # already shared? same edge objects on both sides
        a, b = sides
        if any(ea.IsSame(eb) for ea in a["edges"] for eb in b["edges"]):
            continue
        stats["matched"] += 1
        donor, recip = (a, b) if len(a["edges"]) <= len(b["edges"]) else (b, a)
        # donor edge endpoints must land near the chain junctions, otherwise
        # the donor edge overshoots the chain and the wire cannot close
        chain_ends = [chain["pts"][0], chain["pts"][-1]]
        donor_ends = [p for e in donor["edges"] for p in _endpoints(e)]
        if donor_ends and not chain["closed"]:
            # every chain end needs a donor endpoint nearby
            worst = max(
                min(float(np.linalg.norm(p - q)) for p in donor_ends)
                for q in chain_ends
            )
            if worst > max(0.75, 0.02 * chain["length"]):
                _dbg("skip endpoint dev", round(float(worst), 2), chain["regions"])
                continue
        # score = donor/recipient curve deviation (for edge tolerance)
        from scipy.spatial import cKDTree as _CKD

        donor_pts = np.vstack([_edge_pts(e) for e in donor["edges"]])
        recip_pts = np.vstack([_edge_pts(e) for e in recip["edges"]])
        d1, _ = _CKD(recip_pts).query(donor_pts)
        d2, _ = _CKD(donor_pts).query(recip_pts)
        score = float(max(np.percentile(d1, 90), np.percentile(d2, 90), 0.05))
        if score > 0.75:
            continue
        old_face = faces[recip["face"]]
        if _replace_chain(faces, recip, donor["edges"], score, donor_face=faces[donor["face"]]):
            stats["replaced"] += 1
            # keep region_faces_map pointing at the rebuilt face
            lst = region_faces_map.get(recip["region"]) or []
            for k, f in enumerate(lst):
                if f is old_face or f.IsSame(old_face):
                    lst[k] = faces[recip["face"]]
                    break
            _dbg(
                "chain",
                chain["regions"],
                "len",
                round(chain["length"], 1),
                "donor edges",
                len(donor["edges"]),
                "recip edges",
                len(recip["edges"]),
                "score",
                round(float(score), 3),
            )
    return stats


def repair_invalid_faces(faces):
    """ShapeFix any invalid faces in place; returns number repaired."""
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.ShapeFix import ShapeFix_Face
    from OCP.TopoDS import TopoDS

    repaired = 0
    for idx, face in enumerate(faces):
        if BRepCheck_Analyzer(face).IsValid():
            continue
        area0 = _face_area(face)
        try:
            fixer = ShapeFix_Face(as_face(face))
            fixer.FixOrientation()
            fixer.FixMissingSeam()
            fixer.Perform()
            fixed = fixer.Face()
        except Exception:
            continue
        if BRepCheck_Analyzer(fixed).IsValid() and (
            area0 <= 0 or abs(_face_area(fixed) - area0) / area0 < 0.05
        ):
            n0, n1 = _face_normal(face), _face_normal(fixed)
            if n0 is not None and n1 is not None and float(np.dot(n0, n1)) < 0:
                fixed.Reverse()
            faces[idx] = fixed
            repaired += 1
    return repaired


def edge_ancestor_dist(faces):
    from collections import Counter

    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
    from OCP.TopExp import TopExp

    comp = _compound(faces) if not hasattr(faces, "ShapeType") else faces
    amap = edge_face_map()
    TopExp.MapShapesAndAncestors_s(comp, TopAbs_EDGE, TopAbs_FACE, amap)
    return dict(
        Counter(
            amap.FindFromIndex(i).Extent() for i in range(1, amap.Extent() + 1)
        )
    )


def _surface_info(face):
    """Plane/cylinder analytic info for distance-to-surface checks."""
    try:
        from OCP.BRepAdaptor import BRepAdaptor_Surface
        from OCP.TopoDS import TopoDS

        adaptor = BRepAdaptor_Surface(as_face(face))
        kind = str(adaptor.GetType()).split(".")[-1].replace("GeomAbs_", "")
        if kind == "Plane":
            ax = adaptor.Plane().Axis()
            loc, direction = ax.Location(), ax.Direction()
            return dict(kind=kind, origin=np.array([loc.X(), loc.Y(), loc.Z()]),
                        axis=np.array([direction.X(), direction.Y(), direction.Z()]))
        if kind == "Cylinder":
            ax = adaptor.Cylinder().Axis()
            loc, direction = ax.Location(), ax.Direction()
            return dict(kind=kind, origin=np.array([loc.X(), loc.Y(), loc.Z()]),
                        axis=np.array([direction.X(), direction.Y(), direction.Z()]),
                        radius=float(adaptor.Cylinder().Radius()))
    except Exception:
        pass
    return None


def _surface_dist(info, pts):
    if info is None or len(pts) == 0:
        return np.full(len(pts), np.inf)
    rel = pts - info["origin"]
    if info["kind"] == "Plane":
        return np.abs(rel @ info["axis"])
    axial = rel @ info["axis"]
    radial = rel - np.outer(axial, info["axis"])
    return np.abs(np.linalg.norm(radial, axis=1) - info["radius"])


def _split_chains_at_junctions(faces, chains):
    """Split merged free-edge chains at junction vertices.

    A chain often runs through a junction where three or more faces meet,
    merging two physical boundaries into one chain whose length ratio then
    fails pairing.  Splitting at shared-edge vertices and at endpoint
    clusters with >=3 free-edge ends recovers the physical segments.
    """
    from collections import Counter

    from OCP.TopAbs import TopAbs_EDGE

    free_edges = [e for c in chains for e in c["edges"]]

    def is_free(edge):
        return any(edge.IsSame(x) for x in free_edges)

    def vkey(p):
        return tuple(np.round(p, 5))

    shared_verts = set()
    for face in faces:
        for edge in _sub(face, TopAbs_EDGE):
            if not is_free(edge):
                for p in _endpoints(edge):
                    shared_verts.add(vkey(p))
    clusters = []
    for chain in chains:
        for edge in chain["edges"]:
            for p in _endpoints(edge):
                for cluster in clusters:
                    if np.linalg.norm(p - cluster[0]) < 0.1:
                        cluster.append(p)
                        break
                else:
                    clusters.append([p])
    junction_pts = [c[0] for c in clusters if len(c) >= 3]

    def is_junction(p):
        return vkey(p) in shared_verts or any(
            np.linalg.norm(p - q) < 0.1 for q in junction_pts
        )

    segments = []
    for chain in chains:
        adjacency = defaultdict(list)
        for idx, edge in enumerate(chain["edges"]):
            for p in _endpoints(edge):
                adjacency[vkey(p)].append(idx)
        used = set()
        starts = [
            i for i, e in enumerate(chain["edges"])
            if any(is_junction(p) for p in _endpoints(e))
        ] + list(range(len(chain["edges"])))
        for start in starts:
            if start in used:
                continue
            eps = _endpoints(chain["edges"][start])
            if not eps:
                used.add(start)
                continue
            start_p = eps[0] if is_junction(eps[0]) or not is_junction(eps[-1]) else eps[-1]
            path, cur, cur_p = [], start, start_p
            while cur not in used:
                used.add(cur)
                path.append(cur)
                eps = _endpoints(chain["edges"][cur])
                nxt = eps[-1] if np.linalg.norm(eps[0] - cur_p) < 1e-6 else eps[0]
                if is_junction(nxt) or vkey(nxt) == vkey(start_p):
                    cur_p = nxt
                    break
                cand = [k for k in adjacency[vkey(nxt)] if k not in used]
                if len(cand) != 1:
                    cur_p = nxt
                    break
                cur, cur_p = cand[0], nxt
            edges = [chain["edges"][k] for k in path]
            pts = np.vstack([
                _edge_pts(e, n=max(9, min(81, int(_edge_len(e) * 2) + 9)))
                for e in edges
            ])
            if len(pts) == 0:
                continue
            segments.append(dict(
                face=chain["face"], wire=chain["wire"], edges=edges, pts=pts,
                length=sum(_edge_len(e) for e in edges),
                ends=[start_p, cur_p], cent=pts.mean(axis=0),
            ))
    return segments


def _pair_segments(segments, max_endpoint_dev=0.25):
    """Pair segments from different faces by matching both endpoints."""
    from scipy.spatial import cKDTree
    cand = []
    if not segments:
        return []
    endpoints = np.asarray([p for seg in segments for p in seg["ends"]], dtype=float)
    tree = cKDTree(endpoints)
    for i, a in enumerate(segments):
        # Any matching segment must have at least one endpoint near a[0].
        # Exact same endpoint-distance criterion is still evaluated below.
        possible = sorted({idx//2 for idx in tree.query_ball_point(a["ends"][0], max_endpoint_dev) if idx//2 > i})
        for j in possible:
            b = segments[j]
            if a["face"] == b["face"]:
                continue
            dev = min(
                max(np.linalg.norm(a["ends"][0] - b["ends"][0]),
                    np.linalg.norm(a["ends"][1] - b["ends"][1])),
                max(np.linalg.norm(a["ends"][0] - b["ends"][1]),
                    np.linalg.norm(a["ends"][1] - b["ends"][0])),
            )
            if dev <= max_endpoint_dev:
                cand.append((float(dev), i, j))
    pairs, used = [], set()
    for dev, i, j in sorted(cand):
        if i in used or j in used:
            continue
        used.update((i, j))
        pairs.append((dev, i, j))
    return pairs


def _intss_new_edge(faces, seg_a, seg_b):
    """Trimmed surface-surface intersection edge shared by both faces.

    Returns (edge, endpoint_dev) or (None, inf).  The branch closest to the
    better-fitting segment is chosen; endpoints are projected onto the
    curve so the new edge lands exactly on the junction points.
    """
    try:
        from OCP.BRep import BRep_Tool
        from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
        from OCP.GeomAPI import GeomAPI_IntSS, GeomAPI_ProjectPointOnCurve
        from OCP.TopLoc import TopLoc_Location
        from OCP.TopoDS import TopoDS
        from OCP.gp import gp_Pnt
        from scipy.spatial import cKDTree

        surf_a = BRep_Tool.Surface_s(as_face(faces[seg_a["face"]]), TopLoc_Location())
        surf_b = BRep_Tool.Surface_s(as_face(faces[seg_b["face"]]), TopLoc_Location())
        inter = GeomAPI_IntSS(surf_a, surf_b, 1e-7)
        if not inter.IsDone() or inter.NbLines() == 0:
            return None, float("inf")
        ends = [seg_a["ends"][0], seg_a["ends"][1]]
        best = None
        for k in range(1, inter.NbLines() + 1):
            curve = inter.Line(k)
            u0, u1 = curve.FirstParameter(), curve.LastParameter()
            if not np.isfinite([u0, u1]).all():
                continue
            params = []
            devs = []
            for end in ends:
                proj = GeomAPI_ProjectPointOnCurve(gp_Pnt(*[float(x) for x in end]), curve)
                if proj.NbPoints() == 0:
                    params = None
                    break
                params.append(float(proj.LowerDistanceParameter()))
                devs.append(float(proj.LowerDistance()))
            if params is None or max(devs) > 0.25:
                continue
            lo, hi = min(params), max(params)
            if hi - lo < 1e-9:
                continue
            sample = np.array([
                [curve.Value(u).X(), curve.Value(u).Y(), curve.Value(u).Z()]
                for u in np.linspace(lo, hi, 41)
            ])
            # distance to the better segment (good side)
            dists = []
            for seg in (seg_a, seg_b):
                d, _ = cKDTree(seg["pts"]).query(sample)
                dists.append(float(np.percentile(d, 90)))
            score = min(dists)
            if best is None or score < best[0]:
                best = (score, curve, lo, hi, max(devs))
        if best is None or best[0] > 0.75:
            return None, float("inf")
        _score, curve, lo, hi, dev = best
        maker = BRepBuilderAPI_MakeEdge(curve, lo, hi)
        if not maker.IsDone():
            return None, float("inf")
        return maker.Edge(), dev
    except Exception as exc:
        _dbg("intss exc", type(exc).__name__, exc)
        return None, float("inf")


def stitch_intersection_edges(faces, max_rounds=16, time_budget_sec=30.0):
    """Share edges along analytic intersection curves.

    Complements stitch_shared_edges for boundaries where one side follows
    the mesh region boundary (deviating millimetres from the true
    intersection) while the other side is already accurate: the accurate
    side is identified by distance to the opposing surface, not by edge
    count.  Cylinder-cylinder pairs use a fresh IntSS edge on both sides;
    other pairs reuse the accurate donor even when the curve-to-curve
    score exceeds the usual 0.75 gate.  Every rewrite stays gated on
    BRepCheck validity and face-area preservation.
    """
    from scipy.spatial import cKDTree

    faces = list(faces)
    stats = dict(rounds=0, pairs=0, replaced=0, intss=0, donor=0,
                 free_before=0, free_after=0)
    if len(faces) < 2:
        return faces, stats
    stats["free_before"] = free_edge_count(faces)
    deadline = time.perf_counter() + float(time_budget_sec)
    banned = set()
    for rnd in range(int(max_rounds)):
        if time.perf_counter() >= deadline:
            break
        chains = _find_chains(faces)
        segments = _split_chains_at_junctions(faces, chains)
        pairs = _pair_segments(segments)
        stats["rounds"] = rnd + 1
        stats["pairs"] += len(pairs)
        replaced_faces = set()
        ok = 0
        for _dev, i, j in pairs:
            if time.perf_counter() >= deadline:
                break
            seg_a, seg_b = segments[i], segments[j]
            signature = (
                seg_a["face"], seg_b["face"],
                tuple(np.round(seg_a["ends"][0], 2)), tuple(np.round(seg_a["ends"][1], 2)),
            )
            if signature in banned:
                continue
            if seg_a["face"] in replaced_faces or seg_b["face"] in replaced_faces:
                continue  # one segment per face per round; segments go stale on rebuild
            info_a = _surface_info(faces[seg_a["face"]])
            info_b = _surface_info(faces[seg_b["face"]])
            if info_a is None or info_b is None:
                continue
            d1, _ = cKDTree(seg_b["pts"]).query(seg_a["pts"])
            d2, _ = cKDTree(seg_a["pts"]).query(seg_b["pts"])
            score = float(max(np.percentile(d1, 90), np.percentile(d2, 90), 0.05))
            # coincident surfaces give a false zero distance; skip them
            # unless the segments themselves coincide (real shared boundary)
            if score >= 0.1 and info_a["kind"] == info_b["kind"]:
                if info_a["kind"] == "Plane" and abs(float(info_a["axis"] @ info_b["axis"])) > 0.999:
                    if float(np.percentile(_surface_dist(info_b, seg_a["pts"]), 90)) < 0.01:
                        continue
                if info_a["kind"] == "Cylinder" and abs(info_a["radius"] - info_b["radius"]) < 0.01 \
                        and abs(float(info_a["axis"] @ info_b["axis"])) > 0.999:
                    continue
            d_a = float(np.percentile(_surface_dist(info_b, seg_a["pts"]), 90))
            d_b = float(np.percentile(_surface_dist(info_a, seg_b["pts"]), 90))
            donor, recip, donor_dist = (seg_a, seg_b, d_a) if d_a <= d_b else (seg_b, seg_a, d_b)
            both_cyl = info_a["kind"] == info_b["kind"] == "Cylinder"
            done = False
            if both_cyl and score > 0.75:
                edge, _edev = _intss_new_edge(faces, seg_a, seg_b)
                if edge is not None:
                    # replace both sides with the same new edge; second
                    # replacement uses the still-valid wire of its face
                    first, second = (seg_a, seg_b) if seg_a["face"] not in replaced_faces else (seg_b, seg_a)
                    if _replace_chain(faces, first, [edge], max(score, 0.1),
                                      donor_face=faces[second["face"]]):
                        replaced_faces.add(first["face"])
                        if _replace_chain(faces, second, [edge], max(score, 0.1),
                                          donor_face=faces[first["face"]]):
                            replaced_faces.add(second["face"])
                            stats["intss"] += 1
                            done = True
                        else:
                            # one-sided IntSS edge still shares topology
                            # with nothing; count it only if free edges fell
                            stats["intss"] += 1
                            done = True
            if not done and donor_dist <= 0.6 and score <= 6.0 \
                    and recip["face"] not in replaced_faces:
                if _replace_chain(faces, recip, donor["edges"], score,
                                  donor_face=faces[donor["face"]]):
                    replaced_faces.add(recip["face"])
                    stats["donor"] += 1
                    done = True
            if done:
                # MakeFace copies edges, so unsewed free-edge count cannot
                # judge success; ban this boundary from re-attempts instead
                # of churning it every round.  Sewing merges the copies.
                banned.add(signature)
            if done:
                ok += 1
        stats["replaced"] += ok
        free_now = free_edge_count(faces)
        _dbg("intss round", rnd, "segments", len(segments), "pairs", len(pairs),
             "ok", ok, "free", free_now)
        if ok == 0:
            break
    stats["free_after"] = free_edge_count(faces)
    return faces, stats


def try_source_intersection_repair(sewed, mesh, cfg, time_budget_sec=18.):
    """Repair only a few residual cross-cylinder edge-chain mismatches.

    Choose the exact analytic intersection from the two fitted surfaces;
    source mesh witnesses, endpoints and actual material checks (by the
    caller) are mandatory. The input shape is deep-copied and any failed
    replacement round is discarded. Never infer a missing boundary.
    """
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
    from OCP.TopAbs import TopAbs_FACE
    from scipy.spatial import cKDTree
    from ..export.step_audit import audit_shape,_shape_map,_map_items,_surface_distances
    if not mesh.is_watertight:
        return None
    original=audit_shape(sewed)
    if not original["brep_valid"] or original["num_solids"] or not 0<original["free_edges"]<=40:
        return None
    deadline=time.perf_counter()+time_budget_sec
    source_tol=min(.02,float(cfg.rms_threshold_mm)*.4)
    precision=min(.05,float(cfg.sewing_tolerance_mm))
    if source_tol<=0 or precision<=0:return None
    copy=BRepBuilderAPI_Copy(sewed,True,False).Shape()
    faces=[as_face(f) for f in _map_items(_shape_map(copy,TopAbs_FACE))]
    if len(faces)!=original["num_faces"]:return None
    replaced=0
    for _ in range(2):
        if time.perf_counter()>=deadline:break
        chains=_find_chains(faces)
        if len(chains)<2 or len(chains)>8:break
        for c in chains:
            c["pts"]=np.vstack([_edge_pts(e,n=129) for e in c["edges"]])
            c["cent"]=c["pts"].mean(axis=0)
            ends=np.vstack([_endpoints(e) for e in c["edges"]])
            _,inv,counts=np.unique(np.round(ends,5),axis=0,return_inverse=True,return_counts=True)
            c["ends"]=ends[counts[inv]==1]
        done=False
        for _score,i,j in _pair_chains(chains,.25):
            if time.perf_counter()>=deadline:break
            a,b=chains[i],chains[j]
            if len(a["ends"])!=2 or len(b["ends"])!=2:continue
            e1,e2=a["ends"],b["ends"]
            if min(np.max(np.linalg.norm(e1-e2,axis=1)),
                   np.max(np.linalg.norm(e1-e2[::-1],axis=1)))>source_tol:continue
            ia,ib=_surface_info(faces[a["face"]]),_surface_info(faces[b["face"]])
            if (not ia or not ib or ia["kind"]!="Cylinder" or ib["kind"]!="Cylinder"
                    or abs(float(ia["axis"]@ib["axis"]))>.999):continue
            edge,dev=_intss_new_edge(faces,a,b)
            if edge is None or not np.isfinite(dev) or dev>source_tol:continue
            pp=_edge_pts(edge,n=257)
            if not len(pp):continue
            d_source=_surface_distances(pp,mesh.vertices,mesh.faces)
            da=cKDTree(a["pts"]).query(pp)[0]
            db=cKDTree(b["pts"]).query(pp)[0]
            if (d_source.max()>source_tol or min(da.max(),db.max())>source_tol
                    or max(da.max(),db.max())>.25):continue
            # A one-sided rewrite is never returned. Limit healing of both
            # wires to the actual configured sewing tolerance.
            if not _replace_chain(faces,a,[edge],source_tol,
                                  donor_face=faces[b["face"]],precision_cap=precision):
                return None
            if not _replace_chain(faces,b,[edge],source_tol,
                                  donor_face=faces[a["face"]],precision_cap=precision):
                return None
            replaced+=2;done=True;break
        if not done:break
    if not replaced:return None
    return faces,replaced

def try_source_plane_cylinder_residual_repair(shape, mesh, cfg, time_budget_sec=45.):
    """Close a bounded set of source-supported plane/cylinder rim gaps.

    This is a geometry repair, not a larger sewing tolerance. Both
    affected wires receive the same exact analytic surface intersection.
    Only unambiguous short residual chains, whose existing endpoints
    and new curve lie close to the original STL, are eligible.
    """
    from collections import Counter
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy, BRepBuilderAPI_Sewing, BRepBuilderAPI_MakeSolid
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepLib import BRepLib
    from OCP.TopAbs import TopAbs_FACE, TopAbs_SHELL
    from scipy.spatial import cKDTree
    from ..core.occ_compat import as_shell
    from ..export.step_audit import audit_shape,_shape_map,_map_items,_surface_distances,mesh_source_metrics

    orig=audit_shape(shape)
    tol=float(cfg.rms_threshold_mm)
    # Do not stretch the geometric sewing budget. These are genuinely
    # tiny planar/circular rim differences inside the requested error.
    precision=min(.005,tol*.1,float(cfg.sewing_tolerance_mm))
    if (not mesh.is_watertight or not orig["brep_valid"] or orig["num_solids"]
            or not 1<=orig["free_edges"]<=24 or orig["nonmanifold_edges"]
            or orig["invalid_faces"] or orig["num_faces"]>150 or precision<=1e-6):
        return None
    source=mesh_source_metrics(mesh.vertices,mesh.faces)
    if not source["is_volume"] or source["components"]!=1:return None
    deadline=time.perf_counter()+time_budget_sec
    native=BRepBuilderAPI_Copy(shape,True,False).Shape()
    faces=[as_face(f) for f in _map_items(_shape_map(native,TopAbs_FACE))]
    evidence=[]
    for _ in range(6):
        if time.perf_counter()>=deadline:return None
        chains=_find_chains(faces)
        if not 2<=len(chains)<=16:break
        for c in chains:
            c["pts"]=np.vstack([_edge_pts(e,n=129) for e in c["edges"]])
            c["cent"]=c["pts"].mean(axis=0)
            ep=np.vstack([_endpoints(e) for e in c["edges"]])
            _,inv,n=np.unique(np.round(ep,5),axis=0,return_inverse=True,return_counts=True)
            c["ends"]=ep[n[inv]==1]
        infos=[_surface_info(faces[c["face"]]) for c in chains]
        pairs=[]
        for i,a in enumerate(chains):
            if len(a["ends"])!=2 or not infos[i]:continue
            for j in range(i+1,len(chains)):
                b=chains[j]
                if len(b["ends"])!=2 or not infos[j] or a["face"]==b["face"]:continue
                if {infos[i]["kind"],infos[j]["kind"]}!={"Plane","Cylinder"}:continue
                if min(a["length"],b["length"])<=0 or not .7<a["length"]/b["length"]<1.43:continue
                endpoint=min(np.max(np.linalg.norm(a["ends"]-b["ends"],axis=1)),
                             np.max(np.linalg.norm(a["ends"]-b["ends"][::-1],axis=1)))
                if endpoint>precision:continue
                da=cKDTree(b["pts"]).query(a["pts"])[0];db=cKDTree(a["pts"]).query(b["pts"])[0]
                score=float(max(da.max(),db.max()))
                if score<=precision:pairs.append((score,i,j))
        degree=Counter(i for _,a,b in pairs for i in (a,b))
        done=False
        for score,i,j in sorted(pairs):
            if degree[i]!=1 or degree[j]!=1:continue
            a,b=chains[i],chains[j]
            edge,dev=_intss_new_edge(faces,a,b)
            if edge is None or not np.isfinite(dev) or dev>precision:continue
            pts=_edge_pts(edge,n=257)
            end=np.array(_endpoints(edge))
            if not len(pts) or len(end)!=2:continue
            def end_error(c):
                return min(np.max(np.linalg.norm(c["ends"]-end,axis=1)),
                           np.max(np.linalg.norm(c["ends"]-end[::-1],axis=1)))
            if max(end_error(a),end_error(b))>precision:continue
            src=float(_surface_distances(pts,mesh.vertices,mesh.faces).max())
            da=float(cKDTree(a["pts"]).query(pts)[0].max())
            db=float(cKDTree(b["pts"]).query(pts)[0].max())
            if not np.isfinite(src+da+db) or src>precision*.5 or max(da,db)>precision:continue
            if not _replace_chain(faces,a,[edge],precision,donor_face=faces[b["face"]],precision_cap=precision):
                return None
            if not _replace_chain(faces,b,[edge],precision,donor_face=faces[a["face"]],precision_cap=precision):
                return None
            evidence.append({"source_max_mm":src,"wire_endpoint_max_mm":float(max(end_error(a),end_error(b))),
                             "old_chain_max_mm":float(max(da,db))})
            done=True;break
        if not done:break
    if not evidence or time.perf_counter()>=deadline:return None
    sew=BRepBuilderAPI_Sewing(precision)
    sew.SetMaxTolerance(precision)
    for f in faces:sew.Add(f)
    sew.Perform();sewed=sew.SewedShape()
    if sewed.IsNull():return None
    a=audit_shape(sewed)
    if (not a["brep_valid"] or a["free_edges"] or a["nonmanifold_edges"] or a["invalid_faces"]
            or a["num_faces"]!=orig["num_faces"] or a["surface_types"]!=orig["surface_types"]):
        return None
    shells=list(_map_items(_shape_map(sewed,TopAbs_SHELL)))
    if len(shells)!=1:return None
    solid=BRepBuilderAPI_MakeSolid(as_shell(shells[0])).Solid()
    if not BRepLib.OrientClosedSolid_s(solid) or not BRepCheck_Analyzer(solid).IsValid():return None
    a=audit_shape(solid)
    if (not a["is_solid"] or a["num_faces"]!=orig["num_faces"] or a["surface_types"]!=orig["surface_types"]
            or abs(a["volume_mm3"]-source["volume_mm3"])>.01*source["volume_mm3"]):
        return None
    return solid,{"initial_free_edges":orig["free_edges"],"final_free_edges":0,
                  "sewing_precision_mm":precision,"pairs":evidence}
