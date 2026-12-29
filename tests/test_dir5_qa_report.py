"""Direction 5 stress tests: scan outlier spike removal, corner blend degradation, and HTML QA report export."""

from __future__ import annotations

import base64
import re
from pathlib import Path

import numpy as np
import trimesh

from mesh2step.core.occ_compat import (
    BRepAlgoAPI_Cut,
    BRepBuilderAPI_MakeVertex,
    BRepExtrema_DistShapeShape,
    BRepFilletAPI_MakeFillet,
    BRepMesh_IncrementalMesh,
    BRepPrimAPI_MakeBox,
    BRepPrimAPI_MakeCylinder,
    GProp_GProps,
    StlAPI_Writer,
    TopAbs_EDGE,
    TopExp_Explorer,
    as_edge,
    gp_Ax2,
    gp_Dir,
    gp_Pnt,
    volume_properties,
)
from mesh2step.pipeline import convert_mesh_to_step
from mesh2step.export.qa_report import export_qa_report_html, remove_outlier_spikes
from mesh2step.session import ReverseEngineeringSession
from mesh2step.core.types import PipelineConfig


def _export_stl(shape, path: Path, lin: float = 0.05, ang: float = 0.15) -> float:
    BRepMesh_IncrementalMesh(shape, lin, False, ang, True).Perform()
    writer = StlAPI_Writer()
    if hasattr(writer, "SetASCIIMode"):
        writer.SetASCIIMode(False)
    else:
        writer.ASCIIMode = False
    writer.Write(shape, str(path))
    props = GProp_GProps()
    volume_properties(shape, props)
    return float(abs(props.Mass()))


def _select_isolated_interior_vertices(
    mesh: trimesh.Trimesh,
    count: int,
    rng: np.random.Generator,
    edge_margin_mm: float = 2.0,
) -> list[int]:
    """Select `count` mutually non-adjacent interior vertices away from sharp edges/corners."""
    verts = np.asarray(mesh.vertices, dtype=np.float64)
    bmin = verts.min(axis=0)
    bmax = verts.max(axis=0)

    # Interior to a single box face: exactly one coordinate on the bounding box, other two well inside
    candidates: list[int] = []
    for i, p in enumerate(verts):
        on_min = np.abs(p - bmin) < 1e-4
        on_max = np.abs(p - bmax) < 1e-4
        on_boundary = on_min | on_max
        if int(on_boundary.sum()) == 1:
            free_axes = np.where(~on_boundary)[0]
            if all((p[ax] - bmin[ax] > edge_margin_mm) and (bmax[ax] - p[ax] > edge_margin_mm) for ax in free_axes):
                candidates.append(i)

    # Build 1-ring adjacency to ensure chosen spikes are mutually isolated
    adj: dict[int, set[int]] = {i: set() for i in range(len(verts))}
    for a, b, c in mesh.faces:
        ia, ib, ic = int(a), int(b), int(c)
        adj[ia].update((ib, ic))
        adj[ib].update((ia, ic))
        adj[ic].update((ia, ib))

    rng.shuffle(candidates)
    chosen: list[int] = []
    blocked: set[int] = set()
    for vi in candidates:
        if vi in blocked:
            continue
        chosen.append(vi)
        blocked.add(vi)
        blocked.update(adj[vi])
        if len(chosen) >= count:
            break
    return chosen


