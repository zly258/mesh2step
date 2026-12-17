"""Tests for Mesh2STEP v3.7.0 upgrades: 3MF/GLB IO, AP242 export, multi-body instancing, and stdlib QA PNG."""

from __future__ import annotations

import base64
import builtins
import re
import zipfile
from pathlib import Path

import numpy as np
import trimesh

from mesh2step.core.types import PipelineConfig
from mesh2step.export.qa_report import export_qa_report_html
from mesh2step.io.mesh_loader import load_mesh_with_fbx_bridge
from mesh2step.pipeline import convert_mesh_to_step
from mesh2step.reconstructors.multi_body import split_and_reconstruct_assembly
from mesh2step.session import ReverseEngineeringSession


def _write_sample_3mf(path: Path, unit: str = "centimeter") -> None:
    """Create a valid minimal 3MF archive with a 2x2x2 cube (20x20x20 mm in centimeter units)."""
    xml_model = f"""<?xml version="1.0" encoding="UTF-8"?>
<model unit="{unit}" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">
  <resources>
    <object id="1" type="model">
      <mesh>
        <vertices>
          <vertex x="0" y="0" z="0"/>
          <vertex x="2" y="0" z="0"/>
          <vertex x="2" y="2" z="0"/>
          <vertex x="0" y="2" z="0"/>
          <vertex x="0" y="0" z="2"/>
          <vertex x="2" y="0" z="2"/>
          <vertex x="2" y="2" z="2"/>
          <vertex x="0" y="2" z="2"/>
        </vertices>
        <triangles>
          <triangle v1="0" v2="2" v3="1"/>
          <triangle v1="0" v2="3" v3="2"/>
          <triangle v1="4" v2="5" v3="6"/>
          <triangle v1="4" v2="6" v3="7"/>
          <triangle v1="0" v2="1" v3="5"/>
          <triangle v1="0" v2="5" v3="4"/>
          <triangle v1="1" v2="2" v3="6"/>
          <triangle v1="1" v2="6" v3="5"/>
          <triangle v1="2" v2="3" v3="7"/>
          <triangle v1="2" v2="7" v3="6"/>
          <triangle v1="3" v2="0" v3="4"/>
          <triangle v1="3" v2="4" v3="7"/>
        </triangles>
      </mesh>
    </object>
  </resources>
  <build>
    <item objectid="1" transform="1 0 0 0 1 0 0 0 1 1 0 0"/>
  </build>
</model>
"""
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("3D/3dmodel.model", xml_model)


def test_3mf_native_loader_unit_scaling_and_step_conversion(tmp_path: Path) -> None:
    p_3mf = tmp_path / "cube_cm.3mf"
    _write_sample_3mf(p_3mf, unit="centimeter")
    mesh = load_mesh_with_fbx_bridge(p_3mf)
    assert len(mesh.faces) == 12
    # 2 cm -> 20 mm; translated by +1 cm (+10 mm) in X
    extents = mesh.bounds[1] - mesh.bounds[0]
    assert np.allclose(extents, [20.0, 20.0, 20.0], atol=1e-4)
    assert np.isclose(mesh.bounds[0][0], 10.0, atol=1e-4)

    out_stp = tmp_path / "cube_cm.stp"
    rep = convert_mesh_to_step(p_3mf, out_stp, PipelineConfig(step_schema="AP242"))
    assert rep.brep_valid and rep.is_solid
    assert np.isclose(rep.volume_mm3, 8000.0, rtol=1e-2)
    txt = out_stp.read_text(encoding="utf-8", errors="ignore")
    assert "AP242" in txt.upper()


def test_multi_body_assembly_prototype_instancing(tmp_path: Path) -> None:
    # 4 identical boxes translated along X -> should collapse to 1 unique prototype (75% reuse)
    parts = []
    for i in range(4):
        b = trimesh.creation.box(extents=(12.0, 8.0, 6.0))
        b.apply_translation([i * 30.0, 0.0, 0.0])
        parts.append(b)
    asm = trimesh.util.concatenate(parts)
    stl_p = tmp_path / "four_identical_boxes.stl"
    stp_p = tmp_path / "four_identical_boxes.stp"
    asm.export(str(stl_p))

    rep = split_and_reconstruct_assembly(stl_p, stp_p, use_instancing=True)
    assert rep["assembly_valid"] is True
    assert rep["num_bodies"] == 4
    assert rep["num_solids"] == 4
    assert rep["unique_prototypes"] == 1
    assert rep["reuse_ratio"] == 0.75
    assert np.isclose(rep["total_volume_mm3"], 4 * 12.0 * 8.0 * 6.0, rtol=1e-2)


def test_qa_report_zero_dependency_png_fallback(tmp_path: Path, monkeypatch) -> None:
    box = trimesh.creation.box(extents=(15.0, 15.0, 15.0))
    stl_p = tmp_path / "box.stl"
    stp_p = tmp_path / "box.stp"
    html_p = tmp_path / "qa_fallback.html"
    box.export(str(stl_p))

    rep = convert_mesh_to_step(stl_p, stp_p)
    sess = ReverseEngineeringSession()
    sess.load_mesh(stl_p)
    sess.rebuild_brep()
    errs = sess.compute_error_heatmap(max_eval_verts=100)

    # Simulate slim package without matplotlib
    real_import = builtins.__import__

    def _no_matplotlib(name, *args, **kwargs):
        if name == "matplotlib" or name.startswith("matplotlib."):
            raise ImportError("matplotlib disabled for test")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _no_matplotlib)
    export_qa_report_html(rep, sess.regions, sess.fits, errs, html_p)
    content = html_p.read_text(encoding="utf-8")
    m = re.search(r'src="data:image/png;base64,([A-Za-z0-9+/=]+)"', content)
    assert m is not None
    png = base64.b64decode(m.group(1))
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
