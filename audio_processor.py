#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
音乐乐器分离处理器 - Music Instrument Separation Processor
=========================================================
使用 Demucs (Meta) 进行音源分离，支持 4-stem 和 6-stem 模型。
by viola

6-stem 模型分离: drums(打击乐), bass(贝斯), vocals(人声), guitar(吉他), piano(钢琴), other(其他)
4-stem 模型分离: drums(打击乐), bass(贝斯), vocals(人声), other(其他)

用法:
    python audio_processor.py <输入音频文件> <输出目录> [--model MODEL] [--max-stems N]

输出:
    JSON 格式的分离结果，包含每个 stem 的路径、乐器类型和响度信息。
"""

import argparse
import json
import os
import subprocess
import sys

# 强制 UTF-8 输出：避免在 GBK 控制台打印 ⚡ 等符号时崩溃
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

import shutil
import time
import warnings
import hashlib

warnings.filterwarnings('ignore')

VERSION = '4.17.2'

# Windows: 隐藏子进程控制台窗口
try:
    _CREATIONFLAGS = subprocess.CREATE_NO_WINDOW
except AttributeError:
    _CREATIONFLAGS = 0

# ─── 依赖检查 ───────────────────────────────────────────────
try:
    import numpy as np
    import soundfile as sf
    HAS_AUDIO_LIBS = True
except ImportError:
    HAS_AUDIO_LIBS = False
    print("[WARN] numpy/soundfile not installed, using basic loudness estimation")


# ─── Demucs 模型配置 ─────────────────────────────────────────
MODEL_CONFIG = {
    # 高品质模型
    'mdx_extra': {
        'stems': ['drums', 'bass', 'vocals', 'other'],
        'description': 'MDX-Net 增强模型 — 高品质分离 (推荐)',
        'priority': 1,
        'mode': 'quality',
    },
    'htdemucs_6s': {
        'stems': ['drums', 'bass', 'vocals', 'guitar', 'piano', 'other'],
        'description': '6轨道混合Transformer模型',
        'priority': 2,
        'mode': 'quality',
    },
    'htdemucs': {
        'stems': ['drums', 'bass', 'vocals', 'other'],
        'description': '4轨道混合Transformer模型',
        'priority': 3,
        'mode': 'quality',
    },
    # 快速模型
    'mdx_extra_q': {
        'stems': ['drums', 'bass', 'vocals', 'other'],
        'description': 'MDX-Net 量化模型 — 快速分离',
        'priority': 10,
        'mode': 'fast',
    },
    'mdx_q': {
        'stems': ['drums', 'bass', 'vocals', 'other'],
        'description': 'MDX-Net 量化基础模型',
        'priority': 11,
        'mode': 'fast',
    },
    'htdemucs_ft': {
        'stems': ['drums', 'bass', 'vocals', 'other'],
        'description': '4轨道微调模型',
        'priority': 20,
        'mode': 'quality',
    },
    'demucs': {
        'stems': ['drums', 'bass', 'vocals', 'other'],
        'description': '基础Demucs模型',
        'priority': 21,
        'mode': 'quality',
    },
}

# 品质预设
QUALITY_PRESETS = {
    'fast': {
        'model': 'mdx_extra_q',
        'shifts': 1,
        'overlap': 0.25,
        'description': '⚡ 快速模式 (~30秒, 4声部: 打击乐/贝斯/人声/其他)',
    },
    'quality': {
        'model': 'htdemucs_6s',
        'shifts': 5,
        'overlap': 0.5,
        'description': '🎵 高品质模式 (~2-5分钟, 6声部: 打击乐/贝斯/人声/吉他/钢琴/其他)',
    },
}

# 量化模型依赖 diffq（需要 MSVC 编译），绝大多数 Windows 机器装不上，
# 缺失时自动换用等效模型，避免"快速模式"直接报错。
DIFFQ_MODELS = {'mdx_extra_q', 'mdx_q'}
MODEL_FALLBACK = {
    'mdx_extra_q': 'mdx_extra',
    'mdx_q': 'mdx_extra',
}


def _diffq_available():
    """检查 diffq 是否可用（量化模型加载必需）。"""
    try:
        import diffq  # noqa: F401
        return True
    except Exception:
        return False


# 乐器名称中英文映射
INSTRUMENT_NAMES = {
    'drums':     '打击乐',
    'bass':      '贝斯',
    'vocals':    '人声',
    'vocal':     '人声',
    'guitar':    '吉他',
    'piano':     '钢琴',
    'violin':    '小提琴',
    'cello':     '大提琴',
    'other':     '其他乐器',
    'others':    '其他乐器',
}


def get_available_models():
    """检测可用的 Demucs 模型，按优先级排序。"""
    available = []

    # 方法1: 尝试 demucs --list-models
    try:
        result = subprocess.run(
            ['demucs', '--list-models'],
            capture_output=True, text=True, timeout=15,
            creationflags=_CREATIONFLAGS,
        )
        output = result.stdout + result.stderr
        for model_name in MODEL_CONFIG:
            if model_name in output:
                available.append(model_name)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass

    # 方法2: 逐个测试模型
    if not available:
        for model_name in sorted(MODEL_CONFIG, key=lambda m: MODEL_CONFIG[m]['priority']):
            try:
                result = subprocess.run(
                    ['demucs', '-n', model_name, '--help'],
                    capture_output=True, text=True, timeout=10,
                    creationflags=_CREATIONFLAGS,
                )
                if result.returncode == 0 or 'usage' in (result.stdout + result.stderr).lower():
                    available.append(model_name)
            except (FileNotFoundError, subprocess.TimeoutExpired):
                continue

    # 按优先级排序
    available.sort(key=lambda m: MODEL_CONFIG.get(m, {}).get('priority', 99))

    return available if available else None


def check_demucs_installed():
    """检查 demucs 是否已安装。

    使用 import demucs 方式检测（比 CLI 检测更可靠，跨版本兼容）。
    """
    check_script = (
        'import json, sys\n'
        'try:\n'
        '    import numpy\n'
        '    import demucs\n'
        '    v = getattr(demucs, "__version__", "?")\n'
        '    print(json.dumps({"ok": True, "ver": str(v)}))\n'
        'except Exception as e:\n'
        '    print(json.dumps({"ok": False, "err": str(e)}))\n'
    )

    try:
        result = subprocess.run(
            [sys.executable, '-c', check_script],
            capture_output=True, text=True, timeout=15,
            creationflags=_CREATIONFLAGS,
        )
        if result.returncode == 0:
            out = result.stdout.strip()
            if out:
                for line in reversed(out.splitlines()):
                    line = line.strip()
                    if line.startswith('{'):
                        try:
                            data = json.loads(line)
                            if data.get('ok'):
                                return True, 'python_module'
                        except json.JSONDecodeError:
                            pass
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass

    # 回退: 检查 PATH 上的 demucs 命令
    if shutil.which('demucs'):
        return True, 'demucs'

    return False, None


def estimate_audio_energy(filepath):
    """估算音频文件的能量/响度。"""
    if HAS_AUDIO_LIBS:
        try:
            data, sr = sf.read(filepath, dtype='float32')
            if data.ndim > 1:
                data = data.mean(axis=1)
            # RMS (Root Mean Square) 能量
            rms = float(np.sqrt(np.mean(data ** 2)))
            # 峰值
            peak = float(np.max(np.abs(data)))
            return {
                'rms': round(rms, 6),
                'peak': round(peak, 6),
                'sample_rate': int(sr),
                'duration': round(len(data) / sr, 2),
            }
        except Exception as e:
            print(f"   [WARN] Audio analysis failed ({os.path.basename(filepath)}): {e}")

    # 回退: 使用文件大小粗略估算
    file_size = os.path.getsize(filepath)
    return {
        'rms': round(file_size / 1e6, 4),  # 用MB近似
        'peak': round(file_size / 1e6, 4),
        'sample_rate': 44100,
        'duration': 0,
    }


def normalize_audio_stem(filepath, target_peak_db=-0.1):
    """
    将音频 stem 归一化到目标峰值电平。

    参数:
        filepath:        音频文件路径
        target_peak_db:  目标峰值 (dB), 默认 -0.1dB

    返回:
        (success: bool, gain_applied: float)
    """
    if not HAS_AUDIO_LIBS:
        return False, 0.0

    try:
        data, sr = sf.read(filepath, dtype='float32')
        if data.ndim > 1:
            data = data.astype('float64')

        # 计算当前峰值
        current_peak = float(np.max(np.abs(data)))
        if current_peak < 1e-10:
            print(f"   [SKIP] 静音 stem, 跳过归一化: {os.path.basename(filepath)}")
            return False, 0.0

        # 目标峰值 (线性)
        target_peak = 10 ** (target_peak_db / 20.0)

        # 计算增益
        gain = target_peak / current_peak

        # 如果已经接近目标峰值 (±0.5dB), 不处理
        current_peak_db = 20.0 * np.log10(current_peak)
        if abs(current_peak_db - target_peak_db) < 0.5:
            return True, 1.0

        # 应用增益
        data = data * gain

        # 防止削波
        data = np.clip(data, -1.0, 1.0)

        # 写回文件
        sf.write(filepath, data.astype('float32'), sr)
        gain_db = 20.0 * np.log10(gain)
        print(f"   [NRM] 归一化: {os.path.basename(filepath)} "
              f"({current_peak_db:+.1f}dB -> {target_peak_db:+.1f}dB, 增益 {gain_db:+.1f}dB)")
        return True, float(gain)

    except Exception as e:
        print(f"   [WARN] 归一化失败 ({os.path.basename(filepath)}): {e}")
        return False, 0.0


def is_silent_stem(filepath, threshold_db=-40):
    """
    检测 stem 是否基本为静音（能量过低）。

    返回: True 如果 stem 能量低于阈值
    """
    try:
        if HAS_AUDIO_LIBS:
            data, sr = sf.read(filepath, dtype='float32')
            if data.ndim > 1:
                data = data.mean(axis=1)
            rms = float(np.sqrt(np.mean(data ** 2)))
            rms_db = 20.0 * np.log10(max(rms, 1e-10))
            return rms_db < threshold_db
        else:
            size_kb = os.path.getsize(filepath) / 1024
            return size_kb < 10
    except Exception:
        return False


def apply_wiener_post_filter(stem_paths, mixture_path, output_dir=None):
    """
    Wiener 后置滤波: 减少 stem 间串扰，确保 stems 与原始混合物一致。

    原理: 对每个 stem 计算软 Wiener 掩码 mask[s] = |X_s|^2 / sum(|X_j|^2)
          将其应用到混合物的 STFT，然后 iSTFT 重构。

    预期改善: +0.5 dB SDR, 减少 bleed

    参数:
        stem_paths:    stem 文件路径列表
        mixture_path:  原始混合音频文件路径
        output_dir:    输出目录 (默认: 原地覆盖)

    返回:
        处理后的 stem 路径列表
    """
    if not HAS_AUDIO_LIBS:
        print("   [WARN] numpy/soundfile not available, 跳过 Wiener 滤波")
        return stem_paths

    try:
        # 读取混合物
        mixture, sr = sf.read(mixture_path, dtype='float32')
        if mixture.ndim == 1:
            mixture = mixture.reshape(-1, 1)

        n_samples = mixture.shape[0]
        n_channels = mixture.shape[1]

        # 读取所有 stems
        stems_data = {}
        valid_paths = []
        for sp in stem_paths:
            if not sp or not os.path.isfile(sp):
                continue
            try:
                data, _ = sf.read(sp, dtype='float32')
                if data.ndim == 1:
                    data = data.reshape(-1, 1)
                # 对齐长度
                if data.shape[0] < n_samples:
                    data = np.pad(data, ((0, n_samples - data.shape[0]), (0, 0)))
                else:
                    data = data[:n_samples]
                stems_data[sp] = data
                valid_paths.append(sp)
            except Exception as e:
                print(f"   [WARN] 读取 stem 失败: {sp}: {e}")
                valid_paths.append(sp)
                continue

        if len(stems_data) < 2:
            return valid_paths

        # STFT 参数
        n_fft = 4096
        hop_length = 1024

        # 对每个通道独立处理
        for ch in range(n_channels):
            # 混合物 STFT
            mixture_stft = librosa_stft(mixture[:, ch], n_fft, hop_length)

            # 每个 stem 的 STFT 和幅度谱
            stem_stfts = {}
            stem_mags = {}
            for sp, data in stems_data.items():
                stft = librosa_stft(data[:, min(ch, data.shape[1]-1)],
                                    n_fft, hop_length)
                stem_stfts[sp] = stft
                stem_mags[sp] = np.abs(stft)

            # 计算功率谱和 (用于 Wiener 掩码分母)
            power_sum = np.zeros_like(stem_mags[list(stem_mags.keys())[0]])
            for mag in stem_mags.values():
                power_sum += mag ** 2
            power_sum = np.maximum(power_sum, 1e-10)

            # 对每个 stem 应用 Wiener 掩码
            for sp in stems_data:
                wiener_mask = (stem_mags[sp] ** 2) / power_sum
                refined_stft = mixture_stft * wiener_mask
                refined_audio = librosa_istft(refined_stft, hop_length,
                                              length=n_samples)
                stems_data[sp][:, min(ch, stems_data[sp].shape[1]-1)] = refined_audio

        # 写回文件
        output_stems = []
        for sp in valid_paths:
            if sp in stems_data:
                out_path = sp
                if output_dir:
                    os.makedirs(output_dir, exist_ok=True)
                    out_path = os.path.join(output_dir, os.path.basename(sp))
                try:
                    sf.write(out_path, stems_data[sp].astype('float32'), sr)
                    output_stems.append(out_path)
                except Exception as e:
                    print(f"   [WARN] 写入 Wiener 滤波结果失败: {e}")
                    output_stems.append(sp)
            else:
                output_stems.append(sp)

        print(f"   [WNR] Wiener 滤波完成 ({len(stems_data)} stems)")
        return output_stems

    except Exception as e:
        print(f"   [WARN] Wiener 滤波失败: {e}")
        return stem_paths


def librosa_stft(y, n_fft=4096, hop_length=1024):
    """简化的 STFT (不依赖 librosa)。"""
    window = np.hanning(n_fft)
    n_frames = 1 + (len(y) - n_fft) // hop_length
    stft_matrix = np.zeros((n_fft // 2 + 1, n_frames), dtype=np.complex128)
    for i in range(n_frames):
        start = i * hop_length
        frame = y[start:start + n_fft] * window
        stft_matrix[:, i] = np.fft.rfft(frame)
    return stft_matrix


def librosa_istft(stft_matrix, hop_length=1024, length=None):
    """简化的 iSTFT (不依赖 librosa)。"""
    n_fft = (stft_matrix.shape[0] - 1) * 2
    window = np.hanning(n_fft)
    n_frames = stft_matrix.shape[1]
    expected_len = n_fft + hop_length * (n_frames - 1)
    y = np.zeros(expected_len, dtype=np.float64)
    win_sum = np.zeros(expected_len, dtype=np.float64)
    for i in range(n_frames):
        start = i * hop_length
        frame = np.fft.irfft(stft_matrix[:, i])
        y[start:start + n_fft] += frame * window
        win_sum[start:start + n_fft] += window ** 2
    win_sum = np.maximum(win_sum, 1e-10)
    y = y / win_sum
    if length is not None:
        # 帧覆盖不到末尾时（长度不足 n_fft 的尾部）需要补零，否则调用方
        # 拿到的是短数组，会导致 "could not broadcast" 赋值错误
        if len(y) < length:
            y = np.pad(y, (0, length - len(y)))
        else:
            y = y[:length]
    return y


def find_demucs_output_dir(output_base, model_name, input_filename):
    """查找 demucs 输出目录（兼容不同版本 demucs 的目录结构）。"""
    base_name = os.path.splitext(os.path.basename(input_filename))[0]

    # 可能的目录结构
    candidates = [
        os.path.join(output_base, model_name, base_name),           # demucs v4
        os.path.join(output_base, base_name),                       # 某些版本
        os.path.join(output_base, model_name),                      # 直接输出
    ]

    for cand in candidates:
        if os.path.isdir(cand) and any(
            f.endswith(('.wav', '.mp3', '.flac')) for f in os.listdir(cand)
        ):
            return cand

    # 宽搜索
    for root, dirs, files in os.walk(output_base):
        wav_files = [f for f in files if f.endswith(('.wav', '.mp3', '.flac'))]
        if len(wav_files) >= 2:  # 至少有2个stem才算有效输出
            return root

    return None


# ─── 新引擎: SCNet ONNX（推荐，质量接近 SOTA）─────────────
LAST_ENGINE = 'demucs'


def _scnet_module():
    """惰性导入同目录的 scnet_engine 模块。"""
    import importlib
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    return importlib.import_module('scnet_engine')


def _scnet_ready():
    """SCNet 引擎是否可用：模块存在 + onnxruntime 可导入 + 模型文件存在。"""
    try:
        mod = _scnet_module()
    except Exception:
        return False
    try:
        import onnxruntime  # noqa: F401
    except Exception:
        return False
    return mod.find_model(os.environ.get('STEMSAW_SCNET_MODEL')) is not None


# ─── 人声专用引擎: BS-RoFormer ────────────────────────────
def _bsr_module():
    import importlib
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    return importlib.import_module('bsroformer_engine')


def _bsr_ready():
    try:
        mod = _bsr_module()
    except Exception:
        return False
    try:
        import onnxruntime  # noqa: F401
    except Exception:
        return False
    return mod.find_model(os.environ.get('STEMSAW_BSR_MODEL')) is not None


# ─── 影视三轨引擎: TIGER-DnR（对白/音乐/音效）─────────────
def _tiger_module():
    import importlib
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    return importlib.import_module('tiger_engine')


def _tiger_ready():
    try:
        mod = _tiger_module()
    except Exception:
        return False
    try:
        import torch  # noqa: F401
        import safetensors  # noqa: F401
    except Exception:
        return False
    return mod.find_model() is not None


def _dml_available():
    # DirectML 独立探测：包内 torch 是 CPU 版，cuda.is_available() 恒 False，
    # 不能连带关掉 ONNX 的 GPU 路径。STEMSAW_DML=0 强制退回纯 CPU。
    if os.environ.get('STEMSAW_DML', '1') == '0':
        return False
    try:
        import onnxruntime as ort
        return 'DmlExecutionProvider' in ort.get_available_providers()
    except Exception:
        return False


def separate_audio(input_path, output_dir, model='mdx_extra',
                   device='cuda', shifts=5, overlap=0.5,
                   quality_preset=None, engine='auto'):
    """
    音源分离（优先 SCNet ONNX，失败自动回退 Demucs）。

    参数:
        input_path:       输入音频文件路径
        output_dir:       输出目录
        model:            Demucs 模型名称 (默认: mdx_extra)
        device:           计算设备 (auto/cpu/cuda)
        shifts:           随机移位增强 (增大可提升质量但更慢, 默认: 5)
        overlap:          分块重叠率 (默认: 0.5)
        quality_preset:   品质预设: 'fast' 或 'quality'
        engine:           'auto' | 'onnx' | 'demucs'
                          auto = 有 SCNet 模型就用 SCNet，否则 demucs

    返回:
        stems 列表，每项包含 name, path, rms, peak, duration, instrument
    """
    global LAST_ENGINE
    # ─── 品质预设处理 ───────────────────────────────────────
    if quality_preset and quality_preset in QUALITY_PRESETS:
        preset = QUALITY_PRESETS[quality_preset]
        model = preset['model']
        shifts = preset['shifts']
        overlap = preset['overlap']
        print(f"[PRESET] 品质预设: {preset['description']}")
        print(f"   模型: {model}  shifts: {shifts}  overlap: {overlap}")

    # 量化模型依赖 diffq；缺失时自动换用等效非量化模型
    if model in DIFFQ_MODELS and not _diffq_available():
        fallback = MODEL_FALLBACK.get(model)
        if fallback:
            print(f"[WARN] 未安装 diffq，模型 '{model}' 无法加载")
            print(f"       -> 自动改用 '{fallback}'（效果相近，速度略慢）")
            model = fallback

    # ─── 影视三轨引擎: TIGER-DnR（对白/音乐/音效）────────────
    if quality_preset == 'cinematic' or engine == 'tiger':
        if not _tiger_ready():
            raise RuntimeError(
                "TIGER-DnR 模型未就绪：需要 models\\tiger_dnr\\ 下的 "
                "model.safetensors + config.json + code\\look2hear\\"
            )
        print("[ENGINE] TIGER-DnR（影视三轨：对白/音乐/音效，PyTorch/CUDA）")
        mod = _tiger_module()
        stems = mod.separate(input_path, output_dir,
                             device=('cuda' if device in ('cuda', 'auto') else 'cpu'))
        if not stems:
            raise RuntimeError("影视三轨引擎未返回结果")
        LAST_ENGINE = 'tiger'
        print(f"\n[STATS] 影视三轨结果:")
        for i, s in enumerate(stems, 1):
            print(f"   {i}. {s['instrument']}  响度: {s['rms']:.4f}  时长: {s['duration']}s")
        return stems

    # ─── 人声专用引擎: BS-RoFormer（只出 1 轨人声）────────────
    if quality_preset == 'vocals' or engine == 'bsr':
        # 是否同时输出伴奏（默认开，STEMSAW_INSTRUMENTAL=0 关闭）
        _want_inst = os.environ.get('STEMSAW_INSTRUMENTAL', '1') != '0'

        print("[ENGINE] BS-RoFormer SW（ONNX，6 声部）")
        mod = _bsr_module()
        want_gpu = device in ('cuda', 'auto') or _dml_available()
        stems = mod.separate(
            input_path, output_dir,
            model_path=os.environ.get('STEMSAW_BSR_MODEL'),
            device='dml' if want_gpu else 'cpu',
            export_instrumental=_want_inst,
            progress=lambda i, n: print(f"[BSR] 分块 {i}/{n}"),
        )

        if not stems:
            raise RuntimeError("人声引擎未返回结果")

        LAST_ENGINE = 'bsr'


        # 人声后处理链（默认开启，可用 STEMSAW_VOCAL_POST=0 关闭）
        if os.environ.get('STEMSAW_VOCAL_POST', '1') != '0':
            try:
                import vocal_post
                _vs = next((s for s in stems if s.get('name') == 'vocals'), stems[0])
                rms, peak = vocal_post.process_file(_vs['path'])
                _vs['rms'] = rms
                _vs['peak'] = peak
            except Exception as e:
                print(f"[WARN] 人声后处理失败，跳过: {e}")
        else:
            print("[POST] 已跳过后处理（STEMSAW_VOCAL_POST=0）")

        stems.sort(key=lambda s: 0 if s.get('name') == 'vocals' else 1)
        print(f"\n[STATS] 人声分离结果:")
        for i, s in enumerate(stems, 1):
            print(f"   {i}. {s['instrument']}  响度: {s['rms']:.4f}  时长: {s['duration']}s")
        return stems

    # ─── SCNet ONNX 引擎（质量优先，跳过 demucs 的破坏性后处理）──
    if engine in ('auto', 'onnx') and _scnet_ready():
        try:
            print("[ENGINE] SCNet ONNX（新引擎）")
            mod = _scnet_module()
            want_gpu = device in ('cuda', 'auto') or _dml_available()
            stems = mod.separate(
                input_path, output_dir,
                model_path=os.environ.get('STEMSAW_SCNET_MODEL'),
                device='dml' if want_gpu else 'cpu',
                stride_frames=(60 if quality_preset == 'quality' else 119),
            )
            if not stems:
                raise RuntimeError("SCNet 未返回任何 stem")
            # 只做防削波的统一缩放（scnet_engine 内部已处理），不再逐轨归一化
            stems.sort(key=lambda x: x['rms'], reverse=True)
            LAST_ENGINE = 'scnet'
            print(f"\n[STATS] SCNet 结果（按响度排序）:")
            for i, s in enumerate(stems, 1):
                print(f"   {i}. {s['instrument']:8s} [{s['name']}] "
                      f"响度: {s['rms']:.4f}  时长: {s['duration']}s")
            return stems
        except Exception as e:
            print(f"[WARN] SCNet 引擎不可用，回退 Demucs: {e}")
            if engine == 'onnx':
                raise
    elif engine == 'onnx':
        raise RuntimeError(
            "SCNet 引擎未就绪：需要 scnet_engine.py + onnxruntime + "
            "模型 scnet_int8_dml.onnx（可放到 %APPDATA%\\INTERSECT\\models\\ 或用 "
            "STEMSAW_SCNET_MODEL 环境变量指定）"
        )

    if not os.path.exists(input_path):
        raise FileNotFoundError(f"输入文件不存在: {input_path}")

    os.makedirs(output_dir, exist_ok=True)

    # 检查 demucs 是否安装
    installed, method = check_demucs_installed()
    if not installed:
        raise RuntimeError(
            "[FAIL] Demucs 未安装！\n"
            "请运行 setup.bat 安装依赖，或手动安装:\n"
            "  pip install demucs soundfile numpy\n"
            "或:\n"
            "  conda install -c conda-forge demucs"
        )

    # 确定使用的模型
    available_models = get_available_models()
    if available_models:
        if model in available_models:
            use_model = model
        else:
            use_model = available_models[0]
            print(f"[WARN] 模型 '{model}' 不可用，使用 '{use_model}' 代替")
    else:
        use_model = model  # 让 demucs 自己去处理

    model_config = MODEL_CONFIG.get(use_model, {})
    print(f"[Music] 使用模型: {use_model} ({model_config.get('description', '未知')})")
    print(f"[FILE] 输入文件: {input_path}")
    print(f"[DIR] 输出目录: {output_dir}")

    # ─── 构建命令 ─────────────────────────────────────────
    if method == 'demucs':
        cmd = [
            'demucs',
            '-n', use_model,
            '-o', output_dir,
            '--device', device,
        ]
    else:
        cmd = [
            sys.executable, '-m', 'demucs',
            '-n', use_model,
            '-o', output_dir,
            '--device', device,
        ]

    # 添加可选参数（仅当模型支持时）
    if shifts > 1:
        cmd.extend(['--shifts', str(shifts)])
    if overlap != 0.25:
        cmd.extend(['--overlap', str(overlap)])

    cmd.append(input_path)

    # ─── 执行分离 ─────────────────────────────────────────
    print(f"\n{'='*60}")
    print(f"... 正在执行音源分离...")
    print(f"   命令: {' '.join(cmd)}")
    print(f"{'='*60}\n")

    start_time = time.time()
    demucs_output = []

    try:
        # 使用实时输出模式
        process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            universal_newlines=True,
            encoding='utf-8',
            errors='replace',
            creationflags=_CREATIONFLAGS,
        )

        demucs_output = []
        for line in process.stdout:
            line = line.strip()
            if line:
                print(f"   {line}")
                demucs_output.append(line)

        process.wait()

        if process.returncode != 0:
            raise subprocess.CalledProcessError(process.returncode, cmd,
                                                 output='\n'.join(demucs_output))

    except subprocess.CalledProcessError as e:
        print(f"\n[FAIL] Demucs 执行失败 (退出码: {e.returncode})")
        # 打印最后 20 行输出帮助诊断
        tail = '\n'.join(demucs_output[-20:]) if demucs_output else '(无输出)'
        raise RuntimeError(
            f"音源分离失败: demucs 返回错误码 {e.returncode}\n"
            f"--- Demucs 最后输出 ---\n{tail}"
        )
    except FileNotFoundError:
        raise RuntimeError(
            "[FAIL] 找不到 demucs 命令！\n"
            "请确保 demucs 已正确安装并添加到系统 PATH。"
        )

    elapsed = time.time() - start_time
    print(f"\n 分离完成，耗时: {elapsed:.1f} 秒")

    # ─── 查找输出文件 ──────────────────────────────────────
    stem_dir = find_demucs_output_dir(output_dir, use_model, input_path)
    if not stem_dir:
        # 再做一次宽搜索
        time.sleep(1)
        stem_dir = find_demucs_output_dir(output_dir, use_model, input_path)

    if not stem_dir:
        dir_list = ''
        try:
            dir_list = '\n'.join(f'      {d}' for d in os.listdir(output_dir)[:20])
        except Exception:
            dir_list = '(无法列出目录)'
        tail = '\n'.join(demucs_output[-30:]) if demucs_output else '(无输出)'
        raise RuntimeError(
            f"[FAIL] 找不到 Demucs 输出目录！\n"
            f"   预期位置: {output_dir}/{use_model}/<filename>/\n"
            f"   输出目录内容:\n{dir_list}\n"
            f"--- Demucs 最后输出 ---\n{tail}"
        )

    print(f"[FILE] 输出位置: {stem_dir}")

    # ─── 分析 Stem 文件 ────────────────────────────────────
    stems = []
    silent_stems = []
    audio_extensions = ('.wav', '.mp3', '.flac', '.ogg', '.m4a')

    for f in sorted(os.listdir(stem_dir)):
        if not f.lower().endswith(audio_extensions):
            continue

        filepath = os.path.join(stem_dir, f)
        stem_name = os.path.splitext(f)[0]

        # 检测静音 stem
        if is_silent_stem(filepath):
            silent_stems.append(stem_name)
            print(f"   [SKIP] 静音 stem (能量过低): {stem_name}")
            try:
                os.remove(filepath)
            except Exception:
                pass
            continue

        # 归一化到 -0.1dB 峰值
        normalize_audio_stem(filepath, target_peak_db=-0.1)

        # 估算能量
        energy_info = estimate_audio_energy(filepath)
        rms = energy_info.get('rms', 0)

        # 确定乐器类型
        instrument = classify_instrument(stem_name)

        stems.append({
            'name': stem_name,
            'filename': f,
            'path': os.path.abspath(filepath),
            'rms': rms,
            'peak': energy_info.get('peak', 0),
            'duration': energy_info.get('duration', 0),
            'sample_rate': energy_info.get('sample_rate', 44100),
            'instrument': instrument,
        })

    if silent_stems:
        print(f"   [INFO] 已跳过 {len(silent_stems)} 个静音 stem: {', '.join(silent_stems)}")

    if not stems:
        raise RuntimeError(f"输出目录中没有找到有效的音频文件: {stem_dir}")

    # ─── Wiener 后置滤波 (减少串扰, +0.5dB SDR) ──────────
    stem_paths = [s['path'] for s in stems]
    refined_paths = apply_wiener_post_filter(stem_paths, input_path)
    # 更新路径（Wiener 滤波可能改变了输出位置）
    for s, rp in zip(stems, refined_paths):
        if rp != s['path']:
            s['path'] = rp

    # 按 RMS 能量排序（最响亮的在前）
    stems.sort(key=lambda x: x['rms'], reverse=True)

    print(f"\n[STATS] 检测到的乐器/声部 (按响度排序):")
    for i, stem in enumerate(stems, 1):
        print(f"   {i}. {stem['instrument']:8s}  [{stem['name']}]  "
              f"响度: {stem['rms']:.4f}  时长: {stem['duration']}s")

    return stems


def classify_instrument(stem_name):
    """根据 stem 名称分类乐器类型。"""
    name_lower = stem_name.lower().replace('_', ' ').replace('-', ' ')

    # 精确匹配
    for key, name in INSTRUMENT_NAMES.items():
        if key == name_lower:
            return name

    # 包含匹配
    for key, name in INSTRUMENT_NAMES.items():
        if key in name_lower:
            return name

    # 模糊匹配
    if 'drum' in name_lower or 'kick' in name_lower or 'snare' in name_lower:
        return '打击乐'
    if 'bass' in name_lower:
        return '贝斯'
    if 'vocal' in name_lower or 'voice' in name_lower or 'sing' in name_lower:
        return '人声'
    if 'guitar' in name_lower:
        return '吉他'
    if 'piano' in name_lower or 'key' in name_lower:
        return '钢琴'
    if 'violin' in name_lower or 'string' in name_lower or 'cello' in name_lower:
        return '弦乐'
    if 'wind' in name_lower or 'flute' in name_lower:
        return '管乐'

    # 如果都不匹配，返回原始名称的首字母大写形式
    return stem_name.replace('_', ' ').title()


def cleanup_temp_files(*paths):
    """清理临时文件和目录。"""
    for path in paths:
        if path and os.path.exists(path):
            try:
                if os.path.isdir(path):
                    shutil.rmtree(path, ignore_errors=True)
                    print(f"[CLEAN] 已清理目录: {path}")
                else:
                    os.remove(path)
                    print(f"[CLEAN] 已清理文件: {path}")
            except Exception as e:
                print(f"[WARN] 清理失败 ({path}): {e}")


def main():
    parser = argparse.ArgumentParser(
        description='[Music] 音乐乐器分离处理器 - SCNet ONNX / Demucs 双引擎',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
    python audio_processor.py song.wav ./output
    python audio_processor.py song.wav ./output --model htdemucs_6s --max-stems 3
    python audio_processor.py song.wav ./output --device cpu --shifts 2
        """
    )
    parser.add_argument('input', help='输入音频文件路径')
    parser.add_argument('output_dir', help='输出目录')
    parser.add_argument('--model', default='mdx_extra',
                        help='Demucs 模型名称 (默认: mdx_extra)')
    parser.add_argument('--max-stems', type=int, default=6,
                        help='最大返回 stem 数量 (默认: 6)')
    parser.add_argument('--device', default='cuda',
                        choices=['cuda', 'cpu'],
                        help='计算设备 (默认: cuda)')
    parser.add_argument('--shifts', type=int, default=5,
                        help='随机移位增强次数 (默认: 5, 越大越慢但质量更好)')
    parser.add_argument('--overlap', type=float, default=0.5,
                        help='分块重叠率 (默认: 0.5)')
    parser.add_argument('--preset', default=None,
                        choices=['fast', 'quality', 'vocals', 'cinematic'],
                        help='品质预设: fast / quality / vocals (仅人声) / cinematic (影视三轨)')
    parser.add_argument('--engine', default='auto',
                        choices=['auto', 'onnx', 'bsr', 'tiger', 'demucs'],
                        help='分离引擎: auto / onnx / bsr / tiger(影视三轨) / demucs')
    parser.add_argument('--keep-temp', action='store_true',
                        help='保留临时文件（不自动清理）')
    parser.add_argument('--json-only', action='store_true',
                        help='仅输出 JSON（无进度信息）')
    parser.add_argument('--cuda-arg', default='',
                        help='CUDA 参数 (可选，如 "--cuda-arg cuda" 用于强制CUDA)')

    args = parser.parse_args()

    # 自动检测 CUDA 可用性
    device = args.device
    if device == 'cuda':
        try:
            import torch
            if not torch.cuda.is_available():
                print("[WARN] PyTorch CUDA not available, falling back to CPU")
                device = 'cpu'
        except ImportError:
            device = 'cpu'

    if not args.json_only:
        print("=" * 60)
        print(f"  [Music] 音乐乐器分离处理器 v{VERSION}")
        print("  Music Instrument Separation Processor")
        print(f"  Device: {device.upper()}")
        print("=" * 60)

    try:
        # 执行分离
        stems = separate_audio(
            input_path=args.input,
            output_dir=args.output_dir,
            model=args.model,
            device=device,
            shifts=args.shifts,
            overlap=args.overlap,
            quality_preset=args.preset,
            engine=args.engine,
        )

        # 限制返回数量
        if args.preset == 'vocals':
            selected_stems = list(stems)     # 人声 + 伴奏，都要
        else:
            selected_stems = stems[:args.max_stems]

        # 构建结果
        result = {
            'success': True,
            'model_used': ('scnet-int8' if LAST_ENGINE == 'scnet' else args.model),
            'engine_used': LAST_ENGINE,
            'total_stems_found': len(stems),
            'stems': selected_stems,
            'all_stems': stems,  # 完整的 stem 列表供参考
        }

        # 输出 JSON 标记行（供 DaVinci Resolve 脚本解析）
        json_output = json.dumps(result, ensure_ascii=False, indent=2)
        print('\n' + '=' * 60)
        print('__RESULT_JSON_START__')
        print(json_output)
        print('__RESULT_JSON_END__')

        return result

    except Exception as e:
        error_result = {
            'success': False,
            'error': str(e),
            'error_type': type(e).__name__,
        }
        print('\n__RESULT_JSON_START__')
        print(json.dumps(error_result, ensure_ascii=False, indent=2))
        print('__RESULT_JSON_END__')
        sys.exit(1)


if __name__ == '__main__':
    main()
