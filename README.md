# 🎵 StemSaw · 分轨锯

## 源代码仓库说明

本仓库只包含源代码、配置和模型下载脚本，不包含体积较大的便携 Python 运行时、ffmpeg 和 AI 模型文件。

下载源码后，在项目目录执行：

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
.\get_models.ps1
```

模型文件会下载到 `models/`，并校验文件大小与 SHA256。首次使用时需要联网。

**DaVinci Resolve Studio 18/19/20 专用插件** · by viola

一键将音频中的每种乐器分离为独立轨道——无需专业音频工程知识。

---

## ✨ 功能特性

| 功能 | 说明 |
|------|------|
| 🔍 **AI 乐器分离** | 双引擎：**SCNet**（ONNX，2024 架构，默认）/ Demucs（兜底） |
| ⚡ **四种模式** | **人声分离**（BS-RoFormer，人声 + 伴奏 2 轨）/ **影视三轨**（TIGER-DnR，对白/音乐/音效）/ **乐器分离**（SCNet 4 声部，内置「快速」「品质」两档，标题后行内小圆点切换） |
| 🎚 **自动轨道分配** | 每种乐器独立音轨，自动避开已占用轨道 |
| 🎨 **统一颜色标记** | 每种乐器固定颜色，一眼识别（人声始终橙色） |
| 🖱 **智能片段选择** | 多片段重叠时弹出可滚动选择窗口，支持双击和滚轮 |
| 💬 **处理中提示** | 处理过程中显示进度弹窗，完成后自动消失 |
| 🧹 **自动清理** | 临时文件自动清理，不占用磁盘空间 |

---

## 🎸 支持的乐器

| 乐器 | 轨道颜色 | 说明 |
|------|---------|------|
| 🥁 打击乐 | Blue | 鼓组、镲片等 |
| 🎸 贝斯 | Yellow | 低音吉他、合成贝斯 |
| 🎤 人声 | Orange | 主唱、和声 |
| 🎸 吉他 | Purple | 木吉他、电吉他 |
| 🎹 钢琴 | Pink | 原声/电子钢琴 |
| 🎻 小提琴 | Brown | 小提琴独奏 |
| 🎻 弦乐 | Lavender | 弦乐组 |
| 🎺 管乐 | Mint | 铜管/木管 |
| 🎻 大提琴 | Cream | 大提琴独奏 |

---

## 📋 系统要求

| 组件 | 最低要求 | 推荐配置 |
|------|---------|---------|
| **DaVinci Resolve** | Studio 18+ | Studio 19/20 |
| **操作系统** | Windows 10/11 (64位) | Windows 11 |
| **Python** | 3.9+ | 3.11+ |
| **内存** | 8 GB RAM | 16 GB+ RAM |
| **GPU** | CPU 可用 | NVIDIA GPU (6GB+ VRAM) |
| **磁盘空间** | 5 GB | 10 GB+ (SSD) |
| **网络** | 首次需下载 AI 模型 (~300MB-1.5GB) | 稳定网络 |

---

## 🚀 安装指南

### 一键安装

1. **解压** `StemSaw_v4.0.zip` 到任意目录（如 `C:\StemSaw`）
2. **双击运行** `setup.bat`
3. 等待安装完成（5-15 分钟，需联网）
3.5 **双击运行** `get_models.ps1` 下载 AI 模型（约 734 MB，人声模式必须；可加 `-Only scnet` 只下小的）
4. **重启** DaVinci Resolve

### 目录结构

```
StemSaw\
├── setup.bat              ← 双击运行安装!
├── setup.ps1              ← 安装逻辑 (PowerShell)
├── StemSaw.py             ← 核心插件
├── audio_processor.py     ← AI 分离引擎
├── launcher.py            ← Resolve 入口（安装时自动复制）
├── requirements.txt       ← Python 依赖
├── config.json            ← 默认配置
├── README.md              ← 本文件
└── demucs_env\            ← Python 虚拟环境 (安装后生成)
```

> 安装完成后，Resolve 脚本目录里会多出一个 `音轨锯_install.txt`，里面记录插件实际所在路径，供启动器快速定位。
> 移动了安装目录时，改这一行即可，不必重装。

---

## 🎬 使用方法

```
1. 在 Resolve 中打开项目
          ↓
