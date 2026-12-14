# -*- coding: utf-8 -*-
"""
音轨锯 · Premiere Pro 音频获取 + 契约 E 通信适配（M3 / M5）
============================================================
输入：契约 A 的单个片段 dict（由面板 jsx 采集，见 host_base.py 注释）。
输出：一段可交给分离引擎的本地 WAV（44.1kHz / 32bit float / 立体声），或中文拒绝原因。

M5 追加（契约 E）：
  面板（CEP/Node）spawn 本包的 Python，双方只用「作业目录里的临时 JSON 文件」交换数据：
    <job>\\contract_a.json  面板写（SS_getPlayheadClips 原文）→ Python 读
    <job>\\contract_b.json  Python 写（回插请求）              → 面板读
    <job>\\contract_c.json  面板写（回插结果）                 → Python 读
    <job>\\cancel           任意一方写：出现即视为用户取消
  作业目录形如 %TEMP%\\StemSaw\\job_<毫秒时间戳>，**由面板创建**并通过 --out-dir 传入；
  Python 只负责在目录里读写文件，不自行生成作业目录名（约定见 job_dir()）。
  等待一律轮询文件（0.3 秒），不用管道/端口，避免 CEP 与 Python 生命周期耦合。

v1 范围（与《模块接力计划》M3 一致）：
  - 整段使用源文件 → **直读**源文件，零转码（复用 source_direct.DIRECT_EXTS 判定）；
  - 头尾裁剪 → ffmpeg `atrim` **采样级**切割（整数采样索引由 ticks 换算），
    同步补偿容器音轨 start_time≠0 的偏移；
  - 视频容器（mp4/mov）→ 同一路径抽第一条音轨并裁剪；
  - 变速 / 倒放 / 嵌套 → v1 **明确拒绝**，返回中文原因，绝不猜着处理。

时间换算一律走 host_base.ticks_to_samples（整数四舍五入），禁止先除后乘。

ffmpeg 定位顺序：
  1) 显式参数 ffmpeg=...；2) 环境变量 STEMSAW_FFMPEG；3) ffmpeg_tools.find_ffmpeg()。
开发机（M6 打包前）可临时用：
  set STEMSAW_FFMPEG=E:\\铁牛\\乐器拆解器\\PartBox_v2.0\\tools\\ffmpeg\\ffmpeg.exe
"""

import json
import os
import shutil
import subprocess
import tempfile
import time

try:
    from host_base import HostAdapter, TPS, ticks_to_samples
except ImportError:  # 允许从 src 目录内直接运行
    import sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from host_base import HostAdapter, TPS, ticks_to_samples

try:
    from source_direct import DIRECT_EXTS
except ImportError:
    DIRECT_EXTS = {'.wav', '.wave', '.flac', '.mp3', '.ogg', '.oga', '.aif', '.aiff'}

# 引擎输入格式（与达芬奇版 Deliver 渲染设置一致：44.1kHz / 32bit float）
OUT_RATE = 44100
OUT_CHANNELS = 2

# 直读判定的尾部容差：1 帧。PR 的片段 out 会按时间线帧量化，
# 与媒体实际时长常差几十毫秒（本机实测 WAV 差 0.024s、mp4 差 0.003–0.005s），
# 达芬奇版同样用 1 帧容差（source_direct.FRAME_TOLERANCE）。
_DEFAULT_TOLERANCE_TICKS = TPS // 30  # 兜底 1 帧 @30fps

REJECT_NESTED = 'nested'
REJECT_REVERSED = 'reversed'
REJECT_SPEED = 'speed'
REJECT_SPEED_UNKNOWN = 'speed_unknown'
REJECT_MEDIA = 'media_missing'
REJECT_OFFLINE = 'offline'
REJECT_NO_AUDIO = 'no_audio'
REJECT_BAD_RANGE = 'bad_range'
REJECT_BAD_CLIP = 'invalid_clip'
REJECT_FFMPEG = 'ffmpeg_missing'
REJECT_FFMPEG_FAIL = 'ffmpeg_failed'
REJECT_IO = 'io_error'

_REQUIRED_KEYS = ('media_path', 'in_ticks', 'out_ticks', 'speed',
                  'is_reversed', 'is_nested')


