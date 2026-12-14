#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
╔══════════════════════════════════════════════════════════════╗
║                     音轨锯                            ║
║               DaVinci Resolve Studio 20 插件                 ║
║                      v4.20.2 · by viola                       ║
╚══════════════════════════════════════════════════════════════╝

功能: 自动检测选中音乐的乐器，并将每种乐器提取为独立音频轨道。

安装: 运行 setup.bat 进行一键安装
使用: DaVinci Resolve → 工作区 → 脚本 → 音轨锯

要求: DaVinci Resolve Studio 18+, Python 3.9+, ONNX Runtime
"""

VERSION = '4.20.2'

import os
import sys
import json
import time
import shutil
import tempfile
import subprocess
import importlib
import re
from pathlib import Path

# ─── 脚本路径配置 ────────────────────────────────────────────
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

# 自动选择最佳 Python 环境: 全局优先 CUDA venv，再 CPU venv，最后系统 Python
def _find_best_python():
    """在脚本所在目录及兄弟目录下查找虚拟环境 Python。

    优先级: 内置便携运行时 > CUDA 加速版 > CPU 版 > 系统 Python
    搜索范围: 当前目录 + 所有兄弟目录（支持多版本并存）

    内置运行时（一键版分发包）: <安装目录>\runtime\python.exe
    """
    # 最高优先：分发包自带的便携 Python，装了就不用用户装环境
    bundled = os.path.join(SCRIPT_DIR, 'runtime', 'python.exe')
    if os.path.isfile(bundled):
        return bundled

    search_dirs = [SCRIPT_DIR]

    # 搜索兄弟目录（同一父文件夹下的其他版本目录可能包含 venv）
    parent_dir = os.path.dirname(SCRIPT_DIR)
    try:
        for item in os.listdir(parent_dir):
            sibling = os.path.join(parent_dir, item)
            if os.path.isdir(sibling) and sibling != SCRIPT_DIR:
                search_dirs.append(sibling)
    except Exception:
        pass

    # 第一优先：全局搜索 CUDA 加速环境
    for base in search_dirs:
        p = os.path.join(base, 'demucs_cuda_env', 'Scripts', 'python.exe')
        if os.path.isfile(p):
            return p

    # 第二优先：CPU 环境
    for base in search_dirs:
        p = os.path.join(base, 'demucs_env', 'Scripts', 'python.exe')
        if os.path.isfile(p):
            return p

    return sys.executable  # fallback: 使用当前 Python

VENV_PYTHON = _find_best_python()
AUDIO_PROCESSOR = os.path.join(SCRIPT_DIR, 'audio_processor.py')


# ─── UI 解释器：只认"真的能 import tkinter"的那个 ─────────────
# 内置便携运行时原本不带 tkinter（v4.17.1 起已补），系统 Python 也可能没有；
# 早先的代码只判断"文件存在"，于是子进程 import tkinter 失败、静默输出
# {"index": -1}，被上层误判成"用户取消"。这里统一改成实际探测。
_UI_PYTHON_CACHE = []


def _child_env():
    """子进程环境：剥掉 PYTHONHOME / PYTHON3HOME。

    本进程为加载 fusionscript.dll 可能设置了 PYTHON3HOME；用户机器上也可能
    残留全局 PYTHONHOME。这两个变量一旦被非便携解释器（系统 Python / venv）
    的子进程继承，会导致其找不到自己的标准库或 site-packages。
    便携 runtime 有 _pth 隔离本就无视它们，剥掉对谁都没副作用。
    """
    env = os.environ.copy()
    env.pop('PYTHONHOME', None)
    env.pop('PYTHON3HOME', None)
    return env


def _python_has_tkinter(exe):
    """跑一句 import tkinter 验证该解释器能不能开窗。"""
    try:
        creationflags = subprocess.CREATE_NO_WINDOW
    except AttributeError:
        creationflags = 0
    try:
        proc = subprocess.run(
            [exe, '-c', 'import tkinter'],
            capture_output=True, timeout=12,
            creationflags=creationflags,
            env=_child_env(),
        )
        return proc.returncode == 0
    except Exception:
        return False


def _ui_python_candidates():
    """按优先级列出可能的弹窗解释器（去重、只留确实存在的 python*.exe）。"""
    raw = [VENV_PYTHON, sys.executable,
           shutil.which('python'), shutil.which('python3')]

    # 便携运行时 + 常见安装位置下的 Python3x 目录
    roots = [
        os.path.join(SCRIPT_DIR, 'runtime'),
        os.path.join(os.path.dirname(SCRIPT_DIR), 'runtime_base'),
        os.path.join(os.environ.get('LOCALAPPDATA', ''),
                     'Programs', 'Python'),
        os.environ.get('PROGRAMFILES', ''),
        os.environ.get('PROGRAMFILES(X86)', ''),
        'C:\\',
    ]
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        try:
            for name in sorted(os.listdir(root), reverse=True):
                if name.lower().startswith('python'):
                    p = os.path.join(root, name, 'python.exe')
                    if os.path.isfile(p):
                        raw.append(p)
        except Exception:
            continue

    out, seen = [], set()
    for exe in raw:
        if not exe:
            continue
        # 只考虑 python*.exe：fuscript.exe 之类的脚本宿主不能用 -c
        if not os.path.basename(exe).lower().startswith('python'):
            continue
        try:
            key = os.path.normcase(os.path.abspath(exe))
        except Exception:
            continue
        if key in seen or not os.path.isfile(exe):
            continue
        seen.add(key)
        out.append(exe)
    return out


def _ui_python():
    """返回一个确定能弹窗的解释器；都不可用时返回 None（并说明原因）。"""
    if _UI_PYTHON_CACHE:
        return _UI_PYTHON_CACHE[0]

    for exe in _ui_python_candidates():
        if _python_has_tkinter(exe):
            _UI_PYTHON_CACHE.append(exe)
            print(f"[UI] 弹窗解释器: {exe}")
            return exe

    _UI_PYTHON_CACHE.append(None)
    print("[UI] [WARN] 没有找到带 tkinter 的 Python，界面窗口将无法显示")
    return None
def _read_config_early():
    """在 load_config 未就绪前，直接读 config.json 取路径类设置"""
    try:
        with open(os.path.join(SCRIPT_DIR, 'config.json'), encoding='utf-8-sig') as f:
            return json.load(f)
    except Exception:
        return {}

_EARLY_CFG = _read_config_early()


def _resolve_temp_root():
    """临时作业目录：优先 config.json 的 temp_dir，否则系统临时目录"""
    custom = str(_EARLY_CFG.get('temp_dir', '') or '').strip()
    if custom:
        try:
            os.makedirs(custom, exist_ok=True)
            return custom
        except Exception as e:
            print(f"[WARN] 临时目录不可用（{custom}）：{e}，改用系统临时目录")
    return os.path.join(tempfile.gettempdir(), 'StemSaw')


TEMP_ROOT = _resolve_temp_root()


def _check_demucs_available():
    """预检：确认 Demucs 在选定的 Python 环境中可正常工作。

    返回:
        (ok: bool, message: str)
        - ok=True:  Demucs 可用
        - ok=False: Demucs 不可用，message 为用户友好的错误说明
    """
    import subprocess as sp

    # 构建检查脚本：测试 demucs + numpy 是否能正常导入
    check_script = r'''
import sys, json
try:
    import numpy
    import demucs
    ver = getattr(demucs, '__version__', 'unknown')
    print(json.dumps({"status": "ok", "version": str(ver)}))
except ImportError as e:
    print(json.dumps({"status": "fail", "error": f"ImportError: {e}"}))
except Exception as e:
    print(json.dumps({"status": "fail", "error": f"{type(e).__name__}: {e}"}))
'''

    try:
        creationflags = getattr(sp, 'CREATE_NO_WINDOW', 0)
    except Exception:
        creationflags = 0

    for candidate in [VENV_PYTHON, sys.executable]:
        if not candidate or not os.path.isfile(candidate):
            continue
        try:
            proc = sp.run(
                [candidate, '-c', check_script.strip()],
                capture_output=True, text=True, timeout=15,
                encoding='utf-8', errors='replace',
                cwd=SCRIPT_DIR,
                creationflags=creationflags,
                env=_child_env(),
            )
            out = proc.stdout.strip()
            if out:
                # 提取最后一行 JSON
                for line in reversed(out.splitlines()):
                    line = line.strip()
                    if line.startswith('{'):
                        try:
                            data = json.loads(line)
                            if data.get('status') == 'ok':
                                return True, f"Demucs v{data.get('version', '?')} ({candidate})"
                            else:
                                break  # 这个 Python 没有 demucs，尝试下一个
                        except json.JSONDecodeError:
                            continue
        except Exception:
            continue

    # 所有候选都失败
    using_fallback = (VENV_PYTHON == sys.executable
                      or not os.path.isfile(VENV_PYTHON))
    if using_fallback:
        return False, (
            "未检测到音轨锯运行环境（demucs）。\n\n"
            "请先运行 setup.bat 安装依赖:\n"
            f"  1. 打开文件夹: {SCRIPT_DIR}\n"
            f"  2. 双击运行: setup.bat\n"
            f"  3. 等待安装完成（约 5-15 分钟）\n"
            f"  4. 重启 DaVinci Resolve\n\n"
            f"安装完成后重新运行此脚本。"
        )
    else:
        return False, (
            f"Demucs 未安装在当前环境中。\n\n"
            f"Python 环境: {VENV_PYTHON}\n\n"
            f"请重新运行 setup.bat 安装依赖，或手动安装:\n"
            f"  \"{VENV_PYTHON}\" -m pip install demucs torchcodec"
        )



# ─── 早期日志与崩溃可见性（设施已移入 host_base，核心与宿主共用）───
from host_base import _BOOT_LOG, _BOOT_LINES, _boot_log, _fatal_ui




# ─── 宿主选择与适配器接线（M0）─────────────────────────────
_HOST = 'resolve'
for _i, _a in enumerate(sys.argv[1:]):
    if _a == '--host' and _i + 2 < len(sys.argv):
        _HOST = sys.argv[_i + 2].strip().lower()
    elif _a.startswith('--host='):
        _HOST = _a.split('=', 1)[1].strip().lower()

# ─── 契约 E 入口参数（M5）─────────────────────────────────
# PR 面板 spawn 本脚本时传入 --clip-json（契约 A 文件）与 --out-dir（作业目录）。
# 这里只在导入期记录，真正的解析/校验/清理由 flow_premiere.run() 负责；
# resolve 宿主完全不读这两个参数（保持原有行为逐字不变）。
_CLIP_JSON_PATH = ''
_OUT_DIR_PATH = ''
for _z, _zarg in enumerate(sys.argv[1:]):
    if _zarg == '--clip-json' and _z + 2 < len(sys.argv):
        _CLIP_JSON_PATH = sys.argv[_z + 2]
    elif _zarg.startswith('--clip-json='):
        _CLIP_JSON_PATH = _zarg.split('=', 1)[1]
    elif _zarg == '--out-dir' and _z + 2 < len(sys.argv):
        _OUT_DIR_PATH = sys.argv[_z + 2]
    elif _zarg.startswith('--out-dir='):
        _OUT_DIR_PATH = _zarg.split('=', 1)[1]

import host_resolve
from host_resolve import (
    _safe_call, get_resolve, get_fusion, get_current_project,
    get_current_timeline, get_media_pool, get_clips_at_playhead,
    timecode_to_frames, get_clip_info, _clip_range_seconds,
    export_timeline_audio, _find_empty_tracks, _try_set_clip_color,
    import_all_stems_to_timeline, _find_occupied_set, show_ui_dialog,
    name_track_for_instrument,
)
host_resolve.bind_core(sys.modules[__name__])

# resolve 宿主保持「导入即连接」的旧时序；其他宿主不碰达芬奇接口
if _HOST == 'resolve':
    host_resolve.connect_dvr()




CONFIG_FILE = os.path.join(SCRIPT_DIR, 'config.json')

DEFAULT_CONFIG = {
    "quality": "fast",
    "target_track": 0,
    "watermark": "tieniu",
    "vocals_instrumental": True,
}


def load_config():
    """加载配置文件。不存在则自动创建。"""
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, 'r', encoding='utf-8-sig') as f:
                config = json.load(f)
            merged = dict(DEFAULT_CONFIG)
            merged.update({k: v for k, v in config.items() if not k.startswith('_')})
            return merged
        except Exception as e:
            print(f"[WARN] 配置文件读取失败: {e}，使用默认值")

    # 创建默认配置
    default_with_help = dict(DEFAULT_CONFIG)
    default_with_help["_help"] = (
        "quality: fast/quality/vocals/cinematic（弹窗里选，这里只是默认值）\n"
        "target_track: 0=自动选最上方 | 数字=只处理指定轨道(如3=A3)\n"
        "watermark: 输出文件名前缀与 WAV 元数据里的字样，留空字符串则不加"
    )
    try:
        with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
            json.dump(default_with_help, f, indent=2, ensure_ascii=False)
        print(f"[CFG] 已创建配置文件: {CONFIG_FILE}")
    except Exception as e:
        print(f"[WARN] 无法创建配置文件: {e}")
    return dict(DEFAULT_CONFIG)




def _show_tkinter_selector(options):
    """
    弹出 tkinter 原生窗口让用户选择片段。

    通过 subprocess 在独立进程中运行 tkinter，避免与 Resolve 事件循环冲突。

    参数:
        options: [(track_index, clip_name), ...]

    返回:
        选中的索引 (0-based)，或 None（用户取消/失败）
    """
    import tempfile

    selector_code = r'''
import sys, json, os
os.environ.setdefault('PYTHONIOENCODING', 'utf-8')

options = json.loads(sys.argv[1])
if not options:
    print(json.dumps({"index": -1}))
    sys.exit(0)

try:
    import tkinter as tk
    from tkinter import ttk
except ImportError:
    print(json.dumps({"index": -1}))
    sys.exit(0)

# ── 弹窗位置记忆（跟随上一次的位置）─────────────────────
_UI_STATE = os.path.join(os.environ.get('LOCALAPPDATA', os.path.expanduser('~')),
                         'StemSaw', 'ui_state.json')


def _load_pos():
    try:
        with open(_UI_STATE, encoding='utf-8') as f:
            d = json.load(f)
        return int(d['x']), int(d['y'])
    except Exception:
        return None


def _save_pos(x, y):
    try:
        os.makedirs(os.path.dirname(_UI_STATE), exist_ok=True)
        with open(_UI_STATE, 'w', encoding='utf-8') as f:
            json.dump({'x': int(x), 'y': int(y)}, f)
    except Exception:
        pass


def _activate(win):
    """把弹窗带到最前：短暂置顶 + Win32 前台激活。

    弹窗由后台插件进程拉起，SetForegroundWindow 受 Windows 前台锁限制，
    单靠 lift/focus_force/topmost 抢不到前台（实测）。AttachThreadInput
    短暂挂到前台线程绕过限制，用完立即 detach。HWND 是 64 位，必须显式
    声明 argtypes/restype，否则句柄被截断。
    """
    try:
        win.deiconify()
        win.attributes('-topmost', True)
        win.update_idletasks()
        win.lift()
        win.focus_force()

        def _untop():
            try:
                win.attributes('-topmost', False)
            except Exception:
                pass

        win.after(1500, _untop)
    except Exception:
        pass
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.BringWindowToTop.argtypes = [wintypes.HWND]
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND,
                                                    ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD,
                                             wintypes.BOOL]
        kernel32.GetCurrentThreadId.restype = wintypes.DWORD
        hwnd = wintypes.HWND(int(str(win.frame()), 0))
        fg = user32.GetForegroundWindow()
        tid_fg = user32.GetWindowThreadProcessId(fg, None)
        tid_me = kernel32.GetCurrentThreadId()
        user32.BringWindowToTop(hwnd)
        if tid_fg and tid_me and tid_fg != tid_me:
            user32.AttachThreadInput(tid_fg, tid_me, True)
            try:
                user32.SetForegroundWindow(hwnd)
            finally:
                user32.AttachThreadInput(tid_fg, tid_me, False)
        else:
            user32.SetForegroundWindow(hwnd)
    except Exception:
        pass


def _place(win, w, h, vertical=0.5):
    sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
    p = _load_pos()
    if p:
        x = max(0, min(p[0], max(0, sw - w)))
        y = max(0, min(p[1], max(0, sh - h)))
    else:
        x, y = (sw - w) // 2, int((sh - h) * vertical)
    win.geometry('%dx%d+%d+%d' % (w, h, x, y))
    holder = {'after': None}

    def _on_conf(event):
        if event.widget is not win:
            return
        if holder['after']:
            try:
                win.after_cancel(holder['after'])
            except Exception:
                pass
        holder['after'] = win.after(400, lambda: _save_pos(win.winfo_x(), win.winfo_y()))

    win.bind('<Configure>', _on_conf, add='+')
    _activate(win)


# 开启 DPI 感知：否则 Windows 会把窗口整体拉伸，字体发虚
try:
    import ctypes
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)   # 每显示器 DPI 感知
    except Exception:
        ctypes.windll.user32.SetProcessDPIAware()
except Exception:
    pass

root = tk.Tk()
root.title("音轨锯")
root.resizable(False, False)
root.configure(bg='#FFFFFF')

try:
    _dpi = root.winfo_fpixels('1i')
    root.tk.call('tk', 'scaling', _dpi / 72.0)
except Exception:
    try:
        root.tk.call('tk', 'scaling', 1.5)
    except Exception:
        pass

style = ttk.Style()
try:
    style.theme_use('vista')
except Exception:
    try:
        style.theme_use('clam')
    except Exception:
        pass

style.configure('Card.TLabelframe', background='#ffffff', relief='solid', borderwidth=1)
style.configure('Card.TLabelframe.Label', background='#ffffff', font=('Microsoft YaHei UI', 10, 'bold'))
style.configure('Title.TLabel', font=('Microsoft YaHei UI', 15, 'bold'), background='#ffffff', foreground='#242424')
style.configure('Subtitle.TLabel', font=('Microsoft YaHei UI', 9), background='#ffffff', foreground='#616161')
style.configure('Option.TRadiobutton', font=('Microsoft YaHei UI', 10), background='#ffffff',
                foreground='#242424')
style.configure('Primary.TButton', font=('Microsoft YaHei UI', 10, 'bold'))
style.configure('Secondary.TButton', font=('Microsoft YaHei UI', 10))

# 标题
header = ttk.Frame(root, style='Card.TLabelframe')
header.pack(fill='x', padx=16, pady=(16, 0))
title_bar = tk.Frame(header, bg='#0F6CBD', height=3)
title_bar.pack(fill='x')
ttk.Label(header, text='重叠片段选择', style='Title.TLabel').pack(pady=(14, 4), padx=20)
ttk.Label(header, text='播放头下有多个重叠片段，选中后点确定，或直接双击', style='Subtitle.TLabel').pack(pady=(0, 14), padx=20)

# 可滚动选项列表
card = ttk.Frame(root, style='Card.TLabelframe')
card.pack(fill='both', expand=True, padx=16, pady=12)

canvas = tk.Canvas(card, bg='#ffffff', highlightthickness=0, bd=0)
scrollbar = ttk.Scrollbar(card, orient='vertical', command=canvas.yview)
scroll_frame = ttk.Frame(canvas)

def _on_frame_configure(event):
    canvas.configure(scrollregion=canvas.bbox('all'))

scroll_frame.bind('<Configure>', _on_frame_configure)

def _on_canvas_width(event):
    canvas.itemconfig(canvas_window, width=event.width)

canvas_window = canvas.create_window((0, 0), window=scroll_frame, anchor='nw')
canvas.bind('<Configure>', _on_canvas_width)
canvas.configure(yscrollcommand=scrollbar.set)

canvas.pack(side='left', fill='both', expand=True)

var = tk.IntVar(value=0)

def confirm_selection(idx=None):
    if idx is not None:
        var.set(idx)
    result["index"] = var.get()
    root.quit()

for i, opt in enumerate(options):
    tk_name = f"A{opt[0]}" if opt[0] else "?"
    item_frame = ttk.Frame(scroll_frame)
    item_frame.pack(fill='x', padx=2, pady=1)

    # 分隔线（非首项）
    if i > 0:
        ttk.Separator(scroll_frame, orient='horizontal').pack(fill='x', padx=14)

    rb = ttk.Radiobutton(item_frame, text=f'{tk_name}  {opt[1]}',
                         variable=var, value=i, style='Option.TRadiobutton')
    rb.pack(anchor='w', padx=14, pady=8, fill='x')

    # 双击选择
    rb.bind('<Double-Button-1>', lambda e, idx=i: confirm_selection(idx))
    item_frame.bind('<Double-Button-1>', lambda e, idx=i: confirm_selection(idx))

# 计算高度：最大 400px 或自适应
scroll_frame.update_idletasks()
needed_h = scroll_frame.winfo_reqheight()
max_h = min(400, needed_h)
canvas.configure(height=max_h)

if needed_h > max_h + 5:
    scrollbar.pack(side='right', fill='y')
    # 鼠标滚轮滚动
    def _on_mousewheel(event):
        canvas.yview_scroll(int(-1 * (event.delta / 120)), 'units')
    def _bind_scroll(widget):
        widget.bind('<MouseWheel>', _on_mousewheel)
        for child in widget.winfo_children():
            _bind_scroll(child)
    canvas.bind('<MouseWheel>', _on_mousewheel)
    _bind_scroll(scroll_frame)

# 按钮
def _rounded_btn(parent, text, primary, command, width=96, height=32, radius=4):
    BRAND, BRANDH = '#0F6CBD', '#115EA3'
    fill_idle = BRAND if primary else '#FFFFFF'
    fill_hover = BRANDH if primary else '#F5F5F5'
    fg = '#FFFFFF' if primary else '#242424'

    cv = tk.Canvas(parent, width=width, height=height, bg='#FFFFFF',
                   highlightthickness=0, bd=0, cursor='hand2')
    state = {'hover': False}

    def draw():
        color = fill_hover if state['hover'] else fill_idle
        cv.delete('all')
        r = radius
        cv.create_oval(0, 0, 2 * r, 2 * r, fill=color, outline=color)
        cv.create_oval(width - 2 * r - 1, 0, width - 1, 2 * r, fill=color, outline=color)
        cv.create_oval(0, height - 2 * r - 1, 2 * r, height - 1, fill=color, outline=color)
        cv.create_oval(width - 2 * r - 1, height - 2 * r - 1, width - 1, height - 1,
                       fill=color, outline=color)
        cv.create_rectangle(r, 0, width - r, height - 1, fill=color, outline=color)
        cv.create_rectangle(0, r, width - 1, height - r, fill=color, outline=color)
        if not primary:
            cv.create_line(r, 0, width - r, 0, fill='#D1D1D1')
            cv.create_line(r, height - 1, width - r, height - 1, fill='#D1D1D1')
            cv.create_line(0, r, 0, height - r, fill='#D1D1D1')
            cv.create_line(width - 1, r, width - 1, height - r, fill='#D1D1D1')
        cv.create_text(width // 2, height // 2, text=text, fill=fg,
                       font=('Microsoft YaHei UI', 10, 'bold' if primary else 'normal'))

    cv.bind('<Button-1>', lambda e: command())
    cv.bind('<Enter>', lambda e: (state.update(hover=True), draw()))
    cv.bind('<Leave>', lambda e: (state.update(hover=False), draw()))
    draw()
    return cv


btn_frame = tk.Frame(root, bg='#FFFFFF')
btn_frame.pack(fill='x', padx=24, pady=(0, 24))
_b = _rounded_btn(btn_frame, '确定', True, lambda: confirm_selection(), width=88)
_b.pack(side='right')
_c = _rounded_btn(btn_frame, '取消', False, lambda: root.quit(), width=80)
_c.pack(side='right', padx=(0, 8))

result = {"index": -1}
root.protocol("WM_DELETE_WINDOW", lambda: root.quit())

root.update_idletasks()
w = root.winfo_reqwidth()
h = root.winfo_reqheight()
sw = root.winfo_screenwidth()
sh = root.winfo_screenheight()
_place(root, w, h, 0.40)

root.mainloop()
try:
    root.destroy()
except Exception:
    pass

print(json.dumps({"index": result["index"]}))
'''

    # 写入临时脚本文件
    with tempfile.NamedTemporaryFile(mode='w', suffix='.py',
                                      delete=False, encoding='utf-8') as f:
        f.write(selector_code)
        script_path = f.name

    try:
        # 必须是真正带 tkinter 的解释器，否则子进程会静默失败
        python_exe = _ui_python()
        if not python_exe:
            return None

        options_json = json.dumps([[tk, name] for tk, name in options], ensure_ascii=False)

        try:
            creationflags = subprocess.CREATE_NO_WINDOW
        except AttributeError:
            creationflags = 0

        try:
            proc = subprocess.run(
                [python_exe, script_path, options_json],
                capture_output=True, text=True, timeout=6 * 3600,
                encoding='utf-8', errors='replace',
                cwd=SCRIPT_DIR,
                creationflags=creationflags,
                env=_child_env(),
            )
        except subprocess.TimeoutExpired:
            # 6 小时仍未选择：视为放弃，绝不自动选片段
            print("   [WARN] 选择窗口超时未响应，已放弃本次操作")
            return 'timeout'

        try:
            last = proc.stdout.strip().split('\n')[-1]
            data = json.loads(last)
            idx = int(data.get('index', -1))
            if 0 <= idx < len(options):
                return idx
            # 弹窗正常返回负数：用户点了取消或关掉窗口
            return 'cancelled'
        except (json.JSONDecodeError, ValueError):
            pass

        return None
    except Exception as e:
        print(f"   [WARN] tkinter 选择器启动失败: {e}")
        return None
    finally:
        try:
            os.unlink(script_path)
        except Exception:
            pass


def select_clip(clips):
    """
    从多个片段中选择一个。

    - 仅 1 个片段: 直接返回
    - 多个片段: 弹出 tkinter 原生窗口让用户选择
    - tkinter 不可用: 打印列表并返回最上方片段
    """
    if not clips:
        return None, None

    if len(clips) == 1:
        c, tk, n, s = clips[0]
        return c, tk

    # 多个片段 → 弹出选择窗口
    options = [(tk, n) for _, tk, n, _ in clips]
    print(f"\n  播放头下有 {len(clips)} 个重叠片段，正在弹出选择窗口...")

    selected_idx = _show_tkinter_selector(options)

    # 用户主动取消 / 窗口超时 → 明确放弃，不自动选片段
    if selected_idx in ('cancelled', 'timeout'):
        print("  → 已取消，不处理任何片段")
        return None, None

    if isinstance(selected_idx, int) and 0 <= selected_idx < len(clips):
        c, tk, n, s = clips[selected_idx]
        print(f"  → 用户选择: A{tk} {n}")
        return c, tk

    # 选择器自身不可用（tkinter 缺失等）：明确告知后取最上方片段
    print("  [WARN] 选择窗口不可用，自动使用最上方片段")
    c, tk, n, s = clips[0]
    print(f"  → 自动选择: A{tk} {n}")
    return c, tk




def _run_tkinter_dialog(script_code, args_json, timeout=120):
    """
    在独立进程中运行 tkinter 脚本，返回 stdout 输出的最后一行 JSON。

    参数:
        script_code:  tkinter Python 代码字符串
        args_json:    传给脚本的 JSON 参数
        timeout:      等待秒数；交互窗应给长超时，提示窗用默认值

    返回:
        JSON 解析后的 dict，或 None（失败）
    """
    import tempfile as tmpfile

    with tmpfile.NamedTemporaryFile(mode='w', suffix='.py',
                                     delete=False, encoding='utf-8') as f:
        f.write(script_code)
        script_path = f.name

    try:
        python_exe = _ui_python()
        if not python_exe:
            return None

        # 隐藏 python.exe 控制台窗口（Windows）
        try:
            creationflags = subprocess.CREATE_NO_WINDOW
        except AttributeError:
            creationflags = 0

        proc = subprocess.run(
            [python_exe, script_path, args_json],
            capture_output=True, text=True, timeout=timeout,
            encoding='utf-8', errors='replace',
            cwd=SCRIPT_DIR,
            creationflags=creationflags,
            env=_child_env(),
        )

        try:
            last_line = proc.stdout.strip().split('\n')[-1]
            return json.loads(last_line)
        except (json.JSONDecodeError, ValueError):
            return None
    except Exception as e:
        print(f"   [WARN] tkinter 对话框启动失败: {e}")
        return None
    finally:
        try:
            os.unlink(script_path)
        except Exception:
            pass


# ═══════════════════════════════════════════════════════════════
#  处理中弹窗（非阻塞子进程）
# ═══════════════════════════════════════════════════════════════

_PROCESSING_POPUP_CODE = r'''
import sys, os, json, time, tkinter as tk
from tkinter import ttk

args = json.loads(sys.argv[1]) if len(sys.argv) > 1 else {}
flag_file = args.get("flag_file", "")
cancel_file = args.get("cancel_file", "")
message = args.get("message", "正在处理…")
mode_text = args.get("mode", "")
heading = args.get("heading", "正在处理")

# Fluent 2 (Light)
BG      = "#FFFFFF"
CARD    = "#FFFFFF"
LINE    = "#E0E0E0"
ACCENT  = "#0F6CBD"
BRAND_H = "#115EA3"
DANGER  = "#C42B1C"
TXT     = "#242424"
SUB     = "#616161"
PAD     = 24

# ── 弹窗位置记忆（跟随上一次的位置）─────────────────────
_UI_STATE = os.path.join(os.environ.get('LOCALAPPDATA', os.path.expanduser('~')),
                         'StemSaw', 'ui_state.json')


def _load_pos():
    try:
        with open(_UI_STATE, encoding='utf-8') as f:
            d = json.load(f)
        return int(d['x']), int(d['y'])
    except Exception:
        return None


def _save_pos(x, y):
    try:
        os.makedirs(os.path.dirname(_UI_STATE), exist_ok=True)
        with open(_UI_STATE, 'w', encoding='utf-8') as f:
            json.dump({'x': int(x), 'y': int(y)}, f)
    except Exception:
        pass


def _activate(win):
    """把弹窗带到最前：短暂置顶 + Win32 前台激活。

    弹窗由后台插件进程拉起，SetForegroundWindow 受 Windows 前台锁限制，
    单靠 lift/focus_force/topmost 抢不到前台（实测）。AttachThreadInput
    短暂挂到前台线程绕过限制，用完立即 detach。HWND 是 64 位，必须显式
    声明 argtypes/restype，否则句柄被截断。
    """
    try:
        win.deiconify()
        win.attributes('-topmost', True)
        win.update_idletasks()
        win.lift()
        win.focus_force()

        def _untop():
            try:
                win.attributes('-topmost', False)
            except Exception:
                pass

        win.after(1500, _untop)
    except Exception:
        pass
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.BringWindowToTop.argtypes = [wintypes.HWND]
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND,
                                                    ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD,
                                             wintypes.BOOL]
        kernel32.GetCurrentThreadId.restype = wintypes.DWORD
        hwnd = wintypes.HWND(int(str(win.frame()), 0))
        fg = user32.GetForegroundWindow()
        tid_fg = user32.GetWindowThreadProcessId(fg, None)
        tid_me = kernel32.GetCurrentThreadId()
        user32.BringWindowToTop(hwnd)
        if tid_fg and tid_me and tid_fg != tid_me:
            user32.AttachThreadInput(tid_fg, tid_me, True)
            try:
                user32.SetForegroundWindow(hwnd)
            finally:
                user32.AttachThreadInput(tid_fg, tid_me, False)
        else:
            user32.SetForegroundWindow(hwnd)
    except Exception:
        pass


def _place(win, w, h, vertical=0.5):
    sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
    p = _load_pos()
    if p:
        x = max(0, min(p[0], max(0, sw - w)))
        y = max(0, min(p[1], max(0, sh - h)))
    else:
        x, y = (sw - w) // 2, int((sh - h) * vertical)
    win.geometry('%dx%d+%d+%d' % (w, h, x, y))
    holder = {'after': None}

    def _on_conf(event):
        if event.widget is not win:
            return
        if holder['after']:
            try:
                win.after_cancel(holder['after'])
            except Exception:
                pass
        holder['after'] = win.after(400, lambda: _save_pos(win.winfo_x(), win.winfo_y()))

    win.bind('<Configure>', _on_conf, add='+')
    _activate(win)


# 开启 DPI 感知：否则 Windows 会把窗口整体拉伸，字体发虚
try:
    import ctypes
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)   # 每显示器 DPI 感知
    except Exception:
        ctypes.windll.user32.SetProcessDPIAware()
except Exception:
    pass

root = tk.Tk()
root.title("音轨锯")
root.configure(bg=BG)
root.resizable(False, False)
try:
    _dpi = root.winfo_fpixels('1i')
    root.tk.call('tk', 'scaling', _dpi / 72.0)
except Exception:
    try:
        root.tk.call('tk', 'scaling', 1.5)
    except Exception:
        pass

style = ttk.Style(root)
try:
    style.theme_use('clam')
except Exception:
    pass
style.configure('TFrame', background=CARD)
style.configure('TLabel', background=CARD, foreground=TXT,
                font=('Microsoft YaHei UI', 10))
style.configure('Head.TLabel', background=CARD, foreground=TXT,
                font=('Microsoft YaHei UI', 15, 'bold'))
style.configure('Sub.TLabel', background=CARD, foreground=SUB,
                font=('Microsoft YaHei UI', 9))
style.configure('Bar.Horizontal.TProgressbar', troughcolor='#F0F0F0',
                background=ACCENT, bordercolor='#F0F0F0',
                lightcolor=ACCENT, darkcolor=ACCENT, thickness=4)


def _rounded_btn(parent, text, primary, command, width=104, height=32, radius=4):
    fill_idle = ACCENT if primary else CARD
    fill_hover = BRAND_H if primary else '#F5F5F5'
    fg = '#FFFFFF' if primary else TXT

    cv = tk.Canvas(parent, width=width, height=height, bg=CARD,
                   highlightthickness=0, bd=0, cursor='hand2')
    state = {'hover': False}

    def draw():
        color = fill_hover if state['hover'] else fill_idle
        cv.delete('all')
        r = radius
        cv.create_oval(0, 0, 2 * r, 2 * r, fill=color, outline=color)
        cv.create_oval(width - 2 * r - 1, 0, width - 1, 2 * r, fill=color, outline=color)
        cv.create_oval(0, height - 2 * r - 1, 2 * r, height - 1, fill=color, outline=color)
        cv.create_oval(width - 2 * r - 1, height - 2 * r - 1, width - 1, height - 1,
                       fill=color, outline=color)
        cv.create_rectangle(r, 0, width - r, height - 1, fill=color, outline=color)
        cv.create_rectangle(0, r, width - 1, height - r, fill=color, outline=color)
        if not primary:
            cv.create_line(r, 0, width - r, 0, fill='#D1D1D1')
            cv.create_line(r, height - 1, width - r, height - 1, fill='#D1D1D1')
            cv.create_line(0, r, 0, height - r, fill='#D1D1D1')
            cv.create_line(width - 1, r, width - 1, height - r, fill='#D1D1D1')
        cv.create_text(width // 2, height // 2, text=text, fill=fg,
                       font=('Microsoft YaHei UI', 10, 'bold' if primary else 'normal'))

    cv.bind('<Button-1>', lambda e: command())
    cv.bind('<Enter>', lambda e: (state.update(hover=True), draw()))
    cv.bind('<Leave>', lambda e: (state.update(hover=False), draw()))
    draw()
    return cv


root.configure(bg=CARD)
body = tk.Frame(root, bg=CARD)
body.pack(fill='both', expand=True, padx=PAD, pady=PAD)

ttk.Label(body, text=heading, style='Head.TLabel').pack(anchor='w')
ttk.Label(body, text=message, style='Sub.TLabel').pack(anchor='w', pady=(6, 12))

if mode_text:
    pill = tk.Frame(body, bg='#EBF3FC')
    pill.pack(anchor='w', pady=(0, 16))
    tk.Label(pill, text='模式 · ' + mode_text, bg='#EBF3FC', fg=ACCENT,
             font=('Microsoft YaHei UI', 9, 'bold')).pack(padx=10, pady=4)
else:
    tk.Frame(body, bg=CARD, height=8).pack(anchor='w')

bar = ttk.Progressbar(body, mode='indeterminate', length=340,
                      style='Bar.Horizontal.TProgressbar')
bar.pack(fill='x')
bar.start(14)

elapsed_lbl = ttk.Label(body, text='已用时 0:00', style='Sub.TLabel')
elapsed_lbl.pack(anchor='w', pady=(10, 0))


def do_cancel():
    try:
        with open(cancel_file, 'w') as f:
            f.write('1')
    except Exception:
        pass
    root.quit()


foot = tk.Frame(body, bg=CARD)
foot.pack(fill='x', pady=(16, 0))

cancel_btn = _rounded_btn(foot, '取消处理', False, do_cancel, width=104)
cancel_btn.pack(side='right')

hint = ttk.Label(foot, text='可以随时取消，不会留下半成品', style='Sub.TLabel')
hint.pack(side='left')

# 先布局，再按内容定尺寸（旧版写死 420x195，把按钮裁掉了）
root.update_idletasks()
w = max(root.winfo_reqwidth(), 500)
h = root.winfo_reqheight()
sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
_place(root, w, h, 0.25)


try:
    root.lift()
    root.focus_force()
except Exception:
    pass

start_time = time.time()
MAX_LIFETIME = 900

def tick():
    sec = int(time.time() - start_time)
    elapsed_lbl.configure(text=f'已用时 {sec // 60}:{sec % 60:02d}')
    check_done()

def check_done():
    if not os.path.exists(flag_file):
        root.quit(); return
    if os.path.exists(cancel_file):
        root.quit(); return
    if time.time() - start_time > MAX_LIFETIME:
        root.quit(); return
    try:
        if time.time() - os.path.getmtime(flag_file) > 12:
            root.quit(); return
    except Exception:
        root.quit(); return
    root.after(500, tick)

root.after(500, tick)
root.protocol("WM_DELETE_WINDOW", do_cancel)
root.mainloop()

try:
    root.destroy()
except Exception:
    pass

print(json.dumps({"closed": True}))
'''


def _show_processing_popup(message="正在处理音频，请稍候...", mode=""):
    """
    启动非阻塞的处理中弹窗子进程。

    返回:
        (close_fn, is_cancelled_fn)
        - close_fn()          — 关闭弹窗，等待进程退出
        - is_cancelled_fn()   — 检查用户是否点击了取消按钮
    """
    import tempfile as tmpfile
    import threading

    job_id = f'proc_{os.getpid()}_{int(time.time())}'
    flag_file = os.path.join(TEMP_ROOT, f'{job_id}_flag')
    cancel_file = os.path.join(TEMP_ROOT, f'{job_id}_cancel')

    try:
        os.makedirs(TEMP_ROOT, exist_ok=True)
    except Exception:
        pass

    # 清理可能残留的旧文件
    for f in [flag_file, cancel_file]:
        try:
            os.unlink(f)
        except Exception:
            pass

    with open(flag_file, 'w') as f:
        f.write('1')

    args = json.dumps({
        "flag_file": flag_file,
        "cancel_file": cancel_file,
        "message": message,
        "mode": mode,
    }, ensure_ascii=False)

    # 写入临时脚本
    with tmpfile.NamedTemporaryFile(mode='w', suffix='.py',
                                     delete=False, encoding='utf-8') as f:
        f.write(_PROCESSING_POPUP_CODE)
        script_path = f.name

    # 查找 Python（必须是带 tkinter 的那个）
    python_exe = _ui_python()
    if not python_exe:
        print("   [WARN] 无法启动处理弹窗: 没有可用的 tkinter 解释器")
        return (lambda: None, lambda: False)

    try:
        creationflags = subprocess.CREATE_NO_WINDOW
    except AttributeError:
        creationflags = 0

    proc = subprocess.Popen(
        [python_exe, script_path, args],
        creationflags=creationflags,
        env=_child_env(),
    )

    # 心跳线程：每 2 秒更新 flag 文件 mtime，证明父进程还活着
    heartbeat_stop = threading.Event()

    def heartbeat():
        while not heartbeat_stop.is_set():
            try:
                os.utime(flag_file, None)
            except Exception:
                break
            heartbeat_stop.wait(2.0)

    hb_thread = threading.Thread(target=heartbeat, daemon=True)
    hb_thread.start()

    def is_cancelled():
        """检查用户是否点击了取消按钮。"""
        return os.path.exists(cancel_file)

    def close_popup():
        """关闭弹窗：停止心跳 → 删除信号文件 → 等待子进程退出。"""
        heartbeat_stop.set()
        for f in [flag_file, cancel_file]:
            try:
                os.unlink(f)
            except Exception:
                pass
        try:
            proc.wait(timeout=4)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        try:
            os.unlink(script_path)
        except Exception:
            pass

    return (close_popup, is_cancelled)


def show_mode_selector(default_mode=None):
    """
    弹出 tkinter 窗口让用户选择处理模式（ttk 现代风格）。

    参数:
        default_mode: 预选模式 'fast' / 'quality' / 'vocals' / 'cinematic'。
                      为 None 时读取 config.json 的 "quality" 字段（读不到则用 fast）。

    返回:
        'fast' / 'quality' / 'vocals' / 'cinematic'，用户取消时为 None。
    """
    script = r'''
import sys, json, os
os.environ.setdefault('PYTHONIOENCODING', 'utf-8')

config = json.loads(sys.argv[1]) if len(sys.argv) > 1 else {}
default_mode = config.get('default', 'fast')

try:
    import tkinter as tk
    from tkinter import ttk
except ImportError:
    print(json.dumps({"mode": default_mode}))
    sys.exit(0)

# ── 弹窗位置记忆 ────────────────────────────────────────────
_UI_STATE = os.path.join(os.environ.get('LOCALAPPDATA', os.path.expanduser('~')),
                         'StemSaw', 'ui_state.json')


def _load_pos():
    try:
        with open(_UI_STATE, encoding='utf-8') as f:
            d = json.load(f)
        return int(d['x']), int(d['y'])
    except Exception:
        return None


def _save_pos(x, y):
    try:
        os.makedirs(os.path.dirname(_UI_STATE), exist_ok=True)
        with open(_UI_STATE, 'w', encoding='utf-8') as f:
            json.dump({'x': int(x), 'y': int(y)}, f)
    except Exception:
        pass


def _activate(win):
    """把弹窗带到最前：短暂置顶 + Win32 前台激活。

    弹窗由后台插件进程拉起，SetForegroundWindow 受 Windows 前台锁限制，
    单靠 lift/focus_force/topmost 抢不到前台（实测）。AttachThreadInput
    短暂挂到前台线程绕过限制，用完立即 detach。HWND 是 64 位，必须显式
    声明 argtypes/restype，否则句柄被截断。
    """
    try:
        win.deiconify()
        win.attributes('-topmost', True)
        win.update_idletasks()
        win.lift()
        win.focus_force()

        def _untop():
            try:
                win.attributes('-topmost', False)
            except Exception:
                pass

        win.after(1500, _untop)
    except Exception:
        pass
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.BringWindowToTop.argtypes = [wintypes.HWND]
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND,
                                                    ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD,
                                             wintypes.BOOL]
        kernel32.GetCurrentThreadId.restype = wintypes.DWORD
        hwnd = wintypes.HWND(int(str(win.frame()), 0))
        fg = user32.GetForegroundWindow()
        tid_fg = user32.GetWindowThreadProcessId(fg, None)
        tid_me = kernel32.GetCurrentThreadId()
        user32.BringWindowToTop(hwnd)
        if tid_fg and tid_me and tid_fg != tid_me:
            user32.AttachThreadInput(tid_fg, tid_me, True)
            try:
                user32.SetForegroundWindow(hwnd)
            finally:
                user32.AttachThreadInput(tid_fg, tid_me, False)
        else:
            user32.SetForegroundWindow(hwnd)
    except Exception:
        pass


def _place(win, w, h, vertical=0.5):
    sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
    p = _load_pos()
    if p:
        x = max(0, min(p[0], max(0, sw - w)))
        y = max(0, min(p[1], max(0, sh - h)))
    else:
        x, y = (sw - w) // 2, int((sh - h) * vertical)
    win.geometry('%dx%d+%d+%d' % (w, h, x, y))
    holder = {'after': None}

    def _on_conf(event):
        if event.widget is not win:
            return
        if holder['after']:
            try:
                win.after_cancel(holder['after'])
            except Exception:
                pass
        holder['after'] = win.after(400, lambda: _save_pos(win.winfo_x(), win.winfo_y()))

    win.bind('<Configure>', _on_conf, add='+')
    _activate(win)


# DPI 感知
try:
    import ctypes
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        ctypes.windll.user32.SetProcessDPIAware()
except Exception:
    pass

# ── Fluent 2 设计 token（Light 主题）────────────────────────
SURFACE   = "#FFFFFF"   # 卡片表面
SUBTLE    = "#F5F5F5"   # 悬停
TINT      = "#EBF3FC"   # 选中底（品牌浅色）
STROKE    = "#E0E0E0"   # 分隔/描边
STROKE2   = "#D1D1D1"   # 控件描边
BRAND     = "#0F6CBD"   # brandForeground1
BRAND_H   = "#115EA3"   # 悬停
TXT       = "#242424"   # neutralForeground1
SUB       = "#616161"   # neutralForeground2
WARN      = "#B4530A"   # 提醒色（琥珀，用于「未验证」这类提示）

FONT_UI   = 'Segoe UI'
FONT_CN   = 'Microsoft YaHei UI'


def _font(size, bold=False):
    return (FONT_CN, size, 'bold') if bold else (FONT_CN, size)


def rounded_button(parent, text, kind, command, width=96, height=32, radius=4):
    """Fluent 2 按钮：主按钮实心品牌色，次按钮白底细描边，圆角 4。"""
    primary = (kind == 'primary')
    fill_idle = BRAND if primary else SURFACE
    fill_hover = BRAND_H if primary else SUBTLE
    text_color = '#FFFFFF' if primary else TXT

    cv = tk.Canvas(parent, width=width, height=height, bg=SURFACE,
                   highlightthickness=0, bd=0, cursor='hand2')
    state = {'hover': False}

    def _round_rect(color, outline=None):
        r = radius
        cv.delete('all')
        cv.create_oval(0, 0, 2 * r, 2 * r, fill=color, outline=color)
        cv.create_oval(width - 2 * r - 1, 0, width - 1, 2 * r, fill=color, outline=color)
        cv.create_oval(0, height - 2 * r - 1, 2 * r, height - 1, fill=color, outline=color)
        cv.create_oval(width - 2 * r - 1, height - 2 * r - 1, width - 1, height - 1,
                       fill=color, outline=color)
        cv.create_rectangle(r, 0, width - r, height - 1, fill=color, outline=color)
        cv.create_rectangle(0, r, width - 1, height - r, fill=color, outline=color)
        if outline:
            cv.create_line(r, 0, width - r, 0, fill=outline)
            cv.create_line(r, height - 1, width - r, height - 1, fill=outline)
            cv.create_line(0, r, 0, height - r, fill=outline)
            cv.create_line(width - 1, r, width - 1, height - r, fill=outline)
            cv.create_arc(0, 0, 2 * r, 2 * r, start=90, extent=90, style='arc', outline=outline)
            cv.create_arc(width - 2 * r - 1, 0, width - 1, 2 * r, start=0, extent=90,
                          style='arc', outline=outline)
            cv.create_arc(0, height - 2 * r - 1, 2 * r, height - 1, start=180, extent=90,
                          style='arc', outline=outline)
            cv.create_arc(width - 2 * r - 1, height - 2 * r - 1, width - 1, height - 1,
                          start=270, extent=90, style='arc', outline=outline)

    def redraw():
        _round_rect(fill_hover if state['hover'] else fill_idle,
                    None if primary else STROKE2)
        cv.create_text(width // 2, height // 2, text=text, fill=text_color,
                       font=_font(10, bold=primary))

    cv.bind('<Button-1>', lambda e: command())
    cv.bind('<Enter>', lambda e: (state.update(hover=True), redraw()))
    cv.bind('<Leave>', lambda e: (state.update(hover=False), redraw()))
    redraw()
    return cv


def radio_dot(parent, size=20):
    """Fluent 2 单选圈：未选=1.5px 灰描边；选中=品牌色实心 + 白色内点。"""
    cv = tk.Canvas(parent, width=size, height=size, bg=SURFACE,
                   highlightthickness=0, bd=0)
    state = {'on': False}

    def set_on(on):
        state['on'] = on
        cv.delete('all')
        if on:
            cv.create_oval(1, 1, size - 1, size - 1, fill=BRAND, outline=BRAND)
            cv.create_oval(size * 0.32, size * 0.32, size * 0.68, size * 0.68,
                           fill='#FFFFFF', outline='#FFFFFF')
        else:
            cv.create_oval(1.5, 1.5, size - 1.5, size - 1.5, fill=SURFACE,
                           outline=SUB, width=1.5)
    set_on(False)
    cv.set_on = set_on
    return cv


root = tk.Tk()
root.title("音轨锯")
root.resizable(False, False)
root.configure(bg=SURFACE)
try:
    _dpi = root.winfo_fpixels('1i')
    root.tk.call('tk', 'scaling', _dpi / 72.0)
except Exception:
    try:
        root.tk.call('tk', 'scaling', 1.5)
    except Exception:
        pass

PAD = 24   # Fluent 对话框统一内边距

head = tk.Frame(root, bg=SURFACE)
head.pack(fill='x', padx=PAD, pady=(PAD, 8))
tk.Label(head, text='选择处理模式', bg=SURFACE, fg=TXT,
         font=_font(15, bold=True)).pack(anchor='w')
tk.Label(head, text='DaVinci Resolve 音频分离工具', bg=SURFACE, fg=SUB,
         font=_font(9)).pack(anchor='w', pady=(4, 0))

tk.Frame(root, bg=STROKE, height=1).pack(fill='x', padx=PAD, pady=(4, 4))

listwrap = tk.Frame(root, bg=SURFACE)
listwrap.pack(fill='x', padx=PAD)

var = tk.StringVar(value=default_mode)
# 乐器分离行内两档（fast / quality）的当前档位；初始跟随配置
sub_var = tk.StringVar(value=default_mode if default_mode in ('fast', 'quality') else 'fast')
rows = []
result = {"mode": default_mode, "cancelled": False}


def confirm_mode(mode):
    result.update({"mode": mode})
    root.quit()


def cancel():
    result["cancelled"] = True
    root.quit()


def refresh():
    cur = var.get()
    for parts in rows:
        sel = (cur in parts['modes'])
        bg = TINT if sel else SURFACE
        for w in parts['all']:
            try:
                w.configure(bg=bg)
            except Exception:
                pass
        parts['bar'].configure(bg=BRAND if sel else bg)
        parts['dot'].set_on(sel)
        try:
            parts['dot'].configure(bg=bg)
        except Exception:
            pass
        if parts.get('seg'):
            parts['seg']['paint_bg'](bg)
            parts['seg']['sync']()


def select(mode):
    var.set(mode)
    refresh()


def make_split(parent, items):
    """乐器分离的行内档位切换：小圆点 + 文案，点击即选定该档。"""
    box = tk.Frame(parent, bg=SURFACE)
    box.pack(side='left', padx=(18, 0))
    widgets = [box]
    segs = []

    def paint_bg(color):
        for w in widgets:
            try:
                w.configure(bg=color)
            except Exception:
                pass

    def sync():
        for value, set_on in segs:
            set_on(sub_var.get() == value)

    for idx, (value, label) in enumerate(items):
        cell = tk.Frame(box, bg=SURFACE, cursor='hand2')
        cell.pack(side='left', padx=(0 if idx == 0 else 16, 0))
        cv = tk.Canvas(cell, width=13, height=13, bg=SURFACE,
                       highlightthickness=0, bd=0, cursor='hand2')
        cv.pack(side='left')
        lbl = tk.Label(cell, text=label, bg=SURFACE, fg=SUB,
                       font=_font(9), cursor='hand2')
        lbl.pack(side='left', padx=(4, 0))

        def set_on(on, cv=cv, lbl=lbl):
            cv.delete('all')
            if on:
                cv.create_oval(1, 1, 12, 12, fill=BRAND, outline=BRAND)
                cv.create_oval(4.5, 4.5, 8.5, 8.5, fill='#FFFFFF', outline='#FFFFFF')
            else:
                cv.create_oval(2, 2, 11, 11, fill='', outline=SUB, width=1)
            lbl.configure(fg=BRAND if on else SUB)

        def pick(_e, v=value):
            sub_var.set(v)
            select(v)
            return 'break'

        def _hover(_e, lbl=lbl):
            lbl.configure(fg=BRAND)

        def _unhover(_e, v=value, lbl=lbl):
            lbl.configure(fg=BRAND if sub_var.get() == v else SUB)

        for w in (cell, cv, lbl):
            w.bind('<Button-1>', pick)
            w.bind('<Enter>', _hover)
            w.bind('<Leave>', _unhover)
            w.bind('<Double-Button-1>', lambda e: confirm_mode(sub_var.get()))
        widgets.extend([cell, cv, lbl])
        segs.append((value, set_on))
        set_on(False)

    return {'paint_bg': paint_bg, 'sync': sync, 'widgets': widgets}


def make_row(mode, title, desc, split=None):
    """一行模式选项。split 不为 None 时，该行代表一组模式（如 fast/quality），
    标题后紧跟小圆点档位切换。"""
    modes = tuple(v for v, _ in split) if split else (mode,)
    row = tk.Frame(listwrap, bg=SURFACE, cursor='hand2')
    row.pack(fill='x', pady=2)

    bar = tk.Frame(row, bg=SURFACE, width=3)
    bar.pack(side='left', fill='y')

    inner = tk.Frame(row, bg=SURFACE)
    inner.pack(side='left', fill='both', expand=True, padx=(13, 14), pady=(10, 10))

    top = tk.Frame(inner, bg=SURFACE)
    top.pack(fill='x')

    dot = radio_dot(top)
    dot.pack(side='left', padx=(0, 10))

    lbl_title = tk.Label(top, text=title, bg=SURFACE, fg=TXT, font=_font(10, bold=True))
    lbl_title.pack(side='left')

    seg = make_split(top, split) if split else None

    line2 = tk.Frame(inner, bg=SURFACE)
    line2.pack(fill='x', padx=(30, 0), pady=(2, 0))

    lbl_desc = tk.Label(line2, text=desc, bg=SURFACE, fg=SUB,
                        font=_font(9), anchor='w', justify='left')
    lbl_desc.pack(side='left')

    plain = [row, inner, top, line2, lbl_title, lbl_desc]
    all_widgets = plain + (seg['widgets'] if seg else [])

    parts = {'bar': bar, 'dot': dot, 'all': all_widgets, 'modes': modes, 'seg': seg}

    def is_sel():
        return var.get() in modes

    def paint(color):
        for w in all_widgets:
            try:
                w.configure(bg=color)
            except Exception:
                pass
        try:
            dot.configure(bg=color)
        except Exception:
            pass
        if seg:
            seg['paint_bg'](color)
        bar.configure(bg=BRAND if is_sel() else color)

    def on_enter(_e):
        if not is_sel():
            paint(SUBTLE)

    def on_leave(_e):
        if not is_sel():
            paint(SURFACE)

    def row_click(_e):
        select(sub_var.get() if split else mode)

    def double_confirm(_e):
        confirm_mode(sub_var.get() if split else mode)

    for w in plain + [bar, dot]:
        w.bind('<Button-1>', row_click)
        w.bind('<Double-Button-1>', double_confirm)
        w.bind('<Enter>', on_enter)
        w.bind('<Leave>', on_leave)

    rows.append(parts)


make_row('vocals', '人声分离', '输出人声 + 伴奏两轨 · BS-RoFormer 人声专用模型')
make_row('cinematic', '影视三轨', '对白 / 音乐 / 音效 · TIGER-DnR · 提纯片段音频')
make_row(('fast', 'quality'), '乐器分离', '4 声部（打击乐 / 贝斯 / 人声 / 其他）',
         split=[('fast', '快速'), ('quality', '品质')])

tk.Frame(root, bg=STROKE, height=1).pack(fill='x', padx=PAD, pady=(8, 0))

contact = tk.Frame(root, bg=SURFACE)
contact.pack(fill='x', padx=PAD, pady=(10, 2))
CONTACT_TEXT = '遇到问题或有其他想法，欢迎随时联系【铁牛1093149647@qq.com】'
probe = tk.Label(root, text=CONTACT_TEXT, font=_font(9))
cv_contact = tk.Canvas(contact, bg=SURFACE, highlightthickness=0, bd=0, height=18)
cv_contact.pack(fill='x')
_c_item1 = cv_contact.create_text(0, 9, text=CONTACT_TEXT, fill=BRAND,
                                  font=_font(9), anchor='w')
_c_item2 = cv_contact.create_text(0, 9, text=CONTACT_TEXT, fill=BRAND,
                                  font=_font(9), anchor='w', state='hidden')
_cstate = {'on': False, 'pos': 0, 'need': 0, 'gap': 48}


def _contact_tick():
    if not _cstate['on']:
        return
    cycle = _cstate['need'] + _cstate['gap']
    _cstate['pos'] += 1
    if _cstate['pos'] >= cycle:     # 两份文本同一帧对齐，回绕无跳动
        _cstate['pos'] -= cycle
    off = _cstate['pos']
    cv_contact.coords(_c_item1, -off, 9)
    cv_contact.coords(_c_item2, -off + cycle, 9)
    cv_contact.after(30, _contact_tick)


def _contact_layout(_e=None):
    avail = cv_contact.winfo_width()
    need = probe.winfo_reqwidth()
    if avail <= 1 or need <= 1:
        return
    _cstate['need'] = need
    if need <= avail:
        _cstate.update(on=False, pos=0)
        cv_contact.itemconfigure(_c_item2, state='hidden')
        cv_contact.coords(_c_item1, 0, 9)
    else:
        cv_contact.itemconfigure(_c_item2, state='normal')
        if not _cstate['on']:
            _cstate.update(on=True, pos=0)
            _contact_tick()


cv_contact.bind('<Configure>', _contact_layout)

foot = tk.Frame(root, bg=SURFACE)
foot.pack(fill='x', padx=PAD, pady=(10, PAD))

btn_primary = rounded_button(foot, '开始处理', 'primary',
                             lambda: confirm_mode(var.get()), width=104)
btn_primary.pack(side='right')
btn_cancel = rounded_button(foot, '取消', 'secondary', cancel, width=80)
btn_cancel.pack(side='right', padx=(0, 8))

root.protocol("WM_DELETE_WINDOW", cancel)
refresh()

root.update_idletasks()
w = max(root.winfo_reqwidth(), 460)
h = root.winfo_reqheight()
sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
_place(root, w, h, 0.25)

try:
    root.lift()
    root.focus_force()
except Exception:
    pass

root.mainloop()
try:
    root.destroy()
except Exception:
    pass

print(json.dumps(result))
'''

    # 默认模式优先取调用方参数，其次取 config.json 的 "quality"
    if default_mode not in ('fast', 'quality', 'vocals', 'cinematic'):
        try:
            default_mode = load_config().get('quality', 'fast')
        except Exception:
            default_mode = 'fast'
    if default_mode not in ('fast', 'quality', 'vocals', 'cinematic'):
        default_mode = 'fast'

    args = json.dumps({"default": default_mode}, ensure_ascii=False)
    data = _run_tkinter_dialog(script, args, timeout=1800)

    # 用户点了「取消」或关闭窗口
    if data and data.get('cancelled'):
        return None
    if data and data.get('mode') in ('fast', 'quality', 'vocals', 'cinematic'):
        return data['mode']

    # 超时 / 缺少 tkinter / 子进程失败：一律中止，绝不替用户决定模式。
    # _fatal_ui 走系统 MessageBox，不依赖 tkinter，任何环境都能弹出来。
    _fatal_ui(
        "模式选择窗口超时或不可用，本次已取消，未执行任何分离。\n\n"
        "可能原因：\n"
        "  · 窗口超过 30 分钟未操作，已自动关闭\n"
        "  · 弹窗被其它窗口挡住（检查任务栏是否有「音轨锯」）\n"
        "  · 运行环境缺少 tkinter（重新运行 setup.bat 可修复）\n\n"
        "重新运行插件即可再次选择。"
    )
    return None


def show_completion_popup(success, title, message):
    """
    弹出 ttk 现代风格通知窗口（成功/失败）。
    """
    script = r'''
import sys, json, os
os.environ.setdefault('PYTHONIOENCODING', 'utf-8')

info = json.loads(sys.argv[1])

try:
    import tkinter as tk
    from tkinter import ttk
except ImportError:
    print(json.dumps({"closed": True}))
    sys.exit(0)

# ── 弹窗位置记忆（跟随上一次的位置）─────────────────────
_UI_STATE = os.path.join(os.environ.get('LOCALAPPDATA', os.path.expanduser('~')),
                         'StemSaw', 'ui_state.json')


def _load_pos():
    try:
        with open(_UI_STATE, encoding='utf-8') as f:
            d = json.load(f)
        return int(d['x']), int(d['y'])
    except Exception:
        return None


def _save_pos(x, y):
    try:
        os.makedirs(os.path.dirname(_UI_STATE), exist_ok=True)
        with open(_UI_STATE, 'w', encoding='utf-8') as f:
            json.dump({'x': int(x), 'y': int(y)}, f)
    except Exception:
        pass


def _activate(win):
    """把弹窗带到最前：短暂置顶 + Win32 前台激活。

    弹窗由后台插件进程拉起，SetForegroundWindow 受 Windows 前台锁限制，
    单靠 lift/focus_force/topmost 抢不到前台（实测）。AttachThreadInput
    短暂挂到前台线程绕过限制，用完立即 detach。HWND 是 64 位，必须显式
    声明 argtypes/restype，否则句柄被截断。
    """
    try:
        win.deiconify()
        win.attributes('-topmost', True)
        win.update_idletasks()
        win.lift()
        win.focus_force()

        def _untop():
            try:
                win.attributes('-topmost', False)
            except Exception:
                pass

        win.after(1500, _untop)
    except Exception:
        pass
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.BringWindowToTop.argtypes = [wintypes.HWND]
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND,
                                                    ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD,
                                             wintypes.BOOL]
        kernel32.GetCurrentThreadId.restype = wintypes.DWORD
        hwnd = wintypes.HWND(int(str(win.frame()), 0))
        fg = user32.GetForegroundWindow()
        tid_fg = user32.GetWindowThreadProcessId(fg, None)
        tid_me = kernel32.GetCurrentThreadId()
        user32.BringWindowToTop(hwnd)
        if tid_fg and tid_me and tid_fg != tid_me:
            user32.AttachThreadInput(tid_fg, tid_me, True)
            try:
                user32.SetForegroundWindow(hwnd)
            finally:
                user32.AttachThreadInput(tid_fg, tid_me, False)
        else:
            user32.SetForegroundWindow(hwnd)
    except Exception:
        pass


def _place(win, w, h, vertical=0.5):
    sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
    p = _load_pos()
    if p:
        x = max(0, min(p[0], max(0, sw - w)))
        y = max(0, min(p[1], max(0, sh - h)))
    else:
        x, y = (sw - w) // 2, int((sh - h) * vertical)
    win.geometry('%dx%d+%d+%d' % (w, h, x, y))
    holder = {'after': None}

    def _on_conf(event):
        if event.widget is not win:
            return
        if holder['after']:
            try:
                win.after_cancel(holder['after'])
            except Exception:
                pass
        holder['after'] = win.after(400, lambda: _save_pos(win.winfo_x(), win.winfo_y()))

    win.bind('<Configure>', _on_conf, add='+')
    _activate(win)


# 开启 DPI 感知：否则 Windows 会把窗口整体拉伸，字体发虚
try:
    import ctypes
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)   # 每显示器 DPI 感知
    except Exception:
        ctypes.windll.user32.SetProcessDPIAware()
except Exception:
    pass

root = tk.Tk()
root.title("音轨锯")
root.resizable(False, False)
root.configure(bg='#FFFFFF')

try:
    _dpi = root.winfo_fpixels('1i')
    root.tk.call('tk', 'scaling', _dpi / 72.0)
except Exception:
    try:
        root.tk.call('tk', 'scaling', 1.5)
    except Exception:
        pass

# Fluent 2 (Light)
TXT2   = '#242424'
SUB2   = '#616161'
BRAND  = '#0F6CBD'
BRANDH = '#115EA3'
PAD    = 24

is_success = info.get("success", True)
accent = '#107C10' if is_success else '#C42B1C'


def _rounded_btn(parent, text, command, width=96, height=32, radius=4):
    cv = tk.Canvas(parent, width=width, height=height, bg='#FFFFFF',
                   highlightthickness=0, bd=0, cursor='hand2')
    state = {'hover': False}

    def draw():
        color = BRANDH if state['hover'] else BRAND
        cv.delete('all')
        r = radius
        cv.create_oval(0, 0, 2 * r, 2 * r, fill=color, outline=color)
        cv.create_oval(width - 2 * r - 1, 0, width - 1, 2 * r, fill=color, outline=color)
        cv.create_oval(0, height - 2 * r - 1, 2 * r, height - 1, fill=color, outline=color)
        cv.create_oval(width - 2 * r - 1, height - 2 * r - 1, width - 1, height - 1,
                       fill=color, outline=color)
        cv.create_rectangle(r, 0, width - r, height - 1, fill=color, outline=color)
        cv.create_rectangle(0, r, width - 1, height - r, fill=color, outline=color)
        cv.create_text(width // 2, height // 2, text=text, fill='#FFFFFF',
                       font=('Microsoft YaHei UI', 10, 'bold'))

    cv.bind('<Button-1>', lambda e: command())
    cv.bind('<Enter>', lambda e: (state.update(hover=True), draw()))
    cv.bind('<Leave>', lambda e: (state.update(hover=False), draw()))
    draw()
    return cv


body = tk.Frame(root, bg='#FFFFFF')
body.pack(fill='both', expand=True, padx=PAD, pady=PAD)

tk.Label(body, text=info.get("title", ""), bg='#FFFFFF', fg=TXT2,
         font=('Microsoft YaHei UI', 15, 'bold')).pack(anchor='w')

# 状态色短线（成功绿 / 失败红）
indicator = tk.Frame(body, bg=accent, width=28, height=3)
indicator.pack(anchor='w', pady=(8, 14))

for line in info.get("message", "").split('\n'):
    if line.strip():
        tk.Label(body, text=line, bg='#FFFFFF', fg=SUB2,
                 font=('Microsoft YaHei UI', 9), anchor='w', justify='left',
                 wraplength=400).pack(anchor='w', pady=2)

foot = tk.Frame(body, bg='#FFFFFF')
foot.pack(fill='x', pady=(18, 0))
btn_ok = _rounded_btn(foot, '确定', lambda: root.quit())
btn_ok.pack(side='right')

root.protocol("WM_DELETE_WINDOW", lambda: root.quit())

root.update_idletasks()
w = max(root.winfo_reqwidth(), 380)
h = root.winfo_reqheight()
sw = root.winfo_screenwidth()
sh = root.winfo_screenheight()
_place(root, w, h, 0.40)

root.mainloop()
try:
    root.destroy()
except Exception:
    pass

print(json.dumps({"closed": True}))
'''

    args = json.dumps({
        "success": success,
        "title": title,
        "message": message,
    }, ensure_ascii=False)
    _run_tkinter_dialog(script, args)




def _watermark():
    """从 config.json 读水印字样；空字符串表示不加"""
    try:
        raw = str(load_config().get('watermark', '') or '').strip()
    except Exception:
        raw = ''
    if not raw:
        return ''
    return re.sub(r'[^\w\-\.]', '', raw)[:24]






def extract_audio_from_source(source_path, output_dir):
    """
    从源文件中提取音频（使用 ffmpeg）。
    返回提取的 WAV 文件路径，或 None。
    """
    if not source_path or not os.path.isfile(source_path):
        return None

    os.makedirs(output_dir, exist_ok=True)
    output_path = os.path.join(output_dir, 'extracted_audio.wav')

    # 查找 ffmpeg
    ffmpeg_cmd = shutil.which('ffmpeg') or shutil.which('ffmpeg.exe')

    if ffmpeg_cmd:
        try:
            try:
                creationflags = subprocess.CREATE_NO_WINDOW
            except AttributeError:
                creationflags = 0
            subprocess.run(
                [ffmpeg_cmd, '-y', '-i', source_path,
                 '-vn', '-acodec', 'pcm_s24le', '-ar', '48000', output_path],
                capture_output=True, text=True, timeout=60, check=True,
                creationflags=creationflags,
            )
            return output_path
        except Exception as e:
            print(f"[WARN] ffmpeg 提取失败: {e}")

    # 如果是 WAV，直接复制
    if source_path.lower().endswith('.wav'):
        shutil.copy2(source_path, output_path)
        return output_path

    return None






def _is_within(path, parent):
    """判断 path 是否位于 parent 目录内（含 parent 自身）。"""
    try:
        p = os.path.normcase(os.path.abspath(path))
        parent = os.path.normcase(os.path.abspath(parent))
        return os.path.commonpath([p, parent]) == parent
    except Exception:
        return False


def _is_writable_dir(path):
    """目录不存在则创建，并实际写一个探针文件确认可写。"""
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, '.stemsaw_write_test')
        with open(probe, 'w', encoding='utf-8') as f:
            f.write('ok')
        os.remove(probe)
        return True
    except Exception:
        return False


def _pick_persistent_dir(clip, audio_file, temp_dir, subfolder='乐器拆解'):
    """
    选出分离结果的持久保存目录。

    关键约束: 输出目录必须落在临时作业目录之外。否则任务结束时的
    cleanup_temp() 会把已经导入媒体池的 WAV 一起删掉，时间线上的片段
    随即变成离线素材。

    优先级:
      1. 音频文件所在目录（源文件本身就是 wav/mp3 时最常见）
      2. 片段真正引用的源媒体所在目录（导出用的是临时渲染文件时）
      3. %USERPROFILE%/StemSaw（兜底，始终可写且用户找得到）
    """
    # 0. 配置里指定了固定输出目录，优先使用
    custom_out = str(_EARLY_CFG.get('output_dir', '') or '').strip()
    if custom_out:
        try:
            os.makedirs(custom_out, exist_ok=True)
            print(f"   [DIR] 使用配置的输出目录: {custom_out}")
            return custom_out
        except Exception as e:
            print(f"   [WARN] 配置的输出目录不可用（{custom_out}）：{e}")

    candidates = []

    if audio_file and os.path.isfile(audio_file):
        candidates.append(os.path.dirname(os.path.abspath(audio_file)))

    try:
        source_path = get_clip_info(clip).get('file_path', '') or ''
    except Exception:
        source_path = ''
    if source_path:
        candidates.append(os.path.dirname(os.path.abspath(source_path)))

    candidates.append(os.path.join(os.path.expanduser('~'), 'StemSaw'))

    for base in candidates:
        if not base:
            continue
        # 绝不落在临时目录里
        if _is_within(base, temp_dir) or _is_within(base, TEMP_ROOT):
            print(f"   [WARN] 该位置在临时目录内，跳过: {base}")
            continue
        target = os.path.join(base, subfolder)
        if _is_writable_dir(target):
            return target
        print(f"   [WARN] 目录不可写，改用下一个位置: {base}")

    fallback = os.path.join(os.path.expanduser('~'), 'StemSaw', subfolder)
    os.makedirs(fallback, exist_ok=True)
    return fallback






def run_audio_separation(input_audio, output_dir, max_stems=6, device='cuda',
                         shifts=5, overlap=0.5, quality_preset='fast',
                         cancel_check=None):
    """
    调用 audio_processor.py 执行音源分离。

    参数:
        max_stems:      最大 stem 数量 (默认: 6)
        device:         计算设备
        shifts:         随机移位增强
        overlap:        分块重叠率
        quality_preset: 品质预设 'fast' 或 'quality'
        cancel_check:   可调用对象，返回 True 表示用户请求取消

    返回:
        (success: bool, result: dict)
    """
    # 确定 Python 解释器
    if os.path.exists(VENV_PYTHON):
        python_exe = VENV_PYTHON
        print(f"使用虚拟环境 Python: {python_exe}")
    else:
        python_exe = sys.executable
        print(f"使用系统 Python: {python_exe}")
        print(f"   [WARN] 请确保已安装 demucs: pip install demucs")

    # 检查 audio_processor.py 是否存在
    if not os.path.exists(AUDIO_PROCESSOR):
        raise FileNotFoundError(
            f"找不到音频处理器: {AUDIO_PROCESSOR}\n"
            f"请确保 audio_processor.py 与主程序在同一目录。"
        )

    # 构建命令
    cmd = [
        python_exe, '-u',  # -u: 无缓冲输出（确保实时进度可见）
        AUDIO_PROCESSOR,
        input_audio,
        output_dir,
        '--max-stems', str(max_stems),
        '--device', device,
        '--shifts', str(shifts),
        '--overlap', str(overlap),
    ]
    # 添加品质预设
    if quality_preset:
        cmd.extend(['--preset', quality_preset])

    print(f"\n⚙ 执行分离命令...")
    print(f"   解释器: {python_exe}")
    print(f"   {(os.path.basename(input_audio))} → {output_dir}")

    # 运行（使用 Popen 实现实时进度输出）
    try:
        # 构建环境变量，强制 UTF-8 编码 + Hugging Face 镜像
        # _child_env 剥掉 PYTHONHOME/PYTHON3HOME，防止 venv 子进程被污染
        proc_env = _child_env()
        proc_env['PYTHONIOENCODING'] = 'utf-8'
        proc_env['PYTHONUTF8'] = '1'
        proc_env['HF_ENDPOINT'] = os.environ.get('HF_ENDPOINT', 'https://hf-mirror.com')
        proc_env['HF_HUB_ENABLE_HF_TRANSFER'] = '0'
        proc_env['HF_HUB_DISABLE_SYMLINKS'] = '1'
        proc_env['HF_HUB_DISABLE_PROGRESS_BARS'] = '0'

        # 人声模式是否附带伴奏轨（config.json: vocals_instrumental，默认 true）
        try:
            _inst_on = load_config().get('vocals_instrumental', True)
        except Exception:
            _inst_on = True
        proc_env['STEMSAW_INSTRUMENTAL'] = '1' if _inst_on else '0'

        # 隐藏 python.exe 控制台窗口（Windows）
        try:
            creationflags = subprocess.CREATE_NO_WINDOW
        except AttributeError:
            creationflags = 0

        process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            encoding='utf-8',
            errors='replace',
            env=proc_env,
            cwd=SCRIPT_DIR,
            creationflags=creationflags,
        )

        output_lines = []
        last_progress_line = 0

        for line in process.stdout:
            line_stripped = line.rstrip()

            # 每行输出都检查取消（配合逐块进度，最迟 1 个分块内生效）
            if cancel_check:
                try:
                    if cancel_check():
                        print(f"\n   [CANCEL] 用户取消处理，正在终止...")
                        try:
                            process.kill()
                        except Exception:
                            pass
                        return False, {
                            'error': '用户取消处理',
                            'cancelled': True,
                        }
                except Exception:
                    pass

            # 进度/状态输出
            if line_stripped:
                show = False
                lower = line_stripped.lower()
                # 重要信息：错误、警告、模型下载、完成
                if any(kw in lower for kw in
                       ['error', 'fail', 'warning', '完成', 'model',
                        'result_json', 'success', 'downloading', 'fetch',
                        'loading', 'separat']):
                    show = True
                # 进度条 100%
                elif '100%' in line_stripped:
                    show = True
                # 非进度条的关键行
                elif '%' not in line_stripped:
                    show = True
                # 每 100 行也输出一次防止看起来卡死
                elif len(output_lines) - last_progress_line > 100:
                    print(f"   ... 处理中 (可能正在下载模型) ...")
                    last_progress_line = len(output_lines)

                if show:
                    print(f"   {line_stripped}")

            output_lines.append(line)

        process.wait(timeout=900)

        stdout = ''.join(output_lines)

        if process.returncode != 0:
            print(f"   [FAIL] 处理器返回错误码: {process.returncode}")
            return False, {'error': f'处理器异常退出 (code={process.returncode})',
                           'stdout': stdout[-1000:]}

        # 提取 JSON 结果
        json_match = re.search(
            r'__RESULT_JSON_START__\s*(.*?)\s*__RESULT_JSON_END__',
            stdout, re.DOTALL
        )

        if json_match:
            result_data = json.loads(json_match.group(1))
            return result_data.get('success', False), result_data
        else:
            # 尝试解析整个输出为 JSON
            try:
                result_data = json.loads(stdout.strip())
                return result_data.get('success', False), result_data
            except json.JSONDecodeError:
                print(f"[WARN] 无法解析处理器输出")
                # 输出最后 500 字符用于调试
                print(f"   stdout (最后500字符): {stdout[-500:]}")
                return False, {'error': '无法解析输出', 'stdout': stdout[-1000:]}

    except subprocess.TimeoutExpired:
        try:
            process.kill()
        except Exception:
            pass
        return False, {'error': '处理超时（超过10分钟）'}
    except FileNotFoundError:
        return False, {'error': f'找不到 Python 解释器: {python_exe}'}
    except Exception as e:
        return False, {'error': str(e)}






# ═══════════════════════════════════════════════════════════════
#  主程序
# ═══════════════════════════════════════════════════════════════

class _TeeStream:
    """把 stdout 同时写到控制台和日志文件，便于事后排查。"""
    def __init__(self, *streams):
        self.streams = streams

    def write(self, data):
        for s in self.streams:
            try:
                s.write(data)
                s.flush()
            except Exception:
                pass
        return len(data)

    def flush(self):
        for s in self.streams:
            try:
                s.flush()
            except Exception:
                pass


LOG_DIR = os.path.join(os.environ.get('LOCALAPPDATA', os.path.expanduser('~')),
                       'StemSaw', 'logs')
LOG_FILE = os.path.join(LOG_DIR, 'last_run.log')


def _start_logging():
    """把 stdout/stderr 复制一份到 %LOCALAPPDATA%\\StemSaw\\logs\\last_run.log"""
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        f = open(LOG_FILE, 'w', encoding='utf-8', buffering=1)
        sys.stdout = _TeeStream(sys.__stdout__, f)
        sys.stderr = _TeeStream(sys.__stderr__, f)
        print(f"[LOG] 日志文件: {LOG_FILE}")
        # 文件是 'w' 打开的，把导入阶段的早期日志补回来
        for line in _BOOT_LINES:
            print(line)
        return f
    except Exception:
        return None


def main():
    """"主程序入口。"""
    if _HOST == 'premiere':
        # M5：PR 全流程编排（面板 spawn → 分离 → 契约 B → 面板回插 → 契约 C）。
        # 入口参数（--clip-json / --out-dir）由 flow_premiere.run() 解析；
        # 这里不做任何达芬奇连接，也不改 resolve 分支的任何行为。
        _boot_log('PR 宿主：进入 flow_premiere 编排')
        try:
            import flow_premiere
        except Exception as e:
            _fatal_ui('Premiere 适配模块加载失败：%s\n\n'
                      '请确认 flow_premiere.py / host_premiere.py 与 StemSaw.py 在同一目录。' % e)
            return 1
        return flow_premiere.run(sys.modules[__name__], sys.argv[1:])
    if _HOST != 'resolve':
        _fatal_ui(f'未知的宿主参数：{_HOST}\n\n可用值：resolve（默认）、premiere')
        return 1
    _log_handle = _start_logging()
    print("\n" + "=" * 60)
    print(f"  音轨锯 v{VERSION} · viola")
    print("=" * 60 + "\n")

    # ─── 1. 连接 Resolve ──────────────────────────────────
    resolve = get_resolve()
    if not resolve:
        show_ui_dialog(
            None,
            "[FAIL] 错误",
            "无法连接到 DaVinci Resolve。\n\n"
            "从 v4.17.1 起，插件改为「独立进程」连接达芬奇，因此必须打开这个开关：\n\n"
            "  达芬奇 首选项 → 系统 → 常规 → 外部脚本 → 选「本地」\n\n"
            "打开后完全退出达芬奇（关掉窗口不算），再重新打开。\n\n"
            "如果已经开了还是不行，请检查：\n"
            "  1. 达芬奇正在运行，且当前有打开的项目\n"
            "  2. 是从 工作区 → 脚本 → 音轨锯 启动的"
        )
        return 1

    print("[OK] 已连接到 DaVinci Resolve")

    # ─── 2. 获取项目和Timeline ─────────────────────────────
    project = get_current_project(resolve)
    if not project:
        show_ui_dialog(
            resolve,
            "[FAIL] 错误",
            "没有打开的项目。\n请先打开一个项目。"
        )
        return 1

    print(f"[DIR] 当前项目: {project.GetName()}")

    timeline = get_current_timeline(project)
    if not timeline:
        show_ui_dialog(
            resolve,
            "[FAIL] 错误",
            "没有当前时间线。\n请先创建或打开一个时间线。"
        )
        return 1

    print(f"当前时间线: {timeline.GetName()}")

    media_pool = get_media_pool(project)
    if not media_pool:
        show_ui_dialog(
            resolve,
            "[FAIL] 错误",
            "无法访问媒体池。"
        )
        return 1

    # ─── 3. 模式选择 (tkinter 弹窗) ────────────────────────
    quality_config = show_mode_selector()
    if quality_config is None:
        print("⏹ 用户取消操作")
        return 0

    if quality_config == 'cinematic':
        quality_preset = 'cinematic'
        max_stems = 3
        mode_desc = "影视三轨（对白 / 音乐 / 音效）"
    elif quality_config == 'vocals':
        quality_preset = 'vocals'
        max_stems = 2
        mode_desc = "人声分离（人声 + 伴奏）"
    elif quality_config in ('quality', 'high', 'hq'):
        quality_preset = 'quality'
        max_stems = 4
        mode_desc = "高品质 4 声部"
    else:
        quality_preset = 'fast'
        max_stems = 4
        mode_desc = "快速 4 声部"

    print(f"[MODE] {mode_desc}")

    # ─── 3.5. Demucs 可用性预检（仅 demucs 兜底路径需要）────
    if quality_preset not in ('vocals', 'cinematic'):
        demucs_ok, demucs_msg = _check_demucs_available()
        if not demucs_ok:
            print(f"\n[FAIL] Demucs 环境检测失败!\n   {demucs_msg}")
            show_completion_popup(
                success=False,
                title="环境检测失败",
                message=f"音轨锯运行环境未就绪。\n\n{demucs_msg}"
            )
            return 1
        print(f"[ENV] {demucs_msg}")
    else:
        print("[ENV] 该模式不需要 Demucs，跳过检测")

    # ─── 4. 获取播放头下片段并选择 ─────────────────────────
    all_clips = get_clips_at_playhead(timeline)
    if not all_clips:
        show_completion_popup(
            success=False,
            title="未找到音频片段",
            message="播放头位置未找到音频片段。\n\n请将播放头移到目标音频片段上方后重试。"
        )
        return 1

    # 多个片段 → 弹出 tkinter 窗口；单个 → 直接使用
    clip, orig_track_index = select_clip(all_clips)

    if clip is None:
        print("\n⏹ 已取消，本次不做任何分离")
        show_completion_popup(
            success=True,
            title="已取消",
            message="你取消了片段选择，本次未执行分离。\n\n重新运行插件即可再次选择。"
        )
        return 0

    clip_name = all_clips[0][2]
    clip_start_frame = all_clips[0][3]
    clip_end_frame = 0
    for c, tk, n, s in all_clips:
        if c == clip:
            clip_name = n
            clip_start_frame = s
            try:
                clip_end_frame = c.GetEnd()
            except Exception:
                clip_end_frame = s + 1
            break

    print(f"\n[CLIP] 选中: {clip_name} (A{orig_track_index})")
    print(f"   帧范围: {clip_start_frame}→{clip_end_frame}")
    print(f"   {mode_desc}")
    print(f"   开始处理...")

    # 保存当前播放头位置，导入后恢复
    saved_timecode = None
    try:
        saved_timecode = timeline.GetCurrentTimecode()
    except Exception:
        pass

    # ─── 6. 导出 → 分离 → 导入 ─────────────────────────────
    # 弹出处理中窗口（返回关闭函数 + 取消检查函数）
    close_processing_popup, is_cancelled = _show_processing_popup(
        f"素材：{clip_name}", mode=mode_desc
    )

    timestamp = int(time.time())
    temp_dir = os.path.join(TEMP_ROOT, f'job_{timestamp}')
    os.makedirs(temp_dir, exist_ok=True)

    _wm_now = _watermark()
    print(f"[WM] 输出水印: {_wm_now if _wm_now else '关闭'}")

    # 准备音频：片段若整段使用源文件，直接读源文件，避免多余的渲染导出
    print(f"\n[PREP] 准备音频…")
    audio_file = None
    direct_reason = ''
    _path = ''
    try:
        from source_direct import should_use_source
    except Exception:
        should_use_source = None

    if should_use_source is not None:
        try:
            _info = get_clip_info(clip)
            _path = (_info or {}).get('file_path', '') or ''
            _pool = clip.GetMediaPoolItem()
            _props = _pool.GetClipProperty() if _pool else {}

            # 用 Left/Right offset 判断"是否整段使用"：
            # 源总帧数 = 左偏移 + 片段时长 + 右偏移，两边偏移都为 0 即未裁剪。
            # （音频素材的 Frames 属性常为空，不能依赖它）
            _dur = int(clip.GetDuration())
            try:
                _left = int(clip.GetLeftOffset())
            except Exception:
                _left = 0
            try:
                _right = int(clip.GetRightOffset())
            except Exception:
                _right = 0
            _total = _left + _dur + _right

            _type = str(_props.get('Type', '') or '').strip()
            if _type and _type.lower() != 'audio':
                direct_reason = f'媒体类型为 {_type}（非纯音频）'
            else:
                _ok, direct_reason = should_use_source(_path, _left, _dur, _total)
                if _ok:
                    audio_file = _path
                    print(f"[PREP] 直接使用源文件，跳过导出: {os.path.basename(_path)}")
        except Exception as e:
            direct_reason = f'检查失败: {e}'
            should_use_source = None

    if not audio_file:
        # ① 先用 ffmpeg 按片段范围抽取：不走 Resolve 渲染，通常 0.2–2 秒
        try:
            from ffmpeg_tools import extract_audio as _ff_extract
        except Exception:
            _ff_extract = None

        if _ff_extract is not None and _path and os.path.isfile(_path):
            _off_s, _dur_s = _clip_range_seconds(clip, timeline, _props)
            if _off_s is not None and _dur_s:
                _t_ff = time.time()
                _dst = os.path.join(temp_dir, 'clip_audio.wav')
                _got = _ff_extract(_path, _dst, start_s=_off_s, dur_s=_dur_s)
                if _got:
                    audio_file = _got
                    print(f"[PREP] ffmpeg 抽取完成 {time.time() - _t_ff:.1f}s "
                          f"（起点 {_off_s:.3f}s，时长 {_dur_s:.3f}s）")
                else:
                    print("[PREP] ffmpeg 抽取失败，回退 Resolve 渲染")

        # ② 兜底：Resolve 渲染导出
        if not audio_file:
            if direct_reason:
                print(f"[PREP] 走导出（{direct_reason}）")
            audio_file = export_timeline_audio(project, timeline, clip, temp_dir)
            if not audio_file and _path:
                audio_file = extract_audio_from_source(_path, temp_dir)

    if not audio_file or not os.path.isfile(audio_file):
        show_completion_popup(
            success=False,
            title="导出失败",
            message="无法导出音频。\n\n请检查片段是否有音频轨道。"
        )
        close_processing_popup()
        cleanup_temp(temp_dir)
        return 1

    print(f"[OK] {os.path.getsize(audio_file) / (1024 * 1024):.1f} MB")

    # 分离
    print(f"\n[PROC] 分离…")
    separation_dir = os.path.join(temp_dir, 'separated')
    os.makedirs(separation_dir, exist_ok=True)

    start_time = time.time()
    success, result = run_audio_separation(
        input_audio=audio_file, output_dir=separation_dir,
        max_stems=max_stems, device='cuda', shifts=5, overlap=0.5,
        quality_preset=quality_preset,
        cancel_check=is_cancelled,
    )
    elapsed = time.time() - start_time

    if not success:
        cancelled = result.get('cancelled', False)
        if cancelled:
            show_completion_popup(
                success=False,
                title="已取消",
                message="处理已被用户取消。\n\n未完成任何更改，可以重新选择音频处理。"
            )
        else:
            show_completion_popup(
                success=False,
                title="分离失败",
                message=f"乐器分离过程出错:\n\n{result.get('error', '未知')}\n\n"
                        f"请检查:\n"
                        f"  1. 是否已运行 setup.bat 安装依赖\n"
                        f"  2. demucs 是否在虚拟环境中正确安装"
            )
        close_processing_popup()
        cleanup_temp(temp_dir)
        return 1

    stems = result.get('stems', [])
    if not stems:
        close_processing_popup()
        show_completion_popup(
            success=False,
            title="未检测到乐器",
            message="音源分离完成，但未检测到可识别的乐器。\n\n请尝试使用其他音频素材。"
        )
        cleanup_temp(temp_dir)
        return 1

    print(f"\n[OK] 分离完成! 耗时: {elapsed:.0f} 秒")
    for i, stem in enumerate(stems, 1):
        print(f"   {i}. {stem.get('instrument', '未知')}")

    # 导入
    print(f"\n[IMPORT] 导入时间线…")
    # 分离结果必须保存到临时目录之外，否则 cleanup_temp() 会连带删除
    persistent_dir = _pick_persistent_dir(clip, audio_file, temp_dir)
    print(f"[DIR] 分离结果保存到: {persistent_dir}")

    imported_count, imported_names = import_all_stems_to_timeline(
        resolve, project, timeline, media_pool,
        stems, persistent_dir, clip_start_frame,
        clip_end_frame,
        start_track=orig_track_index + 1,
        original_clip_name=clip_name,
    )

    # 关闭处理中弹窗
    close_processing_popup()

    # ─── 7. 恢复播放头位置和原始轨道焦点 ────────────────────
    if saved_timecode:
        try:
            timeline.SetCurrentTimecode(saved_timecode)
            print(f"\n[OK] 播放头已恢复到原始位置: {saved_timecode}")
        except Exception:
            pass

    # 尝试重新聚焦原始片段（抵消 AppendToTimeline 的自动选择）
    # 遍历所有音频轨道找到原始片段
    target_item = None
    target_tk = None
    try:
        for tk in range(1, timeline.GetTrackCount('audio') + 1):
            items = timeline.GetItemListInTrack('audio', tk)
            for item in items:
                if (item.GetStart() <= clip_start_frame <= item.GetEnd() and
                        item.GetName() == clip_name):
                    target_item = item
                    target_tk = tk
                    break
            if target_item:
                break
    except Exception:
        pass

    if target_item:
        try:
            # 方法1: 通过 flag 操作 "触碰" 原始片段
            target_item.AddFlag('Blue')
            target_item.DeleteFlag('Blue')
            print(f"[OK] 轨道焦点已恢复到 A{target_tk} ({clip_name})")
        except Exception:
            pass
        try:
            # 方法2: 再次设置播放头确保 UI 刷新
            timeline.SetCurrentTimecode(saved_timecode)
        except Exception:
            pass

    # ─── 8. 清理 ──────────────────────────────────────────
    cleanup_temp(temp_dir)

    # ─── 9. 完成通知 ──────────────────────────────────────
    print(f"\n{'='*60}")
    print(f"  [OK] 完成! 导入 {imported_count}/{len(stems)} 个乐器轨道")
    print(f"  耗时: {elapsed:.0f} 秒")
    print(f"{'='*60}")

    if imported_count > 0:
        show_completion_popup(
            success=True,
            title="乐器拆解完成",
            message=f"成功分离并导入 {imported_count} 个乐器轨道:\n\n" +
                    "\n".join(f"  • {n}" for n in imported_names) +
                    f"\n\n总耗时: {elapsed:.0f} 秒\n"
                    f"已自动避开有音频的轨道"
        )
    else:
        show_completion_popup(
            success=False,
            title="导入失败",
            message=f"分离成功但所有轨道导入失败。\n\n"
                    f"分离的文件已保存到:\n{persistent_dir}\n\n请手动导入。"
        )

    return 0


