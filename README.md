<h1 align="center">Mesh2STEP</h1>

<p align="center">面向工程制造与三维逆向的离线三角网格（STL / OBJ / PLY / OFF / GLB / GLTF / 3MF / FBX）转可编辑 STEP AP214 (<code>.stp</code>) 桌面工作台与几何引擎。</p>

<p align="center">
  <a href="https://github.com/zly258/mesh2step/releases/latest"><img src="https://img.shields.io/github/v/release/zly258/mesh2step?style=flat-square&color=F59E0B&label=Release" alt="Latest Release"></a>
  <img src="https://img.shields.io/badge/Python-3.10%20--%203.12-3776AB?style=flat-square" alt="Python 3.10-3.12">
  <img src="https://img.shields.io/badge/OCCT-cadquery--ocp%207.x%20%7C%208.x-3776AB?style=flat-square" alt="OpenCASCADE">
  <img src="https://img.shields.io/badge/GUI-PySide6%20%2B%20VTK%20GPU-4F46E5?style=flat-square" alt="PySide6 + VTK">
  <img src="https://img.shields.io/badge/Platform-Windows%2010%2F11%20x64-4B5563?style=flat-square" alt="Windows 10/11 x64">
  <a href="./LICENSE"><img src="https://img.shields.io/badge/License-GPL--3.0-22C55E?style=flat-square" alt="License: GPL-3.0"></a>
</p>

**Mesh2STEP** 是一款完全离线的三维网格逆向 CAD 实体重建工具，基于 **OpenCASCADE (OCP)** 精确解析 B-Rep 内核与 **VTK** 硬件加速三维视口构建。可将三角网格（`STL / OBJ / PLY / OFF / GLB / GLTF / 3MF / FBX`）一键逆向重建为可在 SolidWorks、Inventor、AutoCAD、UG/NX、Creo、CATIA、FreeCAD 中直接编辑测量的 **STEP AP214 (`.stp`)** 参数化实体模型，既支持高精度工业机械零件与大型钢结构装配体，也内置多片双三次 **NURBS** 自由曲面兜底，兼容人物、动物、雕像等非机械有机曲面模型。

## 核心亮点

| 亮点能力 | 工程价值 |
|---|---|
| 精确解析基元拟合与全局规整 | 自动识别平面、圆柱、圆锥、球面、圆环及直纹/旋转/拉伸/扫掠特征，结合轴线正交/共轴/等半径全局规整（带 RMS 回滚保护），在 126 个真实工业件基准上达成 **100% 有效 B-Rep** 与 **0.0329 mm** 平均偏差。 |
| 复杂工业特征专项重建 | 内置相交柱面（三通/斜交管相贯线）解析布尔重建、空间螺旋/弯管 `BRepOffsetAPI_MakePipeShell` 扫掠、以及多体装配体预构建网格级实例去重（265 构件装配体复用率 69.1%，闭合实体率 97.4%）。 |
| 有机/自由曲面多片 NURBS 兜底 | 针对人物、动物、雕像、人体工学壳体等无尖锐棱边曲面，通过法向一致 6D 紧凑分片 + 共享 $C^2$ 3D B-Spline 缝合边 + 边界加权 MLS 双三次 NURBS 拟合，将数千三角面压缩为数十张光滑曲面并缝合为闭合实体。 |
| 独立沙箱进程防崩溃隔离 | OCCT C++ 内核运算在独立子进程中执行，遇到畸形/自交网格触发原生异常时主界面零闪退，自动切换安全兜底策略，并支持超时控制与随时取消。 |
| 极简原生桌面工作台 | 采用系统默认原生 Qt 样式（零 QSS 覆盖），配备精简工具栏、紧凑右侧参数与属性面板、左下角进度状态栏、硬件 VTK 3D 视口、实时剖切、STEP 叠加偏差热力图与自由边红线高亮、以及自包含 HTML 质检报告导出。 |
| GUI 并发批量自动转换 | 支持「输入目录 → 输出目录」一键选择、路径粘贴与文件夹拖拽，支持递归扫描保持目录结构、跳过已存在 `.stp` 断点续转、1–4 进程并发隔离转换，并自动生成 `batch_report.json`。 |
| 轻量单目录 Windows 打包 | 按需精简 VTK 模块白名单与依赖裁剪，提供 `package.ps1` 一键生成免安装 `Mesh2STEP.exe` 与 `.7z` 分发包，支持 `-Fast` 增量秒级二次打包。 |