def _fail(code, reason, **extra):
    out = {'ok': False, 'code': code, 'reason': reason}
    out.update(extra)
    return out


def _ok(**fields):
    out = {'ok': True}
    out.update(fields)
    return out


# ─── 外部工具定位 ────────────────────────────────────────────

def find_ffmpeg(explicit=None):
    if explicit:
        return explicit if os.path.isfile(explicit) else None
    env = (os.environ.get('STEMSAW_FFMPEG') or '').strip()
    if env and os.path.isfile(env):
        return env
    try:
        from ffmpeg_tools import find_ffmpeg as _find
        found = _find()
        if found:
            return found
    except Exception:
        pass
    return shutil.which('ffmpeg') or shutil.which('ffmpeg.exe')


def find_ffprobe(ffmpeg=None, explicit=None):
    if explicit:
        return explicit if os.path.isfile(explicit) else None
    env = (os.environ.get('STEMSAW_FFPROBE') or '').strip()
    if env and os.path.isfile(env):
        return env
    # 没有显式 ffmpeg 时，跟随 STEMSAW_FFMPEG（面板只设这一个环境变量）找同目录 ffprobe
    ff = ffmpeg or (os.environ.get('STEMSAW_FFMPEG') or '').strip()
    if ff and os.path.isfile(ff):
        base = os.path.dirname(os.path.abspath(ff))
        for name in ('ffprobe.exe', 'ffprobe'):
            cand = os.path.join(base, name)
            if os.path.isfile(cand):
                return cand
    return shutil.which('ffprobe') or shutil.which('ffprobe.exe')


def ffprobe_audio_stream(path, ffprobe=None):
    """探测第一条音频流：返回 dict 或 None。

    键：codec / sample_rate / channels / duration / start_time
    """
    ffprobe = ffprobe or find_ffprobe()
    if not ffprobe or not os.path.isfile(path):
        return None
    cmd = [
        ffprobe, '-v', 'error',
        '-select_streams', 'a:0',
        '-show_entries',
        'stream=codec_name,sample_rate,channels,start_time,duration,nb_frames',
        '-show_entries', 'format=duration,start_time',
        '-of', 'json', path,
    ]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0:
        return None
    try:
        data = json.loads(r.stdout.decode('utf-8', 'replace') or '{}')
    except ValueError:
        return None
    streams = data.get('streams') or []
    if not streams:
        return None
    st = streams[0]
    fmt = data.get('format') or {}

    def _num(*vals):
        for v in vals:
            if v is None:
                continue
            try:
                f = float(v)
            except (TypeError, ValueError):
                continue
            if f > 0 or f == 0:
                return f
        return None

    return {
        'codec': st.get('codec_name') or '',
        'sample_rate': int(st.get('sample_rate') or 0) or None,
        'channels': int(st.get('channels') or 0) or None,
        'duration': _num(st.get('duration'), fmt.get('duration')),
        'start_time': _num(st.get('start_time'), fmt.get('start_time')) or 0.0,
    }


# ─── WAV 头读取（验收检查与契约 B 的 stems.frames 用） ─────────

def wav_frames(path):
    """返回 (frames, channels, sample_rate, bits) —— 纯 stdlib 解析 RIFF。"""
    with open(path, 'rb') as f:
        head = f.read(12)
        if len(head) < 12 or head[:4] != b'RIFF' or head[8:12] != b'WAVE':
            raise ValueError('不是 WAV 文件：%s' % path)
        fmt = None
        data_size = None
        while True:
            chunk = f.read(8)
            if len(chunk) < 8:
                break
            cid = chunk[:4]
            size = int.from_bytes(chunk[4:8], 'little')
            if cid == b'fmt ':
                body = f.read(size)
                fmt = body
            elif cid == b'data':
                data_size = size
                break
            else:
                f.seek(size + (size & 1), os.SEEK_CUR)
    if fmt is None or data_size is None:
        raise ValueError('WAV 头不完整：%s' % path)
    channels = int.from_bytes(fmt[2:4], 'little')
    sample_rate = int.from_bytes(fmt[4:8], 'little')
    bits = int.from_bytes(fmt[14:16], 'little')
    if channels <= 0 or bits <= 0:
        raise ValueError('WAV 格式字段异常：%s' % path)
    frames = data_size // (channels * (bits // 8))
    return frames, channels, sample_rate, bits


