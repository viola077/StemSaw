#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
音轨锯 · 宿主抽象层基础（M0）
================================
本文件承载两件事：
  1. 宿主接口契约（冻结稿以《模块接力计划.md》第 0.3 节为准，此处为随码注释）；
  2. 核心与宿主适配器共用的早期日志/致命错误设施（自 StemSaw.py 原样移入）。

接口契约摘要（v2，2026-12-04 冻结）
----------------------------------
时间字段双轨制：*_ticks 为整数字符串（PR 原生精度，TPS=254016000000 ticks/秒），
供采样级换算与回插校验；*_seconds 为 float，供 UI 显示与粗略计算。
ticks→采样数必须整数运算 (ticks*rate + TPS//2)//TPS，禁止先除后乘。

契约 A · 片段信息 JSON（jsx 收集 → Python 消费）：
  {host, project_path, sequence{name,id,fps,timebase_ticks,audio_track_count},
   playhead_seconds, clips:[{id(nodeId),name,track_index,media_path,
   start_ticks,end_ticks,in_ticks,out_ticks,start_seconds,end_seconds,
   in_seconds,out_seconds,speed,is_reversed,is_nested,is_audio,
   source_timebase_ticks,interpreted_timebase_ticks,channels,sample_rate}]}
  clips 为播放头压住的全部音频候选；禁止缺键，拿不到填 null。

契约 B · 回插请求 JSON（Python 产出 → jsx 消费）：
  {job_id, origin{project_path,sequence_id,clip_node_id,source_path,
   source_in_ticks,source_out_ticks,timeline_start_ticks,timeline_end_ticks},
   original_clip_name, stems:[{instrument,path,label_color,channels,sample_rate,frames}]}
  origin 为导入前防错位校验依据：项目/序列/原片段任一被移动、裁切、替换即拒绝。

契约 C · 回插结果 JSON（jsx 产出 → Python 消费）：
  {ok, placed:[{instrument,track_index,start_ticks}], failed:[], warnings:[],
   receipt{bin_id,item_node_ids,track_indexes}}
  receipt 供失败回滚与「移除本次结果」；回滚后 ok=false 且 failed 如实列出。

契约 D · jsx 函数面：SS_getPlayheadClips / SS_planPlacement / SS_placeStems /
  SS_revertPlacement；全部 try/catch，错误也返回 JSON，绝不抛裸异常。

契约 E · 面板↔Python：面板 spawn 包内 runtime/python.exe 入口.py --host premiere
  --clip-json 临时文件；Python 写契约 B 到约定输出文件，面板读后调 SS_placeStems。
  进度/取消沿用 tkinter 弹窗与取消文件机制。
"""

import os
import time

# PR 时间精度：ticks/秒
TPS = 254016000000


def ticks_to_samples(ticks, rate):
    """ticks → 采样数（四舍五入的纯整数运算，契约冻结要求）。"""
    return (int(ticks) * int(rate) + TPS // 2) // TPS


class HostAdapter:
    """宿主适配器接口（方法签名对齐契约 A/B/C）。

    resolve 宿主在 M0 保持函数形态（host_resolve.py，main() 直接调用，
    行为与 v4.17.4 完全一致）；premiere 宿主自 M2 起按本接口实现。
    """

    def connect(self):
        """建立宿主连接；失败抛带用户可读指引的异常。"""
        raise NotImplementedError

    def clips_at_playhead(self):
        """返回契约 A（dict）。resolve 侧暂用内部元组表示，见 host_resolve。"""
        raise NotImplementedError

    def acquire_audio(self, clip):
        """给定契约 A 的 clip，产出可分离的本地 WAV 路径。"""
        raise NotImplementedError

    def place_stems(self, request):
        """按契约 B 回插 stems，返回契约 C（dict）。"""
        raise NotImplementedError


# ─── 早期日志与崩溃可见性 ───────────────────────────────────
# 导入阶段的失败发生在 _start_logging() 之前，且从 Resolve 菜单启动时
# 没有控制台——所以这里必须自带"写日志 + 弹系统 MessageBox"两条出口。
_BOOT_LOG = os.path.join(os.environ.get('LOCALAPPDATA', os.path.expanduser('~')),
                         'StemSaw', 'logs', 'last_run.log')
_BOOT_LINES = []


def _boot_log(msg):
    """导入阶段的早期日志；正式日志启动后会补写进同一个文件。"""
    line = f'[{time.strftime("%Y-%m-%d %H:%M:%S")}] [BOOT] {msg}'
    _BOOT_LINES.append(line)
    try:
        os.makedirs(os.path.dirname(_BOOT_LOG), exist_ok=True)
        with open(_BOOT_LOG, 'a', encoding='utf-8') as f:
            f.write(line + '\n')
    except Exception:
        pass


def _fatal_ui(text):
    """致命错误：打印 + 写日志 + 系统 MessageBox（无控制台也能看到）。"""
    print(text)
    for line in text.splitlines():
        if line.strip():
            _boot_log(line)
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, text, '音轨锯 - 启动失败', 0x10)
    except Exception:
        pass

