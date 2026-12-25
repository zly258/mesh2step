<h1 align="center">Mesh2STEP</h1>

<p align="center">Offline triangle mesh (STL / OBJ / PLY / OFF / GLB / GLTF / 3MF / FBX) to editable STEP AP214 (<code>.stp</code>) reverse-engineering desktop workbench and geometry engine.</p>

<p align="center">
  <a href="./README.md">简体中文</a> | <a href="./README.en.md">English</a>
</p>

<p align="center">
  <a href="https://github.com/zly258/mesh2step/releases/latest"><img src="https://img.shields.io/github/v/release/zly258/mesh2step?style=flat-square&color=F59E0B&label=Release" alt="Latest Release"></a>
  <img src="https://img.shields.io/badge/Python-3.10%20--%203.12-3776AB?style=flat-square" alt="Python 3.10-3.12">
  <img src="https://img.shields.io/badge/OCCT-cadquery--ocp%207.x%20%7C%208.x-3776AB?style=flat-square" alt="OpenCASCADE">
  <img src="https://img.shields.io/badge/GUI-PySide6%20%2B%20VTK%20GPU-4F46E5?style=flat-square" alt="PySide6 + VTK">
  <img src="https://img.shields.io/badge/Platform-Windows%2010%2F11%20x64-4B5563?style=flat-square" alt="Windows 10/11 x64">
  <a href="./LICENSE"><img src="https://img.shields.io/badge/License-GPL--3.0-22C55E?style=flat-square" alt="License: GPL-3.0"></a>
</p>

**Mesh2STEP** is a fully offline mesh-to-CAD solid reconstruction tool built on the exact **OpenCASCADE (OCP)** B-Rep kernel and a **VTK** hardware-accelerated viewport. It converts triangle meshes into **STEP AP214 (`.stp`)** parametric solids that can be edited and measured directly in SolidWorks, Inventor, AutoCAD, UG/NX, Creo, CATIA and FreeCAD, covering mechanical parts, large assemblies and organic free-form models.

## Highlights

| Capability | Engineering value |
|---|---|
| Analytic primitive fitting & global regularization | Detects planes, cylinders, cones, spheres, tori and ruled/revolved/extruded/swept features, with orthogonal/coaxial/equal-radius regularization (RMS rollback protection). |
| Complex industrial feature reconstruction | Intersecting-cylinder boolean reconstruction (tees / oblique intersections), helical/elbow pipe sweeps via `MakePipeShell`, and assembly instance deduplication (265-part assembly, 69.1% reuse). |
| Organic multi-patch NURBS fallback | Normal-consistent 6D segmentation + shared C² boundary seams + boundary-weighted MLS bicubic NURBS fitting turns thousands of triangles into smooth patches sewn into a closed solid. |
| Isolated sandbox process | OCCT runs in a subprocess: native crashes on malformed/self-intersecting meshes never take down the UI; timeout and cancellation supported. |
| Native desktop workbench | System-native Qt controls, VTK 3D viewport, live sectioning, STEP deviation heatmap, free-edge highlight and self-contained HTML QC report. |
| Concurrent batch conversion | Input/output folder pickers, recursive scanning, resume, 1–4 isolated worker processes and `batch_report.json`. |
| Lightweight Windows packaging | Trimmed VTK modules and dependency pruning; `package.ps1` builds a portable `Mesh2STEP.exe` and `.7z` package. |

## Architecture

```mermaid
flowchart TB
    subgraph App["Mesh2STEP Desktop & CLI (Python 3.10-3.12)"]
        A["PySide6 Native GUI + VTK GPU Viewport"]
        B["CLI: python -m mesh2step"]
    end
    W["safe_worker.py<br/>subprocess isolation"]
    subgraph Pipeline["Pipeline & Session"]
        C["io/<br/>mesh_loader · step_loader"]
        D["geometry/<br/>segmentation · fitting · regularize"]
        E["export/<br/>xde_step_writer · compare_report"]
    end
    subgraph Reconstructors["OpenCASCADE B-Rep Reconstructors"]
        F["analytic primitives"]
        G["intersecting cylinders"]
        H["helical pipe & revolved"]
        I["organic_surface (Multi-Patch NURBS)"]
        J["mesh_instancer → solid_assembler (Sewing)"]
    end
    A --> W
    B --> W
    W --> C
    C --> D
    D --> F
    D --> G
    D --> H
    D --> I
    F --> J
    G --> J
    H --> J
    I --> J
    J --> E
```

