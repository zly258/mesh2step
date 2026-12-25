# Mesh2STEP Large-Scale 48-Model CLI Benchmark

> 测试方法、指标定义、复现命令与验收门禁见 [`docs/MODEL_TESTING.md`](./MODEL_TESTING.md)。

Reproducible offline end-to-end CLI benchmark (`python -m mesh2step convert <in> <out.step> --json`) covering **48 deterministic models** (the original 15-model baseline `01_`–`15_` plus 33 new models `16_`–`48_` spanning basic analytics, mechanical/CAD features, topological stress cases, 56k-triangle dense meshes, non-ASCII paths, 3MF inch / OBJ formats, and freeform surfaces). Every generated STEP file is read back via OCCT `STEPControl_Reader` and inspected face-by-face with `BRepAdaptor_Surface` to verify face count and analytic surface coverage (`Plane`, `Cylinder`, `Cone`, `Sphere`, `Torus`).

## How to Reproduce

```bash
python scripts/run_extended_benchmark.py --out-dir benchmark_extended_out --sort-worst
# Run a subset or reuse cached input meshes:
python scripts/run_extended_benchmark.py --out-dir benchmark_extended_out --reuse-cache --models 42_dense_mesh_60k 08_helical_pipe --timeout 90
```

Machine-readable CSV output for all 48 models is archived at `docs/benchmarks_extended.csv`.

## 48-Model Summary: Before vs. After Optimization

| Metric | Baseline (`c84b154`) | Optimized | Delta |
|---|---:|---:|---:|
| Models Succeeded | 48 / 48 (100.0%) | **48 / 48 (100.0%)** | Preserved |
| Watertight Solids (`is_solid=True`) | 45 / 48 (93.8%) | **48 / 48 (100.0%)** | **+3 solids** |
| Mean Analytic Face Coverage | 91.5% | **92.0%** | +0.5% |
| Total Elapsed Time (48 models) | 21.007 s | **11.794 s** | **-9.213 s (1.78x faster)** |
| Dense 56.4k-Tri Mesh (`42_dense_mesh_60k`) | 3.303 s (833 faces, non-solid) | **0.665 s (10 faces, solid)** | **4.97x faster** |
| Helical Pipe (`08_helical_pipe`) | 4.557 s | **0.323 s** | **14.11x faster** |

## Top 5 Worst Cases Identified & Root-Cause Fixes

| Model | Solid | STEP Faces | Analytic % | BRep RMS (mm) | BRep Max (mm) | Elapsed |
|---|---|---|---|---|---|---|
| `42_dense_mesh_60k` | False -> **True** | 833 -> **10** | 100.0% -> **100.0%** | 0.00991 -> **0.00711** | 0.27405 -> **0.02779** | 3.303s -> **0.665s** |
| `41_noisy_spiked_cylinder` | False -> **True** | 11 -> **3** | 81.8% -> **100.0%** | 2.77639 -> **0.17745** | 7.17304 -> **2.43247** | 1.287s -> **0.086s** |
| `47_twisted_bar` | False -> **True** | 33 -> **3** | 60.6% -> **66.7%** | 0.99333 -> **0.09419** | 2.56474 -> **0.25412** | 0.267s -> **0.958s** |
| `46_wavy_ripple_pad` | True -> **True** | 6 -> **6** | 83.3% -> **83.3%** | 0.43498 -> **0.09466** | 2.35477 -> **1.51080** | 2.243s -> **0.606s** |
| `08_helical_pipe` | True -> **True** | 3 -> **3** | 66.7% -> **66.7%** | 0.01385 -> **0.03345** | 0.04971 -> **0.12196** | 4.557s -> **0.323s** |

### Root-Cause Analysis & Profiling Findings (`cProfile`)

