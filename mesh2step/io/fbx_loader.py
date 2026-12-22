"""Zero-dependency pure-Python Binary (v7.1-7.7) & ASCII FBX mesh loader."""

from __future__ import annotations

import math
import re
import struct
import zlib
from pathlib import Path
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


def _triangulate_polygon_vertex_indices(poly_idx: np.ndarray) -> np.ndarray:
    """Convert FBX PolygonVertexIndex (negative last index = ~idx) into (M, 3) triangles."""
    tris: list[tuple[int, int, int]] = []
    poly: list[int] = []
    for raw_i in poly_idx:
        v = int(raw_i)
        if v < 0:
            poly.append(-v - 1)
            n = len(poly)
            if n == 3:
                tris.append((poly[0], poly[1], poly[2]))
            elif n == 4:
                tris.append((poly[0], poly[1], poly[2]))
                tris.append((poly[0], poly[2], poly[3]))
            elif n > 4:
                v0 = poly[0]
                for k in range(1, n - 1):
                    tris.append((v0, poly[k], poly[k + 1]))
            poly.clear()
        else:
            poly.append(v)
    if not tris:
        return np.zeros((0, 3), dtype=np.int64)
    return np.asarray(tris, dtype=np.int64)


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


def _load_binary_fbx(data: bytes) -> trimesh.Trimesh:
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
                        tris = _triangulate_polygon_vertex_indices(idx_arr)
                        if len(tris) > 0:
                            geometries[obj_id] = (verts_arr, tris)
                elif obj_name == "Model":
                    tr = (0.0, 0.0, 0.0)
                    rot = (0.0, 0.0, 0.0)
                    sc = (1.0, 1.0, 1.0)
                    for ch in obj["children"]:
                        if ch["name"] == "Properties70":
                            for p70 in ch["children"]:
                                if p70["name"] == "P" and len(p70["props"]) >= 7:
                                    pname = str(p70["props"][0])
                                    vals = (float(p70["props"][4]), float(p70["props"][5]), float(p70["props"][6]))
                                    if pname == "Lcl Translation":
                                        tr = vals
                                    elif pname == "Lcl Rotation":
                                        rot = vals
                                    elif pname == "Lcl Scaling":
                                        sc = vals
                    model_local_tf[obj_id] = _make_local_transform(tr, rot, sc)
        elif node["name"] == "Connections":
            for c in node["children"]:
                if c["name"] == "C" and len(c["props"]) >= 3 and str(c["props"][0]) == "OO":
                    child_id = int(c["props"][1])
                    parent_id = int(c["props"][2])
                    if child_id in geometries:
                        geom_to_models.setdefault(child_id, []).append(parent_id)
                    else:
                        model_parent[child_id] = parent_id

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


def _load_ascii_fbx(text: str) -> trimesh.Trimesh:
    """Parse ASCII FBX 7.x Geometry + Model local transforms + Connections hierarchy (with 6.x fallback)."""
    geometries: dict[int, tuple[np.ndarray, np.ndarray]] = {}
    model_local_tf: dict[int, np.ndarray] = {}
    geom_to_models: dict[int, list[int]] = {}
    model_parent: dict[int, int] = {}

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
        tris = _triangulate_polygon_vertex_indices(idx)
        if len(tris) > 0:
            geometries[gid] = (verts, tris)

    # 2. Parse Model: <id>, "..." { ... Properties70 { P: "Lcl Translation" / "Lcl Rotation" / "Lcl Scaling" ... } }
    for m, body in _extract_braced_blocks(text, r"Model:\s*(\d+)\s*,[^\n{]*\{"):
        mid = int(m.group(1))
        tr = (0.0, 0.0, 0.0)
        rot = (0.0, 0.0, 0.0)
        sc = (1.0, 1.0, 1.0)
        pre_rot = (0.0, 0.0, 0.0)
        geo_tr = (0.0, 0.0, 0.0)
        for pm in re.finditer(
            r'P:\s*"(Lcl Translation|Lcl Rotation|Lcl Scaling|PreRotation|GeometricTranslation)"'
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
        tf = _make_local_transform(tr, rot, sc)
        if any(abs(v) > 1e-9 for v in pre_rot):
            tf = _make_local_transform(tr, pre_rot, (1.0, 1.0, 1.0)) @ _make_local_transform((0.0, 0.0, 0.0), rot, sc)
        if any(abs(v) > 1e-9 for v in geo_tr):
            tf = tf @ _make_local_transform(geo_tr, (0.0, 0.0, 0.0), (1.0, 1.0, 1.0))
        model_local_tf[mid] = tf

    # 3. Parse Connections: C: "OO", <child_id>, <parent_id>
    for cm in re.finditer(r'C:\s*"OO"\s*,\s*(\d+)\s*,\s*(\d+)', text):
        child_id = int(cm.group(1))
        parent_id = int(cm.group(2))
        if child_id in geometries:
            geom_to_models.setdefault(child_id, []).append(parent_id)
        else:
            model_parent[child_id] = parent_id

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