## Quick Install

**Option 1: Windows portable package (recommended)**

Download `Mesh2STEP_v<version>_win64.7z` from [GitHub Releases](https://github.com/zly258/mesh2step/releases/latest), extract and run `Mesh2STEP.exe` (no Python required).

**Option 2: From source**

```bash
conda create -n mesh2step python=3.12 -y
conda activate mesh2step
pip install -r requirements.txt

python -m mesh2step                                 # launch desktop workbench
python -m mesh2step convert input.stl output.stp    # single file
python -m mesh2step batch ./stl_dir ./stp_out       # batch folder
```

**Requirements**: Python 3.10–3.12; core dependencies `cadquery-ocp`, `PySide6`, `vtk`, `trimesh`, `numpy`, `scipy` (fully offline).

**Downloads**: [GitHub Releases](https://github.com/zly258/mesh2step/releases/latest) (primary) | [Baidu Netdisk (code `dnwm`)](https://pan.baidu.com/s/1iJSH0z4QNAA484NPdoNZqA?pwd=dnwm) | [Gitee mirror](https://gitee.com/zhangly1403/mesh2step)

## Packaging & Release

```powershell
.\package.ps1          # full package: dist\Mesh2STEP\Mesh2STEP.exe and .7z
.\package.ps1 -Fast    # fast incremental package
```

Each GitHub Release keeps exactly one `.7z` asset (`Mesh2STEP_v<version>_win64.7z`). See [docs/RELEASE_PROCESS.md](./docs/RELEASE_PROCESS.md) for the full release checklist.

## Documentation

| Topic | Content | Link |
|---|---|---|
| Architecture | Six-layer architecture and end-to-end data flow | [docs/ARCHITECTURE.en.md](./docs/ARCHITECTURE.en.md) / [中文](./docs/ARCHITECTURE.md) |
| Algorithms | Full pipeline mathematics, data structures, fallbacks and performance | [docs/ALGORITHMS.md](./docs/ALGORITHMS.md) |
| Model testing | 48-model test matrix, metrics, reproduction and gates | [docs/MODEL_TESTING.md](./docs/MODEL_TESTING.md) |
| Benchmarks | Per-model parse rate, BRep deviation, timing and root-cause fixes | [docs/benchmarks.md](./docs/benchmarks.md) |
| Release process | Release asset governance and checklist | [docs/RELEASE_PROCESS.md](./docs/RELEASE_PROCESS.md) |
| Changelog | Algorithm upgrades, UI and packaging changes per version | [CHANGELOG.md](./CHANGELOG.md) |
| Extension guide | Adding reconstructors and exporters | [docs/DEVELOPER_EXTENSION_GUIDE.md](./docs/DEVELOPER_EXTENSION_GUIDE.md) |
| Contributing | Branching, commit style and test requirements | [CONTRIBUTING.md](./CONTRIBUTING.md) |

## Sponsor

If this tool is useful, consider sponsoring the author to support ongoing maintenance. **Completely voluntary; no features are locked.**

<p align="center">
  <img src="./docs/images/alipay_qr.png" width="150" alt="Scan with Alipay to sponsor">
</p>
<p align="center"><b>Scan with Alipay to sponsor</b> | <a href="https://ifdian.net/order/create?user_id=3db8e630e6dc11f1b37452540025c377">Sponsor via Afdian</a> | <a href="https://ifdian.net/a/zhangly1403">Creator page</a></p>

- **Feedback**: [zhangly1403@qq.com](mailto:zhangly1403@qq.com) | [GitHub Issues](https://github.com/zly258/mesh2step/issues)
- **Startup notice rules**: The sponsor prompt appears on first launch and at most once every 7 days. The "Don't show sponsor prompt again" checkbox only hides sponsor prompts; update notices still appear. Re-enable prompts or check manually in the About window. Only the GitHub Release API is requested; no telemetry.

## License

Licensed under [GNU General Public License v3.0 (GPL-3.0)](./LICENSE).

Copyright (c) 2026 zhangly1403 · [zhangly1403@qq.com](mailto:zhangly1403@qq.com)
