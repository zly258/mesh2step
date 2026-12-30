<h1 align="center">Mesh2STEP</h1>

<p align="center"><b>让 STL、OBJ、FBX 不再只是三角面：将网格逆向重建为可在 CAD 中复用的 STEP B-Rep。</b></p>
<p align="center">免费开源 · 全程离线 · 机械零件与工业装配 · Windows 桌面与命令行</p>

<p align="center"><a href="./README.md">简体中文</a> · <a href="./README.en.md">English</a> · <a href="./docs/VALIDATION_REPORT.md"><b>真实模型测试报告</b></a></p>

<p align="center">
  <a href="https://github.com/zly258/mesh2step/releases/latest"><img src="https://img.shields.io/badge/Download-Windows%20x64-176c82?style=for-the-badge&logo=windows" alt="下载 Windows 便携版"></a>
  <a href="https://github.com/zly258/mesh2step/releases/latest"><img src="https://img.shields.io/github/v/release/zly258/mesh2step?style=for-the-badge&color=326476&label=Release" alt="最新版本"></a>
  <a href="./LICENSE"><img src="https://img.shields.io/badge/License-GPL--3.0-60717f?style=for-the-badge" alt="GPL-3.0 开源许可证"></a>
</p>

<p align="center"><a href="./docs/VALIDATION_REPORT.md#phase-31"><img src="./docs/images/mesh2step-social-preview-zh.png" width="820" alt="Mesh2STEP 实测模型海报：真实源网格与独立 STEP 回读"></a></p>
<p align="center"><b>真实转换展示：实测工业零件、高密度曲面及多体装配。</b></p>

拿到扫描网格、设备模型或历史 STL，却无法在 CAD 中方便地继续设计？Mesh2STEP 基于 Open CASCADE (OCP) 识别几何、重建曲面与实体，并独立读取导出的 STEP 检查实际结果，而不是简单地逐三角形导出。

**STL · OBJ · PLY · OFF · GLB/GLTF · 3MF · FBX → STEP（AP214 / AP203 / AP242）**

## 为什么值得试用

- **机械逆向**：恢复解析面、机械特征、复杂曲面及多体几何，减少网格碎片，便于 CAD 后续使用。
- **大型与多体模型**：利用实际闭合组件、FBX 对象层级与实例位置，尽可能逐件重建，减少复杂整体误判。
- **曲面优先**：解析面、实测原源支持的 NURBS 曲面、最后参考面片分级处理；不把参考级模型称为成功。
- **可检查的结果**：三维预览、剖切、偏差热力图、自由边和独立 STEP 质检报告。
- **离线、免费、支持批量**：无需上传模型或订阅，支持并发隔离、目录转换、超时与取消。

## 真实转换效果

**[完整实测报告：来源、真实对比、失败记录与复现方法 →](./docs/VALIDATION_REPORT.md)**

