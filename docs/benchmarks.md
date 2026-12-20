# Mesh2STEP Extended 15-Model CLI Benchmark

Reproducible end-to-end CLI benchmark (`python -m mesh2step convert <in.stl> <out.step> --json`) covering 15 deterministic STL models (3 `trimesh` built-in primitives + 12 procedural CAD / multi-body / organic shapes). Every generated STEP file is read back via OCCT `STEPControl_Reader` and inspected face-by-face with `BRepAdaptor_Surface` to verify face count and analytic surface coverage (`Plane`, `Cylinder`, `Cone`, `Sphere`, `Torus`).

## How to Reproduce

```bash
python -m scripts.run_extended_benchmark --out-dir benchmark_extended_out --sort-worst
# or
python scripts/run_extended_benchmark.py --out-dir benchmark_extended_out --sort-worst
```

Machine-readable CSV output is archived alongside this report at `docs/benchmarks_extended.csv`.

## Worst Cases Identified & Root-Cause Fixes

From the baseline run (sorted worst-first by validity/error/analytic coverage), three concrete weaknesses were identified and fixed in `mesh2step/`:

1. **`03_trimesh_capsule` (0.0% analytic, 26 BSpline faces, 0.20485 mm RMS / 0.99806 mm Max)**
   - **Root Cause**: The cylinder-to-hemisphere junction is C1-smooth (no sharp dihedral edge), so segmentation merged the entire capsule into 1 curved region. `_try_split_coaxial_bands` in `mesh2step/geometry/complex_topology.py` only handled constant-tilt cylinder+cone bands and rejected continuously varying hemisphere normals.
   - **Fix**: Added `_try_split_cylinder_and_caps()` in `mesh2step/geometry/complex_topology.py` (invoked inside `split_compound_curved_regions` under the existing strict analytic RMS gate) to separate the cylindrical barrel (`|n · axis| < 0.04`) from smooth dome/cap components.
   - **Result**: Reconstructs as 3 exact analytic faces (1 cylinder + 2 hemispheres), 100.0% analytic, 0.00000 mm BRep RMS/Max, 3.2x faster (`0.516 s -> 0.160 s`).

2. **`12_multibody_assembly` (`is_solid=False`: 2 Solids + 1 stranded free face)**
   - **Root Cause**: `_build_solid_from_regions` in `mesh2step/reconstructors/brep_builder.py` only had a direct-solid fast path for single-region closed spheres/tori when `len(active_regions) == 1`. In a multi-body mesh containing a closed sphere/torus (`len(boundary_loops) == 0`), its single `TopoDS_Face` was passed to `BRepBuilderAPI_Sewing`, which leaves single-face closed surfaces in `free_faces` instead of promoting them to a `TopoDS_Solid`.
   - **Fix**: Directly construct `BRepPrimAPI_MakeSphere` / `BRepPrimAPI_MakeTorus` solids for standalone closed sphere/torus regions (`len(boundary_loops) == 0`) in `_build_solid_from_regions` and merge them into `solids`.
   - **Result**: All 3 disjoint bodies (box, cylinder, sphere) now solidify cleanly (`3 Solids, 0 open shells, 0 free faces`, `is_solid=True`, 100.0% analytic).

3. **`15_organic_noise_sphere` (highest BRep error: 0.22416 mm RMS / 0.62028 mm Max)**
   - **Root Cause**: `_fit_patch_bspline_face` in `mesh2step/reconstructors/organic_surface.py` used a coarse `8x8`–`10x10` UV grid (leaving only ~`5x5` interior points after 24% padding on each side) and a loose `0.0024 * diag` BSpline approximation tolerance (~0.16 mm on a 65 mm diagonal shape).
   - **Fix**: Upgraded the MLS UV grid to `11x11`–`13x13` and tightened BSpline approximation tolerance to `0.0010 * diag` (`0.0006 * diag` on retry).
   - **Result**: BRep RMS reduced by 37.3% (`0.22416 -> 0.14065 mm`) and Max error reduced by 34.6% (`0.62028 -> 0.40543 mm`) while preserving `is_solid=True` and sub-second runtime (`0.573 s`).

## Before vs. After Comparison (Worst 3 Cases)

