# 音轨锯 · Premiere Pro 预览版（pr-preview）

本目录是 **PR 适配的覆盖层源码**，与 v4.17.4 完整包合并后封为 v4.20.2 完整包。
达芬奇版功能不变（分离提速对达芬奇同样生效），PR 面板为新增能力。

## 目录结构（与本目录一致）

```
<分发包根>\
  StemSaw.py / host_base.py / host_resolve.py / host_premiere.py / flow_premiere.py
  audio_processor.py / *_engine.py / vocal_post.py / ...
  models\                ← 大件模型（不在本目录，取自 v4.17.4 完整包）
  runtime\python.exe     ← 包内 Python 运行时（取自 v4.17.4 完整包）
  tools\ffmpeg\          ← ffmpeg/ffprobe（取自 v4.17.4 完整包）
  panel\                 ← CEP 面板（新增）
  install_panel.bat      ← 安装 PR 面板（写注册表调试模式 + pkgpath.txt）
  卸载面板.bat           ← 卸载 PR 面板（恢复注册表原值）
  setup.bat              ← 安装引导（达芬奇流程；有 panel\ 时顺带装 PR 面板）
  setup_portable.ps1     ← 达芬奇安装逻辑（v4.17.4 原样）
  playerdebugmode_backup.txt  ← 首次安装自动生成
```

## 组装预览包（在开发机上）

1. 取 v4.17.4 完整包并解压到目标目录（例如 `D:\StemSaw_pr-preview`）。
2. 把本目录 `pr-preview\` 里的 `panel\`、`src\*.py`（覆盖根目录同名 `.py`）、
   `install_panel.bat`、`卸载面板.bat`、`setup.bat` 覆盖/复制到该目录根。
3. 运行 `setup.bat`：先装达芬奇（原流程），再自动装 PR 面板。
4. 打开 PR：**窗口 → 扩展 → 音轨锯**；达芬奇：**工作区 → 脚本 → 音轨锯**。

> 大件（models / runtime / tools）不随本目录分发，必须从 v4.17.4 完整包带入；
> 面板通过安装目录下的 `pkgpath.txt` 定位它们。

## PR 版 v1 限制（如实告知）

- **不支持**：变速片段、倒放片段、嵌套序列片段（中文提示拒绝）。
- **自动加音轨不可用**（PR 26.5 无公开接口 / QE 不可用）：空轨不足时提示**手动添加空音频轨**后重试。
- 轨道颜色用 PR 的 16 色**标签色**替代（人声=橙、伴奏=青），属功能降级。
- 依赖未签名面板 + 注册表调试模式（首次安装写入 HKCU `CSXS.11/12 PlayerDebugMode=1`，
  原值备份、卸载恢复）；如介意可手动删除注册表值并移除扩展目录。

## 已知环境要求

- Premiere Pro **24–26.x**：26.x 完整实测（26.5.2）；24/25（如 25.6.3）已实测人声分离回插、未做完整回归，回插后请核对轨道位置与颜色；其它版本面板明确报错停手。
- 达芬奇需 Studio 版 + 外部脚本=本地（与 v4.17.4 相同）。
- Windows 10/11 64 位；磁盘预留与原版一致。