def test_dir5_outlier_spike_removal_and_solid_reconstruction(tmp_path: Path):
    """Case 1: Inject 15 scan spikes (1.5-3.0 mm) into a box -> remove_outlier_spikes + valid Solid (RMS < 0.05 mm)."""
    extents = np.array([40.0, 30.0, 20.0], dtype=np.float64)
    gt_vol = float(np.prod(extents))
    clean_mesh = trimesh.creation.box(extents=extents)
    # Subdivide 3x so each planar face has a dense mesh with true sharp 90-deg edges/corners
    for _ in range(3):
        clean_mesh = clean_mesh.subdivide()
    clean_mesh.merge_vertices()

    clean_verts = np.asarray(clean_mesh.vertices, dtype=np.float64).copy()
    v_normals = np.asarray(clean_mesh.vertex_normals, dtype=np.float64)

    rng = np.random.default_rng(42)
    spike_indices = _select_isolated_interior_vertices(clean_mesh, count=15, rng=rng, edge_margin_mm=2.5)
    assert len(spike_indices) == 15, f"Expected 15 isolated interior vertices, got {len(spike_indices)}"

    spiky_verts = clean_verts.copy()
    magnitudes = rng.uniform(1.5, 3.0, size=15)
    signs = rng.choice([-1.0, 1.0], size=15)
    for idx, mag, sgn in zip(spike_indices, magnitudes, signs):
        spiky_verts[idx] = spiky_verts[idx] + sgn * mag * v_normals[idx]

    spiky_mesh = trimesh.Trimesh(vertices=spiky_verts, faces=clean_mesh.faces.copy(), process=False)

    # Run outlier spike filter
    repaired_mesh, num_repaired = remove_outlier_spikes(spiky_mesh, mad_thresh=4.5, iterations=2)
    assert num_repaired == 15, f"Expected 15 repaired spikes, got {num_repaired}"

    # Verify all 15 spikes were pulled back accurately to the true plane (< 0.02 mm residual)
    spike_residuals = np.linalg.norm(repaired_mesh.vertices[spike_indices] - clean_verts[spike_indices], axis=1)
    assert float(np.max(spike_residuals)) < 0.02, f"Max spike residual too large: {spike_residuals.max():.4f} mm"

    # Verify the 8 true sharp corners were completely protected
    bmin, bmax = clean_verts.min(axis=0), clean_verts.max(axis=0)
    corner_mask = ((np.abs(clean_verts - bmin) < 1e-4) | (np.abs(clean_verts - bmax) < 1e-4)).sum(axis=1) == 3
    assert int(corner_mask.sum()) == 8
    corner_drift = np.linalg.norm(repaired_mesh.vertices[corner_mask] - clean_verts[corner_mask], axis=1)
    assert float(np.max(corner_drift)) < 1e-6, f"Sharp corners were altered: max drift {corner_drift.max():.6f} mm"

    # Reconstruct STEP Solid via convert_mesh_to_step
    repaired_stl = tmp_path / "repaired_box.stl"
    repaired_mesh.export(str(repaired_stl))
    out_step = tmp_path / "repaired_box.step"
    rep = convert_mesh_to_step(repaired_stl, out_step)

    assert rep.brep_valid and rep.is_solid, f"Spike-repaired Solid failed: {rep.warnings}"
    assert rep.fit_rms_mm < 0.05, f"fit_rms_mm={rep.fit_rms_mm:.5f} >= 0.05"
    assert rep.brep_rms_mm < 0.05, f"brep_rms_mm={rep.brep_rms_mm:.5f} >= 0.05"
    assert abs(rep.volume_mm3 - gt_vol) / gt_vol < 0.01, f"Volume mismatch: {rep.volume_mm3:.2f} vs {gt_vol:.2f}"


