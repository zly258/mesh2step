"""Zero-dependency pure-Python Binary (v7.1-7.7) & ASCII FBX mesh loader."""

from __future__ import annotations

import math
import re
import struct
import zlib
from pathlib import Path
from dataclasses import dataclass
from typing import Any

import numpy as np
import trimesh

_BINARY_MAGIC = b"Kaydara FBX Binary  \x00\x1a\x00"


def _fbx_unit_scale_to_mm(factor_cm: float | None) -> float:
    """Convert an FBX UnitScaleFactor (centimeters per file unit) into millimeters.

    1 → centimeters, 100 → meters, 0.1 → millimeters. Missing or invalid → 1
    (coordinates are already millimeters, matching the built-in test boxes).
    """
    if factor_cm is None or not math.isfinite(factor_cm) or factor_cm <= 0.0:
        return 1.0
    return float(factor_cm) * 10.0


def _binary_unit_scale_to_mm(data: bytes) -> float:
    """Read GlobalSettings UnitScaleFactor from a binary FBX, ignoring OriginalUnitScaleFactor."""
    start = 0
    key = b"UnitScaleFactor"
    while True:
        idx = data.find(key, start)
        if idx < 0:
            return 1.0
        if idx >= 8 and data[idx - 8 : idx] == b"Original":
            start = idx + len(key)
            continue
        window = data[idx : idx + 64]
        dtype_at = window.find(b"D")
        if dtype_at < 0 or dtype_at + 9 > len(window):
            return 1.0
        factor = struct.unpack_from("<d", window, dtype_at + 1)[0]
        return _fbx_unit_scale_to_mm(float(factor))


def _ascii_unit_scale_to_mm(text: str) -> float:
    for line in text.splitlines():
        if "UnitScaleFactor" not in line or "OriginalUnitScaleFactor" in line:
            continue
        nums = re.findall(r"[-+]?(?:\d+\.\d*|\d+)(?:[eE][-+]?\d+)?", line)
        if nums:
            return _fbx_unit_scale_to_mm(float(nums[-1]))
    return 1.0


def _read_array_prop(data: bytes, offset: int, dtype: str, elem_size: int) -> tuple[np.ndarray, int]:
    arr_len, encoding, comp_len = struct.unpack_from("<III", data, offset)
    offset += 12
    raw = data[offset : offset + comp_len]
    offset += comp_len
    if encoding == 1:
        raw = zlib.decompress(raw)
    arr = np.frombuffer(raw, dtype=dtype, count=arr_len)
    return arr.copy(), offset


def _read_property(data: bytes, offset: int) -> tuple[Any, int]:
    code = chr(data[offset])
    offset += 1
    if code == "Y":
        val = struct.unpack_from("<h", data, offset)[0]
        return val, offset + 2
    if code == "C":
        val = bool(data[offset] & 1)
        return val, offset + 1
    if code == "I":
        val = struct.unpack_from("<i", data, offset)[0]
        return val, offset + 4
    if code == "F":
        val = struct.unpack_from("<f", data, offset)[0]
        return val, offset + 4
    if code == "D":
        val = struct.unpack_from("<d", data, offset)[0]
        return val, offset + 8
    if code == "L":
        val = struct.unpack_from("<q", data, offset)[0]
        return val, offset + 8
    if code == "f":
        return _read_array_prop(data, offset, "<f4", 4)
    if code == "d":
        return _read_array_prop(data, offset, "<f8", 8)
    if code == "l":
        return _read_array_prop(data, offset, "<i8", 8)
    if code == "i":
        return _read_array_prop(data, offset, "<i4", 4)
    if code == "b":
        return _read_array_prop(data, offset, "u1", 1)
    if code in ("S", "R"):
        length = struct.unpack_from("<I", data, offset)[0]
        offset += 4
        raw = data[offset : offset + length]
        offset += length
        return (raw.decode("utf-8", errors="replace") if code == "S" else raw), offset
    raise ValueError(f"Unsupported FBX property type code: {code!r} at offset {offset - 1}")