# ─── 拒绝判定 ────────────────────────────────────────────────

def _tolerance_ticks(sequence=None):
    """直读尾部容差：优先用序列 1 帧的 ticks。"""
    try:
        tb = int((sequence or {}).get('timebase_ticks') or 0)
        if tb > 0:
            return tb
    except (TypeError, ValueError):
        pass
    return _DEFAULT_TOLERANCE_TICKS


def _reject_reason(clip, media_path):
    """按 v1 规则返回 (code, 中文原因) 或 None。"""
    if not isinstance(clip, dict):
        return REJECT_BAD_CLIP, '片段信息格式不对（不是契约 A 字典）。'
    for key in _REQUIRED_KEYS:
        if key not in clip:
            return REJECT_BAD_CLIP, '片段信息缺字段：%s（契约 A 不应缺键）。' % key

    if clip.get('is_nested'):
        return REJECT_NESTED, '该片段是嵌套序列，v1 暂不支持。请对嵌套序列内部的片段处理。'
    if clip.get('is_reversed'):
        return REJECT_REVERSED, '该片段是倒放片段，v1 暂不支持。'

    speed = clip.get('speed')
    if speed is None:
        return REJECT_SPEED_UNKNOWN, '读不到片段速度信息，为避免错位已停止。'
    try:
        speed = float(speed)
    except (TypeError, ValueError):
        return REJECT_SPEED_UNKNOWN, '片段速度信息格式异常，已停止。'
    if abs(speed - 1.0) > 1e-6:
        return REJECT_SPEED, '该片段有变速（%g×），v1 暂不支持。请先把速度恢复为 100%%。' % speed

    if not media_path:
        return REJECT_MEDIA, '片段没有关联的媒体文件路径（可能是离线素材或嵌套序列）。'
    if not os.path.isfile(media_path):
        return REJECT_OFFLINE, '源文件不存在或已离线：%s' % media_path
    return None


# ─── 主流程 ──────────────────────────────────────────────────

def _parse_ticks(value):
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return None


def acquire_audio(clip, output_dir=None, sequence=None, ffmpeg=None,
                  ffprobe=None, out_rate=OUT_RATE, out_channels=OUT_CHANNELS,
                  out_name='clip_audio.wav'):
    """给定契约 A 的 clip，产出可分离的 WAV。

    返回 dict：
      成功 {"ok": True, "path", "mode"(direct|trim|extract), "source_path",
            "source_rate", "out_rate", "frames", "start_sample", "end_sample"}
      失败 {"ok": False, "code", "reason"(中文)}
    本函数不抛异常。
    """
    try:
        return _acquire_audio(clip, output_dir, sequence, ffmpeg, ffprobe,
                              out_rate, out_channels, out_name)
    except Exception as e:  # 契约 D 精神：错误也要变成可读结果
        return _fail(REJECT_IO, '准备音频失败：%s' % e)


