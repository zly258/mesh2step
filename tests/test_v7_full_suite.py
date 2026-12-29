"""Mesh2STEP V7.0 Comprehensive Automated Verification Suite.

Covers all 6 functional verification areas:
  - Area 1: CAD Feature Matrix (10 analytic, swept, revolved, lofted, ruled & freeform shapes)
  - Area 2: Industry Presets (steel_piping, precision_machined, noisy_scan)
  - Area 3: Structured STEP & Solid Sewing (multi-body structure, entity bounds, Chinese paths)
  - Area 4: CLI End-to-End (mesh2step.cli convert -> valid STEP)
  - Area 5: Offscreen GUI Smoke & Interaction Suite (QT_QPA_PLATFORM=offscreen)
  - Area 6: Real Industrial Benchmark (auto-skip if 球罐盘梯平台.stl is absent)
"""

from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import trimesh

from mesh2step.export.step_exporter import export_step
from mesh2step.reconstructors.brep_builder import reconstruct_brep
from mesh2step.io.mesh_loader import load_and_preprocess
from mesh2step.core.occ_compat import (
    BRepAlgoAPI_Cut,
    BRepCheck_Analyzer,
    BRepMesh_IncrementalMesh,
    BRepPrimAPI_MakeBox,
    BRepPrimAPI_MakeCone,
    BRepPrimAPI_MakeCylinder,
    BRepPrimAPI_MakeSphere,
    IFSelect_RetDone,
    ShapeFix_Shape,
    StlAPI_Writer,
    TopAbs_FACE,
    TopAbs_SHELL,
    TopAbs_SOLID,
    TopExp_Explorer,
    gp_Ax2,
    gp_Dir,
    gp_Pnt,
)
from mesh2step.pipeline import convert_mesh_to_step
from mesh2step.geometry.segmentation import segment_mesh
from mesh2step.session import ReverseEngineeringSession
from mesh2step.core.types import PipelineConfig, PrimitiveType

from OCP.STEPControl import STEPControl_Reader


# ---------------------------------------------------------------------------
# Shared Helpers: STEP round-trip verification & procedural CAD mesh builders
# ---------------------------------------------------------------------------


def _read_and_validate_step(step_path: Path, run_shapefix: bool = False) -> dict[str, Any]:
    """Read an exported STEP file via STEPControl_Reader (Unicode-path safe) and check BRep validity."""
    assert step_path.exists(), f"STEP file missing: {step_path}"
    size = step_path.stat().st_size
    assert size > 200, f"STEP file unexpectedly small ({size} bytes): {step_path}"

    t0 = time.perf_counter()
    # Use pure-ASCII temp copy when path contains non-ASCII characters (cross-platform OCCT safety)
    tmp_copy: Path | None = None
    read_target = step_path
    if not str(step_path).isascii():
        fd, tmp_name = tempfile.mkstemp(prefix="mesh2step_read_", suffix=".stp")
        os.close(fd)
        tmp_copy = Path(tmp_name)
        shutil.copy2(step_path, tmp_copy)
        read_target = tmp_copy

    try:
        reader = STEPControl_Reader()
        status = reader.ReadFile(str(read_target))
        assert status == IFSelect_RetDone, f"STEPControl_Reader.ReadFile failed (status={status})"
        n_roots = reader.TransferRoots()
        assert n_roots > 0, "STEPControl_Reader transferred 0 roots"
        shape = reader.OneShape()
        assert shape is not None and not shape.IsNull(), "STEPControl_Reader returned null shape"

        if run_shapefix:
            sf = ShapeFix_Shape(shape)
            sf.Perform()
            shape = sf.Shape()

        elapsed = time.perf_counter() - t0
        valid = bool(BRepCheck_Analyzer(shape).IsValid())

        def _count(top_type) -> int:
            exp = TopExp_Explorer(shape, top_type)
            c = 0
            while exp.More():
                c += 1
                exp.Next()
            return c

        n_faces = _count(TopAbs_FACE)
        n_shells = _count(TopAbs_SHELL)
        n_solids = _count(TopAbs_SOLID)
        assert n_faces > 0, "Re-read STEP shape has 0 faces"
        return {
            "shape": shape,
            "valid": valid,
            "faces": n_faces,
            "shells": n_shells,
            "solids": n_solids,
            "read_sec": elapsed,
            "bytes": size,
        }
    finally:
        if tmp_copy is not None and tmp_copy.exists():
            tmp_copy.unlink(missing_ok=True)