1. **`42_dense_mesh_60k` (56,400 tris: `solid=False`, 833 faces, 3.303 s -> `solid=True`, 10 faces, 0.665 s — 5.0x faster)**
   - **Root Cause (Segmentation)**: In `mesh2step/geometry/segmentation.py`, Pass-1's `is_tiny_curved_facet` guard only released coplanar strips with `len(region_faces) <= 4`. On a subdivided dense cylinder/flange, each flat facet strip has 8–32 triangles, so Pass 1 retained 3,521 separate planar strips (bypassing `len(regions) <= 150` compound splitting and collapsing into 833 planar faces).
   - **Root Cause (Performance — `cProfile`)**: After fixing segmentation to 10 regions, `cProfile` on 56,400 triangles showed 3 hotspots: `_refine_boundary_vertices` (0.521 s across 40,240 scalar Python calls to `_project_point_onto_fit`), `fast_brep_deviation_kdtree` (0.383 s evaluating all 28,192 vertices), and `_build_face_graph` (0.339 s rebuilt twice).
   - **Fix**: Generalized the Pass-1 curved-strip guard (`<= 32` faces, `< 3%` total area, `n_smooth_bnd >= n_sharp_bnd`), vectorized `_refine_boundary_vertices` in NumPy by grouping vertices per adjacent-region tuple (`mesh2step/reconstructors/analytic_faces.py`), cached `_build_face_graph` on `MeshData`, and subsampled large-mesh vertices (`<= 2000`) for `fast_brep_deviation_kdtree` in `mesh2step/reconstructors/brep_builder.py`.

2. **`08_helical_pipe` (4.557 s -> 0.323 s — 14.1x faster)**
   - **Root Cause (`cProfile`)**: `evaluate_brep_deviation` in `mesh2step/reconstructors/analytic_faces.py` only switched to `fast_brep_deviation_kdtree` when `n_bspline >= 4` or `n_faces > 18`. A 3-face helical pipe has 1 swept BSpline face, so it fell through to 200 sequential `BRepExtrema_DistShapeShape.Perform()` calls (4.180 s = 94.4% of total runtime).
   - **Fix**: Trigger `fast_brep_deviation_kdtree` whenever any face (`>= 1`) has a non-analytic surface type, and tighten `_extract_brep_triangulation` (`angular_deflection=0.18`, `k=8`, adaptive barycentric sampling on large planar triangles) in `mesh2step/reconstructors/multi_body.py`.

3. **`41_noisy_spiked_cylinder` (`solid=False`, 11 faces, 2.776 mm RMS, 1.287 s -> `solid=True`, 3 faces, 100% analytic, 0.177 mm RMS, 0.086 s — 15.0x faster)**
   - **Root Cause**: 3 outlier spikes on the cylinder rim created 8 stranded 1-triangle regions (Pass 3 skipped them because all 3 edges exceeded `sharp_angle_deg`), distorted least-squares `_fit_plane` so one flat cap misfit as a cylinder, and caused `_build_cylinder_face` (`lv.max() - lv.min() > 0.15`) to fall into oblique mitered-cap trimming instead of perpendicular end caps.
   - **Fix**: Added isolated 1-triangle spike absorption (`num_faces >= 100`, area `< 0.5%`) in `segmentation.py`, outlier-resistant inlier refitting for planes and cylinders in `mesh2step/geometry/fitting.py`, and robust median rim-height / inlier 2D-circle refitting in `mesh2step/reconstructors/analytic_faces.py`.

4. **`47_twisted_bar` (`solid=False`, 33 faces, 0.993 mm RMS -> `solid=True`, 3 faces, 0.094 mm RMS — 10.5x more accurate)**
   - **Root Cause**: `_try_build_multi_section_loft_faces` in `mesh2step/reconstructors/feature_surfaces.py` had three bugs: (a) missing `as_face` import and invalid `ap.Curve().IsNull()` call on OCP `Geom_BSplineCurve` (silently caught by `except Exception: return None`), (b) thick axial vertex slabs (`±band_half`) grabbed 3–4 differently twisted Z-rings at once causing Z-zigzagging, and (c) tight control-hull bbox rejection (`0.18 * diag`).
   - **Fix**: Imported `as_face`, guarded `.IsNull()` with `hasattr`, replaced thick vertex slabs with exact vectorized plane-triangle slicing at each axial station `tk`, and relaxed the BSpline control-hull bbox margin (while keeping the strict `<= 10%` surface area check).