def _acquire_audio(clip, output_dir, sequence, ffmpeg, ffprobe,
                   out_rate, out_channels, out_name):
    media_path = (clip or {}).get('media_path') if isinstance(clip, dict) else None

    rejected = _reject_reason(clip, media_path)
    if rejected:
        return _fail(rejected[0], rejected[1])

    in_ticks = _parse_ticks(clip.get('in_ticks'))
    out_ticks = _parse_ticks(clip.get('out_ticks'))
    if in_ticks is None or out_ticks is None or out_ticks <= in_ticks:
        return _fail(REJECT_BAD_RANGE, '片段入出点异常（out ≤ in），无法裁剪。')

    ffmpeg_bin = find_ffmpeg(ffmpeg)
    ffprobe_path = find_ffprobe(ffmpeg_bin, ffprobe)
    stream = ffprobe_audio_stream(media_path, ffprobe_path)
    if stream is None:
        return _fail(REJECT_NO_AUDIO, '源文件里没有可用的音频流，或读不到媒体信息。')
    src_rate = int(stream.get('sample_rate') or 0)
    if src_rate <= 0:
        return _fail(REJECT_NO_AUDIO, '读不到源文件的采样率。')

    ext = os.path.splitext(media_path)[1].lower()
    tolerance = _tolerance_ticks(sequence)
    dur_s = stream.get('duration')
    dur_ticks = int(round(dur_s * TPS)) if dur_s else None

    # ① 整段使用且格式可直读 → 直读源文件（零转码）
    if (in_ticks == 0 and dur_ticks and abs(out_ticks - dur_ticks) <= tolerance
            and ext in DIRECT_EXTS):
        return _ok(
            path=media_path, mode='direct', source_path=media_path,
            source_rate=src_rate, out_rate=src_rate, out_channels=stream.get('channels'),
            frames=None, start_sample=0,
            end_sample=ticks_to_samples(out_ticks, src_rate),
            reason='整段使用源文件，直读',
        )

    # ② 裁剪 / 抽音轨：ffmpeg atrim 采样级
    if not ffmpeg_bin:
        return _fail(REJECT_FFMPEG, '找不到 ffmpeg，无法裁剪音频。'
                                    '（可用环境变量 STEMSAW_FFMPEG 指定路径）')

    start_sample = ticks_to_samples(in_ticks, src_rate)
    end_sample = ticks_to_samples(out_ticks, src_rate)

    # 容器音轨 start_time ≠ 0 时，atrim 的采样索引以「第一条解码采样」为 0，
    # 需要把媒体时间坐标平移回解码坐标。
    start_off = float(stream.get('start_time') or 0.0)
    if start_off > 0.0005:
        shift = int(round(start_off * src_rate))
        start_sample = max(0, start_sample - shift)
        end_sample = max(0, end_sample - shift)
    if end_sample <= start_sample:
        return _fail(REJECT_BAD_RANGE, '裁剪区间为空（可能源文件过短或入出点异常）。')

    if output_dir is None:
        output_dir = tempfile.mkdtemp(prefix='stemsaw_pr_')
    os.makedirs(output_dir, exist_ok=True)
    out_path = os.path.join(output_dir, out_name)

    af = 'atrim=start_sample=%d:end_sample=%d,asetpts=PTS-STARTPTS' % (start_sample, end_sample)
    if out_rate and int(out_rate) != src_rate:
        af += ',aresample=%d' % int(out_rate)

    cmd = [
        ffmpeg_bin, '-hide_banner', '-loglevel', 'error', '-nostdin', '-y',
        '-i', media_path,
        '-map', '0:a:0', '-vn', '-sn', '-dn',
        '-af', af,
        '-ac', str(int(out_channels)), '-ar', str(int(out_rate)),
        '-c:a', 'pcm_f32le',
        out_path,
    ]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=1800)
    except (OSError, subprocess.TimeoutExpired) as e:
        return _fail(REJECT_FFMPEG_FAIL, '音频裁剪失败（ffmpeg 无法执行）：%s' % e)
    if r.returncode != 0 or not os.path.isfile(out_path) or os.path.getsize(out_path) < 1024:
        tail = (r.stderr or b'').decode('utf-8', 'replace').strip().splitlines()
        hint = tail[-1] if tail else ''
        return _fail(REJECT_FFMPEG_FAIL, '音频裁剪失败（ffmpeg 返回 %d）。%s'
                                         % (r.returncode, hint))

    frames = None
    try:
        frames, ch, sr, bits = wav_frames(out_path)
    except (OSError, ValueError):
        pass

    tail_trimmed = bool(dur_ticks and abs(out_ticks - dur_ticks) > tolerance)
    mode = 'trim' if (in_ticks > 0 or tail_trimmed) else 'extract'
    return _ok(
        path=out_path, mode=mode, source_path=media_path,
        source_rate=src_rate, out_rate=int(out_rate),
        out_channels=int(out_channels), frames=frames,
        start_sample=start_sample, end_sample=end_sample,
        source_start_time=start_off,
        reason=('裁剪片段' if mode == 'trim' else '抽入音轨并转码'),
    )


