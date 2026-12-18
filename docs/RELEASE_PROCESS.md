# Mesh2STEP 发布规范（Release 附件治理）

> 适用范围：Mesh2STEP **全部历史版本与未来版本**的 GitHub Release。
> 核心规则：**每个 Release 只允许存在一个附件 —— 打包 EXE 的 `.7z` 压缩包。**

## 1. 核心规则

| 项目 | 规定 |
|---|---|
| 附件数量 | 恰好 **1** 个 |
| 附件文件名 | `Mesh2STEP_v<version>_win64.7z`（例：`Mesh2STEP_v3.8.0_win64.7z`） |
| 附件内容 | `dist\Mesh2STEP\` 全量内容：免安装 `Mesh2STEP.exe` + `README.md` / `CHANGELOG.md` / `LICENSE` |
| 禁止附件 | `changes.zip`、`source.zip`、`SHA256SUMS.txt`、独立 `.exe`、补丁包、源码压缩包等一切冗余文件 |
| 校验值 | SHA256 以**文本**形式写入 Release 说明 / 发布记录，不单独作为附件上传 |

**为什么这样规定**

1. 终端用户只需要一个「下载 → 解压 → 双击运行」的免安装包，多余附件只会增加误下载与维护成本；
2. 源码由 GitHub 自动提供的 Source code (zip/tar.gz) 覆盖，无需再重复上传 `source.zip`；
3. 变更包 / 交付包属于内部协作产物（Gemini 交付、diff 包等），不应混入面向最终用户的下载区。

## 2. 标准流程

### 2.1 打包（生成唯一附件）

```powershell
# 完整清理打包：产出 dist\Mesh2STEP\Mesh2STEP.exe 与 dist\Mesh2STEP_v3.8.0_win64.7z
.\package.ps1

# 日常增量打包（复用 PyInstaller 缓存 + 快速压缩）
.\package.ps1 -Fast
```

> 打包环境要求：解释器需带 `setuptools` **发行元数据**（PyInstaller 的 `hook-setuptools.py` 依赖它）。
> 精简过的 conda 环境若报 `TypeError: '<' not supported between instances of 'NoneType' and 'tuple'`，
> 执行 `$PythonExe -m pip install setuptools` 即可；`package.ps1` 也会自动尝试本地回退目录 `.tmp\pylibs`。

### 2.2 发布（一条命令完成「上传 + 清理 + 复核」）

```powershell
# 发布已构建好的版本：上传 7z、删除历史多余附件、复核附件数
.\release.ps1 -Version 3.8.0

# 版本尚未打 tag 时：在当前 HEAD 打 tag 并推送后发布
.\release.ps1 -Version 3.7.0 -CreateTag

# 历史版本发布：tag 指向指定提交，且不抢占 GitHub 的 “Latest” 标记
.\release.ps1 -Version 3.7.0 -ArchivePath dist\Mesh2STEP_v3.7.0_win64.7z -CreateTag -TagCommit c45fbf2 -NotLatest

# 只预览计划动作，不改动远端
.\release.ps1 -Version 3.8.0 -DryRun
```

### 2.3 手工等价操作（gh CLI）

```powershell
# 1) 上传唯一附件
gh release upload v3.8.0 dist\Mesh2STEP_v3.8.0_win64.7z --clobber

# 2) 列出当前附件，删除除 .7z 以外的所有附件
gh release view v3.8.0 --json assets --jq '.assets[].name'
gh release delete-asset v3.8.0 <多余附件名> --yes

# 3) 复核：输出必须恰好 1 行且为 .7z
gh release view v3.8.0 --json assets --jq '.assets[].name'
```

## 3. 历史 Release 整改台账

| Release | 整改前附件 | 整改后附件（唯一） | 状态 |
|---|---|---|---|
| `v3.6.0` | —（历史版本此前未发布 Windows 包） | `Mesh2STEP_v3.6.0_win64.7z` | ✅ 已按规范补齐 |
| `v3.7.0` | —（历史版本此前未发布 Windows 包） | `Mesh2STEP_v3.7.0_win64.7z` | ✅ 已按规范补齐 |
| `v3.8.0` | `mesh2step_v3.8.0_changes.zip`、`mesh2step_v3.8.0_source.zip`、`SHA256SUMS.txt` | `Mesh2STEP_v3.8.0_win64.7z` | ✅ 已清理冗余附件 |

整改方式：逐个版本用对应 tag 的源码重新打包（保证二进制与 tag 指向的提交一致），
再按 §2.2 发布并复核附件数。

## 4. `release.ps1` 行为约定

| 步骤 | 行为 | 失败处理 |
|---|---|---|
| 1 | 校验 `.7z` 存在、命名合规，计算 SHA256 | 直接抛错终止 |
| 2 | 确认远端 tag `v<version>` 存在；`-CreateTag` 时打 tag（`-TagCommit` 指定提交，缺省 HEAD）并推送 | tag 缺失且未加 `-CreateTag` 时终止并提示 |
| 3 | Release 不存在则创建、存在则更新（标题 `Mesh2STEP v<version>`，说明含用法与 SHA256） | 终止 |
| 4 | 上传 `.7z`（`--clobber` 覆盖同名附件；同名且大小一致时跳过重复上传） | 终止 |
| 5 | 删除该 Release 上**除 `.7z` 外**的全部附件（`-KeepExtraAssets` 可临时豁免，仅供调试） | 单个删除失败即终止 |
| 6 | 复核附件列表：数量必须为 1 且为该 `.7z`，否则判定发布失败 | 抛错终止 |

标记策略：新版本发布用 `-MakeLatest` 显式标记为 GitHub “Latest”；历史版本补发布必须带 `-NotLatest`
（创建时 `--latest=false`），避免旧版本抢占 `releases/latest` 徽章。

## 5. 发布完成标准（DoD 自检清单）

- [ ] `.\package.ps1` 成功，`dist\Mesh2STEP_v<version>_win64.7z` 存在且体积合理（约 90–100 MB）
- [ ] `dist\Mesh2STEP\Mesh2STEP.exe` 冒烟启动无异常
- [ ] tag `v<version>` 已推送，指向本次发布提交
- [ ] Release 标题为 `Mesh2STEP v<version>`，说明含使用说明与 SHA256
- [ ] `gh release view v<version> --json assets --jq '.assets[].name'` 输出**恰好 1 行**且为 `.7z`
- [ ] Release 正文已同步更新版本说明（对应 `CHANGELOG.md` 条目）

## 6. 例外与边界

- GitHub 自动生成的 Source code (zip / tar.gz) 属平台行为，不受本规范约束，也无法删除；
- 临时调试附件只允许在 **draft** 阶段上传，正式发布前必须清空；
- 若未来确需第二个附件（如独立校验文件），必须先修订本规范再执行，不得临时破例。