| Model | Metric | Before Fix | After Fix | Delta |
|---|---|---:|---:|---:|
| `03_trimesh_capsule` | Solid | True | True | Preserved |
| `03_trimesh_capsule` | STEP Faces | 26 | 3 | -23 |
| `03_trimesh_capsule` | Analytic % | 0.0% | 100.0% | +100.0% |
| `03_trimesh_capsule` | BRep RMS (mm) | 0.20485 | 0.00000 | -0.20485 |
| `03_trimesh_capsule` | BRep Max (mm) | 0.99806 | 0.00000 | -0.99806 |
| `03_trimesh_capsule` | Elapsed (s) | 0.516 | 0.160 | -0.356 |
| `12_multibody_assembly` | Solid | False | True | Fixed |
| `12_multibody_assembly` | STEP Faces | 10 | 10 | +0 |
| `12_multibody_assembly` | Analytic % | 100.0% | 100.0% | +0.0% |
| `12_multibody_assembly` | BRep RMS (mm) | 0.00000 | 0.00000 | +0.00000 |
| `12_multibody_assembly` | BRep Max (mm) | 0.00000 | 0.00000 | +0.00000 |
| `12_multibody_assembly` | Elapsed (s) | 0.125 | 0.099 | -0.026 |
| `15_organic_noise_sphere` | Solid | True | True | Preserved |
| `15_organic_noise_sphere` | STEP Faces | 25 | 25 | +0 |
| `15_organic_noise_sphere` | Analytic % | 0.0% | 0.0% | +0.0% |
| `15_organic_noise_sphere` | BRep RMS (mm) | 0.22416 | 0.14065 | -0.08351 |
| `15_organic_noise_sphere` | BRep Max (mm) | 0.62028 | 0.40543 | -0.21485 |
| `15_organic_noise_sphere` | Elapsed (s) | 0.382 | 0.573 | +0.191 |

## Post-Fix Full Results (Sorted Worst-First by Error / Analytic Rate)

| Model | Category | Input Tris | STEP Read | Valid | Solid | STEP Faces | Analytic Faces | Analytic % | BRep RMS (mm) | BRep Max (mm) | Time (s) |
|---|---|---:|:---:|:---:|:---:|---:|---:|---:|---:|---:|---:|
| `15_organic_noise_sphere` | procedural:organic_noise_sphere | 1280 | Yes | Yes | Yes | 25 | 0 | 0.0% | 0.14065 | 0.40543 | 0.573 |
| `06_torus` | procedural:torus | 14112 | Yes | Yes | Yes | 1 | 1 | 100.0% | 0.02350 | 0.14075 | 0.227 |
| `08_helical_pipe` | procedural:helical_pipe | 5760 | Yes | Yes | Yes | 3 | 2 | 66.7% | 0.01385 | 0.04971 | 4.449 |
| `07_elbow_90deg` | procedural:elbow_90deg | 3692 | Yes | Yes | Yes | 3 | 3 | 100.0% | 0.00590 | 0.02018 | 0.151 |
| `09_intersecting_cylinders` | procedural:intersecting_cylinders | 1178 | Yes | Yes | Yes | 7 | 7 | 100.0% | 0.00160 | 0.00250 | 0.272 |
| `10_revolved_vase` | procedural:revolved_vase | 3456 | Yes | Yes | Yes | 3 | 2 | 66.7% | 0.00018 | 0.00054 | 0.360 |
| `01_trimesh_box` | trimesh:box | 12 | Yes | Yes | Yes | 6 | 6 | 100.0% | 0.00000 | 0.00000 | 0.022 |
| `02_trimesh_annulus` | trimesh:annulus | 512 | Yes | Yes | Yes | 4 | 4 | 100.0% | 0.00000 | 0.00000 | 0.101 |
| `03_trimesh_capsule` | trimesh:capsule | 2304 | Yes | Yes | Yes | 3 | 3 | 100.0% | 0.00000 | 0.00000 | 0.160 |
| `04_hex_prism` | procedural:hex_prism | 20 | Yes | Yes | Yes | 8 | 8 | 100.0% | 0.00000 | 0.00000 | 0.032 |
| `05_chamfered_filleted_box` | procedural:chamfer_fillet_box | 764 | Yes | Yes | Yes | 18 | 18 | 100.0% | 0.00000 | 0.00000 | 0.610 |
| `11_sphere_plane_combo` | procedural:sphere_plane_combo | 3034 | Yes | Yes | Yes | 8 | 8 | 100.0% | 0.00000 | 0.00000 | 0.167 |
| `12_multibody_assembly` | procedural:multibody_assembly | 3880 | Yes | Yes | Yes | 10 | 10 | 100.0% | 0.00000 | 0.00000 | 0.099 |
| `13_plate_with_holes` | procedural:plate_with_holes | 692 | Yes | Yes | Yes | 8 | 8 | 100.0% | 0.00000 | 0.00000 | 0.150 |
| `14_frustum_cone` | procedural:frustum_cone | 762 | Yes | Yes | Yes | 3 | 3 | 100.0% | 0.00000 | 0.00000 | 0.087 |

