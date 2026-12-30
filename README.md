<h1 align="center">Mesh2STEP</h1>

<p align="center"><b>将 STL/OBJ 等三角网格重建为 STEP BRep：识别解析曲面并减少三角面碎片，便于 CAD 二次编辑与工程逆向；转换效果取决于原始网格。</b></p>
<p align="center">Free &amp; Offline Mesh-to-CAD Converter</p>

<p align="center"><a href="./README.md">简体中文</a> · <a href="./README.en.md">English</a></p>

<p align="center">
  <a href="https://github.com/zly258/mesh2step/releases/latest"><img src="https://img.shields.io/badge/Download-Windows%20x64-176c82?style=for-the-badge&logo=windows" alt="下载 Windows 便携版"></a>
  <a href="https://github.com/zly258/mesh2step/releases/latest"><img src="https://img.shields.io/github/v/release/zly258/mesh2step?style=for-the-badge&color=326476&label=Release" alt="最新版本"></a>
  <a href="./LICENSE"><img src="https://img.shields.io/badge/License-GPL--3.0-60717f?style=for-the-badge" alt="GPL-3.0 开源许可证"></a>
</p>

<p align="center"><a href="./docs/images/mesh2step-social-preview-zh.png"><img src="./docs/images/mesh2step-social-preview-zh.png" width="820" alt="工程级多层管架：STL 三角网格转换为 STEP B-Rep 装配体"></a></p>

扫描或下载的 STL、OBJ 模型在 CAD 中只能作为大量三角面使用，难以测量、编辑或继续设计？Mesh2STEP 用 Open CASCADE (OCP) 将三维网格逆向重建为可导入 CAD 的 **STEP B-Rep 几何**。转换完全在本地执行，无需上传模型。

**STL · OBJ · PLY · OFF · GLB/GLTF · 3MF · FBX → STEP（默认 AP214，可选 AP203/AP242）。**

## 适合做什么

- 识别平面、圆柱、圆锥、球面、圆环等解析面，而非简单地逐三角形导出。
- 重建机械特征、复杂曲面和多体几何。
- 三维预览、剖切、偏差热力图和质检报告，方便检查转换效果。
- 支持桌面软件、命令行及文件夹批量转换。
- 免费开源，本地运行，无需订阅或注册账户即可转换。

Mesh2STEP 重建的是 B-Rep 几何，**不能恢复原始 CAD 的特征历史、约束和驱动尺寸**。输出精度和实体闭合性取决于输入网格及几何复杂度。

## 三步开始使用

