"""Unified triangle mesh IO (STL / OBJ / PLY / OFF / FBX) and preprocessing."""

from __future__ import annotations

import importlib.util
import re
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

from ..core.types import MeshData, PipelineConfig

if TYPE_CHECKING:
    import trimesh

SUPPORTED_DIRECT_FORMATS: frozenset[str] = frozenset({".stl", ".obj", ".ply", ".off", ".glb", ".gltf"})
SUPPORTED_3MF_FORMATS: frozenset[str] = frozenset({".3mf"})
SUPPORTED_BRIDGE_FORMATS: frozenset[str] = frozenset({".fbx"})
SUPPORTED_MESH_EXTS: frozenset[str] = SUPPORTED_DIRECT_FORMATS | SUPPORTED_3MF_FORMATS | SUPPORTED_BRIDGE_FORMATS
SUPPORTED_FORMATS: frozenset[str] = SUPPORTED_MESH_EXTS  # backward-compatible alias


_3MF_UNIT_TO_MM: dict[str, float] = {
    "micron": 0.001,
    "millimeter": 1.0,
    "centimeter": 10.0,
    "inch": 25.4,
    "foot": 304.8,
    "meter": 1000.0,
}

_BINARY_STL_DTYPE = np.dtype(
    [("normal", "<f4", (3,)), ("v", "<f4", (3, 3)), ("attr", "<u2")]
)
_ASCII_VERTEX_RE = re.compile(rb"\bvertex\s+(\S+)\s+(\S+)\s+(\S+)", re.IGNORECASE)


def _parse_stl_triangles_fast(path: Path, *, with_encoding=False) -> np.ndarray | tuple[np.ndarray,str] | None:
    """Parse binary or ASCII STL into an (N, 3, 3) float64 triangle array without importing trimesh."""
    data = path.read_bytes()
    n_bytes = len(data)
    if n_bytes < 15:
        return None

    # Detect binary STL first: 80-byte header + uint32 count + count * 50 bytes
    is_ascii_header = (
        data[:5].lower() == b"solid"
        and b"facet" in data[:512].lower()
        and b"vertex" in data[:1024].lower()
    )
    if n_bytes >= 84 and not is_ascii_header:
        n_tris = struct.unpack_from("<I", data, 80)[0]
        if n_tris > 0 and n_bytes == 84 + n_tris * 50:
            arr = np.frombuffer(data, dtype=_BINARY_STL_DTYPE, count=n_tris, offset=84)
            tris = np.asarray(arr["v"], dtype=np.float64)
            if np.all(np.isfinite(tris)):
                return (tris,"binary_f32") if with_encoding else tris
            return None

    # ASCII STL fast path
    matches = _ASCII_VERTEX_RE.findall(data)
    if not matches or (len(matches) % 3) != 0:
        return None
    flat = np.asarray(matches, dtype=np.float64)
    if flat.ndim != 2 or flat.shape[1] != 3 or not np.all(np.isfinite(flat)):
        return None
    result=flat.reshape(-1,3,3)
    return (result,"ascii") if with_encoding else result


def _weld_vertices_fast(
    vertices: np.ndarray, faces: np.ndarray | None = None
) -> tuple[np.ndarray, np.ndarray]:
    """Weld coincident vertices at ~1e-7 mm quantization preserving first-occurrence order."""
    flat = np.ascontiguousarray(vertices, dtype=np.float64)
    quant = np.ascontiguousarray(np.round(flat * 1e7).astype(np.int64))
    quant_view = quant.view(np.dtype((np.void, quant.dtype.itemsize * 3))).ravel()
    _, first_idx, inv = np.unique(quant_view, return_index=True, return_inverse=True)
    order_first = np.argsort(first_idx)
    inv_remap = np.empty_like(order_first)
    inv_remap[order_first] = np.arange(len(order_first), dtype=order_first.dtype)
    new_verts = np.ascontiguousarray(flat[first_idx[order_first]], dtype=np.float64)
    if faces is None:
        new_faces = inv_remap[inv].reshape(-1, 3).astype(np.int64, copy=False)
    else:
        new_faces = inv_remap[inv[faces]].astype(np.int64, copy=False)
    return new_verts, new_faces


def _topology_preserving_area_mask(faces, areas):
    """Do not silently open an already closed source by dropping real slivers.

    The usual numerical cleanup threshold still applies to open/defective
    input. When a strictly positive tiny source triangle is essential for
    a closed edge-incidence graph, retain it. Exactly degenerate or
    nonfinite triangles are never rescued.
    """
    faces=np.asarray(faces,dtype=np.int64)
    areas=np.asarray(areas,dtype=float)
    finite=np.isfinite(areas)
    positive=finite & (areas>0.) & (faces[:,0]!=faces[:,1]) & (faces[:,1]!=faces[:,2]) & (faces[:,2]!=faces[:,0])
    stable=positive & (areas>1e-10)
    if not np.any(positive & ~stable):return stable
    def closed(mask):
        f=faces[mask]
        if not len(f):return False
        edges=np.sort(np.concatenate((f[:,[0,1]],f[:,[1,2]],f[:,[2,0]])),axis=1)
        _,counts=np.unique(edges,axis=0,return_counts=True)
        return bool(len(counts) and np.all(counts==2))
    return positive if closed(positive) and not closed(stable) else stable