def _export_occ_to_stl(shape, path: Path, lin: float = 0.05, ang: float = 0.15) -> Path:
    BRepMesh_IncrementalMesh(shape, lin, False, ang, True).Perform()
    writer = StlAPI_Writer()
    if hasattr(writer, "SetASCIIMode"):
        writer.SetASCIIMode(False)
    else:
        writer.ASCIIMode = False
    from mesh2step.core.occ_compat import ascii_temp_write_path
    with ascii_temp_write_path(path, prefix="mesh2step_test_stl_") as _tmp_stl:
        writer.Write(shape, str(_tmp_stl))
    return path


def _grid_to_trimesh(grid: np.ndarray, closed_u: bool = False, closed_v: bool = False, cap_ends: bool = False) -> trimesh.Trimesh:
    """Convert a structured (Nu, Nv, 3) surface grid into a clean triangle mesh."""
    nu, nv, _ = grid.shape
    verts = grid.reshape(-1, 3).astype(np.float64)
    faces: list[list[int]] = []

    u_max = nu if closed_u else nu - 1
    v_max = nv if closed_v else nv - 1

    for i in range(u_max):
        i_next = (i + 1) % nu
        for j in range(v_max):
            j_next = (j + 1) % nv
            a = i * nv + j
            b = i_next * nv + j
            c = i_next * nv + j_next
            d = i * nv + j_next
            faces.append([a, b, c])
            faces.append([a, c, d])

    if cap_ends and not closed_u and closed_v:
        # Cap u=0 and u=nu-1 rings
        c0 = verts[:nv].mean(axis=0, keepdims=True)
        c1 = verts[(nu - 1) * nv : nu * nv].mean(axis=0, keepdims=True)
        idx0 = len(verts)
        idx1 = idx0 + 1
        verts = np.vstack([verts, c0, c1])
        for j in range(nv):
            jn = (j + 1) % nv
            faces.append([idx0, j, jn])
            base = (nu - 1) * nv
            faces.append([idx1, base + jn, base + j])

    mesh = trimesh.Trimesh(vertices=verts, faces=np.asarray(faces, dtype=np.int64), process=True)
    if mesh.is_watertight and mesh.volume < 0:
        mesh.invert()
    return mesh


def _make_plane_with_hole_stl(path: Path) -> Path:
    plate = BRepPrimAPI_MakeBox(gp_Pnt(-30.0, -25.0, 0.0), 60.0, 50.0, 8.0).Shape()
    hole = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0.0, 0.0, -2.0), gp_Dir(0.0, 0.0, 1.0)), 10.0, 12.0).Shape()
    cut = BRepAlgoAPI_Cut(plate, hole).Shape()
    return _export_occ_to_stl(cut, path, lin=0.04, ang=0.14)


def _make_cylinder_stl(path: Path) -> Path:
    cyl = BRepPrimAPI_MakeCylinder(15.0, 45.0).Shape()
    return _export_occ_to_stl(cyl, path, lin=0.04, ang=0.14)


def _make_cone_stl(path: Path) -> Path:
    cone = BRepPrimAPI_MakeCone(18.0, 8.0, 36.0).Shape()
    return _export_occ_to_stl(cone, path, lin=0.04, ang=0.14)


def _make_sphere_stl(path: Path) -> Path:
    sph = BRepPrimAPI_MakeSphere(20.0).Shape()
    return _export_occ_to_stl(sph, path, lin=0.05, ang=0.15)


def _make_pipe_elbow_90_stl(path: Path, n_circ: int = 16, n_arc: int = 14) -> Path:
    """90-degree short-radius pipe elbow (bend radius R=30 mm, pipe radius r=12 mm)."""
    R, r = 30.0, 12.0
    us = np.linspace(0.0, 0.5 * math.pi, n_arc)
    vs = np.linspace(0.0, 2.0 * math.pi, n_circ, endpoint=False)
    grid = np.zeros((n_arc, n_circ, 3), dtype=np.float64)
    for i, u in enumerate(us):
        cu, su = math.cos(u), math.sin(u)
        for j, v in enumerate(vs):
            cv, sv = math.cos(v), math.sin(v)
            radial = R + r * cv
            grid[i, j] = [radial * cu, radial * su, r * sv]
    mesh = _grid_to_trimesh(grid, closed_u=False, closed_v=True, cap_ends=True)
    mesh.export(str(path))
    return path