## Baseline Results (Pre-Fix, Sorted Worst-First)

| Model | Category | Input Tris | STEP Read | Valid | Solid | STEP Faces | Analytic Faces | Analytic % | BRep RMS (mm) | BRep Max (mm) | Time (s) |
|---|---|---:|:---:|:---:|:---:|---:|---:|---:|---:|---:|---:|
| `15_organic_noise_sphere` | procedural:organic_noise_sphere | 1280 | Yes | Yes | Yes | 25 | 0 | 0.0% | 0.22416 | 0.62028 | 0.382 |
| `03_trimesh_capsule` | trimesh:capsule | 2304 | Yes | Yes | Yes | 26 | 0 | 0.0% | 0.20485 | 0.99806 | 0.516 |
| `06_torus` | procedural:torus | 14112 | Yes | Yes | Yes | 1 | 1 | 100.0% | 0.02350 | 0.14075 | 0.250 |
| `08_helical_pipe` | procedural:helical_pipe | 5760 | Yes | Yes | Yes | 3 | 2 | 66.7% | 0.01385 | 0.04971 | 4.273 |
| `07_elbow_90deg` | procedural:elbow_90deg | 3692 | Yes | Yes | Yes | 3 | 3 | 100.0% | 0.00590 | 0.02018 | 0.153 |
| `09_intersecting_cylinders` | procedural:intersecting_cylinders | 1178 | Yes | Yes | Yes | 7 | 7 | 100.0% | 0.00160 | 0.00250 | 0.308 |
| `10_revolved_vase` | procedural:revolved_vase | 3456 | Yes | Yes | Yes | 3 | 2 | 66.7% | 0.00018 | 0.00054 | 0.356 |
| `01_trimesh_box` | trimesh:box | 12 | Yes | Yes | Yes | 6 | 6 | 100.0% | 0.00000 | 0.00000 | 0.022 |
| `02_trimesh_annulus` | trimesh:annulus | 512 | Yes | Yes | Yes | 4 | 4 | 100.0% | 0.00000 | 0.00000 | 0.108 |
| `04_hex_prism` | procedural:hex_prism | 20 | Yes | Yes | Yes | 8 | 8 | 100.0% | 0.00000 | 0.00000 | 0.032 |
| `05_chamfered_filleted_box` | procedural:chamfer_fillet_box | 764 | Yes | Yes | Yes | 18 | 18 | 100.0% | 0.00000 | 0.00000 | 0.612 |
| `11_sphere_plane_combo` | procedural:sphere_plane_combo | 3034 | Yes | Yes | Yes | 8 | 8 | 100.0% | 0.00000 | 0.00000 | 0.164 |
| `12_multibody_assembly` | procedural:multibody_assembly | 3880 | Yes | Yes | No | 10 | 10 | 100.0% | 0.00000 | 0.00000 | 0.125 |
| `13_plate_with_holes` | procedural:plate_with_holes | 692 | Yes | Yes | Yes | 8 | 8 | 100.0% | 0.00000 | 0.00000 | 0.161 |
| `14_frustum_cone` | procedural:frustum_cone | 762 | Yes | Yes | Yes | 3 | 3 | 100.0% | 0.00000 | 0.00000 | 0.088 |