def _read_node(data: bytes, offset: int, is_64bit: bool) -> tuple[dict[str, Any] | None, int]:
    if is_64bit:
        if offset + 25 > len(data):
            return None, len(data)
        end_offset, num_props, prop_list_len, name_len = struct.unpack_from("<QQQB", data, offset)
        offset += 25
        sentinel_size = 25
    else:
        if offset + 13 > len(data):
            return None, len(data)
        end_offset, num_props, prop_list_len, name_len = struct.unpack_from("<IIIB", data, offset)
        offset += 13
        sentinel_size = 13

    if end_offset == 0:
        return None, offset

    name = data[offset : offset + name_len].decode("utf-8", errors="replace")
    offset += name_len

    props = []
    for _ in range(num_props):
        val, offset = _read_property(data, offset)
        props.append(val)

    children: list[dict[str, Any]] = []
    while offset < end_offset - sentinel_size:
        child, offset = _read_node(data, offset, is_64bit)
        if child is None:
            break
        children.append(child)

    return {"name": name, "props": props, "children": children}, end_offset


def _triangulate_polygon_vertex_indices(poly_idx: np.ndarray, vertices=None) -> np.ndarray:
    """FBX polygon indices to triangles, preserving source winding.

    Nonconvex planar polygons are triangulated by ear clipping. Never use
    a fan over a concave profile, which may invent material outside it.
    Singular/self-intersecting/non-planar n-gons are rejected in structured
    mode instead of silently dropping or approximating a source polygon.
    """
    tris=[];poly=[]
    def emit(ids):
        n=len(ids)
        if n<3:raise ValueError("FBX polygon has fewer than three vertices")
        if n==3:return [tuple(ids)]
        if vertices is None:return [(ids[0],ids[k],ids[k+1]) for k in range(1,n-1)]
        if n>2048 or len(set(ids))!=n:raise ValueError("FBX ambiguous or over-budget polygon")
        if min(ids)<0 or max(ids)>=len(vertices):raise ValueError("FBX polygon index outside geometry")
        pts=np.asarray(vertices)[ids];q=pts-pts.mean(0)
        normal=np.cross(q,np.roll(q,-1,axis=0)).sum(0);ln=np.linalg.norm(normal)
        span=max(float(np.linalg.norm(np.ptp(q,axis=0))),1e-12)
        if ln<=span*span*1e-12:raise ValueError("FBX polygon is singular")
        normal/=ln
        nonplanarity=float(np.max(np.abs(q@normal)))/span
        if nonplanarity>.05:
            raise ValueError("FBX nonplanar polygon has ambiguous source tessellation")
        axis=int(np.argmax(np.abs(normal)));uv=np.delete(q,axis,axis=1)
        def cross(a,b,c):
            x,y=b-a;u,v=c-a;return x*v-y*u
        area=float(sum(cross(np.zeros(2),uv[i],uv[(i+1)%n]) for i in range(n)))
        if abs(area)<=span*span*1e-12:raise ValueError("FBX polygon projected area zero")
        sign=1 if area>0 else -1;eps=span*span*1e-12
        # Reject actual self intersections, including bow-ties.
        for i in range(n):
            a,b=uv[i],uv[(i+1)%n]
            for j in range(i+2,n):
                if i==0 and j==n-1:continue
                c,d=uv[j],uv[(j+1)%n]
                if cross(a,b,c)*cross(a,b,d)<-eps*eps and cross(c,d,a)*cross(c,d,b)<-eps*eps:
                    raise ValueError("FBX polygon self-intersection")
        turn=[sign*cross(uv[i-1],uv[i],uv[(i+1)%n]) for i in range(n)]
        # Ordinary convex FBX quads on curved assets often are mildly
        # non-planar. Their interior triangulation is not specified by
        # FBX; use the conventional vertex fan, with no added vertices.
        if min(turn)>eps:return [(ids[0],ids[k],ids[k+1]) for k in range(1,n-1)]
        if nonplanarity>1e-5:
            raise ValueError("FBX nonplanar concave polygon is ambiguous")
        active=list(range(n));res=[]
        while len(active)>3:
            progress=False
            for i,b in enumerate(active):
                a,c=active[i-1],active[(i+1)%len(active)]
                if sign*cross(uv[a],uv[b],uv[c])<=eps:continue
                others=[k for k in active if k not in (a,b,c)]
                if any(min(sign*cross(uv[a],uv[b],uv[k]),sign*cross(uv[b],uv[c],uv[k]),sign*cross(uv[c],uv[a],uv[k]))>=-eps for k in others):continue
                res.append((ids[a],ids[b],ids[c]));active.pop(i);progress=True;break
            if not progress:raise ValueError("FBX polygon cannot be triangulated without overlap")
        if sign*cross(*(uv[k] for k in active))<=eps:raise ValueError("FBX polygon triangulation is degenerate")
        res.append(tuple(ids[k] for k in active))
        return res
    for raw in poly_idx:
        x=int(raw)
        if x<0:
            poly.append(-x-1);tris.extend(emit(poly));poly=[]
        else:poly.append(x)
    if poly:raise ValueError("FBX polygon index sequence is unterminated")
    return np.asarray(tris,dtype=np.int64).reshape(-1,3)


