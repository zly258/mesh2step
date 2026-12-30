# Real conversion validation / 真实模型转换验证

> **阶段性验证，不是最终发行版验收。** 每个可核验的 STEP 对照图均来自实际文件重新读入，左图为输入网格三角边，右图为实际 CAD 拓扑边；未生成/未保留/未验证的历史结果只展示源网格，不重画或模拟 STEP。报告不分发 STL、FBX 或 STEP 模型。

**最新阶段 / Latest:** [真实阀体零参考片曲面恢复（第二十七阶段）](#phase-27) · [真实源相邻曲面补全（第二十六阶段）](#phase-26) · [真实机器人重建加速（第二十五阶段）](#phase-25) · [最新结构化实测记录](validation/phase_0187_results.json)

**Historical initial scope:** Public mechanical CAD and manufacturer mesh files; historical large-model and organic stress tests separately identified. 58 source/test records (including density variants, one collected input without a verified historical run, and one isolated industrial NURBS patch), 42 actual comparison images and 16 source-only images. A/B count as verified sample-based closed-solid recovery; C is reference-only; F failed. Neither sampled deviation nor source model quality establishes certified manufacturing accuracy.

**初始历史验证基线：** [main e355255](https://github.com/zly258/mesh2step/commit/e35525509389c7801b031d2c0eae62eb855bf8ef)，44 个测试模块全部通过（并行负载下唯一计时失败隔离复测通过）。核心 30 数据记录：6A、2B、22C；C/F 不计逆向成功。FBX 分件已在本次代码批次通过全套 45 模块回归与新解析器 11 项专项；NURBS 局部试验仍为开发候选，表中明确标注。数据来源与许可在每项下方，原始 CAD 派生 STL/FBX 非厂商直接发布网格。

| 等级 Grade | 含义 Meaning |
|---|---|
| A | 有效闭合实体，解析重建，独立采样验收 / analytic recovered solid |
| B | 有效闭合实体，混合曲面，独立采样验收 / mixed-surface recovered solid |
| C | 参考级（可能闭合三角面、开放壳等），不计成功 / reference only |
| F | 失败 / failed |

## 数据总览 / Case index

[结构化记录 / Machine-readable metrics](validation/results.json)

| # | 数据 / Source case | 来源 / Source | Triangles | CAD faces | Solids | Grade | Max sample (mm) | Time (s) | Evidence |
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
| 50 | abb_irb6640_link_2 | [source](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb6600_support/meshes/irb6640/visual/link_2.stl) | 35797 | — | — | 未验收 | — | — | [source only](validation/images/abb_irb6640_link_2.jpg) |
| 51 | abb6700_link2 | [source](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb6700_support/meshes/irb6700_200_260/visual/link_2.stl) | 13170 | 6688 | 0 | F | 2.93757 | 32.94 | [source only](validation/images/abb6700_link2.jpg) |
| 52 | gp8_link2 | [source](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp8_support/meshes/visual/gp8_link_2_l.stl) | 20428 | 20428 | 1 | C | 0.00000 | 108.72 | [actual comparison](validation/images/gp8_link2.jpg) |
| 53 | gp12_link2 | [source](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp12_support/meshes/visual/gp12_link_2_l.stl) | 16218 | 12418 | 0 | F | 1.14222 | 84.76 | [source only](validation/images/gp12_link2.jpg) |
| 54 | gp180_base | [source](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp180_support/meshes/gp180_120/visual/base_link.stl) | 13228 | 8844 | 0 | F | 0.50398 | 139.98 | [source only](validation/images/gp180_base.jpg) |
| 55 | nist_cmu_scanner_potentiometer_sleeve | [source](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/scanner/potentiometer_sleeve.hh.sat.stp) | 2052 | 16 | 1 | A | 0.00954 | — | [actual comparison](validation/images/nist_cmu_scanner_potentiometer_sleeve.jpg) |
| 56 | nist_cmu_scanner_support_frame | [source](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/scanner/support_frame.hh.sat.stp) | 4256 | 73 | 1 | A | 0.01045 | — | [actual comparison](validation/images/nist_cmu_scanner_support_frame.jpg) |
| 57 | nist_spectrometer_block_144882 | [source](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/spectrometer/main_blocka_new.hh.sat.stp) | 144882 | 107 | 1 | B | 0.00554 | 22.26 | [actual comparison](validation/images/nist_spectrometer_block_144882.jpg) |
| 58 | gp8_local_spline_1 | [source](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp8_support/meshes/visual/gp8_link_2_l.stl) | 40 | 1 | 0 | C | 0.03734 | — | [actual comparison](validation/images/gp8_local_spline_1.jpg) |

## 分项效果 / Case comparisons

每项记录可独立打开图像。所有图片源自实际几何；历史记录和当前回读等级可能不同，以对应记录版本、图示及 JSON 为准。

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
<summary>50 · abb_irb6640_link_2 · 未验收 · source_only</summary>

- Source: [abb_irb6640_link_2](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb6600_support/meshes/irb6640/visual/link_2.stl)
- License: Apache-2.0
- Evidence: historical pressure test; no validated output retained
- Input unit: m; comparisons in mm.
- Note: 已收集的真实源文件；当前没有此前实际转换结果，不计测试成功或失败。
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
- Note: 从 GP8 link2 原始网格选取40三角面的曲面，非整个构件；原数据单位 m，局部归一 mm。
- Input SHA-256: `5b780bc729ee444c6f60f0b24774fda777e928528cb4863e8e69f54fb6fab698`
- Recorded reasons: not a fully valid closed solid or solid assembly; source is not a closed oriented volume; source volume unavailable or differs by more than 1%; multi-component identity has not been verified

![gp8_local_spline_1 — actual](validation/images/gp8_local_spline_1.jpg)

</details>

## FBX 独立层级与坐标验证 / FBX hierarchy and placement

真实 NIST scanner CAD 原五个实体逐件网格化，保持原位置（FBX 分组与名称为测试数据，不是厂商原始文件）。96,898 三角面 → 130 个 STEP CAD 面、5 个闭合实体、零自由边、零无效面；逐件 4A+1B，整体 B，60.85 s，整体积误差 0.015233%。另用 Assimp 自带三份公开 ASCII 7.5 场景及一份原生二进制 FBX 测试原始层级、镜像、旋转中心、同名/Unicode、文件单位；13 个原始 occurrence 与独立 Assimp 读取的世界坐标一对一，最大顶点差 0.000016 mm。这些是格式回归，不是机械模型成功率。

## NURBS 局部验证 / Genuine NURBS fallback

GP8 真实工业铸件 20,428 三角面最终仍是闭合精确面片 C；不能宣传为成功逆向。真实局部非平面 40 三角面的源片转换成一个原生 B 样条曲面，局部双向采样误差 0.037324 / 0.037342 mm，开放参考 C（非完整实体）。目标是解析面优先、源支持光滑曲面其次、面片只作最后参考。

## 注意 / Limitations

- 几何误差为确定性双向采样估计，不是连续 Hausdorff 证明。所有源单位应核对。厂家可视化网格不是原制造 CAD。
- 同型号不同网格密度作为独立输入记录，不重复计为不同制造零件。历史未完整保留的结果不能认定为当前成功。
- 所有数据使用来源声明许可，图片供公开技术验证；NASA 资源遵守其使用指南，不暗示其背书或认证。

## Strict failure triage / 严格失败分类

核心 22 个 C 级工业件中，原输入有 5 个非闭合网格，17 个存在同轴/同心圆弦高下界超过 0.05 mm 的局部源分辨率冲突（两类重叠，合计 18 个）。这是局部源证据，不代表整个模型不可改进，更不证明名义设计尺寸。剩余 IRB120、D500、GP50、GP8 四件优先严格修复，严格阈值不放宽。详见 [真实分类记录](validation/strict_failure_triage.json)。


## Follow-up: Source-preserving components and measured NURBS / 分件与实测曲面复测

All rows below reuse the original sources linked above. The new comparison images are generated by independently reading the actual new STEP files, not by drawing the STL twice. Current strict tolerance remains **0.05 mm**. Closed reference solids and partial surface recovery do not become A/B if analytic or mixed-surface fidelity is insufficient. Prior rows are historical baselines, not overwritten.

| Source case | Baseline native faces / solids / grade | Retest native faces / solids / free edges / grade | Strict max sampled deviation (mm) | Detail |
|---|---|---|---:|---|
| Motoman D500 link 2 | 4936 / 0 / C | 4635 / 5 / 0 / C | individually source-verified | Five independently positive, original STL components retained in native XDE assembly. Exact faceted residuals remain. |
| Motoman GP8 wrist | 636 / 1 / C | 392 / 1 / 0 / C | 0.06518 | Two actual source-measured periodic B-spline faces, no false filling. Strict deviation still exceeds threshold. |
| ABB IRB120 wrist | 99 / 0 / C | 132 / 1 / 0 / C | 0.06817 | Bounded sharper segmentation recovered a valid closed solid without increasing tolerance; 0.4372% volume error. |
| Motoman GP12 wrist | 14 / 1 / A | 14 / 1 / 0 / A | 0.04926 | Verified A regression retained. |
| NIST scanner assembly (STL) | 142 / 4 / C | 142 / 4 / 394 / F | 0.03917 | 116742 input triangles, all 5 source occurrences detected, only 4 closed verified. The remaining 79434-triangle positive component has an open shell. Failed assembly, even though sampled exterior error is small. |

**D500 actual comparison / 五个源零件：**

![D500 original facets and reconstructed STEP native topology](validation/images/d500_stl_parts_0045.jpg)

**GP8 actual comparison / 保留源材料的 NURBS：**

![GP8 original facets and reconstructed STEP native topology](validation/images/gp8_strict_0045.jpg)

**IRB120 actual comparison / 闭合拓扑：**

![IRB120 original facets and reconstructed STEP native topology](validation/images/irb120_retry_0045.jpg)

The GP8 source contains intersecting projected near-planar triangles. A seemingly closed candidate obtained by filling the free triangular loop was rejected because its area was already covered by native geometry. Source triangle multiplicity is now preserved, even when this requires more planar reference faces. For the curved bands, source radial rays produce native quadratic periodic B-splines and the local source check uses spatial and native-face witnesses. These are reference improvements, not a declaration that all curves or dimensions were recovered as design-intent CAD.

[Independent retest metrics / 独立回读复测详细数据](validation/retest_source_components.json)

**Metric clarification:** Legacy STL API `brep_rms_mm` describes the reconstruction-time fit/evaluation (for split STL, the maximum per-component pre-export metric). The independent actual STEP `delivery_audit.deviation` is a different and more conservative measure; all strict grades and figures in this report use actual STEP readback. A bounded complete native assembly may remain grade C when strict geometric tolerance is not met. A missing, unclosed or materially mismatched occurrence remains F. No A/B threshold was relaxed.


### Recovered NIST scanner STL assembly / 失败装配体的实际修复复测

The source is the same 116,742-triangle metric STL derived from the public [NIST engineering CAD archive, scanner assembly](https://github.com/usnistgov/engineering-design-models/blob/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/scanner-2/scanner-all.hh.sat.stp). The previously open 79,434-triangle fourth positive source component was reconstructed separately using **only STL vertices and source connectivity**. The original CAD was read separately afterwards for independent verification, not used to generate the recovered shape.

| Actual readback / STEP 实际回读 | Source triangles | CAD faces | Valid solids | Free edges | Grade | Max two-way sample (mm) | Time (s) |
|---|---:|---:|---:|---:|---|---:|---:|
| Fourth part, previous failed trial | 79434 | 82 | 0 | 394 | C | 0.03864 | — |
| Fourth part, source-constrained profiles and holes | 79434 | 38 | 1 | 0 | B | 0.00739 | 24.83 |
| Complete assembly, previous trial | 116742 | 142 | 4 | 394 | F | 0.03917 | 120.98 |
| Complete assembly, recovered | 116742 | 98 | 5 | 0 | B | 0.01026 | 104.41 |

All five source occurrences were independently checked at their original placements. The recovered assembly has a 0.0230% volume difference relative to the supplied mesh and zero invalid faces. Actual native curves and holes are retained, not an exact-triangle fallback. The original native CAD for the fourth part (53 faces) was independently compared against the recovered STEP (38 faces): worst sampled CAD-to-CAD deviation 0.00338 mm, volume difference 0.0611%, bounding box difference below 0.000001 mm. Both directions use separate actual native tessellation, not the source STL reused as a picture. These are sampled checks, not manufacturing certification.

![Recovered lens housing, original mesh triangles versus actual native STEP](validation/images/nist_lens_component4_recovered_0046.jpg)

![Recovered NIST five-piece assembly, original STL versus actual native STEP](validation/images/nist_scanner_stl_recovered_0046.jpg)

[Original native CAD comparison metrics / 原始CAD独立对照数据](validation/nist_original_cad_comparison.json)

**Additional reference-only retests (not A/B successes).** The GP8 originally had 636 source triangles, now 389 retained native faces (including two real B-splines), one closed solid, zero free edges, max sample 0.06518 mm. GP50 1188→384 faces, one closed solid, 0.06124 mm. SDA10F 1074→229 faces, two closed solids, 0.08434 mm. AR2010 1558→659 faces, one closed solid, 0.08316 mm. These remain C and exceed the strict maximum; face count reduction is not an accuracy claim.

![GP8 actual final retest](validation/images/gp8_final_0046.jpg)

![motoman_sda10f_wrist actual retest](validation/images/motoman_sda10f_wrist_retest_0046.jpg)

![motoman_gp50_wrist actual retest](validation/images/motoman_gp50_wrist_retest_0046.jpg)

![motoman_ar2010_wrist actual retest](validation/images/motoman_ar2010_wrist_retest_0046.jpg)


## Phase 5: topology-preserving cleanup, source-supported blind bores and mixed planar blends / 第五阶段

**回归：55 个测试模块，315 项全部通过。** Final candidate regression: all 55 test modules / 315 tests passed on Linux with OCP 8; Windows packaging remains unverified.

**新增三次实际 A 级转换验收（两种真实 CAD 来源，其中同一工具的 STL/FBX 分开测试），仍有参考级和失败案例。** 原始网格与 STEP 对照为实际文件重新绘制；本节按实际试验留档，不与前期 58 项历史记录重复计算成功率。源 CAD 派生 STL/FBX 明确区分，原始 CAD 只用于网格生成及转换后的独立验证，不参与逆向识别。0.05 mm 双向采样、体积、闭合与部件核验门槛未放宽；不是连续 Hausdorff 或制造认证。

- **真实微小三角面清理错误**：整件螺丝刀源 CAD 派生 FBX 中，48 三角面的刀杆原本确实闭合，两个面积约 8.70e-11 mm² 的正面积源三角面被固定清理阈值误删后变开口。只在源边关联原本闭合、删面会破坏闭合时保留正面积细片；真实零面积面仍清理。不猜测、不补孔。原生 STEP 90 面、2/2 原始部件各自 A、零自由边，整体最大采样误差 0.004999 mm。原始 CAD 后验逐件最大差 0.002910 mm。同一螺丝刀的整体 STL 原本 C65 面、一个实体和开放壳；本阶段保留源细片后，11,124 个三角面 → 66 原生面，2/2 正向闭合源件逐件验证、零自由边，最大采样偏差 0.00748 mm，13.59 秒（A）。STL 本身没有对象层级，不宣称恢复不存在的层级信息。
- **碎片盲孔侧壁**：按源拓扑完整端环和实际相邻面合并被分裂的孔壁，测量源网格射线生成紧凑周期 B 样条而非猜测圆柱；验证严格源局部几何。满足完整环匹配及真实平面支持时复用原生曲边，保留原有其他孔，禁止重叠源三角合并。GP8 仍 C，不能作为完整解析转换成功。
- **平面与密集圆角混合**：光谱仪连杆两处大平面（每处仅两个三角面）被大量小圆角三角面误导成圆柱，原先真实偏差达 0.313 mm。按面积和严格共面关联拆回真实平面并重拟合相邻圆角；原生修剪经实际 STEP 回读后才保留参考。最终 107 个原生面，最大双向采样误差 0.01957 mm，无无效面；仍有 1507 自由边，未闭合，因此仍为 C。之前错误候选和完整精确面片兜底均记录在下表。
- **GP50**：当前环境相同源码基线和候选均为 C435 面、同一采样最大偏差 0.062885 mm；历史第四阶段 384 面的运行结果保留，不把本阶段约束外的计时差异宣传为优化。通过孔分支未做有害全局曲面收紧。

[机器可读实测数据、来源、哈希、逐件及原始 CAD 对比](validation/phase_0058_results.json)

| Source / 数据 | Triangles | Native faces | Solids | Free edges | Grade | Max sampled mm | Seconds | Evidence |
|---|---:|---:|---:|---:|---|---:|---:|---|
| [NIST 光谱仪后板 / rear plate](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/spectrometer/rear_plate_36.hh.sat.stp) | 9,204 | 60 | 1 | 0 | A | 0.000237 | 1.82 | [actual comparison](validation/images/phase5_nist_rear_plate.jpg) |
| [NIST 一字螺丝刀 / screwdriver FBX](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/Tools/5mm_flathead_screwdriver.hh.sat.stp) | 36,088 | 90 | 2 | 0 | A | 0.004999 | 18.31 | [actual comparison](validation/images/phase5_nist_screwdriver_fbx.jpg) |
| [NIST 光谱仪连杆 / linkage arm initial fallback](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/spectrometer/main_linkage_arm_6a_scaled_unpositioned_front.hh.sat.stp) | 10,942 | 10,942 | 1 | 0 | C | 0.000000 | 44.90 | [actual comparison](validation/images/phase5_nist_linkage_arm_exact.jpg) |
| [NIST 光谱仪连杆 / linkage arm native reference](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/spectrometer/main_linkage_arm_6a_scaled_unpositioned_front.hh.sat.stp) | 10,942 | 107 | 0 | 1507 | C | 0.019569 | 10.42 | [actual comparison](validation/images/phase5_nist_linkage_arm_native.jpg) |
| [NIST 一字螺丝刀 / screwdriver STL](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/Tools/5mm_flathead_screwdriver.hh.sat.stp) | 11,124 (11,122 retained) | 65 | 1 | 0 | C | 0.007006 | 49.38 | [actual comparison](validation/images/phase5_nist_screwdriver_stl.jpg) |
| [NIST 一字螺丝刀 / screwdriver STL recovered](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/Tools/5mm_flathead_screwdriver.hh.sat.stp) | 11,124 | 66 | 2 | 0 | A | 0.007478 | 13.59 | [actual comparison](validation/images/phase5_nist_screwdriver_stl_recovered.jpg) |
| [abb_irb4400_support/meshes/irb4400l_30_243/visual/link_3.stl](https://github.com/ros-industrial/abb/blob/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb4400_support/meshes/irb4400l_30_243/visual/link_3.stl) | 2,860 | 2,304 | 3 | 0 | C | 0.026504 | 45.49 | [actual comparison](validation/images/phase5_006-038.jpg) |
| [abb_irb4400_support/meshes/irb4400l_30_243/visual/link_4.stl](https://github.com/ros-industrial/abb/blob/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb4400_support/meshes/irb4400l_30_243/visual/link_4.stl) | 1,542 | 623 | 3 | 0 | C | 0.024514 | 106.26 | [actual comparison](validation/images/phase5_006-039.jpg) |
| [abb_irb6700_support/meshes/irb6700/visual/link_5.stl](https://github.com/ros-industrial/abb/blob/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb6700_support/meshes/irb6700/visual/link_5.stl) | 3,008 | 1,761 | 0 | 2817 | C | 0.077055 | 42.06 | [actual comparison](validation/images/phase5_006-070.jpg) |
| [abb_irb7600_support/meshes/irb7600/visual/link_6.stl](https://github.com/ros-industrial/abb/blob/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb7600_support/meshes/irb7600/visual/link_6.stl) | 2,322 | 576 | 1 | 0 | C | 0.006541 | 13.75 | [actual comparison](validation/images/phase5_006-085.jpg) |
| [Yaskawa GP8 腕部 / wrist](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp8_support/meshes/visual/gp8_link_6_t.stl) | 636 | 330 | 1 | 0 | C | 0.058613 | 45.17 | [actual comparison](validation/images/phase5_gp8_wrist.jpg) |
| [Yaskawa GP50 腕部 / wrist](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp50_support/meshes/gp50/visual/link_6_t.stl) | 1,188 | 435 | 1 | 0 | C | 0.062885 | 75.15 | [actual comparison](validation/images/phase5_gp50_wrist.jpg) |

![NIST 光谱仪后板 / rear plate, source mesh and actual native STEP](validation/images/phase5_nist_rear_plate.jpg)

![NIST 一字螺丝刀 / screwdriver FBX, source mesh and actual native STEP](validation/images/phase5_nist_screwdriver_fbx.jpg)

![Yaskawa GP8 腕部 / wrist, source mesh and actual native STEP](validation/images/phase5_gp8_wrist.jpg)

![NIST 光谱仪连杆 / linkage arm native reference, source mesh and actual native STEP](validation/images/phase5_nist_linkage_arm_native.jpg)

![NIST 一字螺丝刀 / screwdriver STL recovered, real STL and recovered STEP](validation/images/phase5_nist_screwdriver_stl_recovered.jpg)

Previous NIST scanner assembly regression on the final candidate retained 98 native faces, all five valid closed solids, zero free/invalid edges and exactly the same 0.010255 mm worst sampled deviation (B).

All other measured references and prior failed cases remain in the machine-readable report. A/B are not asserted for open surfaces, invalid topology, unrecovered source geometry, or exact triangle fallbacks.

## Phase 6: complete measured ring profiles, medium-density intersecting bores, and conservative native reference repair / 第六阶段

本阶段新增真实 NIST 工业基准以及 FreeCAD Library 社区公开机械、管道和装配数据。原始 STEP 仅用于生成独立网格输入及转换后对照，不参与网格识别。相同波纹管的不同密度是压力复验，不作为不同物理零件统计。所有 A/B 严格保留独立回读、双向几何采样、体积、闭合及原件身份验收；C/F 不计成功。

**主要修复：** ① 完整同轴源环通过精确 meridian 图、所有原始三角面覆盖及双向验证后整体回转，保留真实圆锥/圆柱/平面；失败的 13,004 面片波纹管 → 35 CAD 面 A，同一源 CAD 的 82,160 和 407,440 三角面也通过。② 中密度（5,000–10,000 三角面）允许已证实完整圆环支持的相交圆柱源分区，PVC 三通由 C1106 原生/参考面、0 实体、715 自由边 → A32 原生面、1闭合、0自由边。③ 对真实连杆源支持曲面，允许仅恢复唯一对应原生支持的不可网格化修剪面，分组保留方向冲突面而不删除，C107 面的自由边从 1507 减至 443，仍未闭合。

[Phase 6 机器可读实测数据、版本固定来源、许可证、作者归属、原始 CAD 对照和每件身份验证](validation/phase_0063_results.json)

| Source / 数据 | Triangles | Native faces | Solids | Free edges | Grade | Max sampled mm | Seconds | Evidence |
|---|---:|---:|---:|---:|---|---:|---:|---|
| [NIST 光谱仪波纹管 / bellows initial](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/spectrometer/bellow_lower.hh.sat.stp) | 13,004 | 13,004 | 1 | 0 | C | 0.000000 | 47.23 | [actual comparison](validation/images/phase6_bellows_before.jpg) |
| [NIST 光谱仪波纹管 / bellows recovered](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/spectrometer/bellow_lower.hh.sat.stp) | 13,004 | 35 | 1 | 0 | A | 0.002009 | 2.26 | [actual comparison](validation/images/phase6_bellows_recovered.jpg) |
| [NIST 同一波纹管，82,160 三角面](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/spectrometer/bellow_lower.hh.sat.stp) | 82,160 | 35 | 1 | 0 | A | 0.002009 | 3.78 | [actual comparison](validation/images/phase6_bellows_dense_82160.jpg) |
| [NIST 同一波纹管，407,440 三角面首次 F](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/spectrometer/bellow_lower.hh.sat.stp) | 407,440 | 801 | 0 | 1709 | F | 0.144091 | 18.09 | [source only](validation/images/phase6_bellows_407440_failed.jpg) |
| [NIST 同一波纹管，407,440 三角面恢复](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/spectrometer/bellow_lower.hh.sat.stp) | 407,440 | 35 | 1 | 0 | A | 0.002009 | 11.15 | [actual comparison](validation/images/phase6_bellows_407440_recovered.jpg) |
| [NIST 轴承支柱 / bearing post](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/spectrometer/bearing_post_56_front.hh.sat.stp) | 6,356 | 21 | 1 | 0 | A | 0.000751 | 1.28 | [actual comparison](validation/images/phase6_bearing_post.jpg) |
| [NIST 电机套筒 / motor sleeve](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/scanner/motor_sleeve.hh.sat.stp) | 852 | 10 | 1 | 0 | A | 0.005892 | 0.53 | [actual comparison](validation/images/phase6_motor_sleeve.jpg) |
| [NIST 光谱仪连杆 / linkage arm partial topology](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/spectrometer/main_linkage_arm_6a_scaled_unpositioned_front.hh.sat.stp) | 10,942 | 107 | 0 | 443 | C | 0.019569 | 18.47 | [actual comparison](validation/images/phase6_linkage_reference.jpg) |
| [FreeCAD Library DN15 FIG130 / threaded tee](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Pipes%20and%20tubes/DN15_FIG_130.step) | 2,548 | 7 | 1 | 0 | A | 0.004938 | 6.87 | [actual comparison](validation/images/phase6_freecad_dn15.jpg) |
| [FreeCAD Library PVC Tee 32mm initial](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Pipes%20and%20tubes/PVC%20Tee%2032mm.step) | 6,768 | 1,106 | 0 | 715 | C | 0.004996 | 59.66 | [actual comparison](validation/images/phase6_freecad_pvc_tee_before.jpg) |
| [FreeCAD Library PVC Tee 32mm recovered](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Pipes%20and%20tubes/PVC%20Tee%2032mm.step) | 6,768 | 32 | 1 | 0 | A | 0.004996 | 5.18 | [actual comparison](validation/images/phase6_freecad_pvc_tee_recovered.jpg) |
| [FreeCAD Library 微型真空泵 / vacuum pump](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electrical%20Parts/Motors/Vacuum%20Pump/Mini%20vacuum%20pump.step) | 27,978 | 226 | 7 | 0 | A | 0.008131 | 31.09 | [actual comparison](validation/images/phase6_freecad_vacuum_pump.jpg) |

**Source attribution / 来源归属：** NIST Engineering Design Models（公开公制 CAD 基准）；FreeCAD Library 社区资产 [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/)：PVC Tee 32mm — Javier Castellanos（[原始贡献](https://github.com/FreeCAD/FreeCAD-library/commit/13d7ff5be0d68af9acbdd6ab93b6c0ab223f6bb6)）；DN15 FIG130 — Tarzanete（[原始贡献](https://github.com/FreeCAD/FreeCAD-library/commit/4e7648b4dc613df58a0a437cc8255fa7b6d2884a)）；微型真空泵 — Charles Fox 上传的 OpenScout 公共零件（[贡献记录](https://github.com/FreeCAD/FreeCAD-library/commit/6ca91d1dc7aeedc40d40b4d37e65163b332941db)，原模型作者在 STEP 元数据中未另行标识）。后续组织或维护贡献记录见结构化来源。所有示例均注明派生的网格/FBX 和修改内容，非厂商目录认证。

![NIST 光谱仪波纹管 / bellows recovered, source and actual STEP](validation/images/phase6_bellows_recovered.jpg)

![NIST 同一波纹管，407,440 三角面恢复, source and actual STEP](validation/images/phase6_bellows_407440_recovered.jpg)

![NIST 光谱仪连杆 / linkage arm partial topology, source and actual STEP](validation/images/phase6_linkage_reference.jpg)

![FreeCAD Library PVC Tee 32mm recovered, source and actual STEP](validation/images/phase6_freecad_pvc_tee_recovered.jpg)

![FreeCAD Library 微型真空泵 / vacuum pump, source and actual STEP](validation/images/phase6_freecad_vacuum_pump.jpg)

失败诊断：407,440 三角面的首次候选因原先过低的源环数量上限退出，最终产生 F 诊断输出（不作为可用模型展示）；调整有限环数上限至 512、保持全部源环覆盖和独立实体核验而非放宽误差。连杆更宽松的缝合导致一个原生圆柱修剪面不可三角化，拒绝；恢复唯一匹配原生面且独立回读后才保留 C 参考，仍需进一步闭合。

最终候选真实回归：NIST scanner 116,742 三角面装配仍为 B，98 原生面、5/5 有效闭合实体、零自由边与无效面，采样最大偏差保持 0.010255 mm。

## Phase 7: exact dense tangent interfaces and measured partial coaxial surfaces / 第七阶段

**真实失败修复：** 从独立源端圆环恢复相切圆柱、圆锥、环面，以及精确圆柱–圆环–圆柱弯头。稠密网格相邻相切曲面不再错误合并；严格完整分区和独立 STEP 回读仍为验收门槛。源模型为 FreeCAD Library 社区公开 CAD 的公制 STL 或逐件 FBX 派生输入，原 CAD 不参与网格求解，仅作事后对比。所有 F/C 明确保留。

[实测数据、来源、许可、部件身份、事后 CAD 对照及最终候选回归](validation/phase_0066_results.json)

| Source / 数据 | Triangles | CAD faces | Solids | Free edges | Grade | Max sampled mm | Seconds | Evidence |
|---|---:|---:|---:|---:|---|---:|---:|---|
| [PVC 90° 弯头 / elbow initial](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Pipes%20and%20tubes/PVC%2090d%20Elbow%2032mm.step) | 90,390 | — | — | — | F | — | 54.52 | [source only](validation/images/phase7_pvc_elbow_before.jpg) |
| [PVC 90° 弯头 / elbow recovered](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Pipes%20and%20tubes/PVC%2090d%20Elbow%2032mm.step) | 90,390 | 22 | 1 | 0 | A | 0.016516 | 6.95 | [actual comparison](validation/images/phase7_pvc_elbow.jpg) |
| [DN15 冲压法兰 / stamped flange initial](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Pipes%20and%20tubes/DN15_Stamped_Flange.step) | 73,766 | — | — | — | F | — | — | [source only](validation/images/phase7_dn15_flange_before.jpg) |
| [DN15 冲压法兰 / stamped flange recovered](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Pipes%20and%20tubes/DN15_Stamped_Flange.step) | 73,766 | 19 | 1 | 0 | A | 0.045479 | 10.35 | [actual comparison](validation/images/phase7_dn15_flange.jpg) |
| [减速电机 / gearmotor flattened STL](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electrical%20Parts/Motors/DC%20motor/Yellow_gearmotor/L_shape/Yellow_gearmotor_L.step) | 11,974 | 199 | 3 | 0 | C | 0.007553 | 9.11 | [actual comparison](validation/images/phase7_gearmotor_flat.jpg) |
| [减速电机 / gearmotor six-body FBX](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electrical%20Parts/Motors/DC%20motor/Yellow_gearmotor/L_shape/Yellow_gearmotor_L.step) | 11,974 | 122 | 6 | 0 | A | 0.004980 | 59.93 | [actual comparison](validation/images/phase7_gearmotor_fbx.jpg) |
| [气缸 / pneumatic cylinder flattened STL](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Cylinders/PM-25-100-CYLINDER.STEP) | 13,786 | 397 | 0 | 3,490 | F | 2.174195 | 13.01 | [source only](validation/images/phase7_pneumatic_flat.jpg) |
| [气缸 / four-body FBX baseline](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Cylinders/PM-25-100-CYLINDER.STEP) | 13,786 | 12,878 | 4 | 0 | C | 0.004762 | 170.11 | [actual comparison](validation/images/phase7_pneumatic_fbx_before.jpg) |
| [活塞杆 / piston rod initial](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Cylinders/PM-25-100-CYLINDER.STEP) | 2,802 | 2,802 | 1 | 0 | C | 0.000000 | 13.34 | [actual comparison](validation/images/phase7_pneumatic_rod_before.jpg) |
| [活塞杆 / piston rod recovered](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Cylinders/PM-25-100-CYLINDER.STEP) | 2,802 | 17 | 1 | 0 | A | 0.008834 | 1.87 | [actual comparison](validation/images/phase7_pneumatic_rod.jpg) |
| [500L 水箱 / tank reference](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Pipes%20and%20tubes/Water%20tank%20500L%20flat.step) | 37,356 | 713 | 0 | 12,171 | C | 0.082832 | 31.54 | [actual comparison](validation/images/phase7_tank500l_reference.jpg) |
| [MGN15 直线滑轨 / linear slide](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Mechanical%20Parts/Bearings/linear_bearings/LinearSlide-MGN15x-Block.step) | 33,804 | 126 | 0 | 566 | F | 0.307641 | 8.83 | [source only](validation/images/phase7_linear_slide.jpg) |
| [气缸 / four-body FBX final](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Cylinders/PM-25-100-CYLINDER.STEP) | 13,786 | 10,093 | 4 | 0 | C | 0.008765 | 144.05 | [actual comparison](validation/images/phase7_pneumatic_fbx_after.jpg) |

**来源归属 / Source attribution:** FreeCAD Library 社区资产 [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/)；PVC 弯头 — [Javier Castellanos](https://github.com/FreeCAD/FreeCAD-library/commit/13d7ff5be0d68af9acbdd6ab93b6c0ab223f6bb6)；DN15 冲压法兰 — [Tarzanete](https://github.com/FreeCAD/FreeCAD-library/commit/4e7648b4dc613df58a0a437cc8255fa7b6d2884a)；减速电机 — [Charles Fox](https://github.com/FreeCAD/FreeCAD-library/commit/6ca91d1dc7aeedc40d40b4d37e65163b332941db) 上传的 OpenScout 社区零件，原作者未另标识；其他贡献记录见结构化 JSON。公开社区模型非厂商认证尺寸。所有图均为实测原始源网格与实际 STEP 回读。

**重要区分：** 扁平减速电机 STL 仅还原 3/6 个原始零件；同一真实来源逐件派生 FBX 保留 6/6，验证了显式对象分组优于粘连扁平源。气缸逐件 FBX 保留 4/4 原始对象，整体从 12,878 面降至 10,093 面，活塞杆恢复原生曲面，但两个对象仍完全面片兜底，C 不计成功；单独活塞杆在修复后由 C 2,802 面片转为 A 17 原生面。水箱、直线滑轨仍未闭合，未伪称成功。未完成的 HVAC 样本不计转换成功率。

事后比对原 CAD：PVC 弯头原 22 面与重建 22 面，最大采样差 0.00346 mm、体积相对差约 2.91e-8；法兰原 19 面与重建 19 面，最大 0.00979 mm、体积相对差约 5.05e-8；活塞杆原 22 面与重建 17 面，最大 0.00323 mm。事后原 CAD 证据不替代源网格验收。

![PVC 90° 弯头 / elbow recovered, source and actual STEP](validation/images/phase7_pvc_elbow.jpg)

![DN15 冲压法兰 / stamped flange recovered, source and actual STEP](validation/images/phase7_dn15_flange.jpg)

![减速电机 / gearmotor six-body FBX, source and actual STEP](validation/images/phase7_gearmotor_fbx.jpg)

![活塞杆 / piston rod recovered, source and actual STEP](validation/images/phase7_pneumatic_rod.jpg)

![气缸 / four-body FBX final, source and actual STEP](validation/images/phase7_pneumatic_fbx_after.jpg)

## Phase 8: crossed bore assembly, measured profiles and original signed cavities / 第八阶段

**真实失败修复：** 不再把真实相交孔小面片或被切断的圆锥面丢弃；使用精确源圆柱支持、邻接及局部线形母线重建。大型水箱全局测量轮廓必须逐片完整分配，盘帽同圆环的平面三角片不参与圆锥；每个源三角形的质心及三条边中点均有独立误差检查。滑块六边形端头以独立相邻平面及测得切向圆柱重建，原始负向内腔严格匹配，0.001 mm 原生缝合后回读。未放宽 0.05 mm A/B 验收门槛。

[实测结构化记录、真实来源、源网格/STEP哈希、逐对象或逐壳体核验、最终回归](validation/phase_0069_results.json)

| Source / 数据 | Triangles | Native faces | Solids | Free edges | Grade | Max sampled mm | Seconds | Evidence |
|---|---:|---:|---:|---:|---|---:|---:|---|
| [气缸四件完整 FBX / pneumatic assembly](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Cylinders/PM-25-100-CYLINDER.STEP) | 13,786 | 92 | 4 | 0 | A | 0.008765 | 10.18 | [actual comparison](validation/images/phase8_pneumatic_fbx_native.jpg) |
| [气缸端部 Part 2 / cylindrical and conical patches](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Cylinders/PM-25-100-CYLINDER.STEP) | 4,500 | 49 | 1 | 0 | A | 0.006344 | 4.33 | [actual comparison](validation/images/phase8_pneumatic_part2.jpg) |
| [气缸端部 Part 4 / crossed bores](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Cylinders/PM-25-100-CYLINDER.STEP) | 5,572 | 23 | 1 | 0 | A | 0.006432 | 3.56 | [actual comparison](validation/images/phase8_pneumatic_part4.jpg) |
| [500L 水箱 / 500L tank](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Pipes%20and%20tubes/Water%20tank%20500L%20flat.step) | 37,356 | 30 | 1 | 0 | A | 0.008672 | 11.96 | [actual comparison](validation/images/phase8_tank500l_native.jpg) |
| [MGN15 滑块 / linear guide block](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Mechanical%20Parts/Bearings/linear_bearings/LinearSlide-MGN15x-Block.step) | 33,804 | 132 | 1 | 0 | B | 0.003423 | 16.03 | [actual comparison](validation/images/phase8_linear_slide_native.jpg) |
| [HVAC 渐缩弯管 / large HVAC transition](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/HVAC/Ducts/Rectangular/Conections/Radius_elbow_transition.step) | 670,830 | — | — | — | F | — | 300.00 | [source only](validation/images/phase8_hvac_large_timeout.jpg) |

**前后验收：** 气缸完整 FBX 由 C 12,878（170.11s）→ C 10,093（144.05s）→ A 92（10.18s），四件位置/身份逐一验证。水箱由 C 713 面 / 12,171 自由边、0.08283 mm → A 30 原生面 / 零自由边。MGN15 滑块由 F 126 面 / 566 自由边、0.30764 mm → B 132 原生面 / 零自由边，保留一外壳、一真实封闭反向内腔，原始 CAD 178 面的事后双向采样最大差 0.00074 mm。HVAC 670,830 三角面三件真实源模型 300 s 超时，未交付 STEP，不计成功。GP8 仍然 C，最终本轮实测与旧 C 级结果同量级，时间受有限曲面回退预算影响。

**来源归属 / Source attribution:** [FreeCAD Library CC BY 3.0](https://creativecommons.org/licenses/by/3.0/)；源 STEP 版本固定、原作者和贡献历史见结构化记录。源 CAD 只用于网格派生与事后比对，不参与逆向拟合；FBX 来自原始实体分组，不宣称是厂商原生 FBX。

**事后原 CAD 对照：** 水箱原始 30 面与重建 30 面，最大采样差 0.00250 mm，体积相对差约 5.1e-10；气缸四件的各自原 CAD 对照见 JSON。实际图右侧均为真正 STEP 回读。

![气缸四件完整 FBX / pneumatic assembly, source and actual STEP](validation/images/phase8_pneumatic_fbx_native.jpg)

![500L 水箱 / 500L tank, source and actual STEP](validation/images/phase8_tank500l_native.jpg)

![MGN15 滑块 / linear guide block, source and actual STEP](validation/images/phase8_linear_slide_native.jpg)

![HVAC 渐缩弯管 / large HVAC transition, source only](validation/images/phase8_hvac_large_timeout.jpg)

## Phase 9: dense measured native freeform body / 第九阶段

**真实自由曲面逆向。** 在原解析拟合因自由曲面分裂为大量局部候选后，尝试有限的源测图样重建：真实顶点、三角形质心、三边中点、边界逐段采样直接约束稀疏三次张量 B 样条；正向单值 UV 图样与真实封闭源拓扑验证，原始索引边共享及多轮廓孔洞支持。正确识别源轮廓直接扫掠（两端不同采样仍需实测证明），不猜壁厚、孔、零件位置。仅真实导出 STEP 独立回读达到 A/B 门槛时选择生产候选。复杂样条逐面串行网格化采用相同弦高、角度精度，避免并行审计进程 OOM，不舍弃任何面。

[结构化记录、真实来源与 SHA、实际 STEP 回读及回归](validation/phase_0071_results.json)

| 原始数据 / Source | 源三角面 | 原生 CAD 面 | 闭合实体 | 自由边 | 等级 | 最大采样偏差 mm | 耗时 s | 路线 |
|---|---:|---:|---:|---:|---|---:|---:|---|
| HVAC 法兰框 / frame | 32 | 10 | 1 | 0 | A | 0.000000 | 0.33 | 生产 CLI |
| HVAC 弯管内件 / inner duct | 277,742 | 15 | 1 | 0 | B | 0.009593 | 218.79 | 生产 CLI，[实际对比图](validation/images/phase9_hvac_body2_production.jpg) |
| HVAC 弯管外件 / outer duct | 393,056 | 2,993 | 1 | 0 | C | 0.032404 | 285.70 | 单独候选试验，非本次生产功能 |

第二件原始 15 CAD 面中 7 个平面、4 个 B 样条、4 个偏置曲面；实际输出为 7 个平面 + 8 个 B 样条，具备 1 个独立闭合实体，1699 条共享源索引拓扑边，0 自由边、0 无效面，全部源三角面覆盖，无面片兜底。该零件候选曾以 0.052743 mm 超出 0.05 mm 门槛而判 C；收紧源拟合和边界限制后生产 CLI 双向最大采样差 0.009593 mm，体积相对偏差 0.0224%。独立事后原 CAD 对照（不参与拟合）最大采样差 0.016256 mm，采用不同的 0.01/0.005 mm 网格化精度，仅为采样证据。

外件实际源上存在长三角弦与平滑源曲线之间最大约 1 mm 的差异。单独实验保留 2953 个精确原三角面（其余 40 原生重建面），实际 STEP 回读闭合、零自由边，但按面数仍主要为三角面片，因此明确为 C 参考，不计为成功。本次主线未启用该面片实验。**完整 670,830 面 FBX 历史 300s 超时，尚未通过完整生产装配验收。** 不把独立件验收冒充完整装配通过。

来源：FreeCAD Library [Radius elbow transition](https://github.com/FreeCAD/FreeCAD-library/blob/398e28462638aa1ce4d234d187b169a271d557bf/HVAC/Ducts/Rectangular/Conections/Radius_elbow_transition.step)，[CC BY 3.0](https://creativecommons.org/licenses/by/3.0/)，作者 Francisco-Rosa、原始贡献记录见结构化报告。使用原始 CAD 实体次序派生独立 STL 网格，mm，线性挠度 0.01 mm、角挠度 0.12 rad；保留原始三角 winding/源单位和位姿。原 CAD 仅用于源数据派生及事后对照，不参与逆向拟合。原始模型和实际 STEP 不公开附带。

实测回归：63 测试模块，338 通过、1 跳过；12 个真实既有回归，11 个 A/B 保持等级，GP8 仍 C（不算成功）。并发耗时敏感测试首次略超限，独立模块复测 8/8 通过，未修改测试阈值。

![HVAC 弯管内件 / actual native B-splines](validation/images/phase9_hvac_body2_production.jpg)

最终候选实际 CLI 再次复测：B，0.009593 mm，164.81 s，仍为 15 原生面。

![外件单独 C 参考试验（非本次生产功能）](validation/images/phase9_hvac_body3_experimental_reference.jpg)

## Phase 10: source-indexed analytic topology and complete large assembly / 第十阶段

[真实源数据、SHA、逐对象回读、实际测试结果](validation/phase_0076_results.json)

**解析重建闭合修复。** 已知平面和圆柱曲面不再依赖不一致的独立修剪边。基于实际源三角拓扑验证完整图样、内孔方向和周期接缝；按同一邻接面组识别可验证的共享直线、圆弧链。圆柱图样用二阶导数控制三角形内部连续误差，而不是只检查顶点。失败则回退原源索引边，绝不扩大精度阈值。仅完整原生闭合且实际 STEP 独立读回达 A/B 才接受。

| Source / 数据 | Source triangles | STEP faces | Solids | Free edges | Grade | Max sampled mm | Seconds |
|---|---:|---:|---:|---:|---|---:|---:|
| [NIST 光谱仪连杆](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/spectrometer/main_linkage_arm_6a_scaled_unpositioned_front.hh.sat.stp) | 10,942 | 124 | 1 | 0 | A | 0.000616 | 8.80 |
| [FreeCAD HVAC 整套三件 FBX](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/HVAC/Ducts/Rectangular/Conections/Radius_elbow_transition.step) | 670,830 | 2,225 | 3 | 0 | C | 0.025972 | 682.83 |

NIST 连杆从 C（107 面、443 自由边、无实体）提升到 A（68 平面、56 圆柱、876 条 CAD 边，包括 119 条测得的圆弧链）。实际 STEP 零无效面；原 CAD 与重建 STEP 独立事后对照最大采样差 0.001061 mm，原 CAD 未参与拟合，双侧挠度 0.002 mm。源数据 [NIST 工程设计模型](https://github.com/usnistgov/engineering-design-models) 固定版本，源 CAD 派生网格时采用 mm、线性挠度 0.012 mm、角挠度 0.13 rad。

**完整 FBX 生产路径首次实际完成。** 之前 F 超时或进程 OOM；这次原有 3 个源对象全部实际导出且独立回读，逐件对象身份、位置、体积、每个原生面均核验。法兰框 10 面 A、内件 15 面 B、外件 2,200 面 C（37 原生重建面 + 2,163 个精确源三角片，后者约占外件源面积 3.05%）。**完整装配仍 C 参考，不计成功**，不是全曲面逆向；逐件最大双向采样偏差 0.025972 mm，另加回读网格化挠度 0.005 mm。保留精确源残余只发生在局部未通过共享曲面验证的区域，不能把它冒充 A/B。
有界 B 样条图样证明基于源三角形的线性高度、局部二阶导数控制及有限二分，对每个接受图样给出连续高度误差上界；内件独立候选实际 CLI 从 164.81 s 到 106.84 s，均为 B 15 面。完整装配中该件独立生产用时 148.16 s（不同并发负载，耗时不可作严格等环境比较）。仍使用完整 0.05 mm 验收，不把局部高度界当成全模型 Hausdorff 距离。

来源：HVAC 为 FreeCAD Library，作者 Francisco-Rosa，[CC BY 3.0](https://creativecommons.org/licenses/by/3.0/)；源 CAD 派生独立 FBX 对象及位姿，非厂商原生 FBX。原始模型及 STEP 文件不纳入仓库；仅报告真实源网格及实际 STEP 回读图片、数据来源和哈希。

实测回归：65 个测试模块，344 通过，1 跳过。12 个真实控制模型，11 个 A/B 保持等级、GP8 仍为 C，不计成功。

![NIST 光谱仪连杆｜输入网格和实际 STEP](validation/images/phase10_linkage_production.jpg)

![完整三件 HVAC FBX｜实际生产 STEP 回读，C 参考](validation/images/phase10_hvac_full_production.jpg)

## Phase 11: source topology conformance and genuine repeated occurrences / 第十一阶段

[真实来源、输入/STEP 哈希、全量回读记录、失败清单和回归](validation/phase_0082_results.json)

**源拓扑 T 形接缝规范化。** 对真实网格中的单边和反向完整共线源边链，仅在所有自由边都能唯一配对、已共享边所构成的源主体连通时，对原有三角面作原顶点细分。不能填充真实开口、不能连接不同源物体、不能新增顶点；实际面积、带符号体积、绕序与边界覆盖独立核验。序列化舍入误差上限额外计入严格 0.05 mm 交付允许误差，不扩大阈值。无效或不完整匹配原样保留。

**真实 FBX 实例复用。** 只有 STEP 回读后同一 OCCT 原生 TShape、同一绕序、同一精度的真正刚体实例可复用已有细分和原生面见证点。每个实例仍独立核验源身份、位置、双向误差、体积和原生拓扑。大对象初始回读与单体一致的 0.01 mm 挠度，仍计入误差上限；大整套超过聚合预算时按所有完整对象的独立回读证据标注，任何 C 件仍使整体为 C。

| 数据 / Source | 源三角面 | STEP faces | Solids | Free edges | Grade | Max sampled mm | Seconds |
|---|---:|---:|---:|---:|---|---:|---:|
| FESTO 原始 12 个实际实例（4 个真实原型） | 36,924 | 444 | 12 | 0 | B | 0.008862 | 11.63 |
| FESTO 独立派生九件接头 | 28,104 | 366 | 9 | 0 | B | 0.009689 | 18.92 |
| FESTO 接头 35 | 3,220 | 37 | 1 | 0 | A | 0.008907 | 1.80 |
| FESTO 阀体 02，源接缝规范化后 | 4,838 | 4846 | 1 | 0 | C | 0.000000 | 58.67 |
| HVAC 完整三件 FBX，重复验证 | 670,830 | 2,225 | 3 | 0 | C | 0.025972 | 633.68 |

源数据为 [FreeCAD Library FESTO 公开 STEP](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Manifolds/FESTO/VALVULA%205-2%20VIAS%20PNEUMATICA%20SIMPLES%20SOLENOIDE.STEP)，原文件 38 实体 / 1,995 CAD 面；[贡献记录](https://github.com/FreeCAD/FreeCAD-library/commit/9360a5e66f5c8c92590aa066bfde9f852515c10d)（berserkdesign），[CC BY 3.0](https://creativecommons.org/licenses/by/3.0/)。上述两套 FBX 都是从公开 CAD 测试源派生，**不是整个原 38 件装配、也不是厂商原生 FBX**：12 件试验严格取自原 STEP 真实四个共享原型的原始 12 个位置、旋转与节点 ID，不人工复制/放大。12 个对象全部闭合、回读身份通过，8 个确实复用缓存细分；同一个真实 STEP 独立回读 A/B 交替试验中，未缓存 4.22/5.84 s、缓存 3.95/2.82 s，四次最大逐件误差均 0.008214 mm。并发负载不同，计时仅作实测证据。

阀体 02 旧算法 C 3,081 面 / 0 实体 / 1,241 自由边，新算法 C 4,846 面 / 1 闭合实体 / 0 自由边；16 条原始 T 形自由边精确配对，原源顶点新增数 0，填孔数 0，新增 8 个源面细分，实际序列化最大误差 0.00000568 mm。此结果仍为精确面片参考，不是真正的曲面逆向成功。其它真实阀体 01、04、06、07、09 源接缝规范化后仍是 C 开放曲面；31,110 三角面阀体 05 的 80 个源自由边虽全部规范化成零自由边，但后续建模 240 s 超时为 F，**不能计成功**。继续优化缺失的真实曲面与共享边。HVAC 整套仍 C：2163 个原始精确三角残余，实测整套 682.83→633.68 s，逐件最大采样差 0.025972 mm，额外 0.01 mm 细分允许量；完整逐件证据现写入最终报告。对 2163 源片余区的连续误差证明试验未通过，未用假平滑 NURBS 替代。

全量回归：66 个模块 349 项通过、1 项跳过，10 个真实控制包括 9 个 A/B（其中新九件试验）及 GP8 C；未出现已验证 A/B 等级退化。所有比较图均为实际原输入及真实 STEP 回读，仓库不附原始模型或 STEP 输出。

![FESTO 12 actual original occurrences](validation/images/phase11_festo_instances.jpg)

![FESTO fitting actual analytic STEP](validation/images/phase11_festo_fitting35.jpg)

![FESTO source-conformed housing C reference](validation/images/phase11_festo_body02.jpg)



## Phase 12: measured native NURBS before exact residual / 第十二阶段

[结构化实测结果、源数据 SHA256、STEP SHA256、逐曲面证据](validation/phase_0102_results.json)

**真实圆锥和局部 NURBS 优先。** 在实测三角域连续径向误差界和方向一致性检查通过后才接受解析圆锥；非线性源边投影使用有界细分的共享 pcurve。不可解析的小曲面先尝试原源三角面支撑的 B 样条高度图，连续误差证明失败则保留精确源余片，而不是制造平滑外形。共面精确余片仅合并真实源边，不删失原特征。所有输出再次独立读入 STEP，核对闭合、源覆盖、原有体积和包围盒、双向采样误差以及细分允许量；**有余片仍标为 C、不计入逆向成功**，并保留原有完整闭合原生 C 候选，避免无意义降级。

| 数据 / Source | 原始源三角面 | STEP faces | Solids | Free edges | Grade | Max sampled mm | Seconds | 精确源余片面积 |
|---|---:|---:|---:|---:|---|---:|---:|---:|
| FESTO 阀体 09 | 17,354 | 491 | 1 | 0 | C | 0.009440 | 46.24 | 0.145% |
| FESTO 阀体 02 | 4,838 | 2,377 | 1 | 0 | C | 0.003732 | 66.69 | 29.196% |
| FESTO 阀体 05 | 31,110 | 2,441 | 1 | 0 | C | 0.009356 | 94.89 | 0.146% |
| ABB IRB4400 连杆 5 | 824 | 257 | 1 | 0 | C | 0.011338 | 44.09 | 22.970% |
| Yaskawa GP8 腕部 | 636 | 415 | 1 | 0 | C | 0.008636 | 74.78 | 36.847% |

阀体 09 原为 C、195 面、30 自由边、无实体；现在 C、491 面、1 实体、自由边和无效面皆 0，209 个源支持原生图样，其中 21 个真正的连续高度证明 B 样条曲面；尚余 282 个真实源尖端三角片（0.145% 源面积）。原生图样覆盖 99.855% 源面积，但并不意味着全部曲面可编辑或制造级验收通过。阀体 02 前阶段参考由 4,846 面起步，ABB 连杆 5 前阶段为 C、120 面、最大采样差 0.07862 mm。现阶段结果见上表，未据面数单独判优。

新增有界高细节源拓扑候选：阀体 05 先前实际生产 CLI 240 s 超时 F；这次 94.89 s 完成，2,441 CAD 面、一个闭合实体、零自由边和零无效面；46 个真实 NURBS 图样、0.146% 源面积精确余片。仅对 25k–50k 三角面、真实源拓扑规范化闭合、严格回读且余片面积不超过 0.5% 的候选接收；否则原路径继续。此结果仍 C。上表 02/09/ABB 是相同小体量生产路径上一候选的真实记录，大体量入口适用条件不触发；控制套件在最终候选重新跑。

全量测试：353 通过、1 跳过，66 个模块；10 个真实控制对象，9 个 A/B 保持等级（含 4/6/9 件装配），GP8 仍 C，不计成功。采样误差不是连续 Hausdorff 距离。

另有真实 670,830 面 HVAC FBX 中间候选回归：C、2,225 面、3 实体、零自由边/无效面，逐件最大双向采样偏差 0.025972 mm，718.35 s，三件完整回读。该次并发运行仅作中间候选证据，非最终候选的性能对照。

来源：FESTO 阀体是 [FreeCAD Library 公共 STEP](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Manifolds/FESTO/VALVULA%205-2%20VIAS%20PNEUMATICA%20SIMPLES%20SOLENOIDE.STEP) 的不同实体派生 STL，贡献者 berserkdesign，[CC BY 3.0](https://creativecommons.org/licenses/by/3.0/)，原始 CAD 只用于生成源网格。ABB/Yaskawa 为原始 ROS-Industrial 网格，单位 m 按输入单位解析为 mm。原始文件及转换 STEP 不随报告分发。

![Actual source mesh and independently reloaded STEP: festo_body09](validation/images/phase12_festo_body09.jpg)

![Actual source mesh and independently reloaded STEP: festo_body02](validation/images/phase12_festo_body02.jpg)

![Actual source mesh and independently reloaded STEP: festo_body05](validation/images/phase12_festo_body05.jpg)

![Actual source mesh and independently reloaded STEP: irb4400](validation/images/phase12_irb4400.jpg)

![Actual source mesh and independently reloaded STEP: gp8](validation/images/phase12_gp8.jpg)


## Phase 13: source-supported cone tips and complete measured native charts / 第十三阶段

[真实 CLI 回读、源文件和 STEP SHA256、连续误差证明、全量回归](validation/phase_0106_results.json)

圆锥尖端不再作为必然余片：只使用原网格真实尖端顶点，以合法退化 UV 边和有界非线性源边投影连接共享拓扑；逐源三角检查方向与连续误差界。局部复杂曲面图样的试验预算根据实际源三角数及区域数有界增加（最多 200 次子区域试验），避免较早的曲面耗尽预算导致其余真实曲面退回面片。阈值不放宽，无余片、完整源覆盖、独立实际 STEP 回读符合原严格误差门槛时才接收 A/B。

| 数据 / Source | 原三角数 → 精确规范化后 | CAD faces | 平面 / 圆柱 / 圆锥 / B样条 | 实体 | 自由边 / 无效面 | 原余片 | Grade | Maximum sampled mm | Seconds |
|---|---:|---:|---|---:|---:|---:|---|---:|---:|
| FESTO 阀体 09 | 17,354 → 17,394 | 229 | 134 / 22 / 52 / 21 | 1 | 0 / 0 | 0 | B | 0.009440 | 50.64 |
| FESTO 阀体 05 | 31,110 → 31,150 | 307 | 110 / 34 / 60 / 103 | 1 | 0 / 0 | 0 | B | 0.009356 | 135.48 |

阀体 09 以前为 C 开壳（195 面、30 自由边）；阶段 12 变为 491 面闭合 C。本阶段所有源三角均得到原生曲面支持，不再用尖端三角作为余片。阀体 05 原先 240s 超时 F，阶段12 94.89s 得到 2,441 面闭合 C（46 个 B 样条），现在 307 面、103 个原生 B 样条且没有精确源余片。C 转 B 增加了求解预算，不能把本阶段 135s 误报成比阶段12 C 参考更快；比过去无法完成的 240s 超时已实现完整可验证的曲面结果。

全量 353 passed、1 skipped，66 模块；10 个真实控制对象的 9 个原 A/B 等级保持通过，GP8 仍 C（不计成功）。独立采样误差不是连续 Hausdorff 距离，也不是制造级认证；图上 STEP 原生拓扑边保留真实源链，原生边数不等同于曲面面数。

来源均为 [FreeCAD Library 公共实际 FESTO STEP](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Manifolds/FESTO/VALVULA%205-2%20VIAS%20PNEUMATICA%20SIMPLES%20SOLENOIDE.STEP)，贡献者 berserkdesign，CC BY 3.0；原始 CAD 只用于生成对应源 STL，拟合不读取原 STEP。原始模型及转换 STEP 不公开打包。

**仍待解决：** 以下为同阶段上一候选真实测得而非本批最终构建结果，均未达 A/B，不得计成功。

| Source | Grade | STEP faces | Solids | Free edges | Maximum sampled mm |
|---|---|---:|---:|---:|---:|
| festo_body01 | C | 2216 | 0 | 1334 | 0.048464 |
| festo_body02 | C | 2327 | 1 | 0 | 0.003732 |
| festo_body04 | C | 6439 | 0 | 1566 | 0.100302 |
| festo_body06 | C | 7547 | 0 | 1942 | 0.100301 |
| festo_body07 | C | 6460 | 0 | 1422 | 0.049499 |

![Actual source mesh and independently reloaded STEP: festo_body09](validation/images/phase13_festo_body09.jpg)

![Actual source mesh and independently reloaded STEP: festo_body05](validation/images/phase13_festo_body05.jpg)



## Phase 14: source serialization precision and connected measured chart partitions / 第十四阶段

[逐案例源及实际 STEP SHA256、实体/曲面明细、回读误差、回归记录](validation/phase_0115_results.json)

二进制 STL 的 float32 坐标精度随原坐标量级而变；本阶段仅对可确认的源编码测量坐标 ULP（上限 0.00005 mm、且不超过原验收误差的 0.1%），已有对向共线源边链唯一匹配才精确细分。**不增加顶点、不填洞、不扩大原 0.05 mm 验收门槛**，实际测得变动量计入最终双向误差门槛。复杂自由曲面候选使用真实连接的主法向分区，微小源片只允许并入相邻且朝向相容的图样；每片仍需连续源支持曲面证明，不能因为闭合就宣称 A/B。重复的完全相同坐标系拟合尝试被消除，而真正不同方向的候选仍保留。

| Source | 原三角数 | CAD faces | 实体 | 自由边 / 无效面 | 精确余片数 | 余片面积比例 | 最大采样 mm | Grade | 秒 | 实测构建 |
|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---|
| FESTO 01 | 19,566 | 199 | 1 | 0 / 0 | 1 | 0.000000082% | 0.009487 | C | 152.28 | 当前 |
| FESTO 02 | 4,838 | 617 | 1 | 0 / 0 | 575 | 23.652307347% | 0.015369 | C | 135.77 | 当前 |
| FESTO 04 | 10,786 | 1,465 | 1 | 0 / 0 | 1487 | 32.434504020% | 0.018634 | C | 222.72 | 当前 |
| FESTO 06 | 11,720 | 1,281 | 1 | 0 / 0 | 1163 | 22.205942881% | 0.028688 | C | 238.48 | 当前 |
| FESTO 07 | 10,246 | 1,626 | 1 | 0 / 0 | 1589 | 25.231308781% | 0.020215 | C | 138.69 | 当前 |
| FESTO 09 | 17,354 | 229 | 1 | 0 / 0 | 0 | 0.000000000% | 0.009440 | B | 79.59 | 当前 |
| FESTO 05 | 31,110 | 307 | 1 | 0 / 0 | 0 | 0.000000000% | 0.009356 | B | 150.22 | 当前 |

阀体 01 的原始 19,566 三角面有 102 条源自由边：26 条唯一对向源边链、50 个精确子三角，规范化后 19,616 三角面、源自由边 0，最大实际坐标变动约 0.00001012 mm。重建后 199 CAD 面、198 个真原生图样（51 个 B 样条），余下一处源网格自身折返微三角；即使其面积可忽略也如实保留并标记 C，未将其倒转或删除伪造 B。阀体 02、04、06、07 的旧候选为 2327、6439、7547、6460 面，其中后三个没有实体。上表区分正式当前构建和上一候选实测，不把 C 算作逆向成功。

全量 357 passed、1 skipped，66 模块；真实控制 9 个 A/B 均保持等级，GP8 仍为 C。并发负载下一项计时失败，独立原样复测通过，无修改阈值。最大误差是独立回读双向采样结果，不是连续 Hausdorff 距离；拟合还包括分片连续误差证明。

**附加历史机器人样本复测（上一个已提交构建 106，非 115）：** 已完成 23/24 个真实 ROS-Industrial 原始公开 STL，A/B/C/F = 2/0/21/0；回读闭合实体及失败指标见 JSON。不以尚未运行的样本或 C 参考冒充成功。该复测期间并发负载不同，耗时不能直接作严格性能对比。

历史 C 参考的拓扑质量仍有波动：GP200R 腕部在本轮重新实测中由旧闭合 C 参考退化为开口 C（2,289 自由边），其他开口参考的自由边也有波动。A/B 达标案例不回退，但这类 C 拓扑退化仍须修复，不能因为总体仍标 C 就当作通过。

**大型真实 STL 拓扑预检（非转换成功）：** ABB IRB6640 link 1/2/3 分别有 45,002/35,797/46,175 个源三角和 57/4/12 个真实边连通子块，其中闭合子块 23/3/11；三者最大的子块仍为开口（16,437/29,943/21,435 个三角）。这些原始 ROS STL 不是完整闭合源体，不能在没有实测依据时自动补面、假称装配层级或制造闭合实体。后续应保持开口子块的真实参考以及已有独立正向实体，并分别验证几何，整体仍 C 或 F。

来源：同一 [公开 FESTO CAD 源](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Manifolds/FESTO/VALVULA%205-2%20VIAS%20PNEUMATICA%20SIMPLES%20SOLENOIDE.STEP)，CC BY 3.0；原始 CAD 用于生成对应 STL，并未参与逆向拟合。原始 STL/FBX 和生成 STEP 不随报告发布。

![Actual source mesh and independently reloaded STEP: festo_body01](validation/images/phase14_festo_body01.jpg)

![Actual source mesh and independently reloaded STEP: festo_body02](validation/images/phase14_festo_body02.jpg)

![Actual source mesh and independently reloaded STEP: festo_body04](validation/images/phase14_festo_body04.jpg)

![Actual source mesh and independently reloaded STEP: festo_body06](validation/images/phase14_festo_body06.jpg)

![Actual source mesh and independently reloaded STEP: festo_body07](validation/images/phase14_festo_body07.jpg)

[上一阶段实际同样例对比图：festo_body09](validation/images/phase13_festo_body09.jpg)。本次独立重新读回数值见 JSON。

[上一阶段实际同样例对比图：festo_body05](validation/images/phase13_festo_body05.jpg)。本次独立重新读回数值见 JSON。


<a id="phase-15"></a>

## Phase 15: complete real robot reruns and reference regression repair / 第十五阶段

[24 个源文件、实际 CLI 回读、失败、SHA256 和回归记录](validation/phase_0118_results.json)

历史 24 个真实公开 ROS-Industrial STL 在已发布的阶段 13（candidate 106）完整复测完成：**2 A、0 B、21 C、1 F**；15 个实际回读为闭合有效实体且零自由边/无效面，但 C 闭合面片参考不能计为 A/B。D500 link2 实际 240 秒超时，F。下面的旧图均明确标作以前的实际结果；变化的形状使用本轮实际回读图或修复后的真实图，失败则显示源网格，不生成虚假 STEP 图。

| Source | Source triangles | Grade | STEP faces | Solids | Free edges | 最大采样 mm | 秒 | 图 |
|---|---:|---|---:|---:|---:|---:|---:|---|
| abb_irb120_wrist | 898 | C → C | 71 | 0 | 0 | 0.068174 | 40.15 | [本轮实际图](validation/images/phase15_abb_irb120_wrist.jpg) |
| abb_irb6700_piston | 1,244 | C → C | 726 | 1 | 0 | 0.000020 | 52.61 | [本轮实际图](validation/images/phase15_abb_irb6700_piston.jpg) |
| motoman_gp12_wrist | 1,124 | A → A | 14 | 1 | 0 | 0.049260 | 3.91 | [先前真实图，非本次截图](validation/images/motoman_gp12_wrist.jpg) |
| abb_irb4400_base | 692 | C → C | 376 | 1 | 0 | 0.000001 | 25.57 | [先前真实图，非本次截图](validation/images/abb_irb4400_base.jpg) |
| motoman_gp110_base | 1,222 | C → C | 1133 | 0 | 1324 | 0.044941 | 19.82 | [先前真实图，非本次截图](validation/images/motoman_gp110_base.jpg) |
| abb_irb6700_cylinder | 2,266 | C → C | 2266 | 1 | 0 | 0.000000 | 157.32 | [先前真实图，非本次截图](validation/images/abb_irb6700_cylinder.jpg) |
| abb_crb15000_link1 | 5,068 | C → C | 3342 | 0 | 1100 | 0.150852 | 65.63 | [本轮实际图](validation/images/phase15_abb_crb15000_link1.jpg) |
| motoman_ar2010_base | 3,497 | C → C | 2281 | 0 | 2077 | 0.066707 | 86.94 | [本轮实际图](validation/images/phase15_motoman_ar2010_base.jpg) |
| abb_irb1600_base | 1,472 | C → C | 705 | 0 | 1466 | 0.014297 | 32.65 | [先前真实图，非本次截图](validation/images/abb_irb1600_base.jpg) |
| abb_irb4400_link5 | 824 | C → C | 257 | 1 | 0 | 0.011338 | 49.17 | [先前真实图，非本次截图](validation/images/phase12_irb4400.jpg) |
| abb_irb52_wrist | 1,752 | A → A | 105 | 1 | 0 | 0.042654 | 40.82 | [先前真实图，非本次截图](validation/images/abb_irb52_wrist.jpg) |
| abb_irb6650s_base | 2,232 | C → C | 1088 | 1 | 0 | 0.078797 | 42.51 | [本轮实际图](validation/images/phase15_abb_irb6650s_base.jpg) |
| abb_irb6640_wrist | 10,000 | C → C | 10000 | 0 | 0 | 0.000000 | 112.40 | [先前真实图，非本次截图](validation/images/abb_irb6640_wrist.jpg) |
| abb_irb2600_wrist | 4,410 | C → C | 3572 | 1 | 0 | 0.000000 | 182.11 | [先前真实图，非本次截图](validation/images/abb_irb2600_wrist.jpg) |
| motoman_gp8_wrist | 636 | C → C | 415 | 1 | 0 | 0.008636 | 105.49 | [先前真实图，非本次截图](validation/images/phase12_gp8.jpg) |
| abb_irb7600_piston | 1,930 | C → C | 1876 | 2 | 0 | 0.000000 | 167.19 | [本轮实际图](validation/images/phase15_abb_irb7600_piston.jpg) |
| motoman_ar2010_wrist | 1,558 | C → C | 758 | 1 | 0 | 0.017322 | 148.57 | [本轮实际图](validation/images/phase15_motoman_ar2010_wrist.jpg) |
| motoman_gp110_wrist | 4,736 | C → C | 3254 | 1 | 0 | 0.000000 | 91.91 | [先前真实图，非本次截图](validation/images/motoman_gp110_wrist.jpg) |
| motoman_gp180_wrist | 4,004 | C → C | 2021 | 0 | 2893 | 0.067966 | 113.81 | [本轮实际图](validation/images/phase15_motoman_gp180_wrist.jpg) |
| motoman_gp200r_wrist | 2,850 | C → C | 1979 | 0 | 2289 | 0.068168 | 113.67 | [修复后实际图](validation/images/phase15_gp200r_recovered.jpg) |
| motoman_sda10f_wrist | 1,074 | C → C | 224 | 2 | 0 | 0.084344 | 15.11 | [本轮实际图](validation/images/phase15_motoman_sda10f_wrist.jpg) |
| motoman_gp50_wrist | 1,188 | C → C | 435 | 1 | 0 | 0.062885 | 109.10 | [本轮实际图](validation/images/phase15_motoman_gp50_wrist.jpg) |
| motoman_gp12_base | 9,230 | C → C | 9230 | 1 | 0 | 0.000000 | 102.00 | [先前真实图，非本次截图](validation/images/motoman_gp12_base.jpg) |
| motoman_d500_link2 | 4,936 | C → F | — | — | — | — | 240.09 | [本轮实际图](validation/images/phase15_motoman_d500_link2.jpg) |

**本次修复（candidate 118）：** GP200R 腕部在阶段13的实际重新测试从原闭合参考退化为 C1979 面、0 实体、2,289 自由边，最大采样差 0.068168 mm。当前只对原源明确为单独正向闭合体、以三角面为主且未达到严格几何误差门槛的开口参考，允许采用完整、经实际独立读回验证的精确源参考作为替换选项。结果 **C2850 面、1 实体、0 自由边、0 无效面、双向采样差约 1.19×10⁻¹¹ mm**，该源三角完全保留，不冒充解析曲面或 A/B。开放源仍不自动闭合。

全量 358 passed、1 skipped，66 modules；10 个真实控制对象中的九个 A/B 保持等级，GP8 仍 C。源文件为固定版本公开 ROS 工业机器人 STL，m→mm；每个来源及许可见结构化结果文件。不将不同并发负载的绝对耗时作为速度基准。

![Actual GP200R source and restored reference STEP](validation/images/phase15_gp200r_recovered.jpg)

![abb_irb120_wrist actual source and STEP](validation/images/phase15_abb_irb120_wrist.jpg)

![abb_irb6700_piston actual source and STEP](validation/images/phase15_abb_irb6700_piston.jpg)

![abb_crb15000_link1 actual source and STEP](validation/images/phase15_abb_crb15000_link1.jpg)

![motoman_ar2010_base actual source and STEP](validation/images/phase15_motoman_ar2010_base.jpg)

![abb_irb6650s_base actual source and STEP](validation/images/phase15_abb_irb6650s_base.jpg)

![abb_irb7600_piston actual source and STEP](validation/images/phase15_abb_irb7600_piston.jpg)

![motoman_ar2010_wrist actual source and STEP](validation/images/phase15_motoman_ar2010_wrist.jpg)

![motoman_gp180_wrist actual source and STEP](validation/images/phase15_motoman_gp180_wrist.jpg)

![motoman_sda10f_wrist actual source and STEP](validation/images/phase15_motoman_sda10f_wrist.jpg)

![motoman_gp50_wrist actual source and STEP](validation/images/phase15_motoman_gp50_wrist.jpg)

![motoman_d500_link2 actual source only; failed](validation/images/phase15_motoman_d500_link2.jpg)


<a id="phase-16"></a>

## Phase 16: source-indexed large mixed open/closed STL reference / 第十六阶段

[完整实际 CLI 回读、逐组件证据、拒绝记录、来源与全量回归](validation/phase_0124_results.json)

ABB IRB6640 link 2 是固定版本真实 ROS-Industrial 原始 STL（Apache-2.0，源单位 m）。此前仅有源图，未取得实测 STEP。原网格 35,797 个三角面，按原始共享边识别四个连通片，三个为正向闭合源体，另一个为开口源壳。实际 CLI 用时 111.97 s，输出 22,869 CAD 平面、3 个独立闭合实体与原有开口壳；13 条自由边与原始开口边完全一致，零无效面。双向最大采样偏差 0.00000325 mm，弦高容差 0.005 mm。整体严格标为 C，不计曲面逆向成功。

| 原始连通片 | 源三角面 | 实际 STEP 面 | 实体 | 自由边 | 源三角面绕向调整 |
|---|---:|---:|---:|---:|---:|
| STL_Source_Component_001 | 4,662 | 1,168 | 1 | 0 | 0 |
| STL_Source_Component_002 | 488 | 366 | 1 | 0 | 0 |
| STL_Source_Component_003 | 704 | 182 | 1 | 0 | 0 |
| STL_Source_Component_004 | 29,943 | 21,153 | 0 | 13 | 44 |

所有 35,797 个原始三角面的几何均保留（合并严格共面片，不填孔，不改顶点位置）。开口片仅一致化 44 个三角面绕向，原边界不变。STEP 中的分组名称只是源连通片标签，**不是 STL 已存储或逆向恢复的原始装配层级**。原始非一致绕向试验产生 78,737 条自由边，被独立实际读回拒绝；仅在证据一致时才采用新路线。其他两个来源复杂的连杆 link1（45,002 三角面）、link3（46,175 三角面）含不一致闭合、内向壳或零厚度重复片，新分块路径严格拒绝；实验性 link3 崩溃结果未使用，未取得新的合格 STEP。

全量 **362 passed / 1 skipped (67 modules)**；10 项真实控制样例 9 A/B 保持通过，GP8 仍为 C。

![Real ABB IRB6640 link2 input mesh and actual independently reloaded STEP](validation/images/phase16_abb_irb6640_link2.jpg)

**D500 历史超时再测：** 阶段 15 为 240 秒超时 F。当前同一个原始 4,936 三角面（5 独立正向闭合体）在 222.51 秒完成真实 STEP，4,635 面、5/5 个独立正向闭合实体、零自由边与无效面，逐对象双向最大采样偏差 0.03400 mm（弦高余量 0.005 mm）。仍以原始面片参考为主，C，不能计为逆向成功；不是受控的速度对比。

![Real D500 source mesh and actual STEP readback after prior timeout](validation/images/phase16_d500_retested.jpg)


<a id="phase-17"></a>

## Phase 17: planar-hole native crash guard and verified compact references / 第十七阶段

[实际 STEP 逐组件、源数据与完整回归记录](validation/phase_0128_results.json)

实际 D500 原模型的最大正向闭合连通片（3,690 个源三角面）在严格源共面合并的试验中复现 OCCT 原生崩溃：外轮廓构造失败之后仍调用 Add 添加内孔。修复在每次 wire 与 face 操作后检查成功状态，失败则保留完整原面片，不添加内孔至未完成的面，不删除源几何。修复后的独立片实际导出并重新读回：3,181 CAD 平面，1 个有效闭合实体、零自由边、零无效面，所有 3,690 原始三角面的几何覆盖保留。该面片参考仍是 C。

整件真实 D500 在完成原有解析和 NURBS 尝试之后，只对已确认纯平面碎片的 C 参考尝试严格共面合并，原 4,936 个源三角面，前次 4,635 CAD 面，本次 **4,126 CAD 面（减少 509 面，约 11.0%）**，保持原 5 个正向闭合实体、逐个实际 XDE 校核 5/5 通过、零自由边、零无效面；逐件最大双向采样差 0.03399547 mm、弦高 0.005 mm。实际本次 196.33 s，前次 222.51 s；并发负载不同，不作为受控性能对比。原有 A/B 及已恢复曲面的 C 不进入此紧凑参考路线。

![Real D500 source mesh and actual step readback](validation/images/phase17_d500_compact.jpg)

上阶段 35,797 三角面 ABB link2 实际重跑，仍 22,869 CAD 面、3 闭合正体、1 原开口壳、13 原自由边、0 无效面，完整 4/4 分组独立读回；107.48 s，C 不计逆向成功。全量 67 个模块、364 项通过、1 跳过、0 失败；10 项真实控制 9 A/B 通过、GP8 仍 C。


<a id="phase-18"></a>

## Phase 18: measured radial strip, bounded curve fitting and large closed references / 第十八阶段

[真实四整件及局部原生曲面完整记录（来源、实际文件读回、全回归）](validation/phase_0138_results.json)

原始 Yaskawa GP180 基座的一个真实圆角矩形环带只有 32 个三角面、两个各16点的边界。旧泛化径向算法实际尝试 512 × 96（49,152）控制点，OCCT 网格化长时间未完成。新路线只接受源拓扑唯一对应、每对相邻站位恰好覆盖两个原始面片且全部源点具有同一实测平移向量的环带。此例真实平移约 26 mm；以源弦实测控制点构造 128 × 2 的周期二次/轴向一次 B 样条（256 个控制点），而非从轮廓猜圆。实际独立 STEP 读回 1 原生 NURBS 面、0 无效面、2 真实边界；最大双向采样偏差 0.02639322 mm，弦高 0.005 mm。它是原模型的局部开口曲面，不是整件 A/B。

![Original GP180 local rounded rectangular source band and actual native STEP NURBS](validation/images/phase18_gp180_radial_band.jpg)

真正大型整件仍优先解析及源支持 NURBS。对正向闭合单源体，在原生曲面失败之后才允许严格保留完整源共面片；预先计算理论最少面数，无法减少至少10%时不进入昂贵的 OCCT 分组构造。稀疏径向带控制点预算降低，保留中小型、确有轴向内部采样的多站位原生 C 参考路径；不将 C 升级为 A/B，不放松 0.05 mm 严格门槛。四个真实大模型全部实际 STEP 独立重新读回。三个历史 F 现为 C；原 GP8 为 C，仍为 C。

| 实际源 / Source | 源三角面 | 历史等级 → 当前 | 实际 CAD 面 | 实体 / 自由边 / 无效面 | 最大采样误差 mm | 本次 elapsed s |
|---|---:|---|---:|---|---:|---:|
| abb6700_link2 | 13,170 | F → C | 13,170 | 1 / 0 / 0 | 0.000000001 | 133.36 |
| gp8_link2 | 20,428 | C → C | 20,428 | 1 / 0 / 0 | 0.000000000 | 210.17 |
| gp12_link2 | 16,218 | F → C | 16,218 | 1 / 0 / 0 | 0.000000000 | 227.97 |
| gp180_base | 13,228 | F → C | 10,526 | 1 / 0 / 0 | 0.000002177 | 292.20 |

GP180 整件由 13,228 个源三角面产生 10,526 CAD 平面（约减少 20.4%），仍然是源共面参考；不能将局部 NURBS 成功误作整个基座的解析逆向。其它三件仍以精确源面片为主。历史超时与本次运行非受控同机计时对比。

![abb6700_link2 actual source and independently reloaded STEP](validation/images/phase18_abb6700_link2.jpg)

![gp8_link2 actual source and independently reloaded STEP](validation/images/phase18_gp8_link2.jpg)

![gp12_link2 actual source and independently reloaded STEP](validation/images/phase18_gp12_link2.jpg)

![gp180_base actual source and independently reloaded STEP](validation/images/phase18_gp180_base.jpg)

全量 67 模块、368 项通过、1 项跳过、0 项失败；10 个真实控制样例中 9 A/B 保持通过。中间候选一项 twisted bar 原生紧凑参考回归失败，未推送；修复后原有测试通过。最终候选并发全测中螺旋管耗时专项为 2.59879 s（限值 2.5 s），原几何断言通过，完整模块复测 8/8 通过，未修改阈值。所有失败/中间候选和来源见 JSON，不把参考面片或合成单元测试计入真实逆向成功率。


<a id="phase-19"></a>

## Phase 19: source-supported ruled and residual analytic surfaces / 第十九阶段

[实际 STEP 读回、真实来源、完整结构化结果与回归记录](validation/phase_0150_results.json)

继续减少原始阀体中不必要的三角参考面。原始 CAD 来源为 [FreeCAD Library FESTO 阀组](https://github.com/FreeCAD/FreeCAD-library/blob/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Manifolds/FESTO/VALVULA%205-2%20VIAS%20PNEUMATICA%20SIMPLES%20SOLENOIDE.STEP)（贡献者 berserkdesign，CC BY 3.0），以真实 CAD 派生的原始网格为输入，原 CAD 仅作为来源/诊断和独立对照，不参与逆向拟合。所有结果实际 STEP 重新读入。

- 对两组实测平移站点，验证原三角面之间的唯一配对拓扑后生成原生直纹 B 样条，使用源弦连续误差证明，不凭对称性猜测轴线。
- 对折叠源区域，使用相连源三角面法向分片；尝试真实测得的高度场法向，不扩大工程容差。
- 对此前保留的源参考残片，以观察到的相邻源法向交叉轴、圆柱顶点与法向、连续弦高证明及原拓扑边界识别原生圆柱；只接受由更小相邻平面站位支持的宽实测平面，承认粗多边形仍有歧义。通过原拓扑连续性与同一解析面重新验证邻接残片。候选几何或独立 STEP 读回失败时保留未扩展的基线。
- 阀体02从已发布的 617 面，经 587、555 面中间实测，当前为 **141 CAD 面**。精确残片从 575 减到 7 个源三角面（占物理源面积 0.06607%）；闭合有效、无自由边、无无效面。仍有参考残片，所以严格维持 **C**，不计逆向成功。
- 两个先前通过的真实阀体保持 B，均零参考残片。各次耗时不是同机隔离计时对比。

| 真实源 / Source | 源三角面（原始 → 规范化） | 先前 → 当前等级及 CAD 面 | 实体 / 自由边 / 无效面 | 残片数 / 物理面积比例 | 最大双向采样误差 mm | 本次 elapsed s |
|---|---:|---:|---:|---:|---:|---:|
| festo_body02 | 4,838 → 4,846 | C 617 → C 141 | 1 / 0 / 0 | 7 / 0.06607% | 0.018724658 | 104.54 |
| festo_body05 | 31,110 → 31,150 | B 307 → B 264 | 1 / 0 / 0 | 0 / 0.00000% | 0.009355785 | 132.63 |
| festo_body09 | 17,354 → 17,394 | B 229 → B 214 | 1 / 0 / 0 | 0 / 0.00000% | 0.009440314 | 59.93 |

| 真实源 / Source | 平面 Plane | 圆柱 Cylinder | 圆锥 Cone | B 样条曲面 | 偏差+弦高+源允许误差 mm |
|---|---:|---:|---:|---:|---:|
| festo_body02 | 73 | 30 | 7 | 31 | 0.028730338 |
| festo_body05 | 110 | 34 | 60 | 60 | 0.019358455 |
| festo_body09 | 134 | 22 | 52 | 6 | 0.019441676 |

![festo_body02 original source triangle edges and independently reloaded real STEP CAD edges](validation/images/phase19_festo_body02.jpg)

![festo_body05 original source triangle edges and independently reloaded real STEP CAD edges](validation/images/phase19_festo_body05.jpg)

![festo_body09 original source triangle edges and independently reloaded real STEP CAD edges](validation/images/phase19_festo_body09.jpg)

全量回归 68 模块、373 项通过、1 项跳过、0 项失败；10 项真实控制维持 9 项 A/B，GP8 仍 C。独立采样误差加 STEP 细分弦高及源规范化允许误差不超过 0.05 mm（不是全表面 Hausdorff 误差保证）。 首次候选复制漏带原仓库 scripts 测试依赖，修复测试工作区后完整模块通过；这是测试环境收集错误，未改产品或测试阈值。


<a id="phase-20"></a>

## Phase 20: complete measured native surface coverage / 第二十阶段

[真实 STEP 读回及结构化实测记录](validation/phase_0153_results.json)

第十九阶段的阀体02仍有7个真实残余三角面。源邻接分析显示它们分别位于三片已独立证明的连续曲面（135、28、29 个原三角面）旁边，每个残片与同一已证明曲面至少共享两条实际源拓扑边，法向与邻接源面一致；不是猜测补洞。逐一尝试将这些三角面纳入原曲面，重新执行完整的高度场、原边界和连续误差证明。三片分别覆盖136、31、32个真实源三角面，重新证明的连续高度误差上限分别约0.03149、0.03150、0.03148 mm。扩展失败则保留原分析面及此前已验收的紧凑参考候选，独立最终 STEP 读回失败也不提升等级。

阀体02完整生产 CLI 转换由第十九阶段 **C 141 面，7参考片** 改善至 **B 134 面，零参考片**；真实源网格规范化后的全部 4,846 个原三角面恰好被覆盖。独立最终 STEP 读回有效、闭合1实体、自由边0、无效面0。B 表示通过本次几何与拓扑验收的混合原生曲面实体，不表示恢复了原始设计特征、尺寸约束或制造认证。来源与许可沿用第十九阶段同一真实模型（FreeCAD Library，CC BY 3.0）。本次同时复测此前两个真实 B 级阀体及10个真实控制。各测试耗时不是同机隔离速度对比。

| 真实源 / Source | 源三角面（原始 → 规范化） | 先前 → 当前等级及 CAD 面 | 实体 / 自由边 / 无效面 | 残片数 / 物理面积比例 | 最大双向采样误差 mm | 本次 elapsed s |
|---|---:|---:|---:|---:|---:|---:|
| festo_body02 | 4,838 → 4,846 | C 141 → B 134 | 1 / 0 / 0 | 0 / 0.00000% | 0.025328048 | 114.52 |
| festo_body05 | 31,110 → 31,150 | B 264 → B 264 | 1 / 0 / 0 | 0 / 0.00000% | 0.009355785 | 130.44 |
| festo_body09 | 17,354 → 17,394 | B 214 → B 214 | 1 / 0 / 0 | 0 / 0.00000% | 0.009440314 | 53.64 |

| 真实源 / Source | 平面 Plane | 圆柱 Cylinder | 圆锥 Cone | B 样条曲面 | 偏差+弦高+源允许误差 mm |
|---|---:|---:|---:|---:|---:|
| festo_body02 | 66 | 30 | 7 | 31 | 0.035333728 |
| festo_body05 | 110 | 34 | 60 | 60 | 0.019358455 |
| festo_body09 | 134 | 22 | 52 | 6 | 0.019441676 |

![festo_body02 original source triangle edges and independently reloaded real STEP CAD edges](validation/images/phase20_festo_body02.jpg)

![festo_body05 original source triangle edges and independently reloaded real STEP CAD edges](validation/images/phase19_festo_body05.jpg)

![festo_body09 original source triangle edges and independently reloaded real STEP CAD edges](validation/images/phase19_festo_body09.jpg)


### Additional four real valve retests / 其他四件真实阀体复测

以下先以正式 main ae9f968 复测了曾失败的真实阀体，再用本次候选重新完成独立STEP读回。历史→阶段19→当前均为实际CAD面数；同一来源不重复计入成功率，C仍不计逆向成功。

| 真实源 | 原始源三角面 | CAD面数：历史 → 阶段19 → 当前 | 当前等级 | 参考残片数 / 源面积 | 最大采样偏差 mm | 耗时 s |
|---|---:|---:|---|---:|---:|---:|
| festo_body01 | 19,566 | 199 → 180 → 180 | C | 1 / 8.25 × 10⁻⁸% | 0.009487289 | 161.24 |
| festo_body04 | 10,786 | 1465 → 294 → 268 | C | 107 / 0.824577% | 0.028756390 | 229.81 |
| festo_body06 | 11,720 | 1281 → 317 → 305 | C | 158 / 1.496472% | 0.029560543 | 199.65 |
| festo_body07 | 10,246 | 1626 → 419 → 419 | C | 252 / 1.053081% | 0.037051771 | 140.02 |

![festo_body01 actual source and actual independently reloaded STEP](validation/images/phase20_festo_body01.jpg)

![festo_body04 actual source and actual independently reloaded STEP](validation/images/phase20_festo_body04.jpg)

![festo_body06 actual source and actual independently reloaded STEP](validation/images/phase20_festo_body06.jpg)

![festo_body07 actual source and actual independently reloaded STEP](validation/images/phase20_festo_body07.jpg)

全量回归 68 模块、374 项通过、1 项跳过、0 项失败；10 项真实控制维持 9 项 A/B，GP8 仍 C。独立采样误差加 STEP 细分弦高及源规范化允许误差不超过 0.05 mm（不是全表面 Hausdorff 误差保证）。


<a id="phase-21"></a>

## Phase 21: large real robot link, source-projected native curves / 第二十一阶段

[实际 STEP 读回、源面曲线证明及完整回归记录](validation/phase_0160_results.json)

本次转向原始 ROS-Industrial Yaskawa GP8 连杆 2 网格（BSD-3-Clause、米制源 STL，归一为毫米）。[固定来源](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp8_support/meshes/visual/gp8_link_2_l.stl)。它为真实复杂工业铸造件外形，不是人为生成的规则测试模型。原始 20,428 个三角面、87 个分割区域；区域 51 有17,942个三角面，约占68%源面积，旧局部源曲面流程因区域太大而直接留下参考面片。直接扩大曲面分区并未使大量铸造三角面满足连续几何误差，400/80片局部拟合试验未达到足够覆盖率；进一步扩大到 ABB/GP12 250/377区域的诊断未形成可验证交付，ABB 原生几何诊断出现段错误，这些扩展未合并。

新方法使用实际相邻源面的法向和真实投影站位寻找可挤出的局部源曲线。所有原始三角面与真实投影多段线的交点（不只三角顶点）给出连续弦误差证据；在原站位及样条节点的所有区间，用 Bernstein 控制包络重新证明曲线与真实源弦之间的连续误差。实际源拓扑边界、UV同向覆盖和trim面积不变；不猜测原始名义半径，不插补未知几何。已明确要求连续证据的曲面候选在证明失败时提前拒绝，避免无用的昂贵局部BRep采样；其他原有路径保留。只有确有大量真实原生曲面覆盖并至少减少10%面数时才接受这种大型闭合混合参考，而且必须通过独立最终STEP读回和严格误差门槛，否则保持原参考候选；C不提升为B。

| 真实源 | 历史第18阶段 | 当前实际CLI | 最终实体/自由边/无效面 | 当前最大双向采样误差 mm | 当前偏差+弦高+源允许误差 mm |
|---|---:|---:|---:|---:|---:|
| GP8 link2 | C 20,428面 | C 17,698面 | 1 / 0 / 0 | 0.014912173 | 0.024912173 |

当前实际 STEP 包含 44 个B样条曲面、7 个圆柱面，合计 51 个非平面CAD面；41 组实测投影挤出源曲线覆盖 991 个源三角面，连续源曲线证明上限最大 0.027489680 mm。实际保留 17,662 个精确参考源片、占源面积 55.86584%，已证实原生曲面覆盖其余 44.13416%源面积（包括平面）。真实体积相对偏差 0.005910%；源模型不发布。本次生产CLI耗时 245.58s，历史实验耗时 210.17s；非隔离同机受控对比，不宣称速度提高。测试脚本曾短暂使用同名GP8临时输出，已分离路径，保存的真实大型STEP再次按固定来源独立读回，对照原始审计全部几何指标一致；小型控制独立重跑，未将中断的运行计为通过。

![Actual source mesh, actual STEP topology and actual nonplanar surfaces highlighted](validation/images/phase21_gp8_link2_native.jpg)

绿色仅为实际 STEP 文件中的非平面B样条/圆柱面；灰色包含平面CAD面及精确参考面片，不把全部灰色解释为原生解析成功。完整曲面闭合并不代表原始参数化设计已恢复。该大型零件仍为 **C**，不能计为逆向成功或制造级认证。

全量回归 69 模块，380 项通过、1 项跳过、0失败；十项真实控制保持9 A/B，GP8小腕关节控制仍C。三个真实FESTO阀体维持B134/B264/B214且零残片（复用第20/19阶段图）。 并发计时专项曾失败，保持原测试阈值完整模块隔离复测通过，结构化记录保留首次失败及复测。


<a id="phase-22"></a>

## Phase 22: source-global measured curved extrusion reference / 第二十二阶段

[真实 STEP 读回及结构化记录](validation/phase_0163_results.json)

使用真实 ROS-Industrial Yaskawa GP180 基座（BSD-3-Clause，原始 m，转换归一 mm），[固定来源](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp180_support/meshes/gp180_120/visual/base_link.stl)。该高度碎片化网格的原始分割区域为790；旧路线能保全精确闭合平面参考，却难以恢复跨区域的真实圆角等曲面。新路线仅在原分析、原生曲面重建失败且源确为12k～25k单个正闭合体时尝试。先从原拓扑排除大块实测精确共面片，在其余真实相邻源区域中证明实际曲率及连续挤出曲线，再以精确共面组和残余原三角片重建闭合参考。没有丢弃源片、猜测开孔、虚构圆柱或补造实体；原生或A/B结果不走此参考救援，实际读回若不达标保留此前的精确参考路线。候选的实际面数必须比完整精确共面分组的理论下限更少（至少1%），不以更复杂的样条替代更紧凑的精确参考。

| 模型 | 源三角面 | 阶段18 | 本次实际生产CLI | 实体 / 自由边 / 无效面 | 最大采样偏差 mm | 偏差+弦高+源允许误差 mm |
|---|---:|---:|---:|---:|---:|---:|---:|
| GP180 base | 13,228 | C 10,526 CAD面 | C 8,904 CAD面 | 1 / 0 / 0 | 0.004229563 | 0.014229563 |

实际 STEP 包含 92 个源支持 B 样条面，共覆盖 944 个实测源三角面（源物理面积 4.744367%）。连续曲线误差上限最大 0.010682840 mm。其余 12,284 源片为精确参考（含共面合并），源面积 95.255633%。真实体积相对偏差 0.072371%。本次生产CLI耗时 377.70s；历史阶段18实际耗时 292.20s。非隔离同机受控计时，不能保证速度提升。此前另一个真实ABB连杆的源曲率证据不足，安全拒绝该alternate，未声称成功。

![Original source mesh, actual independently reloaded STEP and nonplanar B-Spline highlights](validation/images/phase22_gp180_base_native.jpg)

绿色为实际读回 STEP 中的非平面CAD面，灰色为平面及精确参考。该基座仍属于 **C**，不能计入逆向成功。

全量回归 69 模块、382 通过、1 跳过、0失败。真实十控制9 A/B、小GP8 C；另外三个真实阀体 B134/B264/B214 保持零余片、大GP8连杆 C17698 保持不退化。


<a id="phase-23"></a>

## Phase 23: bounded source foldback repair / 第二十三阶段

[真实 STEP 读回及结构化记录](validation/phase_0165_results.json)。七件真实 FESTO 阀体来源（原公开 CAD 派生网格、许可证和原始文件固定散列）见[第二十阶段](#phase-20)。这次发现阀体01唯一参考面片源自真实原始网格的一个微小折回三角形，而非外形缺失：长边约1.687 mm，中间源顶点到该长边偏离仅 0.000007528098 mm，三个实际相邻源面法向方向均相反。二进制 STL 的实测坐标 ULP 为 0.000015495374 mm。

仅当真实源顶点、原有向四边边界、原面数和闭合拓扑完全保持，且相邻面方向、体积、面积及原始二进制精度都支持时，才将该折回三角形及共享长边的邻面改为另一条对角线；不删面、不移点、不补洞。源T-junction归一误差和新翻转误差分别为 0.000010122214、0.000007528098 mm，总计 0.000017650312 mm，仍计入原始0.05 mm综合验收门槛。源面积相对变化 1.64923587342e-09，源体积相对变化 5.31834888831e-13。对真实的大折叠、开口、正常薄片或无可验证二进制精度的源不做此处理。

| 真实模型 | 原始网格三角面 | 阶段20 → 本次生产CLI CAD面 | 实体 / 自由边 / 无效面 | 精确参考余片 | 最大采样偏差 / 综合验收 mm | 实际秒 |
|---|---:|---|---|---:|---:|---:|
| festo_body01 | 19,566 | C 180 → B 178 | 1 / 0 / 0 | 0 | 0.009487289 / 0.019504939 | 163.94 |
| festo_body02 | 4,838 | B 134 → B 134 | 1 / 0 / 0 | 0 | 0.025328048 / 0.035333728 | 114.95 |
| festo_body04 | 10,786 | C 268 → C 268 | 1 / 0 / 0 | 107 | 0.028756390 / 0.038756390 | 197.96 |
| festo_body05 | 31,110 | B 264 → B 264 | 1 / 0 / 0 | 0 | 0.009355785 / 0.019358455 | 177.27 |
| festo_body06 | 11,720 | C 305 → C 305 | 1 / 0 / 0 | 158 | 0.029560543 / 0.039561876 | 188.92 |
| festo_body07 | 10,246 | C 419 → C 419 | 1 / 0 / 0 | 252 | 0.037051771 / 0.047054491 | 101.86 |
| festo_body09 | 17,354 | B 214 → B 214 | 1 / 0 / 0 | 0 | 0.009440314 / 0.019441676 | 52.42 |

本次阀体01从曾经C199、C180变为 **B178，零参考三角面**。真实 STEP 含73个平面、53个圆锥面、20个圆柱面、32个B样条面。进一步以**未执行折回翻转、仅旧T-junction归一后的原源**独立审计本次实际交付 STEP，再次获得 B178、1个有效闭合实体、0自由边、0无效面，表明并非依赖修改后的参考网格隐藏错误。综合验收 0.019504939 mm，最大采样误差 0.009487289 mm；实际体积相对差 0.028281%。本次及历史计时非同机隔离对比，不声称加速。

![Actual source triangular mesh, independently reloaded native STEP and actual nonplanar surfaces highlighted](validation/images/phase23_body01_native.jpg)

左侧为真实源三角面，中间实际 STEP 原生拓扑边，右侧绿色为105个真实非平面CAD面。其余三件阀体04/06/07仍为C级参考，不计逆向成功。本次七件真阀体4 B、3 C（非新的独立数据集，与历史相同真实源）。真实十控制9 A/B，小GP8 C，完整69模块385通过、1跳过、0失败。


<a id="phase-24"></a>

## Phase 24: measured residual extruded curves / 第二十四阶段

[真实 STEP 读回及结构化记录](validation/phase_0170_results.json)。真实 FESTO 阀体04的粗分段圆柱虽顶点拟合误差很小，但原源弦体形状不足以严格恢复名义圆柱。先保留此前验证通过的真实源曲面；在剩余真实相邻源片中，以原拟合轴作为方向假设或由至少三个真实源法向角站和法向SVD得到实际近零奇异值支持的挤出轴，以正交本地坐标完成原源域、轴向/截面投影与连续源弦误差证明，再还原原始空间位置。原被验证的6片且4站源曲线允许专用小条带证明，原普通默认门槛不变。若共享边、原生实体或实际STEP独立读回失败，回到之前候选，不丢弃源片或扩大公差。

| 真实模型 | 原始网格三角面 | 上一阶段 → 本次生产CLI CAD面 | 原 → 本次源参考余片 | 原 → 本次参考面积比例 | 综合验收 mm | 实际秒 |
|---|---:|---|---:|---:|---:|---:|
| festo_body01 | 19,566 | B 178 → B 178 | 0 → 0 | 0.000000% → 0.000000% | 0.019504939 | 196.64 |
| festo_body02 | 4,838 | B 134 → B 134 | 0 → 0 | 0.000000% → 0.000000% | 0.035333728 | 109.11 |
| festo_body04 | 10,786 | C 268 → C 242 | 107 → 41 | 0.824577% → 0.006247% | 0.038756390 | 279.39 |
| festo_body05 | 31,110 | B 264 → B 264 | 0 → 0 | 0.000000% → 0.000000% | 0.019358455 | 209.37 |
| festo_body06 | 11,720 | C 305 → C 259 | 158 → 88 | 1.496472% → 0.452727% | 0.039561876 | 251.12 |
| festo_body07 | 10,246 | C 419 → C 419 | 252 → 252 | 1.053081% → 1.053081% | 0.047054491 | 211.01 |
| festo_body09 | 17,354 | B 214 → B 214 | 0 → 0 | 0.000000% → 0.000000% | 0.019441676 | 67.11 |

阀体04独立诊断中从268面→244面并恢复60个源片，再从244面→242面并恢复6个实测沿X条带；本次实际生产CLI 242 CAD面，1闭合实体、0自由边、0无效面。7真实连续曲线证明覆盖66原始归一源片，最大连续证明误差 0.003907239 mm，明确剩余41源片（实际面积0.006247%）为参考，**C级，不计逆向成功**。全部面类型和独立双向采样见结构化记录。真实对比图使用实际交付文件重新读回，绿色为实际非平面曲面。

![Actual source triangular mesh, independently reloaded native STEP, and actual nonplanar surfaces highlighted](validation/images/phase24_body04_native.jpg)

阀体06由305面降至259面，三组经过原源法向和连续测量证明的真实挤出条带覆盖70片原源三角面，剩88片（实际面积0.452727%，原1.496472%）。实际独立STEP读回1闭合实体、0自由边、0无效面，综合误差0.039561876 mm，仍为C级参考，而非逆向成功。

![FESTO valve body 06 source and independently reloaded STEP](validation/images/phase24_festo_body06.jpg)

真实十控制9 A/B，小GP8 C，完整69模块388通过、1跳过、0失败。原数据均与历史真实源相同，不把重复验证计作新增成功。

并发计时异常原记录及原阈值隔离复测一并保留。


<a id="phase-25"></a>

## Phase 25: exact trim rejection and actual production timing / 第二十五阶段

[结构化实测记录](validation/phase_0174_results.json)。真实工业机器人 GP180 基座（[原始网格，BSD-3-Clause，单位m](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp180_support/meshes/gp180_120/visual/base_link.stl)，13,228片）。先用原源的确定性空间极值及少量原三角面质心，对候选多截面放样的实际裁剪面计算原生点到形状的最小距离。只有一个真实源测点到**所有**候选裁剪面的距离超过现有预检误差的两倍时才提前拒绝；不满足该拒绝条件或出现计算异常时，保留原全量候选采样和独立STEP双向最终验收。该单向拒绝证据不能作为接受证据，也不放松几何阈值。

同一机器、同一原始文件、相同单位和配置，串行分别执行阶段24生产代码与本次生产候选各一次，期间未运行其它模型/回归任务。实际转化耗时 **279.84s → 156.44s（节省 44.1%，单次实测 1.79 倍）**。初始重建阶段 162.11s → 32.66s。相同真实源、实际STEP读回保持8904个面、1闭合实体、0自由边、0无效面、面类型统计、12284参考源片、综合采样误差 0.014229563 mm 和参考面积比不变，仍判 **C级，不计逆向成功**。速度比为本模型单次实测，不能代表所有模型。

![Actual source GP180 mesh and independently reloaded STEP, curved surfaces highlighted](validation/images/phase22_gp180_base_native.jpg)

七件真实阀体保持原有实际结果；同一数据集复测，不计新增成功。

| 真实阀体 | 实际等级 | STEP面 | 参考余片 | 综合验收mm |
|---|---|---:|---:|---:|
| festo_body01 | B | 178 | 0 | 0.019504939 |
| festo_body02 | B | 134 | 0 | 0.035333728 |
| festo_body04 | C | 242 | 41 | 0.038756390 |
| festo_body05 | B | 264 | 0 | 0.019358455 |
| festo_body06 | C | 259 | 88 | 0.039561876 |
| festo_body07 | C | 419 | 252 | 0.047054491 |
| festo_body09 | B | 214 | 0 | 0.019441676 |

十真实control保持9 A/B、小GP8 C；完整69模块389通过、1跳过、0失败。


<a id="phase-26"></a>

## Phase 26: source-connected measured chart completion / 第二十六阶段

[真实 STEP 读回及结构化记录](validation/phase_0178_results.json)。对真实已验证的测量高度曲面，尝试合并原始拓扑上真实相邻的剩余源三角小连通组：总剩余不超过200个、每组不超过12个，至少两条实际共享边且相邻原源法向dot≥0.97；孤立单片仅在一条实际共享边且法向dot≥0.995时尝试。整片已有曲面和新增原源片重新通过真实源域、裁剪、连续高度证明，再进行共享边重建和独立实际STEP双向验收；不凭空补面，不丢弃源片，不放宽0.05 mm。新候选不通过则保留此前实际通过的条带候选，重复验证未产生新证据时不重复尝试。

| 真实模型 | 原始网格三角面 | 阶段24 → 本次生产CLI CAD面 | 原 → 本次源参考余片 | 原 → 本次参考面积比例 | 综合验收 mm | 实际秒 |
|---|---:|---|---|---|---:|---:|
| festo_body01 | 19,566 | B 178 → B 178 | 0 → 0 | 0.00000000% → 0.00000000% | 0.019504939 | 157.65 |
| festo_body02 | 4,838 | B 134 → B 134 | 0 → 0 | 0.00000000% → 0.00000000% | 0.035333728 | 117.71 |
| festo_body04 | 10,786 | C 242 → C 206 | 41 → 5 | 0.00624733% → 0.00098563% | 0.038756390 | 196.31 |
| festo_body05 | 31,110 | B 264 → B 264 | 0 → 0 | 0.00000000% → 0.00000000% | 0.019358455 | 146.84 |
| festo_body06 | 11,720 | C 259 → C 234 | 88 → 63 | 0.45272691% → 0.44527837% | 0.039561876 | 185.87 |
| festo_body07 | 10,246 | C 419 → C 419 | 252 → 252 | 1.05308061% → 1.05308061% | 0.047054491 | 136.52 |
| festo_body09 | 17,354 | B 214 → B 214 | 0 → 0 | 0.00000000% → 0.00000000% | 0.019441676 | 75.45 |

阀体04实际STEP独立读回：242→206面，17组真实连续重证覆盖36源三角面，源参考余片41→5，实际面积0.00098563%，综合验收0.038756390 mm，实际等级C。仍含源参考片，不计逆向成功。

![Actual source and independently reloaded STEP: valve 04](validation/images/phase26_festo_body04.jpg)

阀体06实际STEP独立读回：259→234面，9组真实连续重证覆盖25源三角面，源参考余片88→63，实际面积0.44527837%，综合验收0.039561876 mm，实际等级C。仍含源参考片，不计逆向成功。

![Actual source and independently reloaded STEP: valve 06](validation/images/phase26_festo_body06.jpg)

十真实control保持原有几何验证等级；完整69模块391通过、1跳过、0失败。原数据均与历史真实源相同，不把重复验证计作新增成功。

并发计时异常原记录及原阈值隔离复测一并保留。


<a id="phase-27"></a>

## Phase 27: terminal source chart refit / 第二十七阶段

[真实 STEP 读回及结构化记录](validation/phase_0187_results.json)。对剩余不超过12个原始源片、每组不超过2片的末端小连通组，在实际共享边与强法向接触、已测量圆柱轴线/径向一致的条件下重拟圆柱并完整连续校验；若不成立，尝试源支持的整片测量高度曲面。对于实际高度不超过容差0.1倍的极窄单三角面，必须存在同一已证曲面的两条真实共享边、原始源法向接触dot≥0.85，保留其原始位置并重新完整连续证明。此前验证通过的源域、边界、0.05 mm最终误差指标与原候选回退保持不变。不得删除源三角面，也不得把参考片计为逆向成功。

| 真实模型 | 原始网格三角面 | 阶段26 → 本次生产CLI CAD面 | 原 → 本次源参考余片 | 原 → 本次参考面积比例 | 综合验收 mm | 实际秒 |
|---|---:|---|---|---|---:|---:|
| festo_body01 | 19,566 | B 178 → B 178 | 0 → 0 | 0.00000000% → 0.00000000% | 0.019504939 | 212.74 |
| festo_body02 | 4,838 | B 134 → B 134 | 0 → 0 | 0.00000000% → 0.00000000% | 0.035333728 | 94.76 |
| festo_body04 | 10,786 | C 206 → B 201 | 5 → 0 | 0.00098563% → 0.00000000% | 0.038756390 | 314.71 |
| festo_body05 | 31,110 | B 264 → B 264 | 0 → 0 | 0.00000000% → 0.00000000% | 0.019358455 | 209.02 |
| festo_body06 | 11,720 | C 234 → C 234 | 63 → 63 | 0.44527837% → 0.44527837% | 0.039561876 | 242.67 |
| festo_body07 | 10,246 | C 419 → C 419 | 252 → 252 | 1.05308061% → 1.05308061% | 0.047054491 | 195.13 |
| festo_body09 | 17,354 | B 214 → B 214 | 0 → 0 | 0.00000000% → 0.00000000% | 0.019441676 | 64.76 |

阀体04实际STEP独立读回：206→201面，4组末端真实连续重证覆盖5源三角面，源参考余片5→0，实际面积0.00000000%，综合验收0.038756390 mm，实际等级B。无源参考余片且独立验收通过。

![Actual source and independently reloaded STEP: valve 04](validation/images/phase27_festo_body04.jpg)

十真实control保持原有几何验证等级；完整69模块394通过、1跳过、0失败。原数据均与历史真实源相同，不把重复验证计作新增成功。

### 补充失败诊断 / Additional failed diagnostic (not shipped)

[ABB IRB6640 Link 5 原始 STL](https://github.com/ros-industrial/abb/blob/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb6600_support/meshes/irb6640/visual/link_5.stl)，ROS 原始视觉网格，Apache-2.0，26,238 三角面，按上游米制单位归一为毫米。原源 SHA256、许可、实际运行结果见本阶段结构化记录。已确定一个 21,614 片壳体中 40 片原始绕序不一致，保持所有顶点与三角面位置，仅纠正绕序可恢复闭合拓扑分件识别；但实际原源表面检测发现一个正向壳完整内嵌，另外两壳相交，不能将其视为互不相交的独立材料实体。未发布的诊断候选实际于 540 秒保护超时（未生成可独立验收 STEP），等级 F；不将分件识别视为转换成功，也不纳入本阶段产品代码。

![ABB original source mesh only, failed diagnostic](validation/images/phase27_abb6640_link5_source_only.jpg)