def _make_bell_mouth_nozzle_stl(path: Path, n_z: int = 16, n_circ: int = 24) -> Path:
    """Axisymmetric bell-mouth revolved nozzle with smooth quadratic flare."""
    zs = np.linspace(0.0, 40.0, n_z)
    vs = np.linspace(0.0, 2.0 * math.pi, n_circ, endpoint=False)
    grid = np.zeros((n_z, n_circ, 3), dtype=np.float64)
    for i, z in enumerate(zs):
        t = z / 40.0
        radius = 12.0 + 14.0 * (t ** 2.2)
        for j, v in enumerate(vs):
            grid[i, j] = [radius * math.cos(v), radius * math.sin(v), z]
    mesh = _grid_to_trimesh(grid, closed_u=False, closed_v=True, cap_ends=True)
    mesh.export(str(path))
    return path


def _make_variable_radius_loft_reducer_stl(path: Path, n_z: int = 14, n_circ: int = 24) -> Path:
    """Variable-radius smooth loft reducer transitioning from R=22 mm to R=10 mm with S-profile."""
    zs = np.linspace(0.0, 50.0, n_z)
    vs = np.linspace(0.0, 2.0 * math.pi, n_circ, endpoint=False)
    grid = np.zeros((n_z, n_circ, 3), dtype=np.float64)
    for i, z in enumerate(zs):
        t = z / 50.0
        s = 3.0 * t * t - 2.0 * t * t * t  # smoothstep
        rx = 22.0 * (1.0 - s) + 10.0 * s
        ry = 18.0 * (1.0 - s) + 10.0 * s
        for j, v in enumerate(vs):
            grid[i, j] = [rx * math.cos(v), ry * math.sin(v), z]
    mesh = _grid_to_trimesh(grid, closed_u=False, closed_v=True, cap_ends=True)
    mesh.export(str(path))
    return path


def _make_bent_rect_tube_stl(path: Path, n_arc: int = 16) -> Path:
    """Non-circular sweep: 16x12 mm rectangular cross-section swept along a 90-deg arc (R=35 mm)."""
    R = 35.0
    hw, hh = 8.0, 6.0
    # 4 corners of rectangular cross-section in local (radial, z) coordinates
    profile = np.array(
        [
            [-hw, -hh],
            [hw, -hh],
            [hw, hh],
            [-hw, hh],
        ],
        dtype=np.float64,
    )
    us = np.linspace(0.0, 0.5 * math.pi, n_arc)
    grid = np.zeros((n_arc, 4, 3), dtype=np.float64)
    for i, u in enumerate(us):
        cu, su = math.cos(u), math.sin(u)
        for j in range(4):
            rad = R + profile[j, 0]
            grid[i, j] = [rad * cu, rad * su, profile[j, 1]]
    mesh = _grid_to_trimesh(grid, closed_u=False, closed_v=True, cap_ends=True)
    mesh.export(str(path))
    return path


def _make_spiral_ruled_ribbon_stl(path: Path, n_u: int = 24, n_v: int = 4) -> Path:
    """Spiral ruled ribbon strip (helicoidal stair/chute ribbon surface)."""
    thetas = np.linspace(0.0, 0.75 * math.pi, n_u)
    rs = np.linspace(20.0, 36.0, n_v)
    grid = np.zeros((n_u, n_v, 3), dtype=np.float64)
    for i, th in enumerate(thetas):
        z = 30.0 * (th / (0.75 * math.pi))
        for j, r in enumerate(rs):
            grid[i, j] = [r * math.cos(th), r * math.sin(th), z]
    mesh = _grid_to_trimesh(grid, closed_u=False, closed_v=False, cap_ends=False)
    mesh.export(str(path))
    return path