def _euler_xyz_matrix(rx_deg: float, ry_deg: float, rz_deg: float) -> np.ndarray:
    rx, ry, rz = math.radians(rx_deg), math.radians(ry_deg), math.radians(rz_deg)
    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)
    Rx = np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]], dtype=np.float64)
    Ry = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]], dtype=np.float64)
    Rz = np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]], dtype=np.float64)
    return Rz @ Ry @ Rx


def _make_local_transform(t: tuple[float, float, float], r: tuple[float, float, float], s: tuple[float, float, float]) -> np.ndarray:
    M = np.eye(4, dtype=np.float64)
    R = _euler_xyz_matrix(*r)
    S = np.diag([s[0], s[1], s[2]])
    M[:3, :3] = R @ S
    M[:3, 3] = t
    return M



@dataclass(frozen=True)
class FbxPart:
    """One explicit FBX geometry occurrence in model hierarchy, millimetres."""
    geometry_id: int
    model_id: int
    model_path: tuple[str,...]
    vertices: np.ndarray
    faces: np.ndarray
    world_transform_mm: np.ndarray
    model_path_ids: tuple[int,...] = ()

    @property
    def name(self):
        return self.model_path[-1] if self.model_path else f"Geometry_{self.geometry_id}"


def _fbx_name(value,default):
    if not value:return default
    return str(value).split("\x00")[0].split("::")[-1] or default


