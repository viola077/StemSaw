# -*- coding: utf-8 -*-
"""
ffmpeg 音频抽取（StemSaw v3.8）
=================================
用途：MP4/MOV 等容器里的 AAC 音频，soundfile 读不了，但也不必让 Resolve
      走完整渲染——用 ffmpeg 只做"解码 + 裁剪"，通常 0.2–2 秒。

关键点：
  - -ss 放在 -i 之前 + -accurate_seek，兼顾速度与精确
  - 只取第一条音轨，输出 float32 WAV，采样率默认保持源（引擎会自己重采样）
  - 任何失败都返回 None，由调用方回退到 Resolve 渲染
"""
import os
import shutil
import subprocess

_HERE = os.path.dirname(os.path.abspath(__file__))

_CANDIDATES = [
    os.path.join(_HERE, 'tools', 'ffmpeg', 'ffmpeg.exe'),
    os.path.join(_HERE, 'tools', 'ffmpeg.exe'),
    os.path.join(_HERE, 'ffmpeg.exe'),
]


def find_ffmpeg():
    """按 环境变量 → PATH → 安装目录 的顺序找 ffmpeg"""
    env = os.environ.get('STEMSAW_FFMPEG', '').strip()
    if env and os.path.isfile(env):
        return env
    for p in _CANDIDATES:
        if os.path.isfile(p):
            return p
    return shutil.which('ffmpeg') or shutil.which('ffmpeg.exe')


def extract_audio(src, dst, start_s=None, dur_s=None, ffmpeg=None,
                  channels=2, sample_rate=None, timeout=600):
    """抽一段音频到 WAV。成功返回 dst，失败返回 None。"""
    if not src or not os.path.isfile(src):
        return None
    ffmpeg = ffmpeg or find_ffmpeg()
    if not ffmpeg:
        return None

    cmd = [ffmpeg, '-hide_banner', '-loglevel', 'error', '-nostdin', '-y']

    # 起点：放在 -i 前（快速 seek），accurate_seek 保证裁剪到帧内样本
    if start_s is not None and start_s > 0.0005:
        cmd += ['-ss', f'{float(start_s):.6f}', '-accurate_seek']

    cmd += ['-i', src]

    if dur_s is not None and dur_s > 0:
        cmd += ['-t', f'{float(dur_s):.6f}']

    cmd += ['-vn', '-sn', '-dn', '-map', '0:a:0?', '-ac', str(channels),
            '-c:a', 'pcm_f32le']
    if sample_rate:
        cmd += ['-ar', str(int(sample_rate))]
    cmd += [dst]

    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None

    if r.returncode != 0 or not os.path.isfile(dst) or os.path.getsize(dst) < 1024:
        return None
    return dst


if __name__ == '__main__':
    import sys
    f = find_ffmpeg()
    print('ffmpeg:', f)
    if len(sys.argv) >= 3:
        out = extract_audio(sys.argv[1], sys.argv[2])
        print('抽取:', out)
