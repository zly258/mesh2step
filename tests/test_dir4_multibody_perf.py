"""Direction 4 tests: multi-body STEP Compound assembly, KD-Tree deviation speedup, and FBX bridge IO."""

from __future__ import annotations

import time
from pathlib import Path

import numpy as np
import pytest
import trimesh

from mesh2step.reconstructors.brep_builder import evaluate_brep_deviation
from mesh2step.io.mesh_loader import FBXBackendNotFoundError, detect_fbx_backend, load_mesh_with_fbx_bridge
from mesh2step.reconstructors.multi_body import (
    fast_brep_deviation_kdtree,
    load_mesh_with_fbx_bridge,
    split_and_reconstruct_assembly,
)
from mesh2step.core.occ_compat import (
    BACKEND,
    BRepAlgoAPI_Cut,
    BRepAlgoAPI_Fuse,
    BRepCheck_Analyzer,
    BRepMesh_IncrementalMesh,
    BRepPrimAPI_MakeBox,
    BRepPrimAPI_MakeCylinder,
    BRepPrimAPI_MakeSphere,
    IFSelect_RetDone,
    StlAPI_Writer,
    TopAbs_SOLID,
    TopExp_Explorer,
    gp_Ax2,
    gp_Dir,
    gp_Pnt,
)
from mesh2step.core.types import PipelineConfig

if BACKEND == "pythonocc-core":
    from OCC.Core.STEPControl import STEPControl_Reader
else:
    from OCP.STEPControl import STEPControl_Reader


def _occt_shape_to_trimesh(shape, tmp_path: Path, name: str, deflection: float = 0.05) -> trimesh.Trimesh:
    """Tessellate an OCCT shape to STL and load as trimesh.Trimesh."""
    mesher = BRepMesh_IncrementalMesh(shape, deflection, False, 0.3, True)
    mesher.Perform()
    stl_path = tmp_path / f"{name}.stl"
    writer = StlAPI_Writer()
    writer.Write(shape, str(stl_path))
    mesh = trimesh.load(str(stl_path), force="mesh", process=False)
    assert isinstance(mesh, trimesh.Trimesh)
    return mesh


def test_multi_body_split_and_step_compound(tmp_path: Path) -> None:
    """Case 1: Merged STL with 2 parts (box + hollow bushing) + noise speck -> 2 valid Solids in STEP Compound."""
    # Part 1: Box 40 x 30 x 20 mm (volume = 24,000 mm^3)
    box_shape = BRepPrimAPI_MakeBox(gp_Pnt(0.0, 0.0, 0.0), 40.0, 30.0, 20.0).Solid()
    box_mesh = _occt_shape_to_trimesh(box_shape, tmp_path, "part_box", deflection=0.05)

    # Part 2: Hollow bushing at X=80 mm (outer R=18, inner R=9, H=25 -> volume = pi*(18^2 - 9^2)*25 ≈ 19085.18 mm^3)
    ax_bushing = gp_Ax2(gp_Pnt(80.0, 15.0, 0.0), gp_Dir(0.0, 0.0, 1.0))
    outer_cyl = BRepPrimAPI_MakeCylinder(ax_bushing, 18.0, 25.0).Solid()
    inner_cyl = BRepPrimAPI_MakeCylinder(ax_bushing, 9.0, 25.0).Solid()
    bushing_shape = BRepAlgoAPI_Cut(outer_cyl, inner_cyl).Shape()
    bushing_mesh = _occt_shape_to_trimesh(bushing_shape, tmp_path, "part_bushing", deflection=0.04)

    # Tiny disconnected 2-triangle noise fragment (should be filtered out)
    noise_verts = np.array(
        [[200.0, 0.0, 0.0], [200.1, 0.0, 0.0], [200.0, 0.1, 0.0], [200.1, 0.1, 0.0]],
        dtype=np.float64,
    )
    noise_faces = np.array([[0, 1, 2], [1, 3, 2]], dtype=np.int64)
    noise_mesh = trimesh.Trimesh(vertices=noise_verts, faces=noise_faces, process=False)

    merged = trimesh.util.concatenate([box_mesh, bushing_mesh, noise_mesh])
    merged_stl = tmp_path / "merged_assembly.stl"
    merged.export(str(merged_stl))

    out_step = tmp_path / "reconstructed_assembly.step"
    cfg = PipelineConfig(enable_fillet_stripping=False)
    summary = split_and_reconstruct_assembly(merged_stl, out_step, cfg=cfg)

    print(
        f"\n[Case 1] raw_components={summary['raw_components']}, "
        f"filtered_noise={summary['filtered_noise_components']}, "
        f"num_bodies={summary['num_bodies']}, num_solids={summary['num_solids']}, "
        f"assembly_valid={summary['assembly_valid']}, "
        f"total_volume={summary['total_volume_mm3']:.2f} mm^3, "
        f"elapsed={summary['elapsed_sec']:.3f}s"
    )
    for b in summary["bodies"]:
        print(
            f"  Body {b['body_index']}: faces={b['num_faces_in']}, regions={b['num_regions']}, "
            f"primitives={b['primitive_counts']}, valid={b['brep_valid']}, solid={b['is_solid']}, "
            f"vol={b['volume_mm3']:.2f} mm^3, brep_rms={b['brep_rms_mm']:.5f} mm"
        )

    assert summary["raw_components"] == 3
    assert summary["filtered_noise_components"] == 1
    assert summary["num_bodies"] == 2
    assert summary["num_solids"] == 2
    assert summary["assembly_valid"] is True
    assert out_step.exists() and out_step.stat().st_size > 1000

    for body in summary["bodies"]:
        assert body["brep_valid"] is True
        assert body["is_solid"] is True
        assert body["brep_rms_mm"] < 0.05

    expected_vol = 40.0 * 30.0 * 20.0 + float(np.pi * (18.0**2 - 9.0**2) * 25.0)
    assert abs(summary["total_volume_mm3"] - expected_vol) / expected_vol < 0.01

    # Round-trip verify STEP file contains 2 valid Solids
    reader = STEPControl_Reader()
    status = reader.ReadFile(str(out_step))
    assert status == IFSelect_RetDone
    reader.TransferRoots()
    loaded_shape = reader.OneShape()
    assert BRepCheck_Analyzer(loaded_shape).IsValid()

    exp = TopExp_Explorer(loaded_shape, TopAbs_SOLID)
    loaded_solids = 0
    while exp.More():
        loaded_solids += 1
        exp.Next()
    assert loaded_solids == 2


