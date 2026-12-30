# Mesh2STEP real-model validation report

[简体中文](VALIDATION_REPORT.md)

> **Final validation results.** This report presents verified production results, actual model comparisons, performance evidence and outstanding limitations. Inputs are public licensed mesh files or meshes derived from public CAD; no source mesh or converted STEP file is distributed here.

<a id="final-verification"></a>

## Validation summary

| Validation | Result |
|---|---|
| Fixed real-model set | 20 cases: 7 A, 11 B, 2 C, 0 F |
| Independent A/B STEP acceptance | 18/20 |
| Independent repeat readback of saved STEP files | 20/20 topology matches |
| Automated tests | 406 passed, 1 skipped, 0 failed (71 modules) |
| Verified algorithm | [Verified main commit](https://github.com/zly258/mesh2step/commit/cc404f0d1a7d47a72a57bf822d99fee12257d51e) |

This is the measured result of a fixed regression set, **not a universal success rate**. Passing automated tests does not mean every model was successfully reverse-engineered. Released Windows binaries may not contain the latest main algorithm; installer/release certification was not performed here.

## Acceptance criteria

| Grade | Meaning |
|---|---|
| A | Analytic reconstruction, valid closed solids passing independent STEP acceptance |
| B | Mixed-surface reconstruction, valid closed solids passing independent STEP acceptance |
| C | Reference only, containing source facets or incompletely recovered shells; not a success |
| F | Failed acceptance or no verifiable output; not a success |

A/B requires a valid actual STEP readback with closed solids, free-edge/invalid-face checks, volume, bounding box and source coverage. Combined error is the maximum bidirectional sampled deviation plus B-Rep tessellation deflection and the source-conformance bound; the acceptance gate for this set is ≤0.05 mm. It is not a continuous full-surface error bound. Reference results do not become A/B merely because they close or have small sampled error.

## Final real-model results

All rows are final production metrics from the same fixed regression set. Triangle counts are normalized input counts; FBX sums actual component inputs. A dash means an unrecorded reference-facet count, not zero. Comparison images are actual independent STEP readbacks; some reuse earlier recorded images of the same source and equivalent results, while table metrics are from the final run.

<a id="valves"></a>

### Valves

| Model (source) | Triangles | CAD faces | Solids | Free edges/invalid faces | Grade | Ref. facets | Combined error mm | Time s | Evidence |
|---|---:|---:|---:|---:|---|---:|---:|---:|---|
| [FESTO valve body 01](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Manifolds/FESTO/VALVULA%205-2%20VIAS%20PNEUMATICA%20SIMPLES%20SOLENOIDE.STEP) | 19,616 | 178 | 1 | 0/0 | **B** | 0 | 0.019505 | 173.06 | [Comparison](validation/images/phase23_body01_native.jpg) |
| [FESTO valve body 02](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Manifolds/FESTO/VALVULA%205-2%20VIAS%20PNEUMATICA%20SIMPLES%20SOLENOIDE.STEP) | 4,846 | 134 | 1 | 0/0 | **B** | 0 | 0.035334 | 112.97 | [Comparison](validation/images/phase20_festo_body02.jpg) |
| [FESTO valve body 03](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Manifolds/FESTO/VALVULA%205-2%20VIAS%20PNEUMATICA%20SIMPLES%20SOLENOIDE.STEP) | 24,032 | 246 | 1 | 0/0 | **C** | 38 | 0.041252 | 188.10 | [Comparison](validation/images/phase29_festo_body03.jpg) |
| [FESTO valve body 04](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Manifolds/FESTO/VALVULA%205-2%20VIAS%20PNEUMATICA%20SIMPLES%20SOLENOIDE.STEP) | 10,794 | 201 | 1 | 0/0 | **B** | 0 | 0.038756 | 210.15 | [Comparison](validation/images/phase27_festo_body04.jpg) |
| [FESTO valve body 05](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Manifolds/FESTO/VALVULA%205-2%20VIAS%20PNEUMATICA%20SIMPLES%20SOLENOIDE.STEP) | 31,150 | 264 | 1 | 0/0 | **B** | 0 | 0.019358 | 175.52 | [Comparison](validation/images/phase19_festo_body05.jpg) |
| [FESTO valve body 06](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Manifolds/FESTO/VALVULA%205-2%20VIAS%20PNEUMATICA%20SIMPLES%20SOLENOIDE.STEP) | 11,728 | 173 | 1 | 0/0 | **B** | 0 | 0.039562 | 234.71 | [Comparison](validation/images/phase29_festo_body06.jpg) |
| [FESTO valve body 07](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Manifolds/FESTO/VALVULA%205-2%20VIAS%20PNEUMATICA%20SIMPLES%20SOLENOIDE.STEP) | 10,254 | 204 | 1 | 0/0 | **B** | 0 | 0.044070 | 173.43 | [Comparison](validation/images/phase30_festo_body07.jpg) |
| [FESTO valve body 09](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Manifolds/FESTO/VALVULA%205-2%20VIAS%20PNEUMATICA%20SIMPLES%20SOLENOIDE.STEP) | 17,394 | 214 | 1 | 0/0 | **B** | 0 | 0.019442 | 72.38 | [Comparison](validation/images/phase19_festo_body09.jpg) |

Seven of eight valve bodies reach B; body 03 remains C. The actual body 04 comparison shows source mesh, STEP readback and curved surface distribution.

<p align="center"><img src="validation/images/phase27_festo_body04.jpg" width="820" alt="FESTO body 04: actual source mesh and STEP readback (201 CAD faces)"></p>
<p align="center">FESTO body 04: actual source mesh and STEP readback (201 CAD faces)</p>


<a id="mechanical"></a>

### Mechanical components and piping

| Model (source) | Triangles | CAD faces | Solids | Free edges/invalid faces | Grade | Ref. facets | Combined error mm | Time s | Evidence |
|---|---:|---:|---:|---:|---|---:|---:|---:|---|
| [DN15 flange](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Pipes%20and%20tubes/DN15_Stamped_Flange.step) | 73,766 | 19 | 1 | 0/0 | **A** | — | 0.047479 | 23.54 | [Comparison](validation/images/phase7_dn15_flange.jpg) |
| [PVC DN32 elbow](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Pipes%20and%20tubes/PVC%2090d%20Elbow%2032mm.step) | 90,390 | 22 | 1 | 0/0 | **A** | — | 0.026516 | 13.01 | [Comparison](validation/images/phase7_pvc_elbow.jpg) |
| [500 L tank](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Pipes%20and%20tubes/Water%20tank%20500L%20flat.step) | 37,356 | 30 | 1 | 0/0 | **A** | — | 0.018672 | 19.90 | [Comparison](validation/images/phase8_tank500l_native.jpg) |
| [Linear slide](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Mechanical%20Parts/Bearings/linear_bearings/LinearSlide-MGN15x-Block.step) | 33,804 | 132 | 1 | 0/0 | **B** | — | 0.013423 | 31.47 | [Comparison](validation/images/phase8_linear_slide_native.jpg) |
| [NIST spectrometer flange](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/spectrometer/flange_pt201_11.hh.sat.stp) | 9,924 | 77 | 1 | 0/0 | **B** | 0 | 0.020587 | 51.96 | [Comparison](validation/images/phase29_flange_pt201_11.jpg) |
| [NIST machined block](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/spectrometer/main_blocka_new.hh.sat.stp) | 62,738 | 344 | 1 | 0/0 | **B** | 0 | 0.017135 | 223.10 | [Comparison](validation/images/phase31_main_blocka_new.jpg) |
| [ABB IRB52 wrist](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb52_support/meshes/irb52/visual/link_6.stl) | 1,752 | 105 | 1 | 0/0 | **A** | — | 0.044654 | 60.30 | [Comparison](validation/images/abb_irb52_wrist.jpg) |
| [Yaskawa GP12 wrist](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp12_support/meshes/visual/gp12_link_6_t.stl) | 1,124 | 14 | 1 | 0/0 | **A** | — | 0.049760 | 4.57 | [Comparison](validation/images/motoman_gp12_wrist.jpg) |
| [Yaskawa GP8 wrist](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp8_support/meshes/visual/gp8_link_6_t.stl) | 636 | 415 | 1 | 0/0 | **C** | 405 | 0.018636 | 52.97 | [Comparison](validation/images/phase12_gp8.jpg) |

<a id="nist"></a>

NIST machined block: 62,738 triangles recovered to 344 CAD faces (98 planes, 198 cylinders, 27 tori and 21 B-splines); one closed solid, zero free edges, zero invalid faces and zero source reference facets.

<p align="center"><img src="validation/images/phase31_main_blocka_new.jpg" width="820" alt="NIST machined block: real mesh and final independent STEP readback"></p>
<p align="center">NIST machined block: real mesh and final independent STEP readback</p>


<p align="center"><img src="validation/images/phase7_pvc_elbow.jpg" width="820" alt="PVC DN32 elbow: 90,390 input triangles, 22 CAD faces"></p>
<p align="center">PVC DN32 elbow: 90,390 input triangles, 22 CAD faces</p>


<a id="assemblies"></a>

### Multi-body assemblies

| Model (source) | Triangles | CAD faces | Solids | Free edges/invalid faces | Grade | Ref. facets | Combined error mm | Time s | Evidence |
|---|---:|---:|---:|---:|---|---:|---:|---:|---|
| [Pneumatic assembly (FBX)](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Cylinders/PM-25-100-CYLINDER.STEP) | 13,786 | 92 | 4 | 0/0 | **A** | — | 0.018765 | 24.49 | [Comparison](validation/images/phase8_pneumatic_fbx_native.jpg) |
| [Gearmotor assembly (FBX)](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electrical%20Parts/Motors/DC%20motor/Yellow_gearmotor/L_shape/Yellow_gearmotor_L.step) | 11,974 | 122 | 6 | 0/0 | **A** | — | 0.014980 | 92.33 | [Comparison](validation/images/phase7_gearmotor_fbx.jpg) |
| [FESTO nine-part assembly (FBX)](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Manifolds/FESTO/VALVULA%205-2%20VIAS%20PNEUMATICA%20SIMPLES%20SOLENOIDE.STEP) | 28,104 | 366 | 9 | 0/0 | **B** | — | 0.019689 | 41.72 | [Actual data](validation/phase_0212_results.json) |

FBX uses the original object hierarchy and instance transforms; individual components are verified rather than duplicating geometry to inflate counts.

<p align="center"><img src="validation/images/phase8_pneumatic_fbx_native.jpg" width="820" alt="Pneumatic assembly (FBX): 4/4 valid closed solids"></p>
<p align="center">Pneumatic assembly (FBX): 4/4 valid closed solids</p>


<p align="center"><img src="validation/images/phase7_gearmotor_fbx.jpg" width="820" alt="Gearmotor assembly (FBX): 6/6 valid closed solids"></p>
<p align="center">Gearmotor assembly (FBX): 6/6 valid closed solids</p>


<a id="additional-benchmarks"></a>

## Additional real cases and large-model stress tests

The following are last verified measurements of other representative models. **They were not rerun in the final 20-case set** and are not included in the 18/20 count. The full historical test corpus and evidence remain in the report archive.

| Model (source) | Triangles | CAD faces | Solids | Grade | Note | Evidence |
|---|---:|---:|---:|---|---|---|
| [NIST scanner assembly](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/scanner-2/scanner-all.hh.sat.stp) | 116,742 | 98 | 5 | **B** | 5/5 solids | [Comparison](validation/images/nist_scanner_stl_recovered_0046.jpg) |
| [FESTO 12 actual occurrences](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Manifolds/FESTO/VALVULA%205-2%20VIAS%20PNEUMATICA%20SIMPLES%20SOLENOIDE.STEP) | 36,924 | 444 | 12 | **B** | 4 real prototypes | [Comparison](validation/images/phase11_festo_instances.jpg) |
| [HVAC three-part assembly](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/HVAC/Ducts/Rectangular/Conections/Radius_elbow_transition.step) | 670,830 | 2225 | 3 | **C** | Reference-only, incomplete surface recovery | [Comparison](validation/images/phase10_hvac_full_production.jpg) |
| [Yaskawa GP180 base](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp180_support/meshes/gp180_120/visual/base_link.stl) | 13,228 | 8904 | 1 | **C** | Many source facets retained | [Comparison](validation/images/phase22_gp180_base_native.jpg) |
| [ABB IRB6640 Link 5](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb6600_support/meshes/irb6640/visual/link_5.stl) | 26,238 | 20504 | 0 | **C** | 3 reference shells | [Comparison](validation/images/phase28_abb6640_link5_candidate.jpg) |
| [Yaskawa GP12 Link 1](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp12_support/meshes/visual/gp12_link_1_s.stl) | 18,064 | 15991 | 0 | **C** | 8 reference shells | [Comparison](validation/images/phase28_gp12_link1_candidate.jpg) |
| [Yaskawa GP8 Link 4](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp8_support/meshes/visual/gp8_link_4_r.stl) | 15,132 | 11898 | 1 | **C** | Reference-only | [Comparison](validation/images/phase28_gp8_link4_baseline.jpg) |
| [Yaskawa GP50 Link 1](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp50_support/meshes/gp50/visual/link_1_s.stl) | 14,614 | 14609 | 0 | **C** | 11 reference shells | [Comparison](validation/images/phase28_gp50_link1_candidate.jpg) |
| [ABB IRB6640 Link 3](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb6600_support/meshes/irb6640/visual/link_3.stl) | 46,175 | — | — | **F** | About 180 s, no accepted STEP | [Source mesh only](validation/images/abb_irb6640_link_3.jpg) |

<p align="center"><img src="validation/images/nist_scanner_stl_recovered_0046.jpg" width="820" alt="NIST scanner assembly: actual mesh and STEP readback with 5/5 solids"></p>
<p align="center">NIST scanner assembly: actual mesh and STEP readback with 5/5 solids</p>


## Performance

Each row reports observed conversion time. A same-machine sequential comparison of the GP180 base measured 279.84 s → **156.44 s** (44.1% saved), with initial reconstruction 162.11 s → 32.66 s; the 8,904 CAD faces, single solid and reference grade C remain unchanged. This is one controlled comparison, not a general acceleration claim. [Complete timing evidence](validation/phase_0174_results.json).

<a id="limitations"></a>

## Failures and limitations

- FESTO body 03: grade C, 38 exact source reference facets (about 0.02191% of surface area); closed but not a complete reverse reconstruction.
- Yaskawa GP8 wrist: grade C, 405 exact source reference facets; sparse mesh does not uniquely identify original CAD.
- HVAC, GP180 and the large robot reference shells above are incomplete reconstructions, not engineering-solid successes; ABB IRB6640 Link 3 failed acceptance.
- Missing mesh geometry, self-intersection, noise, coarse sampling and unknown assembly relationships affect recovery. Complex inputs may hit time or memory guards. Original feature history, design parameters and manufacturing accuracy are not guaranteed.

## Data provenance, licenses and reproducibility

- FreeCAD Library community CAD-derived inputs: CC BY 3.0 ([license](https://creativecommons.org/licenses/by/3.0/)). FESTO: berserkdesign; PVC elbow: Javier Castellanos; DN15 flange: Tarzanete; pneumatic assembly: cevdetdal; gearmotor: OpenScout part uploaded by Charles Fox, original designer unlisted; 500 L tank: Yorik van Havre; linear slide: k2-mirror; HVAC: Francisco-Rosa. Community assets do not certify manufacturer dimensions.
- NIST Engineering Design Models: public engineering CAD under its [source terms](https://github.com/usnistgov/engineering-design-models/blob/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/LICENSE.md).
- ROS-Industrial original ABB STL (Apache-2.0) and Yaskawa Motoman STL (BSD-3-Clause); source metres normalized to millimetres. Source revisions are pinned in the table links.
- For CAD-derived inputs, original CAD creates the mesh only; reverse reconstruction receives the mesh, not original CAD. Post-hoc CAD comparisons, license evidence and SHA-256 hashes are retained in structured records and the archive.

Verification files: [Fixed 20-case production results](validation/phase_0212_results.json) · [Final 20 STEP readbacks and SHA-256](validation/final_archive_readback.json) · [Archived full case index, images and development validation](https://github.com/zly258/mesh2step/blob/a9cd88fb4c641d15aa7d7f72e7d70fe76fe01733/docs/VALIDATION_REPORT.en.md). The archive preserves the full record without repeating the development chronology in this report.