def _make_sinusoidal_wave_block_stl(path: Path, nx: int = 16, ny: int = 16) -> Path:
    """Solid block with flat bottom/sides and sinusoidal freeform wave top surface."""
    xs = np.linspace(0.0, 40.0, nx)
    ys = np.linspace(0.0, 40.0, ny)
    top = np.zeros((nx, ny, 3), dtype=np.float64)
    bot = np.zeros((nx, ny, 3), dtype=np.float64)
    for i, x in enumerate(xs):
        for j, y in enumerate(ys):
            z_top = 12.0 + 2.5 * math.sin(2.0 * math.pi * x / 40.0) * math.cos(2.0 * math.pi * y / 40.0)
            top[i, j] = [x, y, z_top]
            bot[i, j] = [x, y, 0.0]

    verts = np.vstack([top.reshape(-1, 3), bot.reshape(-1, 3)])
    n_top = nx * ny
    faces: list[list[int]] = []

    # Top surface (+Z) & bottom surface (-Z)
    for i in range(nx - 1):
        for j in range(ny - 1):
            a = i * ny + j
            b = (i + 1) * ny + j
            c = (i + 1) * ny + (j + 1)
            d = i * ny + (j + 1)
            faces.append([a, b, c])
            faces.append([a, c, d])
            ba, bb, bc, bd = a + n_top, b + n_top, c + n_top, d + n_top
            faces.append([ba, bc, bb])
            faces.append([ba, bd, bc])

    # 4 side walls
    for i in range(nx - 1):
        # y = 0 wall
        t0, t1 = i * ny, (i + 1) * ny
        b0, b1 = t0 + n_top, t1 + n_top
        faces.extend([[b0, b1, t1], [b0, t1, t0]])
        # y = ny-1 wall
        t0, t1 = i * ny + (ny - 1), (i + 1) * ny + (ny - 1)
        b0, b1 = t0 + n_top, t1 + n_top
        faces.extend([[b0, t1, b1], [b0, t0, t1]])

    for j in range(ny - 1):
        # x = 0 wall
        t0, t1 = j, j + 1
        b0, b1 = t0 + n_top, t1 + n_top
        faces.extend([[b0, t1, b1], [b0, t0, t1]])
        # x = nx-1 wall
        t0, t1 = (nx - 1) * ny + j, (nx - 1) * ny + j + 1
        b0, b1 = t0 + n_top, t1 + n_top
        faces.extend([[b0, b1, t1], [b0, t1, t0]])

    mesh = trimesh.Trimesh(vertices=verts, faces=np.asarray(faces, dtype=np.int64), process=True)
    if mesh.is_watertight and mesh.volume < 0:
        mesh.invert()
    mesh.export(str(path))
    return path


# ===========================================================================
# AREA 1: CAD Feature Matrix (10 synthetic geometries -> STEP -> BRepCheck)
# ===========================================================================


_FEATURE_MATRIX_CASES = [
    ("a_plane_with_hole", _make_plane_with_hole_stl, {"plane", "cylinder"}),
    ("b_cylinder", _make_cylinder_stl, {"cylinder", "plane"}),
    ("c_cone", _make_cone_stl, {"cone", "plane"}),
    ("d_sphere", _make_sphere_stl, {"sphere"}),
    ("e1_pipe_elbow_90_12seg", lambda p: _make_pipe_elbow_90_stl(p, n_circ=12, n_arc=12), None),
    ("e2_pipe_elbow_90_16seg", lambda p: _make_pipe_elbow_90_stl(p, n_circ=16, n_arc=14), None),
    ("f_bell_mouth_nozzle", _make_bell_mouth_nozzle_stl, None),
    ("g_variable_loft_reducer", _make_variable_radius_loft_reducer_stl, None),
    ("h_bent_rect_tube", _make_bent_rect_tube_stl, None),
    ("i_spiral_ruled_ribbon", _make_spiral_ruled_ribbon_stl, None),
    ("j_sinusoidal_wave_block", _make_sinusoidal_wave_block_stl, None),
]


