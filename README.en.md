<h1 align="center">Mesh2STEP</h1>

<p align="center"><b>Reconstruct STEP B-Reps from STL and other triangle meshes for CAD reuse and reverse engineering: recover analytic surfaces where possible, reduce triangulated fragments and work offline.</b></p>

<p align="center"><a href="./README.md">简体中文</a> · <a href="./README.en.md">English</a></p>

<p align="center">
  <a href="https://github.com/zly258/mesh2step/releases/latest"><img src="https://img.shields.io/badge/Download-Windows%20x64-176c82?style=for-the-badge&logo=windows" alt="Download for Windows x64"></a>
  <a href="https://github.com/zly258/mesh2step/releases/latest"><img src="https://img.shields.io/github/v/release/zly258/mesh2step?style=for-the-badge&color=326476&label=Release" alt="Latest Release"></a>
  <a href="./LICENSE"><img src="https://img.shields.io/badge/License-GPL--3.0-60717f?style=for-the-badge" alt="GPL-3.0 License"></a>
</p>

<p align="center"><a href="./docs/images/mesh2step-social-preview-en.png"><img src="./docs/images/mesh2step-social-preview-en.png" width="820" alt="Engineering-scale piping rack: actual STL mesh to STEP B-Rep assembly"></a></p>

Have an STL or OBJ model that your CAD software treats as thousands of triangles? Mesh2STEP reconstructs usable **STEP B-Rep geometry** from mesh files so you can measure, inspect and work with the resulting geometry in CAD. It runs on your computer, with no cloud upload required for conversion.

**STL · OBJ · PLY · OFF · GLB/GLTF · 3MF · FBX → STEP (AP214 by default; AP203/AP242 optional).**

## What you can do

- Reconstruct planes, cylinders, cones, spheres and tori instead of exporting every triangle as a separate planar face.
- Rebuild mechanical features, curved shapes and multi-body geometry.
- Preview and inspect geometry with a 3D viewport, sections, deviation heatmaps and QA reports.
- Convert a file or a folder using the desktop application or CLI.
- Process models locally, without a paid subscription or account.

Mesh2STEP reconstructs B-Rep geometry; it does **not** recover the original CAD feature tree, dimensions or constraints. Accuracy and watertightness depend on input mesh quality and geometry complexity.

## Get started in 3 steps