5. **`46_wavy_ripple_pad` (0.435 mm RMS / 2.355 mm Max, 2.243 s -> 0.095 mm RMS, 0.606 s — 4.6x lower RMS, 3.7x faster)**
   - **Root Cause**: `build_freeform_plate_face` in `mesh2step/reconstructors/freeform.py` capped `GeomPlate` to 48 total constraints (`<= 24` linear-indexed interior points), starving multi-wave surfaces of interior geometry.
   - **Fix**: Added `_try_build_heightfield_bspline_face` in `mesh2step/reconstructors/freeform.py` using `scipy.interpolate.RBFInterpolator` (`thin_plate_spline`) in PCA UV coordinates -> `GeomAPI_PointsToBSplineSurface` trimmed by exact 2D p-curve boundary edges (`BRepLib.BuildCurves3d_s`), with `GeomPlate` retained as fallback.

## 15-Model Baseline Regression Check (`01_`–`15_`)

All 15 original baseline models retain `15/15` valid watertight solids (`is_solid=True`), with zero regressions on `03_trimesh_capsule` (3 faces, 100% analytic, 0.0000 mm RMS), `07_elbow_90deg` (3 faces, 100% analytic, 0.0059 mm RMS), `08_helical_pipe` (3 faces, 14.1x faster), `10_revolved_vase` (3 faces, 1.5x faster), `12_multibody_assembly` (10 faces, 100% analytic, 0.0000 mm RMS), and `15_organic_noise_sphere` (25 faces, 0.1340 mm RMS).

## Post-Fix Full 48-Model Results (Sorted Worst-First)

- **Models**: 48 | **Success**: 48/48 (100.0%) | **Solid**: 48/48 (100.0%)
- **Mean Analytic Coverage**: 92.0% | **Median BRep RMS**: 0.0 mm | **Worst BRep RMS**: 0.17745 mm
- **Total Time**: 11.794 s | **Slowest**: 1.593 s | **Peak RSS**: 395.3 MB

