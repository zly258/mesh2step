# Mesh2STEP 真实模型测试报告

[English](VALIDATION_REPORT.en.md)

> **最终验收结果。** 本报告仅展示已验证的生产结果、真实模型对比、性能证据和未解决的限制。测试对象为公开许可的原始网格或由公开 CAD 派生的网格；报告不包含原始模型或转换后的 STEP 文件。

<a id="final-verification"></a>

## 验收概览

| 验收项 | 结果 |
|---|---|
| 固定真实模型 | 20 件：7 A、11 B、2 C、0 F |
| A/B 独立 STEP 验收 | 18/20 |
| 全部 STEP 文件独立复读 | 20/20 拓扑与原记录一致 |
| 自动化测试 | 406 通过，1 跳过，0 失败（71 模块） |
| 正式算法 | [已验证的 main 提交](https://github.com/zly258/mesh2step/commit/cc404f0d1a7d47a72a57bf822d99fee12257d51e) |

这是固定回归集的实测结果，**不是所有输入的通用成功率**。自动化测试通过不等于每个模型逆向成功。已发布的 Windows 下载包不一定包含 main 最新算法，且本次未进行发行版安装验收。

## 验收标准

| 等级 | 定义 |
|---|---|
| A | 解析重建，独立 STEP 验收通过的有效闭合实体 |
| B | 混合曲面重建，独立 STEP 验收通过的有效闭合实体 |
| C | 参考级，包含源参考面片或未完整恢复的壳；不计成功 |
| F | 未通过验收或未产生可验证输出；不计成功 |

A/B 要求实际 STEP 重新读取有效，检查闭合实体、自由边、无效面、体积、包围盒及源覆盖。表中的综合误差是最大双向采样偏差加上 B-Rep 三角化弦差和源规范化几何证界；本批要求 ≤0.05 mm，但并非连续全表面误差上限。参考级即使闭合且采样误差小，也不得升级为 A/B。

## 最终真实模型结果

下表为同一固定回归集的最终生产数据。三角数为输入规范化后的计数；FBX 为实际组件输入之和。参考片数量未单独记录用 — 表示，不等于零。对比图来自真实独立 STEP 回读；部分复用同一源、同等结果的较早实测图，表中指标仍为最终此次运行。

<a id="valves"></a>

### 阀门

| 模型（来源） | 三角面 | CAD 面 | 实体 | 自由边/无效面 | 等级 | 参考片 | 综合误差 mm | 耗时 s | 图证 |
|---|---:|---:|---:|---:|---|---:|---:|---:|---|
| [FESTO 阀体 01](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Manifolds/FESTO/VALVULA%205-2%20VIAS%20PNEUMATICA%20SIMPLES%20SOLENOIDE.STEP) | 19,616 | 178 | 1 | 0/0 | **B** | 0 | 0.019505 | 173.06 | [对比图](validation/images/phase23_body01_native.jpg) |
| [FESTO 阀体 02](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Manifolds/FESTO/VALVULA%205-2%20VIAS%20PNEUMATICA%20SIMPLES%20SOLENOIDE.STEP) | 4,846 | 134 | 1 | 0/0 | **B** | 0 | 0.035334 | 112.97 | [对比图](validation/images/phase20_festo_body02.jpg) |
| [FESTO 阀体 03](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Manifolds/FESTO/VALVULA%205-2%20VIAS%20PNEUMATICA%20SIMPLES%20SOLENOIDE.STEP) | 24,032 | 246 | 1 | 0/0 | **C** | 38 | 0.041252 | 188.10 | [对比图](validation/images/phase29_festo_body03.jpg) |
| [FESTO 阀体 04](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Manifolds/FESTO/VALVULA%205-2%20VIAS%20PNEUMATICA%20SIMPLES%20SOLENOIDE.STEP) | 10,794 | 201 | 1 | 0/0 | **B** | 0 | 0.038756 | 210.15 | [对比图](validation/images/phase27_festo_body04.jpg) |
| [FESTO 阀体 05](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Manifolds/FESTO/VALVULA%205-2%20VIAS%20PNEUMATICA%20SIMPLES%20SOLENOIDE.STEP) | 31,150 | 264 | 1 | 0/0 | **B** | 0 | 0.019358 | 175.52 | [对比图](validation/images/phase19_festo_body05.jpg) |
| [FESTO 阀体 06](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Manifolds/FESTO/VALVULA%205-2%20VIAS%20PNEUMATICA%20SIMPLES%20SOLENOIDE.STEP) | 11,728 | 173 | 1 | 0/0 | **B** | 0 | 0.039562 | 234.71 | [对比图](validation/images/phase29_festo_body06.jpg) |
| [FESTO 阀体 07](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Manifolds/FESTO/VALVULA%205-2%20VIAS%20PNEUMATICA%20SIMPLES%20SOLENOIDE.STEP) | 10,254 | 204 | 1 | 0/0 | **B** | 0 | 0.044070 | 173.43 | [对比图](validation/images/phase30_festo_body07.jpg) |
| [FESTO 阀体 09](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Manifolds/FESTO/VALVULA%205-2%20VIAS%20PNEUMATICA%20SIMPLES%20SOLENOIDE.STEP) | 17,394 | 214 | 1 | 0/0 | **B** | 0 | 0.019442 | 72.38 | [对比图](validation/images/phase19_festo_body09.jpg) |

7/8 阀体达到 B 级，03 为 C 级。下图为真实 04 阀体，对比源网格、实际 STEP 及曲面分布。

<p align="center"><img src="validation/images/phase27_festo_body04.jpg" width="820" alt="FESTO 阀体 04：实际源网格与 STEP 回读（201 个 CAD 面）"></p>
<p align="center">FESTO 阀体 04：实际源网格与 STEP 回读（201 个 CAD 面）</p>


<a id="mechanical"></a>

### 机械零件与管件

| 模型（来源） | 三角面 | CAD 面 | 实体 | 自由边/无效面 | 等级 | 参考片 | 综合误差 mm | 耗时 s | 图证 |
|---|---:|---:|---:|---:|---|---:|---:|---:|---|
| [DN15 法兰](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Pipes%20and%20tubes/DN15_Stamped_Flange.step) | 73,766 | 19 | 1 | 0/0 | **A** | — | 0.047479 | 23.54 | [对比图](validation/images/phase7_dn15_flange.jpg) |
| [PVC DN32 弯头](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Pipes%20and%20tubes/PVC%2090d%20Elbow%2032mm.step) | 90,390 | 22 | 1 | 0/0 | **A** | — | 0.026516 | 13.01 | [对比图](validation/images/phase7_pvc_elbow.jpg) |
| [500 L 储罐](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Pipes%20and%20tubes/Water%20tank%20500L%20flat.step) | 37,356 | 30 | 1 | 0/0 | **A** | — | 0.018672 | 19.90 | [对比图](validation/images/phase8_tank500l_native.jpg) |
| [直线滑台](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Mechanical%20Parts/Bearings/linear_bearings/LinearSlide-MGN15x-Block.step) | 33,804 | 132 | 1 | 0/0 | **B** | — | 0.013423 | 31.47 | [对比图](validation/images/phase8_linear_slide_native.jpg) |
| [NIST 光谱仪法兰](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/spectrometer/flange_pt201_11.hh.sat.stp) | 9,924 | 77 | 1 | 0/0 | **B** | 0 | 0.020587 | 51.96 | [对比图](validation/images/phase29_flange_pt201_11.jpg) |
| [NIST 复杂加工件](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/spectrometer/main_blocka_new.hh.sat.stp) | 62,738 | 344 | 1 | 0/0 | **B** | 0 | 0.017135 | 223.10 | [对比图](validation/images/phase31_main_blocka_new.jpg) |
| [ABB IRB52 腕部](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb52_support/meshes/irb52/visual/link_6.stl) | 1,752 | 105 | 1 | 0/0 | **A** | — | 0.044654 | 60.30 | [对比图](validation/images/abb_irb52_wrist.jpg) |
| [Yaskawa GP12 腕部](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp12_support/meshes/visual/gp12_link_6_t.stl) | 1,124 | 14 | 1 | 0/0 | **A** | — | 0.049760 | 4.57 | [对比图](validation/images/motoman_gp12_wrist.jpg) |
| [Yaskawa GP8 腕部](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp8_support/meshes/visual/gp8_link_6_t.stl) | 636 | 415 | 1 | 0/0 | **C** | 405 | 0.018636 | 52.97 | [对比图](validation/images/phase12_gp8.jpg) |

<a id="nist"></a>

NIST 复杂加工件 62,738 三角面重建为 344 CAD 面：98 平面、198 圆柱、27 圆环面、21 B 样条；1 闭合实体、0 自由边、0 无效面、0 源参考片。

<p align="center"><img src="validation/images/phase31_main_blocka_new.jpg" width="820" alt="NIST 复杂加工件：真实网格与最终 STEP 独立回读"></p>
<p align="center">NIST 复杂加工件：真实网格与最终 STEP 独立回读</p>


<p align="center"><img src="validation/images/phase7_pvc_elbow.jpg" width="820" alt="PVC DN32 弯头：90,390 个三角面，22 个 CAD 面"></p>
<p align="center">PVC DN32 弯头：90,390 个三角面，22 个 CAD 面</p>


<a id="assemblies"></a>

### 多体装配

| 模型（来源） | 三角面 | CAD 面 | 实体 | 自由边/无效面 | 等级 | 参考片 | 综合误差 mm | 耗时 s | 图证 |
|---|---:|---:|---:|---:|---|---:|---:|---:|---|
| [气动组件（FBX）](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Cylinders/PM-25-100-CYLINDER.STEP) | 13,786 | 92 | 4 | 0/0 | **A** | — | 0.018765 | 24.49 | [对比图](validation/images/phase8_pneumatic_fbx_native.jpg) |
| [齿轮电机组件（FBX）](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electrical%20Parts/Motors/DC%20motor/Yellow_gearmotor/L_shape/Yellow_gearmotor_L.step) | 11,974 | 122 | 6 | 0/0 | **A** | — | 0.014980 | 92.33 | [对比图](validation/images/phase7_gearmotor_fbx.jpg) |
| [FESTO 9 件装配（FBX）](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Manifolds/FESTO/VALVULA%205-2%20VIAS%20PNEUMATICA%20SIMPLES%20SOLENOIDE.STEP) | 28,104 | 366 | 9 | 0/0 | **B** | — | 0.019689 | 41.72 | [实测数据](validation/phase_0212_results.json) |

FBX 使用原有对象层级和实例变换，分别验收组件，不以简单复制模型凑数量。

<p align="center"><img src="validation/images/phase8_pneumatic_fbx_native.jpg" width="820" alt="气动组件（FBX）：4/4 有效闭合实体"></p>
<p align="center">气动组件（FBX）：4/4 有效闭合实体</p>


<p align="center"><img src="validation/images/phase7_gearmotor_fbx.jpg" width="820" alt="齿轮电机组件（FBX）：6/6 有效闭合实体"></p>
<p align="center">齿轮电机组件（FBX）：6/6 有效闭合实体</p>


<a id="additional-benchmarks"></a>

## 其他真实案例与大型压力测试

以下是其他代表性模型最后一次可核验的实测记录，**未在上述固定 20 件的最终运行中重新执行**，不纳入 18/20 统计。历史全部样本与逐次证据保留在报告存档。

| 模型（来源） | 三角面 | CAD 面 | 实体 | 等级 | 说明 | 图证 |
|---|---:|---:|---:|---|---|---|
| [NIST 扫描仪装配](https://raw.githubusercontent.com/usnistgov/engineering-design-models/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/CMU/scanner-2/scanner-all.hh.sat.stp) | 116,742 | 98 | 5 | **B** | 5/5 实体 | [对比图](validation/images/nist_scanner_stl_recovered_0046.jpg) |
| [FESTO 12 个真实实例](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/Electro-pneumatic/Manifolds/FESTO/VALVULA%205-2%20VIAS%20PNEUMATICA%20SIMPLES%20SOLENOIDE.STEP) | 36,924 | 444 | 12 | **B** | 4 个真实原型 | [对比图](validation/images/phase11_festo_instances.jpg) |
| [HVAC 三件装配](https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/398e28462638aa1ce4d234d187b169a271d557bf/HVAC/Ducts/Rectangular/Conections/Radius_elbow_transition.step) | 670,830 | 2225 | 3 | **C** | 参考级，未完全曲面化 | [对比图](validation/images/phase10_hvac_full_production.jpg) |
| [Yaskawa GP180 底座](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp180_support/meshes/gp180_120/visual/base_link.stl) | 13,228 | 8904 | 1 | **C** | 大量源参考片保留 | [对比图](validation/images/phase22_gp180_base_native.jpg) |
| [ABB IRB6640 Link 5](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb6600_support/meshes/irb6640/visual/link_5.stl) | 26,238 | 20504 | 0 | **C** | 3 个参考壳 | [对比图](validation/images/phase28_abb6640_link5_candidate.jpg) |
| [Yaskawa GP12 Link 1](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp12_support/meshes/visual/gp12_link_1_s.stl) | 18,064 | 15991 | 0 | **C** | 8 个参考壳 | [对比图](validation/images/phase28_gp12_link1_candidate.jpg) |
| [Yaskawa GP8 Link 4](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp8_support/meshes/visual/gp8_link_4_r.stl) | 15,132 | 11898 | 1 | **C** | 参考级 | [对比图](validation/images/phase28_gp8_link4_baseline.jpg) |
| [Yaskawa GP50 Link 1](https://raw.githubusercontent.com/ros-industrial/motoman/846fbbc57c60223f12bf4795ea6404982d57709e/motoman_gp50_support/meshes/gp50/visual/link_1_s.stl) | 14,614 | 14609 | 0 | **C** | 11 个参考壳 | [对比图](validation/images/phase28_gp50_link1_candidate.jpg) |
| [ABB IRB6640 Link 3](https://raw.githubusercontent.com/ros-industrial/abb/45f4769d826cf3ac62a65495f2db67b78b0c81df/abb_irb6600_support/meshes/irb6640/visual/link_3.stl) | 46,175 | — | — | **F** | 约 180 秒，未得到已验收 STEP | [仅原网格](validation/images/abb_irb6640_link_3.jpg) |

<p align="center"><img src="validation/images/nist_scanner_stl_recovered_0046.jpg" width="820" alt="NIST 扫描仪装配：真实网格与 5/5 实体 STEP 回读"></p>
<p align="center">NIST 扫描仪装配：真实网格与 5/5 实体 STEP 回读</p>


## 性能

上述最终回归集记录了各模型实际耗时。另有一次 GP180 底座同机同源串行对照：279.84 s → **156.44 s**（节省 44.1%），初始重建 162.11 s → 32.66 s；同样的 8,904 CAD 面、1 实体及参考等级 C 不变。仅为该模型单次受控测试，不能外推至其他模型。[完整性能实测](validation/phase_0174_results.json)。

<a id="limitations"></a>

## 失败与适用边界

- FESTO 03：C 级，38 个真实源参考片（面积约 0.02191%），虽闭合但不是完整逆向。
- Yaskawa GP8 腕部：C 级，405 个真实源参考片；稀疏网格不能唯一确定原始 CAD。
- HVAC、GP180、上述大型机器人参考壳：未完全恢复，不能当作工程实体成功案例；ABB IRB6640 Link 3 未通过验收。
- 网格缺失、自相交、噪声、采样过粗和未知装配关系都会影响结果；复杂输入可能触发时间或内存保护。不能保证恢复原始特征树、设计参数或制造精度。

## 数据来源、许可与复核

- FreeCAD Library 社区 CAD 派生：CC BY 3.0（[许可](https://creativecommons.org/licenses/by/3.0/)）。FESTO：berserkdesign；PVC 弯头：Javier Castellanos；DN15 法兰：Tarzanete；气动组件：cevdetdal；齿轮电机：Charles Fox 上传的 OpenScout 零件，原设计者未列明；500 L 储罐：Yorik van Havre；直线滑台：k2-mirror；HVAC：Francisco-Rosa。公开社区模型不是厂家认证尺寸。
- NIST Engineering Design Models：公开工程 CAD，按[源许可条款](https://github.com/usnistgov/engineering-design-models/blob/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/LICENSE.md)使用。
- ROS-Industrial ABB 原始 STL（Apache-2.0）与 Yaskawa Motoman 原始 STL（BSD-3-Clause），按源 m 单位转换至 mm。来源和版本已固定到各表中链接。
- CAD 派生输入只用原 CAD 生成网格；逆向时不读取原 CAD。必要的最终 CAD 事后比对与原始许可证、SHA-256 均在结构化记录与存档中。

复核文件：[固定 20 件生产实测](validation/phase_0212_results.json) · [最终 20 件 STEP 复读与 SHA-256](validation/final_archive_readback.json) · [全部历史样例索引、图证及开发验证存档](https://github.com/zly258/mesh2step/blob/a9cd88fb4c641d15aa7d7f72e7d70fe76fe01733/docs/VALIDATION_REPORT.md)。存档保留完整原始记录，本报告不重复列出过程。