## 系统架构

```text
┌────────────────────────────────────────────────────────────────────────────┐
│                   Mesh2STEP Desktop & CLI (Python 3.10-3.12)               │
│      PySide6 Native GUI + VTK GPU Viewport  |  CLI (`python -m mesh2step`) │
└────────────────────────────────────┬───────────────────────────────────────┘
                                     │ Subprocess Isolation (safe_worker.py)
                                     ▼
┌────────────────────────────────────────────────────────────────────────────┐
│                          Pipeline & Session Layer                          │
│  ┌──────────────────────┐   ┌──────────────────────┐   ┌────────────────┐  │
│  │ io/                  │   │ geometry/            │   │ export/        │  │
│  │ mesh_loader (trimesh)│──▶│ segmentation (RAG)   │   │ xde_step_writer│  │
│  │ step_loader & edges  │   │ fitting & regularize │   │ compare_report │  │
│  └──────────────────────┘   └──────────┬───────────┘   └───────▲────────┘  │
└────────────────────────────────────────┼───────────────────────┼───────────┘
                                         │                       │
                                         ▼                       │
┌────────────────────────────────────────────────────────────────────────────┐
│                   OpenCASCADE B-Rep Reconstructors Layer                   │
│  ┌─────────────┐ ┌──────────────┐ ┌─────────────┐ ┌─────────────────────┐  │
│  │ analytic    │ │ intersecting │ │ helical_pipe│ │ organic_surface     │  │
│  │ primitives  │ │ cylinders    │ │ & revolved  │ │ (Multi-Patch NURBS) │  │
│  └──────┬──────┘ └──────┬───────┘ └──────┬──────┘ └──────────┬──────────┘  │
│         └───────────────┴────────────────┴───────────────────┘             │
│                                     ▼                                      │
│           mesh_instancer (Assembly Reuse) ──▶ solid_assembler (Sewing)     │
└────────────────────────────────────────────────────────────────────────────┘
```

## 快速安装

### 环境要求

| 配置项 | 支持版本 | 说明 |
|---|---|---|
| 操作系统 | Windows 10 / 11 x64（亦支持 Linux / macOS） | 桌面打包脚本面向 Windows 64 位 |
| Python | 3.10 – 3.12 | 推荐使用 Conda 独立环境 |
| 核心依赖 | `cadquery-ocp`、`PySide6`、`vtk`、`trimesh`、`numpy`、`scipy` | 完全离线运行，无需联网 |

### 源码运行

```bash
# 1. 创建并激活环境（示例）
conda create -n mesh2step python=3.12 -y
conda activate mesh2step

# 2. 安装依赖
pip install -r requirements.txt

# 3. 启动桌面工作台
python -m mesh2step

# 4. 命令行单文件转换
python -m mesh2step convert input.stl output.stp

# 5. 命令行文件夹批量转换
python -m mesh2step batch ./stl_dir ./stp_out
```

## 打包发布（Windows）

项目内置 `package.ps1` 一键打包脚本（基于精简版 `packaging/mesh2step.spec`）：

```powershell
# 完整清理打包，生成 dist\Mesh2STEP\Mesh2STEP.exe 与 dist\Mesh2STEP_v4.0.0_win64.7z
.\package.ps1

# 日常改代码快速增量打包（复用 PyInstaller 缓存 + 快速 7z 压缩）
.\package.ps1 -Fast
```

### 发布规范（Release 附件治理）

**每个 GitHub Release 只允许存在一个附件 —— 打包 EXE 的 `.7z`**（命名 `Mesh2STEP_v<version>_win64.7z`）。
`changes.zip`、`source.zip`、`SHA256SUMS.txt` 等冗余附件一律不再上传，SHA256 改为写入 Release 说明文本。