def test_fast_brep_deviation_kdtree_high_poly_perf_and_accuracy(tmp_path: Path) -> None:
    """Case 2: 20k+ triangle high-poly meshes (sphere & flange) KD-Tree < 0.5s and matches exact BRepExtrema."""
    # --- Subcase A: High-density sphere (20,480 faces, 10,242 vertices) with known radial perturbation ---
    radius = 25.0
    sphere_shape = BRepPrimAPI_MakeSphere(gp_Pnt(0.0, 0.0, 0.0), radius).Solid()
    sphere_mesh = trimesh.creation.icosphere(subdivisions=5, radius=radius)
    assert len(sphere_mesh.faces) >= 20000

    rng = np.random.default_rng(42)
    base_verts = np.asarray(sphere_mesh.vertices, dtype=np.float64)
    radial_dirs = base_verts / np.linalg.norm(base_verts, axis=1, keepdims=True)
    noise_mm = rng.uniform(-0.04, 0.04, size=(len(base_verts), 1))
    noisy_verts = base_verts + radial_dirs * noise_mm

    deflection = 0.05
    t0 = time.perf_counter()
    kd_rms, kd_max, kd_dists = fast_brep_deviation_kdtree(
        sphere_shape, noisy_verts, linear_deflection=deflection
    )
    t_kd_sphere = time.perf_counter() - t0

    # Compare against exact BRepExtrema_DistShapeShape on 200 evenly sampled points
    sample_idx = np.linspace(0, len(noisy_verts) - 1, 200, dtype=int)
    t1 = time.perf_counter()
    exact_rms, exact_max = evaluate_brep_deviation(sphere_shape, noisy_verts, max_samples=200)
    t_exact_200 = time.perf_counter() - t1

    kd_sample_dists = kd_dists[sample_idx]
    kd_sample_rms = float(np.sqrt(np.mean(kd_sample_dists**2)))
    kd_sample_max = float(np.max(kd_sample_dists))
    projected_exact_full = t_exact_200 * (len(noisy_verts) / 200.0)
    speedup_sphere = projected_exact_full / max(t_kd_sphere, 1e-6)

    print(
        f"\n[Case 2A - Sphere ({len(sphere_mesh.faces)} faces, {len(noisy_verts)} verts)] "
        f"KD-Tree={t_kd_sphere:.4f}s (<0.5s), Exact(200pts)={t_exact_200:.4f}s, "
        f"Projected Full Speedup={speedup_sphere:.1f}x | "
        f"KD RMS={kd_sample_rms:.5f} vs Exact RMS={exact_rms:.5f} (diff={abs(kd_sample_rms - exact_rms):.5f} mm) | "
        f"KD Max={kd_sample_max:.5f} vs Exact Max={exact_max:.5f} (diff={abs(kd_sample_max - exact_max):.5f} mm)"
    )

    assert kd_dists.shape == (len(noisy_verts),)
    assert t_kd_sphere < 0.5
    # Chordal tessellation error is bounded by linear_deflection (0.05 mm)
    assert abs(kd_sample_rms - exact_rms) < 0.025
    assert abs(kd_sample_max - exact_max) <= deflection + 0.01
    assert speedup_sphere > 5.0

    # --- Subcase B: High-density flange (planar faces + cylindrical barrel, 20k+ triangles) ---
    ax = gp_Ax2(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 0.0, 1.0))
    flange_base = BRepPrimAPI_MakeCylinder(ax, 40.0, 8.0).Solid()
    flange_hub = BRepPrimAPI_MakeCylinder(ax, 22.0, 28.0).Solid()
    flange_fused = BRepAlgoAPI_Fuse(flange_base, flange_hub).Shape()
    flange_bore = BRepPrimAPI_MakeCylinder(ax, 12.0, 28.0).Solid()
    flange_shape = BRepAlgoAPI_Cut(flange_fused, flange_bore).Shape()

    flange_mesh = _occt_shape_to_trimesh(flange_shape, tmp_path, "flange_dense", deflection=0.02)
    while len(flange_mesh.faces) < 20000:
        flange_mesh = flange_mesh.subdivide()
    assert len(flange_mesh.faces) >= 20000

    flange_verts = np.asarray(flange_mesh.vertices, dtype=np.float64)
    t2 = time.perf_counter()
    f_kd_rms, f_kd_max, f_kd_dists = fast_brep_deviation_kdtree(
        flange_shape, flange_verts, linear_deflection=0.05
    )
    t_kd_flange = time.perf_counter() - t2

    t3 = time.perf_counter()
    f_exact_rms, f_exact_max = evaluate_brep_deviation(flange_shape, flange_verts, max_samples=200)
    t_exact_flange_200 = time.perf_counter() - t3
    speedup_flange = (t_exact_flange_200 * (len(flange_verts) / 200.0)) / max(t_kd_flange, 1e-6)

    print(
        f"[Case 2B - Flange ({len(flange_mesh.faces)} faces, {len(flange_verts)} verts)] "
        f"KD-Tree={t_kd_flange:.4f}s (<0.5s), Exact(200pts)={t_exact_flange_200:.4f}s, "
        f"Projected Full Speedup={speedup_flange:.1f}x | "
        f"KD RMS={f_kd_rms:.5f} vs Exact RMS={f_exact_rms:.5f} | "
        f"KD Max={f_kd_max:.5f} vs Exact Max={f_exact_max:.5f}"
    )

    assert f_kd_dists.shape == (len(flange_verts),)
    assert t_kd_flange < 0.5
    assert abs(f_kd_rms - f_exact_rms) < 0.025
    assert f_kd_max <= 0.06
    assert speedup_flange > 10.0