# ═══════════════════════════════════════════════════════════════
#  契约 E：面板 ↔ Python 临时文件协议（M5）
# ═══════════════════════════════════════════════════════════════
#
# 面板（Node/CEP）负责：
#   1) 建作业目录 %TEMP%\StemSaw\job_<毫秒时间戳>；
#   2) 把 SS_getPlayheadClips() 的原文写 <job>\contract_a.json；
#   3) spawn：StemSaw.py --host premiere --clip-json <A> --out-dir <job>；
#   4) 轮询 <job>\contract_b.json（Python 写出），调 SS_planPlacement / SS_placeStems，
#      把契约 C 原文写 <job>\contract_c.json；
#   5) 用户取消时写 <job>\cancel，并结束 Python 进程（连带子进程）。
# Python（本模块 + flow_premiere）负责：读 A → 写 B → 等 C → 清理作业目录。
#
# 契约 D 的「不拼命令行」原则同样适用于本协议：所有中文内容走 JSON 文件，
# 不经过命令行参数。

CONTRACT_A_NAME = 'contract_a.json'
CONTRACT_B_NAME = 'contract_b.json'
CONTRACT_C_NAME = 'contract_c.json'
CANCEL_NAME = 'cancel'
CONTRACT_POLL_INTERVAL_S = 0.3
# 等待面板回写契约 C 的默认超时：面板要建素材箱 + 导入 + 逐条回插 + 读回校验，
# 长素材/多 stem 也远小于 10 分钟；超过即说明面板侧已异常，明确报错停手。
CONTRACT_C_TIMEOUT_S = 600.0
# 面板可能正在写契约 C，读到半截 JSON 时给 2 秒重试窗口再判错。
_CONTRACT_READ_RETRY_S = 2.0


class ContractError(RuntimeError):
    """契约文件/等待过程的可读错误（消息为中文，上层直接拿去弹窗）。"""


class ContractTimeout(ContractError):
    """等待契约 C 超时。"""


class ContractCancelled(ContractError):
    """等待期间检测到取消（<out_dir>\\cancel 或 cancel_check 回调返回真）。"""


# ─── 路径约定（面板与 Python 共用同一套文件名） ──────────────

def job_root(base=None):
    """作业目录的父目录（StemSaw 根）：默认 %TEMP%\\StemSaw（与面板同一约定）。

    base 传「临时目录」本身（例如 %TEMP%），本函数负责补上 \\StemSaw。
    """
    temp_base = os.path.abspath(base) if base else tempfile.gettempdir()
    return os.path.join(temp_base, 'StemSaw')


def job_dir(base=None, timestamp=None):
    """返回约定的作业目录路径（`%TEMP%\\StemSaw\\job_<毫秒时间戳>`）。

    只计算路径，**不创建目录**：作业目录由面板创建并通过 --out-dir 传入，
    Python 侧不自行生成作业目录（契约 E）。本函数供面板约定对齐与测试使用。
    """
    if timestamp is None:
        timestamp = int(time.time() * 1000)
    return os.path.join(job_root(base), 'job_%d' % int(timestamp))


def contract_a_path(out_dir):
    return os.path.join(out_dir, CONTRACT_A_NAME)


def contract_b_path(out_dir):
    return os.path.join(out_dir, CONTRACT_B_NAME)


def contract_c_path(out_dir):
    return os.path.join(out_dir, CONTRACT_C_NAME)


def cancel_path(out_dir):
    return os.path.join(out_dir, CANCEL_NAME)


def is_cancelled(out_dir):
    """作业目录里出现 cancel 文件即视为用户取消。"""
    return bool(out_dir) and os.path.isfile(cancel_path(out_dir))


def write_cancel(out_dir):
    """写取消标记文件（存在即为取消）。失败静默——取消本身不应再报错。"""
    if not out_dir:
        return False
    try:
        os.makedirs(out_dir, exist_ok=True)
        with open(cancel_path(out_dir), 'w', encoding='utf-8') as f:
            f.write('1')
        return True
    except OSError:
        return False


# ─── JSON 文件读写（原子写 + 中文错误） ──────────────────────

def _read_json_file(path, what):
    try:
        with open(path, 'r', encoding='utf-8-sig') as f:
            return json.load(f)
    except FileNotFoundError:
        raise ContractError('%s不存在：%s' % (what, path))
    except json.JSONDecodeError as e:
        raise ContractError('%s不是合法 JSON：%s（%s）' % (what, path, e))
    except ValueError as e:  # 含编码错误
        raise ContractError('%s读取出错：%s（%s）' % (what, path, e))
    except OSError as e:
        raise ContractError('读取%s失败：%s（%s）' % (what, path, e))