| Model | Category | Input Tris | STEP Read | Valid | Solid | STEP Faces | Analytic | Analytic % | BRep RMS (mm) | BRep Max (mm) | Time (s) | RSS (MB) | Status |
|---|---|---:|:---:|:---:|:---:|---:|---:|---:|---:|---:|---:|---:|---|
| `41_noisy_spiked_cylinder` | topo:noisy_spikes | 768 | Yes | Yes | Yes | 3 | 3 | 100.0% | 0.1774 | 2.4325 | 0.086 | 336.2 | OK |
| `15_organic_noise_sphere` | freeform:noise_sphere | 1280 | Yes | Yes | Yes | 25 | 0 | 0.0% | 0.1340 | 0.4187 | 0.617 | 329.5 | OK |
| `48_smooth_organic_blob` | freeform:organic_blob | 1280 | Yes | Yes | Yes | 25 | 0 | 0.0% | 0.1113 | 0.3110 | 0.616 | 395.3 | OK |
| `46_wavy_ripple_pad` | freeform:wavy_ripple | 2684 | Yes | Yes | Yes | 6 | 5 | 83.3% | 0.0947 | 1.5108 | 0.606 | 395.3 | OK |
| `47_twisted_bar` | freeform:twisted_bar | 1536 | Yes | Yes | Yes | 3 | 2 | 66.7% | 0.0942 | 0.2541 | 0.958 | 395.3 | OK |
| `08_helical_pipe` | cad:helical_pipe | 5760 | Yes | Yes | Yes | 3 | 2 | 66.7% | 0.0335 | 0.1220 | 0.323 | 329.5 | OK |
| `33_coil_spring` | cad:coil_spring | 6400 | Yes | Yes | Yes | 3 | 2 | 66.7% | 0.0265 | 0.0860 | 0.476 | 331.0 | OK |
| `10_revolved_vase` | basic:revolved_vase | 3456 | Yes | Yes | Yes | 3 | 2 | 66.7% | 0.0176 | 0.1918 | 0.243 | 329.5 | OK |
| `06_torus` | basic:torus | 14112 | Yes | Yes | Yes | 1 | 1 | 100.0% | 0.0168 | 0.2242 | 0.235 | 333.4 | OK |
| `21_revolved_shaft` | basic:revolved_shaft | 4608 | Yes | Yes | Yes | 3 | 2 | 66.7% | 0.0154 | 0.1165 | 0.202 | 329.5 | OK |
| `34_multibody_5parts` | topo:multibody_5 | 16762 | Yes | Yes | Yes | 14 | 14 | 100.0% | 0.0106 | 0.0518 | 0.300 | 336.2 | OK |
| `42_dense_mesh_60k` | topo:dense_60k | 56400 | Yes | Yes | Yes | 10 | 10 | 100.0% | 0.0071 | 0.0278 | 0.665 | 395.3 | OK |
| `07_elbow_90deg` | cad:elbow_90deg | 3692 | Yes | Yes | Yes | 3 | 3 | 100.0% | 0.0059 | 0.0202 | 0.151 | 329.5 | OK |
| `09_intersecting_cylinders` | cad:intersecting_cylinders | 1178 | Yes | Yes | Yes | 7 | 7 | 100.0% | 0.0016 | 0.0025 | 0.288 | 329.5 | OK |
| `01_trimesh_box` | basic:box | 12 | Yes | Yes | Yes | 6 | 6 | 100.0% | 0.0000 | 0.0000 | 0.023 | 311.5 | OK |
| `02_trimesh_annulus` | basic:annulus | 512 | Yes | Yes | Yes | 4 | 4 | 100.0% | 0.0000 | 0.0000 | 0.104 | 312.3 | OK |
| `03_trimesh_capsule` | basic:capsule | 2304 | Yes | Yes | Yes | 3 | 3 | 100.0% | 0.0000 | 0.0000 | 0.160 | 313.5 | OK |
| `04_hex_prism` | basic:hex_prism | 20 | Yes | Yes | Yes | 8 | 8 | 100.0% | 0.0000 | 0.0000 | 0.031 | 312.0 | OK |
| `05_chamfered_filleted_box` | cad:chamfer_fillet_box | 764 | Yes | Yes | Yes | 18 | 18 | 100.0% | 0.0000 | 0.0000 | 0.614 | 316.5 | OK |
| `11_sphere_plane_combo` | basic:sphere_plane_combo | 3034 | Yes | Yes | Yes | 8 | 8 | 100.0% | 0.0000 | 0.0000 | 0.170 | 329.5 | OK |
| `12_multibody_assembly` | topo:multibody_3 | 3880 | Yes | Yes | Yes | 10 | 10 | 100.0% | 0.0000 | 0.0000 | 0.095 | 329.5 | OK |
| `13_plate_with_holes` | cad:plate_with_holes | 692 | Yes | Yes | Yes | 8 | 8 | 100.0% | 0.0000 | 0.0000 | 0.146 | 329.5 | OK |
| `14_frustum_cone` | basic:frustum_cone | 762 | Yes | Yes | Yes | 3 | 3 | 100.0% | 0.0000 | 0.0000 | 0.090 | 329.5 | OK |
| `16_cylinder_plain` | basic:cylinder | 332 | Yes | Yes | Yes | 3 | 3 | 100.0% | 0.0000 | 0.0000 | 0.062 | 329.5 | OK |
| `17_sphere_plain` | basic:sphere | 3714 | Yes | Yes | Yes | 1 | 1 | 100.0% | 0.0000 | 0.0000 | 0.075 | 329.5 | OK |
| `18_hemisphere` | basic:hemisphere | 2113 | Yes | Yes | Yes | 2 | 2 | 100.0% | 0.0000 | 0.0000 | 0.090 | 329.5 | OK |
| `19_square_pyramid` | basic:pyramid | 6 | Yes | Yes | Yes | 5 | 5 | 100.0% | 0.0000 | 0.0000 | 0.019 | 329.5 | OK |
| `20_thin_wall_box` | basic:thin_wall_box | 28 | Yes | Yes | Yes | 11 | 11 | 100.0% | 0.0000 | 0.0000 | 0.037 | 329.5 | OK |
| `22_counterbore_plate` | cad:counterbore_plate | 1364 | Yes | Yes | Yes | 12 | 12 | 100.0% | 0.0000 | 0.0000 | 0.203 | 329.5 | OK |
| `23_hole_array_plate` | cad:hole_array_plate | 2052 | Yes | Yes | Yes | 12 | 12 | 100.0% | 0.0000 | 0.0000 | 0.289 | 329.5 | OK |
| `24_slotted_block` | cad:slotted_block | 28 | Yes | Yes | Yes | 11 | 11 | 100.0% | 0.0000 | 0.0000 | 0.037 | 329.5 | OK |
| `25_bossed_block` | cad:bossed_block | 364 | Yes | Yes | Yes | 13 | 13 | 100.0% | 0.0000 | 0.0000 | 0.129 | 329.5 | OK |
| `26_stepped_shaft` | cad:stepped_shaft | 1004 | Yes | Yes | Yes | 7 | 7 | 100.0% | 0.0000 | 0.0000 | 0.120 | 329.5 | OK |
| `27_flange_bolt_circle` | cad:flange | 3048 | Yes | Yes | Yes | 12 | 12 | 100.0% | 0.0000 | 0.0000 | 0.313 | 329.5 | OK |
| `28_u_bracket` | cad:u_bracket | 708 | Yes | Yes | Yes | 12 | 12 | 100.0% | 0.0000 | 0.0000 | 0.167 | 329.5 | OK |
| `29_l_bracket` | cad:l_bracket | 28 | Yes | Yes | Yes | 8 | 8 | 100.0% | 0.0000 | 0.0000 | 0.035 | 329.5 | OK |
| `30_spur_gear_approx` | cad:spur_gear | 556 | Yes | Yes | Yes | 63 | 63 | 100.0% | 0.0000 | 0.0000 | 0.213 | 329.5 | OK |
| `31_three_way_tee` | cad:three_way_tee | 768 | Yes | Yes | Yes | 5 | 5 | 100.0% | 0.0000 | 0.0000 | 0.174 | 329.5 | OK |
| `32_three_intersecting_cyls` | cad:three_cyls | 1640 | Yes | Yes | Yes | 12 | 12 | 100.0% | 0.0000 | 0.0000 | 0.756 | 329.5 | OK |
| `35_hollow_internal_cavity` | topo:internal_cavity | 24 | Yes | Yes | Yes | 12 | 12 | 100.0% | 0.0000 | 0.0000 | 0.040 | 336.2 | OK |
| `36_high_genus_block` | topo:high_genus | 1668 | Yes | Yes | Yes | 12 | 12 | 100.0% | 0.0000 | 0.0000 | 1.593 | 336.2 | OK |
| `37_open_missing_faces` | topo:open_mesh | 10 | Yes | Yes | Yes | 6 | 6 | 100.0% | 0.0000 | 0.0000 | 0.024 | 336.2 | OK |
| `38_non_manifold_edge` | topo:non_manifold | 24 | Yes | Yes | Yes | 12 | 12 | 100.0% | 0.0000 | 0.0000 | 0.039 | 336.2 | OK |
| `39_degenerate_dup_verts` | topo:degenerate | 16 | Yes | Yes | Yes | 6 | 6 | 100.0% | 0.0000 | 0.0000 | 0.024 | 336.2 | OK |
| `40_ultra_thin_wall` | topo:ultra_thin_wall | 36 | Yes | Yes | Yes | 10 | 10 | 100.0% | 0.0000 | 0.0000 | 0.042 | 336.2 | OK |
| `43_non_ascii_path` | topo:non_ascii_path | 332 | Yes | Yes | Yes | 3 | 3 | 100.0% | 0.0000 | 0.0000 | 0.059 | 395.3 | OK |
| `44_unit_3mf_inch` | topo:3mf_inch | 12 | Yes | Yes | Yes | 6 | 6 | 100.0% | 0.0000 | 0.0000 | 0.023 | 395.3 | OK |
| `45_unit_obj_mm` | topo:obj_mm | 192 | Yes | Yes | Yes | 3 | 3 | 100.0% | 0.0000 | 0.0000 | 0.032 | 395.3 | OK |


