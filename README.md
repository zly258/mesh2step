<h1 align="center">Mesh2STEP</h1>

<p align="center">面向工程制造与三维逆向的离线三角网格（STL / OBJ / PLY / OFF / GLB / GLTF / 3MF / FBX）转可编辑 STEP AP214 (<code>.stp</code>) 桌面工作台与几何引擎。</p>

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

**Mesh2STEP** 是一款完全离线的三维网格逆向 CAD 实体重建工具，基于 **OpenCASCADE (OCP)** 精确 B-Rep 内核与 **VTK** 硬件加速视口。可将三角网格一键重建为可在 SolidWorks、Inventor、AutoCAD、UG/NX、Creo、CATIA、FreeCAD 中直接编辑测量的 **STEP AP214 (`.stp`)** 参数化实体，覆盖工业机械零件、大型装配体与人物/雕像等有机自由曲面。

## 核心亮点

| 能力 | 工程价值 |
|---|---|
| 精确解析基元拟合与全局规整 | 识别平面、圆柱、圆锥、球面、圆环及直纹/旋转/拉伸/扫掠特征，轴线正交/共轴/等半径全局规整（带 RMS 回滚保护）。 |
| 复杂工业特征重建 | 相交柱面解析布尔重建（三通/斜交相贯线）、空间螺旋/弯管 `MakePipeShell` 扫掠、装配体实例去重（265 构件复用率 69.1%）。 |
| 有机曲面多片 NURBS 兜底 | 法向一致 6D 分片 + 共享 C² 缝合边 + 边界加权 MLS 双三次 NURBS 拟合，将数千三角面压缩为数十张光滑曲面并缝合为闭合实体。 |
| 独立沙箱进程隔离 | OCCT 运算在子进程执行，畸形/自交网格触发原生异常时主界面零闪退，支持超时控制与随时取消。 |
| 原生桌面工作台 | 系统原生 Qt 控件，VTK 3D 视口、实时剖切、STEP 偏差热力图、自由边高亮与自包含 HTML 质检报告。 |
| 并发批量转换 | 输入/输出目录一键选择、递归扫描、断点续转、1–4 进程并发隔离，自动生成 `batch_report.json`。 |
| 轻量 Windows 打包 | 精简 VTK 模块与依赖裁剪，`package.ps1` 一键生成免安装 `Mesh2STEP.exe` 与 `.7z` 分发包。 |

## 系统架构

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

## 快速安装

**方式一：Windows 便携包（推荐）**

从 [GitHub Releases](https://github.com/zly258/mesh2step/releases/latest) 下载 `Mesh2STEP_v<版本>_win64.7z`，解压后运行 `Mesh2STEP.exe`，无需安装 Python。

**方式二：源码运行**

```bash
conda create -n mesh2step python=3.12 -y
conda activate mesh2step
pip install -r requirements.txt

python -m mesh2step                                 # 启动桌面工作台
python -m mesh2step convert input.stl output.stp    # 单文件转换
python -m mesh2step batch ./stl_dir ./stp_out       # 文件夹批量转换
```

**环境要求**：Python 3.10–3.12；核心依赖 `cadquery-ocp`、`PySide6`、`vtk`、`trimesh`、`numpy`、`scipy`（完全离线运行）。

**下载渠道**：[GitHub Releases](https://github.com/zly258/mesh2step/releases/latest)（主）｜ [百度网盘（提取码 `dnwm`）](https://pan.baidu.com/s/1iJSH0z4QNAA484NPdoNZqA?pwd=dnwm) ｜ [Gitee 镜像](https://gitee.com/zhangly1403/mesh2step)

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

<p align="center">
  <img src="./docs/images/alipay_qr.png" width="150" alt="支付宝扫码赞助">
</p>
<p align="center"><b>支付宝扫码赞助</b> ｜ <a href="https://ifdian.net/order/create?user_id=3db8e630e6dc11f1b37452540025c377">爱发电赞助</a> ｜ <a href="https://ifdian.net/a/zhangly1403">创作者主页</a></p>

- **问题反馈**：[zhangly1403@qq.com](mailto:zhangly1403@qq.com) ｜ [GitHub Issues](https://github.com/zly258/mesh2step/issues)
- **启动提示规则**：首次启动显示赞助提示，之后每 7 天最多一次；勾选「不再显示赞助提示」仅关闭赞助提示，更新提示仍会正常显示；可在「关于」窗口中重新开启或手动检查更新；仅请求 GitHub Release API，无遥测。

## 开源许可证

本项目基于 [GNU General Public License v3.0 (GPL-3.0)](./LICENSE) 协议开源。

Copyright (c) 2026 zhangly1403 · [zhangly1403@qq.com](mailto:zhangly1403@qq.com)