def _fix_winding_manifold(
    faces: np.ndarray,
    f0: np.ndarray,
    f1: np.ndarray,
    same_dir: np.ndarray,
) -> tuple[np.ndarray, np.ndarray | None, bool]:
    """Repair inconsistent face winding on an orientable manifold mesh via BFS parity propagation.

    Returns ``(fixed_faces, flip_mask, is_orientable)``.
    """
    if not np.any(same_dir):
        return faces, None, True

    n_f = len(faces)
    # Build compact CSR-like undirected adjacency list over faces
    src = np.concatenate((f0, f1))
    dst = np.concatenate((f1, f0))
    sd = np.concatenate((same_dir, same_dir))

    order = np.argsort(src, kind="quicksort")
    src_s = src[order]
    dst_s = dst[order].tolist()
    sd_s = sd[order].tolist()

    counts = np.bincount(src_s, minlength=n_f)
    offsets = np.empty(n_f + 1, dtype=np.int64)
    offsets[0] = 0
    np.cumsum(counts, out=offsets[1:])
    offsets_list = offsets.tolist()

    parity = [-1] * n_f
    for start in range(n_f):
        if parity[start] != -1:
            continue
        parity[start] = 0
        stack = [start]
        while stack:
            cur = stack.pop()
            cur_p = parity[cur]
            for idx in range(offsets_list[cur], offsets_list[cur + 1]):
                nb = dst_s[idx]
                req_p = cur_p ^ (1 if sd_s[idx] else 0)
                nb_p = parity[nb]
                if nb_p == -1:
                    parity[nb] = req_p
                    stack.append(nb)
                elif nb_p != req_p:
                    return faces, None, False

    flip_mask = np.asarray(parity, dtype=np.int8) == 1
    if not np.any(flip_mask):
        return faces, None, True
    out_faces = faces.copy()
    out_faces[flip_mask] = out_faces[flip_mask][:, [0, 2, 1]]
    return out_faces, flip_mask, True


def _build_meshdata_from_vf_fast(
    vertices: np.ndarray,
    faces: np.ndarray,
    cfg: PipelineConfig,
    weld: bool = False,
) -> MeshData | None:
    """Convert (vertices, faces) into MeshData using pure-NumPy topology & winding repair.

    Returns None when fallback to trimesh is required (non-manifold edges, non-orientable
    surfaces, open mesh needing hole filling, or denoising/spike removal enabled).
    """
    if cfg.enable_denoising or cfg.enable_spike_removal:
        return None
    if len(faces) == 0 or len(vertices) < 3:
        return None

    vertices = np.ascontiguousarray(vertices, dtype=np.float64)
    faces = np.ascontiguousarray(faces, dtype=np.int64)
    if weld:
        vertices, faces = _weld_vertices_fast(vertices, faces)

    # 1. Remove degenerate / zero-area faces and unreferenced vertices
    v0 = vertices[faces[:, 0]]
    v1 = vertices[faces[:, 1]]
    v2 = vertices[faces[:, 2]]
    cross = np.cross(v1 - v0, v2 - v0)
    cross_norm = np.linalg.norm(cross, axis=1)
    face_areas = 0.5 * cross_norm
    valid_mask = _topology_preserving_area_mask(faces,face_areas)
    if not np.all(valid_mask):
        faces = faces[valid_mask]
        face_areas = face_areas[valid_mask]
        cross = cross[valid_mask]
        cross_norm = cross_norm[valid_mask]
        if len(faces) == 0:
            return None
        used_v, new_inv = np.unique(faces.ravel(), return_inverse=True)
        vertices = np.ascontiguousarray(vertices[used_v], dtype=np.float64)
        faces = new_inv.reshape(-1, 3).astype(np.int64, copy=False)

    n_f = len(faces)
    n_v = len(vertices)
    if n_f == 0 or n_v < 3:
        return None

    # 2. Half-edge topology, manifoldness, winding consistency & watertightness
    e_a = np.concatenate((faces[:, 0], faces[:, 1], faces[:, 2]))
    e_b = np.concatenate((faces[:, 1], faces[:, 2], faces[:, 0]))
    f_id = np.tile(np.arange(n_f, dtype=np.int64), 3)
    lo = np.minimum(e_a, e_b)
    hi = np.maximum(e_a, e_b)
    is_fwd = e_a < e_b
    stride = n_v + 1
    keys = lo * stride + hi

    order = np.argsort(keys, kind="quicksort")
    ks = keys[order]

    change = np.empty(ks.size + 1, dtype=bool)
    change[0] = True
    change[-1] = True
    if ks.size > 1:
        change[1:-1] = ks[1:] != ks[:-1]
    starts = np.flatnonzero(change)
    counts = np.diff(starts)

    # Non-manifold edges -> fallback to trimesh
    if counts.size == 0 or int(counts.max()) > 2:
        return None

    is_watertight = bool(np.all(counts == 2))

    # Open mesh needing hole filling -> fallback to trimesh + fill_mesh_holes
    if not is_watertight and cfg.fill_holes and n_f <= 20000:
        return None

    pair_mask = counts == 2
    if np.any(pair_mask):
        pair_starts = starts[:-1][pair_mask]
        idx0 = order[pair_starts]
        idx1 = order[pair_starts + 1]
        adj_f0 = f_id[idx0]
        adj_f1 = f_id[idx1]
        same_dir = is_fwd[idx0] == is_fwd[idx1]
        if np.any(same_dir):
            faces, flip_mask, ok = _fix_winding_manifold(faces, adj_f0, adj_f1, same_dir)
            if not ok:
                return None
            if flip_mask is not None:
                cross = cross.copy()
                cross[flip_mask] = -cross[flip_mask]
        face_adjacency = np.column_stack((adj_f0, adj_f1)).astype(np.int64, copy=False)
        face_adjacency_edges = np.column_stack((lo[idx0], hi[idx0])).astype(np.int64, copy=False)
    else:
        face_adjacency = np.empty((0, 2), dtype=np.int64)
        face_adjacency_edges = np.empty((0, 2), dtype=np.int64)

    # 3. Outward normal orientation check via signed volume (matches trimesh.repair.fix_normals)
    v0 = vertices[faces[:, 0]]
    v1 = vertices[faces[:, 1]]
    v2 = vertices[faces[:, 2]]
    if is_watertight:
        signed_vol = float(np.sum(np.einsum("ij,ij->i", v0, np.cross(v1, v2))) / 6.0)
        if signed_vol < 0.0:
            faces = np.ascontiguousarray(faces[:, [0, 2, 1]], dtype=np.int64)
            cross = -cross

    norms = np.where(cross_norm > 0., cross_norm, 1.)[:, None]
    face_normals = np.ascontiguousarray(cross / norms, dtype=np.float64)
    face_centroids = (v0 + v1 + v2) * (1.0 / 3.0)

    if len(face_adjacency) > 0:
        n0 = face_normals[face_adjacency[:, 0]]
        n1 = face_normals[face_adjacency[:, 1]]
        dots = np.clip(np.einsum("ij,ij->i", n0, n1), -1.0, 1.0)
        face_adjacency_angles = np.arccos(dots)
    else:
        face_adjacency_angles = np.zeros((0,), dtype=np.float64)

    sharp_rad = np.deg2rad(cfg.sharp_angle_deg)
    sharp_edge_mask = face_adjacency_angles >= sharp_rad

    bbox_min = vertices.min(axis=0)
    bbox_max = vertices.max(axis=0)
    bbox_diag = float(np.linalg.norm(bbox_max - bbox_min))

    return MeshData(
        vertices=vertices,
        faces=faces,
        face_normals=face_normals,
        face_areas=face_areas,
        face_centroids=face_centroids,
        face_adjacency=face_adjacency,
        face_adjacency_angles=face_adjacency_angles,
        face_adjacency_edges=face_adjacency_edges,
        sharp_edge_mask=sharp_edge_mask,
        bbox_diag=bbox_diag,
        is_watertight=is_watertight,
    )


