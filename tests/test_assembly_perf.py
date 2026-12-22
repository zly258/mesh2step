"""Regression tests for large multi-body assembly conversion performance and correctness."""

from __future__ import annotations

import math
import struct
import time
from pathlib import Path

import numpy as np
import trimesh

from mesh2step.core.types import PipelineConfig
from mesh2step.io.mesh_loader import (
    _build_meshdata_from_vf_fast,
    _weld_and_split_stl_components_fast,
)
from mesh2step.reconstructors.mesh_instancer import (
    _align_components,
    compute_component_record_from_vf,
)
from mesh2step.reconstructors.multi_body import split_and_reconstruct_assembly


def _box_tris(x0: float, y0: float, z0: float, x1: float, y1: float, z1: float) -> list[tuple]:
    v = np.array(
        [
            [x0, y0, z0],
            [x1, y0, z0],
            [x1, y1, z0],
            [x0, y1, z0],
            [x0, y0, z1],
            [x1, y0, z1],
            [x1, y1, z1],
            [x0, y1, z1],
        ],
        dtype=np.float64,
    )
    quads = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
    tris = []
    for a, b, c, d in quads:
        tris.append((v[a], v[b], v[c]))
        tris.append((v[a], v[c], v[d]))
    return tris


def _cylinder_tris_mixed_winding(
    r: float, h: float, cx: float, cy: float, z0: float, n: int = 24
) -> list[tuple]:
    """Generate a closed cylinder whose bottom cap has intentionally reversed winding."""
    tris = []
    for i in range(n):
        a0 = 2.0 * math.pi * i / n
        a1 = 2.0 * math.pi * (i + 1) / n
        p0 = (cx + r * math.cos(a0), cy + r * math.sin(a0), z0)
        p1 = (cx + r * math.cos(a1), cy + r * math.sin(a1), z0)
        q0 = (cx + r * math.cos(a0), cy + r * math.sin(a0), z0 + h)
        q1 = (cx + r * math.cos(a1), cy + r * math.sin(a1), z0 + h)
        tris.append((p0, p1, q1))
        tris.append((p0, q1, q0))
        # Bottom cap intentionally shares same edge direction as lateral wall (mixed winding)
        tris.append(((cx, cy, z0), p0, p1))
        tris.append(((cx, cy, z0 + h), q0, q1))
    return tris


def _write_binary_stl(path: Path, tris: list[tuple]) -> int:
    n = len(tris)
    with path.open("wb") as f:
        f.write(b"\0" * 80)
        f.write(struct.pack("<I", n))
        for a, b, c in tris:
            pa = np.asarray(a, dtype=np.float64)
            pb = np.asarray(b, dtype=np.float64)
            pc = np.asarray(c, dtype=np.float64)
            nrm = np.cross(pb - pa, pc - pa)
            ln = float(np.linalg.norm(nrm))
            nrm = nrm / ln if ln > 1e-12 else np.array([0.0, 0.0, 1.0])
            f.write(struct.pack("<3f", float(nrm[0]), float(nrm[1]), float(nrm[2])))
            for p in (pa, pb, pc):
                f.write(struct.pack("<3f", float(p[0]), float(p[1]), float(p[2])))
            f.write(struct.pack("<H", 0))
    return n


def test_fix_winding_manifold_repairs_mixed_winding_and_inward_volume(monkeypatch) -> None:
    """Pure-NumPy _build_meshdata_from_vf_fast repairs mixed winding & inward normals without trimesh."""
    called = {"fix_winding": 0}
    orig_fw = trimesh.repair.fix_winding

    def _spy_fw(*args, **kwargs):
        called["fix_winding"] += 1
        return orig_fw(*args, **kwargs)

    monkeypatch.setattr(trimesh.repair, "fix_winding", _spy_fw)

    cyl = trimesh.creation.cylinder(radius=12.0, height=30.0, sections=24)
    verts = np.asarray(cyl.vertices, dtype=np.float64)
    faces = np.asarray(cyl.faces, dtype=np.int64).copy()
    # Flip half the faces to create mixed winding, then invert face 0 as well
    faces[::2] = faces[::2][:, [0, 2, 1]]

    md = _build_meshdata_from_vf_fast(verts, faces, PipelineConfig(), weld=True)
    assert md is not None
    assert md.is_watertight is True
    assert called["fix_winding"] == 0

    # Verify outward signed volume is positive
    v0 = md.vertices[md.faces[:, 0]]
    v1 = md.vertices[md.faces[:, 1]]
    v2 = md.vertices[md.faces[:, 2]]
    signed_vol = float(np.sum(np.einsum("ij,ij->i", v0, np.cross(v1, v2))) / 6.0)
    assert signed_vol > 0.0
    expected_vol = math.pi * 12.0 * 12.0 * 30.0
    assert abs(signed_vol - expected_vol) / expected_vol < 0.05


def test_weld_and_split_stl_components_fast_handles_touching_soup(tmp_path: Path) -> None:
    """Fast STL splitter separates touching/coplanar bodies (non-manifold shared edges) accurately."""
    tris: list[tuple] = []
    # Two touching boxes sharing an entire coplanar face + edges (non-manifold edge count > 2)
    tris += _box_tris(0.0, 0.0, 0.0, 100.0, 20.0, 20.0)
    tris += _box_tris(0.0, 0.0, 0.0, 20.0, 100.0, 20.0)
    # Plus 3 separated cylinders
    for i in range(3):
        tris += _cylinder_tris_mixed_winding(8.0, 25.0, 40.0 + i * 30.0, 60.0, 0.0, n=16)

    stl_path = tmp_path / "touching_soup.stl"
    _write_binary_stl(stl_path, tris)

    comps = _weld_and_split_stl_components_fast(stl_path)
    assert comps is not None
    assert len(comps) == 5