## v3.11.0 优化前后实测对比（Linux 云端沙箱同机基线）

- 基线：48/48 成功（48 Solid），平均解析面覆盖率 **92.0%**，总耗时 **13.274s**（云端 Linux 实测）。
- 优化后：48/48 成功（48 Solid），平均解析面覆盖率 **92.0%**，总耗时 **13.931s**（CI 门禁 `[GATE-PASS] no regressions detected`）。
- 精度关键修复：`46_wavy_ripple_pad` 的 `brep_rms_mm` 从 **0.09969 mm → 0.02003 mm (-80.0%)**，`brep_max_mm` 从 **1.51087 mm → 0.08014 mm (-94.7%)**。
- 已知限制与工程取舍：
  - `15_organic_noise_sphere` 未替换为单球面：实测全局球面拟合 RMS 为 **1.4063 mm**（归一化 0.0761，max 4.1482 mm），而 `48_smooth_organic_blob` 为 RMS **1.6836 mm**（max 3.2794 mm，法向点积均值 0.9661 vs 0.9691），无法在不引入 10× 精度退化的前提下安全区分，故保留 25 片 B-Spline（RMS 0.13393 mm）。
  - `47_twisted_bar` 尝试加密放样截面（7→11、n_out 40→56、tol 0.05→0.01）后耗时增至 1.580s 且 RMS 仅降至 0.088mm，故回退为原参数并保留向量化去重。
  - `36_high_genus_block` 的 189 次 `BRepExtrema_DistShapeShape` 耗时约 0.54s，因降低解析面 `use_fast_kdtree` 阈值会引起 `05`/`12`/`27`/`32` 四个模型的 `brep_rms_mm` 产生 0.005–0.026mm 的离散弦差导致 CI 门禁失败，故保留 `n_faces > 18` 精确评估阈值。
  - `07_elbow_90deg` 在 Linux 下实测 `brep_rms_mm=0.0072 / max=0.02065`，未复现 Windows 报告中的 2.59mm 局部离群点。