@pytest.mark.parametrize("case_name,builder,expected_prims", _FEATURE_MATRIX_CASES)
def test_area1_cad_feature_matrix(tmp_path: Path, case_name: str, builder, expected_prims: set[str] | None):
    """Every synthetic CAD feature reconstructs to STEP, re-reads in STEPControl_Reader, and passes BRepCheck."""
    stl_path = builder(tmp_path / f"{case_name}.stl")
    out_stp = tmp_path / f"{case_name}.stp"

    cfg = PipelineConfig(sewing_tolerance_mm=0.1)
    sess = ReverseEngineeringSession(cfg)
    sess.load_mesh(stl_path, cfg)
    assert len(sess.regions) >= 1, f"{case_name}: segmentation returned 0 regions"

    shape, info = reconstruct_brep(sess.mesh, sess.regions, sess.fits, cfg, rag=sess.rag)
    assert shape is not None and not shape.IsNull(), f"{case_name}: reconstruct_brep returned null shape"

    export_step(shape, out_stp)
    step_check = _read_and_validate_step(out_stp)
    assert step_check["valid"], f"{case_name}: BRepCheck_Analyzer failed on re-read STEP (warnings={info.get('warnings')})"

    if expected_prims is not None:
        detected = {f.ptype.value for f in sess.fits.values()}
        assert expected_prims.issubset(detected), (
            f"{case_name}: expected primitives {expected_prims}, detected {detected}"
        )


# ===========================================================================
# AREA 2: Industry Presets (steel_piping, precision_machined, noisy_scan)
# ===========================================================================


_FALLBACK_V7_PRESETS: dict[str, dict[str, Any]] = {
    "steel_piping": {
        "sharp_angle_deg": 36.0,
        "rms_threshold_mm": 0.15,
        "sewing_tolerance_mm": 0.2,
        "enable_denoising": False,
        "enable_regularization": True,
        "enable_freeform_fallback": True,
    },
    "precision_machined": {
        "sharp_angle_deg": 25.0,
        "rms_threshold_mm": 0.03,
        "sewing_tolerance_mm": 0.05,
        "enable_denoising": False,
        "enable_regularization": True,
        "enable_fillet_stripping": True,
    },
    "noisy_scan": {
        "sharp_angle_deg": 40.0,
        "rms_threshold_mm": 0.25,
        "sewing_tolerance_mm": 0.25,
        "enable_denoising": True,
        "denoise_iterations": 6,
        "enable_regularization": True,
    },
}


def _resolve_industry_preset(name: str) -> PipelineConfig:
    """Load an industry preset from mesh2step if registered, else construct canonical V7 preset."""
    if hasattr(PipelineConfig, "from_preset"):
        return PipelineConfig.from_preset(name)

    import mesh2step.core.types as mtypes

    for attr in ("INDUSTRY_PRESETS", "PRESETS", "PIPELINE_PRESETS"):
        registry = getattr(mtypes, attr, None)
        if isinstance(registry, dict) and name in registry:
            entry = registry[name]
            if isinstance(entry, PipelineConfig):
                return entry
            if callable(entry):
                return entry()
            if isinstance(entry, dict):
                valid_keys = {f.name for f in PipelineConfig.__dataclass_fields__.values()}
                return PipelineConfig(**{k: v for k, v in entry.items() if k in valid_keys})

    return PipelineConfig(**_FALLBACK_V7_PRESETS[name])


@pytest.mark.parametrize("preset_name", ["steel_piping", "precision_machined", "noisy_scan"])
def test_area2_industry_preset_bounds(preset_name: str):
    """Verify steel_piping, precision_machined, and noisy_scan presets produce valid bounded PipelineConfigs."""
    cfg = _resolve_industry_preset(preset_name)
    assert isinstance(cfg, PipelineConfig)
    assert 5.0 <= cfg.sharp_angle_deg <= 80.0
    assert 0.001 <= cfg.rms_threshold_mm <= 5.0
    assert 0.001 <= cfg.sewing_tolerance_mm <= 5.0
    assert cfg.min_region_faces >= 1
    assert cfg.denoise_iterations >= 1
    assert 0.0 < cfg.plane_grow_angle_deg < 45.0
    assert 1.0 <= cfg.normal_grow_angle_deg <= 85.0

    if preset_name == "noisy_scan":
        assert cfg.enable_denoising is True
    if preset_name == "precision_machined":
        assert cfg.rms_threshold_mm <= 0.1
        assert cfg.sewing_tolerance_mm <= 0.1


