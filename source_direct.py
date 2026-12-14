# -*- coding: utf-8 -*-
"""
直读源文件判定（StemSaw v3.7）
================================
目的：片段若"原封不动用了整个源文件"，就没必要再让 Resolve 渲染一遍，
      直接把源文件交给分离引擎，省掉导出等待。

判定条件（全部满足才直读）：
  1. 文件存在
  2. 扩展名是 soundfile 能直接解码的格式
  3. 片段起点在源文件的第 0 帧（未做头部裁剪）
  4. 片段时长 == 源文件总时长（未做尾部裁剪）
  5. 源文件总帧数可知（未知则保守回退到导出）

注意：本条只判断"能否直读"，不判断变速/倒放——那些在上游已经被拒绝。
"""

# soundfile (libsndfile) 能直接解码的容器/编码
DIRECT_EXTS = {'.wav', '.wave', '.flac', '.mp3', '.ogg', '.oga', '.aif', '.aiff'}

# 允许的帧级误差（剪辑软件里"整段使用"常有 1 帧内的取整差异）
FRAME_TOLERANCE = 1


def should_use_source(file_path, source_start_frames, clip_duration_frames,
                      source_total_frames, tolerance=FRAME_TOLERANCE):
    """返回 (bool, 原因)"""
    import os

    if not file_path:
        return False, '拿不到文件路径'
    if not os.path.isfile(file_path):
        return False, '源文件不存在或离线'

    ext = os.path.splitext(file_path)[1].lower()
    if ext not in DIRECT_EXTS:
        return False, f'格式 {ext or "(无)"} 需先解码'

    try:
        source_start_frames = int(source_start_frames)
        clip_duration_frames = int(clip_duration_frames)
        source_total_frames = int(source_total_frames)
    except (TypeError, ValueError):
        return False, '帧数信息不可用'

    if source_total_frames <= 0:
        return False, '源文件总帧数未知'
    if clip_duration_frames <= 0:
        return False, '片段时长为 0'
    if abs(source_start_frames) > tolerance:
        return False, f'片段从源第 {source_start_frames} 帧开始（头部被裁）'
    if abs(clip_duration_frames - source_total_frames) > tolerance:
        return False, (f'片段 {clip_duration_frames} 帧 ≠ 源 {source_total_frames} 帧'
                       '（尾部被裁）')

    return True, '整段使用源文件'


if __name__ == '__main__':
    import sys
    import tempfile
    import os

    # 自测
    tmp = os.path.join(tempfile.gettempdir(), '_sd_test.wav')
    open(tmp, 'wb').close()

    cases = [
        ('整段 wav', tmp, 0, 1000, 1000, True),
        ('头部裁剪', tmp, 120, 880, 1000, False),
        ('尾部裁剪', tmp, 0, 800, 1000, False),
        ('1 帧误差', tmp, 0, 999, 1000, True),
        ('总帧数未知', tmp, 0, 1000, 0, False),
        ('格式不支持', tmp.replace('.wav', '.mp4'), 0, 1000, 1000, False),
        ('文件不存在', tmp + '.nope', 0, 1000, 1000, False),
    ]
    ok_all = True
    for name, p, s, d, t, expect in cases:
        got, why = should_use_source(p, s, d, t)
        flag = 'OK ' if got == expect else 'FAIL'
        if got != expect:
            ok_all = False
        print(f'  [{flag}] {name:<12} -> {got}  ({why})')
    try:
        os.remove(tmp)
    except OSError:
        pass
    sys.exit(0 if ok_all else 1)