## Round-2 Optimization Notes (`v3.11.0`, Linux Sandbox Verified)

- **`46_wavy_ripple_pad` CSV refresh**: `docs/benchmarks_extended.csv` row 46 updated from pre-KDTree-fix `0.09973 / 1.51087 mm` to verified post-fix `0.02003 / 0.08014 mm` (RMS **-79.9%**, max **-94.7%**).
- **Organic multi-patch B-Spline efficiency (`15_organic_noise_sphere`, `48_smooth_organic_blob`)**:
  - Reduced closed-sculpture initial Lloyd k-means patch count (`_partition_organic_region` in `organic_surface.py`: `[12, 30]` → `[10, 22]`, producing **17** faces instead of **25** on both 15 and 48).
  - Used `BRepGProp.SurfaceProperties_s(f, gp_props, 1e-2)` for coarse face-area sanity checks inside `_heal_and_validate_face` (5–9× faster with `< 0.005%` area difference).
  - Cached `(volume_mm3, brep_valid)` on promoted solids inside `brep_builder._run_sewing_pass` to eliminate redundant `VolumeProperties_s` and `BRepCheck_Analyzer` calls on the unchanged single-solid output.
- **Before vs. After (Linux Sandbox, 48 models)**:

| Model | Before (Faces / RMS / Max / Time) | After (Faces / RMS / Max / Time) | Delta |
|---|---|---|---|
| `15_organic_noise_sphere` | 25 / 0.13393 / 0.41870 / 0.791 s | **17 / 0.12894 / 0.36548 / 0.609 s** | **-23.0% time, -3.7% RMS, -12.7% max** |
| `48_smooth_organic_blob` | 25 / 0.11134 / 0.31104 / 0.774 s | **17 / 0.10414 / 0.28106 / 0.581 s** | **-24.9% time, -6.5% RMS, -9.6% max** |
| `46_wavy_ripple_pad` | 6 / 0.02003 / 0.08014 / 0.796 s | **6 / 0.02003 / 0.08014 / 0.675 s** | **-15.2% time** |
| `47_twisted_bar` | 3 / 0.09411 / 0.25412 / 1.127 s | **3 / 0.09411 / 0.25412 / 0.964 s** | **-14.5% time** |
| `36_high_genus_block` | 12 / 0.00000 / 0.00000 / 1.005 s | **12 / 0.00000 / 0.00000 / 0.875 s** | **-12.9% time** |
| `42_dense_mesh_60k` | 10 / 0.00869 / 0.02781 / 0.579 s | **10 / 0.00869 / 0.02781 / 0.514 s** | **-11.2% time** |
| **Total (48 models)** | **14.042 s (48/48 Solid, 92.0%)** | **12.882 s (48/48 Solid, 92.0%)** | **-1.160 s (-8.3%)** |