1. [下载最新 Windows 便携版](https://github.com/zly258/mesh2step/releases/latest)（Windows 10/11 x64）。
2. 解压 .7z 包，直接运行 `Mesh2STEP.exe`。
3. 打开网格文件，执行重建、检查几何并导出 STEP。

可先下载 [复杂机械模型 STL 与重建 STEP（ZIP）](https://raw.githubusercontent.com/zly258/mesh2step/main/docs/showcase/complex/mechanical-samples.zip) 或 [111 实体管架（ZIP）](https://raw.githubusercontent.com/zly258/mesh2step/main/docs/showcase/complex/piping-rack-sample.zip) 试用，检查实际转换结果。

## 真实转换效果

<p align="center"><a href="./docs/images/mesh2step-benchmark-gallery-zh.jpg"><img src="./docs/images/mesh2step-benchmark-gallery-zh.jpg" width="740" alt="复杂工程案例：真实 STL 输入和 STEP 回读结果"></a></p>

新增多层法兰管架、驱动装置总成、多孔加工板、阶梯轴和中空弯管等 5 个通过实体数量检查的工程化合成案例。管架 **78,584 个三角面 → 480 个 B-Rep 面，111/111 实体保留**；驱动装置 **51/51 实体保留**。全部使用 v4.1.0 未修改源码在 Linux / OCP 8 实测，图片来自真实输入和 STEP 回读。其他 9 个复杂案例的问题也如实记录；合成测试不保证所有扫描网格转换成功。

[复杂案例完整结果、下载与复现](./docs/showcase/complex/README.md) · [48 模型历史基准验证方法](./docs/MODEL_TESTING.md)

**真实工程数据验证：** NIST 扫描仪装配体 CAD 派生 STL，116,742 个源三角面重建成 98 个原生 CAD 面，5/5 原始零件保持有效闭合，0 自由边；实际 STEP 双向采样最大偏差 0.01026 mm（B 级）。独立逐件核验原始位置和几何，失败与参考级结果也全部公开，不把面片兜底计为逆向成功。

<p align="center"><a href="./docs/VALIDATION_REPORT.md"><img src="./docs/validation/images/nist_scanner_stl_recovered_0046.jpg" width="740" alt="NIST 真实装配数据，原网格和实际 STEP 回读对比"></a></p>

新增实际测试：NIST 光谱仪后板 9,204 三角面 → 60 原生 CAD 面（A）；保留独立对象的 NIST 一字螺丝刀 CAD 派生 FBX 36,088 三角面 → 90 原生面，2/2 部件闭合（A）；同一真实螺丝刀 STL 11,124 三角面 → 66 原生面，2/2 闭合（A）。

真实复杂模型新验证：NIST 波纹管的高密度 CAD 派生 STL，407,440 三角面 → 35 原生 CAD 面，闭合、零自由边，最大采样偏差 0.00201 mm（A）；FreeCAD Library PVC 三通由参考级恢复为 32 原生面闭合实体（A）；社区微型真空泵 CAD 派生 FBX 保留 7/7 独立原始零件、226 原生面（A）。

新增真实失败件恢复：PVC 90° 弯头 90,390 三角面 → 22 原生 CAD 面（A）；DN15 冲压法兰 73,766 三角面 → 19 原生面（A）；气缸活塞杆 2,802 三角面 → 17 原生面（A）。全部为有效闭合实体，零自由边与无效面。完整气缸装配此时仍为参考级，后续已恢复（见下）。

真实复杂工程件继续恢复：完整四件气缸 FBX 从 13,786 三角面重建为 92 原生 CAD 面（A）；500L 水箱 37,356 三角面 → 30 面（A）；MGN15 滑块 33,804 三角面 → 132 面（B，真实反向内腔保留）。三个成果均为独立实际 STEP 回读验证。670,830 面 HVAC 完整样本曾在 300 秒超时。现已通过生产 CLI 将其一个 277,742 三角面的独立弯管零件重建为 **15 个原生 CAD 面（8 个 B 样条曲面、7 个平面）**，有效闭合、零自由边，最大双向采样偏差 0.00959 mm（B）；完整三件装配暂不计为成功。

[真实数据转换验证报告与来源](./docs/VALIDATION_REPORT.md)


## 源码运行与其他下载渠道

```bash
conda create -n mesh2step python=3.12 -y
conda activate mesh2step
pip install -r requirements.txt

python -m mesh2step ui                              # 启动桌面工作台
python -m mesh2step convert input.stl output.stp    # 单文件转换
python -m mesh2step batch ./stl_dir ./stp_out       # 文件夹批量转换
```

**环境要求**：Python 3.10–3.12；核心依赖 `cadquery-ocp`、`trimesh`、`numpy`、`scipy`，GUI 需要 `PySide6` 和 `vtk`。上述新版展示案例实测使用 OCP 8；[兼容性说明](./docs/showcase/README.md)。

**下载渠道**：[GitHub Releases](https://github.com/zly258/mesh2step/releases/latest)（主）｜ [百度网盘（提取码 `dnwm`）](https://pan.baidu.com/s/1iJSH0z4QNAA484NPdoNZqA?pwd=dnwm) ｜ [Gitee 镜像](https://gitee.com/zhangly258/mesh2step)

## 核心亮点

| 能力 | 工程价值 |
|---|---|
| 精确解析基元拟合与全局规整 | 识别平面、圆柱、圆锥、球面、圆环及直纹/旋转/拉伸/扫掠特征，轴线正交/共轴/等半径全局规整（带 RMS 回滚保护）。 |
| 复杂工业特征重建 | 相交柱面解析布尔重建（三通/斜交相贯线）、空间螺旋/弯管 `MakePipeShell` 扫掠、装配体实例去重（265 构件复用率 69.1%）。 |
| 有机曲面多片 NURBS 兜底 | 法向一致 6D 分片 + 共享 C² 缝合边 + 边界加权 MLS 双三次 NURBS 拟合，尝试将三角面重建为较少的光滑曲面并缝合。 |
| 独立沙箱进程隔离 | OCCT 运算在子进程执行，隔离畸形/自交网格可能触发的原生异常，支持超时控制与随时取消。 |
| 原生桌面工作台 | 系统原生 Qt 控件，VTK 3D 视口、实时剖切、STEP 偏差热力图、自由边高亮与自包含 HTML 质检报告。 |
| 并发批量转换 | 输入/输出目录一键选择、递归扫描、断点续转、1–4 进程并发隔离，自动生成 `batch_report.json`。 |
| 轻量 Windows 打包 | 精简 VTK 模块与依赖裁剪，`package.ps1` 一键生成免安装 `Mesh2STEP.exe` 与 `.7z` 分发包。 |

## 系统架构

```mermaid
flowchart TB
    Input["STL / OBJ / 网格"]
    Entry["桌面 UI / 命令行"]
    Worker["隔离工作进程"]
    Fit["分割与曲面拟合"]
    BRep["OCCT B-Rep 重建"]
    Output["STEP 与对比报告"]
    Entry --> Worker
    Input --> Worker
    Worker --> Fit
    Fit --> BRep
    BRep --> Output
```

## 打包与发布

```powershell
.\package.ps1          # 完整打包，生成 dist\Mesh2STEP\Mesh2STEP.exe 与 .7z
.\package.ps1 -Fast    # 增量快速打包
```

每个 GitHub Release 只保留一个 `.7z` 附件（`Mesh2STEP_v<version>_win64.7z`），完整发布规范与自检清单见 [docs/RELEASE_PROCESS.md](./docs/RELEASE_PROCESS.md)。

## 文档导航

| 主题 | 内容 | 链接 |
|---|---|---|
| 系统架构 | 六层架构与端到端数据流 | [docs/ARCHITECTURE.md](./docs/ARCHITECTURE.md) / [EN](./docs/ARCHITECTURE.en.md) |
| 算法原理 | 全管线数学原理、数据结构、降级回退与性能架构 | [docs/ALGORITHMS.md](./docs/ALGORITHMS.md) |
| 模型测试 | 48 模型测试矩阵、指标定义、复现命令与验收门禁 | [docs/MODEL_TESTING.md](./docs/MODEL_TESTING.md) |
| 基准报告 | 逐模型解析率、BRep 偏差、耗时与根因修复 | [docs/benchmarks.md](./docs/benchmarks.md) |
| 发布规范 | Release 附件治理与发布自检清单 | [docs/RELEASE_PROCESS.md](./docs/RELEASE_PROCESS.md) |
| 版本更新日志 | 各版本算法升级、UI 优化与打包瘦身记录 | [CHANGELOG.md](./CHANGELOG.md) |
| 开发者扩展指南 | 扩展新重建器与导出器 | [docs/DEVELOPER_EXTENSION_GUIDE.md](./docs/DEVELOPER_EXTENSION_GUIDE.md) |
| 参与贡献 | 分支、提交规范与测试要求 | [CONTRIBUTING.md](./CONTRIBUTING.md) |

## 赞助支持

如果这个工具有用，欢迎赞助支持作者持续维护。**完全自愿，不影响任何功能。**

[查看赞助鸣谢名单](./docs/SPONSORS.md)

<p align="center">
  <img src="./docs/images/alipay_qr.png" width="150" alt="支付宝扫码赞助">
</p>
<p align="center"><b>支付宝扫码赞助</b> ｜ <a href="https://ifdian.net/order/create?user_id=3db8e630e6dc11f1b37452540025c377">爱发电赞助</a> ｜ <a href="https://ifdian.net/a/zhangly1403">创作者主页</a></p>

- **问题反馈**：[zhangly1403@qq.com](mailto:zhangly1403@qq.com) ｜ [GitHub Issues](https://github.com/zly258/mesh2step/issues)
- **启动提示规则**：首次启动显示赞助提示，之后每 7 天最多一次；勾选「不再显示赞助提示」仅关闭赞助提示，更新提示仍会正常显示；可在「关于」窗口中重新开启或手动检查更新；仅请求 GitHub Release API，无遥测。

## 开源许可证

本项目基于 [GNU General Public License v3.0 (GPL-3.0)](./LICENSE) 协议开源。

Copyright (c) 2026 zhangly1403 · [zhangly1403@qq.com](mailto:zhangly1403@qq.com)