def _structured_parts(geometries,model_tf,geo_tf,geom_to_models,parents,names,scale,inherit=None):
    """Preserve explicit occurrences and original model placement.

    Geometric transforms apply to a model's own mesh only, not its child
    models. Reflections are baked into vertices and winding corrected.
    Unsupported advanced FBX transforms are rejected by the native parser
    rather than silently labelled as verified structured geometry.
    """
    def ancestry(mid):
        result=[];seen=set();cur=int(mid)
        while cur:
            if cur in seen:raise ValueError("FBX model hierarchy contains a cycle")
            seen.add(cur);result.append(cur);cur=int(parents.get(cur,0))
        return result[::-1]
    parts=[]
    for gid,(verts,tris) in geometries.items():
        for mid in geom_to_models.get(gid) or [0]:
            chain=ancestry(mid);tf=np.eye(4)
            if any(n not in model_tf for n in chain):
                raise ValueError("FBX geometry refers to an unsupported/missing model")
            for n in chain:
                kind=(inherit or {}).get(n,0)
                # RSrs is ordinary matrix concatenation. RrSs coincides
                # with it only when parent scaling is uniform (or the
                # child has no rotation). Rrs also removes parent scale:
                # accept it only for unit parent scale. Refuse ambiguous
                # non-uniform cases rather than corrupt source placement.
                linear=tf[:3,:3];gram=linear.T@linear
                factor=float(np.trace(gram)/3)
                uniform=np.allclose(gram,np.eye(3)*factor,rtol=1e-9,atol=1e-10)
                if kind==0 and not uniform:
                    local=model_tf[n][:3,:3]
                    if not np.allclose(local,np.diag(np.diag(local)),rtol=0,atol=1e-10):
                        raise ValueError("Unsupported nonuniform RrSs FBX inheritance")
                elif kind==2 and not np.allclose(gram,np.eye(3),rtol=0,atol=1e-9):
                    raise ValueError("Unsupported scaled Rrs FBX inheritance")
                elif kind not in (0,1,2):raise ValueError("Unknown FBX InheritType")
                tf=tf@model_tf[n]
            tf=tf@geo_tf.get(mid,np.eye(4))
            v=(verts@tf[:3,:3].T+tf[:3,3])*scale
            det=float(np.linalg.det(tf[:3,:3]))
            if not np.isfinite(v).all() or not np.isfinite(det) or abs(det)<1e-12:
                raise ValueError("FBX geometry has a singular/nonfinite model transform")
            f=tris[:,[0,2,1]].copy() if det<0 else tris.copy()
            if (f<0).any() or (f>=len(v)).any():raise ValueError("FBX face index outside source geometry")
            mm=tf.copy();mm[:3,3]*=scale
            names_path=tuple(names.get(n,f"Model_{n}") for n in chain) or (f"Geometry_{gid}",)
            parts.append(FbxPart(int(gid),int(mid),names_path,np.ascontiguousarray(v),np.ascontiguousarray(f),mm,tuple(chain) or (-int(gid),)))
    if not parts:raise ValueError("No structured FBX mesh occurrences")
    return parts

def _structured_local_properties(props):
    """FBX SDK local transform stack; keep pivots and geometric offsets."""
    def vec(key,default=(0.,0.,0.)):
        a=props.get(key,default)
        if len(a)!=3:raise ValueError("Invalid FBX vector "+key)
        return np.asarray(a,dtype=float)
    def trans(v):
        M=np.eye(4);M[:3,3]=v;return M
    def scale(v):
        M=np.eye(4);M[:3,:3]=np.diag(v);return M
    def rot(v,order=0):
        from scipy.spatial.transform import Rotation
        orders=("xyz","xzy","yzx","yxz","zxy","zyx")
        if not 0<=order<len(orders):raise ValueError("Unsupported spherical FBX rotation order")
        seq=orders[order];angles=[v["xyz".index(a)] for a in seq]
        M=np.eye(4);M[:3,:3]=Rotation.from_euler(seq,angles,degrees=True).as_matrix();return M
    order=int(props.get("RotationOrder",[0])[0]);inherit=int(props.get("InheritType",[0])[0])
    rp,sp=vec("RotationPivot"),vec("ScalingPivot")
    t=(trans(vec("Lcl Translation"))@trans(vec("RotationOffset"))@trans(rp)
       @rot(vec("PreRotation"))@rot(vec("Lcl Rotation"),order)
       @np.linalg.inv(rot(vec("PostRotation")))@trans(-rp)@trans(vec("ScalingOffset"))
       @trans(sp)@scale(vec("Lcl Scaling",(1.,1.,1.)))@trans(-sp))
    g=trans(vec("GeometricTranslation"))@rot(vec("GeometricRotation"))@scale(vec("GeometricScaling",(1.,1.,1.)))
    return t,g,inherit

_STRUCTURED_PROPERTIES={"Lcl Translation","Lcl Rotation","Lcl Scaling","RotationOrder","InheritType",
    "PreRotation","PostRotation","RotationPivot","RotationOffset","ScalingPivot","ScalingOffset",
    "GeometricTranslation","GeometricRotation","GeometricScaling"}