2. 将播放头移到要拆解的音频片段上
          ↓
3. 菜单: 工作区 → 脚本 → 音轨锯
          ↓
4. 选择模式: 🎤 人声分离 (人声 + 伴奏) / 🎬 影视三轨 (对白/音乐/音效) / 🎸 乐器分离 (4声部，快速或品质)
          ↓
5. 如有多片段重叠 → 弹出选择窗口（滚动/双击选择）
          ↓
6. 等待处理（弹出进度提示，完成后自动消失）
          ↓
7. ✅ 完成！乐器轨道自动添加到时间线
```

### 快捷键绑定

1. `DaVinci Resolve` → `键盘自定义` → `面板: 工作区`
2. 找到 `脚本` → `StemSaw`
3. 分配快捷键（推荐 `Ctrl+Alt+M`）

---

## 🏗 技术架构

```
┌─────────────────────────────────────────────┐
│           DaVinci Resolve Studio            │
│  ┌───────────────────────────────────────┐  │
│  │          StemSaw.py (主脚本)           │  │
│  │  ┌────────┐  ┌──────────┐  ┌───────┐ │  │
│  │  │ 导出音频│→│ subprocess│→│导入轨道│ │  │
│  │  │(Resolve│  │  调用     │  │(Resolve│ │  │
│  │  │  API)  │  └────┬─────┘  │  API)  │ │  │
│  │  └────────┘       │        └───────┘ │  │
│  └───────────────────┼──────────────────┘  │
└──────────────────────┼─────────────────────┘
                       │
            ┌──────────▼──────────┐
            │  audio_processor.py  │
            │  ┌────────────────┐  │
            │  │    Demucs      │  │
            │  │   (PyTorch)    │  │
            │  │  mdx_extra /   │  │
            │  │  htdemucs_6s   │  │
            │  └────────────────┘  │
            └─────────────────────┘