1. [Download the latest Windows portable 7z release](https://github.com/zly258/mesh2step/releases/latest) (Windows 10/11 x64).
2. Extract the archive and launch `Mesh2STEP.exe`.
3. Open your mesh, reconstruct it, inspect the result and export STEP.

Try [complex mechanical STL and reconstructed STEP samples (ZIP)](https://raw.githubusercontent.com/zly258/mesh2step/main/docs/showcase/complex/mechanical-samples.zip) or the [111-solid piping rack (ZIP)](https://raw.githubusercontent.com/zly258/mesh2step/main/docs/showcase/complex/piping-rack-sample.zip).

## Real before-and-after results

<p align="center"><a href="./docs/images/mesh2step-benchmark-gallery-en.jpg"><img src="./docs/images/mesh2step-benchmark-gallery-en.jpg" width="740" alt="Complex engineering examples: actual STL input and reconstructed STEP readback"></a></p>

Five selected synthetic engineering cases preserve the original solid count and pass STEP readback validity checks. The piping rack reconstructs **78,584 triangles into 480 B-Rep faces, retaining 111/111 solids**; the drive train retains **51/51 solids**. Tested on unmodified v4.1.0 source, Linux / OCP 8. The gallery comes from actual STL inputs and STEP outputs. Nine other complex cases with incomplete reconstruction are documented; controlled synthetic tests do not guarantee success on arbitrary scan meshes.

[Complex-case results, downloads and reproduction](./docs/showcase/complex/README.md) · [48-model benchmark methodology](./docs/MODEL_TESTING.md)

**Real engineering validation:** a CAD-derived STL of the NIST scanner assembly was reconstructed from 116,742 source triangles into 98 native CAD faces, with all five original components retained as valid closed solids and zero free edges. Independent STEP readback measured a maximum bidirectional sampled deviation of 0.01026 mm (grade B). Each source occurrence is verified in its original position; reference-only faceted outputs and failures are reported separately.

<p align="center"><a href="./docs/VALIDATION_REPORT.md"><img src="./docs/validation/images/nist_scanner_stl_recovered_0046.jpg" width="740" alt="NIST real scanner assembly, original triangle mesh and actual STEP readback"></a></p>

Additional real public-CAD benchmarks: NIST spectrometer rear plate, 9,204 triangles → 60 native CAD faces (A); derived two-object NIST screwdriver FBX, 36,088 triangles → 90 native faces, both original components independently verified as closed solids (A); the same tool as STL, 11,124 triangles → 66 native faces, both closed (A).

New real-model benchmarks: a dense NIST bellows CAD-derived STL (407,440 triangles) reconstructs to 35 native CAD faces, one closed solid, zero free edges and 0.00201 mm maximum sampled deviation (A). A FreeCAD Library PVC tee now yields a closed 32-face solid (A); a CAD-derived FBX of the community miniature vacuum pump retains all seven independent source parts and 226 native faces (A).

Recovered real failed cases: a PVC 90-degree elbow (90,390 triangles → 22 native faces), a stamped DN15 flange (73,766 → 19), and a pneumatic piston rod (2,802 → 17) are independently verified grade-A closed solids with zero free edges and invalid faces. At that stage the complete pneumatic assembly was grade C; it was subsequently recovered as described below.

Further recovered real engineering cases: a four-object pneumatic FBX (13,786 triangles → 92 native CAD faces, A), a 500 L tank (37,356 → 30, A), and an MGN15 linear guide (33,804 → 132, B, with the verified inward cavity shell retained). All pass independent STEP readback. The complete 670,830-triangle HVAC sample previously timed out at 300 s. Its 277,742-triangle independent duct body now reconstructs through the production CLI into **15 native CAD faces (8 B-splines, 7 planes)**, one valid closed solid, zero free edges and 0.00959 mm maximum bidirectional sampled deviation (grade B). The complete three-body assembly is not yet counted as successful.

[Real conversion validation report and source data](./docs/VALIDATION_REPORT.md)


## Run from source and alternative downloads

```bash
conda create -n mesh2step python=3.12 -y
conda activate mesh2step
pip install -r requirements.txt

python -m mesh2step ui                              # launch desktop workbench
python -m mesh2step convert input.stl output.stp    # single file
python -m mesh2step batch ./stl_dir ./stp_out       # batch folder
```

**Requirements**: Python 3.10–3.12; core dependencies `cadquery-ocp`, `trimesh`, `numpy`, `scipy`; the GUI also needs `PySide6` and `vtk`. The new showcase was tested with OCP 8; see [compatibility notes](./docs/showcase/README.md).

**Downloads**: [GitHub Releases](https://github.com/zly258/mesh2step/releases/latest) (primary) | [Baidu Netdisk (code `dnwm`)](https://pan.baidu.com/s/1iJSH0z4QNAA484NPdoNZqA?pwd=dnwm) | [Gitee mirror](https://gitee.com/zhangly258/mesh2step)

## Highlights

| Capability | Engineering value |
|---|---|
| Analytic primitive fitting & global regularization | Detects planes, cylinders, cones, spheres, tori and ruled/revolved/extruded/swept features, with orthogonal/coaxial/equal-radius regularization (RMS rollback protection). |
| Complex industrial feature reconstruction | Intersecting-cylinder boolean reconstruction (tees / oblique intersections), helical/elbow pipe sweeps via `MakePipeShell`, and assembly instance deduplication (265-part assembly, 69.1% reuse). |
| Organic multi-patch NURBS fallback | Normal-consistent 6D segmentation + shared C² boundary seams + boundary-weighted MLS bicubic NURBS fitting attempts to reconstruct smooth patches and sew them into a solid. |
| Isolated sandbox process | OCCT runs in a subprocess: native crashes on malformed/self-intersecting meshes are isolated; timeout and cancellation supported. |
| Native desktop workbench | System-native Qt controls, VTK 3D viewport, live sectioning, STEP deviation heatmap, free-edge highlight and self-contained HTML QC report. |
| Concurrent batch conversion | Input/output folder pickers, recursive scanning, resume, 1–4 isolated worker processes and `batch_report.json`. |
| Lightweight Windows packaging | Trimmed VTK modules and dependency pruning; `package.ps1` builds a portable `Mesh2STEP.exe` and `.7z` package. |

## Architecture

```mermaid
flowchart TB
    Input["STL / OBJ / meshes"]
    Entry["Desktop UI / CLI"]
    Worker["Isolated safe worker"]
    Fit["Segmentation and surface fitting"]
    BRep["OCCT B-Rep reconstruction"]
    Output["STEP and comparison report"]
    Entry --> Worker
    Input --> Worker
    Worker --> Fit
    Fit --> BRep
    BRep --> Output
```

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

[View sponsors and acknowledgments](./docs/SPONSORS.md)

<p align="center">
  <img src="./docs/images/alipay_qr.png" width="150" alt="Scan with Alipay to sponsor">
</p>
<p align="center"><b>Scan with Alipay to sponsor</b> | <a href="https://ifdian.net/order/create?user_id=3db8e630e6dc11f1b37452540025c377">Sponsor via Afdian</a> | <a href="https://ifdian.net/a/zhangly1403">Creator page</a></p>

- **Feedback**: [zhangly1403@qq.com](mailto:zhangly1403@qq.com) | [GitHub Issues](https://github.com/zly258/mesh2step/issues)
- **Startup notice rules**: The sponsor prompt appears on first launch and at most once every 7 days. The "Don't show sponsor prompt again" checkbox only hides sponsor prompts; update notices still appear. Re-enable prompts or check manually in the About window. Only the GitHub Release API is requested; no telemetry.

## License

Licensed under [GNU General Public License v3.0 (GPL-3.0)](./LICENSE).

Copyright (c) 2026 zhangly1403 · [zhangly1403@qq.com](mailto:zhangly1403@qq.com)
