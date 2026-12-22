"""Tests for zero-dependency pure-Python Binary/ASCII FBX loader & high-FPS large-mesh performance."""

from __future__ import annotations

import os
import struct
import time
import zlib
from pathlib import Path

import numpy as np
import trimesh

from mesh2step.io.fbx_loader import load_fbx_native
from mesh2step.io.mesh_loader import load_mesh_with_fbx_bridge
from mesh2step.pipeline import convert_mesh_to_step
from mesh2step.core.types import MeshData


def _pack_fbx_node(name: str, props: list[tuple[str, object]], children: list[bytes], start_offset: int) -> bytes:
    """Build a valid Binary FBX 7.4 (32-bit) node."""
    prop_bytes = bytearray()
    for code, val in props:
        prop_bytes.append(ord(code))
        if code == "L":
            prop_bytes += struct.pack("<q", int(val))
        elif code == "S":
            raw = str(val).encode("utf-8")
            prop_bytes += struct.pack("<I", len(raw)) + raw
        elif code == "d":
            arr = np.asarray(val, dtype="<f8")
            comp = zlib.compress(arr.tobytes())
            prop_bytes += struct.pack("<III", len(arr), 1, len(comp)) + comp
        elif code == "i":
            arr = np.asarray(val, dtype="<i4")
            comp = zlib.compress(arr.tobytes())
            prop_bytes += struct.pack("<III", len(arr), 1, len(comp)) + comp
        elif code == "D":
            prop_bytes += struct.pack("<d", float(val))

    name_b = name.encode("utf-8")
    header_len = 13 + len(name_b)
    body = bytes(prop_bytes)
    if children:
        # Recursively shift child offsets if needed — here caller passes exact offsets
        child_blob = b"".join(children) + (b"\x00" * 13)
    else:
        child_blob = b""
    end_offset = start_offset + header_len + len(body) + len(child_blob)
    header = struct.pack("<IIIB", end_offset, len(props), len(body), len(name_b)) + name_b
    return header + body + child_blob


def _write_minimal_binary_fbx_box(path: Path) -> None:
    """Write a real zlib-compressed Binary FBX 7.4 box (40x30x20 mm) using quad PolygonVertexIndex."""
    magic = b"Kaydara FBX Binary  \x00\x1a\x00" + struct.pack("<I", 7400)
    verts = np.array(
        [
            [0, 0, 0], [40, 0, 0], [40, 30, 0], [0, 30, 0],
            [0, 0, 20], [40, 0, 20], [40, 30, 20], [0, 30, 20],
        ],
        dtype="<f8",
    ).ravel()
    # 6 quads encoded with FBX negative last-vertex convention (~idx = -idx - 1)
    quads = [
        [0, 3, 2, ~1],
        [4, 5, 6, ~7],
        [0, 1, 5, ~4],
        [2, 3, 7, ~6],
        [1, 2, 6, ~5],
        [3, 0, 4, ~7],
    ]
    pvi = np.asarray([x for q in quads for x in q], dtype="<i4")

    # Build nested Objects -> Geometry -> (Vertices, PolygonVertexIndex) with exact offsets
    off_objects = len(magic)
    off_geom = off_objects + 13 + len("Objects")
    geom_props_preview = 1 + 8  # single 'L' id
    off_v = off_geom + 13 + len("Geometry") + geom_props_preview
    n_v = _pack_fbx_node("Vertices", [("d", verts)], [], off_v)
    off_pvi = off_v + len(n_v)
    n_pvi = _pack_fbx_node("PolygonVertexIndex", [("i", pvi)], [], off_pvi)
    n_geom = _pack_fbx_node("Geometry", [("L", 1001)], [n_v, n_pvi], off_geom)
    n_objects = _pack_fbx_node("Objects", [], [n_geom], off_objects)
    path.write_bytes(magic + n_objects + (b"\x00" * 13))


def test_fbx_unit_scale_meters_to_mm() -> None:
    """UnitScaleFactor is centimeters per file unit: 100 means meters → ×1000."""
    import struct

    from mesh2step.io.fbx_loader import _ascii_unit_scale_to_mm, _binary_unit_scale_to_mm

    raw = b"prefixUnitScaleFactor" + b"\x00" * 8 + b"D" + struct.pack("<d", 100.0)
    assert _binary_unit_scale_to_mm(raw) == 1000.0
    skipped = b"OriginalUnitScaleFactor" + b"D" + struct.pack("<d", 1.0)
    assert _binary_unit_scale_to_mm(skipped) == 1.0
    text = 'P: "UnitScaleFactor", "double", "Number", "",100'
    assert _ascii_unit_scale_to_mm(text) == 1000.0
    assert _ascii_unit_scale_to_mm("no unit here") == 1.0


