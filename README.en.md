<h1 align="center">Mesh2STEP</h1>

<p align="center"><b>Turn STL, OBJ and FBX meshes into CAD-ready STEP B-Reps, not just another collection of triangles.</b></p>
<p align="center">Free and open source · Offline · Mechanical parts and industrial assemblies · Windows desktop and CLI</p>

<p align="center"><a href="./README.md">简体中文</a> · <a href="./README.en.md">English</a> · <a href="./docs/VALIDATION_REPORT.en.md"><b>Real-model validation report</b></a></p>

<p align="center">
  <a href="https://github.com/zly258/mesh2step/releases/latest"><img src="https://img.shields.io/badge/Download-Windows%20x64-176c82?style=for-the-badge&logo=windows" alt="Download for Windows x64"></a>
  <a href="https://github.com/zly258/mesh2step/releases/latest"><img src="https://img.shields.io/github/v/release/zly258/mesh2step?style=for-the-badge&color=326476&label=Release" alt="Latest Release"></a>
  <a href="./LICENSE"><img src="https://img.shields.io/badge/License-GPL--3.0-60717f?style=for-the-badge" alt="GPL-3.0 License"></a>
</p>

<p align="center"><a href="./docs/VALIDATION_REPORT.en.md#phase-31"><img src="./docs/images/mesh2step-social-preview-en.png" width="820" alt="Mesh2STEP poster: actual source mesh and independently reloaded STEP"></a></p>
<p align="center"><b>Actual conversion showcase: measured engineering parts, dense surfaces and multi-body assemblies.</b></p>

Have a scan, equipment mesh or legacy STL that is hard to reuse in CAD? Mesh2STEP uses Open CASCADE (OCP) to reconstruct surfaces and solids, then independently reads back the exported STEP to check the actual result. It is not simply a triangle-to-planar-face exporter.

**STL · OBJ · PLY · OFF · GLB/GLTF · 3MF · FBX → STEP (AP214 / AP203 / AP242)**

## Why try it?

- **Mechanical reverse engineering:** recover analytic surfaces, mechanical features, complex curves and multi-body geometry to reduce mesh fragmentation.
- **Large and multi-body models:** use measured closed components, FBX object hierarchy and instance placement, reconstructing components where supported by the source.
- **Surface-first recovery:** analytic surfaces, measured source-supported NURBS, then explicitly classified reference facets. Reference geometry is not presented as successful recovery.
- **Inspectable results:** 3D preview, sections, deviation heatmaps, free edges and independent STEP QA reports.
- **Free, offline and batch-friendly:** no model upload or subscription; folder conversion, isolated workers, timeout and cancellation.

## Actual conversion results

**[Complete validation report: sources, actual comparisons, failures and reproduction →](./docs/VALIDATION_REPORT.en.md)**