def _load_binary_fbx(data: bytes, parts_mode: bool=False):
    version = struct.unpack_from("<I", data, 23)[0]
    is_64bit = version >= 7500
    offset = 27
    sentinel_size = 25 if is_64bit else 13

    top_nodes: list[dict[str, Any]] = []
    while offset < len(data) - sentinel_size:
        node, offset = _read_node(data, offset, is_64bit)
        if node is None:
            break
        top_nodes.append(node)

    geometries: dict[int, tuple[np.ndarray, np.ndarray]] = {}
    model_local_tf: dict[int, np.ndarray] = {}
    geom_to_models: dict[int, list[int]] = {}
    model_parent: dict[int, int] = {}
    model_names={};model_geo_tf={};model_inherit={}
    for node in top_nodes:
        if node["name"] == "Objects":
            for obj in node["children"]:
                obj_name = obj["name"]
                obj_id = int(obj["props"][0]) if obj["props"] and isinstance(obj["props"][0], (int, np.integer)) else id(obj)
                if obj_name == "Geometry":
                    verts_arr = None
                    idx_arr = None
                    for ch in obj["children"]:
                        if ch["name"] == "Vertices" and ch["props"]:
                            verts_arr = np.asarray(ch["props"][0], dtype=np.float64).reshape(-1, 3)
                        elif ch["name"] == "PolygonVertexIndex" and ch["props"]:
                            idx_arr = np.asarray(ch["props"][0], dtype=np.int64)
                    if verts_arr is not None and idx_arr is not None and len(verts_arr) >= 3:
                        tris = _triangulate_polygon_vertex_indices(idx_arr,verts_arr if parts_mode else None)
                        if len(tris) > 0:
                            geometries[obj_id] = (verts_arr, tris)
                elif obj_name == "Model":
                    tr = (0.0, 0.0, 0.0)
                    rot = (0.0, 0.0, 0.0)
                    sc = (1.0, 1.0, 1.0)
                    pre=(0.,0.,0.);gt=(0.,0.,0.);gr=(0.,0.,0.);gs=(1.,1.,1.)
                    model_names[obj_id]=_fbx_name(obj["props"][1] if len(obj["props"])>1 else None,f"Model_{obj_id}")
                    props={}
                    for ch in obj["children"]:
                        if ch["name"] == "Properties70":
                            for p70 in ch["children"]:
                                if p70["name"] == "P" and len(p70["props"]) >= 5:
                                    pname = str(p70["props"][0])
                                    if parts_mode and pname in _STRUCTURED_PROPERTIES:
                                        props[pname]=p70["props"][4:]
                                    if len(p70["props"])<7:continue
                                    vals = (float(p70["props"][4]), float(p70["props"][5]), float(p70["props"][6]))
                                    if pname == "Lcl Translation":
                                        tr = vals
                                    elif pname == "Lcl Rotation":
                                        rot = vals
                                    elif pname == "Lcl Scaling":
                                        sc = vals
                                    elif pname=="PreRotation":pre=vals
                                    elif pname=="GeometricTranslation":gt=vals
                                    elif pname=="GeometricRotation":gr=vals
                                    elif pname=="GeometricScaling":gs=vals
                    model_local_tf[obj_id] = _make_local_transform(tr,pre,(1.,1.,1.))@_make_local_transform((0.,0.,0.),rot,sc) if parts_mode else _make_local_transform(tr,rot,sc)
                    model_geo_tf[obj_id]=_make_local_transform(gt,gr,gs)
                    if parts_mode:
                        model_local_tf[obj_id],model_geo_tf[obj_id],model_inherit[obj_id]=_structured_local_properties(props)
        elif node["name"] == "Connections":
            for c in node["children"]:
                if c["name"] == "C" and len(c["props"]) >= 3 and str(c["props"][0]) == "OO":
                    child_id = int(c["props"][1])
                    parent_id = int(c["props"][2])
                    if child_id in geometries:
                        geom_to_models.setdefault(child_id, []).append(parent_id)
                    else:
                        model_parent[child_id] = parent_id

    if parts_mode:
        return _structured_parts(geometries,model_local_tf,model_geo_tf,geom_to_models,model_parent,model_names,_binary_unit_scale_to_mm(data),model_inherit)

    def world_tf(mid: int) -> np.ndarray:
        tf = model_local_tf.get(mid, np.eye(4, dtype=np.float64))
        visited = {mid}
        cur = model_parent.get(mid, 0)
        while cur and cur not in visited:
            visited.add(cur)
            if cur in model_local_tf:
                tf = model_local_tf[cur] @ tf
            cur = model_parent.get(cur, 0)
        return tf

    all_v: list[np.ndarray] = []
    all_f: list[np.ndarray] = []
    v_off = 0
    for gid, (verts, tris) in geometries.items():
        mids = geom_to_models.get(gid) or [0]
        for mid in mids:
            tf = world_tf(mid) if mid else np.eye(4, dtype=np.float64)
            v_tf = verts @ tf[:3, :3].T + tf[:3, 3][None, :]
            all_v.append(v_tf)
            all_f.append(tris + v_off)
            v_off += len(v_tf)

    if not all_v:
        raise ValueError("No triangle mesh geometry found inside binary FBX file.")
    scale = _binary_unit_scale_to_mm(data)
    return trimesh.Trimesh(vertices=np.vstack(all_v) * scale, faces=np.vstack(all_f), process=False)