def _write_json_file(path, obj, what):
    """先写 .tmp 再 os.replace：面板轮询时不会读到写了一半的文件。"""
    directory = os.path.dirname(os.path.abspath(path))
    tmp = path + '.tmp'
    try:
        os.makedirs(directory, exist_ok=True)
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except (OSError, TypeError, ValueError) as e:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise ContractError('写入%s失败：%s（%s）' % (what, path, e))


# ─── 契约 A：读入并校验 ─────────────────────────────────────

def load_contract_a(path):
    """读面板写出的契约 A（片段信息 JSON），返回 dict。

    校验：顶层是对象、含 sequence / clips 键、clips 是数组。
    任何问题都抛 ContractError（中文原因），不裸抛底层异常。
    """
    if not path:
        raise ContractError('没有收到契约 A 文件路径（--clip-json）。')
    data = _read_json_file(path, '契约 A 文件')
    if not isinstance(data, dict):
        raise ContractError('契约 A 顶层必须是 JSON 对象。')
    # 面板读取时间线失败时会写 {"ok": false, "error": "…"}，直接把中文原因透传出去
    if data.get('ok') is False and data.get('error'):
        raise ContractError('面板读取时间线失败：%s' % data.get('error'))
    missing = [k for k in ('sequence', 'clips') if k not in data]
    if missing:
        raise ContractError('契约 A 缺字段：%s（应含 sequence / clips）。'
                            % '、'.join(missing))
    if not isinstance(data.get('clips'), list):
        raise ContractError('契约 A 的 clips 字段不是数组。')
    if not isinstance(data.get('sequence'), dict):
        raise ContractError('契约 A 的 sequence 字段不是对象。')
    return data


# ─── 契约 B：写回插请求 ─────────────────────────────────────

def write_contract_b(obj, path):
    """把契约 B（回插请求）原子写入约定路径；后续面板轮询该文件。"""
    if not isinstance(obj, dict):
        raise ContractError('契约 B 必须是 JSON 对象。')
    _write_json_file(path, obj, '契约 B 文件')
    return path


# ─── 契约 C：等待面板回写 ───────────────────────────────────

def wait_contract_c(path, timeout_s=None, cancel_check=None,
                    interval=CONTRACT_POLL_INTERVAL_S):
    """轮询等待面板回写契约 C，读到并校验 ok 键后返回 dict。

    参数:
        timeout_s:    超时秒数；None 用 CONTRACT_C_TIMEOUT_S（600 秒）。
        cancel_check: 可调用对象；返回真即视为用户取消（如检查 <out_dir>\\cancel）。
        interval:     轮询间隔（默认 0.3 秒）。

    异常（均为 ContractError 子类，消息中文）:
        ContractCancelled — 被取消；
        ContractTimeout   — 超时；
        ContractError     — 文件读不出/不是对象/缺 ok 键。
    """
    if timeout_s is None:
        timeout_s = CONTRACT_C_TIMEOUT_S
    try:
        timeout_s = float(timeout_s)
    except (TypeError, ValueError):
        timeout_s = CONTRACT_C_TIMEOUT_S
    deadline = time.monotonic() + max(0.0, timeout_s)
    bad_since = None  # 读到半截 JSON 的起点（给面板 2 秒写完的时间窗口）

    while True:
        if cancel_check is not None:
            try:
                if cancel_check():
                    raise ContractCancelled('用户取消了回插等待（未收到面板回写的契约 C）。')
            except ContractCancelled:
                raise
            except Exception:
                pass  # 取消检查自身出错不阻断等待

        if os.path.isfile(path):
            try:
                data = _read_json_file(path, '契约 C 文件')
            except ContractError:
                if bad_since is None:
                    bad_since = time.monotonic()
                if time.monotonic() - bad_since <= _CONTRACT_READ_RETRY_S:
                    time.sleep(interval)
                    continue
                raise
            if not isinstance(data, dict) or 'ok' not in data:
                raise ContractError('契约 C 格式不对（缺 ok 键）：%s' % path)
            return data

        if time.monotonic() >= deadline:
            raise ContractTimeout('等待面板回写契约 C 超时（%g 秒）：%s'
                                  % (timeout_s, path))
        time.sleep(interval)