| Representative real engineering source | Source triangles → STEP faces | Independent acceptance |
|---|---:|---|
| [NIST complex machined block](./docs/VALIDATION_REPORT.en.md#phase-31) | 62,738 → 344 | B · closed solid, no reference facets |
| NIST scanner assembly | 116,742 → 98 | B · 5/5 solids |
| Original FESTO occurrences (4 prototypes) | 36,924 → 444 | B · 12/12 solids |
| [FESTO valve bodies](./docs/VALIDATION_REPORT.en.md#phase-30) | 10,246 → 204 (example) | Seven B; eighth valve remains C (see report) |
| Large three-part HVAC assembly | 670,830 → 2,225 | C · reference only, not full recovery |

<p align="center"><a href="./docs/VALIDATION_REPORT.en.md#phase-27"><img src="./docs/validation/images/phase27_festo_body04.jpg" width="820" alt="FESTO valve body: actual mesh, STEP and recovered CAD surfaces"></a></p>
<p align="center">FESTO valve body: 10,786 source triangles → 201 CAD faces, including 137 curved surfaces (green).</p>

<p align="center"><a href="./docs/VALIDATION_REPORT.en.md"><img src="./docs/validation/images/nist_scanner_stl_recovered_0046.jpg" width="820" alt="NIST scanner multi-body assembly, actual source mesh and independently reloaded STEP"></a></p>
<p align="center">Multi-body assembly: component closure, original placement and geometry are checked separately.</p>

The report covers public engineering CAD-derived meshes, original industrial robot STL files, FBX and large models. **A/B** meet specified acceptance gates; **C/F are not successes**. Sampled bidirectional deviations are not a continuous full-surface error bound. These are main-branch development and regression results; published Windows packages may not yet include the latest algorithms.

**[Latest fixed 20-case real validation](./docs/VALIDATION_REPORT.en.md#final-verification):** 7 A, 11 B, 2 C; 406 tests passed. This is a fixed regression set, not a universal success rate.

### Failures, reference-only results and limitations

Not every mesh can be recovered as a usable CAD solid. These actual non-successful cases remain in the published report alongside successful conversions.

| Real test source | Actual result | Cause or limitation |
|---|---|---|
| [Yaskawa GP8 wrist](./docs/VALIDATION_REPORT.en.md#phase-30) (636 triangles) | C · 415 CAD faces | 405 exact source reference triangles; insufficient sampling for full surface recovery |
| [ABB IRB6640 Link 3](./docs/VALIDATION_REPORT.en.md) (46,175 triangles) | F · historical stress test, about 180 s | No independently validated STEP; [source-only view](./docs/validation/images/abb_irb6640_link_3.jpg) |
| [GP50 Link 1](./docs/VALIDATION_REPORT.en.md#phase-28) (14,614 triangles) | C · 11 reference shells, zero solids | Ambiguous nested, intersecting and signed source shells; material solids must not be inferred |

An earlier run of the NIST machined block was F (zero solids, 5,826 free edges); measured-source reconstruction and independent acceptance later reached B. [Historical failure](./docs/VALIDATION_REPORT.en.md#phase-29) / [actual recovery](./docs/VALIDATION_REPORT.en.md#phase-31). Earlier results remain visible after fixes.

Missing geometry, sparse facets, scan noise, self-intersections and complex assemblies affect recovery. **C is reference geometry, not a manufacturing-grade solid; F means acceptance failed.** Large inputs may hit resource or time limits. Verify dimensions, holes, cavities, fillets and topology in CAD before engineering use; selected examples are not a universal success rate.

## Get started in 3 steps

1. [Download the portable Windows release](https://github.com/zly258/mesh2step/releases/latest) (Windows 10/11 x64).
2. Extract the `.7z` archive and launch `Mesh2STEP.exe`.
3. Open mesh → reconstruct → inspect solids and deviations → export STEP.

**No model of your own?** Try [complex mechanical samples (STL + STEP)](https://raw.githubusercontent.com/zly258/mesh2step/main/docs/showcase/complex/mechanical-samples.zip) or [111-solid piping rack](https://raw.githubusercontent.com/zly258/mesh2step/main/docs/showcase/complex/piping-rack-sample.zip) locally; [more controlled engineering examples](./docs/showcase/complex/README.md).

> Mesh2STEP reconstructs B-Rep geometry, not the original CAD feature history, driving dimensions or constraints. Accuracy and closure depend on source mesh quality and geometry complexity.

## Run from source and alternative downloads

```bash
conda create -n mesh2step python=3.12 -y
conda activate mesh2step
pip install -r requirements.txt

python -m mesh2step ui                              # launch desktop workbench
python -m mesh2step convert input.stl output.stp    # single file
python -m mesh2step batch ./stl_dir -o ./stp_out       # batch folder
```

**Requirements**: Python 3.10–3.12; core dependencies `cadquery-ocp`, `trimesh`, `numpy`, `scipy`; the GUI also needs `PySide6` and `vtk`. The new showcase was tested with OCP 8; see [compatibility notes](./docs/showcase/README.md).

**Downloads**: [GitHub Releases](https://github.com/zly258/mesh2step/releases/latest) (primary) | [Baidu Netdisk (code `dnwm`)](https://pan.baidu.com/s/1iJSH0z4QNAA484NPdoNZqA?pwd=dnwm) | [Gitee mirror](https://gitee.com/zhangly258/mesh2step)

## Highlights

| Capability | Engineering value |
|---|---|
| Analytic primitive fitting & global regularization | Detects planes, cylinders, cones, spheres, tori and ruled/revolved/extruded/swept features, with orthogonal/coaxial/equal-radius regularization (RMS rollback protection). |
| Complex industrial feature reconstruction | Intersecting-cylinder boolean reconstruction (tees / oblique intersections), helical/elbow pipe sweeps via `MakePipeShell`, and assembly instance deduplication (preserves measured source instance placement). |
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
| Model testing | Model test matrix, metrics, reproduction and gates | [docs/MODEL_TESTING.md](./docs/MODEL_TESTING.md) |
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