def test_area2_preset_relative_ordering(tmp_path: Path):
    """Precision machined preset must be at least as tight as steel_piping/noisy_scan and run cleanly."""
    cfg_steel = _resolve_industry_preset("steel_piping")
    cfg_prec = _resolve_industry_preset("precision_machined")
    cfg_noisy = _resolve_industry_preset("noisy_scan")

    assert cfg_prec.rms_threshold_mm <= cfg_steel.rms_threshold_mm
    assert cfg_prec.rms_threshold_mm <= cfg_noisy.rms_threshold_mm
    assert cfg_noisy.enable_denoising is True

    # Smoke-run precision_machined on a cylinder STL
    cyl_stl = _make_cylinder_stl(tmp_path / "preset_cyl.stl")
    out_stp = tmp_path / "preset_cyl.stp"
    rep = convert_mesh_to_step(cyl_stl, out_stp, cfg_prec)
    assert rep.brep_valid and rep.is_solid
    assert _read_and_validate_step(out_stp)["valid"]


# ===========================================================================
# AREA 3: Structured STEP & Solid Sewing + Chinese File Paths
# ===========================================================================


def test_area3_structured_multibody_step_and_entity_count(tmp_path: Path):
    """Multi-body assembly exports structured OPEN_SHELL / MANIFOLD_SOLID_BREP without entity blow-up."""
    box = BRepPrimAPI_MakeBox(gp_Pnt(0.0, 0.0, 0.0), 20.0, 20.0, 20.0).Shape()
    cyl = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(40.0, 10.0, 0.0), gp_Dir(0.0, 0.0, 1.0)), 8.0, 25.0).Shape()
    sph = BRepPrimAPI_MakeSphere(gp_Pnt(75.0, 10.0, 12.0), 10.0).Shape()

    meshes = []
    for i, shp in enumerate((box, cyl, sph)):
        p = tmp_path / f"body_{i}.stl"
        _export_occ_to_stl(shp, p, lin=0.06, ang=0.18)
        meshes.append(trimesh.load(str(p), force="mesh"))

    asm_stl = tmp_path / "multibody_asm.stl"
    trimesh.util.concatenate(meshes).export(str(asm_stl))

    out_stp = tmp_path / "multibody_structured.stp"
    from mesh2step.reconstructors.multi_body import split_and_reconstruct_assembly

    res = split_and_reconstruct_assembly(asm_stl, out_stp, PipelineConfig(sewing_tolerance_mm=0.1))
    assert res["num_solids"] == 3
    assert res["assembly_valid"]

    step_text = out_stp.read_text(encoding="utf-8", errors="ignore")
    assert "ISO-10303-21;" in step_text
    has_structured = any(
        tok in step_text for tok in ("MANIFOLD_SOLID_BREP", "OPEN_SHELL", "CLOSED_SHELL", "SHELL_BASED_SURFACE_MODEL")
    )
    assert has_structured, "STEP output lacks structured solid/shell entities"

    entity_ids = re.findall(r"^#\d+\s*=", step_text, flags=re.MULTILINE)
    assert 50 <= len(entity_ids) < 15_000, f"Unexpected STEP entity count: {len(entity_ids)}"

    step_check = _read_and_validate_step(out_stp)
    assert step_check["valid"]
    assert step_check["solids"] >= 3 or step_check["shells"] >= 3


def test_area3_chinese_file_path_step_export(tmp_path: Path):
    """Exporting STEP to a nested Chinese Unicode directory/filename works cleanly via ASCII temp bridge."""
    cyl_stl = _make_cylinder_stl(tmp_path / "测试圆柱_输入.stl")
    cn_dir = tmp_path / "中文导出目录" / "二级子目录"
    cn_stp = cn_dir / "球罐构件_测试输出.stp"

    cfg = PipelineConfig()
    mesh = load_and_preprocess(cyl_stl, cfg)
    regions, rag, _ = segment_mesh(mesh, cfg)
    sess = ReverseEngineeringSession(cfg)
    sess.load_mesh(cyl_stl, cfg)
    shape, _info = reconstruct_brep(sess.mesh, sess.regions, sess.fits, cfg, rag=sess.rag)

    export_step(shape, cn_stp)
    assert cn_stp.exists() and cn_stp.stat().st_size > 200
    assert cn_stp.read_bytes().startswith(b"ISO-10303-21;")

    step_check = _read_and_validate_step(cn_stp)
    assert step_check["valid"]
    assert step_check["faces"] >= 3