def test_fbx_bridge_format_dispatch_and_missing_backend_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Case 3: Direct format dispatch (STL/OBJ/PLY/OFF/GLB/GLTF), unsupported format, and FBX backend error."""
    base_box = trimesh.creation.box(extents=[10.0, 20.0, 30.0])

    # 1. Verify all direct formats load cleanly
    for ext in (".stl", ".obj", ".ply", ".off", ".glb", ".gltf"):
        p = tmp_path / f"sample{ext}"
        base_box.export(str(p))
        loaded = load_mesh_with_fbx_bridge(p)
        assert isinstance(loaded, trimesh.Trimesh)
        assert len(loaded.faces) == len(base_box.faces)
        assert len(loaded.vertices) >= 8

    # 2. Missing file -> FileNotFoundError
    with pytest.raises(FileNotFoundError):
        load_mesh_with_fbx_bridge(tmp_path / "does_not_exist.stl")

    # 3. Unsupported format -> ValueError listing supported formats
    bad_file = tmp_path / "model.xyz"
    bad_file.write_text("dummy", encoding="utf-8")
    with pytest.raises(ValueError, match="Unsupported mesh format"):
        load_mesh_with_fbx_bridge(bad_file)

    # 4. FBX with no backend installed -> clear actionable FBXBackendNotFoundError
    dummy_fbx = tmp_path / "scan_part.fbx"
    dummy_fbx.write_bytes(b"Kaydara FBX Binary  \x00")
    monkeypatch.setattr("mesh2step.io.mesh_loader.detect_fbx_backend", lambda: None)
    with pytest.raises(FBXBackendNotFoundError) as exc_info:
        load_mesh_with_fbx_bridge(dummy_fbx)
    msg = str(exc_info.value)
    assert "pyassimp" in msg
    assert "assimp" in msg
    assert "fbx2gltf" in msg
    assert "open3d" in msg

    # 5. FBX with mocked backend -> properly dispatches to bridge loader
    called_with: list[Path] = []

    def _fake_assimp_loader(path: Path) -> trimesh.Trimesh:
        called_with.append(path)
        return base_box.copy()

    monkeypatch.setattr("mesh2step.io.mesh_loader.detect_fbx_backend", lambda: "assimp")
    monkeypatch.setattr("mesh2step.io.mesh_loader._load_fbx_via_assimp_cli", _fake_assimp_loader)
    bridged = load_mesh_with_fbx_bridge(dummy_fbx)
    assert isinstance(bridged, trimesh.Trimesh)
    assert len(bridged.faces) == len(base_box.faces)
    assert called_with == [dummy_fbx]