def _weld_and_split_stl_components_fast(
    path: Path, length_unit: str | None = None,
) -> list[tuple[np.ndarray, np.ndarray]] | None:
    """Fast pure-NumPy/SciPy STL loader + vertex welder + edge-adjacency component splitter.

    Handles multi-body soups with touching/coplanar faces (non-manifold shared edges with
    count > 2) cleanly by splitting on manifold face adjacency (edge count == 2), matching
    ``trimesh.graph.split(only_watertight=False, repair=False)`` without importing trimesh
    or requiring networkx.
    """
    if path.suffix.lower() != ".stl":
        return None
    try:
        tris = _parse_stl_triangles_fast(path)
        if tris is None or len(tris) == 0:
            return None

        from scipy.sparse import coo_matrix
        from scipy.sparse.csgraph import connected_components

        scale = length_scale_for_unit(path, length_unit)
        if scale not in (None, 1.0):
            tris = tris * float(scale)
        vertices, faces = _weld_vertices_fast(tris.reshape(-1, 3))
        if len(faces) == 0 or len(vertices) < 3:
            return None

        # Remove zero-area degenerate faces before splitting
        v0 = vertices[faces[:, 0]]
        v1 = vertices[faces[:, 1]]
        v2 = vertices[faces[:, 2]]
        e1 = v1 - v0
        e2 = v2 - v0
        cx = e1[:, 1] * e2[:, 2] - e1[:, 2] * e2[:, 1]
        cy = e1[:, 2] * e2[:, 0] - e1[:, 0] * e2[:, 2]
        cz = e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0]
        area_sq = 0.25 * (cx * cx + cy * cy + cz * cz)
        valid_mask = _topology_preserving_area_mask(faces,np.sqrt(area_sq))
        if not np.all(valid_mask):
            faces = faces[valid_mask]
            if len(faces) == 0:
                return None

        n_f = len(faces)
        n_v = len(vertices)
        e_a = np.concatenate((faces[:, 0], faces[:, 1], faces[:, 2]))
        e_b = np.concatenate((faces[:, 1], faces[:, 2], faces[:, 0]))
        f_id = np.tile(np.arange(n_f, dtype=np.int64), 3)
        lo = np.minimum(e_a, e_b)
        hi = np.maximum(e_a, e_b)
        keys = lo * (n_v + 1) + hi

        order = np.argsort(keys, kind="quicksort")
        ks = keys[order]
        change = np.empty(ks.size + 1, dtype=bool)
        change[0] = True
        change[-1] = True
        if ks.size > 1:
            change[1:-1] = ks[1:] != ks[:-1]
        starts = np.flatnonzero(change)
        counts = np.diff(starts)

        pair_mask = counts == 2
        if np.any(pair_mask):
            pair_starts = starts[:-1][pair_mask]
            f0 = f_id[order[pair_starts]]
            f1 = f_id[order[pair_starts + 1]]
            adj = coo_matrix(
                (np.ones(len(f0), dtype=np.int8), (f0, f1)),
                shape=(n_f, n_f),
            )
            n_comp, labels = connected_components(adj, directed=False)
        else:
            n_comp = n_f
            labels = np.arange(n_f, dtype=np.int32)

        comp_order = np.argsort(labels, kind="mergesort")
        sorted_labels = labels[comp_order]
        c_change = np.empty(n_f + 1, dtype=bool)
        c_change[0] = True
        c_change[-1] = True
        if n_f > 1:
            c_change[1:-1] = sorted_labels[1:] != sorted_labels[:-1]
        c_starts = np.flatnonzero(c_change)

        components: list[tuple[np.ndarray, np.ndarray]] = []
        for ci in range(n_comp):
            f_slice = comp_order[c_starts[ci] : c_starts[ci + 1]]
            cf = faces[f_slice]
            used_v, new_inv = np.unique(cf.ravel(), return_inverse=True)
            c_verts = np.ascontiguousarray(vertices[used_v], dtype=np.float64)
            c_faces = new_inv.reshape(-1, 3).astype(np.int64, copy=False)
            components.append((c_verts, c_faces))
        return components
    except Exception:
        return None


def _build_meshdata_from_triangles_fast(
    tris: np.ndarray, cfg: PipelineConfig
) -> MeshData | None:
    """Convert raw (N, 3, 3) triangles to MeshData matching trimesh preprocessing, or None to fallback."""
    if tris.ndim != 3 or tris.shape[1:] != (3, 3) or len(tris) == 0:
        return None
    vertices, faces = _weld_vertices_fast(tris.reshape(-1, 3))
    return _build_meshdata_from_vf_fast(vertices, faces, cfg, weld=False)