def test_dir5_corner_blend_three_edge_fillet_stress(tmp_path: Path):
    """Case 2: Three-face Corner Blend (3 intersecting edges filleted simultaneously) -> safe degradation to Solid."""
    box = BRepPrimAPI_MakeBox(40.0, 30.0, 20.0).Shape()
    fillet = BRepFilletAPI_MakeFillet(box)

    # Find the 3 unique edges meeting at corner (40, 30, 20)
    corner_vtx = BRepBuilderAPI_MakeVertex(gp_Pnt(40.0, 30.0, 20.0)).Vertex()
    exp = TopExp_Explorer(box, TopAbs_EDGE)
    corner_edges = []
    while exp.More():
        edge = as_edge(exp.Current())
        if not any(edge.IsSame(e) for e in corner_edges):
            ext = BRepExtrema_DistShapeShape(corner_vtx, edge)
            ext.Perform()
            if ext.IsDone() and ext.Value() < 0.1:
                corner_edges.append(edge)
        exp.Next()

    assert len(corner_edges) == 3, f"Expected 3 unique edges at corner (40,30,20), found {len(corner_edges)}"
    for edge in corner_edges:
        fillet.Add(4.0, edge)
    fillet.Build()
    assert fillet.IsDone(), "OCCT MakeFillet failed on 3-edge corner blend"
    blend_shape = fillet.Shape()

    stl_path = tmp_path / "corner_blend.stl"
    _export_stl(blend_shape, stl_path, lin=0.04, ang=0.14)

    out_step = tmp_path / "corner_blend_recon.step"
    cfg = PipelineConfig(enable_fillet_stripping=True, enable_freeform_fallback=True)
    rep = convert_mesh_to_step(stl_path, out_step, cfg)

    # Verify graceful degradation: no crash, freeform fallback engaged, closed Solid & non-empty STEP exported
    assert out_step.exists() and out_step.stat().st_size > 1_000
    assert rep.is_solid, f"Corner blend failed to produce a Solid: {rep.warnings}"
    assert rep.freeform_faces >= 1, f"Expected freeform fallback on 3-edge corner blend, got {rep.primitive_counts}"
    assert rep.volume_mm3 > 0.0


def test_dir5_export_qa_report_html(tmp_path: Path):
    """Case 3: Export self-contained HTML QA report and verify Base64 PNG chart + all region rows."""
    # Build a mechanical bushing (planes + 2 coaxial cylinders) for rich multi-primitive QA report
    outer = BRepPrimAPI_MakeCylinder(20.0, 25.0).Shape()
    inner = BRepPrimAPI_MakeCylinder(
        gp_Ax2(gp_Pnt(0.0, 0.0, -1.0), gp_Dir(0.0, 0.0, 1.0)), 10.0, 27.0
    ).Shape()
    bushing = BRepAlgoAPI_Cut(outer, inner).Shape()

    stl_path = tmp_path / "bushing.stl"
    _export_stl(bushing, stl_path, lin=0.05, ang=0.15)
    out_step = tmp_path / "bushing.step"

    report = convert_mesh_to_step(stl_path, out_step)
    assert report.brep_valid and report.is_solid

    session = ReverseEngineeringSession()
    session.load_mesh(stl_path)
    session.rebuild_brep()
    vertex_errors = session.compute_error_heatmap(max_eval_verts=200)

    out_html = tmp_path / "bushing_qa_report.html"
    written_path = export_qa_report_html(
        report=report,
        regions=session.regions,
        fits=session.fits,
        vertex_errors_mm=vertex_errors,
        output_html=out_html,
    )

    assert written_path == out_html
    assert out_html.exists()
    content = out_html.read_text(encoding="utf-8")
    assert len(content) > 10_000, f"HTML report unexpectedly small ({len(content)} bytes)"

    # Verify embedded Base64 PNG chart decodes to a genuine PNG image
    match = re.search(r'src="data:image/png;base64,([A-Za-z0-9+/=]+)"', content)
    assert match is not None, "Missing embedded Base64 PNG chart in HTML report"
    png_bytes = base64.b64decode(match.group(1))
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n"), "Embedded Base64 data is not a valid PNG"
    assert len(png_bytes) > 5_000

    # Verify top acceptance badges & key sections
    for token in ("BRepCheck 合法", "闭合 Solid", "拟合 RMS", "重建过程 RMS", "最终 STEP 独立回读", "双向抽样偏差", "耗时", "P50:", "P95:", "P99:"):
        assert token in content, f"Expected token '{token}' missing from HTML report"

    # Verify every region appears in the per-region detail table
    tbody_match = re.search(r"<tbody>(.*?)</tbody>", content, flags=re.DOTALL)
    assert tbody_match is not None, "Missing <tbody> in region detail table"
    tbody_html = tbody_match.group(1)
    row_count = tbody_html.count("<tr>")
    assert row_count == len(session.regions), f"Expected {len(session.regions)} region rows, found {row_count}"
    for reg in session.regions:
        assert f">R{reg.region_id}<" in tbody_html, f"Missing region R{reg.region_id} in table"
