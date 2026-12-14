#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""
StemSaw - DaVinci Resolve 启动脚本
=====================================
by viola

轻量级入口：安装在 Resolve 脚本目录，负责找到 StemSaw 的实际安装位置并启动。

查找顺序:
  1. 同目录指针文件 音轨锯_install.txt
  2. %APPDATA%\StemSaw\install.txt 指针文件
  3. STEMSAW_DIR 环境变量（先读进程环境，再读注册表，无需重启 Resolve）
  4. 脚本自身所在目录（便携模式：本文件与主程序放一起）
  5. 常见目录：桌面 / C:\StemSaw / 文档
  6. 所有本地磁盘的浅层扫描（最后手段）

找到后会写回指针文件，下次启动就是秒开。
"""

import os
import sys
import time

MARKER_MAIN = 'StemSaw.py'          # 安装目录里的主程序（保持 ASCII）
MARKER_ENGINE = 'audio_processor.py'
POINTER_NAME = '音轨锯_install.txt'
LEGACY_POINTERS = ('stemsaw_install.txt',)      # 兼容旧版安装

_SKIP_DIRS = {
    'windows', 'program files', 'program files (x86)', 'programdata',
    '$recycle.bin', 'system volume information', 'appdata', 'node_modules',
    '.git', '.cache', '.svn', 'recovery', 'perflogs', 'msocache',
    '__pycache__', 'venv', 'demucs_env',
}


# ─── 失败可见性 ──────────────────────────────────────────────
# 菜单经 pythonw.exe 拉起本脚本，没有控制台，print 用户看不到。
# 失败必须走「写 menu.log + 系统 MessageBox」两条出口。
_LOG_DIR = os.path.join(os.environ.get('LOCALAPPDATA', os.path.expanduser('~')),
                        'StemSaw', 'logs')
_MENU_LOG = os.path.join(_LOG_DIR, 'menu.log')


def _log(msg):
    try:
        os.makedirs(_LOG_DIR, exist_ok=True)
        with open(_MENU_LOG, 'a', encoding='utf-8') as f:
            f.write(time.strftime('%Y-%m-%d %H:%M:%S') + '  [launcher] ' + msg + '\n')
    except Exception:
        pass


def _fail(text):
    print(text)
    for line in text.splitlines():
        if line.strip():
            _log(line)
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, text, '音轨锯 - 启动失败', 0x10)
    except Exception:
        pass


# ─── 目录判定 ────────────────────────────────────────────────
def _is_install_dir(path):
    """目录里存在主程序文件即视为安装目录。"""
    return bool(path) and os.path.isdir(path) and os.path.isfile(
        os.path.join(path, MARKER_MAIN))


def _looks_complete(path):
    """同时存在主脚本和分离引擎，才算完整安装。"""
    return _is_install_dir(path) and os.path.isfile(
        os.path.join(path, MARKER_ENGINE))


def _get_script_dir():
    """安全获取当前脚本所在目录。"""
    try:
        return os.path.dirname(os.path.abspath(__file__))
    except NameError:
        pass
    try:
        if sys.argv and sys.argv[0]:
            arg0 = os.path.abspath(sys.argv[0])
            if os.path.isfile(arg0):
                return os.path.dirname(arg0)
    except Exception:
        pass
    return os.getcwd()


# ─── 指针文件 ────────────────────────────────────────────────
def _pointer_files(script_dir):
    files = []
    for legacy in LEGACY_POINTERS:
        files.append(os.path.join(script_dir, legacy))
        appdata = os.environ.get('APPDATA', '')
        if appdata:
            files.append(os.path.join(appdata, 'StemSaw', legacy))
    if script_dir:
        files.append(os.path.join(script_dir, POINTER_NAME))
    appdata = os.environ.get('APPDATA', '')
    if appdata:
        files.append(os.path.join(appdata, 'StemSaw', 'install.txt'))
    home = os.path.expanduser('~')
    if home and home != '~':
        files.append(os.path.join(home, '.stemsaw_install'))
    return files


def _from_pointers(script_dir):
    """读取所有指针文件里记录的路径。"""
    found = []
    for path in _pointer_files(script_dir):
        try:
            if not os.path.isfile(path):
                continue
            with open(path, 'r', encoding='utf-8', errors='replace') as f:
                for line in f:
                    line = line.strip().strip('"')
                    if not line or line.startswith('#'):
                        continue
                    if _is_install_dir(line):
                        found.append(line)
        except Exception:
            continue
    return found


def _write_pointer(script_dir, install_dir):
    """把找到的安装路径写回指针文件（自愈，失败不影响运行）。"""
    targets = []
    if script_dir and os.path.isdir(script_dir):
        targets.append(os.path.join(script_dir, POINTER_NAME))
    appdata = os.environ.get('APPDATA', '')
    if appdata:
        targets.append(os.path.join(appdata, 'StemSaw', 'install.txt'))
    for target in targets:
        try:
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, 'w', encoding='utf-8') as f:
                f.write('# StemSaw 安装位置（安装脚本 / 启动器自动生成，可删除）\n')
                f.write(install_dir + '\n')
        except Exception:
            continue


# ─── 环境变量 ────────────────────────────────────────────────
def _env_from_registry(name='STEMSAW_DIR'):
    """直接读注册表里的环境变量。

    Resolve 在设置变量之前就已经启动时，进程环境里不会有这个值；
    读注册表可以立即生效，不必重启。
    """
    if os.name != 'nt':
        return ''
    try:
        import winreg
    except ImportError:
        return ''
    targets = (
        (winreg.HKEY_CURRENT_USER, r'Environment'),
        (winreg.HKEY_LOCAL_MACHINE,
         r'SYSTEM\CurrentControlSet\Control\Session Manager\Environment'),
    )
    for root, sub in targets:
        try:
            with winreg.OpenKey(root, sub) as key:
                value, _ = winreg.QueryValueEx(key, name)
            value = (value or '').strip()
            if value:
                return os.path.expandvars(value)
        except Exception:
            continue
    return ''


# ─── 常见目录 ────────────────────────────────────────────────
def _search_common_roots():
    roots = []
    home = os.path.expanduser('~')
    if home and home != '~':
        roots.extend([os.path.join(home, 'Desktop'),
                      os.path.join(home, 'Documents'),
                      home])
    roots.append(r'C:\StemSaw')

    found = []
    for root in roots:
        try:
            if _is_install_dir(root):
                found.append(root)
                continue
            if not os.path.isdir(root):
                continue
            for item in os.listdir(root):
                full = os.path.join(root, item)
                if os.path.isdir(full) and _is_install_dir(full):
                    found.append(full)
        except Exception:
            continue
    return found


# ─── 磁盘浅层扫描 ────────────────────────────────────────────
def _fixed_drives():
    if os.name != 'nt':
        return []
    drives = []
    try:
        import ctypes
        get_type = ctypes.windll.kernel32.GetDriveTypeW
    except Exception:
        get_type = None

    for letter in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ':
        root = '%s:\\' % letter
        try:
            if not os.path.exists(root):
                continue
            # 3 = DRIVE_FIXED，排除光驱 / 网络盘 / U 盘
            if get_type is not None and get_type(root) != 3:
                continue
            drives.append(root)
        except Exception:
            continue
    return drives


def _scan_drives(max_depth=3):
    """在本地磁盘上按目录名浅层扫描安装目录。"""
    found = []
    for root in _fixed_drives():
        base_depth = root.rstrip('\\').count(os.sep)
        try:
            for dirpath, dirnames, filenames in os.walk(root, topdown=True):
                depth = dirpath.count(os.sep) - base_depth
                if depth >= max_depth:
                    dirnames[:] = []
                else:
                    dirnames[:] = [
                        d for d in dirnames
                        if d.lower() not in _SKIP_DIRS and not d.startswith('.')
                    ]
                if MARKER_MAIN in filenames and _is_install_dir(dirpath):
                    found.append(dirpath)
        except Exception:
            continue
    return found


# ─── 主查找逻辑 ──────────────────────────────────────────────
def find_install_dir(script_dir=None):
    """查找 音轨锯 安装目录（包含主程序与依赖文件）。"""
    script_dir = script_dir or _get_script_dir()

    candidates = []
    sources = []

    for path in _from_pointers(script_dir):
        candidates.append(path)
        sources.append('指针文件')

    env_dir = os.environ.get('STEMSAW_DIR', '').strip()
    if env_dir:
        candidates.append(env_dir)
        sources.append('环境变量')
    env_dir = _env_from_registry('STEMSAW_DIR')
    if env_dir:
        candidates.append(env_dir)
        sources.append('注册表')

    if script_dir:
        candidates.append(script_dir)
        sources.append('脚本同目录')

    for path in _search_common_roots():
        candidates.append(path)
        sources.append('常见目录')

    # 第一步：优先挑依赖齐全的目录
    for path in candidates:
        if _looks_complete(path):
            return path
    for path in candidates:
        if _is_install_dir(path):
            return path

    # 最后手段：扫盘
    for path in _scan_drives():
        if _looks_complete(path):
            return path
    for path in _scan_drives():
        if _is_install_dir(path):
            return path

    return None


def main():
    script_dir = _get_script_dir()
    install_dir = find_install_dir(script_dir)

    if not install_dir:
        appdata = os.environ.get('APPDATA', '')
        _fail(
            "音轨锯 — 未找到安装目录。\n\n"
            "原因通常是: 安装文件夹被移动、改名，或整个目录被删除。\n\n"
            "最简单的解决办法:\n"
            "  1. 找到你解压出来的 StemSaw 文件夹\n"
            "  2. 双击里面的 setup.bat 重新安装一次\n"
            "  3. 重启 DaVinci Resolve\n\n"
            + (f"参考位置: {os.path.join(appdata, 'StemSaw', 'install.txt')}\n" if appdata else '')
            + f"详细日志: {_MENU_LOG}"
        )
        return 1

    print(f"  [音轨锯] 安装目录: {install_dir}")
    _log(f'install dir: {install_dir}')

    # 自愈：把结果写回指针文件，下次直接命中
    _write_pointer(script_dir, install_dir)

    if install_dir not in sys.path:
        sys.path.insert(0, install_dir)
    os.chdir(install_dir)

    try:
        import StemSaw
        return StemSaw.main()
    except ImportError as e:
        _fail(
            f"音轨锯 — 无法导入主脚本: {e}\n\n"
            f"安装目录: {install_dir}\n"
            "请确认主程序文件存在于该目录中（StemSaw.py），\n"
            "或重新运行安装目录里的 setup.bat。\n\n"
            f"详细日志: {_MENU_LOG}"
        )
        return 1
    except Exception as e:
        import traceback
        tb = traceback.format_exc()
        print(tb)
        _log(tb)
        _fail(
            f"音轨锯 — 运行出错: {e}\n\n"
            f"详细日志: {_MENU_LOG}\n"
            f"以及: {os.path.join(_LOG_DIR, 'last_run.log')}\n\n"
            "请把这两个日志文件发给作者。"
        )
        return 1


if __name__ == '__main__':
    sys.exit(main())