```

| 文件 | 功能 |
|------|------|
| `StemSaw.py` | 插件主脚本：UI 交互、时间线操作、媒体管理 |
| `audio_processor.py` | 分离引擎：Demucs 模型调用、后处理 |
| `launcher.py` | 轻量启动器：安装到 Resolve 脚本目录，自动定位安装位置 |
| `setup.ps1` | 安装向导：环境检测、依赖安装、插件注册 |

---

## 🔧 配置选项

`config.json` 中可修改默认模式:

```json
{
  "quality": "fast",
  "_comment_quality": "'fast'=4声部(快) 或 'quality'=6声部(高品质)",
  "_comment_howto": "用记事本打开修改，保存后重新运行脚本"
}
```

> `quality` 是模式弹窗的**预选**模式，弹窗打开后仍可临时切换。
> 修改后需要重启 Resolve 或重新运行脚本才会生效。

### 📁 分离结果保存在哪

| 情况 | 保存位置 |
|------|---------|
| 片段引用的是本地音频文件 (wav/mp3/flac…) | 源文件同级的 `乐器拆解\` 文件夹 |
| 片段由时间线渲染导出（临时 WAV） | `%USERPROFILE%\StemSaw\乐器拆解\` |

该目录**不会**被自动清理；只有临时工作目录 (`%TEMP%\StemSaw`) 会被删除。

---

## 📦 分发到其他电脑

1. 在本机运行 `build_package.ps1` 生成 `StemSaw_v4.0.zip`
2. 将 ZIP 复制到目标电脑并解压
3. 运行 `setup.bat` 完成安装

> ⚠ **注意**: 虚拟环境 (`demucs_env/`) 不包含在分发包中。目标电脑运行 setup.bat 会自动创建并安装所有依赖。AI 模型 (~300MB-1.5GB) 在首次运行时自动下载。

---

## ❓ 常见问题

### Q: 提示 "无法连接到 DaVinci Resolve"
**A**: 确保：
1. 在 Resolve 内通过 `工作区 → 脚本` 运行（不是外部双击）
2. 已启用外部脚本: `首选项 → 系统 → 常规 → 允许外部脚本`

### Q: 处理时间很长
**A**:
- NVIDIA GPU: 确认 setup 检测到 CUDA（查看 setup 输出）
- CPU 模式: 3 分钟音频约需 2-5 分钟
- 选择「乐器分离 → 快速」可大幅缩短时间

### Q: 分离效果不理想
**A**:
- 源音频质量越高效果越好（建议 320kbps MP3 或无损）
- 同频段乐器（如多把吉他）难以完全分离
- 尝试切换「乐器分离 → 品质」获得更好结果

### Q: 首次运行下载模型失败
**A**:
- 模型托管在 Hugging Face，可能需要科学上网
- 脚本已配置国内镜像 (`hf-mirror.com`)，通常可直接下载
- 手动下载：访问 huggingface.co/facebookresearch 搜索 demucs 模型

### Q: 提示 "SCNet 引擎未就绪"
**A**: 新引擎需要三样东西，缺一个就会自动回退到 Demucs（音质明显下降）：
1. `scnet_engine.py`（与 `StemSaw.py` 同目录）
2. `demucs_env` 里的 `onnxruntime-directml`：`"demucs_env\Scripts\pip.exe" install onnxruntime-directml -i https://pypi.tuna.tsinghua.edu.cn/simple`

> 想强制只用老引擎（例如要 6 声部含吉他/钢琴）：`--engine demucs`，或把 `demucs_env` 里的 `onnxruntime` 卸掉。

### Q: 为什么现在只有 4 个声部，没有吉他和钢琴
**A**: 新引擎 SCNet 是 4 声部模型（打击乐/贝斯/人声/其他）。这是质量与体积的折中——它 12.9 MB 的效果已经超过原来 6 声部的 Demucs。需要吉他、钢琴单独成轨时，用 `--engine demucs` 走 `htdemucs_6s`。


### Q: 提示 "StemSaw — 未找到安装目录"
**A**: 启动器没定位到 `StemSaw.py` 所在的文件夹。按顺序排查：

1. 确认脚本目录里确实有 `音轨锯.lua`（由 `setup.bat` 生成的 Lua 启动器）：
   `%APPDATA%\Blackmagic Design\DaVinci Resolve\Support\Fusion\Scripts\Utility\`
2. 同目录应有 `音轨锯_install.txt`，内容为安装路径（如 `D:\StemSaw`）。
   没有就手动新建，写入一行路径即可。
   所以设置后**不必重启 Resolve**。
4. 以上都没有时，启动器会扫描本地磁盘（3 层深度）找 `StemSaw.py`，找到后自动写回指针文件。

### Q: setup.bat 一闪而过 / 跑到一半停了
**A**:
- 依赖安装（PyTorch 约 2.5GB）失败不影响注册：`setup.bat` 现在最先做注册，
  菜单和路径定位一定就绪，然后再装依赖。
- 安装依赖失败时，按窗口提示手动补装（已内置清华镜像回退）：
  `"<安装目录>\demucs_env\Scripts\pip.exe" install torch torchaudio --index-url https://download.pytorch.org/whl/cu121`
- `setup.ps1` 必须保存为 **UTF-8 带 BOM**，否则中文版 Windows 的 PowerShell 5.1
  会按 GBK 解读，导致脚本解析失败。