| 代表性真实工程源 | 原始三角面 → STEP 面 | 独立验收 |
|---|---:|---|
| [NIST 复杂加工件](./docs/VALIDATION_REPORT.md#phase-31) | 62,738 → 344 | B · 闭合实体、零参考片 |
| NIST 扫描仪装配 | 116,742 → 98 | B · 5/5 实体 |
| FESTO 原始装配实例（4 个原型） | 36,924 → 444 | B · 12/12 实体 |
| [FESTO 阀体组](./docs/VALIDATION_REPORT.md#phase-30) | 10,246 → 204（示例） | 固定七件 B，另有第八件 C（见报告） |
| HVAC 三件大型装配 | 670,830 → 2,225 | C · 参考级，未完全恢复 |

<p align="center"><a href="./docs/VALIDATION_REPORT.md#phase-27"><img src="./docs/validation/images/phase27_festo_body04.jpg" width="820" alt="FESTO 工业阀体：真实网格、STEP 与曲面分布"></a></p>
<p align="center">FESTO 工业阀体：10,786 个源三角面 → 201 个 CAD 面，137 个曲面（绿色）。</p>

<p align="center"><a href="./docs/VALIDATION_REPORT.md"><img src="./docs/validation/images/nist_scanner_stl_recovered_0046.jpg" width="820" alt="NIST 扫描仪多体装配，真实网格和实际 STEP 回读"></a></p>
<p align="center">多体装配：逐组件核验闭合性、位置与实际几何。</p>

报告涵盖公开工程 CAD 派生网格、原始工业机器人 STL、FBX 和大型模型。**A/B** 通过规定验收；**C/F 不计逆向成功**。双向采样偏差并非全表面误差上限。报告记录 main 开发与回归结果，已发布 Windows 下载包可能尚未包含最新算法。

**[最新固定 20 件真实验收汇总](./docs/VALIDATION_REPORT.md#final-verification)：** 7 A、11 B、2 C，406 测试通过。仅为这一固定回归集，非通用成功率。

### 失败、参考级结果与适用边界

不是每个网格都能恢复为可用 CAD 实体。以下是公开测试报告中的实测非成功案例，与成功结果同样保留。

| 真实测试源 | 实测结果 | 原因或限制 |
|---|---|---|
| [Yaskawa GP8 腕部](./docs/VALIDATION_REPORT.md#phase-30)（636 三角面） | C · 415 CAD 面 | 405 个真实源参考三角片；网格采样不足，不能判定为完整曲面逆向 |
| [ABB IRB6640 Link 3](./docs/VALIDATION_REPORT.md)（46,175 三角面） | F · 历史压力测试约 180 秒 | 未得到可独立验收的 STEP；[仅源网格图](./docs/validation/images/abb_irb6640_link_3.jpg) |
| [GP50 Link 1](./docs/VALIDATION_REPORT.md#phase-28)（14,614 三角面） | C · 11 个参考壳，0 实体 | 真实源壳包含、相交及方向语义不明确，不能凭外形猜测材料实体 |

NIST 复杂加工件的早期测试曾为 F（0 实体、5,826 自由边），后经真实源曲面重证与独立验收提升为 B；[保留历史失败](./docs/VALIDATION_REPORT.md#phase-29) / [实际改进结果](./docs/VALIDATION_REPORT.md#phase-31)。历史记录不因后续成功而删除。

几何缺失、低密度网格、扫描噪声、自相交与复杂装配都会影响结果。**C 是参考几何，不是可制造实体；F 是未通过验收。** 大型处理可能触发资源或时间保护。建议在 CAD 中复核尺寸、孔、内腔、圆角与拓扑后再投入工程使用；不要把代表性案例当作统一成功率。

## 三步开始使用

1. [下载 Windows 便携版](https://github.com/zly258/mesh2step/releases/latest)（Windows 10/11 x64）。
2. 解压 `.7z`，运行 `Mesh2STEP.exe`。
3. 打开网格 → 重建 → 检查实体与偏差 → 导出 STEP。

**没有自己的模型？** 下载 [复杂机械样例（STL + STEP）](https://raw.githubusercontent.com/zly258/mesh2step/main/docs/showcase/complex/mechanical-samples.zip) 或 [111 实体管架样例](https://raw.githubusercontent.com/zly258/mesh2step/main/docs/showcase/complex/piping-rack-sample.zip)，先在本地体验；[更多工程化样例](./docs/showcase/complex/README.md)。

> Mesh2STEP 恢复的是 B-Rep 几何，不恢复原始 CAD 特征历史、驱动参数和约束。精度与闭合性取决于原始网格及几何复杂度。

## 源码运行与其他下载渠道

```bash
conda create -n mesh2step python=3.12 -y
conda activate mesh2step
pip install -r requirements.txt

python -m mesh2step ui                              # 启动桌面工作台
python -m mesh2step convert input.stl output.stp    # 单文件转换
python -m mesh2step batch ./stl_dir -o ./stp_out       # 文件夹批量转换
```

**环境要求**：Python 3.10–3.12；核心依赖 `cadquery-ocp`、`trimesh`、`numpy`、`scipy`，GUI 需要 `PySide6` 和 `vtk`。上述新版展示案例实测使用 OCP 8；[兼容性说明](./docs/showcase/README.md)。

**下载渠道**：[GitHub Releases](https://github.com/zly258/mesh2step/releases/latest)（主）｜ [百度网盘（提取码 `dnwm`）](https://pan.baidu.com/s/1iJSH0z4QNAA484NPdoNZqA?pwd=dnwm) ｜ [Gitee 镜像](https://gitee.com/zhangly258/mesh2step)

## 核心亮点

| 能力 | 工程价值 |
|---|---|
| 精确解析基元拟合与全局规整 | 识别平面、圆柱、圆锥、球面、圆环及直纹/旋转/拉伸/扫掠特征，轴线正交/共轴/等半径全局规整（带 RMS 回滚保护）。 |
| 复杂工业特征重建 | 相交柱面解析布尔重建（三通/斜交相贯线）、空间螺旋/弯管 `MakePipeShell` 扫掠、装配体实例去重（保持真实源实例位置）。 |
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
| 模型测试 | 模型测试矩阵、指标定义、复现命令与验收门禁 | [docs/MODEL_TESTING.md](./docs/MODEL_TESTING.md) |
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