```powershell
# 一键发布：上传 7z → 删除历史多余附件 → 复核附件数必须为 1
.\release.ps1 -Version 4.0.0

# 版本尚未打 tag 时，在当前 HEAD 打 tag 并推送后发布
.\release.ps1 -Version 3.7.0 -CreateTag
```

完整规范、历史 Release 整改台账与发布自检清单见 [docs/RELEASE_PROCESS.md](./docs/RELEASE_PROCESS.md)。

## 文档导航

| 主题 | 内容说明 | 文档链接 |
|---|---|---|
| 版本更新日志 | 各版本算法升级、UI 优化与打包瘦身记录 | [CHANGELOG.md](./CHANGELOG.md) |
| 算法原理文档 | 全管线数学原理、数据结构、降级回退与 v3.10 性能/并行架构 | [docs/ALGORITHMS.md](./docs/ALGORITHMS.md) |
| 模型测试文档 | 48 模型测试矩阵、指标定义、复现命令与验收门禁 | [docs/MODEL_TESTING.md](./docs/MODEL_TESTING.md) |
| 48 模型基准报告 | 逐模型解析率、BRep 偏差、耗时与根因修复记录 | [docs/benchmarks.md](./docs/benchmarks.md) |
| 发布规范 | Release 附件治理（只保留打包 EXE 的 7z）与发布自检清单 | [docs/RELEASE_PROCESS.md](./docs/RELEASE_PROCESS.md) |
| 开源许可证 | GNU General Public License v3.0 完整协议文本 | [LICENSE](./LICENSE) |
| 项目依赖清单 | Python 运行时依赖说明 | [requirements.txt](./requirements.txt) |
| PyInstaller 精简配置 | Windows 独立可执行文件按需裁剪配置 | [packaging/mesh2step.spec](./packaging/mesh2step.spec) |

## 参与贡献

欢迎提交 Issue 与 Pull Request。请从 `main` 分支切出特性或修复分支，遵循 [Conventional Commits](https://www.conventionalcommits.org/zh-hans/) 提交规范，保持单次提交职责单一，且不提交构建产物（`build/`、`dist/`）或本机绝对路径。

## 社区与支持

- **项目仓库**：[GitHub](https://github.com/zly258/mesh2step) | [Gitee 镜像](https://gitee.com/zhangly258/mesh2step)
- **问题反馈与需求建议**：[GitHub Issues](https://github.com/zly258/mesh2step/issues)
- **版本下载**：[GitHub Releases](https://github.com/zly258/mesh2step/releases)
- **作者更多开源项目**：[SteelStructureSuite（参数化钢结构 CAD 套件）](https://github.com/zly258/SteelStructureSuite)
- **赞助作者**：[爱发电创作者主页](https://ifdian.net/a/zhangly1403) | [直达支持页](https://ifdian.net/order/create?user_id=3db8e630e6dc11f1b37452540025c377)

## 启动提示、更新与赞助

- **下载渠道**：[GitHub Releases](https://github.com/zly258/mesh2step/releases)（主）｜ [Gitee 镜像](https://gitee.com/zhangly1403/mesh2step) ｜ [百度网盘（提取码 dnwm）](https://pan.baidu.com/s/{1iJSH0z4QNAA484NPdoNZqA}?pwd=dnwm)
- **问题反馈**：[zhangly1403@qq.com](mailto:zhangly1403@qq.com)
- **赞助支持**：支付宝扫码赞助（程序内「关于」窗口展示二维码）｜ [爱发电](https://ifdian.net/order/create?user_id=3db8e630e6dc11f1b37452540025c377)
- **启动提示规则**：首次启动显示赞助提示，之后每 7 天最多一次；勾选「不再显示赞助提示」仅关闭赞助提示，更新提示仍会正常显示；可在「关于」窗口中重新开启自动提示，或点击「立即检查更新」手动检查；断网/超时静默跳过，仅请求 GitHub Release API，无遥测。

## 开源许可证

本项目基于 [GNU General Public License v3.0 (GPL-3.0)](./LICENSE) 协议开源。

Copyright (c) 2026 zhangly1403 · [zhangly1403@qq.com](mailto:zhangly1403@qq.com)