def _try_load_stl_fast(path: Path, cfg: PipelineConfig) -> MeshData | None:
    """Fast pure-NumPy STL loader bypassing trimesh import; returns None on any fallback condition."""
    if cfg.enable_denoising:
        return None
    if path.suffix.lower() != ".stl":
        return None
    try:
        parsed=_parse_stl_triangles_fast(path,with_encoding=True)
        if parsed is None:
            return None
        tris,encoding=parsed
        scale = length_scale_for_unit(path, cfg.input_unit)
        # Exact source serialization resolution in units of mm (not
        # coordinate extent alone). No new positions are introduced.
        ulp_mm=0.
        if encoding=="binary_f32":
            # Coordinate-wise largest float32 spacing gives a conservative
            # norm bound without allocating multiple full triangle arrays.
            peak=np.maximum(tris.max(axis=(0,1)),-tris.min(axis=(0,1)))
            steps=np.spacing(peak.astype(np.float32)).astype(np.float64)
            ulp_mm=float(np.linalg.norm(steps))*abs(float(scale or 1.))
        if scale not in (None, 1.0):
            tris = tris * float(scale)
        md=_build_meshdata_from_triangles_fast(tris, cfg)
        if (md is not None and len(md.faces)<=100000 and not md.is_watertight and not cfg.fill_holes
                and not cfg.enable_spike_removal and not cfg.enable_denoising):
            from .source_conformance import conform_source_t_junctions
            fixed=conform_source_t_junctions(md.vertices,md.faces,tolerance_mm=cfg.rms_threshold_mm,
                serialized_coordinate_ulp_mm=ulp_mm)
            if fixed is not None:
                f,proof=fixed
                conformed=_build_meshdata_from_vf_fast(md.vertices,f,cfg,weld=False)
                if conformed is not None and conformed.is_watertight:
                    # The initial T-junction normalization can expose an
                    # isolated original binary-STL foldback sliver. A
                    # source-supported diagonal flip preserves the exact
                    # oriented outer patch boundary and every source vertex.
                    # Charge the two independently proved bounds additively.
                    if ulp_mm>0:
                        from .source_conformance import unfold_serialized_source_slivers
                        flip=unfold_serialized_source_slivers(conformed.vertices,conformed.faces,
                            serialized_coordinate_ulp_mm=ulp_mm,tolerance_mm=cfg.rms_threshold_mm)
                        if flip is not None:
                            flipped,foldback=flip
                            initial=float(proof["bounded_geometry_change_mm"])
                            total=initial+float(foldback["bounded_geometry_change_mm"])
                            if total<=min(2*ulp_mm,cfg.rms_threshold_mm*.001,5.e-5):
                                corrected=_build_meshdata_from_vf_fast(conformed.vertices,flipped,cfg,weld=False)
                                if corrected is not None and corrected.is_watertight and len(corrected.faces)==len(conformed.faces):
                                    conformed=corrected
                                    proof["pre_foldback_bounded_geometry_change_mm"]=initial
                                    proof["serialized_foldback"]=foldback
                                    proof["bounded_geometry_change_mm"]=total
                    conformed.preprocess_report={"geometry_repair_applied":False,
                        "source_faces":len(md.faces),"result_faces":len(f),"source_watertight":False,
                        "result_watertight":True,"unit":"mm","source_topology_conformance":proof}
                    return conformed
        return md
    except Exception:
        return None


def _parse_3mf_transform(attr: str | None) -> np.ndarray:
    """Parse a 3MF 12-float affine matrix string into a 4x4 row-vector transform."""
    mat = np.eye(4, dtype=np.float64)
    if not attr:
        return mat
    vals = [float(x) for x in attr.strip().split()]
    if len(vals) != 12:
        return mat
    # 3MF stores m00 m01 m02 m10 m11 m12 m20 m21 m22 m30 m31 m32 (row-vector v @ M[:3,:3] + M[3,:3])
    mat[0, :3] = vals[0:3]
    mat[1, :3] = vals[3:6]
    mat[2, :3] = vals[6:9]
    mat[3, :3] = vals[9:12]
    return mat


def _load_3mf_native(path: Path) -> trimesh.Trimesh:
    """Zero-dependency native 3MF (ZIP + XML) loader with unit scaling and component transforms."""
    import xml.etree.ElementTree as ET
    import zipfile
    import trimesh

    with zipfile.ZipFile(path, "r") as zf:
        model_names = [
            n for n in zf.namelist()
            if n.lower().endswith(".model") and not n.startswith("__MACOSX/")
        ]
        if not model_names:
            raise ValueError(f"3MF archive '{path.name}' contains no .model XML entries.")
        # Prefer standard 3D/3dmodel.model first
        model_names.sort(key=lambda n: (0 if n.lower() == "3d/3dmodel.model" else 1, n))

        all_meshes: list[trimesh.Trimesh] = []
        for mname in model_names:
            root = ET.fromstring(zf.read(mname))
            unit = (root.attrib.get("unit") or "millimeter").strip().lower()
            scale = _3MF_UNIT_TO_MM.get(unit, 1.0)

            def _local(tag: str) -> str:
                return tag.rsplit("}", 1)[-1].lower()

            obj_meshes: dict[str, tuple[np.ndarray, np.ndarray]] = {}
            obj_components: dict[str, list[tuple[str, np.ndarray]]] = {}
            build_items: list[tuple[str, np.ndarray]] = []

            for elem in root.iter():
                lt = _local(elem.tag)
                if lt == "object":
                    oid = elem.attrib.get("id", "")
                    if not oid:
                        continue
                    verts_list: list[list[float]] = []
                    faces_list: list[list[int]] = []
                    comps_list: list[tuple[str, np.ndarray]] = []
                    for child in elem:
                        clt = _local(child.tag)
                        if clt == "mesh":
                            for mchild in child:
                                mlt = _local(mchild.tag)
                                if mlt == "vertices":
                                    for v in mchild:
                                        if _local(v.tag) == "vertex":
                                            verts_list.append([
                                                float(v.attrib["x"]),
                                                float(v.attrib["y"]),
                                                float(v.attrib["z"]),
                                            ])
                                elif mlt == "triangles":
                                    for t in mchild:
                                        if _local(t.tag) == "triangle":
                                            faces_list.append([
                                                int(t.attrib["v1"]),
                                                int(t.attrib["v2"]),
                                                int(t.attrib["v3"]),
                                            ])
                        elif clt == "components":
                            for comp in child:
                                if _local(comp.tag) == "component":
                                    cid = comp.attrib.get("objectid", "")
                                    if cid:
                                        comps_list.append((cid, _parse_3mf_transform(comp.attrib.get("transform"))))
                    if verts_list and faces_list:
                        obj_meshes[oid] = (
                            np.asarray(verts_list, dtype=np.float64),
                            np.asarray(faces_list, dtype=np.int64),
                        )
                    if comps_list:
                        obj_components[oid] = comps_list
                elif lt == "build":
                    for item in elem:
                        if _local(item.tag) == "item":
                            oid = item.attrib.get("objectid", "")
                            if oid:
                                build_items.append((oid, _parse_3mf_transform(item.attrib.get("transform"))))

            def _emit_object(oid: str, xform: np.ndarray, depth: int = 0) -> None:
                if depth > 16:
                    return
                if oid in obj_meshes:
                    v_arr, f_arr = obj_meshes[oid]
                    v_tr = (v_arr @ xform[:3, :3] + xform[3, :3]) * scale
                    all_meshes.append(trimesh.Trimesh(vertices=v_tr, faces=f_arr, process=False))
                for cid, cxform in obj_components.get(oid, ()):
                    _emit_object(cid, cxform @ xform, depth + 1)

            if build_items:
                for oid, xform in build_items:
                    _emit_object(oid, xform)
            else:
                for oid in obj_meshes:
                    _emit_object(oid, np.eye(4, dtype=np.float64))

        if not all_meshes:
            raise ValueError(f"3MF file '{path.name}' contains no triangle geometry.")
        return all_meshes[0] if len(all_meshes) == 1 else trimesh.util.concatenate(all_meshes)