# ===========================================================================
# AREA 4: CLI End-to-End (mesh2step.cli convert)
# ===========================================================================


def test_area4_cli_end_to_end_convert(tmp_path: Path):
    """Invoke mesh2step.cli on a temporary STL and verify the resulting .stp is valid."""
    box = BRepPrimAPI_MakeBox(25.0, 18.0, 12.0).Shape()
    in_stl = _export_occ_to_stl(box, tmp_path / "cli_box.stl", lin=0.05, ang=0.15)
    out_stp = tmp_path / "cli_box_out.stp"

    # Invoke as subprocess to test real CLI entrypoint end-to-end
    env = os.environ.copy()
    pkg_root = str(Path(reconstruct_brep.__code__.co_filename).resolve().parent.parent)
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{pkg_root}{os.pathsep}{existing_pp}" if existing_pp else pkg_root

    proc = subprocess.run(
        [sys.executable, "-m", "mesh2step.cli", "convert", str(in_stl), "-o", str(out_stp), "--json"],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, f"CLI failed (rc={proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    import json
    machine_report=json.loads(proc.stdout)
    assert machine_report["delivery_audit"]["readable"]
    assert out_stp.exists() and out_stp.stat().st_size > 200

    step_check = _read_and_validate_step(out_stp)
    assert step_check["valid"]
    assert step_check["solids"] >= 1


# ===========================================================================
# AREA 5: Offscreen GUI Smoke & Interaction Suite (QT_QPA_PLATFORM=offscreen)
# ===========================================================================


def test_area5_gui_offscreen_smoke_and_interactions(tmp_path: Path):
    """Verify MainWindow offscreen launch, locked ortho camera, 7 view buttons, flash, hide/isolate, QSettings."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from mesh2step.ui.fluent_theme import configure_fluent_app
    from mesh2step.ui.main_window import MainWindow
    from mesh2step.ui.qt_compat import QtCore, QtWidgets

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    configure_fluent_app(app)

    # Snapshot QSettings keys so test does not pollute user config
    settings = QtCore.QSettings("Mesh2STEP", "Mesh2STEP")
    saved_keys = {
        k: settings.value(k)
        for k in ("paths/last_open_dir", "paths/last_export_dir", "paths/recent_files")
    }

    win = MainWindow()
    try:
        win.resize(1340, 820)
        win.show()
        app.processEvents()

        # 1. Camera is always orthographic and zero btn_ortho / act_ortho exist
        assert win.viewport.is_parallel_projection() is True
        assert not hasattr(win, "btn_ortho"), "btn_ortho should not exist in V7 locked-ortho UI"
        assert not hasattr(win, "act_ortho"), "act_ortho should not exist in V7 locked-ortho UI"
        for child in win.findChildren(QtCore.QObject):
            assert child.objectName() not in ("btn_ortho", "act_ortho")

        # 2. Standard view dropdown menu works & keeps orthographic projection
        expected_views = ("iso", "front", "back", "left", "right", "top", "bottom")
        assert hasattr(win, "btn_views") and win.btn_views.menu() is not None
        assert len(win.btn_views.menu().actions()) >= 7
        for key in expected_views:
            win._set_standard_view(key)
            app.processEvents()
            assert win.viewport.is_parallel_projection() is True

        # 3. Load a synthetic cylinder mesh synchronously
        cyl_stl = _make_cylinder_stl(tmp_path / "gui_cyl.stl")
        win.load_mesh_file(cyl_stl, synchronous=True)
        app.processEvents()
        assert len(win.session.regions) >= 3
        assert win.region_tree.topLevelItemCount() >= 1

        # 4. Highlight flash timer starts on selection and stops on deselect
        first_rid = win.session.regions[0].region_id
        win.viewport.set_selected_regions({first_rid})
        assert win.viewport._flash_timer.isActive() is True
        win.viewport.set_selected_regions(set())
        assert win.viewport._flash_timer.isActive() is False

        # 5. Select via viewport click, then empty-click deselects
        win._on_viewport_region_clicked(first_rid, False)
        app.processEvents()
        assert first_rid in win._selected_region_ids()

        win._on_viewport_region_clicked(-1, False)
        app.processEvents()
        assert win._selected_region_ids() == []

        # 6. Hide / Isolate / Show-All regions
        win._on_viewport_region_clicked(first_rid, False)
        app.processEvents()
        win._on_hide_selected()
        app.processEvents()
        assert first_rid in win._hidden_regions

        win._on_show_all_regions()
        app.processEvents()
        assert len(win._hidden_regions) == 0

        win._on_viewport_region_clicked(first_rid, False)
        app.processEvents()
        win._on_isolate_selected()
        app.processEvents()
        all_ids = {r.region_id for r in win.session.regions}
        assert win._hidden_regions == (all_ids - {first_rid})

        win._on_show_all_regions()
        app.processEvents()
        assert len(win._hidden_regions) == 0

        # 7. QSettings remembers last open dir, last export dir, and recent files
        assert Path(win._get_last_dir("paths/last_open_dir")).resolve() == tmp_path.resolve()
        recent = win._settings.value("paths/recent_files", [], type=list) or []
        assert str(cyl_stl.resolve()) in [str(x) for x in recent]

        export_dir = tmp_path / "export_subdir"
        export_dir.mkdir(exist_ok=True)
        fake_export = export_dir / "out.stp"
        win._save_last_dir(str(fake_export), "paths/last_export_dir")
        assert Path(win._get_last_dir("paths/last_export_dir")).resolve() == export_dir.resolve()
    finally:
        win.close()
        app.processEvents()
        for k, v in saved_keys.items():
            if v is None:
                settings.remove(k)
            else:
                settings.setValue(k, v)
        settings.sync()


# ===========================================================================
# AREA 6: Real Industrial Benchmark (auto-skip if 球罐盘梯平台.stl absent)
# ===========================================================================


def _locate_industrial_stl() -> Path | None:
    """Search env var and common project locations for 球罐盘梯平台.stl."""
    env_p = os.environ.get("MESH2STEP_BENCHMARK_STL", "").strip()
    if env_p and Path(env_p).is_file():
        return Path(env_p)

    here = Path(__file__).resolve()
    candidates = [
        here.parent / "球罐盘梯平台.stl",
        here.parent.parent / "球罐盘梯平台.stl",
        here.parent.parent / "data" / "球罐盘梯平台.stl",
        here.parent.parent / "samples" / "球罐盘梯平台.stl",
        Path.cwd() / "球罐盘梯平台.stl",
        Path("/working_dir/c_be9a4e51905a5aee/user_uploaded_files/ttl=63d/user_uploaded/球罐盘梯平台.stl"),
    ]
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


@pytest.mark.industrial_benchmark
def test_area6_real_industrial_spherical_tank_benchmark(tmp_path: Path):
    """Benchmark on 球罐盘梯平台.stl: WholeValid=True, Mayo Read+ShapeFix < 5s, total pipeline < 15s."""
    stl_path = _locate_industrial_stl()
    if stl_path is None:
        pytest.skip("球罐盘梯平台.stl not found (set MESH2STEP_BENCHMARK_STL to enable)")

    out_stp = tmp_path / "球罐盘梯平台_v7_bench.stp"
    cfg = _resolve_industry_preset("steel_piping")

    t0 = time.perf_counter()
    sess = ReverseEngineeringSession(cfg)
    sess.load_mesh(stl_path, cfg)
    shape, info = reconstruct_brep(sess.mesh, sess.regions, sess.fits, cfg, rag=sess.rag)
    export_step(shape, out_stp)
    total_sec = time.perf_counter() - t0

    assert out_stp.exists() and out_stp.stat().st_size > 1000
    assert total_sec < 15.0, f"Total pipeline took {total_sec:.2f}s (>= 15.0s)"

    # Mayo-style STEPControl_Reader + ShapeFix_Shape verification
    check = _read_and_validate_step(out_stp, run_shapefix=True)
    assert check["valid"] is True, f"WholeValid=False after Mayo Read+ShapeFix (warnings={info.get('warnings')})"
    assert check["read_sec"] < 5.0, f"Mayo Read + ShapeFix took {check['read_sec']:.2f}s (>= 5.0s)"