- **Investigations & intentional non-switches**:
  - **KDTree vs. exact `BRepExtrema_DistShapeShape` (`n_faces < 8`)**: On `46_wavy_ripple_pad`, true `BRepExtrema` yields `0.00137 / 0.00647 mm` while KDTree (`lin_defl=0.0319`) yields `0.02096 / 0.07151 mm` (+1005% max diff dominated by tessellation sagitta). On `07_elbow_90deg`, exact strict yields `0.00562 / 0.02071 mm` vs. KDTree `0.01173 / 0.02856 mm` (+37.9%). Lowering `use_fast_kdtree` to `n_faces >= 12` was also reverted after introducing `0.056 mm` max deviation on `05_chamfered_filleted_box` and `0.031 mm` on `27_flange_bolt_circle`.
  - **`07_elbow_90deg` cross-platform discrepancy**: Linux (`OCP 8.0.1.1`) reproduces `0.00720 / 0.02065 mm` (strict exact `0.00562 / 0.02071 mm`), with all 3 faces valid (`GeomAbs_Plane`, `GeomAbs_Torus` full `U/V=[0, 2π]`, `GeomAbs_Plane`) and every vertex within `0.02071 mm` of the torus face. Windows CSV (`0.18631 / 2.59415 mm`) did not reproduce on Linux.
  - **`41_noisy_spiked_cylinder` optional spike removal**: Added `PipelineConfig.enable_spike_removal: bool = False` (enabled in `noisy_scan` preset only; default benchmark behavior unchanged) and a normal-projection MAD supplement in `remove_outlier_spikes` for anisotropic meshes. The 3 injected spikes on model 41 lie directly on the 90° top/bottom cylinder rims (`ext_coherence=0.638–0.704 < 0.80`), so they remain intentionally protected by the sharp-edge/corner guard.