def cleanup_temp(temp_dir):
    """清理临时文件和缓存。"""
    if temp_dir and os.path.exists(temp_dir):
        try:
            shutil.rmtree(temp_dir, ignore_errors=True)
            print(f"   [OK] 已清理: {temp_dir}")
        except Exception as e:
            print(f"   [WARN] 清理失败: {e}")

    # 清理根临时目录中的旧作业 (保留1小时内)
    if os.path.exists(TEMP_ROOT):
        try:
            now = time.time()
            for item in os.listdir(TEMP_ROOT):
                item_path = os.path.join(TEMP_ROOT, item)
                try:
                    mtime = os.path.getmtime(item_path)
                    if now - mtime > 3600:  # 1小时以上
                        if os.path.isdir(item_path):
                            shutil.rmtree(item_path, ignore_errors=True)
                        else:
                            os.remove(item_path)
                except Exception:
                    pass
        except Exception:
            pass


def cleanup_all_temp():
    """清理所有临时文件（强制清理）。"""
    if os.path.exists(TEMP_ROOT):
        # 只删 job_* 作业目录，不整棵删掉（temp_dir 可能是用户指定目录）
        removed = 0
        try:
            for item in os.listdir(TEMP_ROOT):
                if not item.startswith('job_'):
                    continue
                target = os.path.join(TEMP_ROOT, item)
                if os.path.isdir(target):
                    shutil.rmtree(target, ignore_errors=True)
                else:
                    try:
                        os.remove(target)
                    except Exception:
                        pass
                removed += 1
            print(f"[CLEAN] 已清理 {removed} 个临时作业目录")
        except Exception:
            pass

    # 清理 PyTorch 缓存
    try:
        torch_cache = os.path.join(os.path.expanduser('~'), '.cache', 'torch')
        # 不删除模型，只清理临时文件
        if os.path.exists(torch_cache):
            for root, dirs, files in os.walk(torch_cache):
                for f in files:
                    if f.endswith('.tmp') or f.endswith('.lock'):
                        try:
                            os.remove(os.path.join(root, f))
                        except Exception:
                            pass
    except Exception:
        pass


# ─── 入口点 ──────────────────────────────────────────────────

if __name__ == '__main__':
    try:
        exit_code = main()
    except SystemExit:
        raise
    except Exception:
        import traceback
        traceback.print_exc()
        exit_code = 1
    sys.exit(exit_code)