class FBXBackendNotFoundError(RuntimeError):
    """Raised when loading an .fbx file without any supported FBX conversion backend."""


def detect_fbx_backend() -> str | None:
    """Detect the first available FBX loading/conversion backend in the current environment.

    Checks in priority order:
    1. ``pyassimp`` Python package
    2. ``assimp`` CLI executable
    3. ``fbx2gltf`` / ``FBX2glTF`` CLI executable
    4. ``open3d`` Python package
    """
    if importlib.util.find_spec("pyassimp") is not None:
        return "pyassimp"
    if shutil.which("assimp") is not None:
        return "assimp"
    if shutil.which("fbx2gltf") is not None or shutil.which("FBX2glTF") is not None:
        return "fbx2gltf"
    if importlib.util.find_spec("open3d") is not None:
        return "open3d"
    return None


def _coerce_to_trimesh(loaded: Any, source_desc: str) -> trimesh.Trimesh:
    """Convert a trimesh.load result (Trimesh or Scene) into a single Trimesh."""
    import trimesh

    if isinstance(loaded, trimesh.Trimesh):
        return loaded
    if isinstance(loaded, trimesh.Scene):
        if not loaded.geometry:
            raise ValueError(f"Scene from {source_desc} contains no geometry.")
        dumped = loaded.dump(concatenate=True)
        if isinstance(dumped, trimesh.Trimesh):
            return dumped
        if isinstance(dumped, list) and dumped:
            return trimesh.util.concatenate(dumped)
    raise ValueError(
        f"Expected a triangle mesh or scene from {source_desc}, got {type(loaded).__name__}"
    )


def _load_fbx_via_pyassimp(path: Path) -> trimesh.Trimesh:
    import pyassimp  # type: ignore[import-not-found]
    import trimesh

    with pyassimp.load(str(path)) as scene:
        meshes: list[trimesh.Trimesh] = []
        for m in scene.meshes:
            verts = np.asarray(m.vertices, dtype=np.float64)
            faces = np.asarray(m.faces, dtype=np.int64)
            if len(verts) > 0 and len(faces) > 0:
                meshes.append(trimesh.Trimesh(vertices=verts, faces=faces, process=False))
        if not meshes:
            raise ValueError(f"FBX file {path} contains no triangle meshes.")
        return meshes[0] if len(meshes) == 1 else trimesh.util.concatenate(meshes)