def make_cancel_checker(out_dir, extra_check=None):
    """组合「作业目录 cancel 文件」与额外回调（如 tkinter 进度窗取消）。"""
    def _check():
        if is_cancelled(out_dir):
            return True
        if extra_check is not None:
            try:
                return bool(extra_check())
            except Exception:
                return False
        return False
    return _check


# ─── 宿主适配器（M3 acquire + M5 connect/clips_at_playhead/place_stems） ──

class PremiereAdapter(HostAdapter):
    """PR 适配器：契约 A/B/C 全链路。

    M3 已实现 acquire_audio（直读/裁剪/抽音轨 + 中文拒绝），行为保持不变；
    M5 补齐 connect（读契约 A 文件）、clips_at_playhead（返回契约 A 的 clips）、
    place_stems（写契约 B → 等面板回写契约 C）。
    """

    def __init__(self, sequence=None, output_dir=None, contract_a_source=None):
        self.sequence = sequence
        self.output_dir = output_dir
        self.contract_a_source = contract_a_source  # 契约 A 文件路径（flow 传入）
        self.contract_a = None
        self.contract_c = None

    def acquire_audio(self, clip, output_dir=None):
        """保持 M3 行为与签名不变。"""
        return acquire_audio(clip, output_dir or self.output_dir, self.sequence)

    def connect(self, contract_a_path=None):
        """读契约 A 文件并校验（路径由 flow 传入，也可在构造时给 contract_a_source）。

        返回契约 A dict；文件不可读/缺字段时抛 ContractError（中文）。
        """
        path = contract_a_path or self.contract_a_source
        if not path and self.output_dir:
            # 兜底：作业目录里约定名字的契约 A（面板正常都会显式传 --clip-json）
            candidate = os.path.join(self.output_dir, CONTRACT_A_NAME)
            if os.path.isfile(candidate):
                path = candidate
        data = load_contract_a(path)
        self.contract_a = data
        if self.sequence is None:
            self.sequence = data.get('sequence')
        return data

    def clips_at_playhead(self):
        """返回契约 A 里播放头压住的片段列表（面板 jsx 已完成采集）。"""
        if self.contract_a is None:
            self.connect()
        return list(self.contract_a.get('clips') or [])

    def place_stems(self, request, timeout_s=None, cancel_check=None):
        """写契约 B 到 <out_dir>\\contract_b.json，等面板回写契约 C 并返回。

        超时/取消/文件格式错误均抛 ContractError 子类（中文消息）。
        """
        if not self.output_dir:
            raise ContractError('PR 适配器没有作业目录（out_dir），无法写契约 B。')
        if not isinstance(request, dict):
            raise ContractError('回插请求（契约 B）必须是 JSON 对象。')
        write_contract_b(request, contract_b_path(self.output_dir))
        print('[PR] 已写出契约 B，等待面板完成回插（契约 C）…')
        data = wait_contract_c(contract_c_path(self.output_dir),
                               timeout_s=timeout_s,
                               cancel_check=cancel_check)
        self.contract_c = data
        return data


# ─── 手工调试入口 ───────────────────────────────────────────

if __name__ == '__main__':
    import sys
    if len(sys.argv) < 2:
        print('用法：python host_premiere.py <契约A或fixture.json> [输出目录]')
        raise SystemExit(2)
    src = sys.argv[1]
    out_dir = sys.argv[2] if len(sys.argv) > 2 else None
    payload = json.load(open(src, encoding='utf-8'))
    if isinstance(payload, dict) and 'raw' in payload:
        contract = json.loads(payload['raw'])
    else:
        contract = payload
    seq = contract.get('sequence') if isinstance(contract, dict) else None
    clips = contract.get('clips') or []
    if not clips:
        print('该 JSON 里没有 clips（可能是错误 JSON）：', contract.get('error'))
        raise SystemExit(1)
    result = acquire_audio(clips[0], out_dir, seq)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(0 if result.get('ok') else 1)