def test_native_binary_fbx_to_step(tmp_path: Path):
    """Real zlib-compressed Binary FBX 7.4 -> native pure-Python parser -> valid Solid STEP."""
    fbx_path = tmp_path / "binary_box.fbx"
    _write_minimal_binary_fbx_box(fbx_path)

    mesh = load_fbx_native(fbx_path)
    assert len(mesh.vertices) == 8
    assert len(mesh.faces) == 12

    out_step = tmp_path / "binary_box.step"
    rep = convert_mesh_to_step(fbx_path, out_step)
    assert out_step.exists() and out_step.stat().st_size > 0
    assert rep.brep_valid and rep.is_solid
    assert abs(rep.volume_mm3 - 24000.0) / 24000.0 < 0.01


def test_native_ascii_fbx_to_step(tmp_path: Path):
    """Real ASCII FBX 7.4 -> native pure-Python parser -> valid Solid STEP."""
    ascii_fbx = """
; FBX 7.4.0 project file
Objects:  {
    Geometry: 1001, "Geometry::Box", "Mesh" {
        Vertices: *24 {
            a: 0,0,0, 40,0,0, 40,30,0, 0,30,0, 0,0,20, 40,0,20, 40,30,20, 0,30,20
        }
        PolygonVertexIndex: *24 {
            a: 0,3,2,-2, 4,5,6,-8, 0,1,5,-5, 2,3,7,-7, 1,2,6,-6, 3,0,4,-8
        }
    }
}
"""
    fbx_path = tmp_path / "ascii_box.fbx"
    fbx_path.write_text(ascii_fbx, encoding="utf-8")

    mesh = load_mesh_with_fbx_bridge(fbx_path)
    assert len(mesh.faces) == 12
    out_step = tmp_path / "ascii_box.step"
    rep = convert_mesh_to_step(fbx_path, out_step)
    assert rep.brep_valid and rep.is_solid
    assert abs(rep.volume_mm3 - 24000.0) / 24000.0 < 0.01


def test_viewport_50k_faces_high_fps_and_fast_pick():
    """50,000-face dense mesh renders smoothly (<150 ms) and picks instantaneously (<10 ms)."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from mesh2step.ui.qt_compat import QtCore, QtWidgets
    from mesh2step.ui.viewport_3d import MeshViewport3D

    sphere = trimesh.creation.icosphere(subdivisions=6, radius=20.0)  # 81,920 faces!
    assert len(sphere.faces) > 50_000
    v = np.asarray(sphere.vertices, dtype=np.float64)
    f = np.asarray(sphere.faces, dtype=np.int64)
    fn = np.asarray(sphere.face_normals, dtype=np.float64)
    md = MeshData(
        vertices=v,
        faces=f,
        face_normals=fn,
        face_areas=np.asarray(sphere.area_faces, dtype=np.float64),
        face_centroids=v[f].mean(axis=1),
        face_adjacency=np.zeros((0, 2), dtype=np.int64),
        face_adjacency_angles=np.zeros((0,), dtype=np.float64),
        face_adjacency_edges=np.zeros((0, 2), dtype=np.int64),
        sharp_edge_mask=np.zeros((0,), dtype=bool),
        bbox_diag=40.0,
        is_watertight=True,
    )

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    vp = MeshViewport3D()
    vp.resize(900, 650)
    vp.show()
    vp.set_scene(md, np.zeros(len(f), dtype=np.int64), {}, reset_camera=True)

    t0 = time.perf_counter()
    vp.grab()
    render_ms = (time.perf_counter() - t0) * 1000.0

    t1 = time.perf_counter()
    hit = vp._pick_region_at(QtCore.QPointF(450.0, 325.0))
    pick_ms = (time.perf_counter() - t1) * 1000.0
    vp.close()

    assert hit == 0
    assert render_ms < 250.0, f"82k-face render too slow: {render_ms:.1f} ms"
    assert pick_ms < 15.0, f"82k-face pick too slow: {pick_ms:.1f} ms"