## Deviation Evaluation Optimization (v4.1.0, vs. `5c647a0` Baseline — Linux Cloud)

Measured with `python scripts/run_extended_benchmark.py` on the same Linux environment before and after adding closed-form analytic distance (`mesh2step/geometry/analytic_distance.py`) and strictly deterministic, non-under-reporting two-stage hybrid refinement (`fast_brep_deviation_kdtree(..., refine_tail=True, refine_top_k=8)` with zero wall-clock cutoffs). Repeated runs produce **0 diffs** across all 48 models and all non-timing columns; both `ci_benchmark_gate.py` and `--check-max` pass with zero regressions (`48/48` succeeded, `48/48` solid, `92.0%` mean analytic coverage).

| Model / Summary | Before (`5c647a0`) | After (Deterministic) | Delta |
|---|---:|---:|---:|
| **48-Model Total Elapsed** | 11.793 s | **10.770 s** | **-8.7% (-1.023 s)** |
| `36_high_genus_block` (elapsed) | 0.836 s | **0.378 s** | **-54.8%** (RMS 0.0 / Max 0.0) |
| `05_chamfered_filleted_box` (elapsed) | 0.581 s | **0.455 s** | **-21.7%** (RMS 0.0 / Max 0.0) |
| `27_flange_bolt_circle` (elapsed) | 0.244 s | **0.159 s** | **-34.8%** (RMS 0.0 / Max 0.0) |
| `32_three_intersecting_cyls` (elapsed) | 0.445 s | **0.396 s** | **-11.0%** (RMS 0.0 / Max 0.0) |
| `46_wavy_ripple_pad` (RMS / Max) | 0.02003 / 0.08014 mm (0.538 s) | **0.00342 / 0.02224 mm** (0.546 s) | **-82.9% RMS / -72.2% Max** |
| `15_organic_noise_sphere` (RMS / Max) | 0.09670 / 0.32685 mm (0.567 s) | **0.04223 / 0.24417 mm** (0.584 s) | **-56.3% RMS / -25.3% Max** (zero under-report) |
| `08_helical_pipe` (RMS / Max) | 0.03897 / 0.12657 mm (0.442 s) | **0.01839 / 0.04853 mm** (0.426 s) | **-52.8% RMS / -61.7% Max** |
| `06_torus` (RMS / Max) | 0.01750 / 0.22424 mm (0.435 s) | **0.0 / 0.0 mm** (0.369 s) | **-100% sagitta** |
| `10_revolved_vase` (RMS / Max) | 0.01879 / 0.19222 mm (0.387 s) | **0.00050 / 0.00807 mm** (0.295 s) | **-97.3% RMS / -95.8% Max** |
| `21_revolved_shaft` (RMS / Max) | 0.01577 / 0.21610 mm (0.372 s) | **0.00015 / 0.00029 mm** (0.362 s) | **-99.0% RMS / -99.9% Max** |
| `33_coil_spring` (RMS / Max) | 0.02612 / 0.08223 mm (0.718 s) | **0.02096 / 0.05469 mm** (0.686 s) | **-19.8% RMS / -33.5% Max** |
| `47_twisted_bar` (RMS / Max) | 0.06604 / 0.18932 mm (0.431 s) | **0.03723 / 0.07784 mm** (0.457 s) | **-43.6% RMS / -58.9% Max** |
| `48_smooth_organic_blob` (RMS / Max) | 0.08023 / 0.26328 mm (0.531 s) | **0.01816 / 0.10067 mm** (0.571 s) | **-77.4% RMS / -61.8% Max** |
| `42_dense_mesh_60k` (RMS / Max) | 0.00866 / 0.02781 mm (0.467 s) | **0.00017 / 0.00037 mm** (0.534 s) | **-98.0% RMS / -98.7% Max** |
