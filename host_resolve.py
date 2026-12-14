#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
音轨锯 · DaVinci Resolve 宿主适配器（M0）
==========================================
自 StemSaw.py v4.17.4 原样抽出：fusionscript 发现/连接/自愈、播放头片段识别、
片段信息、时间线音频导出、空轨查找/建轨、回插与上色、Fusion 对话框。
除 connect_dvr() 包装与 _watermark 回调外，函数体与原版逐字一致。
"""

import os
import sys
import time
import shutil
import importlib
import re

from host_base import _BOOT_LOG, _boot_log, _fatal_ui

# 核心模块引用（StemSaw 导入时 bind_core 注入），仅用于回调水印等核心逻辑，
# 避免 host_resolve ↔ StemSaw 循环导入。
_core = None


def bind_core(core_module):
    global _core
    _core = core_module


def _watermark():
    if _core is None:
        raise RuntimeError('host_resolve 未绑定核心模块（bind_core）')
    return _core._watermark()


def _safe_call(obj, method_name, *args, **kwargs):
    """安全调用对象方法——仅当方法存在且可调用时执行。兼容不同 Resolve 版本。"""
    method = getattr(obj, method_name, None)
    if callable(method):
        return method(*args, **kwargs)
    return None


# ─── 达芬奇脚本接口定位（自动修复 fusionscript.dll 路径）──────
_SKIP_DIRS = {
    'windows', 'program files', 'program files (x86)', 'programdata',
    '$recycle.bin', 'system volume information', 'appdata', 'node_modules',
    '.git', '.cache', 'recovery', 'perflogs',
}


def _resolve_api_dir():
    """返回 Resolve 脚本 API 目录（跨用户共享的那份）。"""
    candidates = [
        os.path.join(os.environ.get('PROGRAMDATA', r'C:\ProgramData'),
                     'Blackmagic Design', 'DaVinci Resolve', 'Support',
                     'Developer', 'Scripting'),
        os.path.join(os.environ.get('PROGRAMDATA', r'C:\ProgramData'),
                     'Blackmagic Design', 'DaVinci Resolve',
                     'Developer', 'Scripting'),
    ]
    for c in candidates:
        if os.path.isdir(c):
            return c
    return None


def _fixed_drive_roots():
    if os.name != 'nt':
        return []
    try:
        import ctypes
        get_type = ctypes.windll.kernel32.GetDriveTypeW
    except Exception:
        return []
    roots = []
    for letter in 'CDEFGHIJKLMNOPQRSTUVWXYZ':
        root = letter + ':\\'
        try:
            # 3 = 本地固定磁盘，排除光驱 / 网络盘 / U 盘
            if os.path.exists(root) and get_type(root) == 3:
                roots.append(root)
        except Exception:
            continue
    return roots


def _running_process_dirs(names):
    """查正在运行的进程里、进程名命中 names 的可执行文件所在目录。

    纯 ctypes 实现，不依赖 psutil。达芬奇可能装在任意位置，而磁盘上
    可能存着安装目录的副本（本机 D 盘根目录就有一份完整副本），
    所以"正在运行的那个"才是最可靠的判据。
    """
    if os.name != 'nt':
        return []
    names = {n.lower() for n in names}
    dirs = []
    try:
        import ctypes
        from ctypes import wintypes
    except Exception:
        return []

    TH32CS_SNAPPROCESS = 0x00000002
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    MAX_PATH = 260

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [('dwSize', wintypes.DWORD),
                    ('cntUsage', wintypes.DWORD),
                    ('th32ProcessID', wintypes.DWORD),
                    ('th32DefaultHeapID', ctypes.POINTER(ctypes.c_ulong)),
                    ('th32ModuleID', wintypes.DWORD),
                    ('cntThreads', wintypes.DWORD),
                    ('th32ParentProcessID', wintypes.DWORD),
                    ('pcPriClassBase', ctypes.c_long),
                    ('dwFlags', wintypes.DWORD),
                    ('szExeFile', wintypes.WCHAR * MAX_PATH)]

    k32 = ctypes.windll.kernel32
    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == -1:
        return []
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = k32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            exe_name = (entry.szExeFile or '').lower()
            if exe_name in names:
                handle = k32.OpenProcess(
                    PROCESS_QUERY_LIMITED_INFORMATION, False, entry.th32ProcessID)
                if handle:
                    try:
                        buf = ctypes.create_unicode_buffer(32768)
                        size = wintypes.DWORD(32768)
                        if k32.QueryFullProcessImageNameW(
                                handle, 0, buf, ctypes.byref(size)):
                            dirs.append(os.path.dirname(buf.value))
                    finally:
                        k32.CloseHandle(handle)
            ok = k32.Process32NextW(snap, ctypes.byref(entry))
    except Exception:
        return dirs
    finally:
        k32.CloseHandle(snap)
    return dirs


def _score_resolve_dir(path):
    """候选目录"像不像达芬奇安装目录"的评分，0 = 不像。

    只凭 fusionscript.dll 判断会误判——磁盘根目录或备份目录里可能存着安装
    目录的副本，会被当成安装目录。所以再叠加 Resolve.exe / 目录名权重。
    """
    if not path:
        return 0
    try:
        if not os.path.isfile(os.path.join(path, 'fusionscript.dll')):
            return 0
        score = 1
        if os.path.isfile(os.path.join(path, 'Resolve.exe')):
            score += 4              # 有主程序，基本可以确定
        if os.path.isfile(os.path.join(path, 'fuscript.exe')):
            score += 2              # 有脚本宿主
        try:
            base = os.path.basename(os.path.normpath(path)).lower()
        except Exception:
            base = ''
        if 'resolve' in base or 'davinci' in base or '达芬奇' in base:
            score += 1
        return score
    except Exception:
        return 0


def _find_fusionscript():
    """定位达芬奇安装目录（以 fusionscript.dll 为准，按特征评分取最高）。

    官方模块 DaVinciResolveScript.py 把默认安装路径写死了；达芬奇装在别的
    盘时 DLL 加载会失败。找到真实安装目录后写进 RESOLVE_SCRIPT_LIB，
    官方模块会优先读这个变量。
    """
    env_lib = (os.environ.get('RESOLVE_SCRIPT_LIB') or '').strip().strip('"')
    if env_lib and os.path.isfile(env_lib):
        return os.path.dirname(env_lib)

    # ① 正在运行的 Resolve.exe / fuscript.exe 所在目录 —— 最可靠
    for d in _running_process_dirs(('Resolve.exe', 'fuscript.exe')):
        if _score_resolve_dir(d):
            _boot_log(f'从运行中的进程定位到安装目录: {d}')
            return d

    # ② 正在达芬奇内部运行：脚本宿主 fuscript.exe 就在安装目录里
    try:
        host_dir = os.path.dirname(os.path.abspath(sys.executable))
        if _score_resolve_dir(host_dir):
            return host_dir
    except Exception:
        pass

    # ③ 默认安装路径 + ④ 各本地磁盘的根目录与一级子目录
    #    （覆盖 D 盘 DFQ、达芬奇 这类自定义安装）
    candidates = []
    for pf in (os.environ.get('PROGRAMFILES'),
               os.environ.get('PROGRAMFILES(X86)')):
        if pf:
            candidates.append(os.path.join(pf, 'Blackmagic Design',
                                           'DaVinci Resolve'))

    for root in _fixed_drive_roots():
        candidates.append(root)
        try:
            names = os.listdir(root)
        except Exception:
            continue
        for name in names:
            low = name.lower()
            if low in _SKIP_DIRS or low.startswith('$'):
                continue
            candidates.append(os.path.join(root, name))

    best, best_score = None, 0
    for d in candidates:
        s = _score_resolve_dir(d)
        if s > best_score:
            best, best_score = d, s
    if best:
        _boot_log(f'定位到达芬奇安装目录（评分 {best_score}）: {best}')
    return best


def _heal_resolve_env():
    """补齐环境变量并挂好 Modules 路径。返回是否找到了 DLL。"""
    # fusionscript.dll 初始化时靠 PYTHON3HOME / 注册表 PythonCore 定位 Python
    # home；无系统 Python 的机器上注册表没有可用信息，DLL 会初始化失败
    # （SystemError: initialization of fusionscript failed...）。
    # 只设 PYTHON3HOME（fusionscript 私有变量，CPython 不读它），不设
    # PYTHONHOME——后者会被子进程里的系统 Python / venv 继承并导致其崩溃。
    try:
        host_dir = os.path.dirname(os.path.abspath(sys.executable))
        if os.path.isfile(os.path.join(host_dir, 'python3.dll')):
            if os.environ.get('PYTHON3HOME') != host_dir:
                os.environ['PYTHON3HOME'] = host_dir
                _boot_log(f'PYTHON3HOME -> {host_dir}')
    except Exception:
        pass

    api = _resolve_api_dir()
    lib_dir = _find_fusionscript()

    # 残留的旧值可能指向已卸载的旧版达芬奇，验证有效才沿用，否则覆盖
    old_api = (os.environ.get('RESOLVE_SCRIPT_API') or '').strip().strip('"')
    if old_api and os.path.isfile(os.path.join(old_api, 'Modules',
                                               'DaVinciResolveScript.py')):
        api = old_api
    elif old_api:
        _boot_log(f'RESOLVE_SCRIPT_API 旧值无效，已覆盖: {old_api}')

    if api:
        os.environ['RESOLVE_SCRIPT_API'] = api
        modules = os.path.join(api, 'Modules')
        if os.path.isdir(modules) and modules not in sys.path:
            sys.path.insert(0, modules)
            _boot_log(f'已加入模块路径: {modules}')

    if lib_dir:
        dll = os.path.join(lib_dir, 'fusionscript.dll')
        if (os.environ.get('RESOLVE_SCRIPT_LIB') or '') != dll:
            os.environ['RESOLVE_SCRIPT_LIB'] = dll
            _boot_log(f'RESOLVE_SCRIPT_LIB -> {dll}')
    else:
        _boot_log('未找到 fusionscript.dll（达芬奇可能未安装或不在本地磁盘）')

    return bool(lib_dir)


def _import_dvr():
    """导入官方脚本模块；失败时自动修复环境后重试一次。

    捕获所有异常：DLL 初始化失败抛的是 SystemError 而非 ImportError，
    只接 ImportError 会让自动修复逻辑被直接穿透。
    """
    last_error = None
    for attempt in (1, 2):
        try:
            return importlib.import_module('DaVinciResolveScript')
        except Exception as e:
            last_error = e
            _boot_log(f'导入 DaVinciResolveScript 第 {attempt} 次失败: {e}')
            if attempt == 2:
                break
            _heal_resolve_env()
            # 清掉半成品模块，避免第二次 import 直接命中缓存
            for _name in ('DaVinciResolveScript', 'fusionscript'):
                sys.modules.pop(_name, None)
            importlib.invalidate_caches()
    raise last_error


# ─── 达芬奇 API 导入 ─────────────────────────────────────────
dvr_script = None


def connect_dvr():
    """连接达芬奇脚本接口；失败时弹指引并退出（与 v4.17.4 行为一致）。"""
    global dvr_script
    if dvr_script is not None:
        return dvr_script
    try:
        dvr_script = _import_dvr()
    except Exception as _e:
        _lib = (os.environ.get('RESOLVE_SCRIPT_LIB') or '').strip().strip('"')
        if _lib and os.path.isfile(_lib):
            _guide = (
                "插件已找到 fusionscript.dll，但它的初始化失败了。\n\n"
                "请依次检查：\n"
                "  1. 达芬奇正在运行，且已开启外部脚本：\n"
                "     首选项 → 系统 → 常规 → 外部脚本 → 选「本地」\n"
                "     （改完要完全退出达芬奇再打开）\n"
                "  2. 达芬奇装在本地磁盘（不是网络盘或移动硬盘）\n"
                "  3. 杀毒软件没有拦截插件目录里的 runtime\\python.exe\n\n"
                f"详细日志：{_BOOT_LOG}"
            )
        else:
            _guide = (
                "最常见的原因是「达芬奇没有装在默认的 C 盘 Program Files 目录」，\n"
                "官方脚本模块把那个路径写死了，导致 fusionscript.dll 加载失败。\n"
                "插件已尝试自动定位并修复，但没有成功。\n\n"
                "请检查：\n"
                "  1. 达芬奇正在运行，且已开启外部脚本\n"
                "     （首选项 → 系统 → 常规 → 外部脚本 → 本地）\n"
                "  2. 达芬奇装在本地磁盘（不是网络盘或移动硬盘）\n"
                "  3. 手动设置环境变量后重试：\n"
                "     RESOLVE_SCRIPT_LIB = <达芬奇安装目录>\\fusionscript.dll\n\n"
                f"详细日志：{_BOOT_LOG}"
            )
        _fatal_ui(
            "音轨锯无法连接 DaVinci Resolve 的脚本接口。\n\n"
            f"原因：{_e}\n\n" + _guide
        )
        sys.exit(1)
    return dvr_script


# ═══════════════════════════════════════════════════════════════
#  达芬奇 API 辅助函数
# ═══════════════════════════════════════════════════════════════

def get_resolve():
    """获取 DaVinci Resolve 实例。"""
    try:
        resolve = dvr_script.scriptapp("Resolve")
        return resolve
    except Exception:
        return None


def get_fusion():
    """获取 Fusion 实例（用于 UI 对话框）。"""
    try:
        fusion = dvr_script.scriptapp("Fusion")
        return fusion
    except Exception:
        return None


def get_current_project(resolve):
    """获取当前项目。"""
    if not resolve:
        return None
    pm = resolve.GetProjectManager()
    if not pm:
        return None
    return pm.GetCurrentProject()


def get_current_timeline(project):
    """获取当前时间线。"""
    if not project:
        return None
    return project.GetCurrentTimeline()


def get_media_pool(project):
    """获取媒体池。"""
    if not project:
        return None
    return project.GetMediaPool()


def get_clips_at_playhead(timeline):
    """
    获取播放头位置的所有音频片段。

    返回:
        [(clip, track_index, clip_name, start_frame), ...]
        空列表 = 未找到任何片段
    """
    if not timeline:
        return []

    playhead_frame = None
    try:
        tc = timeline.GetCurrentTimecode()
        if isinstance(tc, str):
            playhead_frame = timecode_to_frames(tc, timeline)
        else:
            playhead_frame = int(tc)
    except Exception:
        pass

    if playhead_frame is None:
        return []

    found = []
    try:
        track_count = timeline.GetTrackCount('audio')
    except Exception:
        track_count = 0

    for tk in range(1, track_count + 1):
        try:
            items = timeline.GetItemListInTrack('audio', tk)
            if not items:
                continue
            for item in items:
                try:
                    s = item.GetStart()
                    e = item.GetEnd()
                    if s <= playhead_frame <= e:
                        try:
                            n = item.GetName()
                        except Exception:
                            n = "Unknown"
                        found.append((item, tk, n, s))
                except Exception:
                    continue
        except Exception:
            continue

    return found


def timecode_to_frames(tc_str, timeline):
    """将 timecode 字符串 (如 '00:00:10:00') 转换为帧号。"""
    try:
        parts = tc_str.replace(';', ':').split(':')
        if len(parts) == 4:
            h, m, s, f = map(int, parts)
            fps = 30.0
            try:
                fps = float(timeline.GetSetting('timelineFrameRate'))
            except Exception:
                try:
                    _, fps = timeline.GetFormat()
                except Exception:
                    pass
            return int((h * 3600 + m * 60 + s) * fps + f)
    except Exception:
        pass
    return 0


def get_clip_info(clip):
    """提取片段信息。"""
    if not clip:
        return None

    info = {}
    try:
        info['name'] = clip.GetName()
    except Exception:
        info['name'] = 'Unknown'

    try:
        info['start'] = clip.GetStart()
    except Exception:
        info['start'] = 0

    try:
        info['end'] = clip.GetEnd()
    except Exception:
        info['end'] = 0

    try:
        info['duration'] = clip.GetDuration()
    except Exception:
        info['duration'] = 0

    try:
        pool_item = clip.GetMediaPoolItem()
        if pool_item:
            props = pool_item.GetClipProperty()
            if props:
                info['file_path'] = props.get('File Path', '')
                info['clip_name'] = props.get('Clip Name', info['name'])
    except Exception:
        info['file_path'] = ''
        info['clip_name'] = info['name']

    return info


def _clip_range_seconds(clip, timeline, props=None):
    """返回 (源内起点秒, 片段时长秒)；取不到返回 (None, None)

    注意：Resolve 的 GetSourceStartTime() 在部分版本返回的是**秒(float)**而不是
    时间码字符串；而 GetLeftOffset() 始终是"帧"，最可靠。这里优先用帧。
    """
    # 时间线帧率
    try:
        fps_tl = float(timeline.GetSetting('timelineFrameRate'))
    except Exception:
        fps_tl = 30.0

    # 源帧率（视频素材可能与时间线不同；纯音频一般等于时间线帧率）
    fps_src = fps_tl
    if props:
        try:
            v = float(str(props.get('FPS', '') or '').strip())
            if v > 0:
                fps_src = v
        except (TypeError, ValueError):
            pass

    try:
        dur_frames = int(clip.GetDuration())
    except Exception:
        return None, None
    if dur_frames <= 0:
        return None, None

    off_frames = None
    try:
        off_frames = int(clip.GetLeftOffset())
    except Exception:
        off_frames = None

    if off_frames is None:
        # 兼容路径：SourceStartTime 可能是秒(float)，也可能是时间码字符串
        try:
            v = clip.GetSourceStartTime()
        except Exception:
            v = None
        if isinstance(v, (int, float)) and v >= 0:
            off_frames = int(round(float(v) * fps_src))
        elif isinstance(v, str):
            off_frames = timecode_to_frames(v, timeline)
        else:
            off_frames = 0

    return off_frames / fps_src, dur_frames / max(fps_tl, 1e-9)


def export_timeline_audio(project, timeline, clip, output_dir, prefix='audio_export'):
    """
    将时间线片段范围的音频导出为 WAV 文件。

    参数:
        project:    DaVinci Resolve Project 对象
        timeline:   Timeline 对象
        clip:       TimelineItem 对象
        output_dir: 输出目录
        prefix:     文件名前缀

    返回:
        导出的 WAV 文件路径，或 None（如果导出失败）
    """
    try:
        # 获取片段时间范围
        clip_start = clip.GetStart()
        clip_end = clip.GetEnd()

        # 也可以尝试获取源文件路径直接处理
        clip_info = get_clip_info(clip)
        source_path = clip_info.get('file_path', '')

        # 如果源文件是音频文件，直接使用
        if source_path and os.path.isfile(source_path):
            ext = os.path.splitext(source_path)[1].lower()
            if ext in ('.wav', '.mp3', '.flac', '.aiff', '.aif', '.ogg'):
                print(f"[FILE] 直接使用源文件: {source_path}")
                return source_path

        # ─── 方案 B: 通过 Deliver 页面渲染音频 ──────────────
        print(f"[CLIP] 正在渲染时间线音频...")
        print(f"   片段: {clip_info.get('name', 'Unknown')}")
        print(f"   范围: {clip_start} → {clip_end}")

        os.makedirs(output_dir, exist_ok=True)
        output_path = os.path.join(output_dir, f'{prefix}.wav')

        # 保存当前 In/Out（兼容各 Resolve 版本）
        original_in = _safe_call(timeline, 'GetStartFrame')
        original_out = _safe_call(timeline, 'GetEndFrame')
        if original_in is None:
            original_in = clip_start
        if original_out is None:
            original_out = clip_end

        # 设置 In/Out 点（兼容各 Resolve 版本）
        if not _safe_call(timeline, 'SetInFrame', clip_start):
            _safe_call(timeline, 'SetIn', clip_start)
        if not _safe_call(timeline, 'SetOutFrame', clip_end):
            _safe_call(timeline, 'SetOut', clip_end)

        # 配置渲染设置（44.1kHz / 32bit 浮点 — 对齐 Demucs 训练数据）
        render_settings = {
            "TargetDir": output_dir,
            "CustomName": prefix,
            "SelectAllFrames": False,
            "MarkIn": clip_start,
            "MarkOut": clip_end,
            "ExportVideo": False,
            "ExportAudio": True,
            "AudioCodec": "pcm_f32le",
            "AudioBitDepth": 32,
            "AudioSampleRate": 44100,
            "FormatWidth": 1920,
            "FormatHeight": 1080,
        }

        r = _safe_call(project, 'SetRenderSettings', render_settings)
        if r is None:
            # 回退：逐个设置参数（兼容旧版 Resolve）
            for key, value in render_settings.items():
                _safe_call(project, 'SetRenderSettings', {key: value})

        # 设置音频格式（32bit 浮点 WAV，逐级回退）
        if not _safe_call(project, 'SetCurrentRenderFormatAndCodec', 'wav', 'pcm_f32le'):
            if not _safe_call(project, 'SetCurrentRenderFormatAndCodec', 'wav', 'pcm_s24le'):
                if not _safe_call(project, 'SetCurrentRenderFormatAndCodec', 'wav', 'pcm_s16le'):
                    print("   [WARN] 无法设置渲染格式，尝试使用默认设置")

        # 提交渲染任务
        render_job_id = _safe_call(project, 'AddRenderJob')
        if not render_job_id:
            print("   [FAIL] 添加渲染任务失败（API 不可用）")
            _safe_call(timeline, 'SetInFrame', original_in)
            _safe_call(timeline, 'SetOutFrame', original_out)
            return None

        print(f"   渲染任务 ID: {render_job_id}")
        print(f"   输出路径: {output_path}")

        # 开始渲染（部分版本不需要显式调用）
        _safe_call(project, 'StartRendering', render_job_id)

        # 等待渲染完成
        max_wait = 300  # 最多等5分钟
        check_interval = 0.5
        waited = 0

        while waited < max_wait:
            time.sleep(check_interval)
            waited += check_interval

            try:
                status = _safe_call(project, 'GetRenderJobStatus', render_job_id)
                if status and isinstance(status, dict):
                    job_status = status.get('JobStatus', '')
                    if job_status == 'Complete':
                        print(f"   [OK] 渲染完成!")
                        break
                    elif job_status in ('Fail', 'Cancelled', 'Error'):
                        print(f"   [FAIL] 渲染失败: {status}")
                        return None
            except Exception:
                pass

            if not _safe_call(project, 'IsRenderingInProgress'):
                break

        # 恢复原始 In/Out
        _safe_call(timeline, 'SetInFrame', original_in)
        _safe_call(timeline, 'SetOutFrame', original_out)

        # 查找输出文件
        # Resolve 有时会自动重命名输出文件
        if os.path.exists(output_path):
            return output_path

        # 查找可能的重命名版本
        for f in os.listdir(output_dir):
            if f.startswith(prefix) and f.lower().endswith('.wav'):
                return os.path.join(output_dir, f)

        print(f"   [WARN] 渲染完成但找不到输出文件")
        return None

    except Exception as e:
        print(f"[FAIL] 导出音频失败: {e}")
        import traceback
        traceback.print_exc()
        return None


def _find_empty_tracks(timeline, start_track, num_needed, insert_frame,
                        clip_end_frame=None):
    """
    从 start_track 开始，找到 num_needed 个连续空白轨道。

    检查整个片段时长范围 [insert_frame, clip_end_frame)，而非仅播放头位置。

    返回:
        [track_numbers] — 空白轨道号列表，长度 >= num_needed
    """
    if clip_end_frame is None:
        clip_end_frame = insert_frame + 1

    # 收集片段范围内所有被占用的轨道
    occupied = set()
    try:
        track_count = timeline.GetTrackCount('audio')
        for tk in range(1, track_count + 1):
            try:
                items = timeline.GetItemListInTrack('audio', tk)
                if items:
                    for item in items:
                        try:
                            s = item.GetStart()
                            e = item.GetEnd()
                            # 区间重叠判定: [insert_frame, clip_end_frame) 与 [s, e] 有交集
                            if s < clip_end_frame and e > insert_frame:
                                occupied.add(tk)
                                break
                        except Exception:
                            pass
            except Exception:
                pass
    except Exception:
        track_count = 0

    # 从 start_track 开始找连续空白轨道
    empty = []
    search_end = max(start_track + num_needed * 5, track_count + num_needed + 2)
    for tk in range(start_track, search_end):
        if tk not in occupied:
            empty.append(tk)
            if len(empty) >= num_needed:
                return empty
        else:
            empty = []  # 不连续则重置

    # 没找到足够的连续空白轨道 → 补充新轨道
    last = max(empty) if empty else start_track - 1
    try:
        current_total = timeline.GetTrackCount('audio')
    except Exception:
        current_total = last

    need_more = num_needed - len(empty)
    for _ in range(need_more):
        try:
            timeline.AddTrack('audio')
            current_total += 1
            empty.append(current_total)
        except Exception:
            break

    return empty[:num_needed]


def _try_set_clip_color(timeline_item, color_name):
    """尝试给片段设置颜色。静默失败。"""
    for method_name in ['SetClipColor', 'SetColor', 'SetProperty', 'SetClipProperty']:
        try:
            method = getattr(timeline_item, method_name, None)
            if method:
                if method_name == 'SetProperty':
                    method('Color', color_name)
                elif method_name == 'SetClipProperty':
                    method('Color', color_name)
                else:
                    method(color_name)
                return True
        except Exception:
            continue
    return False


def import_all_stems_to_timeline(resolve, project, timeline, media_pool,
                                   stems, persistent_dir, clip_start_frame=0,
                                   clip_end_frame=None, start_track=None,
                                   original_clip_name=''):
    """
    将分离后的所有 stem 导入时间线。

    - 自动检测空白轨道，避开已有音频
    - 轨道不足时自动创建
    - 分离出的音频设为蓝色便于识别
    """
    os.makedirs(persistent_dir, exist_ok=True)

    # ─── 统计有效 stem 数量 ────────────────────────────────
    valid_stems = [s for s in stems
                   if s.get('path') and os.path.isfile(s.get('path', ''))]
    num_stems = len(valid_stems)
    if num_stems == 0:
        print("   [FAIL] 没有有效的 stem 文件")
        return 0, []

    # ─── 确定起始轨道 ────────────────────────────────────
    if start_track is None:
        try:
            start_track = timeline.GetTrackCount('audio') + 1
        except Exception:
            start_track = 1

    # ─── 找到连续空白轨道 ──────────────────────────────────
    target_tracks = _find_empty_tracks(timeline, start_track, num_stems,
                                         clip_start_frame, clip_end_frame)
    print(f"   目标轨道: A{target_tracks[0]} → A{target_tracks[-1]} "
          f"(避开已占用轨道)")

    # ─── 复制到持久目录并导入媒体池 ────────────────────────
    # 生成原始片段名的安全版本（去除特殊字符）
    orig_name_safe = re.sub(r'[^\w\s\-.]', '', original_clip_name).strip()
    orig_name_safe = re.sub(r'\s+', '_', orig_name_safe)
    if not orig_name_safe:
        orig_name_safe = 'original'

    imported_items = []
    for i, stem in enumerate(valid_stems):
        stem_path = stem.get('path', '')
        instrument = stem.get('instrument', stem.get('name', f'Track_{i+1}'))

        track_name = name_track_for_instrument(instrument, i)
        inst_safe = re.sub(r'[^\w\s\-.]', '', instrument).strip()
        inst_safe = re.sub(r'\s+', '_', inst_safe)
        if not inst_safe:
            inst_safe = f'Instrument_{i+1}'
        # 命名格式: 乐器名_原片段名
        wm = _watermark()
        safe_name = f'{inst_safe}_{orig_name_safe}'
        if wm:
            safe_name = f'{wm}_{safe_name}'
        dest = os.path.join(persistent_dir, f'{safe_name}.wav')

        try:
            shutil.copy2(stem_path, dest)
            if wm:
                try:
                    from wav_info import write_info
                    write_info(dest, artist=wm,
                               comment=f'{wm} | 音轨锯',
                               software='音轨锯')
                except Exception as _wm_err:
                    print(f"   [WARN] 水印元数据写入失败: {_wm_err}")
            file_size_kb = os.path.getsize(dest) // 1024
            imported = media_pool.ImportMedia([dest])
            if not imported:
                # 首次导入偶发失败（文件刚写完/媒体池未刷新），短暂等待后重试
                time.sleep(0.5)
                imported = media_pool.ImportMedia([dest])
                if not imported:
                    print(f"   [WARN] 媒体池导入失败（已重试）: {dest}")
            if imported:
                for item in imported:
                    imported_items.append({
                        'item': item,
                        'name': track_name,
                        'instrument': instrument,
                        'path': dest,
                        'index': i,
                    })
                print(f"   [OK] 已导入媒体池: {track_name} ({file_size_kb} KB)")
            else:
                # 回退：尝试直接从原始 stem 路径导入
                print(f"   [WARN] 从持久目录导入失败，尝试从临时路径导入: {stem_path}")
                imported2 = media_pool.ImportMedia([stem_path])
                if imported2:
                    for item2 in imported2:
                        imported_items.append({
                            'item': item2,
                            'name': track_name,
                            'instrument': instrument,
                            'path': stem_path,
                            'index': i,
                        })
                    print(f"   [OK] 已从临时路径导入: {track_name}")
                else:
                    print(f"   [FAIL] 导入失败（两种路径均失败）: {track_name}")
                    print(f"         持久路径: {dest}")
                    print(f"         临时路径: {stem_path}")
        except Exception as e:
            print(f"   [FAIL] 处理失败 ({track_name}): {e}")
            # 最后的回退：尝试直接导入原始 stem 文件
            try:
                imported3 = media_pool.ImportMedia([stem_path])
                if imported3:
                    for item3 in imported3:
                        imported_items.append({
                            'item': item3,
                            'name': track_name,
                            'instrument': instrument,
                            'path': stem_path,
                            'index': i,
                        })
                    print(f"   [OK] 回退导入成功: {track_name}")
            except Exception:
                pass

    if not imported_items:
        print("   [FAIL] 没有可导入的项目")
        return 0, []

    # ─── 确保轨道足够 ──────────────────────────────────────
    max_needed = max(target_tracks)
    try:
        current_total = timeline.GetTrackCount('audio')
    except Exception:
        current_total = 0

    for _ in range(max(0, max_needed - current_total)):
        try:
            timeline.AddTrack('audio')
        except Exception:
            break

    # ─── 批量导入到空白轨道 + 设置颜色 ─────────────────────
    # 每种乐器独一颜色（使用 Resolve 完整调色板）
    INSTRUMENT_COLOR_MAP = {
        '打击乐': 'Blue',
        '贝斯':   'Yellow',
        '人声':   'Orange',     # 人声始终 Orange
        '吉他':   'Purple',
        '钢琴':   'Pink',
        '小提琴': 'Brown',
        '弦乐':   'Lavender',
        '管乐':   'Mint',
        '大提琴': 'Cream',
        '其他乐器': 'Tan',
        '对白':   'Orange',
        '音乐':   'Blue',
        '音效':   'Mint',
        '伴奏':   'Teal',       # 人声分离的伴奏轨
    }

    # 未匹配乐器的回退颜色池（确保区分度，与上方不重复）
    _FALLBACK_COLORS = ['Olive', 'Sand', 'Teal', 'Peach', 'Cocoa',
                        'Salmon', 'Rose', 'Blue', 'Yellow', 'Purple']

    # 人声检测关键词（兜底）
    VOCAL_KEYWORDS = ['人声', 'vocal', 'voice', 'sing', 'vox']

    # 构建所有 clipInfo，预计算颜色
    all_clip_infos = []
    color_map = []  # (track_index, name, color) 用于导入后着色
    for x in imported_items:
        target_track = target_tracks[x['index']]
        instrument = x.get('instrument', '')
        name_lower = x['name'].lower()
        is_vocal = any(kw in name_lower for kw in VOCAL_KEYWORDS)
        if is_vocal:
            color = 'Orange'
        else:
            # 按乐器名查找固定颜色，未匹配则用回退池
            color = INSTRUMENT_COLOR_MAP.get(
                instrument,
                _FALLBACK_COLORS[x['index'] % len(_FALLBACK_COLORS)]
            )
        color_map.append((target_track, x['name'], color))

        clip_info = {
            'mediaPoolItem': x['item'],
            'mediaType': 2,
            'trackIndex': target_track,
            'recordFrame': clip_start_frame,
        }
        all_clip_infos.append(clip_info)

    count = 0
    imported_names = []

    try:
        results = media_pool.AppendToTimeline(all_clip_infos)
        if results:
            for i, item in enumerate(results):
                if item:
                    count += 1
                    track_name = imported_items[i]['name'] if i < len(imported_items) else ''
                    imported_names.append(track_name)
                    target_track = target_tracks[imported_items[i]['index']] if i < len(imported_items) else 0
                    print(f"   [OK] {track_name} → A{target_track}")

                    # 设置颜色
                    if i < len(color_map):
                        _, _, color = color_map[i]
                        if _try_set_clip_color(item, color):
                            print(f"        颜色: {color}")
    except Exception as e:
        print(f"   [WARN] 批量 clipInfo 失败: {e}，回退逐个导入...")
        # 回退：从高轨道到低轨道逐个导入
        # 最后一个导入的是最低轨道（最靠近原始片段），减少轨道切换距离
        for i in range(len(imported_items) - 1, -1, -1):
            x = imported_items[i]
            target_track = target_tracks[x['index']]
            _, _, color = color_map[i] if i < len(color_map) else ('', '', '')
            try:
                clip_info = {
                    'mediaPoolItem': x['item'],
                    'mediaType': 2,
                    'trackIndex': target_track,
                    'recordFrame': clip_start_frame,
                }
                result = media_pool.AppendToTimeline([clip_info])
                if result:
                    count += 1
                    imported_names.insert(0, x['name'])
                    print(f"   [OK] {x['name']} → A{target_track}")
                    if result and len(result) > 0 and color:
                        if _try_set_clip_color(result[0], color):
                            print(f"        颜色: {color}")
            except Exception as e2:
                print(f"   [FAIL] {x['name']}: {e2}")
                try:
                    result = media_pool.AppendToTimeline([x['item']])
                    if result:
                        count += 1
                        imported_names.insert(0, x['name'])
                except Exception:
                    pass

    return count, imported_names


def _find_occupied_set(timeline, insert_frame, clip_end_frame=None):
    """
    返回插入范围被占用的轨道号集合（缓存用）。

    检查整个片段时长范围 [insert_frame, clip_end_frame)。
    """
    if clip_end_frame is None:
        clip_end_frame = insert_frame + 1
    occupied = set()
    try:
        for tk in range(1, timeline.GetTrackCount('audio') + 1):
            try:
                items = timeline.GetItemListInTrack('audio', tk)
                if items:
                    for item in items:
                        try:
                            # 区间重叠判定
                            if (item.GetStart() < clip_end_frame and
                                    item.GetEnd() > insert_frame):
                                occupied.add(tk)
                                break
                        except Exception:
                            pass
            except Exception:
                pass
    except Exception:
        pass
    return occupied


def show_ui_dialog(resolve, title, message, buttons=None):
    """
    显示简单的 UI 对话框。

    参数:
        resolve:  Resolve 实例
        title:    标题
        message:  消息内容
        buttons:  按钮列表 (默认: ['确定'])。多按钮时，第一个为「确定」方向，最后一个为「取消」方向。

    返回:
        用户选择的按钮文本。无法交互时返回第一个按钮。
    """
    if buttons is None:
        buttons = ['确定']

    # 方法 1: 使用 Fusion AskUser (仅支持 确定/取消 双按钮模式)
    fusion = get_fusion()
    if fusion:
        try:
            # Fusion AskUser 原生支持 OK/Cancel
            # 将第一个按钮映射为 OK，最后一个映射为 Cancel
            result = fusion.AskUser(title, {'text': message})
            if result:
                # 用户点了 OK
                return buttons[0]
            else:
                # 用户点了 Cancel
                return buttons[-1] if len(buttons) > 1 else buttons[0]
        except Exception:
            pass

    # 方法 2: 控制台输出（Resolve 内部 stdin 不可用，仅打印信息后返回默认按钮）
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}")
    print(f"  {message}")
    print(f"{'='*60}")
    print(f"  → 默认: {buttons[0]}")

    return buttons[0]


def name_track_for_instrument(instrument_name, index):
    """为轨道生成名称。"""
    return instrument_name


