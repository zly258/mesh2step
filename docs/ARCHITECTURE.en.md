# Mesh2STEP Architecture

## 1. Positioning

Mesh2STEP is an **offline triangle-mesh to STEP AP214** reverse-engineering engine and desktop workbench for machined parts, piping components and industrial assemblies. It reconstructs `STL / OBJ / PLY / OFF / GLB / GLTF / 3MF / FBX` meshes into parametric B-Rep solids that can be edited directly in Autodesk Inventor, SolidWorks, FreeCAD and similar CAD systems.

## 2. Six-Layer Architecture

| Layer | Package | Responsibilities |
| :--- | :--- | :--- |
| **Core foundation** | `mesh2step/core/` | `PipelineConfig` / `MeshData` / `FaceRegion` / `PrimitiveFit` contracts, `cadquery-ocp` (OCP) wrapper (`occ_compat.py`), presets (`presets.py`), reconstruction context and telemetry. |
| **Mesh IO & preprocessing** | `mesh2step/io/` | `trimesh` + native binary/ASCII FBX parsing (`fbx_loader.py`), duplicate-vertex merging, degenerate-face removal, deterministic boundary-hole filling, spike removal and feature-preserving normal denoising (`denoising.py`). |
| **Segmentation & fitting** | `mesh2step/geometry/` | Feature-edge constrained region growing + O(M) fragment merging (`segmentation.py`), area-weighted plane/sphere/cylinder/cone/torus fitting and coplanar merging (`fitting.py`), global parallel/orthogonal/coaxial/coplanar regularization (`regularization.py`), tangent splitting and ellipse/intersection edges (`complex_topology.py`). |
| **B-Rep reconstruction** | `mesh2step/reconstructors/` | Analytic faces (`analytic_faces.py`), loft/sweep/ruled/extrude features (`feature_surfaces.py`), revolved bodies and torus elbows (`revolved.py` / `torus_elbow.py`), crash-safe fillet handling (`fillet_handler.py`), free-form fallback (`freeform.py`), multi-level sewing (`brep_builder.py`) and multi-body splitting (`multi_body.py`). |
| **Export & QA** | `mesh2step/export/` | B-Rep topology cleanup, editable face splitting, single-solid / split-body / XDE colored STEP export (`step_exporter.py` / `xde_step_writer.py`), self-contained HTML deviation report (`qa_report.py`). |
| **AI & interaction** | `mesh2step/ui/`, `pipeline.py`, `session.py`, `safe_worker.py`, `cli.py` | Geometric feature segmentation inference, CLI, Qt Fusion + VTK GPU/CPU dual viewport workbench and three-level process-isolated worker. |

## 3. End-to-End Data Flow

```text
STL / OBJ / PLY / OFF / GLB / GLTF / 3MF / FBX
  │
  ▼  [io.mesh_loader] load, remove degenerate faces, fill holes, unify normals, optional denoise, detect sharp edges
MeshData
  │
  ▼  [geometry.segmentation] feature-edge region growing + tangent splitting
FaceRegion[] + RAG
  │
  ▼  [geometry.fitting] 5 analytic primitive families + normal consistency filtering + coplanar merge
PrimitiveFit{}
  │
  ▼  [geometry.regularization] global parallel / orthogonal / coaxial / coplanar constraints
Regularized PrimitiveFit{}
  │
  ▼  [reconstructors.brep_builder] vertex projection refinement → fillet peel/restore / analytic / feature / freeform faces → multi-level sewing and BRepCheck
TopoDS_Shape (Solid / Shell / Compound)
  │
  ▼  [export.step_exporter / xde_step_writer] topology cleanup + single_solid / split_bodies / editable_regions
STEP AP214 (.stp) + optional HTML QA report
```

## 4. Three-Tier Process Isolation (`safe_worker.py`)

OpenCASCADE's C++ kernel can raise native exceptions (e.g. Windows `0xC0000005` access violation or Linux `SIGSEGV`) on pathological meshes (self-intersections, zero-area edges, very thin spikes) that Python `try/except` cannot catch. Mesh2STEP isolates all OCCT reconstruction and STEP export in a child process with automatic degradation:

1. **Tier 1 (`normal`)**: full analytic primitives + engineering features + safe fillet restore + free-form reconstruction.
2. **Tier 2 (`safe`)**: disables `GeomPlate` free-form and fillet peeling; keeps trusted analytic faces + exact triangle B-Rep fallback.
3. **Tier 3 (`ultra_safe`)**: skips sewing and complex topology; builds a crash-free planar triangle B-Rep compound and exports STEP.
