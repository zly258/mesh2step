# Real-model conversion validation report

[Chinese](VALIDATION_REPORT.md)

> **Development validation, not release certification.** Every verified STEP comparison comes from an actual independent readback. Where a result was not generated or retained, only the source mesh is shown. No mesh or STEP model files are distributed with this report.

**Initial historical baseline:** [main e355255](https://github.com/zly258/mesh2step/commit/e35525509389c7801b031d2c0eae62eb855bf8ef)

**Latest:** [Measured micro-surfaces and dense source recovery (Phase 31)](#phase-31) · [All seven real valve bodies reach grade B (Phase 30)](#phase-30) · [Phase 29](#phase-29) · [Machine-readable results](validation/phase_0212_results.json)

Historical initial scope: 58 source/test records, including density variants, one collected source without a verified result, and one isolated industrial NURBS patch; 42 actual comparison images and 16 source-only images. The 30 core records comprised 6 A, 2 B and 22 C; the initial 44 modules passed (a single concurrent timing failure passed unchanged in isolation). FBX separation passed 45 modules and 11 parser-specific tests. CAD-derived mesh files are not original manufacturer mesh releases.

| Grade | Meaning |
|---|---|
| A | Independently verified analytic closed solid |
| B | Independently verified mixed-surface closed solid |
| C | Reference only (facets or open shells may remain); not a success |
| F | Failed |

<a id="final-verification"></a>

## Closing validation: fixed real-model regression set

Published algorithm baseline [cc404f0](https://github.com/zly258/mesh2step/commit/cc404f0d1a7d47a72a57bf822d99fee12257d51e). This fixed set of 20 cases was run through the actual CLI; it is not the entire historical corpus or a universal success rate. **7 A, 11 B, 2 C, 0 F; 18 passed independent A/B STEP acceptance. Seven of eight FESTO valve bodies reached B; one remains C.** All 71 modules: 406 passed, one skipped, zero failed.

[Complete machine-readable run](validation/phase_0212_results.json); sources, licenses and actual mesh/readback comparisons are retained in the chronological sections (older figures correspond to their original phases). Input triangle counts are normalized counts; FBX uses the sum of actual component inputs. A dash denotes unrecorded reference-facet count, not zero. Combined error sums the maximum bidirectional sampled deviation, B-Rep tessellation deflection and source-conformance bound; it is not a continuous full-surface error guarantee. Times are observed in this run, not hardware-independent performance claims.

| Model | Input triangles | CAD faces | Solids | Free edges/invalid faces | Grade | Source reference facets | Combined error (mm) | Time (s) |
|---|---:|---:|---:|---:|---|---:|---:|---:|
| FESTO valve body 01 | 19,616 | 178 | 1 | 0/0 | B | 0 | 0.019505 | 173.06 |
| FESTO valve body 02 | 4,846 | 134 | 1 | 0/0 | B | 0 | 0.035334 | 112.97 |
| FESTO valve body 04 | 10,794 | 201 | 1 | 0/0 | B | 0 | 0.038756 | 210.15 |
| FESTO valve body 05 | 31,150 | 264 | 1 | 0/0 | B | 0 | 0.019358 | 175.52 |
| FESTO valve body 06 | 11,728 | 173 | 1 | 0/0 | B | 0 | 0.039562 | 234.71 |
| FESTO valve body 07 | 10,254 | 204 | 1 | 0/0 | B | 0 | 0.044070 | 173.43 |
| FESTO valve body 09 | 17,394 | 214 | 1 | 0/0 | B | 0 | 0.019442 | 72.38 |
| DN15 flange | 73,766 | 19 | 1 | 0/0 | A | — | 0.047479 | 23.54 |
| PVC DN32 elbow | 90,390 | 22 | 1 | 0/0 | A | — | 0.026516 | 13.01 |
| Pneumatic assembly (FBX) | 13,786 | 92 | 4 | 0/0 | A | — | 0.018765 | 24.49 |
| Gearmotor assembly (FBX) | 11,974 | 122 | 6 | 0/0 | A | — | 0.014980 | 92.33 |
| 500 L tank | 37,356 | 30 | 1 | 0/0 | A | — | 0.018672 | 19.90 |
| Linear slide | 33,804 | 132 | 1 | 0/0 | B | — | 0.013423 | 31.47 |
| Yaskawa GP8 wrist | 636 | 415 | 1 | 0/0 | C | 405 | 0.018636 | 52.97 |
| ABB IRB52 wrist | 1,752 | 105 | 1 | 0/0 | A | — | 0.044654 | 60.30 |
| Yaskawa GP12 wrist | 1,124 | 14 | 1 | 0/0 | A | — | 0.049760 | 4.57 |
| FESTO nine-part assembly (FBX) | 28,104 | 366 | 9 | 0/0 | B | — | 0.019689 | 41.72 |
| FESTO valve body 03 | 24,032 | 246 | 1 | 0/0 | C | 38 | 0.041252 | 188.10 |
| NIST spectrometer flange | 9,924 | 77 | 1 | 0/0 | B | 0 | 0.020587 | 51.96 |
| NIST machined block | 62,738 | 344 | 1 | 0/0 | B | 0 | 0.017135 | 223.10 |

**Closing file integrity check:** all 20 saved STEP artifacts were independently read again. For 20/20, solid and face counts, surface types, free/invalid/nonmanifold edges and shell counts match the production audit. See [final STEP readback and SHA-256](validation/final_archive_readback.json); this closing check verifies topology, while geometric deviations come from the production acceptance above.

**Performance evidence:** [GP180 same-machine sequential comparison](#phase-25), 279.84 → 156.44 seconds (44.1% saved), with unchanged source, geometry and reference grade C. This single comparison is not extrapolated to all models.

**Last two actual, unmerged candidates:** the same FESTO 03 source has published C246/38 reference facets (about 0.021910% of source area). Increasing only the bounded foldback work count, without changing any geometric gate, produced a read-back C238/34 reference facets (about 0.021910% area), combined deviation 0.041259 mm. A connected facing-source heightfield reproof candidate still delivered C246/38, combined deviation 0.041252 mm. Both retained one solid, zero free edges and zero invalid faces; physical-area improvement is negligible or absent. **Neither experiment is merged; feature development is frozen.** Trial elapsed times are not a controlled performance comparison. [Actual diagnostic record and source/STEP hashes](validation/final_closing_diagnostics.json).

**Outstanding:** GP8 wrist and FESTO valve body 03 remain grade C, retaining 405 and 38 exact source reference facets respectively. Closed readback alone does not establish successful reverse engineering. Earlier large-model failures, reference shells and resource timeouts remain recorded. A monolithic mesh may not encode component boundaries; sparse triangles cannot uniquely recover original CAD surfaces.


## Case index

[Machine-readable metrics](validation/results.json)

| # | Source case | Source | Triangles | CAD faces | Solids | Grade | Max sample (mm) | Time (s) | Evidence |
|---:|---|---|---:|---:|---:|---|---:|---:|---|
| 1 | abb_irb6700_piston | [source](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb6700_support/meshes/irb6700/visual/piston.stl) | 1244 | 873 | 1 | C | 0.00000 | 14.89 | [actual comparison](validation/images/abb_irb6700_piston.jpg) |
| 2 | abb_irb120_wrist | [source](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb120_support/meshes/irb120_3_58/visual/link_6.stl) | 898 | 99 | 0 | C | 0.06829 | 66.74 | [actual comparison](validation/images/abb_irb120_wrist.jpg) |
| 3 | abb_irb6700_cylinder | [source](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb6700_support/meshes/irb6700/visual/cylinder.stl) | 2266 | 2266 | 1 | C | 0.00000 | 82.54 | [actual comparison](validation/images/abb_irb6700_cylinder.jpg) |
| 4 | abb_irb4400_base | [source](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb4400_support/meshes/irb4400l_30_243/visual/base_link.stl) | 692 | 376 | 1 | C | 0.00000 | 8.32 | [actual comparison](validation/images/abb_irb4400_base.jpg) |
| 5 | motoman_gp12_wrist | [source](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp12_support/meshes/visual/gp12_link_6_t.stl) | 1124 | 14 | 1 | A | 0.04926 | 3.34 | [actual comparison](validation/images/motoman_gp12_wrist.jpg) |
| 6 | motoman_gp110_base | [source](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp110_support/meshes/gp110/visual/base_link.stl) | 1222 | 1133 | 0 | C | 0.04494 | 13.76 | [actual comparison](validation/images/motoman_gp110_base.jpg) |
| 7 | motoman_ar2010_base | [source](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_ar2010_support/meshes/visual/base_link.stl) | 3497 | 3497 | 0 | C | 0.00000 | 65.29 | [actual comparison](validation/images/motoman_ar2010_base.jpg) |
| 8 | abb_crb15000_link1 | [source](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_crb15000_support/meshes/crb15000_5_95/visual/link_1.stl) | 5068 | 3296 | 0 | C | 0.13719 | 58.93 | [actual comparison](validation/images/abb_crb15000_link1.jpg) |
| 9 | abb_irb1600_base | [source](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb1600_support/meshes/irb1600/visual/base_link.stl) | 1472 | 705 | 0 | C | 0.01430 | 11.09 | [actual comparison](validation/images/abb_irb1600_base.jpg) |
| 10 | abb_irb2600_wrist | [source](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb2600_support/meshes/irb2600_12_165/visual/link_6.stl) | 4410 | 3572 | 1 | C | 0.00000 | 95.55 | [actual comparison](validation/images/abb_irb2600_wrist.jpg) |
| 11 | abb_irb4400_link5 | [source](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb4400_support/meshes/irb4400l_30_243/visual/link_5.stl) | 824 | 120 | 1 | C | 0.07862 | 29.65 | [actual comparison](validation/images/abb_irb4400_link5.jpg) |
| 12 | abb_irb52_wrist | [source](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb52_support/meshes/irb52/visual/link_6.stl) | 1752 | 105 | 1 | A | 0.04265 | 37.96 | [actual comparison](validation/images/abb_irb52_wrist.jpg) |
| 13 | abb_irb6640_wrist | [source](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb6600_support/meshes/irb6640/visual/link_6.stl) | 10000 | 10000 | 0 | C | 0.00000 | 71.57 | [actual comparison](validation/images/abb_irb6640_wrist.jpg) |
| 14 | abb_irb6650s_base | [source](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb6650s_support/meshes/irb6650s/visual/base_link.stl) | 2232 | 1358 | 1 | C | 0.00000 | 18.55 | [actual comparison](validation/images/abb_irb6650s_base.jpg) |
| 15 | abb_irb7600_piston | [source](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb7600_support/meshes/irb7600/visual/balancer_piston.stl) | 1930 | 1930 | 0 | C | 0.00000 | 74.55 | [actual comparison](validation/images/abb_irb7600_piston.jpg) |
| 16 | motoman_gp8_wrist | [source](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp8_support/meshes/visual/gp8_link_6_t.stl) | 636 | 636 | 1 | C | 0.00000 | 51.24 | [actual comparison](validation/images/motoman_gp8_wrist.jpg) |
| 17 | motoman_ar2010_wrist | [source](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_ar2010_support/meshes/visual/link_6_t.stl) | 1558 | 953 | 1 | C | 0.08556 | 10.09 | [actual comparison](validation/images/motoman_ar2010_wrist.jpg) |
| 18 | motoman_gp110_wrist | [source](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp110_support/meshes/gp110/visual/link_6_t.stl) | 4736 | 3254 | 1 | C | 0.00000 | 80.13 | [actual comparison](validation/images/motoman_gp110_wrist.jpg) |
| 19 | motoman_gp180_wrist | [source](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp180_support/meshes/gp180_120/visual/link_6_t.stl) | 4004 | 4004 | 0 | C | 0.00000 | 51.04 | [actual comparison](validation/images/motoman_gp180_wrist.jpg) |
| 20 | motoman_gp200r_wrist | [source](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp200r_support/meshes/gp200r/visual/link_6_t.stl) | 2850 | 2850 | 1 | C | 0.00000 | 85.51 | [actual comparison](validation/images/motoman_gp200r_wrist.jpg) |
| 21 | motoman_gp50_wrist | [source](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp50_support/meshes/gp50/visual/link_6_t.stl) | 1188 | 694 | 1 | C | 0.02434 | 6.39 | [actual comparison](validation/images/motoman_gp50_wrist.jpg) |
| 22 | motoman_d500_link2 | [source](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_motopos_d500_support/meshes/motopos_d500/visual/link_2.stl) | 4936 | 4936 | 0 | C | 0.00000 | 113.47 | [actual comparison](validation/images/motoman_d500_link2.jpg) |
| 23 | motoman_sda10f_wrist | [source](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_sda10f_support/meshes/sda10f/visual/link_t.stl) | 1074 | 387 | 2 | C | 0.08574 | 5.98 | [actual comparison](validation/images/motoman_sda10f_wrist.jpg) |
| 24 | motoman_gp12_base | [source](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp12_support/meshes/visual/gp12_base_link.stl) | 9230 | 9230 | 1 | C | 0.00000 | 76.39 | [actual comparison](validation/images/motoman_gp12_base.jpg) |
| 25 | nist_cmu_10mm_combination_wrench | [source](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/Tools/10mm_combination_wrench.hh.sat.stp) | 552 | 22 | 1 | A | 0.00699 | 0.78 | [actual comparison](validation/images/nist_cmu_10mm_combination_wrench.jpg) |
| 26 | nist_cmu_5mm_allen_wrench | [source](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/Tools/5mm_allen_wrench.hh.sat.stp) | 460 | 20 | 1 | A | 0.00840 | 3.75 | [actual comparison](validation/images/nist_cmu_5mm_allen_wrench.jpg) |
| 27 | nist_cmu_base | [source](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/scanner-2/base.hh.sat.stp) | 728 | 21 | 1 | A | 0.00163 | 1.15 | [actual comparison](validation/images/nist_cmu_base.jpg) |
| 28 | nist_cmu_gimble_ring | [source](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/scanner-2/gimble-ring.hh.sat.stp) | 9432 | 27 | 1 | A | 0.01538 | 9.91 | [actual comparison](validation/images/nist_cmu_gimble_ring.jpg) |
| 29 | nist_cmu_lens_housing | [source](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/scanner-2/lens-housing.hh.sat.stp) | 23912 | 75 | 1 | B | 0.04401 | 74.25 | [actual comparison](validation/images/nist_cmu_lens_housing.jpg) |
| 30 | nist_spectrometer_block_260896 | [source](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/spectrometer/main_blocka_new.hh.sat.stp) | 260896 | 114 | 1 | B | 0.00657 | 38.38 | [actual comparison](validation/images/nist_spectrometer_block_260896.jpg) |
| 31 | nist_scanner_assembly | [source](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/scanner-2/scanner-all.hh.sat.stp) | 116742 | 142 | 4 | C | 0.03873 | 108.27 | [actual comparison](validation/images/nist_scanner_assembly.jpg) |
| 32 | nist_spectrometer_flange | [source](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/spectrometer/flange_pt201_11.hh.sat.stp) | 14728 | 53 | 1 | A | 0.02753 | 27.81 | [actual comparison](validation/images/nist_spectrometer_flange.jpg) |
| 33 | nist_spectrometer_block | [source](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/spectrometer/main_blocka_new.hh.sat.stp) | 143584 | 114 | 1 | B | 0.00549 | 32.83 | [actual comparison](validation/images/nist_spectrometer_block.jpg) |
| 34 | nist_dense_lens_housing | [source](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/scanner-2/lens-housing.hh.sat.stp) | 287650 | 98 | 1 | B | 0.00896 | 144.80 | [actual comparison](validation/images/nist_dense_lens_housing.jpg) |
| 35 | nist_dense_gimble_ring | [source](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/scanner-2/gimble-ring.hh.sat.stp) | 141528 | 31 | 1 | A | 0.01251 | 46.72 | [actual comparison](validation/images/nist_dense_gimble_ring.jpg) |
| 36 | nist_scanner_fbx | [source](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/scanner-2/scanner-all.hh.sat.stp) | 96898 | 130 | 5 | B | 0.03851 | 60.85 | [actual comparison](validation/images/nist_scanner_fbx.jpg) |
| 37 | thingi_136634_cat_bowl | [source](https://huggingface.co/datasets/Thingi10K/Thingi10K/resolve/2d5d3b2f3cd3711028ad75b12788c13b25559ec6/raw_meshes/136634.stl) | 17180 | 9650 | 0 | C | 0.11490 | 222.01 | [source only](validation/images/thingi_136634_cat_bowl.jpg) |
| 38 | thingi_39946_klein_bottle | [source](https://huggingface.co/datasets/Thingi10K/Thingi10K/resolve/2d5d3b2f3cd3711028ad75b12788c13b25559ec6/raw_meshes/39946.stl) | 8378 | 8378 | 1 | C | 0.00000 | 171.13 | [source only](validation/images/thingi_39946_klein_bottle.jpg) |
| 39 | thingi_40261_spiral | [source](https://huggingface.co/datasets/Thingi10K/Thingi10K/resolve/2d5d3b2f3cd3711028ad75b12788c13b25559ec6/raw_meshes/40261.stl) | 25518 | 6348 | 0 | F | 1.25432 | 142.83 | [source only](validation/images/thingi_40261_spiral.jpg) |
| 40 | thingi_40923_bunny | [source](https://huggingface.co/datasets/Thingi10K/Thingi10K/resolve/2d5d3b2f3cd3711028ad75b12788c13b25559ec6/raw_meshes/40923.stl) | 19644 | 6177 | 0 | F | — | 64.78 | [source only](validation/images/thingi_40923_bunny.jpg) |
| 41 | thingi_41521_supershape_bowl | [source](https://huggingface.co/datasets/Thingi10K/Thingi10K/resolve/2d5d3b2f3cd3711028ad75b12788c13b25559ec6/raw_meshes/41521.stl) | 4372 | 4372 | 1 | C | 0.00000 | 204.71 | [source only](validation/images/thingi_41521_supershape_bowl.jpg) |
| 42 | thingi_437347_scanned_wooden_moose | [source](https://huggingface.co/datasets/Thingi10K/Thingi10K/resolve/2d5d3b2f3cd3711028ad75b12788c13b25559ec6/raw_meshes/437347.stl) | 29596 | — | — | F | — | 84.81 | [source only](validation/images/thingi_437347_scanned_wooden_moose.jpg) |
| 43 | thingi_44498_dolphin | [source](https://huggingface.co/datasets/Thingi10K/Thingi10K/resolve/2d5d3b2f3cd3711028ad75b12788c13b25559ec6/raw_meshes/44498.stl) | 2336 | 780 | 0 | C | 0.03583 | 185.65 | [actual comparison](validation/images/thingi_44498_dolphin.jpg) |
| 44 | thingi_61585_shamrock_vessel | [source](https://huggingface.co/datasets/Thingi10K/Thingi10K/resolve/2d5d3b2f3cd3711028ad75b12788c13b25559ec6/raw_meshes/61585.stl) | 9216 | 7504 | 0 | C | 0.05849 | 131.29 | [source only](validation/images/thingi_61585_shamrock_vessel.jpg) |
| 45 | nasa_roman_telescope | [source](https://raw.githubusercontent.com/nasa/NASA-3D-Resources/11ebb4ee043715aefbba6aeec8a61746fad67fa7/3D%20Printing/Nancy%20Grace%20Roman%20Space%20Telescope/Nancy%20Grace%20Roman%20Space%20Telescope.stl) | 544774 | — | — | F | — | 172.30 | [source only](validation/images/nasa_roman_telescope.jpg) |
| 46 | nasa_curiosity_rover | [source](https://raw.githubusercontent.com/nasa/NASA-3D-Resources/11ebb4ee043715aefbba6aeec8a61746fad67fa7/3D%20Printing/Curiosity%20Rover%20%28Simplified%29/Curiosity%20%28200uM%29.stl) | 384942 | 132858 | 17 | C | 0.01289 | 782.75 | [source only](validation/images/nasa_curiosity_rover.jpg) |
| 47 | nasa_moon_mount_hadley | [source](https://raw.githubusercontent.com/nasa/NASA-3D-Resources/11ebb4ee043715aefbba6aeec8a61746fad67fa7/3D%20Printing/Moon%20-%20Mount%20Hadley/Moon%20-%20Mount%20Hadley.stl) | 950000 | — | — | F | — | 140.02 | [source only](validation/images/nasa_moon_mount_hadley.jpg) |
| 48 | abb_irb6640_link_3 | [source](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb6600_support/meshes/irb6640/visual/link_3.stl) | 46175 | — | — | F | — | 180.12 | [source only](validation/images/abb_irb6640_link_3.jpg) |
| 49 | abb_irb6640_link_1 | [source](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb6600_support/meshes/irb6640/visual/link_1.stl) | 45002 | — | — | F | — | 180.13 | [source only](validation/images/abb_irb6640_link_1.jpg) |
| 50 | abb_irb6640_link_2 | [source](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb6600_support/meshes/irb6640/visual/link_2.stl) | 35797 | — | — | Not validated | — | — | [source only](validation/images/abb_irb6640_link_2.jpg) |
| 51 | abb6700_link2 | [source](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb6700_support/meshes/irb6700_200_260/visual/link_2.stl) | 13170 | 6688 | 0 | F | 2.93757 | 32.94 | [source only](validation/images/abb6700_link2.jpg) |
| 52 | gp8_link2 | [source](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp8_support/meshes/visual/gp8_link_2_l.stl) | 20428 | 20428 | 1 | C | 0.00000 | 108.72 | [actual comparison](validation/images/gp8_link2.jpg) |
| 53 | gp12_link2 | [source](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp12_support/meshes/visual/gp12_link_2_l.stl) | 16218 | 12418 | 0 | F | 1.14222 | 84.76 | [source only](validation/images/gp12_link2.jpg) |
| 54 | gp180_base | [source](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp180_support/meshes/gp180_120/visual/base_link.stl) | 13228 | 8844 | 0 | F | 0.50398 | 139.98 | [source only](validation/images/gp180_base.jpg) |
| 55 | nist_cmu_scanner_potentiometer_sleeve | [source](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/scanner/potentiometer_sleeve.hh.sat.stp) | 2052 | 16 | 1 | A | 0.00954 | — | [actual comparison](validation/images/nist_cmu_scanner_potentiometer_sleeve.jpg) |
| 56 | nist_cmu_scanner_support_frame | [source](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/scanner/support_frame.hh.sat.stp) | 4256 | 73 | 1 | A | 0.01045 | — | [actual comparison](validation/images/nist_cmu_scanner_support_frame.jpg) |
| 57 | nist_spectrometer_block_144882 | [source](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/spectrometer/main_blocka_new.hh.sat.stp) | 144882 | 107 | 1 | B | 0.00554 | 22.26 | [actual comparison](validation/images/nist_spectrometer_block_144882.jpg) |
| 58 | gp8_local_spline_1 | [source](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp8_support/meshes/visual/gp8_link_2_l.stl) | 40 | 1 | 0 | C | 0.03734 | — | [actual comparison](validation/images/gp8_local_spline_1.jpg) |

## Case comparisons

Open each image individually. All comparisons use actual geometry. Historical grades may differ from the current readback result; use the corresponding record, image and JSON.

<details>
<summary>01 · abb_irb6700_piston · C · actual</summary>

- Source: [abb_irb6700_piston](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb6700_support/meshes/irb6700/visual/piston.stl)
- License: Apache-2.0
- Evidence: 2355 (GitHub e355255)
- Input unit: m; comparisons in mm.
- Input SHA-256: `8be60c11d2f2f9160c5fec9c6c475e5a84b5f37d9ebd3c292a418b39ae6aad3b`
- Recorded reasons: predominantly triangular planar facets; not reconstructed analytic geometry; source planar patch reference, not recovered analytic design; source region includes a faceted reference fallback, reduction or omission

![abb_irb6700_piston — actual](validation/images/abb_irb6700_piston.jpg)

</details>

<details>
<summary>02 · abb_irb120_wrist · C · actual</summary>

- Source: [abb_irb120_wrist](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb120_support/meshes/irb120_3_58/visual/link_6.stl)
- License: Apache-2.0
- Evidence: 2355 (GitHub e355255)
- Input unit: m; comparisons in mm.
- Input SHA-256: `c38e09e1e787164fbeacb52105d0d3016a34eaa495063a474a64718647a6ffbc`
- Recorded reasons: not a fully valid closed solid or solid assembly; sampled bidirectional deviation exceeds tolerance; bounding box exceeds tolerance; source volume unavailable or differs by more than 1%; multi-component identity has not been verified

![abb_irb120_wrist — actual](validation/images/abb_irb120_wrist.jpg)

</details>

<details>
<summary>03 · abb_irb6700_cylinder · C · actual</summary>

- Source: [abb_irb6700_cylinder](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb6700_support/meshes/irb6700/visual/cylinder.stl)
- License: Apache-2.0
- Evidence: 2355 (GitHub e355255)
- Input unit: m; comparisons in mm.
- Input SHA-256: `ab59e02de09beae97313e40550631fee978119a88ef5f3cec3b8c6f27ab95dba`
- Recorded reasons: predominantly triangular planar facets; not reconstructed analytic geometry; source region includes a faceted reference fallback, reduction or omission

![abb_irb6700_cylinder — actual](validation/images/abb_irb6700_cylinder.jpg)

</details>

<details>
<summary>04 · abb_irb4400_base · C · actual</summary>

- Source: [abb_irb4400_base](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb4400_support/meshes/irb4400l_30_243/visual/base_link.stl)
- License: Apache-2.0
- Evidence: 2355 (GitHub e355255)
- Input unit: m; comparisons in mm.
- Input SHA-256: `71a57b3f05b81c1b5c3b7cd83adadae7d7858944db87a89e314363dd87d1a772`
- Recorded reasons: source planar patch reference, not recovered analytic design; source region includes a faceted reference fallback, reduction or omission

![abb_irb4400_base — actual](validation/images/abb_irb4400_base.jpg)

</details>

<details>
<summary>05 · motoman_gp12_wrist · A · actual</summary>

- Source: [motoman_gp12_wrist](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp12_support/meshes/visual/gp12_link_6_t.stl)
- License: BSD-3-Clause
- Evidence: 2355 (GitHub e355255)
- Input unit: m; comparisons in mm.
- Input SHA-256: `45848ec278f7d789cdcbebd578e02abe227ac76073a520cacc8f196bb06a1582`

![motoman_gp12_wrist — actual](validation/images/motoman_gp12_wrist.jpg)

</details>

<details>
<summary>06 · motoman_gp110_base · C · actual</summary>

- Source: [motoman_gp110_base](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp110_support/meshes/gp110/visual/base_link.stl)
- License: BSD-3-Clause
- Evidence: 2355 (GitHub e355255)
- Input unit: m; comparisons in mm.
- Input SHA-256: `5dfe2b6286eeaf9d5c9eaeb1b479e3afb4567e62a70b60a5e88f5b5636fd1342`
- Recorded reasons: not a fully valid closed solid or solid assembly; predominantly triangular planar facets; not reconstructed analytic geometry; source is not a closed oriented volume; sampled bidirectional deviation exceeds tolerance; source volume unavailable or differs by more than 1%; multi-component identity has not been verified; source region includes a faceted reference fallback, reduction or omission

![motoman_gp110_base — actual](validation/images/motoman_gp110_base.jpg)

</details>

<details>
<summary>07 · motoman_ar2010_base · C · actual</summary>

- Source: [motoman_ar2010_base](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_ar2010_support/meshes/visual/base_link.stl)
- License: BSD-3-Clause
- Evidence: 2355 (GitHub e355255)
- Input unit: m; comparisons in mm.
- Input SHA-256: `a45502cd0e7556af8c2faa3978856fe00ee72259bfa395aefe739db29d51553f`
- Recorded reasons: not a fully valid closed solid or solid assembly; predominantly triangular planar facets; not reconstructed analytic geometry; source is not a closed oriented volume; source volume unavailable or differs by more than 1%; multi-component identity has not been verified; source region includes a faceted reference fallback, reduction or omission

![motoman_ar2010_base — actual](validation/images/motoman_ar2010_base.jpg)

</details>

<details>
<summary>08 · abb_crb15000_link1 · C · actual</summary>

- Source: [abb_crb15000_link1](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_crb15000_support/meshes/crb15000_5_95/visual/link_1.stl)
- License: Apache-2.0
- Evidence: 2355 (GitHub e355255)
- Input unit: m; comparisons in mm.
- Input SHA-256: `b492eba1bfd2bf89f74768d834dea242e0b254186d023b099a275a092d5e7ce7`
- Recorded reasons: not a fully valid closed solid or solid assembly; predominantly triangular planar facets; not reconstructed analytic geometry; source is not a closed oriented volume; sampled bidirectional deviation exceeds tolerance; source volume unavailable or differs by more than 1%; multi-component identity has not been verified; source region includes a faceted reference fallback, reduction or omission

![abb_crb15000_link1 — actual](validation/images/abb_crb15000_link1.jpg)

</details>

<details>
<summary>09 · abb_irb1600_base · C · actual</summary>

- Source: [abb_irb1600_base](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb1600_support/meshes/irb1600/visual/base_link.stl)
- License: Apache-2.0
- Evidence: 2355 (GitHub e355255)
- Input unit: m; comparisons in mm.
- Input SHA-256: `a77b3aa83a74d148b78f976444015ef7d40f1f9efbf76398da60864a219526c7`
- Recorded reasons: not a fully valid closed solid or solid assembly; predominantly triangular planar facets; not reconstructed analytic geometry; source is not a closed oriented volume; source volume unavailable or differs by more than 1%; multi-component identity has not been verified; source region includes a faceted reference fallback, reduction or omission

![abb_irb1600_base — actual](validation/images/abb_irb1600_base.jpg)

</details>

<details>
<summary>10 · abb_irb2600_wrist · C · actual</summary>

- Source: [abb_irb2600_wrist](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb2600_support/meshes/irb2600_12_165/visual/link_6.stl)
- License: Apache-2.0
- Evidence: 2355 (GitHub e355255)
- Input unit: m; comparisons in mm.
- Input SHA-256: `cca83fb5200d20a11edde06c822a2ddf7ee1c992b0c3965da61f9bee910ec0c3`
- Recorded reasons: predominantly triangular planar facets; not reconstructed analytic geometry; source planar patch reference, not recovered analytic design; source region includes a faceted reference fallback, reduction or omission

![abb_irb2600_wrist — actual](validation/images/abb_irb2600_wrist.jpg)

</details>

<details>
<summary>11 · abb_irb4400_link5 · C · actual</summary>

- Source: [abb_irb4400_link5](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb4400_support/meshes/irb4400l_30_243/visual/link_5.stl)
- License: Apache-2.0
- Evidence: 2355 (GitHub e355255)
- Input unit: m; comparisons in mm.
- Input SHA-256: `93ecb4bd38828a13f83093ca81a3285905401d93f05e6b2db86e48bf96d277e8`
- Recorded reasons: sampled bidirectional deviation exceeds tolerance; source region includes a faceted reference fallback, reduction or omission

![abb_irb4400_link5 — actual](validation/images/abb_irb4400_link5.jpg)

</details>

<details>
<summary>12 · abb_irb52_wrist · A · actual</summary>

- Source: [abb_irb52_wrist](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb52_support/meshes/irb52/visual/link_6.stl)
- License: Apache-2.0
- Evidence: 2355 (GitHub e355255)
- Input unit: m; comparisons in mm.
- Input SHA-256: `5b7bc1c84ba756a1a04e7ba5b3faea6ed11dcbd46aa81991702f5d1d21a0af23`

![abb_irb52_wrist — actual](validation/images/abb_irb52_wrist.jpg)

</details>

<details>
<summary>13 · abb_irb6640_wrist · C · actual</summary>

- Source: [abb_irb6640_wrist](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb6600_support/meshes/irb6640/visual/link_6.stl)
- License: Apache-2.0
- Evidence: 2355 (GitHub e355255)
- Input unit: m; comparisons in mm.
- Input SHA-256: `4c051301df04b87fdaedd083d15f094c8aab40606eba44ac68b0d64dd3f785a0`
- Recorded reasons: not a fully valid closed solid or solid assembly; predominantly triangular planar facets; not reconstructed analytic geometry; source volume unavailable or differs by more than 1%; multi-component identity has not been verified; source region includes a faceted reference fallback, reduction or omission

![abb_irb6640_wrist — actual](validation/images/abb_irb6640_wrist.jpg)

</details>

<details>
<summary>14 · abb_irb6650s_base · C · actual</summary>

- Source: [abb_irb6650s_base](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb6650s_support/meshes/irb6650s/visual/base_link.stl)
- License: Apache-2.0
- Evidence: 2355 (GitHub e355255)
- Input unit: m; comparisons in mm.
- Input SHA-256: `179753e4f27e9ba5a3e5a76a395d09754884bbfb0159d5559974dfb21271c213`
- Recorded reasons: predominantly triangular planar facets; not reconstructed analytic geometry; source planar patch reference, not recovered analytic design; source region includes a faceted reference fallback, reduction or omission

![abb_irb6650s_base — actual](validation/images/abb_irb6650s_base.jpg)

</details>

<details>
<summary>15 · abb_irb7600_piston · C · actual</summary>

- Source: [abb_irb7600_piston](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb7600_support/meshes/irb7600/visual/balancer_piston.stl)
- License: Apache-2.0
- Evidence: 2355 (GitHub e355255)
- Input unit: m; comparisons in mm.
- Input SHA-256: `ae68adefbb34044a6434b908bba778e15d9391996a7c07c20f4b44bb67c361d7`
- Recorded reasons: not a fully valid closed solid or solid assembly; predominantly triangular planar facets; not reconstructed analytic geometry; source volume unavailable or differs by more than 1%; multi-component identity has not been verified; source region includes a faceted reference fallback, reduction or omission

![abb_irb7600_piston — actual](validation/images/abb_irb7600_piston.jpg)

</details>

<details>
<summary>16 · motoman_gp8_wrist · C · actual</summary>

- Source: [motoman_gp8_wrist](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp8_support/meshes/visual/gp8_link_6_t.stl)
- License: BSD-3-Clause
- Evidence: 2355 (GitHub e355255)
- Input unit: m; comparisons in mm.
- Input SHA-256: `96b447d0b63871ef6a3a77521e49a54e577b59c7ec59cadf6966e58260fbd0dc`
- Recorded reasons: predominantly triangular planar facets; not reconstructed analytic geometry; source region includes a faceted reference fallback, reduction or omission

![motoman_gp8_wrist — actual](validation/images/motoman_gp8_wrist.jpg)

</details>

<details>
<summary>17 · motoman_ar2010_wrist · C · actual</summary>

- Source: [motoman_ar2010_wrist](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_ar2010_support/meshes/visual/link_6_t.stl)
- License: BSD-3-Clause
- Evidence: 2355 (GitHub e355255)
- Input unit: m; comparisons in mm.
- Input SHA-256: `ecd700ab1b91a99e8f2c4013062fc9c8e408f6fe4f76b4e646eb640a0a745481`
- Recorded reasons: predominantly triangular planar facets; not reconstructed analytic geometry; sampled bidirectional deviation exceeds tolerance; source region includes a faceted reference fallback, reduction or omission

![motoman_ar2010_wrist — actual](validation/images/motoman_ar2010_wrist.jpg)

</details>

<details>
<summary>18 · motoman_gp110_wrist · C · actual</summary>

- Source: [motoman_gp110_wrist](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp110_support/meshes/gp110/visual/link_6_t.stl)
- License: BSD-3-Clause
- Evidence: 2355 (GitHub e355255)
- Input unit: m; comparisons in mm.
- Input SHA-256: `0c42c1fcd60af3a6e8fcab2edc2f7b92fe96198e6d16c07523bb905166c1d005`
- Recorded reasons: predominantly triangular planar facets; not reconstructed analytic geometry; source planar patch reference, not recovered analytic design; source region includes a faceted reference fallback, reduction or omission

![motoman_gp110_wrist — actual](validation/images/motoman_gp110_wrist.jpg)

</details>

<details>
<summary>19 · motoman_gp180_wrist · C · actual</summary>

- Source: [motoman_gp180_wrist](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp180_support/meshes/gp180_120/visual/link_6_t.stl)
- License: BSD-3-Clause
- Evidence: 2355 (GitHub e355255)
- Input unit: m; comparisons in mm.
- Input SHA-256: `a55a4c6eea4ddf4253fab1bee3cc2469e1fa0143a8c10d5dcea1bbb69e921e02`
- Recorded reasons: not a fully valid closed solid or solid assembly; predominantly triangular planar facets; not reconstructed analytic geometry; source is not a closed oriented volume; source volume unavailable or differs by more than 1%; multi-component identity has not been verified; source region includes a faceted reference fallback, reduction or omission

![motoman_gp180_wrist — actual](validation/images/motoman_gp180_wrist.jpg)

</details>

<details>
<summary>20 · motoman_gp200r_wrist · C · actual</summary>

- Source: [motoman_gp200r_wrist](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp200r_support/meshes/gp200r/visual/link_6_t.stl)
- License: BSD-3-Clause
- Evidence: 2355 (GitHub e355255)
- Input unit: m; comparisons in mm.
- Input SHA-256: `7f5d747bcaa0f5e9a164cf60e3f4393556720b5c5b8449f501ec3901a7734139`
- Recorded reasons: predominantly triangular planar facets; not reconstructed analytic geometry; source region includes a faceted reference fallback, reduction or omission

![motoman_gp200r_wrist — actual](validation/images/motoman_gp200r_wrist.jpg)

</details>

<details>
<summary>21 · motoman_gp50_wrist · C · actual</summary>

- Source: [motoman_gp50_wrist](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp50_support/meshes/gp50/visual/link_6_t.stl)
- License: BSD-3-Clause
- Evidence: 2355 (GitHub e355255)
- Input unit: m; comparisons in mm.
- Input SHA-256: `dc841aa7fdad89f43587e2ad6e6ad49cc0cd3ca0c7068cee1a29b30feee472e3`
- Recorded reasons: predominantly triangular planar facets; not reconstructed analytic geometry; source region includes a faceted reference fallback, reduction or omission

![motoman_gp50_wrist — actual](validation/images/motoman_gp50_wrist.jpg)

</details>

<details>
<summary>22 · motoman_d500_link2 · C · actual</summary>

- Source: [motoman_d500_link2](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_motopos_d500_support/meshes/motopos_d500/visual/link_2.stl)
- License: BSD-3-Clause
- Evidence: 2355 (GitHub e355255)
- Input unit: m; comparisons in mm.
- Input SHA-256: `ef8947f40d99ac3eb752cc71c709c51e5aa0d5759bc69674e8922290536c52ff`
- Recorded reasons: not a fully valid closed solid or solid assembly; predominantly triangular planar facets; not reconstructed analytic geometry; source volume unavailable or differs by more than 1%; multi-component identity has not been verified; source region includes a faceted reference fallback, reduction or omission

![motoman_d500_link2 — actual](validation/images/motoman_d500_link2.jpg)

</details>

<details>
<summary>23 · motoman_sda10f_wrist · C · actual</summary>

- Source: [motoman_sda10f_wrist](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_sda10f_support/meshes/sda10f/visual/link_t.stl)
- License: BSD-3-Clause
- Evidence: 2355 (GitHub e355255)
- Input unit: m; comparisons in mm.
- Input SHA-256: `5c1314b38605e859988455e7bc9d529d343f9a2eefe9356f6094b2df23d62915`
- Recorded reasons: sampled bidirectional deviation exceeds tolerance; source volume unavailable or differs by more than 1%; multi-component identity has not been verified; source region includes a faceted reference fallback, reduction or omission

![motoman_sda10f_wrist — actual](validation/images/motoman_sda10f_wrist.jpg)

</details>

<details>
<summary>24 · motoman_gp12_base · C · actual</summary>

- Source: [motoman_gp12_base](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp12_support/meshes/visual/gp12_base_link.stl)
- License: BSD-3-Clause
- Evidence: 2355 (GitHub e355255)
- Input unit: m; comparisons in mm.
- Input SHA-256: `db524d029ddf112457a13a4bfb8ecb679c73e847136503068262b0f350fb2d18`
- Recorded reasons: predominantly triangular planar facets; not reconstructed analytic geometry; source region includes a faceted reference fallback, reduction or omission

![motoman_gp12_base — actual](validation/images/motoman_gp12_base.jpg)

</details>

<details>
<summary>25 · nist_cmu_10mm_combination_wrench · A · actual</summary>

- Source: [nist_cmu_10mm_combination_wrench](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/Tools/10mm_combination_wrench.hh.sat.stp)
- License: NIST public domain
- Evidence: 2355 (GitHub e355255)
- Input unit: mm; comparisons in mm.

![nist_cmu_10mm_combination_wrench — actual](validation/images/nist_cmu_10mm_combination_wrench.jpg)

</details>

<details>
<summary>26 · nist_cmu_5mm_allen_wrench · A · actual</summary>

- Source: [nist_cmu_5mm_allen_wrench](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/Tools/5mm_allen_wrench.hh.sat.stp)
- License: NIST public domain
- Evidence: 2355 (GitHub e355255)
- Input unit: mm; comparisons in mm.

![nist_cmu_5mm_allen_wrench — actual](validation/images/nist_cmu_5mm_allen_wrench.jpg)

</details>

<details>
<summary>27 · nist_cmu_base · A · actual</summary>

- Source: [nist_cmu_base](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/scanner-2/base.hh.sat.stp)
- License: NIST public domain
- Evidence: 2355 (GitHub e355255)
- Input unit: mm; comparisons in mm.

![nist_cmu_base — actual](validation/images/nist_cmu_base.jpg)

</details>

<details>
<summary>28 · nist_cmu_gimble_ring · A · actual</summary>

- Source: [nist_cmu_gimble_ring](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/scanner-2/gimble-ring.hh.sat.stp)
- License: NIST public domain
- Evidence: 2355 (GitHub e355255)
- Input unit: mm; comparisons in mm.

![nist_cmu_gimble_ring — actual](validation/images/nist_cmu_gimble_ring.jpg)

</details>

<details>
<summary>29 · nist_cmu_lens_housing · B · actual</summary>

- Source: [nist_cmu_lens_housing](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/scanner-2/lens-housing.hh.sat.stp)
- License: NIST public domain
- Evidence: 2355 (GitHub e355255)
- Input unit: mm; comparisons in mm.

![nist_cmu_lens_housing — actual](validation/images/nist_cmu_lens_housing.jpg)

</details>

<details>
<summary>30 · nist_spectrometer_block_260896 · B · actual</summary>

- Source: [nist_spectrometer_block_260896](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/spectrometer/main_blocka_new.hh.sat.stp)
- License: NIST public domain
- Evidence: 2355 (GitHub e355255)
- Input unit: mm; comparisons in mm.

![nist_spectrometer_block_260896 — actual](validation/images/nist_spectrometer_block_260896.jpg)

</details>

<details>
<summary>31 · nist_scanner_assembly · C · actual</summary>

- Source: [nist_scanner_assembly](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/scanner-2/scanner-all.hh.sat.stp)
- License: NIST public-domain repository
- Evidence: historical actual output; independent visual readback
- Input unit: mm; comparisons in mm.
- Note: CAD-derived mesh; 0.005 mm / 0.08 rad
- Input SHA-256: `10431c07f93115208e640c723e88f4501927551cf35e6384d3184df651b90362`
- Recorded reasons: not a fully valid closed solid or solid assembly; source volume unavailable or differs by more than 1%; multi-component identity has not been verified

![nist_scanner_assembly — actual](validation/images/nist_scanner_assembly.jpg)

</details>

<details>
<summary>32 · nist_spectrometer_flange · A · actual</summary>

- Source: [nist_spectrometer_flange](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/spectrometer/flange_pt201_11.hh.sat.stp)
- License: NIST public-domain repository
- Evidence: historical actual output; independent visual readback
- Input unit: mm; comparisons in mm.
- Note: CAD-derived mesh; 0.005 mm / 0.08 rad
- Input SHA-256: `9bdd76954460d27bafcc64cbcf42dc54461ab1174ccdff5ac9ed89dd13fba9ea`

![nist_spectrometer_flange — actual](validation/images/nist_spectrometer_flange.jpg)

</details>

<details>
<summary>33 · nist_spectrometer_block · B · actual</summary>

- Source: [nist_spectrometer_block](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/spectrometer/main_blocka_new.hh.sat.stp)
- License: NIST public-domain repository
- Evidence: historical actual output; independent visual readback
- Input unit: mm; comparisons in mm.
- Note: CAD-derived mesh; 0.005 mm / 0.08 rad
- Input SHA-256: `fac84fd7f83ec13d930d988fe74f5da5da2fa9808fb9b8a62777dc7cbd1ae9cd`

![nist_spectrometer_block — actual](validation/images/nist_spectrometer_block.jpg)

</details>

<details>
<summary>34 · nist_dense_lens_housing · B · actual</summary>

- Source: [nist_dense_lens_housing](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/scanner-2/lens-housing.hh.sat.stp)
- License: NIST public domain
- Evidence: 2254 historical actual output
- Input unit: mm; comparisons in mm.
- Note: CAD-derived mesh; 0.001 mm / 0.04 rad
- Input SHA-256: `78a89012ed52ff5ab556ba9e2b6934a169daf02ab476d2ae07c5e777ff0607a0`

![nist_dense_lens_housing — actual](validation/images/nist_dense_lens_housing.jpg)

</details>

<details>
<summary>35 · nist_dense_gimble_ring · A · actual</summary>

- Source: [nist_dense_gimble_ring](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/scanner-2/gimble-ring.hh.sat.stp)
- License: NIST public domain
- Evidence: 2254 historical actual output
- Input unit: mm; comparisons in mm.
- Note: CAD-derived mesh; 0.001 mm / 0.04 rad
- Input SHA-256: `ef7be24064136b47d5901dc156eeb86f95a5076506e7a72f3c64e63e25c1f835`

![nist_dense_gimble_ring — actual](validation/images/nist_dense_gimble_ring.jpg)

</details>

<details>
<summary>36 · nist_scanner_fbx · B · actual</summary>

- Source: [nist_scanner_fbx](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/scanner-2/scanner-all.hh.sat.stp)
- License: NIST public-domain repository
- Evidence: FBX development trial, not yet in main
- Input unit: mm; comparisons in mm.
- Note: Five exact source solids tessellated individually, corrected only triangle orientation; grouping and names are test metadata. Not an original vendor FBX.

![nist_scanner_fbx — actual](validation/images/nist_scanner_fbx.jpg)

</details>

<details>
<summary>37 · thingi_136634_cat_bowl · C · source_only</summary>

- Source: [thingi_136634_cat_bowl](https://huggingface.co/datasets/Thingi10K/Thingi10K/resolve/2d5d3b2f3cd3711028ad75b12788c13b25559ec6/raw_meshes/136634.stl)
- License: Creative Commons - Attribution
- Evidence: historical 2109 or 2233 (dolphin)
- Input unit: mm; comparisons in mm.
- Note: Decorative Cat Bowls by pmoews, Creative Commons - Attribution, via Thingi10K; STL print coordinates assumed mm for testing; not certified manufacturing dimensions
- Input SHA-256: `76d10993fd8252e1307b5a533f7690c4916c99d1ce9696555e3723b953426e44`
- Recorded reasons: not a fully valid closed solid or solid assembly; sampled bidirectional deviation exceeds tolerance; source volume unavailable or differs by more than 1%; multi-component identity has not been verified; source region includes a faceted reference fallback, reduction or omission

![thingi_136634_cat_bowl — source_only](validation/images/thingi_136634_cat_bowl.jpg)

</details>

<details>
<summary>38 · thingi_39946_klein_bottle · C · source_only</summary>

- Source: [thingi_39946_klein_bottle](https://huggingface.co/datasets/Thingi10K/Thingi10K/resolve/2d5d3b2f3cd3711028ad75b12788c13b25559ec6/raw_meshes/39946.stl)
- License: Public Domain
- Evidence: historical 2109 or 2233 (dolphin)
- Input unit: mm; comparisons in mm.
- Note: Bachmann Klein Bottle by Nbickford, Public Domain, via Thingi10K; STL print coordinates assumed mm for testing; not certified manufacturing dimensions
- Input SHA-256: `b959ce6f885a3e431744b7e2705273ff230361f8445ab1dee2b676b5b6b112a2`
- Recorded reasons: predominantly triangular planar facets; not reconstructed analytic geometry; source region includes a faceted reference fallback, reduction or omission

![thingi_39946_klein_bottle — source_only](validation/images/thingi_39946_klein_bottle.jpg)

</details>

<details>
<summary>39 · thingi_40261_spiral · F · source_only</summary>

- Source: [thingi_40261_spiral](https://huggingface.co/datasets/Thingi10K/Thingi10K/resolve/2d5d3b2f3cd3711028ad75b12788c13b25559ec6/raw_meshes/40261.stl)
- License: Public Domain
- Evidence: historical 2109 or 2233 (dolphin)
- Input unit: mm; comparisons in mm.
- Note: Economic Spiral by Zydac, Public Domain, via Thingi10K; STL print coordinates assumed mm for testing; not certified manufacturing dimensions
- Input SHA-256: `faa32af2990bad0273c90212b6b91be0a786a502abfa4504eada9d1c2519caa6`
- Recorded reasons: not a fully valid closed solid or solid assembly; predominantly triangular planar facets; not reconstructed analytic geometry; source is not a closed oriented volume; sampled bidirectional deviation exceeds tolerance; source volume unavailable or differs by more than 1%; multi-component identity has not been verified; gross source mismatch; no verified reference recovery; source region includes a faceted reference fallback, reduction or omission

![thingi_40261_spiral — source_only](validation/images/thingi_40261_spiral.jpg)

</details>

<details>
<summary>40 · thingi_40923_bunny · F · source_only</summary>

- Source: [thingi_40923_bunny](https://huggingface.co/datasets/Thingi10K/Thingi10K/resolve/2d5d3b2f3cd3711028ad75b12788c13b25559ec6/raw_meshes/40923.stl)
- License: Public Domain
- Evidence: historical 2109 or 2233 (dolphin)
- Input unit: mm; comparisons in mm.
- Note: Roy the Bunny by JonMonaghan, Public Domain, via Thingi10K; STL print coordinates assumed mm for testing; not certified manufacturing dimensions
- Input SHA-256: `10c94fcb614376b04b77e67af5fe72a33e30e0c0e4b5be9a284a79fc2eb6fcab`
- Recorded reasons: not a fully valid closed solid or solid assembly; predominantly triangular planar facets; not reconstructed analytic geometry; deviation verification failed: ValueError: OCCT tessellation missing a face; source comparison is incomplete; gross source mismatch; no verified reference recovery; source region includes a faceted reference fallback, reduction or omission

![thingi_40923_bunny — source_only](validation/images/thingi_40923_bunny.jpg)

</details>

<details>
<summary>41 · thingi_41521_supershape_bowl · C · source_only</summary>

- Source: [thingi_41521_supershape_bowl](https://huggingface.co/datasets/Thingi10K/Thingi10K/resolve/2d5d3b2f3cd3711028ad75b12788c13b25559ec6/raw_meshes/41521.stl)
- License: Public Domain
- Evidence: historical 2109 or 2233 (dolphin)
- Input unit: mm; comparisons in mm.
- Note: SuperShapes in OpenScad by WilliamAAdams, Public Domain, via Thingi10K; STL print coordinates assumed mm for testing; not certified manufacturing dimensions
- Input SHA-256: `9c872fdf2972d13e69835b5c9ad7e955a5b7a04231bcc699f70149b8451e4142`
- Recorded reasons: predominantly triangular planar facets; not reconstructed analytic geometry; source region includes a faceted reference fallback, reduction or omission

![thingi_41521_supershape_bowl — source_only](validation/images/thingi_41521_supershape_bowl.jpg)

</details>

<details>
<summary>42 · thingi_437347_scanned_wooden_moose · F · source_only</summary>

- Source: [thingi_437347_scanned_wooden_moose](https://huggingface.co/datasets/Thingi10K/Thingi10K/resolve/2d5d3b2f3cd3711028ad75b12788c13b25559ec6/raw_meshes/437347.stl)
- License: Creative Commons - Attribution
- Evidence: historical 2109 or 2233 (dolphin)
- Input unit: mm; comparisons in mm.
- Note: Digitized Swedish hand-carved wooden moose sculpture by CreativeTools, Creative Commons - Attribution, via Thingi10K; STL print coordinates assumed mm for testing; not certified manufacturing dimensions
- Input SHA-256: `525eb8c7c1299e3bbf482af129f92fe33b0355e3118a72a080d1f5ad4ae7e937`

![thingi_437347_scanned_wooden_moose — source_only](validation/images/thingi_437347_scanned_wooden_moose.jpg)

</details>

<details>
<summary>43 · thingi_44498_dolphin · C · actual</summary>

- Source: [thingi_44498_dolphin](https://huggingface.co/datasets/Thingi10K/Thingi10K/resolve/2d5d3b2f3cd3711028ad75b12788c13b25559ec6/raw_meshes/44498.stl)
- License: Public Domain
- Evidence: historical 2109 or 2233 (dolphin)
- Input unit: mm; comparisons in mm.
- Note: Dolphin Automata by Brinny, Public Domain, via Thingi10K; STL print coordinates assumed mm for testing; not certified manufacturing dimensions
- Input SHA-256: `28a962f7239e14a9892ef02114b2eac4a2f11a1e1fae6e77a1727518b20ebb60`
- Recorded reasons: not a fully valid closed solid or solid assembly; predominantly triangular planar facets; not reconstructed analytic geometry; source volume unavailable or differs by more than 1%; multi-component identity has not been verified; source region includes a faceted reference fallback, reduction or omission

![thingi_44498_dolphin — actual](validation/images/thingi_44498_dolphin.jpg)

</details>

<details>
<summary>44 · thingi_61585_shamrock_vessel · C · source_only</summary>

- Source: [thingi_61585_shamrock_vessel](https://huggingface.co/datasets/Thingi10K/Thingi10K/resolve/2d5d3b2f3cd3711028ad75b12788c13b25559ec6/raw_meshes/61585.stl)
- License: Creative Commons - Public Domain Dedication
- Evidence: historical 2109 or 2233 (dolphin)
- Input unit: mm; comparisons in mm.
- Note: Shamrock Shot by Landru, Creative Commons - Public Domain Dedication, via Thingi10K; STL print coordinates assumed mm for testing; not certified manufacturing dimensions
- Input SHA-256: `098660efb3c6234154ae8b1a1dbe49c6f73c2c4d8b61fcff54e17c71a4de9867`
- Recorded reasons: not a fully valid closed solid or solid assembly; predominantly triangular planar facets; not reconstructed analytic geometry; sampled bidirectional deviation exceeds tolerance; source volume unavailable or differs by more than 1%; multi-component identity has not been verified; source region includes a faceted reference fallback, reduction or omission

![thingi_61585_shamrock_vessel — source_only](validation/images/thingi_61585_shamrock_vessel.jpg)

</details>

<details>
<summary>45 · nasa_roman_telescope · F · source_only</summary>

- Source: [nasa_roman_telescope](https://raw.githubusercontent.com/nasa/NASA-3D-Resources/11ebb4ee043715aefbba6aeec8a61746fad67fa7/3D%20Printing/Nancy%20Grace%20Roman%20Space%20Telescope/Nancy%20Grace%20Roman%20Space%20Telescope.stl)
- License: NASA repository states resources free and without copyright; NASA usage guidelines apply. Public printable visualization model, not manufacturing CAD. No endorsement.
- Evidence: historical pressure test
- Input unit: mm; comparisons in mm.
- Note: Test assumes STL native print coordinates in millimetres; source does not certify engineering dimensions.
- Input SHA-256: `cda908cfddfacc719a6c0e08720f125009b85b52d138147d2db59a8dbc3b2580`

![nasa_roman_telescope — source_only](validation/images/nasa_roman_telescope.jpg)

</details>

<details>
<summary>46 · nasa_curiosity_rover · C · source_only</summary>

- Source: [nasa_curiosity_rover](https://raw.githubusercontent.com/nasa/NASA-3D-Resources/11ebb4ee043715aefbba6aeec8a61746fad67fa7/3D%20Printing/Curiosity%20Rover%20%28Simplified%29/Curiosity%20%28200uM%29.stl)
- License: NASA repository states resources free and without copyright; NASA usage guidelines apply. Public printable visualization model, not manufacturing CAD. No endorsement.
- Evidence: historical pressure test
- Input unit: mm; comparisons in mm.
- Note: Test assumes STL native print coordinates in millimetres; source does not certify engineering dimensions.
- Input SHA-256: `baf0e822a46bea22b23a7c0bee968f82d4f309b49c53f7e33fa642a0e176fe8a`
- Recorded reasons: not a fully valid closed solid or solid assembly; predominantly triangular planar facets; not reconstructed analytic geometry; multi-component identity has not been verified; one or more assembly source regions use reference facets

![nasa_curiosity_rover — source_only](validation/images/nasa_curiosity_rover.jpg)

</details>

<details>
<summary>47 · nasa_moon_mount_hadley · F · source_only</summary>

- Source: [nasa_moon_mount_hadley](https://raw.githubusercontent.com/nasa/NASA-3D-Resources/11ebb4ee043715aefbba6aeec8a61746fad67fa7/3D%20Printing/Moon%20-%20Mount%20Hadley/Moon%20-%20Mount%20Hadley.stl)
- License: NASA repository states resources free and without copyright; NASA usage guidelines apply. Public printable visualization model, not manufacturing CAD. No endorsement.
- Evidence: historical pressure test
- Input unit: mm; comparisons in mm.
- Note: Test assumes STL native print coordinates in millimetres; source does not certify engineering dimensions.
- Input SHA-256: `e6ded6b87b3515de2aefe423a06e9460c4133246dca1e76fd115af79bc33cae3`

![nasa_moon_mount_hadley — source_only](validation/images/nasa_moon_mount_hadley.jpg)

</details>

<details>
<summary>48 · abb_irb6640_link_3 · F · source_only</summary>

- Source: [abb_irb6640_link_3](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb6600_support/meshes/irb6640/visual/link_3.stl)
- License: Apache-2.0
- Evidence: historical pressure test; no validated output retained
- Input unit: m; comparisons in mm.
- Input SHA-256: `cb8c59550fa4c1f323d44b72ed6317e78a04c7f025809f1488a890acc1fc5119`

![abb_irb6640_link_3 — source_only](validation/images/abb_irb6640_link_3.jpg)

</details>

<details>
<summary>49 · abb_irb6640_link_1 · F · source_only</summary>

- Source: [abb_irb6640_link_1](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb6600_support/meshes/irb6640/visual/link_1.stl)
- License: Apache-2.0
- Evidence: historical pressure test; no validated output retained
- Input unit: m; comparisons in mm.
- Input SHA-256: `9c1a746c364f9a53b3b1383153c336734cea306ff1dcb179adcd576c0e5789e4`

![abb_irb6640_link_1 — source_only](validation/images/abb_irb6640_link_1.jpg)

</details>

<details>
<summary>50 · abb_irb6640_link_2 · Not validated · source_only</summary>

- Source: [abb_irb6640_link_2](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb6600_support/meshes/irb6640/visual/link_2.stl)
- License: Apache-2.0
- Evidence: historical pressure test; no validated output retained
- Input unit: m; comparisons in mm.
- Note: Collected real source file; no verified earlier conversion result is available. It is not counted as a success or failure.
- Input SHA-256: `b549df6c408185bc769895a6fb1084a3913bfd499f8c221966680acedc7753d6`

![abb_irb6640_link_2 — source_only](validation/images/abb_irb6640_link_2.jpg)

</details>

<details>
<summary>51 · abb6700_link2 · F · source_only</summary>

- Source: [abb6700_link2](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb6700_support/meshes/irb6700_200_260/visual/link_2.stl)
- License: Apache-2.0
- Evidence: historical dense guard (new NURBS trial GP8)
- Input unit: m; comparisons in mm.
- Input SHA-256: `8fa044929a731e39b1f30619c4cdbfc6a01120ea5615a577651036566928768f`
- Recorded reasons: not a fully valid closed solid or solid assembly; predominantly triangular planar facets; not reconstructed analytic geometry; sampled bidirectional deviation exceeds tolerance; source volume unavailable or differs by more than 1%; multi-component identity has not been verified; gross source mismatch; no verified reference recovery; source region includes a faceted reference fallback, reduction or omission

![abb6700_link2 — source_only](validation/images/abb6700_link2.jpg)

</details>

<details>
<summary>52 · gp8_link2 · C · actual</summary>

- Source: [gp8_link2](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp8_support/meshes/visual/gp8_link_2_l.stl)
- License: BSD-3-Clause
- Evidence: historical dense guard (new NURBS trial GP8)
- Input unit: m; comparisons in mm.
- Input SHA-256: `521f448f29717011e6a0f89d9f9429b4f95e1439fb6938ee40ed4c4669156272`
- Recorded reasons: predominantly triangular planar facets; not reconstructed analytic geometry; source region includes a faceted reference fallback, reduction or omission

![gp8_link2 — actual](validation/images/gp8_link2.jpg)

</details>

<details>
<summary>53 · gp12_link2 · F · source_only</summary>

- Source: [gp12_link2](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp12_support/meshes/visual/gp12_link_2_l.stl)
- License: BSD-3-Clause
- Evidence: historical dense guard (new NURBS trial GP8)
- Input unit: m; comparisons in mm.
- Input SHA-256: `e4376c5b707348a34cf86acba0ee0233c1221dde98ccc0c13aa14d60cabc8eb8`
- Recorded reasons: not a fully valid closed solid or solid assembly; predominantly triangular planar facets; not reconstructed analytic geometry; sampled bidirectional deviation exceeds tolerance; bounding box exceeds tolerance; source volume unavailable or differs by more than 1%; multi-component identity has not been verified; gross source mismatch; no verified reference recovery; source region includes a faceted reference fallback, reduction or omission

![gp12_link2 — source_only](validation/images/gp12_link2.jpg)

</details>

<details>
<summary>54 · gp180_base · F · source_only</summary>

- Source: [gp180_base](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp180_support/meshes/gp180_120/visual/base_link.stl)
- License: BSD-3-Clause
- Evidence: historical dense guard (new NURBS trial GP8)
- Input unit: m; comparisons in mm.
- Input SHA-256: `1eb84adb0a185cceb11e55a7388385c24cf3b76f50bb3c7bea90319800921ce3`
- Recorded reasons: not a fully valid closed solid or solid assembly; predominantly triangular planar facets; not reconstructed analytic geometry; sampled bidirectional deviation exceeds tolerance; source volume unavailable or differs by more than 1%; multi-component identity has not been verified; gross source mismatch; no verified reference recovery; source region includes a faceted reference fallback, reduction or omission

![gp180_base — source_only](validation/images/gp180_base.jpg)

</details>

<details>
<summary>55 · nist_cmu_scanner_potentiometer_sleeve · A · actual</summary>

- Source: [nist_cmu_scanner_potentiometer_sleeve](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/scanner/potentiometer_sleeve.hh.sat.stp)
- License: NIST public domain
- Evidence: historical actual output 2234
- Input unit: mm; comparisons in mm.

![nist_cmu_scanner_potentiometer_sleeve — actual](validation/images/nist_cmu_scanner_potentiometer_sleeve.jpg)

</details>

<details>
<summary>56 · nist_cmu_scanner_support_frame · A · actual</summary>

- Source: [nist_cmu_scanner_support_frame](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/scanner/support_frame.hh.sat.stp)
- License: NIST public domain
- Evidence: historical actual output 2234
- Input unit: mm; comparisons in mm.

![nist_cmu_scanner_support_frame — actual](validation/images/nist_cmu_scanner_support_frame.jpg)

</details>

<details>
<summary>57 · nist_spectrometer_block_144882 · B · actual</summary>

- Source: [nist_spectrometer_block_144882](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/spectrometer/main_blocka_new.hh.sat.stp)
- License: NIST public-domain repository
- Evidence: 2355 actual re-run
- Input unit: mm; comparisons in mm.
- Note: CAD-derived mesh; .002 mm / .08 rad
- Input SHA-256: `07e5037c50ab09b949b988d61222c0f2ede4e6a09081ee120908ec7d42e8c302`

![nist_spectrometer_block_144882 — actual](validation/images/nist_spectrometer_block_144882.jpg)

</details>

<details>
<summary>58 · gp8_local_spline_1 · C · actual</summary>

- Source: [gp8_local_spline_1](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp8_support/meshes/visual/gp8_link_2_l.stl)
- License: BSD-3-Clause
- Evidence: NURBS trial: isolated true source patch, open reference only
- Input unit: mm; comparisons in mm.
- Note: A 40-triangle surface patch selected from the original GP8 link 2 mesh, not the complete component; original source unit m, normalized to mm.
- Input SHA-256: `5b780bc729ee444c6f60f0b24774fda777e928528cb4863e8e69f54fb6fab698`
- Recorded reasons: not a fully valid closed solid or solid assembly; source is not a closed oriented volume; source volume unavailable or differs by more than 1%; multi-component identity has not been verified

![gp8_local_spline_1 — actual](validation/images/gp8_local_spline_1.jpg)

</details>

## FBX hierarchy and placement

The five solids in the real NIST scanner CAD were meshed separately at their original placements (FBX grouping and names are test data, not a native manufacturer FBX). 96,898 triangles yielded 130 STEP CAD faces, five closed solids, zero free edges and zero invalid faces; individual grades: 4 A + 1 B, assembly B, 60.85 s, total volume error 0.015233%. Three public Assimp ASCII 7.5 scenes and one native binary FBX tested hierarchy, mirroring, rotation pivots, duplicate/Unicode names and file units; all 13 original occurrences matched the world coordinates independently read by Assimp, with maximum vertex difference 0.000016 mm. These are format regressions, not mechanical-model success rates.

## Genuine NURBS fallback

The real GP8 industrial casting (20,428 triangles) remains a closed exact-facet C reference, not successful reverse engineering. A real local nonplanar patch of 40 source triangles was converted to one native B-spline surface; local bidirectional sampled errors were 0.037324 / 0.037342 mm. It is an open C reference, not a complete solid. Prefer analytic surfaces, then source-supported smooth surfaces, then facets as the last reference option.

## Limitations

- Geometric errors are deterministic bidirectional sampled estimates, not a continuous Hausdorff proof. Check source units. Manufacturer visualization meshes are not original manufacturing CAD.
- Different mesh densities of the same model are separate inputs, not distinct manufactured parts. Historical results not fully retained cannot be regarded as current successes.
- All data follow their declared source licenses; images are for public technical validation. NASA resources follow their usage guidelines, without implying endorsement or certification.

## Strict failure triage

Of the 22 core C-grade industrial parts, five inputs were nonclosed meshes and 17 had local source-resolution conflicts where the lower bound on sagitta for coaxial/concentric circles exceeded 0.05 mm (18 distinct cases, because the groups overlap). This is local source evidence, not proof that the entire model cannot improve or that nominal design dimensions are known. IRB120, D500, GP50 and GP8 were prioritized for strict repair without relaxing tolerances. See [Failure triage records](validation/strict_failure_triage.json).


## Follow-up: Source-preserving components and measured NURBS

All rows below reuse the original sources linked above. The new comparison images are generated by independently reading the actual new STEP files, not by drawing the STL twice. Current strict tolerance remains **0.05 mm**. Closed reference solids and partial surface recovery do not become A/B if analytic or mixed-surface fidelity is insufficient. Prior rows are historical baselines, not overwritten.

| Source case | Baseline native faces / solids / grade | Retest native faces / solids / free edges / grade | Strict max sampled deviation (mm) | Detail |
| --- | --- | --- | ---: | --- |
| Motoman D500 link 2 | 4936 / 0 / C | 4635 / 5 / 0 / C | individually source-verified | Five independently positive, original STL components retained in native XDE assembly. Exact faceted residuals remain. |
| Motoman GP8 wrist | 636 / 1 / C | 392 / 1 / 0 / C | 0.06518 | Two actual source-measured periodic B-spline faces, no false filling. Strict deviation still exceeds threshold. |
| ABB IRB120 wrist | 99 / 0 / C | 132 / 1 / 0 / C | 0.06817 | Bounded sharper segmentation recovered a valid closed solid without increasing tolerance; 0.4372% volume error. |
| Motoman GP12 wrist | 14 / 1 / A | 14 / 1 / 0 / A | 0.04926 | Verified A regression retained. |
| NIST scanner assembly (STL) | 142 / 4 / C | 142 / 4 / 394 / F | 0.03917 | 116742 input triangles, all 5 source occurrences detected, only 4 closed verified. The remaining 79434-triangle positive component has an open shell. Failed assembly, even though sampled exterior error is small. |

**D500 actual comparison: five source components.**

![Recorded geometric evidence: d500_stl_parts_0045](validation/images/d500_stl_parts_0045.jpg)

**GP8 actual comparison: source-preserving NURBS.**

![Recorded geometric evidence: gp8_strict_0045](validation/images/gp8_strict_0045.jpg)

**IRB120 actual comparison: closed topology.**

![Recorded geometric evidence: irb120_retry_0045](validation/images/irb120_retry_0045.jpg)

The GP8 source contains intersecting projected near-planar triangles. A seemingly closed candidate obtained by filling the free triangular loop was rejected because its area was already covered by native geometry. Source triangle multiplicity is now preserved, even when this requires more planar reference faces. For the curved bands, source radial rays produce native quadratic periodic B-splines and the local source check uses spatial and native-face witnesses. These are reference improvements, not a declaration that all curves or dimensions were recovered as design-intent CAD.

[Independent retest metrics](validation/retest_source_components.json)

**Metric clarification:** Legacy STL API `brep_rms_mm` describes the reconstruction-time fit/evaluation (for split STL, the maximum per-component pre-export metric). The independent actual STEP `delivery_audit.deviation` is a different and more conservative measure; all strict grades and figures in this report use actual STEP readback. A bounded complete native assembly may remain grade C when strict geometric tolerance is not met. A missing, unclosed or materially mismatched occurrence remains F. No A/B threshold was relaxed.


### Recovered NIST scanner STL assembly

The source is the same 116,742-triangle metric STL derived from the public [NIST engineering CAD archive, scanner assembly](https://github.com/usnistgov/engineering-design-models/blob/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/scanner-2/scanner-all.hh.sat.stp). The previously open 79,434-triangle fourth positive source component was reconstructed separately using **only STL vertices and source connectivity**. The original CAD was read separately afterwards for independent verification, not used to generate the recovered shape.

| Actual STEP readback | Source triangles | CAD faces | Valid solids | Free edges | Grade | Max two-way sample (mm) | Time (s) |
| --- | ---: | ---: | ---: | ---: | --- | ---: | ---: |
| Fourth part, previous failed trial | 79434 | 82 | 0 | 394 | C | 0.03864 | — |
| Fourth part, source-constrained profiles and holes | 79434 | 38 | 1 | 0 | B | 0.00739 | 24.83 |
| Complete assembly, previous trial | 116742 | 142 | 4 | 394 | F | 0.03917 | 120.98 |
| Complete assembly, recovered | 116742 | 98 | 5 | 0 | B | 0.01026 | 104.41 |

All five source occurrences were independently checked at their original placements. The recovered assembly has a 0.0230% volume difference relative to the supplied mesh and zero invalid faces. Actual native curves and holes are retained, not an exact-triangle fallback. The original native CAD for the fourth part (53 faces) was independently compared against the recovered STEP (38 faces): worst sampled CAD-to-CAD deviation 0.00338 mm, volume difference 0.0611%, bounding box difference below 0.000001 mm. Both directions use separate actual native tessellation, not the source STL reused as a picture. These are sampled checks, not manufacturing certification.

![Recorded geometric evidence: nist_lens_component4_recovered_0046](validation/images/nist_lens_component4_recovered_0046.jpg)

![Recorded geometric evidence: nist_scanner_stl_recovered_0046](validation/images/nist_scanner_stl_recovered_0046.jpg)

[Original native CAD comparison metrics](validation/nist_original_cad_comparison.json)

**Additional reference-only retests (not A/B successes).** The GP8 originally had 636 source triangles, now 389 retained native faces (including two real B-splines), one closed solid, zero free edges, max sample 0.06518 mm. GP50 1188→384 faces, one closed solid, 0.06124 mm. SDA10F 1074→229 faces, two closed solids, 0.08434 mm. AR2010 1558→659 faces, one closed solid, 0.08316 mm. These remain C and exceed the strict maximum; face count reduction is not an accuracy claim.

![Recorded geometric evidence: gp8_final_0046](validation/images/gp8_final_0046.jpg)

![Recorded geometric evidence: motoman_sda10f_wrist_retest_0046](validation/images/motoman_sda10f_wrist_retest_0046.jpg)

![Recorded geometric evidence: motoman_gp50_wrist_retest_0046](validation/images/motoman_gp50_wrist_retest_0046.jpg)

![Recorded geometric evidence: motoman_ar2010_wrist_retest_0046](validation/images/motoman_ar2010_wrist_retest_0046.jpg)


<a id="phase-5"></a>

## Phase 5: topology-preserving cleanup, source-supported blind bores and mixed planar blends

**Regression:** all 55 modules / 315 tests passed on Linux with OCP 8; Windows packaging remains unverified.

**Three newly verified A conversions (two real CAD sources, with one tool tested separately as STL and FBX), alongside reference and failed cases.** Source mesh and STEP images were rendered from actual files. These trials are archived individually and are not counted again in the initial 58 historical records. CAD-derived STL/FBX inputs are identified; original CAD is used only for mesh generation and independent post-conversion comparison, not reverse fitting. The 0.05 mm bidirectional sampling, volume, closure and component identity gates are unchanged; this is not a continuous Hausdorff proof or manufacturing certification.

- **Real tiny-triangle cleanup defect:** the 48-triangle screwdriver shaft in the CAD-derived FBX was originally closed. A fixed cleanup threshold wrongly removed two positive-area triangles of about 8.70e-11 mm², making it open. Retain positive-area slivers only where original edge incidence is closed and deletion would break closure; genuine zero-area facets are still removed. No guessing or hole filling. Native STEP: 90 faces, 2/2 original parts individually A, zero free edges, maximum sampled error 0.004999 mm; independent post-conversion native CAD comparison 0.002910 mm. The same screwdriver's flattened STL was initially C with 65 faces, one solid and an open shell. After preserving slivers, 11,124 triangles yielded 66 native faces, 2/2 positive closed source components independently verified, zero free edges, max deviation 0.00748 mm, 13.59 s (A). STL has no object hierarchy; none is invented.
- **Fragmented blind-hole walls:** rejoin split walls using complete source end rings and actual adjacent surfaces. Measured source-mesh rays generate compact periodic B-splines rather than guessed cylinders, subject to strict local source verification. Reuse native curved edges only with complete ring correspondence and real planar support; preserve other holes, do not merge overlapping source triangles. GP8 remains C, not a complete analytic recovery.
- **Mixed planes and dense fillets:** two large linkage-arm planes (only two triangles each) were misidentified as cylinders due to dense small fillet triangles, producing a 0.313 mm deviation. Area and strict coplanar adjacency recover measured planes and refit neighboring fillets; only independently reloaded STEP-supported trims are kept. The result has 107 native faces, max deviation 0.01957 mm and no invalid faces, but 1,507 free edges: C, not closed. Both the earlier failed candidate and exact-facet fallback are retained in the table.
- **GP50:** same-source baseline and candidate in the current environment both remain C435 with max 0.062885 mm. The historical phase-4 result of 384 faces remains recorded. Timing outside equivalent conditions is not an improvement claim. The through-hole branch does not apply harmful global tightening.

[Machine-readable actual results, sources, hashes, component and original-CAD comparisons](validation/phase_0058_results.json)

| Source | Triangles | Native faces | Solids | Free edges | Grade | Max sampled mm | Seconds | Evidence |
| --- | ---: | ---: | ---: | ---: | --- | ---: | ---: | --- |
| [NIST spectrometer rear plate](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/spectrometer/rear_plate_36.hh.sat.stp) | 9,204 | 60 | 1 | 0 | A | 0.000237 | 1.82 | [actual comparison](validation/images/phase5_nist_rear_plate.jpg) |
| [NIST flathead screwdriver FBX](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/Tools/5mm_flathead_screwdriver.hh.sat.stp) | 36,088 | 90 | 2 | 0 | A | 0.004999 | 18.31 | [actual comparison](validation/images/phase5_nist_screwdriver_fbx.jpg) |
| [NIST spectrometer linkage arm initial fallback](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/spectrometer/main_linkage_arm_6a_scaled_unpositioned_front.hh.sat.stp) | 10,942 | 10,942 | 1 | 0 | C | 0.000000 | 44.90 | [actual comparison](validation/images/phase5_nist_linkage_arm_exact.jpg) |
| [NIST spectrometer linkage arm native reference](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/spectrometer/main_linkage_arm_6a_scaled_unpositioned_front.hh.sat.stp) | 10,942 | 107 | 0 | 1507 | C | 0.019569 | 10.42 | [actual comparison](validation/images/phase5_nist_linkage_arm_native.jpg) |
| [NIST flathead screwdriver STL](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/Tools/5mm_flathead_screwdriver.hh.sat.stp) | 11,124 (11,122 retained) | 65 | 1 | 0 | C | 0.007006 | 49.38 | [actual comparison](validation/images/phase5_nist_screwdriver_stl.jpg) |
| [NIST flathead screwdriver STL recovered](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/Tools/5mm_flathead_screwdriver.hh.sat.stp) | 11,124 | 66 | 2 | 0 | A | 0.007478 | 13.59 | [actual comparison](validation/images/phase5_nist_screwdriver_stl_recovered.jpg) |
| [abb_irb4400_support/meshes/irb4400l_30_243/visual/link_3.stl](https://github.com/ros-industrial/abb/blob/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb4400_support/meshes/irb4400l_30_243/visual/link_3.stl) | 2,860 | 2,304 | 3 | 0 | C | 0.026504 | 45.49 | [actual comparison](validation/images/phase5_006-038.jpg) |
| [abb_irb4400_support/meshes/irb4400l_30_243/visual/link_4.stl](https://github.com/ros-industrial/abb/blob/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb4400_support/meshes/irb4400l_30_243/visual/link_4.stl) | 1,542 | 623 | 3 | 0 | C | 0.024514 | 106.26 | [actual comparison](validation/images/phase5_006-039.jpg) |
| [abb_irb6700_support/meshes/irb6700/visual/link_5.stl](https://github.com/ros-industrial/abb/blob/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb6700_support/meshes/irb6700/visual/link_5.stl) | 3,008 | 1,761 | 0 | 2817 | C | 0.077055 | 42.06 | [actual comparison](validation/images/phase5_006-070.jpg) |
| [abb_irb7600_support/meshes/irb7600/visual/link_6.stl](https://github.com/ros-industrial/abb/blob/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb7600_support/meshes/irb7600/visual/link_6.stl) | 2,322 | 576 | 1 | 0 | C | 0.006541 | 13.75 | [actual comparison](validation/images/phase5_006-085.jpg) |
| [Yaskawa GP8 wrist](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp8_support/meshes/visual/gp8_link_6_t.stl) | 636 | 330 | 1 | 0 | C | 0.058613 | 45.17 | [actual comparison](validation/images/phase5_gp8_wrist.jpg) |
| [Yaskawa GP50 wrist](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp50_support/meshes/gp50/visual/link_6_t.stl) | 1,188 | 435 | 1 | 0 | C | 0.062885 | 75.15 | [actual comparison](validation/images/phase5_gp50_wrist.jpg) |

![Recorded geometric evidence: phase5_nist_rear_plate](validation/images/phase5_nist_rear_plate.jpg)

![Recorded geometric evidence: phase5_nist_screwdriver_fbx](validation/images/phase5_nist_screwdriver_fbx.jpg)

![Recorded geometric evidence: phase5_gp8_wrist](validation/images/phase5_gp8_wrist.jpg)

![Recorded geometric evidence: phase5_nist_linkage_arm_native](validation/images/phase5_nist_linkage_arm_native.jpg)

![Recorded geometric evidence: phase5_nist_screwdriver_stl_recovered](validation/images/phase5_nist_screwdriver_stl_recovered.jpg)

Previous NIST scanner assembly regression on the final candidate retained 98 native faces, all five valid closed solids, zero free/invalid edges and exactly the same 0.010255 mm worst sampled deviation (B).

All other measured references and prior failed cases remain in the machine-readable report. A/B are not asserted for open surfaces, invalid topology, unrecovered source geometry, or exact triangle fallbacks.

<a id="phase-6"></a>

## Phase 6: complete measured ring profiles, medium-density intersecting bores, and conservative native reference repair

This phase adds real NIST engineering benchmarks and public FreeCAD Library mechanical, piping and assembly data. Original STEP is used only to derive independent mesh input and compare after conversion, not to identify mesh surfaces. Density variants of the same bellows are stress tests, not different physical parts. All A/B results retain strict independent readback, bidirectional sampling, volume, closure and source-component identity; C/F do not count as successes.

**Key fixes:** (1) Revolve complete measured coaxial source rings only after exact meridian reconstruction, full triangle coverage and bidirectional validation, preserving actual cones, cylinders and planes. The failed 13,004-triangle bellows recovers to 35 CAD faces (A); 82,160 and 407,440 triangles from the same CAD also pass. (2) Permit medium-density (5,000–10,000 triangles) intersecting-cylinder partitions only with verified complete ring support. The PVC tee improves from C1106 faces, zero solids and 715 free edges to A32 faces, one closed solid and zero free edges. (3) Restore an otherwise untessellatable trim only when uniquely matched to a source-supported native linkage surface; retain orientation-conflicting facets in groups rather than deleting them. C107 free edges reduce from 1,507 to 443, still open.

[Phase 6 actual metrics, pinned sources, licenses, attribution, original CAD and per-component identity](validation/phase_0063_results.json)

| Source | Triangles | Native faces | Solids | Free edges | Grade | Max sampled mm | Seconds | Evidence |
| --- | ---: | ---: | ---: | ---: | --- | ---: | ---: | --- |
| [NIST spectrometer bellows initial](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/spectrometer/bellow_lower.hh.sat.stp) | 13,004 | 13,004 | 1 | 0 | C | 0.000000 | 47.23 | [actual comparison](validation/images/phase6_bellows_before.jpg) |
| [NIST spectrometer bellows recovered](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/spectrometer/bellow_lower.hh.sat.stp) | 13,004 | 35 | 1 | 0 | A | 0.002009 | 2.26 | [actual comparison](validation/images/phase6_bellows_recovered.jpg) |
| [Same NIST bellows, 82,160 triangles](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/spectrometer/bellow_lower.hh.sat.stp) | 82,160 | 35 | 1 | 0 | A | 0.002009 | 3.78 | [actual comparison](validation/images/phase6_bellows_dense_82160.jpg) |
| [Same NIST bellows, 407,440 triangles, initial F](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/spectrometer/bellow_lower.hh.sat.stp) | 407,440 | 801 | 0 | 1709 | F | 0.144091 | 18.09 | [source only](validation/images/phase6_bellows_407440_failed.jpg) |
| [Same NIST bellows, 407,440 triangles, recovered](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/spectrometer/bellow_lower.hh.sat.stp) | 407,440 | 35 | 1 | 0 | A | 0.002009 | 11.15 | [actual comparison](validation/images/phase6_bellows_407440_recovered.jpg) |
| [NIST bearing post](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/spectrometer/bearing_post_56_front.hh.sat.stp) | 6,356 | 21 | 1 | 0 | A | 0.000751 | 1.28 | [actual comparison](validation/images/phase6_bearing_post.jpg) |
| [NIST motor sleeve](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/scanner/motor_sleeve.hh.sat.stp) | 852 | 10 | 1 | 0 | A | 0.005892 | 0.53 | [actual comparison](validation/images/phase6_motor_sleeve.jpg) |
| [NIST spectrometer linkage arm partial topology](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/spectrometer/main_linkage_arm_6a_scaled_unpositioned_front.hh.sat.stp) | 10,942 | 107 | 0 | 443 | C | 0.019569 | 18.47 | [actual comparison](validation/images/phase6_linkage_reference.jpg) |
| [FreeCAD Library DN15 FIG130 threaded tee](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Pipes%20and%20tubes/DN15_FIG_130.step) | 2,548 | 7 | 1 | 0 | A | 0.004938 | 6.87 | [actual comparison](validation/images/phase6_freecad_dn15.jpg) |
| [FreeCAD Library PVC Tee 32mm initial](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Pipes%20and%20tubes/PVC%20Tee%2032mm.step) | 6,768 | 1,106 | 0 | 715 | C | 0.004996 | 59.66 | [actual comparison](validation/images/phase6_freecad_pvc_tee_before.jpg) |
| [FreeCAD Library PVC Tee 32mm recovered](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Pipes%20and%20tubes/PVC%20Tee%2032mm.step) | 6,768 | 32 | 1 | 0 | A | 0.004996 | 5.18 | [actual comparison](validation/images/phase6_freecad_pvc_tee_recovered.jpg) |
| [FreeCAD Library mini vacuum pump](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electrical%20Parts/Motors/Vacuum%20Pump/Mini%20vacuum%20pump.step) | 27,978 | 226 | 7 | 0 | A | 0.008131 | 31.09 | [actual comparison](validation/images/phase6_freecad_vacuum_pump.jpg) |

**Source attribution:** NIST Engineering Design Models (public metric CAD benchmarks); FreeCAD Library community assets [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/): PVC Tee 32mm — Javier Castellanos ([original contribution](https://github.com/FreeCAD/FreeCAD-library/commit/13d7ff5be0d68af9acbdd6ab93b6c0ab223f6bb6)); DN15 FIG130 — Tarzanete ([original contribution](https://github.com/FreeCAD/FreeCAD-library/commit/4e7648b4dc613df58a0a437cc8255fa7b6d2884a)); mini vacuum pump — OpenScout community part uploaded by Charles Fox ([contribution](https://github.com/FreeCAD/FreeCAD-library/commit/6ca91d1dc7aeedc40d40b4d37e65163b332941db)), with no separate author identified in the original STEP metadata. Subsequent contributions are identified in the structured records. Derived mesh/FBX inputs and modifications are disclosed; these are not certified manufacturer catalog dimensions.

![Recorded geometric evidence: phase6_bellows_recovered](validation/images/phase6_bellows_recovered.jpg)

![Recorded geometric evidence: phase6_bellows_407440_recovered](validation/images/phase6_bellows_407440_recovered.jpg)

![Recorded geometric evidence: phase6_linkage_reference](validation/images/phase6_linkage_reference.jpg)

![Recorded geometric evidence: phase6_freecad_pvc_tee_recovered](validation/images/phase6_freecad_pvc_tee_recovered.jpg)

![Recorded geometric evidence: phase6_freecad_vacuum_pump](validation/images/phase6_freecad_vacuum_pump.jpg)

Failure diagnosis: the first 407,440-triangle attempt hit the previous low source-ring budget and yielded F (not a usable model). Increasing the finite ring limit to 512 retains complete ring coverage and independent solid validation, without relaxing deviation. Looser linkage sewing created an untessellatable native cylinder trim and was rejected; only the uniquely matched native face was restored and independently read back as C, still requiring closure.

Final candidate real regression: the 116,742-triangle NIST scanner assembly remains B, 98 native faces, 5/5 valid closed solids, zero free edges and invalid faces, max sampled deviation unchanged at 0.010255 mm.

<a id="phase-7"></a>

## Phase 7: exact dense tangent interfaces and measured partial coaxial surfaces

**Real failure repair:** recover tangent cylinders, cones and tori from independent source end rings, including an exact cylinder–torus–cylinder elbow. Adjacent tangent surfaces in dense meshes are no longer wrongly merged. Complete partition coverage and independent STEP readback are required. Inputs are metric STL or part-derived FBX from public FreeCAD Library CAD; the original CAD is only used for subsequent comparison, not mesh reconstruction. All F/C outcomes remain explicit.

[Actual results, provenance, license, component identity, CAD comparison and final regression](validation/phase_0066_results.json)

| Source | Triangles | CAD faces | Solids | Free edges | Grade | Max sampled mm | Seconds | Evidence |
| --- | ---: | ---: | ---: | ---: | --- | ---: | ---: | --- |
| [PVC 90° elbow initial](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Pipes%20and%20tubes/PVC%2090d%20Elbow%2032mm.step) | 90,390 | — | — | — | F | — | 54.52 | [source only](validation/images/phase7_pvc_elbow_before.jpg) |
| [PVC 90° elbow recovered](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Pipes%20and%20tubes/PVC%2090d%20Elbow%2032mm.step) | 90,390 | 22 | 1 | 0 | A | 0.016516 | 6.95 | [actual comparison](validation/images/phase7_pvc_elbow.jpg) |
| [DN15 stamped flange initial](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Pipes%20and%20tubes/DN15_Stamped_Flange.step) | 73,766 | — | — | — | F | — | — | [source only](validation/images/phase7_dn15_flange_before.jpg) |
| [DN15 stamped flange recovered](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Pipes%20and%20tubes/DN15_Stamped_Flange.step) | 73,766 | 19 | 1 | 0 | A | 0.045479 | 10.35 | [actual comparison](validation/images/phase7_dn15_flange.jpg) |
| [Gearmotor flattened STL](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electrical%20Parts/Motors/DC%20motor/Yellow_gearmotor/L_shape/Yellow_gearmotor_L.step) | 11,974 | 199 | 3 | 0 | C | 0.007553 | 9.11 | [actual comparison](validation/images/phase7_gearmotor_flat.jpg) |
| [Gearmotor six-body FBX](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electrical%20Parts/Motors/DC%20motor/Yellow_gearmotor/L_shape/Yellow_gearmotor_L.step) | 11,974 | 122 | 6 | 0 | A | 0.004980 | 59.93 | [actual comparison](validation/images/phase7_gearmotor_fbx.jpg) |
| [Pneumatic cylinder flattened STL](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Cylinders/PM-25-100-CYLINDER.STEP) | 13,786 | 397 | 0 | 3,490 | F | 2.174195 | 13.01 | [source only](validation/images/phase7_pneumatic_flat.jpg) |
| [Pneumatic cylinder four-body FBX baseline](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Cylinders/PM-25-100-CYLINDER.STEP) | 13,786 | 12,878 | 4 | 0 | C | 0.004762 | 170.11 | [actual comparison](validation/images/phase7_pneumatic_fbx_before.jpg) |
| [Piston rod initial](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Cylinders/PM-25-100-CYLINDER.STEP) | 2,802 | 2,802 | 1 | 0 | C | 0.000000 | 13.34 | [actual comparison](validation/images/phase7_pneumatic_rod_before.jpg) |
| [Piston rod recovered](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Cylinders/PM-25-100-CYLINDER.STEP) | 2,802 | 17 | 1 | 0 | A | 0.008834 | 1.87 | [actual comparison](validation/images/phase7_pneumatic_rod.jpg) |
| [500 L tank reference](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Pipes%20and%20tubes/Water%20tank%20500L%20flat.step) | 37,356 | 713 | 0 | 12,171 | C | 0.082832 | 31.54 | [actual comparison](validation/images/phase7_tank500l_reference.jpg) |
| [MGN15 linear slide](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Mechanical%20Parts/Bearings/linear_bearings/LinearSlide-MGN15x-Block.step) | 33,804 | 126 | 0 | 566 | F | 0.307641 | 8.83 | [source only](validation/images/phase7_linear_slide.jpg) |
| [Pneumatic cylinder four-body FBX final](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Cylinders/PM-25-100-CYLINDER.STEP) | 13,786 | 10,093 | 4 | 0 | C | 0.008765 | 144.05 | [actual comparison](validation/images/phase7_pneumatic_fbx_after.jpg) |

**Source attribution:** FreeCAD Library community assets [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/); PVC elbow — [Javier Castellanos](https://github.com/FreeCAD/FreeCAD-library/commit/13d7ff5be0d68af9acbdd6ab93b6c0ab223f6bb6); DN15 stamped flange — [Tarzanete](https://github.com/FreeCAD/FreeCAD-library/commit/4e7648b4dc613df58a0a437cc8255fa7b6d2884a); gearmotor — OpenScout part uploaded by [Charles Fox](https://github.com/FreeCAD/FreeCAD-library/commit/6ca91d1dc7aeedc40d40b4d37e65163b332941db), original designer not separately identified. Other contributions are in the structured JSON. Public community models do not certify manufacturer dimensions. Images compare actual source mesh with actual reloaded STEP.

**Important distinction:** the flattened gearmotor STL recovers only 3/6 original parts; the same real CAD derived as separate FBX objects preserves 6/6, demonstrating the benefit of explicit object grouping over flattened meshes. The cylinder FBX retains 4/4 original objects, total faces 12,878→10,093, with native piston-rod surfaces; two objects still use entirely faceted fallback (C, not successful). The isolated rod improves from C 2,802 facets to A 17 native faces. Tank and linear slide remain unclosed. Unfinished HVAC is not a success.

Post-conversion original CAD comparison: PVC elbow 22 original and 22 reconstructed faces, max sampled difference 0.00346 mm and relative volume difference ≈2.91e-8; flange 19 original and 19 reconstructed faces, 0.00979 mm and ≈5.05e-8; rod 22→17 faces, 0.00323 mm. Independent original CAD evidence does not replace source-mesh acceptance.

![Recorded geometric evidence: phase7_pvc_elbow](validation/images/phase7_pvc_elbow.jpg)

![Recorded geometric evidence: phase7_dn15_flange](validation/images/phase7_dn15_flange.jpg)

![Recorded geometric evidence: phase7_gearmotor_fbx](validation/images/phase7_gearmotor_fbx.jpg)

![Recorded geometric evidence: phase7_pneumatic_rod](validation/images/phase7_pneumatic_rod.jpg)

![Recorded geometric evidence: phase7_pneumatic_fbx_after](validation/images/phase7_pneumatic_fbx_after.jpg)

<a id="phase-8"></a>

## Phase 8: crossed bore assembly, measured profiles and original signed cavities

**Real failure repair:** no longer discard small source facets of intersecting bores or interrupted cones; reconstruct using exact measured cylindrical support, adjacency and local linear meridians. Large-tank global measured profiles require complete triangle allocation; planar cap and ring triangles are excluded from cones. Each source triangle centroid and all three edge midpoints receive independent error checks. The slide block's hexagonal ends use independent adjacent planes and measured tangent cylinders, original negatively oriented cavities are strictly matched, and 0.001 mm native sewing is verified after export. The 0.05 mm A/B threshold is unchanged.

[Structured actual results, real sources, source/STEP hashes, per-object/shell verification and regression](validation/phase_0069_results.json)

| Source | Triangles | Native faces | Solids | Free edges | Grade | Max sampled mm | Seconds | Evidence |
| --- | ---: | ---: | ---: | ---: | --- | ---: | ---: | --- |
| [Pneumatic assembly four-body FBX](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Cylinders/PM-25-100-CYLINDER.STEP) | 13,786 | 92 | 4 | 0 | A | 0.008765 | 10.18 | [actual comparison](validation/images/phase8_pneumatic_fbx_native.jpg) |
| [Cylinder end Part 2, cylindrical and conical patches](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Cylinders/PM-25-100-CYLINDER.STEP) | 4,500 | 49 | 1 | 0 | A | 0.006344 | 4.33 | [actual comparison](validation/images/phase8_pneumatic_part2.jpg) |
| [Cylinder end Part 4, crossed bores](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Cylinders/PM-25-100-CYLINDER.STEP) | 5,572 | 23 | 1 | 0 | A | 0.006432 | 3.56 | [actual comparison](validation/images/phase8_pneumatic_part4.jpg) |
| [500 L tank](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Pipes%20and%20tubes/Water%20tank%20500L%20flat.step) | 37,356 | 30 | 1 | 0 | A | 0.008672 | 11.96 | [actual comparison](validation/images/phase8_tank500l_native.jpg) |
| [MGN15 linear guide block](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Mechanical%20Parts/Bearings/linear_bearings/LinearSlide-MGN15x-Block.step) | 33,804 | 132 | 1 | 0 | B | 0.003423 | 16.03 | [actual comparison](validation/images/phase8_linear_slide_native.jpg) |
| [Large HVAC transition](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/HVAC/Ducts/Rectangular/Conections/Radius_elbow_transition.step) | 670,830 | — | — | — | F | — | 300.00 | [source only](validation/images/phase8_hvac_large_timeout.jpg) |

**Before and after:** complete cylinder FBX C 12,878 (170.11 s) → C 10,093 (144.05 s) → A 92 (10.18 s), four identities and placements individually verified. Tank C713 faces / 12,171 free edges / 0.08283 mm → A30 native faces / zero free edges. MGN15 block F126 faces / 566 free edges / 0.30764 mm → B132 native faces / zero free edges, retaining one outer shell and one actual closed inward cavity; post-conversion bidirectional maximum sampled difference against the original 178-face CAD is 0.00074 mm. Actual HVAC three-piece 670,830-triangle input timed out at 300 s with no STEP, not a success. GP8 remains C and comparable to the earlier C result; time is affected by the bounded surface-fallback budget.

**Source attribution:** [FreeCAD Library CC BY 3.0](https://creativecommons.org/licenses/by/3.0/); fixed source STEP revisions, original authors and contribution history are in the structured records. Original CAD is used only to derive meshes and compare after conversion. FBX derives from original solid groups, not native manufacturer FBX.

**Post-conversion CAD comparison:** tank 30 original and 30 reconstructed faces, max sampled difference 0.00250 mm, relative volume difference ≈5.1e-10. Individual original CAD comparisons for the four cylinder parts are in JSON. The right side of each actual comparison is a genuine reloaded STEP.

![Recorded geometric evidence: phase8_pneumatic_fbx_native](validation/images/phase8_pneumatic_fbx_native.jpg)

![Recorded geometric evidence: phase8_tank500l_native](validation/images/phase8_tank500l_native.jpg)

![Recorded geometric evidence: phase8_linear_slide_native](validation/images/phase8_linear_slide_native.jpg)

![Source only: phase8_hvac_large_timeout](validation/images/phase8_hvac_large_timeout.jpg)

<a id="phase-9"></a>

## Phase 9: dense measured native freeform body

**Real freeform reconstruction.** When analytic fitting fragments a freeform surface into many candidates, use bounded measured-source charts: actual vertices, triangle centroids, all edge midpoints and piecewise boundary samples constrain sparse cubic tensor B-splines. Verify positive single-valued UV charts and original closed topology, share source-indexed edges and support multiple loops and holes. Sweep measured source profiles only when supported (differently sampled ends also require proof). Do not guess wall thickness, holes or placement. Select production A/B only after exporting and independently reloading actual STEP. Serial per-face meshing of complex splines uses identical deflection and angle precision to avoid audit-process OOM, without discarding faces.

[Structured records, source SHA, actual STEP readback and regression](validation/phase_0071_results.json)

| Source | Source triangles | Native CAD faces | Closed solids | Free edges | Grade | Max sampled deviation mm | Time s | Route |
| --- | ---: | ---: | ---: | ---: | --- | ---: | ---: | --- |
| HVAC frame | 32 | 10 | 1 | 0 | A | 0.000000 | 0.33 | Production CLI |
| HVAC inner duct | 277,742 | 15 | 1 | 0 | B | 0.009593 | 218.79 | Production CLI, [actual comparison](validation/images/phase9_hvac_body2_production.jpg) |
| HVAC outer duct | 393,056 | 2,993 | 1 | 0 | C | 0.032404 | 285.70 | Separate candidate trial, not this production feature |

The second component originally contained 15 CAD faces: 7 planes, 4 B-splines and 4 offset surfaces. Output: 7 planes + 8 B-splines, one independently closed solid, 1,699 shared source-indexed topology edges, zero free edges, zero invalid faces, complete source coverage, no faceted fallback. A candidate was previously classified C at 0.052743 mm, above the 0.05 mm gate; tighter source fitting and boundary restrictions yield actual production max bidirectional sample 0.009593 mm and relative volume difference 0.0224%. Later independent original CAD comparison (not used in fitting) has max sampled difference 0.016256 mm, with separate 0.01/0.005 mm tessellation precisions; sampled evidence only.

The outer component's real long triangle chords differ from the smooth original source curves by up to about 1 mm. A separate experiment retained 2,953 exact source triangles plus 40 native reconstructed faces, yielding a closed STEP with no free edges, but predominantly facets by count: C reference only. The main path does not include this facet experiment. **Complete 670,830-face FBX historically timed out at 300 s and has not passed production assembly acceptance.** Individual component qualification is not complete assembly success.

Source: FreeCAD Library [Radius elbow transition](https://github.com/FreeCAD/FreeCAD-library/blob/398e28462638aa1ce4d234d187b169a271d557bf/HVAC/Ducts/Rectangular/Conections/Radius_elbow_transition.step), [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/), author Francisco-Rosa; contribution record in the structured report. Independent STL meshes derived in original CAD solid order, mm, linear deflection 0.01 mm, angular deflection 0.12 rad; original winding, units and placement preserved. Original CAD only derives the source and supports post-conversion comparison; it is not used for fitting. Original models and actual STEP outputs are not distributed.

Actual regression: 63 modules, 338 passed, 1 skipped; 12 real controls, 11 retain A/B, GP8 remains C. One concurrent timing test was slightly over the limit; independent full-module retest passed 8/8 without changing thresholds.

![Recorded geometric evidence: phase9_hvac_body2_production](validation/images/phase9_hvac_body2_production.jpg)

Final candidate actual CLI retest: B, 0.009593 mm, 164.81 s, still 15 native faces.

![Recorded geometric evidence: phase9_hvac_body3_experimental_reference](validation/images/phase9_hvac_body3_experimental_reference.jpg)

<a id="phase-10"></a>

## Phase 10: source-indexed analytic topology and complete large assembly

[Real source data, SHA, per-object readback and actual test results](validation/phase_0076_results.json)

**Analytic closure repair.** Measured planes and cylinders no longer rely on inconsistent independent trim edges. Verify complete charts, inward loops and periodic seams with original triangle topology; identify shared measurable straight and circular chains from the same adjacent source-face groups. A second-derivative bound controls continuous error inside cylinder chart triangles, rather than only vertices. Fall back to original indexed source edges on failure; never expand tolerances. Accept A/B only for complete native closure and passing independent STEP readback.

| Source | Source triangles | STEP faces | Solids | Free edges | Grade | Max sampled mm | Seconds |
| --- | ---: | ---: | ---: | ---: | --- | ---: | ---: |
| [NIST spectrometer linkage arm](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/spectrometer/main_linkage_arm_6a_scaled_unpositioned_front.hh.sat.stp) | 10,942 | 124 | 1 | 0 | A | 0.000616 | 8.80 |
| [FreeCAD complete three-piece HVAC FBX](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/HVAC/Ducts/Rectangular/Conections/Radius_elbow_transition.step) | 670,830 | 2,225 | 3 | 0 | C | 0.025972 | 682.83 |

The NIST linkage improves from C (107 faces, 443 free edges, no solid) to A (68 planes, 56 cylinders, 876 CAD edges including 119 measured circular chains). STEP has zero invalid faces. Independent post-conversion original CAD comparison: max sampled difference 0.001061 mm; the original CAD was not used in fitting, and both tessellations use 0.002 mm deflection. Fixed source [NIST Engineering Design Models](https://github.com/usnistgov/engineering-design-models); source CAD-derived mesh uses mm, linear deflection 0.012 mm, angular deflection 0.13 rad.

**Complete FBX production path succeeds for the first time.** Earlier outcomes were F due to timeout or process OOM; all three source objects are now exported and independently read back, with identity, placement, volume and each native face verified. Frame A10 faces, inner duct B15, outer duct C2,200 (37 native recovered faces + 2,163 exact triangles, about 3.05% of its source area). **Overall assembly remains C reference, not full surface recovery.** Per-part max bidirectional sampled deviation 0.025972 mm plus 0.005 mm readback tessellation deflection. Exact residuals are retained only where local shared-surface validation failed; they are not A/B.
Bounded B-spline chart proof uses linear source-triangle height, local second-derivative bounds and finite bisection to bound continuous height error for each accepted chart. Actual isolated inner-duct CLI 164.81→106.84 s, both B15. Its production time within the complete assembly was 148.16 s (different concurrent load, not a controlled timing comparison). Full 0.05 mm acceptance is retained; local height bounds are not whole-model Hausdorff distance.

Source: HVAC, FreeCAD Library, author Francisco-Rosa, [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/). Independent FBX objects and placements derive from source CAD; not native manufacturer FBX. No original models or converted STEP files are included in the repository, only real source/reloaded STEP images, provenance and hashes.

Actual regression: 65 modules, 344 passed, 1 skipped; 12 real controls, 11 retain A/B, GP8 remains C.

![Recorded geometric evidence: phase10_linkage_production](validation/images/phase10_linkage_production.jpg)

![Recorded geometric evidence: phase10_hvac_full_production](validation/images/phase10_hvac_full_production.jpg)

<a id="phase-11"></a>

## Phase 11: source topology conformance and genuine repeated occurrences

[Real sources, input/STEP hashes, complete readback, failures and regression](validation/phase_0082_results.json)

**Source-topology T-junction normalization.** Subdivide existing triangles using original vertices only when all free edges can be uniquely paired with reversed complete collinear source-edge chains and the source body sharing edges is connected. Never fill real openings, join separate objects or introduce vertices. Independently verify area, signed volume, winding and boundary coverage. Add the measured serialization-roundoff bound to the strict 0.05 mm delivery tolerance without relaxing it. Invalid or incomplete pairs are left unchanged.

**Actual FBX occurrence reuse.** Only genuinely rigid occurrences with the same native OCCT TShape, winding and precision after STEP readback reuse existing tessellation and native-face witnesses. Check source identity, placement, bidirectional error, volume and topology independently per occurrence. The large-object initial readback deflection (0.01 mm, identical to isolated objects) remains in the error bound. Above the aggregate budget, classify by independent evidence for every complete object; any C component keeps the assembly C.

| Source | Source triangles | STEP faces | Solids | Free edges | Grade | Max sampled mm | Seconds |
| --- | ---: | ---: | ---: | ---: | --- | ---: | ---: |
| FESTO original 12 actual occurrences (4 real prototypes) | 36,924 | 444 | 12 | 0 | B | 0.008862 | 11.63 |
| FESTO nine individually derived fittings | 28,104 | 366 | 9 | 0 | B | 0.009689 | 18.92 |
| FESTO fitting 35 | 3,220 | 37 | 1 | 0 | A | 0.008907 | 1.80 |
| FESTO body 02 after seam normalization | 4,838 | 4846 | 1 | 0 | C | 0.000000 | 58.67 |
| Complete three-piece HVAC FBX, repeated validation | 670,830 | 2,225 | 3 | 0 | C | 0.025972 | 633.68 |

Source: [public FreeCAD Library FESTO STEP](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Manifolds/FESTO/VALVULA%205-2%20VIAS%20PNEUMATICA%20SIMPLES%20SOLENOIDE.STEP), original file 38 solids / 1,995 CAD faces; [contribution](https://github.com/FreeCAD/FreeCAD-library/commit/9360a5e66f5c8c92590aa066bfde9f852515c10d) (berserkdesign), [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/). Both FBX datasets derive from public CAD, **not the entire original 38-piece assembly or a native manufacturer FBX**. The 12-occurrence trial uses four actual shared prototypes at the original 12 placements, rotations and node IDs, without artificial copies or scale changes. All 12 are closed and independently matched; 8 reuse cached tessellation. Alternating uncached/cached readback of the same actual STEP: uncached 4.22/5.84 s, cached 3.95/2.82 s; max per-part sampled error unchanged at 0.008214 mm in all four trials. Concurrent loads differ; measured timings are evidence only.

Valve body 02: C3,081 faces / zero solids / 1,241 free edges → C4,846 faces / one closed solid / zero free edges. All 16 original T-junction free edges matched exactly, zero new source vertices, zero filled holes, eight extra source subdivisions, actual max serialization error 0.00000568 mm. It is still an exact-facet reference, not genuine surface recovery. Bodies 01/04/06/07/09 remain open C surfaces after source-seam normalization. Body 05 (31,110 triangles) reached zero free edges from 80 original seams, but later modeling timed out at 240 s (F), **not a success**. Missing real surfaces/shared edges remain targets. Complete HVAC remains C: 2,163 exact original triangles, actual assembly 682.83→633.68 s, max per-part sample 0.025972 mm plus 0.01 mm tessellation allowance. Complete component evidence is in the final report. Continuous error proof on the 2,163-facet region failed; no false smooth NURBS substituted.

Full regression: 66 modules, 349 passed, 1 skipped; ten real controls including nine A/B (including the new nine-part test) and GP8 C. No regression in verified A/B. All images use actual original inputs and genuine STEP readback; original models and converted STEP are not distributed.

![Recorded geometric evidence: phase11_festo_instances](validation/images/phase11_festo_instances.jpg)

![Recorded geometric evidence: phase11_festo_fitting35](validation/images/phase11_festo_fitting35.jpg)

![Recorded geometric evidence: phase11_festo_body02](validation/images/phase11_festo_body02.jpg)



<a id="phase-12"></a>

## Phase 12: measured native NURBS before exact residual

[Structured actual results, source/STEP SHA256 and per-surface evidence](validation/phase_0102_results.json)

**Real cones and local NURBS first.** Accept analytic cones only after continuous radial error and orientation consistency on actual measured triangles. Nonlinear source-edge projection uses bounded-subdivision shared pcurves. For nonanalytic small surfaces, first try source-supported B-spline height charts; retain exact residual triangles if continuous proof fails instead of manufacturing a smooth shape. Merge coplanar residuals only along actual source edges without deleting features. Independently reload all STEP outputs to check closure, source coverage, original volume and bounding box, bidirectional sampled error and tessellation allowance. **Any residuals keep grade C, not a reverse success.** Retain prior closed native C candidates rather than needlessly degrading them.

| Source | Original source triangles | STEP faces | Solids | Free edges | Grade | Max sampled mm | Seconds | Exact residual area |
| --- | ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: |
| FESTO body 09 | 17,354 | 491 | 1 | 0 | C | 0.009440 | 46.24 | 0.145% |
| FESTO body 02 | 4,838 | 2,377 | 1 | 0 | C | 0.003732 | 66.69 | 29.196% |
| FESTO body 05 | 31,110 | 2,441 | 1 | 0 | C | 0.009356 | 94.89 | 0.146% |
| ABB IRB4400 link 5 | 824 | 257 | 1 | 0 | C | 0.011338 | 44.09 | 22.970% |
| Yaskawa GP8 wrist | 636 | 415 | 1 | 0 | C | 0.008636 | 74.78 | 36.847% |

Body 09 was C195 faces, 30 free edges, zero solids; now C491 faces, one solid and zero free/invalid faces, 209 source-supported native charts, including 21 B-spline surfaces with genuine continuous-height proof. There are still 282 real source tip triangles (0.145% physical area). Native charts cover 99.855% of source area, not a claim that all surfaces are editable or manufacturing-certified. Body 02 started from the 4,846-face reference in the previous phase; ABB link 5 was C120 faces, max sample 0.07862 mm. Current actual results are shown above; face count alone does not determine quality.

Bounded dense-source topology candidate: body 05 previously timed out at 240 s (F); now completes in 94.89 s, 2,441 CAD faces, one closed solid, zero free/invalid faces, 46 genuine NURBS charts, exact residuals representing 0.146% area. Accept only 25k–50k triangle inputs with confirmed source-normalized closure, strict readback and ≤0.5% residual area; otherwise continue the previous path. This remains C. The small-model results for 02/09/ABB above are genuine records from the prior candidate using the same small-input production path, which does not trigger the large-input path. Controls reran on the final candidate.

Full regression: 353 passed, 1 skipped, 66 modules; ten real controls, nine retain A/B (including 4/6/9-piece assemblies), GP8 remains C. Sampled error is not continuous Hausdorff distance.

The real 670,830-triangle HVAC FBX intermediate candidate also reran: C2,225 faces, three solids, zero free/invalid faces, max per-part sample 0.025972 mm, 718.35 s, all three components reloaded. The concurrent run is intermediate evidence, not a timing comparison against the final candidate.

Source: different solids from the [public FreeCAD Library FESTO STEP](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Manifolds/FESTO/VALVULA%205-2%20VIAS%20PNEUMATICA%20SIMPLES%20SOLENOIDE.STEP), contributor berserkdesign, [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/); original CAD only derives the source meshes. ABB/Yaskawa are original ROS-Industrial meshes, input m interpreted and normalized to mm. Original files and converted STEP are not distributed.

![Recorded geometric evidence: phase12_festo_body09](validation/images/phase12_festo_body09.jpg)

![Recorded geometric evidence: phase12_festo_body02](validation/images/phase12_festo_body02.jpg)

![Recorded geometric evidence: phase12_festo_body05](validation/images/phase12_festo_body05.jpg)

![Recorded geometric evidence: phase12_irb4400](validation/images/phase12_irb4400.jpg)

![Recorded geometric evidence: phase12_gp8](validation/images/phase12_gp8.jpg)


<a id="phase-13"></a>

## Phase 13: source-supported cone tips and complete measured native charts

[Actual CLI readback, source/STEP SHA256, continuous error proofs and full regression](validation/phase_0106_results.json)

Cone tips are no longer mandatory residuals: use only actual source tip vertices, valid degenerate UV edges and bounded nonlinear source-edge projection to connect shared topology. Check orientation and continuous error bounds per source triangle. The bounded local chart trial budget increases with actual source triangle/region counts (up to 200 subregion trials), so early surfaces do not exhaust the budget and force later surfaces into facets. Tolerances are unchanged; accept A/B only if there are no residuals, complete source coverage and strict independent actual STEP readback.

| Source | Raw → exactly normalized triangles | CAD faces | Planes / cylinders / cones / B-splines | Solids | Free edges / invalid faces | Source residuals | Grade | Maximum sampled mm | Seconds |
| --- | ---: | ---: | --- | ---: | ---: | ---: | --- | ---: | ---: |
| FESTO body 09 | 17,354 → 17,394 | 229 | 134 / 22 / 52 / 21 | 1 | 0 / 0 | 0 | B | 0.009440 | 50.64 |
| FESTO body 05 | 31,110 → 31,150 | 307 | 110 / 34 / 60 / 103 | 1 | 0 / 0 | 0 | B | 0.009356 | 135.48 |

Body 09 was an open C shell (195 faces, 30 free edges), then closed C491 in phase 12. Now all source triangles have native support, with no tip-triangle residuals. Body 05 previously timed out at 240 s (F), then C2,441 closed faces in 94.89 s (46 B-splines) in phase 12; now 307 faces including 103 native B-splines and no exact residuals. C→B requires more solve budget; 135 s is not faster than the phase-12 C reference, but it achieves complete verifiable surfaces compared with the old 240 s timeout.

Full regression: 353 passed, 1 skipped, 66 modules. Nine previously A/B real controls retain their grades, GP8 remains C. Independent sampled error is not continuous Hausdorff distance or manufacturing certification. Native STEP topology edges preserve measured source chains; edge count is not surface count.

Source: [actual public FreeCAD Library FESTO STEP](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Manifolds/FESTO/VALVULA%205-2%20VIAS%20PNEUMATICA%20SIMPLES%20SOLENOIDE.STEP), contributor berserkdesign, CC BY 3.0. Original CAD was used only to derive corresponding STL; fitting does not read original STEP. No source models or converted STEP are distributed.

**Remaining issues:** the following are actual measurements of the previous candidate in this phase, not the final build. None qualifies A/B or counts as successful.

| Source | Grade | STEP faces | Solids | Free edges | Maximum sampled mm |
| --- | --- | ---: | ---: | ---: | ---: |
| festo_body01 | C | 2216 | 0 | 1334 | 0.048464 |
| festo_body02 | C | 2327 | 1 | 0 | 0.003732 |
| festo_body04 | C | 6439 | 0 | 1566 | 0.100302 |
| festo_body06 | C | 7547 | 0 | 1942 | 0.100301 |
| festo_body07 | C | 6460 | 0 | 1422 | 0.049499 |

![Recorded geometric evidence: phase13_festo_body09](validation/images/phase13_festo_body09.jpg)

![Recorded geometric evidence: phase13_festo_body05](validation/images/phase13_festo_body05.jpg)



<a id="phase-14"></a>

## Phase 14: source serialization precision and connected measured chart partitions

[Per-case source/actual STEP SHA256, solid/surface types, readback deviations and regression](validation/phase_0115_results.json)

Binary STL float32 precision depends on coordinate magnitude. Only where measurable source ULP (up to 0.00005 mm and no more than 0.1% of original acceptance error) is established and reversed collinear source-edge chains uniquely match, use exact subdivision. **No new vertices, no hole filling, no relaxation of the original 0.05 mm gate**; measured changes count toward final bidirectional error. Complex freeform charts use actually connected dominant-normal partitions; tiny source fragments may join only adjacent orientation-compatible charts. Each still requires continuous source-supported proof; closure alone does not imply A/B. Duplicate fits in identical coordinate systems are removed, while genuinely different directions remain.

| Source | Raw triangles | CAD faces | Solids | Free edges / invalid faces | Exact residual count | Residual area fraction | Max sampled mm | Grade | Seconds | Actual build |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: | --- |
| FESTO 01 | 19,566 | 199 | 1 | 0 / 0 | 1 | 0.000000082% | 0.009487 | C | 152.28 | Current |
| FESTO 02 | 4,838 | 617 | 1 | 0 / 0 | 575 | 23.652307347% | 0.015369 | C | 135.77 | Current |
| FESTO 04 | 10,786 | 1,465 | 1 | 0 / 0 | 1487 | 32.434504020% | 0.018634 | C | 222.72 | Current |
| FESTO 06 | 11,720 | 1,281 | 1 | 0 / 0 | 1163 | 22.205942881% | 0.028688 | C | 238.48 | Current |
| FESTO 07 | 10,246 | 1,626 | 1 | 0 / 0 | 1589 | 25.231308781% | 0.020215 | C | 138.69 | Current |
| FESTO 09 | 17,354 | 229 | 1 | 0 / 0 | 0 | 0.000000000% | 0.009440 | B | 79.59 | Current |
| FESTO 05 | 31,110 | 307 | 1 | 0 / 0 | 0 | 0.000000000% | 0.009356 | B | 150.22 | Current |

Body 01 original 19,566 triangles had 102 source free edges. 26 uniquely opposed chains and 50 exact subtriangles yield 19,616 normalized triangles and zero source free edges; largest measured coordinate change ≈0.00001012 mm. Reconstruction yields 199 CAD faces, 198 genuinely native charts (51 B-splines) and one microscopic source foldback triangle. Despite negligible area, it is retained as C, not flipped/deleted to feign B. Earlier 02/04/06/07 candidates had 2,327/6,439/7,547/6,460 faces, with the last three lacking solids. The table distinguishes current production from prior candidates; C is not success.

Full regression: 357 passed, 1 skipped, 66 modules. Nine real A/B controls retain grades; GP8 remains C. One concurrent timing failure passed unchanged in isolation. Maximum deviation is independent bidirectional sampled readback, not continuous Hausdorff distance; charts also require continuous local proof.

**Additional historical robot rerun (previous published build 106, not 115):** 23/24 real public ROS-Industrial STL cases completed, A/B/C/F = 2/0/21/0. Closed-solid readback and failure metrics are in JSON. Unrun cases and C references do not count as successes. Concurrent load varied; times are not strict performance comparisons.

Historical C-reference topology still varies. GP200R wrist regressed from closed C to open C (2,289 free edges) in the actual rerun; other open references also show edge-count variation. Verified A/B do not regress, but C topology regressions still require repair and are not "passes" simply because the grade remains C.

**Large real STL topology preflight (not conversion success):** ABB IRB6640 link 1/2/3 have 45,002/35,797/46,175 source triangles, 57/4/12 real edge-connected components, of which 23/3/11 are closed. Their largest components remain open (16,437/29,943/21,435 triangles). These original ROS STL inputs are not fully closed source bodies: no automatic hole filling, invented assembly hierarchy or fabricated closed solids without measured evidence. Preserve open-component references and genuine independent positive solids separately, verify geometry, overall C or F.

Source: same [public FESTO CAD source](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Manifolds/FESTO/VALVULA%205-2%20VIAS%20PNEUMATICA%20SIMPLES%20SOLENOIDE.STEP), CC BY 3.0. Original CAD derives the corresponding STL only and does not enter reverse fitting. Original STL/FBX and converted STEP are not distributed.

![Recorded geometric evidence: phase14_festo_body01](validation/images/phase14_festo_body01.jpg)

![Recorded geometric evidence: phase14_festo_body02](validation/images/phase14_festo_body02.jpg)

![Recorded geometric evidence: phase14_festo_body04](validation/images/phase14_festo_body04.jpg)

![Recorded geometric evidence: phase14_festo_body06](validation/images/phase14_festo_body06.jpg)

![Recorded geometric evidence: phase14_festo_body07](validation/images/phase14_festo_body07.jpg)

[Previous actual comparison for the identical case: festo_body09](validation/images/phase13_festo_body09.jpg). This run's independent readback metrics are in JSON.

[Previous actual comparison for the identical case: festo_body05](validation/images/phase13_festo_body05.jpg). This run's independent readback metrics are in JSON.


<a id="phase-15"></a>

## Phase 15: complete real robot reruns and reference regression repair

[24 source files, actual CLI readbacks, failures, SHA256 and regression](validation/phase_0118_results.json)

Complete rerun of 24 real public ROS-Industrial STL files on published phase 13 (candidate 106): **2 A, 0 B, 21 C, 1 F**. 15 actual readbacks are valid closed solids with zero free/invalid faces, but closed faceted C references are not A/B. D500 link2 timed out at 240 s (F). Historical images are explicitly labeled as earlier actual evidence; changed shapes use this round's actual readback or the real repaired image. Failed cases show source meshes rather than invented STEP pictures.

| Source | Source triangles | Grade | STEP faces | Solids | Free edges | Max sampled mm | Seconds | Evidence |
| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | --- |
| abb_irb120_wrist | 898 | C → C | 71 | 0 | 0 | 0.068174 | 40.15 | [Actual current image](validation/images/phase15_abb_irb120_wrist.jpg) |
| abb_irb6700_piston | 1,244 | C → C | 726 | 1 | 0 | 0.000020 | 52.61 | [Actual current image](validation/images/phase15_abb_irb6700_piston.jpg) |
| motoman_gp12_wrist | 1,124 | A → A | 14 | 1 | 0 | 0.049260 | 3.91 | [Earlier actual image, not this run](validation/images/motoman_gp12_wrist.jpg) |
| abb_irb4400_base | 692 | C → C | 376 | 1 | 0 | 0.000001 | 25.57 | [Earlier actual image, not this run](validation/images/abb_irb4400_base.jpg) |
| motoman_gp110_base | 1,222 | C → C | 1133 | 0 | 1324 | 0.044941 | 19.82 | [Earlier actual image, not this run](validation/images/motoman_gp110_base.jpg) |
| abb_irb6700_cylinder | 2,266 | C → C | 2266 | 1 | 0 | 0.000000 | 157.32 | [Earlier actual image, not this run](validation/images/abb_irb6700_cylinder.jpg) |
| abb_crb15000_link1 | 5,068 | C → C | 3342 | 0 | 1100 | 0.150852 | 65.63 | [Actual current image](validation/images/phase15_abb_crb15000_link1.jpg) |
| motoman_ar2010_base | 3,497 | C → C | 2281 | 0 | 2077 | 0.066707 | 86.94 | [Actual current image](validation/images/phase15_motoman_ar2010_base.jpg) |
| abb_irb1600_base | 1,472 | C → C | 705 | 0 | 1466 | 0.014297 | 32.65 | [Earlier actual image, not this run](validation/images/abb_irb1600_base.jpg) |
| abb_irb4400_link5 | 824 | C → C | 257 | 1 | 0 | 0.011338 | 49.17 | [Earlier actual image, not this run](validation/images/phase12_irb4400.jpg) |
| abb_irb52_wrist | 1,752 | A → A | 105 | 1 | 0 | 0.042654 | 40.82 | [Earlier actual image, not this run](validation/images/abb_irb52_wrist.jpg) |
| abb_irb6650s_base | 2,232 | C → C | 1088 | 1 | 0 | 0.078797 | 42.51 | [Actual current image](validation/images/phase15_abb_irb6650s_base.jpg) |
| abb_irb6640_wrist | 10,000 | C → C | 10000 | 0 | 0 | 0.000000 | 112.40 | [Earlier actual image, not this run](validation/images/abb_irb6640_wrist.jpg) |
| abb_irb2600_wrist | 4,410 | C → C | 3572 | 1 | 0 | 0.000000 | 182.11 | [Earlier actual image, not this run](validation/images/abb_irb2600_wrist.jpg) |
| motoman_gp8_wrist | 636 | C → C | 415 | 1 | 0 | 0.008636 | 105.49 | [Earlier actual image, not this run](validation/images/phase12_gp8.jpg) |
| abb_irb7600_piston | 1,930 | C → C | 1876 | 2 | 0 | 0.000000 | 167.19 | [Actual current image](validation/images/phase15_abb_irb7600_piston.jpg) |
| motoman_ar2010_wrist | 1,558 | C → C | 758 | 1 | 0 | 0.017322 | 148.57 | [Actual current image](validation/images/phase15_motoman_ar2010_wrist.jpg) |
| motoman_gp110_wrist | 4,736 | C → C | 3254 | 1 | 0 | 0.000000 | 91.91 | [Earlier actual image, not this run](validation/images/motoman_gp110_wrist.jpg) |
| motoman_gp180_wrist | 4,004 | C → C | 2021 | 0 | 2893 | 0.067966 | 113.81 | [Actual current image](validation/images/phase15_motoman_gp180_wrist.jpg) |
| motoman_gp200r_wrist | 2,850 | C → C | 1979 | 0 | 2289 | 0.068168 | 113.67 | [Actual repaired image](validation/images/phase15_gp200r_recovered.jpg) |
| motoman_sda10f_wrist | 1,074 | C → C | 224 | 2 | 0 | 0.084344 | 15.11 | [Actual current image](validation/images/phase15_motoman_sda10f_wrist.jpg) |
| motoman_gp50_wrist | 1,188 | C → C | 435 | 1 | 0 | 0.062885 | 109.10 | [Actual current image](validation/images/phase15_motoman_gp50_wrist.jpg) |
| motoman_gp12_base | 9,230 | C → C | 9230 | 1 | 0 | 0.000000 | 102.00 | [Earlier actual image, not this run](validation/images/motoman_gp12_base.jpg) |
| motoman_d500_link2 | 4,936 | C → F | — | — | — | — | 240.09 | [Actual current image](validation/images/phase15_motoman_d500_link2.jpg) |

**Repair (candidate 118):** GP200R wrist regressed from an earlier closed reference to C1,979 faces, zero solids, 2,289 free edges, max sampled difference 0.068168 mm in phase-13 rerun. Only for a confirmed single positive closed source body with a predominantly faceted open reference that fails strict geometric tolerance, permit complete independently verified exact source reference as replacement. Result **C2,850 faces, one solid, zero free/invalid edges, bidirectional sampled difference ≈1.19e-11 mm**. All source triangles retained, not analytic surfaces or A/B. Open sources are not automatically closed.

Full regression: 358 passed, 1 skipped, 66 modules; nine of ten real controls retain A/B, GP8 remains C. Fixed revisions of public ROS robot STL files, m→mm, source and license for each in structured results. Absolute times at different concurrent loads are not speed benchmarks.

![Recorded geometric evidence: phase15_gp200r_recovered](validation/images/phase15_gp200r_recovered.jpg)

![Recorded geometric evidence: phase15_abb_irb120_wrist](validation/images/phase15_abb_irb120_wrist.jpg)

![Recorded geometric evidence: phase15_abb_irb6700_piston](validation/images/phase15_abb_irb6700_piston.jpg)

![Recorded geometric evidence: phase15_abb_crb15000_link1](validation/images/phase15_abb_crb15000_link1.jpg)

![Recorded geometric evidence: phase15_motoman_ar2010_base](validation/images/phase15_motoman_ar2010_base.jpg)

![Recorded geometric evidence: phase15_abb_irb6650s_base](validation/images/phase15_abb_irb6650s_base.jpg)

![Recorded geometric evidence: phase15_abb_irb7600_piston](validation/images/phase15_abb_irb7600_piston.jpg)

![Recorded geometric evidence: phase15_motoman_ar2010_wrist](validation/images/phase15_motoman_ar2010_wrist.jpg)

![Recorded geometric evidence: phase15_motoman_gp180_wrist](validation/images/phase15_motoman_gp180_wrist.jpg)

![Recorded geometric evidence: phase15_motoman_sda10f_wrist](validation/images/phase15_motoman_sda10f_wrist.jpg)

![Recorded geometric evidence: phase15_motoman_gp50_wrist](validation/images/phase15_motoman_gp50_wrist.jpg)

![Source only: phase15_motoman_d500_link2](validation/images/phase15_motoman_d500_link2.jpg)


<a id="phase-16"></a>

## Phase 16: source-indexed large mixed open/closed STL reference

[Complete actual CLI readback, per-component evidence, rejections, sources and full regression](validation/phase_0124_results.json)

ABB IRB6640 link 2 is an original real ROS-Industrial STL at a fixed revision (Apache-2.0, source m). Previously source-only evidence, no measured STEP. The 35,797 original triangles form four edge-connected components: three positive closed bodies and one open shell. Actual CLI 111.97 s, 22,869 CAD planes, three independent closed solids plus original open shell; 13 free edges exactly match source openings, zero invalid faces. Max bidirectional sampled deviation 0.00000325 mm, tessellation allowance 0.005 mm. Overall C, not surface-recovery success.

| Original connected component | Source triangles | Actual STEP faces | Solids | Free edges | Source triangle winding corrections |
| --- | ---: | ---: | ---: | ---: | ---: |
| STL_Source_Component_001 | 4,662 | 1,168 | 1 | 0 | 0 |
| STL_Source_Component_002 | 488 | 366 | 1 | 0 | 0 |
| STL_Source_Component_003 | 704 | 182 | 1 | 0 | 0 |
| STL_Source_Component_004 | 29,943 | 21,153 | 0 | 13 | 44 |

All 35,797 original triangles remain geometrically represented (strict coplanar merging, no hole filling or moved vertices). Only 44 source triangle windings in the open component are made consistent; original boundaries unchanged. STEP group names identify source-connected components, **not a recovered or stored STL assembly hierarchy**. An initial inconsistent-winding experiment produced 78,737 free edges and was rejected after independent readback; only evidence-consistent recovery is kept. Other complex link1 (45,002 triangles) and link3 (46,175 triangles) contain inconsistent closure, inward shells or zero-thickness repeated facets and were rejected by the strict component route. An experimental link3 crash was not used; no new qualifying STEP was obtained.

Full regression: **362 passed / 1 skipped (67 modules)**. Nine of ten real controls retain A/B; GP8 remains C.

![Recorded geometric evidence: phase16_abb_irb6640_link2](validation/images/phase16_abb_irb6640_link2.jpg)

**D500 historical-timeout retest:** phase 15 timed out at 240 s (F). Same original 4,936 triangles (five independent positive closed bodies) now yield actual STEP in 222.51 s, 4,635 faces, 5/5 independent positive closed solids, zero free/invalid faces, per-object max bidirectional sampled deviation 0.03400 mm (0.005 mm allowance). Predominantly exact source reference, grade C, not successful reverse engineering; no controlled speed comparison.

![Recorded geometric evidence: phase16_d500_retested](validation/images/phase16_d500_retested.jpg)


<a id="phase-17"></a>

## Phase 17: planar-hole native crash guard and verified compact references

[Actual per-component STEP results, source data and full regression](validation/phase_0128_results.json)

The real D500 largest positive closed component (3,690 source triangles) reproduced a native OCCT crash during strict coplanar merging: attempting Add for an inner hole after outer wire construction failed. Check success after every wire and face operation; retain all original facets on failure, never add holes to unfinished faces or delete source geometry. Actual independently reloaded separate component: 3,181 CAD planes, one valid closed solid, zero free/invalid faces, all 3,690 source triangle geometries covered. Still C faceted reference.

After original analytic and NURBS attempts, strict coplanar merging is tried only on confirmed planar-fragment C references. Whole D500: 4,936 source triangles, 4,635→**4,126 CAD faces (509 fewer, ≈11.0%)**, original five positive closed solids retained, actual independent XDE verification 5/5, zero free/invalid faces. Max per-component bidirectional sample 0.03399547 mm, tessellation allowance 0.005 mm. Actual 196.33 s versus previous 222.51 s; concurrent loads differ, so not controlled performance evidence. A/B and C with already recovered curved surfaces do not enter this route.

![Recorded geometric evidence: phase17_d500_compact](validation/images/phase17_d500_compact.jpg)

Actual rerun of prior ABB link2 (35,797 triangles) retains 22,869 CAD faces, three closed positive bodies, one original open shell, 13 original free edges, zero invalid faces; all 4/4 groups independently reloaded; 107.48 s, C reference. Full regression: 67 modules, 364 passed, 1 skipped, 0 failed. Nine of ten real controls A/B; GP8 remains C.


<a id="phase-18"></a>

## Phase 18: measured radial strip, bounded curve fitting and large closed references

[Complete records for four actual full parts and local native surfaces: provenance, file readback, full regression](validation/phase_0138_results.json)

A real rounded-rectangle annular strip on original Yaskawa GP180 base has only 32 triangles and two boundaries of 16 points each. The old generalized radial method tried 512×96 (49,152) control points, with prolonged unfinished OCCT meshing. New route accepts only uniquely corresponding source topology, exactly two measured triangles per adjacent station pair, and one actual common translation vector for all paired points. This case translates by ≈26 mm. Measured source chords construct a periodic quadratic/axially linear B-spline with 128×2 = 256 control points, not a guessed circle. Actual independent STEP: one native NURBS face, zero invalid faces and two real boundaries, max sampled difference 0.02639322 mm plus 0.005 mm allowance. This is a local open surface, not a complete A/B part.

![Recorded geometric evidence: phase18_gp180_radial_band](validation/images/phase18_gp180_radial_band.jpg)

Whole large models still prioritize analytic and source-supported NURBS. For a single positive closed source body, strict complete coplanar preservation is allowed only after native surfaces fail. Estimate theoretical minimum face count first; skip expensive OCCT grouping if reduction would be less than 10%. Cut the sparse radial-strip control-point budget but retain existing multistation native C routes for small/medium parts with actual axial internal samples. C remains C; the strict 0.05 mm gate is unchanged. Four actual large STEP outputs were independently reloaded. Three historical F become C; original GP8 C remains C.

| Actual source | Source triangles | Historical → current grade | Actual CAD faces | Solids / free edges / invalid faces | Max sampled error mm | Elapsed s |
| --- | ---: | --- | ---: | --- | ---: | ---: |
| abb6700_link2 | 13,170 | F → C | 13,170 | 1 / 0 / 0 | 0.000000001 | 133.36 |
| gp8_link2 | 20,428 | C → C | 20,428 | 1 / 0 / 0 | 0.000000000 | 210.17 |
| gp12_link2 | 16,218 | F → C | 16,218 | 1 / 0 / 0 | 0.000000000 | 227.97 |
| gp180_base | 13,228 | F → C | 10,526 | 1 / 0 / 0 | 0.000002177 | 292.20 |

Whole GP180 13,228 source triangles → 10,526 CAD planes (≈20.4% fewer), still coplanar source reference. The local NURBS success is not full base recovery. Three other parts remain predominantly exact references. Historical timeouts and current timings are not a controlled same-machine comparison.

![Recorded geometric evidence: phase18_abb6700_link2](validation/images/phase18_abb6700_link2.jpg)

![Recorded geometric evidence: phase18_gp8_link2](validation/images/phase18_gp8_link2.jpg)

![Recorded geometric evidence: phase18_gp12_link2](validation/images/phase18_gp12_link2.jpg)

![Recorded geometric evidence: phase18_gp180_base](validation/images/phase18_gp180_base.jpg)

Full regression: 67 modules, 368 passed, 1 skipped, 0 failed; nine of ten real controls retain A/B. An intermediate twisted-bar native compact-reference regression failed and was not shipped; fixed candidate passed. Concurrent helical-pipe timing test reached 2.59879 s (2.5 s limit), geometry assertions passed and unchanged full module passed 8/8 in isolation. All failures/intermediate candidates and sources are in JSON. Reference facets and synthetic unit tests do not count as real-model reverse-engineering successes.


<a id="phase-19"></a>

## Phase 19: source-supported ruled and residual analytic surfaces

[Actual STEP readback, real sources, complete structured results and regression](validation/phase_0150_results.json)

Continue reducing unnecessary triangular references in real valve bodies. Original CAD: [FreeCAD Library FESTO manifold](https://github.com/FreeCAD/FreeCAD-library/blob/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Manifolds/FESTO/VALVULA%205-2%20VIAS%20PNEUMATICA%20SIMPLES%20SOLENOIDE.STEP), contributor berserkdesign, CC BY 3.0. Use real CAD-derived source mesh; original CAD is only provenance, diagnosis and independent comparison, not reverse fitting. All results are actual reloaded STEP.

- Generate native ruled B-splines between two measured translation stations only after verifying unique pairing topology between original triangles and continuous source-chord error, never guessing axes from symmetry.
- Partition folded source regions by normals of connected source triangles; try measured heightfield directions without enlarging engineering tolerances.
- For previously retained reference remnants, use observed neighboring normal-cross axes, cylinder vertices and normals, continuous sagitta proof and original topology boundaries to identify native cylinders. Accept broad measured planes only if supported by smaller adjacent measured planar stations; coarse polygons remain ambiguous. Reverify adjacent residuals through real source connectivity and the same analytic surface. Keep the unextended baseline if geometry or independent STEP readback fails.
- Body 02 improves from published 617 faces through intermediate measured 587 and 555 to **141 CAD faces**. Exact residuals drop from 575 to 7 source triangles (0.06607% physical area). Valid closed, no free/invalid faces. Residuals keep strict **C**, not success.
- Two previously passed real valve bodies retain B, both zero residuals. Timings are not controlled isolated same-machine comparisons.

| Real source | Source triangles (raw → normalized) | Previous → current grade and CAD faces | Solids / free edges / invalid faces | Residual count / physical area fraction | Max bidirectional sampled error mm | Elapsed s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| festo_body02 | 4,838 → 4,846 | C 617 → C 141 | 1 / 0 / 0 | 7 / 0.06607% | 0.018724658 | 104.54 |
| festo_body05 | 31,110 → 31,150 | B 307 → B 264 | 1 / 0 / 0 | 0 / 0.00000% | 0.009355785 | 132.63 |
| festo_body09 | 17,354 → 17,394 | B 229 → B 214 | 1 / 0 / 0 | 0 / 0.00000% | 0.009440314 | 59.93 |

| Real source | Planes | Cylinders | Cones | B-spline surfaces | Deviation + tessellation + source allowance mm |
| --- | ---: | ---: | ---: | ---: | ---: |
| festo_body02 | 73 | 30 | 7 | 31 | 0.028730338 |
| festo_body05 | 110 | 34 | 60 | 60 | 0.019358455 |
| festo_body09 | 134 | 22 | 52 | 6 | 0.019441676 |

![Recorded geometric evidence: phase19_festo_body02](validation/images/phase19_festo_body02.jpg)

![Recorded geometric evidence: phase19_festo_body05](validation/images/phase19_festo_body05.jpg)

![Recorded geometric evidence: phase19_festo_body09](validation/images/phase19_festo_body09.jpg)

Full regression: 68 modules, 373 passed, 1 skipped, 0 failed; nine real controls retain A/B, GP8 remains C. Independent sampled error plus STEP tessellation deflection and source-normalization allowance ≤0.05 mm (not a whole-surface Hausdorff guarantee). Initial candidate checkout omitted original repository scripts needed by tests; corrected workspace passed the full module. This was a test-environment collection error, not a product or threshold change.


<a id="phase-20"></a>

## Phase 20: complete measured native surface coverage

[Actual STEP readback and structured metrics](validation/phase_0153_results.json)

Phase-19 body 02 retained seven real residual triangles. Source adjacency places them near three independently proven continuous surfaces (135, 28 and 29 original triangles); each residual shares at least two real source topology edges with the same proven surface and agrees with adjacent normals, not guessed hole filling. Attempt to include each triangle and repeat full heightfield, original boundary and continuous-error proofs. Three surfaces now cover 136, 31 and 32 actual source triangles, with continuous-height bounds ≈0.03149, 0.03150 and 0.03148 mm. If extension fails, retain original analytic faces and the previously verified compact reference; if independent final STEP readback fails, no grade promotion.

Complete production CLI body 02 improves from **C141 faces, seven reference facets** to **B134, zero reference facets**, covering all 4,846 normalized original triangles exactly once. Independently reloaded final STEP: valid, one closed solid, zero free/invalid faces. B means mixed native surfaces passing this geometric/topology acceptance, not original design features, dimensional constraints or manufacturing certification. Same real source and permission as phase 19 (FreeCAD Library CC BY 3.0). Two prior B valve bodies and ten real controls reran; timings are not isolated same-machine speed comparisons.

| Real source | Source triangles (raw → normalized) | Previous → current grade and CAD faces | Solids / free edges / invalid faces | Residual count / physical area fraction | Max bidirectional sampled error mm | Elapsed s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| festo_body02 | 4,838 → 4,846 | C 141 → B 134 | 1 / 0 / 0 | 0 / 0.00000% | 0.025328048 | 114.52 |
| festo_body05 | 31,110 → 31,150 | B 264 → B 264 | 1 / 0 / 0 | 0 / 0.00000% | 0.009355785 | 130.44 |
| festo_body09 | 17,354 → 17,394 | B 214 → B 214 | 1 / 0 / 0 | 0 / 0.00000% | 0.009440314 | 53.64 |

| Real source | Planes | Cylinders | Cones | B-spline surfaces | Deviation + tessellation + source allowance mm |
| --- | ---: | ---: | ---: | ---: | ---: |
| festo_body02 | 66 | 30 | 7 | 31 | 0.035333728 |
| festo_body05 | 110 | 34 | 60 | 60 | 0.019358455 |
| festo_body09 | 134 | 22 | 52 | 6 | 0.019441676 |

![Recorded geometric evidence: phase20_festo_body02](validation/images/phase20_festo_body02.jpg)

![Recorded geometric evidence: phase19_festo_body05](validation/images/phase19_festo_body05.jpg)

![Recorded geometric evidence: phase19_festo_body09](validation/images/phase19_festo_body09.jpg)


### Additional four real valve retests

Rerun formerly failed valve bodies using published main ae9f968, then repeat actual independent STEP readback using this candidate. Historical → phase 19 → current face counts are actual CAD counts. The same source is not counted as a new success; C remains reference only.

| Real source | Original source triangles | CAD faces: historical → phase 19 → current | Current grade | Reference residuals / source area | Max sampled deviation mm | Time s |
| --- | ---: | ---: | --- | ---: | ---: | ---: |
| festo_body01 | 19,566 | 199 → 180 → 180 | C | 1 / 8.25 × 10⁻⁸% | 0.009487289 | 161.24 |
| festo_body04 | 10,786 | 1465 → 294 → 268 | C | 107 / 0.824577% | 0.028756390 | 229.81 |
| festo_body06 | 11,720 | 1281 → 317 → 305 | C | 158 / 1.496472% | 0.029560543 | 199.65 |
| festo_body07 | 10,246 | 1626 → 419 → 419 | C | 252 / 1.053081% | 0.037051771 | 140.02 |

![Recorded geometric evidence: phase20_festo_body01](validation/images/phase20_festo_body01.jpg)

![Recorded geometric evidence: phase20_festo_body04](validation/images/phase20_festo_body04.jpg)

![Recorded geometric evidence: phase20_festo_body06](validation/images/phase20_festo_body06.jpg)

![Recorded geometric evidence: phase20_festo_body07](validation/images/phase20_festo_body07.jpg)

Full regression: 68 modules, 374 passed, 1 skipped, 0 failed; nine of ten real controls retain A/B, GP8 remains C. Independent sampled error plus STEP tessellation deflection and source-normalization allowance ≤0.05 mm; not a whole-surface Hausdorff guarantee.


<a id="phase-21"></a>

## Phase 21: large real robot link, source-projected native curves

[Actual STEP readback, source-surface curve proofs and full regression](validation/phase_0160_results.json)

Original ROS-Industrial Yaskawa GP8 link 2 mesh (BSD-3-Clause, metric STL m normalized to mm), [fixed source](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp8_support/meshes/visual/gp8_link_2_l.stl). It represents a real complex industrial casting, not a synthetic regular test. Original 20,428 triangles, 87 segmented regions; region 51 has 17,942 triangles, about 68% of source area, too large for prior local surface reconstruction, leaving reference facets. Enlarging partitions did not make the cast triangles meet continuous geometry bounds; 400/80-facet local tests lacked coverage. Further diagnostics of ABB/GP12 with 250/377 regions did not yield verified delivery; the ABB native diagnostic segfaulted. These extensions were not merged.

The new method uses actual adjacent normals and measured projection stations to find local extrudable source curves. Intersections of every original triangle with the measured projected polyline, not just vertices, provide continuous chord-error evidence. Bernstein control envelopes reprove continuity between source chords and fitted curves over all original stations and spline knots. Actual source boundaries, UV oriented coverage and trim area remain unchanged; no guessed nominal radii or interpolated unknown geometry. Candidates requiring continuous evidence are rejected early if proof fails, avoiding expensive unnecessary local BRep samples; other routes remain. Accept a large closed mixed reference only with substantial verified native surface coverage and ≥10% face reduction, independent final STEP readback and strict error, otherwise keep the original reference. C is not promoted to B.

| Real source | Historical phase 18 | Current actual CLI | Final solids/free edges/invalid faces | Current max bidirectional sampled error mm | Current deviation + tessellation + source allowance mm |
| --- | ---: | ---: | ---: | ---: | ---: |
| GP8 link2 | C 20,428 faces | C 17,698 faces | 1 / 0 / 0 | 0.014912173 | 0.024912173 |

Actual STEP contains 44 B-spline and seven cylindrical faces (51 nonplanar CAD faces). 41 measured projected extrusion curves cover 991 source triangles, max continuous source-curve bound 0.027489680 mm. Preserve 17,662 exact residual facets, 55.86584% source area; verified native surfaces (including planes) cover the remaining 44.13416%. Actual relative volume difference 0.005910%; source model not distributed. Production CLI 245.58 s, historical experiment 210.17 s; not an isolated controlled timing comparison or speed claim. A test briefly reused the same GP8 output path; paths have been separated. Saved actual large STEP was independently reread using the fixed source, with all original audit geometry metrics matching; small controls reran independently and interrupted runs were not counted.

![Recorded geometric evidence: phase21_gp8_link2_native](validation/images/phase21_gp8_link2_native.jpg)

Green denotes only actual nonplanar B-splines/cylinders in reloaded STEP. Gray includes CAD planes and exact residual facets; it is not all analytic success. Closure does not imply recovery of original parametric design. This large part remains **C**, not successful reverse engineering or manufacturing certification.

Full regression: 69 modules, 380 passed, 1 skipped, 0 failed. Ten real controls retain nine A/B, small GP8 wrist remains C. Three real FESTO valve bodies retain B134/B264/B214 with zero residuals (reuse phase 20/19 images). A concurrent timing test initially failed, then the full isolated module passed at the original threshold; both runs are recorded.


<a id="phase-22"></a>

## Phase 22: source-global measured curved extrusion reference

[Actual STEP readback and structured records](validation/phase_0163_results.json)

Real ROS-Industrial Yaskawa GP180 base (BSD-3-Clause, m normalized to mm), [fixed source](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp180_support/meshes/gp180_120/visual/base_link.stl). Highly fragmented mesh initially had 790 regions. Prior method preserves an exact closed planar reference but struggles to recover real cross-region fillets. Try new route only after analytic/native recovery fails and the source is one positive closed body of 12k–25k triangles. Exclude large measured exact coplanar patches by original connectivity; prove actual curvature and continuous extruded curves in remaining adjacent source regions; combine native curves with exact coplanar groups and remaining source triangles into a closed reference. No discarded facets, guessed holes, fabricated cylinders or invented solids. Valid native/A/B results bypass this reference route; independent readback failure keeps the exact reference. Actual face count must be at least 1% below the theoretical complete coplanar-group minimum; do not replace a more compact exact reference with more complex splines.

| Model | Source triangles | Phase 18 | Current actual production CLI | Solids / free edges / invalid faces | Max sampled deviation mm | Deviation + tessellation + source allowance mm |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| GP180 base | 13,228 | C 10,526 CAD faces | C 8,904 CAD faces | 1 / 0 / 0 | 0.004229563 | 0.014229563 |

Actual STEP includes 92 source-supported B-spline faces covering 944 measured source triangles (4.744367% physical area), max continuous curve bound 0.010682840 mm. Remaining 12,284 source triangles are exact references (including coplanar merging), 95.255633% area. Relative volume difference 0.072371%. Production CLI 377.70 s versus historical phase-18 292.20 s; not isolated controlled timing, no speed claim. A different real ABB link lacked source-curvature evidence; the alternate was safely rejected, not a success.

![Recorded geometric evidence: phase22_gp180_base_native](validation/images/phase22_gp180_base_native.jpg)

Green highlights actual nonplanar CAD faces in reloaded STEP; gray includes planes and exact references. This base remains **C**, not successful reverse engineering.

Full regression: 69 modules, 382 passed, 1 skipped, 0 failed. Nine of ten real controls A/B, small GP8 C. Three real valve bodies B134/B264/B214 retain zero residuals; large GP8 link C17698 is unchanged.


<a id="phase-23"></a>

## Phase 23: bounded source foldback repair

[Actual STEP readback and structured records](validation/phase_0165_results.json). The seven real FESTO valve bodies (public CAD-derived meshes, licenses and pinned source hashes) are documented in [Phase 20](#phase-20). The only reference facet on body 01 was a microscopic foldback triangle in the actual original source, not missing geometry. The long edge is ≈1.687 mm; the intermediate source vertex deviates from it by only 0.000007528098 mm. All three actual adjacent source-face normals point oppositely. Measured binary STL coordinate ULP is 0.000015495374 mm.

Only when actual source vertices, original oriented four-edge boundary, face count and closed topology remain identical, with adjacent orientation, volume, area and original binary precision evidence, replace the foldback triangle and its long-edge neighbor by the other diagonal. No deletion, vertex movement or hole filling. Source T-junction normalization error 0.000010122214 mm plus new diagonal flip 0.000007528098 mm totals 0.000017650312 mm, counted within the original 0.05 mm gate. Relative source-area change 1.64923587342e-09, source-volume change 5.31834888831e-13. Do not apply to large real folds, open sources, normal slivers or sources without verified binary precision.

| Real model | Original mesh triangles | Phase 20 → current production CLI CAD faces | Solids / free edges / invalid faces | Exact reference residuals | Max sampled deviation / combined acceptance mm | Actual seconds |
| --- | ---: | --- | --- | ---: | ---: | ---: |
| festo_body01 | 19,566 | C 180 → B 178 | 1 / 0 / 0 | 0 | 0.009487289 / 0.019504939 | 163.94 |
| festo_body02 | 4,838 | B 134 → B 134 | 1 / 0 / 0 | 0 | 0.025328048 / 0.035333728 | 114.95 |
| festo_body04 | 10,786 | C 268 → C 268 | 1 / 0 / 0 | 107 | 0.028756390 / 0.038756390 | 197.96 |
| festo_body05 | 31,110 | B 264 → B 264 | 1 / 0 / 0 | 0 | 0.009355785 / 0.019358455 | 177.27 |
| festo_body06 | 11,720 | C 305 → C 305 | 1 / 0 / 0 | 158 | 0.029560543 / 0.039561876 | 188.92 |
| festo_body07 | 10,246 | C 419 → C 419 | 1 / 0 / 0 | 252 | 0.037051771 / 0.047054491 | 101.86 |
| festo_body09 | 17,354 | B 214 → B 214 | 1 / 0 / 0 | 0 | 0.009440314 / 0.019441676 | 52.42 |

Body 01 improves from C199/C180 to **B178, zero reference triangles**. Actual STEP: 73 planes, 53 cones, 20 cylinders and 32 B-splines. Independently audit the delivered STEP against the original source with **only prior T-junction normalization and no foldback flip**: still B178, one valid closed solid, zero free/invalid faces. The correction is not hiding errors via a modified reference mesh. Combined error 0.019504939 mm, max sample 0.009487289 mm; real relative volume difference 0.028281%. Timings are not isolated same-machine comparisons, no speed claim.

![Recorded geometric evidence: phase23_body01_native](validation/images/phase23_body01_native.jpg)

Left: actual source triangles; middle: genuine native STEP topology edges; right: 105 real nonplanar CAD faces in green. Bodies 04/06/07 remain C, not successful reversal. The seven matching historical real valve sources yield 4 B and 3 C, not a new independent dataset. Ten real controls 9 A/B, small GP8 C; full 69 modules 385 passed, 1 skipped, 0 failed.


<a id="phase-24"></a>

## Phase 24: measured residual extruded curves

[Actual STEP readback and structured records](validation/phase_0170_results.json). Body 04's coarsely segmented cylinder has tiny vertex fitting error, but the original chord-body shape lacks support for strict nominal cylindrical recovery. Retain the proven source surfaces first. In neighboring real residual facets use either the originally fitted axis hypothesis, or an extrusion axis supported by at least three observed normal-angle stations and a nearly zero normal-SVD singular value. Prove original source domain, axial/cross-section projection and continuous source-chord error in orthogonal local coordinates, then restore actual spatial placement. A dedicated small-strip proof accepts the verified six triangles/four stations, without changing the ordinary default gate. On shared-edge, native-solid or actual STEP readback failure, use the prior candidate; do not discard source triangles or enlarge tolerances.

| Real model | Original mesh triangles | Previous → current production CLI CAD faces | Prior → current source residuals | Prior → current reference area fraction | Combined acceptance mm | Actual seconds |
| --- | ---: | --- | ---: | ---: | ---: | ---: |
| festo_body01 | 19,566 | B 178 → B 178 | 0 → 0 | 0.000000% → 0.000000% | 0.019504939 | 196.64 |
| festo_body02 | 4,838 | B 134 → B 134 | 0 → 0 | 0.000000% → 0.000000% | 0.035333728 | 109.11 |
| festo_body04 | 10,786 | C 268 → C 242 | 107 → 41 | 0.824577% → 0.006247% | 0.038756390 | 279.39 |
| festo_body05 | 31,110 | B 264 → B 264 | 0 → 0 | 0.000000% → 0.000000% | 0.019358455 | 209.37 |
| festo_body06 | 11,720 | C 305 → C 259 | 158 → 88 | 1.496472% → 0.452727% | 0.039561876 | 251.12 |
| festo_body07 | 10,246 | C 419 → C 419 | 252 → 252 | 1.053081% → 1.053081% | 0.047054491 | 211.01 |
| festo_body09 | 17,354 | B 214 → B 214 | 0 → 0 | 0.000000% → 0.000000% | 0.019441676 | 67.11 |

Body 04 independent diagnostics reduced 268→244 faces, recovering 60 source triangles, then 244→242 by recovering six measured X-direction strip triangles. Actual production CLI 242 CAD faces, one closed solid, zero free/invalid faces. Seven continuous-curve proofs cover 66 normalized source triangles, max continuous proof error 0.003907239 mm. Forty-one remaining triangles (0.006247% actual area) are explicitly references: **C, not successful reverse engineering.** All surface types and independent bidirectional samples are in the structured records. Actual comparison re-reads delivered STEP; green indicates actual nonplanar surfaces.

![Recorded geometric evidence: phase24_body04_native](validation/images/phase24_body04_native.jpg)

Body 06 improves 305→259 faces. Three actual extruded strips with original-normal and continuous measurement proof cover 70 source triangles, leaving 88 reference triangles (0.452727% area, previously 1.496472%). Independently reloaded STEP has one closed solid, zero free/invalid faces, combined error 0.039561876 mm, still C reference.

![Recorded geometric evidence: phase24_festo_body06](validation/images/phase24_festo_body06.jpg)

Ten real controls retain nine A/B, small GP8 C; full 69 modules 388 passed, 1 skipped, 0 failed. Sources are the same historical real inputs, not counted again.

Original concurrent timing anomalies and isolated reruns with unchanged thresholds are both retained.


<a id="phase-25"></a>

## Phase 25: exact trim rejection and actual production timing

[Structured actual results](validation/phase_0174_results.json). Real GP180 robot base ([original mesh, BSD-3-Clause, units m](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp180_support/meshes/gp180_120/visual/base_link.stl), 13,228 triangles). First compute native minimum point-to-shape distances from deterministic extreme source points and selected original triangle centroids to actual trimmed faces of multislice loft candidates. Early reject only if one measured source point lies more than twice the existing precheck deviation from **all** candidate trimmed faces. Otherwise or on exception, retain full candidate sampling and final independent bidirectional STEP acceptance. This one-way rejection evidence cannot establish acceptance or relax geometry thresholds.

On the same machine, same file, units and configuration, run phase-24 production and this candidate sequentially once each, without other modeling/regression tasks. Actual conversion **279.84 s → 156.44 s (44.1% saved, 1.79× single-trial speed)**; initial reconstruction 162.11 s → 32.66 s. Identical source and actual STEP readback preserve 8,904 faces, one closed solid, zero free/invalid faces, surface-type counts, 12,284 residual source facets, combined error 0.014229563 mm and reference-area ratio. Still **C, not a reverse success**. This timing ratio is from one model, not representative of every model.

![Recorded geometric evidence: phase22_gp180_base_native](validation/images/phase22_gp180_base_native.jpg)

All seven real valve bodies retain prior actual results. Rerunning the same source dataset does not add successes.

| Real valve body | Actual grade | STEP faces | Reference residuals | Combined acceptance mm |
| --- | --- | ---: | ---: | ---: |
| festo_body01 | B | 178 | 0 | 0.019504939 |
| festo_body02 | B | 134 | 0 | 0.035333728 |
| festo_body04 | C | 242 | 41 | 0.038756390 |
| festo_body05 | B | 264 | 0 | 0.019358455 |
| festo_body06 | C | 259 | 88 | 0.039561876 |
| festo_body07 | C | 419 | 252 | 0.047054491 |
| festo_body09 | B | 214 | 0 | 0.019441676 |

Ten real controls retain nine A/B, small GP8 C; full 69 modules 389 passed, 1 skipped, 0 failed.


<a id="phase-26"></a>

## Phase 26: source-connected measured chart completion

[Actual STEP readback and structured records](validation/phase_0178_results.json). For already proven measured height surfaces, try absorbing genuinely adjacent small connected groups of remaining original triangles: at most 200 residuals total, at most 12 per group, at least two actual shared edges and source normal dot ≥0.97. An isolated single triangle may be tried with one real shared edge and dot ≥0.995. Reprove the complete existing surface plus added source triangles, original domain, trim and continuous height, then reconstruct shared edges and independently validate actual STEP bidirectionally. No fabricated patches, discarded source facets or relaxed 0.05 mm tolerance. On failure keep the previously verified strip candidate; avoid repeated attempts when no new evidence is obtained.

| Real model | Original mesh triangles | Phase 24 → current production CLI CAD faces | Prior → current source residuals | Prior → current reference area fraction | Combined acceptance mm | Actual seconds |
| --- | ---: | --- | --- | --- | ---: | ---: |
| festo_body01 | 19,566 | B 178 → B 178 | 0 → 0 | 0.00000000% → 0.00000000% | 0.019504939 | 157.65 |
| festo_body02 | 4,838 | B 134 → B 134 | 0 → 0 | 0.00000000% → 0.00000000% | 0.035333728 | 117.71 |
| festo_body04 | 10,786 | C 242 → C 206 | 41 → 5 | 0.00624733% → 0.00098563% | 0.038756390 | 196.31 |
| festo_body05 | 31,110 | B 264 → B 264 | 0 → 0 | 0.00000000% → 0.00000000% | 0.019358455 | 146.84 |
| festo_body06 | 11,720 | C 259 → C 234 | 88 → 63 | 0.45272691% → 0.44527837% | 0.039561876 | 185.87 |
| festo_body07 | 10,246 | C 419 → C 419 | 252 → 252 | 1.05308061% → 1.05308061% | 0.047054491 | 136.52 |
| festo_body09 | 17,354 | B 214 → B 214 | 0 → 0 | 0.00000000% → 0.00000000% | 0.019441676 | 75.45 |

Body 04 actual independent STEP readback: 242→206 faces, 17 genuinely continuous reproof groups covering 36 source triangles, reference remnants 41→5, actual area 0.00098563%, combined error 0.038756390 mm, strict C. Reference facets remain; not successful reverse engineering.

![Recorded geometric evidence: phase26_festo_body04](validation/images/phase26_festo_body04.jpg)

Body 06 actual independent STEP readback: 259→234 faces, nine continuous reproof groups covering 25 source triangles, reference remnants 88→63, actual area 0.44527837%, combined error 0.039561876 mm, strict C. Reference facets remain; not successful reverse engineering.

![Recorded geometric evidence: phase26_festo_body06](validation/images/phase26_festo_body06.jpg)

Ten real controls retain previous geometry grades; full 69 modules 391 passed, 1 skipped, 0 failed. Sources are the same historical real inputs, not newly counted successes.

Original concurrent timing anomalies and unchanged isolated retests are retained.


<a id="phase-27"></a>

## Phase 27: terminal source chart refit

[Actual STEP readback and structured records](validation/phase_0187_results.json). For at most 12 remaining original triangles, form terminal connected groups of at most two triangles. With actual shared edges, strongly aligned source normals and measured cylinder-axis/radial agreement, refit the cylinder and reprove continuous error; if impossible, try a complete source-supported measured heightfield. For an extremely narrow single triangle no more than 0.1 times the tolerance in actual height, require two real shared edges with the same proven surface and actual adjacent normal dot ≥0.85. Preserve its original position and repeat the entire continuous proof. Previously verified source domains and boundaries, the final 0.05 mm error gate and fallback to earlier candidates are unchanged. Do not delete source triangles or count remnants as successful reversal.

| Real model | Original mesh triangles | Phase 26 → current production CLI CAD faces | Prior → current source residuals | Prior → current reference area fraction | Combined acceptance mm | Actual seconds |
| --- | ---: | --- | --- | --- | ---: | ---: |
| festo_body01 | 19,566 | B 178 → B 178 | 0 → 0 | 0.00000000% → 0.00000000% | 0.019504939 | 212.74 |
| festo_body02 | 4,838 | B 134 → B 134 | 0 → 0 | 0.00000000% → 0.00000000% | 0.035333728 | 94.76 |
| festo_body04 | 10,786 | C 206 → B 201 | 5 → 0 | 0.00098563% → 0.00000000% | 0.038756390 | 314.71 |
| festo_body05 | 31,110 | B 264 → B 264 | 0 → 0 | 0.00000000% → 0.00000000% | 0.019358455 | 209.02 |
| festo_body06 | 11,720 | C 234 → C 234 | 63 → 63 | 0.44527837% → 0.44527837% | 0.039561876 | 242.67 |
| festo_body07 | 10,246 | C 419 → C 419 | 252 → 252 | 1.05308061% → 1.05308061% | 0.047054491 | 195.13 |
| festo_body09 | 17,354 | B 214 → B 214 | 0 → 0 | 0.00000000% → 0.00000000% | 0.019441676 | 64.76 |

Body 04 actual independent STEP readback: 206→201 faces, four terminal continuous reproof groups covering five source triangles, reference remnants 5→0, actual area 0.00000000%, combined error 0.038756390 mm, grade B. No residual references; independent acceptance passed.

![Recorded geometric evidence: phase27_festo_body04](validation/images/phase27_festo_body04.jpg)

Ten real controls retain previous geometry grades; full 69 modules 394 passed, 1 skipped, 0 failed. Sources are the same historical real inputs, not newly counted successes.

### Additional failed diagnostic (not shipped)

[ABB IRB6640 Link 5 original STL](https://github.com/ros-industrial/abb/blob/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb6600_support/meshes/irb6640/visual/link_5.stl), ROS original visualization mesh, Apache-2.0, 26,238 triangles, normalized from upstream m to mm. Source SHA256, permission and actual runtime are in the structured records. One 21,614-triangle shell had 40 inconsistent original windings; correcting winding alone restores topological separation with all vertices and triangle positions unchanged. However, actual source-surface tests show one positive shell wholly embedded and two other shells intersecting; they cannot be interpreted as mutually disjoint independent material solids. The unpublished diagnostic candidate hit a 540-second safety timeout with no independently verifiable STEP, grade F. Component recognition is not conversion success, and this candidate is not included in this product phase.

![Recorded geometric evidence: phase27_abb6640_link5_source_only](validation/images/phase27_abb6640_link5_source_only.jpg)


<a id="phase-28"></a>

## Phase 28: re-isolated measured residual charts and complete signed source-shell references

[Actual STEP readback and structured records](validation/phase_0194_results.json). Following earlier strip and surface recovery, re-identify measured cylinders and continuous heightfields over the actual remaining 20–300 source triangles. Shared-edge closure, complete source coverage and independent actual STEP deviation, volume and integrity retain the original gates; failures keep the previous candidate. For ambiguous signed shells of large original STL files, only after the native analytic/NURBS pipeline fails, deliver complete genuine source shells as references, never treating intersecting, embedded or self-intersecting shells as material solids. Independently verify each STEP reference shell against its source index, original coordinate coverage, signed volume, bounding box and bidirectional samples, then validate strict aggregate deviation. No guessed patches or dropped source shells. Such outputs are strictly C, not reverse-engineering successes.

| Real model | Original mesh triangles | Phase 27 → actual production CLI CAD faces | Prior → current source residuals | Prior → current reference area fraction | Combined acceptance mm | Actual seconds |
|---|---:|---|---|---|---:|---:|
| festo_body01 | 19,566 | B 178 → B 178 | 0 → 0 | 0.00000000% → 0.00000000% | 0.019504939 | 148.84 |
| festo_body02 | 4,838 | B 134 → B 134 | 0 → 0 | 0.00000000% → 0.00000000% | 0.035333728 | 94.67 |
| festo_body04 | 10,786 | B 201 → B 201 | 0 → 0 | 0.00000000% → 0.00000000% | 0.038756390 | 171.43 |
| festo_body05 | 31,110 | B 264 → B 264 | 0 → 0 | 0.00000000% → 0.00000000% | 0.019358455 | 145.85 |
| festo_body06 | 11,720 | C 234 → C 195 | 63 → 23 | 0.44527837% → 0.07019347% | 0.039561876 | 208.42 |
| festo_body07 | 10,246 | C 419 → C 295 | 252 → 109 | 1.05308061% → 0.57903998% | 0.047054491 | 155.36 |
| festo_body09 | 17,354 | B 214 → B 214 | 0 → 0 | 0.00000000% → 0.00000000% | 0.019441676 | 48.76 |

Valve 06 actual independent STEP readback: 234→195 faces; 1 residual-chart groups recover 40 source triangles. Reference remnants 63→23, actual area 0.07019347%, combined error 0.039561876 mm, grade C. Reference facets remain; not a reverse-engineering success.

![Actual source and independently reloaded STEP: valve 06](validation/images/phase28_festo_body06.jpg)

Valve 07 actual independent STEP readback: 419→295 faces; 6 residual-chart groups recover 143 source triangles. Reference remnants 252→109, actual area 0.57903998%, combined error 0.047054491 mm, grade C. Reference facets remain; not a reverse-engineering success.

![Actual source and independently reloaded STEP: valve 07](validation/images/phase28_festo_body07.jpg)

Ten real controls retain their previous geometry grades: nine A/B, GP8 remains C. All 70 modules: 397 passed, 1 skipped, zero failures. Rerunning the same historical real source does not add new successes.

### Large industrial source validation

Original ROS industrial robot visualization STL files, normalized from upstream m to mm. Fixed revisions, source links, licenses and SHA256 are in the structured records. Closed reference shells are not material solids; C/F do not count as successful reversal. Unavailable baseline deviation due to invalid geometry is recorded as null, not zero.

**[abb_irb6600_support/meshes/irb6640/visual/link_5.stl](https://github.com/ros-industrial/abb/blob/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb6600_support/meshes/irb6640/visual/link_5.stl)** · 26,238 original triangles, Apache-2.0. Baseline F, 12,955 CAD faces, 0 solids, 4479 free edges, 0 invalid faces, 149.12 s. Production C, 20,504 CAD faces, 0 solids, 3 shells, 0 free edges, 0 invalid faces, 381.97 s. Every measured source shell matched independently, full source triangle coverage, combined deviation 0.010000820 mm. Reference shells, not material solids.

![Actual baseline comparison](validation/images/phase28_abb6640_link5_baseline.jpg)

![Actual production comparison](validation/images/phase28_abb6640_link5_candidate.jpg)

**[motoman_gp12_support/meshes/visual/gp12_link_1_s.stl](https://github.com/ros-industrial/motoman/blob/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp12_support/meshes/visual/gp12_link_1_s.stl)** · 18,064 original triangles, BSD-3-Clause. Baseline F, 11,348 CAD faces, 7 solids, 14885 free edges, 0 invalid faces, 238.83 s. Production C, 15,991 CAD faces, 0 solids, 8 shells, 0 free edges, 0 invalid faces, 437.31 s. Every measured source shell matched independently, full source triangle coverage, combined deviation 0.010000001 mm. Reference shells, not material solids.

![Actual baseline comparison](validation/images/phase28_gp12_link1_baseline.jpg)

![Actual production comparison](validation/images/phase28_gp12_link1_candidate.jpg)

**[motoman_gp8_support/meshes/visual/gp8_link_4_r.stl](https://github.com/ros-industrial/motoman/blob/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp8_support/meshes/visual/gp8_link_4_r.stl)** · 15,132 original triangles, BSD-3-Clause. Baseline C, 11,898 CAD faces, 1 solids, 0 free edges, 0 invalid faces, 235.22 s.

![Actual baseline comparison](validation/images/phase28_gp8_link4_baseline.jpg)

**[motoman_gp50_support/meshes/gp50/visual/link_1_s.stl](https://github.com/ros-industrial/motoman/blob/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp50_support/meshes/gp50/visual/link_1_s.stl)** · 14,614 original triangles, BSD-3-Clause. Baseline F, 12,641 CAD faces, 8 solids, 9732 free edges, 1 invalid faces, 255.67 s. Production C, 14,609 CAD faces, 0 solids, 11 shells, 0 free edges, 0 invalid faces, 321.02 s. Every measured source shell matched independently, full source triangle coverage, combined deviation 0.010000000 mm. Reference shells, not material solids.

![Failed baseline, source only](validation/images/phase28_gp50_link1_baseline.jpg)

![Actual production comparison](validation/images/phase28_gp50_link1_candidate.jpg)

<a id="phase-29"></a>

## Phase 29: connected source residuals and measured surface frontier proofs

[Structured actual validation record](validation/phase_0202_results.json). Measured source adjacency and normal singular-value decomposition identify small residual cylinders. Adjacent surface-frontier packets are expanded only with complete source coverage, continuous error and trim recomputed. Independent STEP acceptance is unchanged; grade C with explicit reference remnants never counts as reverse success.

| Real model | Raw mesh triangles | Phase 28 → current CAD faces | Source reference facets | Reference area fraction | Combined error mm | Seconds |
|---|---:|---|---|---|---:|---:|
| festo_body01 | 19,566 | B 178 → B 178 | 0 → 0 | 0.00000000% → 0.00000000% | 0.019504939 | 247.85 |
| festo_body02 | 4,838 | B 134 → B 134 | 0 → 0 | 0.00000000% → 0.00000000% | 0.035333728 | 107.25 |
| festo_body04 | 10,786 | B 201 → B 201 | 0 → 0 | 0.00000000% → 0.00000000% | 0.038756390 | 279.54 |
| festo_body05 | 31,110 | B 264 → B 264 | 0 → 0 | 0.00000000% → 0.00000000% | 0.019358455 | 138.50 |
| festo_body06 | 11,720 | C 195 → B 173 | 23 → 0 | 0.07019347% → 0.00000000% | 0.039561876 | 309.71 |
| festo_body07 | 10,246 | C 295 → C 219 | 109 → 15 | 0.57903998% → 0.04089062% | 0.044069507 | 238.95 |
| festo_body09 | 17,354 | B 214 → B 214 | 0 → 0 | 0.00000000% → 0.00000000% | 0.019441676 | 54.90 |

Valve 06: 195→173 CAD faces; 23→0 source reference facets; 13 new measured source-topology proofs, combined error 0.039561876 mm. Grade B. No source reference facets and independent acceptance passed.

![Actual source mesh and STEP readback](validation/images/phase29_festo_body06.jpg)

Valve 07: 295→219 CAD faces; 109→15 source reference facets; 35 new measured source-topology proofs, combined error 0.044069507 mm. Grade C. Reference facets remain; not a successful reverse reconstruction.

![Actual source mesh and STEP readback](validation/images/phase29_festo_body07.jpg)

All 70 modules: 400 passed, 1 skipped, zero failed. All ten real controls retain their grades. test_crash_resilience.py (concurrent timeout) passed complete isolated module reruns under low load, without changing assertions. Initial concurrent outcomes are retained in the structured record.

### Additional real engineering source diagnostics

These three actual runs used the previously published main 8c8d34d. Original CAD was used solely to derive test meshes and to perform post-conversion comparison, never for fitting; unavailable deviations remain null.

**[festo_body03](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Manifolds/FESTO/VALVULA%205-2%20VIAS%20PNEUMATICA%20SIMPLES%20SOLENOIDE.STEP)** · CC BY 3.0 (FreeCAD Library). Original CAD 194 faces, independently tessellated source 24,042 triangles; STEP readback 246 CAD faces, 1 solids, 0 free edges, 0 invalid faces; combined error 0.041251747 mm; 137.65 s; grade C. Reverse acceptance not passed; diagnostic evidence only.

![Actual source mesh and acceptance evidence](validation/images/phase29_festo_body03.jpg)

**[flange_pt201_11](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/spectrometer/flange_pt201_11.hh.sat.stp)** · [NIST source terms](https://github.com/usnistgov/engineering-design-models/blob/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/LICENSE.md). Original CAD 67 faces, independently tessellated source 9,924 triangles; STEP readback 77 CAD faces, 1 solids, 0 free edges, 0 invalid faces; combined error 0.020586538 mm; 43.63 s; grade B. Independent acceptance passed.

![Actual source mesh and acceptance evidence](validation/images/phase29_flange_pt201_11.jpg)

**[main_blocka_new](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/spectrometer/main_blocka_new.hh.sat.stp)** · [NIST source terms](https://github.com/usnistgov/engineering-design-models/blob/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/LICENSE.md). Original CAD 159 faces, independently tessellated source 62,738 triangles; STEP readback 587 CAD faces, 0 solids, 5826 free edges, 3 invalid faces; combined error — mm; 82.19 s; grade F. Reverse acceptance not passed; diagnostic evidence only.Invalid STEP could not be fully tessellated; source view only.

![Actual source mesh and acceptance evidence](validation/images/phase29_main_blocka_new.jpg)

<a id="phase-30"></a>

## Phase 30: measured terminal source packets and all seven valve bodies

[Structured actual validation record](validation/phase_0205_results.json) Small terminal packets are proposed solely from measured shared source edges. Their complete existing cylinder or measured height-field charts are rebuilt and independently verified, including source coverage, UV trim and continuous geometric bounds. Numerically thin source triangles only qualify against an already supported actual cylinder with full vertex and chord proof, never a normal-only guess. Global acceptance thresholds are unchanged.

| Real model | Raw mesh triangles | Phase 29 → current CAD faces | Source reference facets | Combined error mm | Seconds |
|---|---:|---|---|---:|---:|
| festo_body01 | 19,566 | B 178 → B 178 | 0 → 0 | 0.019504939 | 129.76 |
| festo_body02 | 4,838 | B 134 → B 134 | 0 → 0 | 0.035333728 | 82.97 |
| festo_body04 | 10,786 | B 201 → B 201 | 0 → 0 | 0.038756390 | 172.34 |
| festo_body05 | 31,110 | B 264 → B 264 | 0 → 0 | 0.019358455 | 138.42 |
| festo_body06 | 11,720 | B 173 → B 173 | 0 → 0 | 0.039561876 | 155.76 |
| festo_body07 | 10,246 | C 219 → B 204 | 15 → 0 | 0.044069507 | 115.12 |
| festo_body09 | 17,354 | B 214 → B 214 | 0 → 0 | 0.019441676 | 75.23 |

Valve body 07: 219→204 CAD faces, 15→0 source reference facets, 8 new terminal packet proofs. Complete coverage of 10,254 normalized source triangles; combined error 0.044069507 mm, relative volume difference 0.001604%. One valid closed solid, zero free edges and zero invalid faces. 51 cylinders, 9 cones, 57 B-spline surfaces, and 87 planes. All seven real valve bodies are independently verified grade B.

![Actual source mesh and independent STEP readback](validation/images/phase30_festo_body07.jpg)

All 70 modules: 402 passed, 1 skipped, zero failed. All ten real controls retain their grades. test_fbx_and_perf.py (concurrent failure) passed complete isolated module reruns without changing assertions; initial outcomes are in the structured record.

The previously documented NIST complex machined block remains unaccepted; successful valve cases do not erase other failures: [prior real-source diagnostics](#phase-29).

<a id="phase-31"></a>

## Phase 31: measured micro-surfaces and dense source recovery

[Structured actual validation record](validation/phase_0212_results.json) Measured torus parameters, periodic trims and actual source topology are verified using a continuous Hessian error bound on each source UV triangle. Micro-cylinder fan triangles require dense observed radial stations, strict source vertex residuals and the same continuous chord proof. Raw measured fits are retained and attempted only after ordinary native and surface recovery fails; source indices, boundaries and independent STEP acceptance are unchanged. Final small, genuinely connected source groups may reprove an adjacent measured chart; numerically unstable thin-facet normals never replace complete vertex, trim and continuous error proofs.

**[NIST machined block](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/spectrometer/main_blocka_new.hh.sat.stp)**, 62,738 original source triangles, mm units, [source terms](https://github.com/usnistgov/engineering-design-models/blob/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/LICENSE.md). Prior grade F: 587 faces and 5,826 free edges. Actual production grade B: 344 CAD faces, one valid closed solid, zero free edges, zero invalid faces. 198 cylinders, 27 tori, 21 B-spline surfaces, 98 planes. Full coverage of 62,738 source triangles; 0 reference triangles (0.00000000% of measured source area), 27 continuous torus proofs; combined deviation 0.017135487 mm, relative volume difference 0.085000%, elapsed 223.10 seconds. The same source was actually measured as F587 → C368 (24 exact reference facets, unpublished candidate) → B344 (zero reference facets). The final 7 genuinely connected source-group proofs remove the residuals without weakening the error gate. The intermediate C is not a successful reverse reconstruction. No source reference facets; independent acceptance passed.

![Actual original mesh versus independently read-back production STEP](validation/images/phase31_main_blocka_new.jpg)

All 71 modules: 406 passed, 1 skipped, zero failed. The seven valves and ten real controls retain grades and topology, and the two additional real CAD-derived controls retain their grades.