### Q: 快速模式报错 / 日志里出现 "Trying to use DiffQ, but diffq is not installed"
**A**: 快速模式的默认模型 `mdx_extra_q` 是量化模型，加载需要 `diffq` 包，而 `diffq`
在 Windows 上需要 MSVC C++ 编译工具才能安装。现在脚本会自动改用 `mdx_extra`
（同为 4 声部，效果相近、速度略慢），**无需任何手动操作**。

想用回量化模型（更快）：装 [Microsoft C++ Build Tools](https://visualstudio.microsoft.com/visual-cpp-build-tools/)，
然后在安装目录执行：
`"demucs_env\Scripts\pip.exe" install diffq`

### Q: 安装后菜单中没有 StemSaw
**A**:
1. 确认已重启 DaVinci Resolve（脚本菜单在启动时扫描）
2. 检查 `%APPDATA%\Blackmagic Design\DaVinci Resolve\Support\Fusion\Scripts\Utility\` 中是否有 `音轨锯.lua`
3. 如果没有，重跑一次 `setup.bat`（它会按当前安装路径生成这个 Lua 启动器）
4. 插件以独立进程连接 Resolve，需开启：首选项 → 系统 → 常规 → 外部脚本 → 「本地」

---

## 🔄 版本历史

| 版本 | 日期 | 更新内容 |
|------|------|---------|
| v4.20.2 | 2026-12-07 | **Premiere Pro 适配（PR 面板）+ 测试机修复**：① 新增 CEP 面板，PR 24–26.x 可用（26.x 完整实测；24/25 已实测人声分离回插、未做完整回归），与达芬奇共用同一分离核心，时间线读取/回插走契约文件；② 修安装脚本 LF 行尾导致 PR 面板静默安装失败（全部 bat 统一 CRLF）；③ 分离设备判定与 torch 解耦：CPU 版 torch 不再连带把 ONNX 压到 CPU，DirectML 独立探测（`STEMSAW_DML=0` 可退回纯 CPU），BSR 实测提速 ≈5.9×，对达芬奇同样生效；④ 修取消失效：BSR 逐块报进度 + 每行检查取消，最迟 1 个分块内生效，不再叠加孤儿进程；⑤ PR 版本门由仅 26 放开为 24–26 |
| v4.17.4 | 2026-12-04 | **模式选择窗改版**：① 三行顺序调整为人声分离 → 影视三轨 → 乐器分离；②「高品质模式」更名「乐器分离」，「快速 / 品质」两档的切换放在标题后，点行内小圆点即可；③ 移除全部胶囊提示与各模式预计耗时，界面更干净；④ 影视三轨副标题改为「提纯片段音频」；⑤ 底部联系方式文案更新，窗口较窄时自动循环跑马灯（双份文案无缝衔接）；⑥ 修 launcher 静默失败：找不到安装目录 / 导入主脚本失败 / 运行异常时写 `menu.log` 并弹系统 MessageBox（pythonw 无控制台，原来只 print 用户看不到）；内部模式 id 不变，处理逻辑无改动 |
| v4.17.3 | 2026-12-04 | **修无系统 Python 机器启动失败 + 弹窗体验**：① 导入官方脚本模块前设置 `PYTHON3HOME` 指向自带运行时（fusionscript.dll 初始化需要 Python home；只设这个私有变量，不污染系统 Python），子进程环境统一剔除 `PYTHONHOME/PYTHON3HOME`；② 导入重试捕获所有异常（原来只捕 `ImportError`，`SystemError` 直接穿透）；③ 四个弹窗加前台激活（临时置顶 + `AttachThreadInput`），不再被达芬奇主界面盖住；④ 模式选择窗超时 120 秒→30 分钟，超时改为明确取消并提示，不再静默按默认模式开工；⑤ 启动失败弹窗按实际原因分支提示；fatal 日志按行写入；`RESOLVE_SCRIPT_API` 残留旧值自动校验覆盖；文件头版本号与 `VERSION` 对齐 |
| v4.17.2 | 2026-11-30 | **界面微调**：模式选择窗人声分离后加彩色胶囊提示；联系方式补邮箱 |
| v4.17.1 | 2026-11-30 | **修 UI 全线失效 + 菜单改用 Lua 启动器**：① 删掉 `show_completion_popup` 里残留的 `"mode": mode`（每次调用都抛 `NameError`，成功路径也崩）；② 新增 `_ui_python()`，实际跑 `python -c "import tkinter"` 选解释器，不再按"文件存在"盲选；③ 导入 `DaVinciResolveScript` 失败时自动定位 `fusionscript.dll`（优先取运行中进程所在目录）并设 `RESOLVE_SCRIPT_LIB` 后重试，仍失败则 MessageBox + 写日志；④ 内置 runtime 补 tkinter（Tk 8.6，+9.2 MB）；⑤ 菜单项从 `.py` 改为安装时生成的 `.lua`（达芬奇自带 Lua 解释器，无需系统装 Python），安装到 `Utility`（全页面可见） |
| v4.4 | 2026-11-25 | **安装时选择输出位置**：setup 最后询问一次（回车=跟随素材，或输入固定目录），写入 config.json；之后用 `设置输出目录.bat` / `set_output_dir.ps1` 随时修改；**运行插件时不再询问** |
| v4.3 | 2026-11-25 | **目录可配置**：`config.json` 新增 `temp_dir`（临时作业目录，默认系统临时目录）与 `output_dir`（固定输出目录，留空则跟随素材）。当前 temp_dir 已指向 `E:\项目\分轨锯临时文件`。清理逻辑改为只删 `job_*` 子目录，不整棵删除自定义目录 |
| v4.2 | 2026-11-25 | **修水印静默失效**：`config.json` 若被别处以带 BOM 的方式写入，`json.load(encoding="utf-8")` 会抛异常 → `load_config()` 回退默认值并覆写配置，`watermark` 字段被冲掉。改为 `utf-8-sig` 读取，`DEFAULT_CONFIG` 补上 `watermark`，启动时打印水印状态 |
| v4.1 | 2026-11-25 | **处理中弹窗显示所选模式**：标题下新增蓝色徽标「模式 · 🎤 人声分离 1轨（BS-RoFormer）」，四种模式各自显示对应文案，弹窗高度 291→343 |
| v4.0 | 2026-11-25 | **输出水印（A+B）**：① 文件名前缀，`tieniu_人声_片段.wav`；② WAV 元数据写入 `artist` / `comment` / `software`（RIFF LIST INFO，ffprobe 可读）。字样可在 `config.json` 的 `watermark` 字段修改，留空即关闭；新增 `wav_info.py` |
| v3.13 | 2026-11-25 | **弹窗位置记忆**：四个弹窗共用 `%LOCALAPPDATA%\StemSaw\ui_state.json` 里的位置，跟随上一次；越界自动夹回屏幕内。同时修复窗口总在左上角的根因——`-topmost` 会让 Windows 重置窗口坐标（测试中 150,90 被改成 32,32），已改为 `lift()+focus_force()` |
| v3.12 | 2026-11-25 | **修选项行的"不规则矩形"**：此前高亮只涂内层 Frame，外层与左侧留白仍是白色；且 ttk 单选按钮不跟随 `bg`，块内会出现白色补丁。改为整行单层背景 + 经典 RadioButton + 悬停/选中统一配色 + 1px 边框，选中时左侧 4px 强调条与整行同高 |
| v3.11 | 2026-11-25 | **弹窗高 DPI 适配**：四个弹窗全部开启每显示器 DPI 感知（此前无感知，Windows 会整体拉伸导致字体发虚），缩放系数改为按实际 DPI 计算（本机 120dpi → 1.67，原写死 1.5/2.0）。字号与留白同步放大，模式弹窗 583×616、处理中 453×291 |
| v3.10 | 2026-11-25 | **重做两个弹窗**：① 模式选择改为扁平卡片 + 四行可点击选项（左侧强调条、悬停高亮、双击确认），窗口按内容自适应；② 处理中弹窗修复**取消按钮被窗口裁掉**的问题（旧版写死 420×195，实际内容 263 px 高），并加"已用时"计时 |
| v3.9 | 2026-11-25 | **修裁剪片段的起点错位**：`GetSourceStartTime()` 在部分 Resolve 版本返回的是秒(float)而非时间码，旧代码解析失败后回退成 0，导致分离内容从原始文件开头开始。改用 `GetLeftOffset()/GetRightOffset()`（可靠帧数）；直读判定也不再依赖常为空的 `Frames` 属性。媒体池导入增加一次重试 |
| v3.8 | 2026-11-25 | **MP4 等视频片段不再走 Resolve 渲染**：改用 ffmpeg 按片段范围精确抽取（实测长度零误差、相关度 >0.99996）。`ffmpeg.exe` 放在 `tools\ffmpeg\` 或设 `STEMSAW_FFMPEG`；找不到才回退 Resolve 渲染。新增 `ffmpeg_tools.py` |
| v3.7 | 2026-11-25 | **跳过不必要的音频导出**：片段若整段使用源文件（纯音频、未裁剪、格式可直读），直接把源文件交给引擎，不再走 Resolve 渲染；不满足条件自动回退导出。控制台步骤简化为「准备音频 → 分离 → 导入时间线」。新增 `source_direct.py`（含 7 项自测） |
| v3.6 | 2026-11-25 | **新增「影视三轨」模式**：TIGER-DnR（对白/音乐/音效，权重 Apache-2.0、代码 MIT），弹窗第四个选项；实测纯音乐素材：音乐 -14.2 dB / 对白 -23.9 dB / 音效 -32.3 dB，符合预期；新增 `tiger_engine.py`，`get_models.ps1 -Only tiger` 可下载 |
| v3.4 | 2026-11-24 | **人声后处理链固化**：人声分离模式默认套用高通/低通/存在感 EQ/去齿音/谐波激励/轻压缩（实测电平波动降低 40%，与手工调优版相关 0.9999）；移除无效的 TTA（实测指标与不加完全一致）；新增 `vocal_post.py` 与 `vocal_clean.py`（谱减净化，可选）；`STEMSAW_VOCAL_POST=0` 可关闭后处理 |
| v3.3 | 2026-11-24 | 运行日志（`%LOCALAPPDATA%\StemSaw\logs\last_run.log`）、模型下载器 `get_models.ps1`（镜像加速 + SHA256 校验）、版号规范化 |
| v3.2 | 2026-11-24 | **新增「人声分离」模式**：BS-RoFormer 人声专用模型（MUSDB vocals SDR ≈12.9），只输出 1 轨人声；实测无人声段落输出真静音（-142 dB，SCNet 为 -64 dB）；该模式跳过 Demucs 检测 |
| v3.1 | 2026-11-24 | **修「电流声」**：改为逐段峰值归一化（此前按全曲峰值，安静段 int8 量化噪声高 11–19 dB）；自动丢弃比最响轨低 25 dB 的声部；防削波改为全轨同比例衰减 |
| v3.0 | 2026-11-24 | **换引擎**：Demucs → SCNet ONNX。与 INTERSECT 输出相关 0.92/0.86/0.88（旧引擎仅 0.24–0.41），鼓轨高频保留提升约 5 倍，43.6s → 22s。关闭 Wiener 后处理、逐轨归一化、静音 stem 丢弃；新增 `--engine`；修 Demucs 路径 GBK 解码 bug |
| v2.0 | 2026-08-11 | **原始程序**：StemSaw 品牌化、快速/高品质双模式、智能轨道检测、颜色统一、滚动选择器、处理中弹窗、可移植打包（Demucs 引擎） |
| v1.0 | 2026-08-08 | 初始版本，6-stem 分离，Resolve Studio 集成 |

---

## 📄 许可 & 致谢

基于以下开源项目：
- [Demucs](https://github.com/facebookresearch/demucs) — Meta (MIT License)
- [SCNet](https://github.com/starrytong/SCNet) — starrytong（ONNX 分发：tucktuckg00se/intersect-stem-models，MIT）
- [BS-RoFormer](https://huggingface.co/jarredou/BS-ROFO-SW-Fixed) — jarredou（ONNX 分发：tucktuckg00se/intersect-stem-models，MIT）
  权重许可见 `models/NOTICE.txt`；本插件只取其 vocals 分支
- [PyTorch](https://pytorch.org/) — (BSD License)
- DaVinci Resolve Scripting API — Blackmagic Design

---

> 🎵 **StemSaw v2.0** · Made with care by **viola**
---


默认的人声模式用 6 声部 ONNX 模型。另有一个 4 声部 PyTorch 引擎可选，**速度快约 20%**：

```
```


需要额外准备（不入安装包）：

| 文件 | 大小 | 来源 |
|---|---|---|

权重 SHA-256：`3e9daecd70aaed5b5a0d1f861cc4d77eaa45afb3fc6301b1cf32c1be0f5868fb`

> 另：`attend.py` 已打补丁以兼容 PyTorch 2.5（上游用了 2.6+ 的 `sdpa_kernel(set_priority=)`）。

---

## 🎬 影视三轨模式（TIGER-DnR）

不拆乐器，而是判断每段声音属于**对白 / 音乐 / 音效**，适合给成片做对白提取、去配乐、保留音效。

- 弹窗第四个选项「🎬 影视三轨」，或命令行：`--preset cinematic`
- 模型 `TIGER-DnR`（JusperLee），权重 **Apache-2.0**、代码 **MIT**，仅 16 MB
- 规格：44.1 kHz，12 秒分块、4 秒步长，左右声道各自推理
- 实测速度：约 **1.1 倍实时**（30 秒素材 45 秒；3 分钟素材约 3.5 分钟）
- 获取：`get_models.ps1 -Only tiger`（权重走 hf-mirror，代码走 GitHub 镜像）

> 注意：这是"影视混音分离"，和乐器分离是两套模型。处理纯音乐素材时，音乐轨会拿走绝大部分能量，对白/音效轨偏低，属正常现象。
---

## ⚡ 音频准备：能直读就不导出

达芬奇时间线上的片段通常需要先渲染成 WAV 再分离。但**整段使用源文件**的情况可以直接读源文件，省掉这一步：

跳过条件（全部满足）：
- 媒体类型是纯音频（不是视频）
- 源格式可直读：WAV / FLAC / MP3 / OGG / AIFF
- 片段从源文件第 0 帧开始，且时长等于源文件总时长（未裁剪）

不满足任一条 → 自动回退到 Resolve 渲染导出，行为与之前一致。
判定逻辑在 `source_direct.py`，可用 `python source_direct.py` 跑 7 项自测。
---

## 🎞 MP4 / 视频片段：ffmpeg 抽取（不走渲染）

视频里的 AAC 音频 soundfile 读不了，但也不该让 Resolve 走完整渲染。现在优先用 ffmpeg 只做"解码 + 按片段裁剪"：

- 实测：长度零误差，与整轨解码切片的相关度 **>0.99996**
- 耗时：通常 **0.2–2 秒**（Resolve 渲染则 5–30 秒）
- 失败或找不到 ffmpeg → 自动回退 Resolve 渲染

> 说明：ffmpeg 抽取的是**源音频**，不含片段上的音量/淡入淡出。若必须保留这些处理，请让片段保持"裁剪过"的状态，StemSaw 会走 Resolve 渲染。