def test_mesh_instancer_axisymmetric_and_general_alignment() -> None:
    """Vectorized compute_component_record_from_vf + _align_components aligns rotated parts tightly."""
    # Axisymmetric cylinder translated & rotated 90 deg
    cyl = trimesh.creation.cylinder(radius=10.0, height=40.0, sections=24)
    v_p = np.asarray(cyl.vertices, dtype=np.float64)
    f_p = np.asarray(cyl.faces, dtype=np.int64)
    theta = math.pi / 2.0
    R_true = np.array(
        [[1.0, 0.0, 0.0], [0.0, math.cos(theta), -math.sin(theta)], [0.0, math.sin(theta), math.cos(theta)]],
        dtype=np.float64,
    )
    t_true = np.array([120.0, -45.0, 30.0], dtype=np.float64)
    v_q = v_p @ R_true.T + t_true[None, :]

    rec_p = compute_component_record_from_vf(0, v_p, f_p)
    rec_q = compute_component_record_from_vf(1, v_q, f_p)
    aligned = _align_components(rec_p, rec_q, tol_mm=0.5)
    assert aligned is not None
    R_est, t_est, err = aligned
    assert err < 1e-3
    assert np.isclose(np.linalg.det(R_est), 1.0, atol=1e-6)

    # General asymmetric box rotated arbitrarily
    box = trimesh.creation.box(extents=(15.0, 35.0, 70.0))
    vb_p = np.asarray(box.vertices, dtype=np.float64)
    fb_p = np.asarray(box.faces, dtype=np.int64)
    a = 0.73
    R_b = np.array(
        [[math.cos(a), -math.sin(a), 0.0], [math.sin(a), math.cos(a), 0.0], [0.0, 0.0, 1.0]],
        dtype=np.float64,
    )
    t_b = np.array([-50.0, 80.0, 12.0], dtype=np.float64)
    vb_q = vb_p @ R_b.T + t_b[None, :]

    rec_bp = compute_component_record_from_vf(0, vb_p, fb_p)
    rec_bq = compute_component_record_from_vf(1, vb_q, fb_p)
    aligned_b = _align_components(rec_bp, rec_bq, tol_mm=0.5)
    assert aligned_b is not None
    _, _, err_b = aligned_b
    assert err_b < 1e-3


def test_large_multibody_assembly_perf_and_no_redundant_work(tmp_path: Path, monkeypatch) -> None:
    """60-body / ~5k-face multi-body assembly avoids per-component fix_winding & redundant XDE regrouping."""
    import mesh2step.reconstructors.component_analyzer as comp_analyzer

    counters = {"fix_winding": 0, "group_identical": 0}
    orig_fw = trimesh.repair.fix_winding
    orig_gi = comp_analyzer.group_identical_components

    def _spy_fw(*args, **kwargs):
        counters["fix_winding"] += 1
        return orig_fw(*args, **kwargs)

    def _spy_gi(*args, **kwargs):
        counters["group_identical"] += 1
        return orig_gi(*args, **kwargs)

    monkeypatch.setattr(trimesh.repair, "fix_winding", _spy_fw)
    monkeypatch.setattr(comp_analyzer, "group_identical_components", _spy_gi)

    # Construct 60 deterministic bodies (~5k triangles) across 6 distinct prototypes
    tris: list[tuple] = []
    # 4 identical long frame beams
    for z in (0.0, 200.0):
        for y in (0.0, 200.0):
            tris += _box_tris(0.0, y, z, 400.0, y + 20.0, z + 20.0)
    # 4 identical cross beams
    for z in (0.0, 200.0):
        for x in (0.0, 380.0):
            tris += _box_tris(x, 20.0, z, x + 20.0, 200.0, z + 20.0)
    # 4 identical mounting plates
    for i in range(4):
        tris += _box_tris(40.0 + i * 90.0, 40.0, 220.0, 110.0 + i * 90.0, 180.0, 230.0)
    # 8 identical drums (mixed cap winding, n=28 -> 112 tris each)
    for i in range(8):
        tris += _cylinder_tris_mixed_winding(25.0, 90.0, 50.0 + i * 45.0, 100.0, 240.0, n=28)
    # 20 identical bolt shanks (mixed cap winding, n=24 -> 96 tris each)
    for i in range(20):
        tris += _cylinder_tris_mixed_winding(5.0, 25.0, 20.0 + i * 18.0, 10.0, 30.0, n=24)
    # 20 identical bolt heads (mixed cap winding, n=24 -> 96 tris each)
    for i in range(20):
        tris += _cylinder_tris_mixed_winding(8.0, 6.0, 20.0 + i * 18.0, 10.0, 56.0, n=24)

    stl_path = tmp_path / "equip_60bodies.stl"
    out_step = tmp_path / "equip_60bodies.step"
    n_tris = _write_binary_stl(stl_path, tris)
    assert n_tris >= 4500

    t0 = time.perf_counter()
    res = split_and_reconstruct_assembly(stl_path, out_step)
    elapsed = time.perf_counter() - t0

    assert res["assembly_valid"] is True
    assert res["num_bodies"] == 60
    assert res["num_solids"] == 60
    assert res["unique_prototypes"] <= 6
    assert res["reuse_ratio"] >= 0.85
    assert counters["fix_winding"] <= res["unique_prototypes"]
    assert counters["group_identical"] == 0
    assert elapsed < 10.0
    assert out_step.exists() and out_step.stat().st_size > 1000

    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_Reader

    reader = STEPControl_Reader()
    assert reader.ReadFile(str(out_step)) == IFSelect_RetDone
    assert reader.TransferRoots() >= 1