def _load_fbx_via_assimp_cli(path: Path) -> trimesh.Trimesh:
    import trimesh

    assimp_bin = shutil.which("assimp")
    if assimp_bin is None:
        raise FBXBackendNotFoundError("assimp CLI executable not found in PATH.")
    with tempfile.TemporaryDirectory(prefix="mesh2step_fbx_") as tmpdir:
        out_glb = Path(tmpdir) / "converted.glb"
        res = subprocess.run(
            [assimp_bin, "export", str(path), str(out_glb)],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode != 0 or not out_glb.exists():
            raise RuntimeError(
                f"assimp CLI failed to convert {path} (exit={res.returncode}): {res.stderr.strip()}"
            )
        loaded = trimesh.load(str(out_glb), force="mesh", process=False)
        return _coerce_to_trimesh(loaded, str(path))


def _load_fbx_via_fbx2gltf(path: Path) -> trimesh.Trimesh:
    import trimesh

    cli_bin = shutil.which("fbx2gltf") or shutil.which("FBX2glTF")
    if cli_bin is None:
        raise FBXBackendNotFoundError("fbx2gltf / FBX2glTF executable not found in PATH.")
    with tempfile.TemporaryDirectory(prefix="mesh2step_fbx_") as tmpdir:
        out_base = Path(tmpdir) / "converted"
        res = subprocess.run(
            [cli_bin, "--binary", "-i", str(path), "-o", str(out_base)],
            capture_output=True,
            text=True,
            check=False,
        )
        out_glb = out_base.with_suffix(".glb")
        if res.returncode != 0 or not out_glb.exists():
            raise RuntimeError(
                f"fbx2gltf failed to convert {path} (exit={res.returncode}): {res.stderr.strip()}"
            )
        loaded = trimesh.load(str(out_glb), force="mesh", process=False)
        return _coerce_to_trimesh(loaded, str(path))


def _load_fbx_via_open3d(path: Path) -> trimesh.Trimesh:
    import open3d as o3d  # type: ignore[import-not-found]
    import trimesh

    o3d_mesh = o3d.io.read_triangle_mesh(str(path))
    verts = np.asarray(o3d_mesh.vertices, dtype=np.float64)
    faces = np.asarray(o3d_mesh.triangles, dtype=np.int64)
    if len(verts) == 0 or len(faces) == 0:
        raise ValueError(f"Open3D loaded an empty mesh from FBX file: {path}")
    return trimesh.Trimesh(vertices=verts, faces=faces, process=False)


_LENGTH_UNIT_TO_MM = {"mm": 1.0, "cm": 10.0, "m": 1000.0}


def length_scale_for_unit(path: str | Path, unit: str | None) -> float | None:
    """Return an explicit millimeters-per-file-unit, or None to keep the loader default.

    ``auto`` / empty keeps FBX UnitScaleFactor and leaves STL/OBJ/PLY unchanged.
    ``mm`` / ``cm`` / ``m`` always override the file header.
    """
    key = (unit or "auto").strip().lower()
    if key in ("", "auto"):
        return None
    if key not in _LENGTH_UNIT_TO_MM:
        raise ValueError(f"Unknown length unit '{unit}'. Use auto, mm, cm, or m.")
    return _LENGTH_UNIT_TO_MM[key]


def _scale_meshdata(mesh, scale: float | None):
    """Scale an already-built MeshData when the user overrides the file unit."""
    if scale in (None, 1.0):
        return mesh
    s = float(scale)
    mesh.vertices = np.asarray(mesh.vertices, dtype=np.float64) * s
    mesh.face_areas = np.asarray(mesh.face_areas, dtype=np.float64) * (s * s)
    mesh.face_centroids = np.asarray(mesh.face_centroids, dtype=np.float64) * s
    mesh.bbox_diag = float(mesh.bbox_diag) * s
    return mesh


def _apply_vertex_scale(mesh: trimesh.Trimesh, scale: float) -> trimesh.Trimesh:
    if scale != 1.0:
        mesh.vertices = np.asarray(mesh.vertices, dtype=np.float64) * float(scale)
    return mesh


def load_mesh_with_fbx_bridge(path: str | Path, length_unit: str | None = "auto") -> trimesh.Trimesh:
    """Load a triangle mesh from STL/OBJ/PLY/OFF/GLB/GLTF directly or FBX via backend bridge.

    Supported direct formats (via ``trimesh``):
        ``.stl``, ``.obj``, ``.ply``, ``.off``, ``.glb``, ``.gltf``

    Supported bridge format:
        ``.fbx`` (auto-detects ``pyassimp``, ``assimp`` CLI, ``fbx2gltf``, or ``open3d``;
        raises :class:`FBXBackendNotFoundError` with installation instructions if none is installed).
    """
    file_path = Path(path)
    if not file_path.exists():
        raise FileNotFoundError(f"Mesh file not found: {file_path}")

    ext = file_path.suffix.lower()
    explicit_scale = length_scale_for_unit(file_path, length_unit)
    if ext in SUPPORTED_DIRECT_FORMATS:
        import trimesh

        loaded = trimesh.load(str(file_path), force="mesh", process=False)
        loaded = _coerce_to_trimesh(loaded, str(file_path))
        if explicit_scale not in (None, 1.0):
            _apply_vertex_scale(loaded, explicit_scale)
        return loaded

    if ext in SUPPORTED_3MF_FORMATS:
        loaded = _load_3mf_native(file_path)
        if explicit_scale not in (None, 1.0):
            _apply_vertex_scale(loaded, explicit_scale)
        return loaded

    if ext in SUPPORTED_BRIDGE_FORMATS:
        import trimesh
        from .fbx_loader import load_fbx_parts
        try:
            parts=load_fbx_parts(file_path,explicit_scale)
        except ValueError as exc:
            if "Legacy FBX has no explicit model identity" not in str(exc):raise
        else:
            vv=[];ff=[];off=0
            for part in parts:
                vv.append(part.vertices);ff.append(part.faces+off);off+=len(part.vertices)
            return trimesh.Trimesh(vertices=np.vstack(vv),faces=np.vstack(ff),process=False)
        backend = detect_fbx_backend()
        if backend == "pyassimp":
            loaded = _load_fbx_via_pyassimp(file_path)
        elif backend == "assimp":
            loaded = _load_fbx_via_assimp_cli(file_path)
        elif backend == "fbx2gltf":
            loaded = _load_fbx_via_fbx2gltf(file_path)
        elif backend == "open3d":
            loaded = _load_fbx_via_open3d(file_path)
        else:
            loaded = None
        if loaded is None:
            try:
                from .fbx_loader import load_fbx_native

                return load_fbx_native(file_path, scale_to_mm=explicit_scale)
            except Exception:
                pass
        else:
            # External bridges keep file units. Apply an explicit choice, or the FBX header in auto mode.
            from .fbx_loader import _ascii_unit_scale_to_mm, _binary_unit_scale_to_mm, _BINARY_MAGIC

            scale = explicit_scale
            if scale is None:
                raw = file_path.read_bytes()
                scale = (
                    _binary_unit_scale_to_mm(raw)
                    if raw.startswith(_BINARY_MAGIC)
                    else _ascii_unit_scale_to_mm(raw.decode("utf-8", errors="ignore"))
                )
            return _apply_vertex_scale(loaded, scale if scale else 1.0)
        raise FBXBackendNotFoundError(
            f"Cannot load FBX file '{file_path.name}': no FBX bridge backend found "
            "(checked: pyassimp, assimp CLI, fbx2gltf, open3d). "
            "Install one of the following to enable FBX support:\n"
            "  - Ubuntu/Debian CLI: sudo apt-get install -y assimp-utils\n"
            "  - Python pyassimp:   pip install pyassimp (requires libassimp)\n"
            "  - FBX2glTF CLI:      install FBX2glTF and add 'fbx2gltf' to PATH\n"
            "  - Python Open3D:     pip install open3d\n"
            "Alternatively, export the model as .stl, .obj, .ply, .off, .glb, or .gltf."
        )

    supported_str = ", ".join(sorted(SUPPORTED_MESH_EXTS))
    raise ValueError(
        f"Unsupported mesh format '{ext}' for '{file_path.name}'. "
        f"Supported formats: {supported_str}."
    )


def _optional_geometry_repair(mesh, cfg):
    """Explicit opt-in scan repair with source metrics and source snapshot.

    Cleanup of duplicate/zero-area data is separate. For large repaired
    meshes the raw snapshot is withheld and grading stays reference-only.
    """
    requested = bool(cfg.fill_holes or cfg.enable_denoising or cfg.enable_spike_removal)
    report = {"unit": "mm", "source_faces": len(mesh.faces), "source_vertices": len(mesh.vertices),
              "source_watertight": bool(mesh.is_watertight), "geometry_repair_applied": False,
              "added_triangles": 0, "removed_triangles": 0, "denoising": False,
              "spike_removal": False}
    src_v = src_f = None
    if requested and len(mesh.faces) <= 500_000:
        src_v = np.array(mesh.vertices, copy=True)
        src_f = np.array(mesh.faces, copy=True)
    if cfg.fill_holes and not mesh.is_watertight and len(mesh.faces) <= 20000:
        from .denoising import fill_mesh_holes
        report["added_triangles"] = int(fill_mesh_holes(mesh, max_diameter_mm=cfg.scan_max_hole_diameter_mm))
    if cfg.enable_spike_removal:
        from .denoising import remove_outlier_spikes, recover_isolated_cylinder_rim_spikes
        count = len(mesh.faces)
        mesh, local_count = remove_outlier_spikes(mesh, mad_thresh=cfg.spike_mad_thresh)
        mesh, rim_count = recover_isolated_cylinder_rim_spikes(mesh, noise_mm=max(.03,cfg.rms_threshold_mm*1.6))
        report["removed_triangles"] = max(0, count - len(mesh.faces))
        report["spike_removal_requested"] = True
        report["spike_vertices_repaired"] = int(local_count+rim_count)
        report["cylinder_rim_spikes_repaired"] = int(rim_count)
        report["spike_removal"] = bool(local_count+rim_count)
    if cfg.enable_denoising:
        from .denoising import bilateral_denoise_mesh, denoise_supported_cylinder_scan
        before_denoise=np.asarray(mesh.vertices).copy()
        projected=denoise_supported_cylinder_scan(mesh,cfg.denoise_max_displacement_mm)
        if projected is not None:
            mesh,max_move=projected
            report["denoising_method"]="source_supported_capped_cylinder"
            report["denoising_max_displacement_mm"]=max_move
        else:
            mesh = bilateral_denoise_mesh(mesh, iterations=cfg.denoise_iterations,
                                         sigma_r_deg=cfg.denoise_sigma_r_deg,
                                         max_displacement_mm=cfg.denoise_max_displacement_mm,
                                         preserve_feature_angle_deg=cfg.sharp_angle_deg)
            report["denoising_method"]="feature_preserving_bilateral"
        after_denoise=np.asarray(mesh.vertices)
        report["denoising_requested"] = True
        report["denoising"] = bool(before_denoise.shape!=after_denoise.shape or
                                     np.any(np.linalg.norm(before_denoise-after_denoise,axis=1)>1e-10))
    report["geometry_repair_applied"] = bool(report["added_triangles"] or report["removed_triangles"] or report["denoising"] or report["spike_removal"])
    if report["geometry_repair_applied"]:
        report["raw_reference_retained"] = src_v is not None
        if src_v is not None and len(src_v) == len(mesh.vertices):
            report["max_vertex_displacement_mm"] = float(np.linalg.norm(np.asarray(mesh.vertices)-src_v,axis=1).max())
        else:
            report["max_vertex_displacement_mm"] = None
    else:
        src_v = src_f = None
    report["result_faces"] = len(mesh.faces)
    report["result_vertices"] = len(mesh.vertices)
    report["result_watertight"] = bool(mesh.is_watertight)
    return mesh,report,src_v,src_f


def _trimesh_to_meshdata(mesh: trimesh.Trimesh, cfg: PipelineConfig) -> MeshData:
    """Preprocess an in-memory Trimesh component into MeshData (matching io_preprocess.py)."""
    if not cfg.enable_denoising and not cfg.enable_spike_removal:
        fast_md = _build_meshdata_from_vf_fast(
            np.asarray(mesh.vertices, dtype=np.float64),
            np.asarray(mesh.faces, dtype=np.int64),
            cfg,
            weld=True,
        )
        if fast_md is not None:
            return fast_md

    import trimesh

    mesh = mesh.copy()
    mesh.merge_vertices()

    areas = mesh.area_faces
    valid_mask = _topology_preserving_area_mask(np.asarray(mesh.faces),areas)
    if not np.all(valid_mask):
        mesh.update_faces(valid_mask)
        mesh.remove_unreferenced_vertices()

    mesh, repair_report, source_v, source_f = _optional_geometry_repair(mesh, cfg)
    try:
        trimesh.repair.fix_winding(mesh)
        trimesh.repair.fix_normals(mesh)
    except Exception:
        pass

    vertices = np.asarray(mesh.vertices, dtype=np.float64)
    faces = np.asarray(mesh.faces, dtype=np.int64)
    face_normals = np.asarray(mesh.face_normals, dtype=np.float64)
    norms = np.linalg.norm(face_normals, axis=1, keepdims=True)
    norms = np.where(norms < 1e-12, 1.0, norms)
    face_normals = face_normals / norms

    face_areas = np.asarray(mesh.area_faces, dtype=np.float64)
    face_centroids = vertices[faces].mean(axis=1)

    face_adjacency = np.asarray(mesh.face_adjacency, dtype=np.int64)
    face_adjacency_edges = np.asarray(mesh.face_adjacency_edges, dtype=np.int64)

    if len(face_adjacency) > 0:
        n0 = face_normals[face_adjacency[:, 0]]
        n1 = face_normals[face_adjacency[:, 1]]
        dots = np.clip(np.einsum("ij,ij->i", n0, n1), -1.0, 1.0)
        face_adjacency_angles = np.arccos(dots)
    else:
        face_adjacency_angles = np.zeros((0,), dtype=np.float64)

    sharp_rad = np.deg2rad(cfg.sharp_angle_deg)
    sharp_edge_mask = face_adjacency_angles >= sharp_rad

    bbox_min = vertices.min(axis=0)
    bbox_max = vertices.max(axis=0)
    bbox_diag = float(np.linalg.norm(bbox_max - bbox_min))

    return MeshData(
        vertices=vertices,
        faces=faces,
        face_normals=face_normals,
        face_areas=face_areas,
        face_centroids=face_centroids,
        face_adjacency=face_adjacency,
        face_adjacency_angles=face_adjacency_angles,
        face_adjacency_edges=face_adjacency_edges,
        sharp_edge_mask=sharp_edge_mask,
        bbox_diag=bbox_diag,
        is_watertight=bool(mesh.is_watertight),
        preprocess_report=repair_report, source_vertices=source_v, source_faces=source_f,
    )


def effective_geometry_config(mesh: MeshData, cfg: PipelineConfig) -> PipelineConfig:
    """Keep scan-specific geometry algorithms opt-in *and* source-supported."""
    if cfg.enable_denoising and not (getattr(mesh,"preprocess_report",{}) or {}).get("denoising",False):
        from dataclasses import replace
        return replace(cfg,enable_denoising=False)
    return cfg


def load_and_preprocess(path: str | Path, cfg: PipelineConfig | None = None) -> MeshData:
    """Load STL/OBJ/PLY mesh, optionally fill holes and denoise, unify normals, and flag sharp edges."""
    cfg = cfg or PipelineConfig()
    file_path = Path(path)
    if not file_path.exists():
        raise FileNotFoundError(f"Mesh file not found: {file_path}")

    # Canonicalize STL exactly once, independently of the scan repair
    # switches. A requested but rejected/no-op repair must leave not only
    # geometry but vertex/face order and adjacency identical: these affect
    # deterministic segmentation and fitted boundaries downstream.
    requested = bool(cfg.fill_holes or cfg.enable_denoising or cfg.enable_spike_removal)
    if requested and file_path.suffix.lower()==".stl":
        from dataclasses import replace
        basic_cfg=replace(cfg,fill_holes=False,enable_denoising=False,enable_spike_removal=False)
        base=_try_load_stl_fast(file_path,basic_cfg)
        if base is not None:
            import trimesh
            source=trimesh.Trimesh(vertices=np.array(base.vertices,copy=True),
                                  faces=np.array(base.faces,copy=True),process=False)
            repaired,report,sv,sf=_optional_geometry_repair(source,cfg)
            source_conformance=(base.preprocess_report or {}).get("source_topology_conformance")
            if source_conformance:
                report["source_topology_conformance"]=source_conformance
                report["source_watertight"]=False
                report["source_faces"]=source_conformance["source_faces"]
            if not report["geometry_repair_applied"]:
                base.preprocess_report=report
                return base
            # Use the same canonical adjacency/winding builder after
            # actual, explicit source edits. Do not change the pre-repair
            # source snapshots or silently omit a failed repair.
            result=_build_meshdata_from_vf_fast(np.asarray(repaired.vertices),
                       np.asarray(repaired.faces),basic_cfg,weld=False)
            if result is not None:
                result.preprocess_report=report
                result.source_vertices=sv
                result.source_faces=sf
                return result

    # Fast pure-NumPy binary/ASCII STL path (avoids ~1.3s trimesh cold import)
    fast_data = _try_load_stl_fast(file_path, cfg)
    if fast_data is not None:
        fast_data.preprocess_report = {
            "geometry_repair_applied": False, "source_faces": len(fast_data.faces),
            "result_faces": len(fast_data.faces), "source_watertight": fast_data.is_watertight,
            "result_watertight": fast_data.is_watertight, "unit": "mm",
            "basic_cleanup": "weld duplicate vertices, remove degenerates, orient winding",
            **(fast_data.preprocess_report or {})
        }
        return fast_data

    import trimesh

    mesh = load_mesh_with_fbx_bridge(file_path, cfg.input_unit)
    if not isinstance(mesh, trimesh.Trimesh):
        raise ValueError(f"Expected a single triangle mesh from {path}, got {type(mesh).__name__}")

    mesh.merge_vertices()

    areas = mesh.area_faces
    valid_mask = _topology_preserving_area_mask(np.asarray(mesh.faces),areas)
    if not np.all(valid_mask):
        mesh.update_faces(valid_mask)
        mesh.remove_unreferenced_vertices()

    mesh, repair_report, source_v, source_f = _optional_geometry_repair(mesh, cfg)
    try:
        trimesh.repair.fix_winding(mesh)
        trimesh.repair.fix_normals(mesh)
    except Exception:
        pass

    vertices = np.asarray(mesh.vertices, dtype=np.float64)
    faces = np.asarray(mesh.faces, dtype=np.int64)
    face_normals = np.asarray(mesh.face_normals, dtype=np.float64)
    norms = np.linalg.norm(face_normals, axis=1, keepdims=True)
    norms = np.where(norms < 1e-12, 1.0, norms)
    face_normals = face_normals / norms

    face_areas = np.asarray(mesh.area_faces, dtype=np.float64)
    face_centroids = vertices[faces].mean(axis=1)

    face_adjacency = np.asarray(mesh.face_adjacency, dtype=np.int64)
    face_adjacency_edges = np.asarray(mesh.face_adjacency_edges, dtype=np.int64)

    if len(face_adjacency) > 0:
        n0 = face_normals[face_adjacency[:, 0]]
        n1 = face_normals[face_adjacency[:, 1]]
        dots = np.clip(np.einsum("ij,ij->i", n0, n1), -1.0, 1.0)
        face_adjacency_angles = np.arccos(dots)
    else:
        face_adjacency_angles = np.zeros((0,), dtype=np.float64)

    sharp_rad = np.deg2rad(cfg.sharp_angle_deg)
    sharp_edge_mask = face_adjacency_angles >= sharp_rad

    bbox_min = vertices.min(axis=0)
    bbox_max = vertices.max(axis=0)
    bbox_diag = float(np.linalg.norm(bbox_max - bbox_min))

    return MeshData(
        vertices=vertices,
        faces=faces,
        face_normals=face_normals,
        face_areas=face_areas,
        face_centroids=face_centroids,
        face_adjacency=face_adjacency,
        face_adjacency_angles=face_adjacency_angles,
        face_adjacency_edges=face_adjacency_edges,
        sharp_edge_mask=sharp_edge_mask,
        bbox_diag=bbox_diag,
        is_watertight=bool(mesh.is_watertight),
        preprocess_report=repair_report, source_vertices=source_v, source_faces=source_f,
    )