def _extract_braced_blocks(text: str, header_pattern: str) -> list[tuple[re.Match, str]]:
    """Extract top-level balanced `{ ... }` bodies for all matches of header_pattern."""
    results: list[tuple[re.Match, str]] = []
    n = len(text)
    for m in re.finditer(header_pattern, text):
        brace_start = text.find("{", m.end() - 1)
        if brace_start < 0:
            continue
        depth = 0
        pos = brace_start
        while pos < n:
            ch = text[pos]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    results.append((m, text[brace_start + 1 : pos]))
                    break
            pos += 1
    return results


def _load_ascii_fbx(text: str, parts_mode: bool=False):
    """Parse ASCII FBX 7.x Geometry + Model local transforms + Connections hierarchy (with 6.x fallback)."""
    geometries: dict[int, tuple[np.ndarray, np.ndarray]] = {}
    model_local_tf: dict[int, np.ndarray] = {}
    geom_to_models: dict[int, list[int]] = {}
    model_parent: dict[int, int] = {}
    model_names={};model_geo_tf={};model_inherit={}

    # 1. Parse Geometry: <id>, "..." { ... Vertices: ... PolygonVertexIndex: ... }
    for m, body in _extract_braced_blocks(text, r"Geometry:\s*(\d+)\s*,[^\n{]*\{"):
        gid = int(m.group(1))
        vm = re.search(r"Vertices:\s*\*\d+\s*\{\s*a:\s*([0-9eE.+\-,\s]+)\}", body)
        im = re.search(r"PolygonVertexIndex:\s*\*\d+\s*\{\s*a:\s*([0-9\-,\s]+)\}", body)
        if not vm or not im:
            continue
        verts = np.fromstring(vm.group(1).replace("\n", " "), sep=",", dtype=np.float64)
        idx = np.fromstring(im.group(1).replace("\n", " "), sep=",", dtype=np.int64)
        if len(verts) < 9 or len(idx) < 3:
            continue
        verts = verts[: (len(verts) // 3) * 3].reshape(-1, 3)
        tris = _triangulate_polygon_vertex_indices(idx,verts if parts_mode else None)
        if len(tris) > 0:
            geometries[gid] = (verts, tris)

    # 2. Parse Model: <id>, "..." { ... Properties70 { P: "Lcl Translation" / "Lcl Rotation" / "Lcl Scaling" ... } }
    for m, body in _extract_braced_blocks(text, r"Model:\s*(\d+)\s*,[^\n{]*\{"):
        mid = int(m.group(1))
        nm=re.search(r'["]([^"]+)["]',m.group(0))
        model_names[mid]=_fbx_name(nm.group(1) if nm else None,f"Model_{mid}")
        tr = (0.0, 0.0, 0.0)
        rot = (0.0, 0.0, 0.0)
        sc = (1.0, 1.0, 1.0)
        pre_rot = (0.0, 0.0, 0.0)
        geo_tr = (0.0, 0.0, 0.0)
        geo_rot=(0.,0.,0.);geo_sc=(1.,1.,1.)
        if parts_mode:
            props={}
            for pm in re.finditer(r'P:\s*"([^"]+)"\s*,\s*"[^"]*"\s*,\s*"[^"]*"\s*,\s*"[^"]*"\s*,([^\n}]+)',body):
                if pm.group(1) in _STRUCTURED_PROPERTIES:
                    props[pm.group(1)]=[float(x) for x in re.findall(r'[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?',pm.group(2))]
            model_local_tf[mid],model_geo_tf[mid],model_inherit[mid]=_structured_local_properties(props)
            continue
        for pm in re.finditer(r'P:\s*"([^"]+)"[^\n]*',body):
                pname=pm.group(1)
                if pname in ("RotationOrder","InheritType","RotationPivot","RotationOffset","ScalingPivot","ScalingOffset","PostRotation"):
                    vals=re.findall(r'[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?',pm.group(0).split('",')[-1])
                    if vals and _unsupported_transform(pname,[float(v) for v in vals]):
                        raise ValueError("Unsupported structured FBX transform property: "+pname)
        for pm in re.finditer(
            r'P:\s*"(Lcl Translation|Lcl Rotation|Lcl Scaling|PreRotation|GeometricTranslation|GeometricRotation|GeometricScaling)"'
            r'\s*,\s*"[^"]*"\s*,\s*"[^"]*"\s*,\s*"[^"]*"\s*,\s*'
            r'([0-9eE.+\-]+)\s*,\s*([0-9eE.+\-]+)\s*,\s*([0-9eE.+\-]+)',
            body,
        ):
            pname = pm.group(1)
            vals = (float(pm.group(2)), float(pm.group(3)), float(pm.group(4)))
            if pname == "Lcl Translation":
                tr = vals
            elif pname == "Lcl Rotation":
                rot = vals
            elif pname == "Lcl Scaling":
                sc = vals
            elif pname == "PreRotation":
                pre_rot = vals
            elif pname == "GeometricTranslation":
                geo_tr = vals
            elif pname=="GeometricRotation":geo_rot=vals
            elif pname=="GeometricScaling":geo_sc=vals
        tf = _make_local_transform(tr, rot, sc)
        if any(abs(v) > 1e-9 for v in pre_rot):
            tf = _make_local_transform(tr, pre_rot, (1.0, 1.0, 1.0)) @ _make_local_transform((0.0, 0.0, 0.0), rot, sc)
        if not parts_mode and any(abs(v) > 1e-9 for v in geo_tr):
            tf = tf @ _make_local_transform(geo_tr, (0.0, 0.0, 0.0), (1.0, 1.0, 1.0))
        model_local_tf[mid] = tf
        model_geo_tf[mid]=_make_local_transform(geo_tr,geo_rot,geo_sc)

    # 3. Parse Connections: C: "OO", <child_id>, <parent_id>
    for cm in re.finditer(r'C:\s*"OO"\s*,\s*(\d+)\s*,\s*(\d+)', text):
        child_id = int(cm.group(1))
        parent_id = int(cm.group(2))
        if child_id in geometries:
            geom_to_models.setdefault(child_id, []).append(parent_id)
        else:
            model_parent[child_id] = parent_id

    if geometries and parts_mode:
        return _structured_parts(geometries,model_local_tf,model_geo_tf,geom_to_models,model_parent,model_names,_ascii_unit_scale_to_mm(text),model_inherit)
    if geometries:
        def world_tf(mid: int) -> np.ndarray:
            tf = model_local_tf.get(mid, np.eye(4, dtype=np.float64))
            visited = {mid}
            cur = model_parent.get(mid, 0)
            while cur and cur not in visited:
                visited.add(cur)
                if cur in model_local_tf:
                    tf = model_local_tf[cur] @ tf
                cur = model_parent.get(cur, 0)
            return tf

        all_v: list[np.ndarray] = []
        all_f: list[np.ndarray] = []
        v_off = 0
        for gid, (verts, tris) in geometries.items():
            mids = geom_to_models.get(gid) or [0]
            for mid in mids:
                tf = world_tf(mid) if mid else np.eye(4, dtype=np.float64)
                v_tf = verts @ tf[:3, :3].T + tf[:3, 3][None, :]
                all_v.append(v_tf)
                all_f.append(tris + v_off)
                v_off += len(v_tf)
        if all_v:
            scale = _ascii_unit_scale_to_mm(text)
            return trimesh.Trimesh(vertices=np.vstack(all_v) * scale, faces=np.vstack(all_f), process=False)

    if parts_mode:raise ValueError("Legacy FBX has no explicit model identity")
    # Legacy FBX 6.x ASCII fallback without object IDs
    v_blocks = re.findall(r"Vertices:\s*\*?\d*\s*\{?\s*(?:a:\s*)?([0-9eE.+\-,\s]+?)(?:\n\s*[A-Za-z]|\})", text)
    i_blocks = re.findall(r"PolygonVertexIndex:\s*\*?\d*\s*\{?\s*(?:a:\s*)?([0-9\-,\s]+?)(?:\n\s*[A-Za-z]|\})", text)
    all_v = []
    all_f = []
    v_off = 0
    for vb, ib in zip(v_blocks, i_blocks):
        verts = np.fromstring(vb.replace("\n", " "), sep=",", dtype=np.float64)
        idx = np.fromstring(ib.replace("\n", " "), sep=",", dtype=np.int64)
        if len(verts) < 9 or len(idx) < 3:
            continue
        verts = verts[: (len(verts) // 3) * 3].reshape(-1, 3)
        tris = _triangulate_polygon_vertex_indices(idx)
        if len(tris) > 0:
            all_v.append(verts)
            all_f.append(tris + v_off)
            v_off += len(verts)

    if not all_v:
        raise ValueError("No triangle mesh geometry found inside ASCII FBX file.")
    scale = _ascii_unit_scale_to_mm(text)
    return trimesh.Trimesh(vertices=np.vstack(all_v) * scale, faces=np.vstack(all_f), process=False)


def load_fbx_native(path: str | Path, scale_to_mm: float | None = None) -> trimesh.Trimesh:
    """Load Binary (v7.1-7.7) or ASCII FBX natively.

    ``scale_to_mm`` overrides the file's UnitScaleFactor. ``None`` keeps the
    declared unit (1 = already millimeters, 10 = centimeters, 1000 = meters).
    """
    raw = Path(path).read_bytes()
    if raw.startswith(_BINARY_MAGIC):
        mesh = _load_binary_fbx(raw)
        declared = _binary_unit_scale_to_mm(raw)
    else:
        text = raw.decode("utf-8", errors="ignore")
        mesh = _load_ascii_fbx(text)
        declared = _ascii_unit_scale_to_mm(text)
    # _load_* already applied the declared scale. Replace it when the caller overrides.
    if scale_to_mm is not None and declared not in (0.0, scale_to_mm):
        if declared > 0.0:
            mesh.vertices *= float(scale_to_mm) / declared
        else:
            mesh.vertices *= float(scale_to_mm)
    return mesh

def load_fbx_parts(path: str|Path, scale_to_mm: float|None=None) -> list[FbxPart]:
    """Load explicit FBX 7.x geometry occurrences separately; never weld objects."""
    raw=Path(path).read_bytes()
    if raw.startswith(_BINARY_MAGIC):
        parts=_load_binary_fbx(raw,parts_mode=True);declared=_binary_unit_scale_to_mm(raw)
    else:
        text=raw.decode("utf-8",errors="strict")
        parts=_load_ascii_fbx(text,parts_mode=True);declared=_ascii_unit_scale_to_mm(text)
    if scale_to_mm is None or scale_to_mm==declared:return parts
    ratio=float(scale_to_mm)/declared
    out=[]
    for a in parts:
        tf=a.world_transform_mm.copy();tf[:3,3]*=ratio
        out.append(FbxPart(a.geometry_id,a.model_id,a.model_path,a.vertices*ratio,a.faces,tf,a.model_path_ids))
    return out
