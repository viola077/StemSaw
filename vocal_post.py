# -*- coding: utf-8 -*-
"""
人声后处理链（StemSaw v3.x 可选）
==================================
针对分离后常见的「虚浮 / 发闷 / 齿音毛刺」做听感修复：

  1. 高通 80 Hz          去低频隆隆与喷麦
  2. 低通 17 kHz         去 int8 量化残留的高频嘶声
  3. 存在感 EQ 2.5 kHz   +2.5 dB，把人声往前推
  4. 去齿音 5.5 kHz 以上 动态压掉刺耳齿音
  5. 谐波激励            补回丢失的泛音 / 空气感
  6. 轻压缩              收敛忽大忽小

注意：这是"听感修复"，不增加分离精度。

用法:
    python vocal_post.py <人声wav> <输出wav>
"""
import argparse
import numpy as np
import soundfile as sf
import torch
import torchaudio
import torchaudio.functional as AF


def _env(x, sr, attack_ms=10.0, release_ms=120.0):
    """单极点包络跟随（取绝对值峰值）"""
    a = np.exp(-1.0 / (sr * attack_ms / 1000.0))
    r = np.exp(-1.0 / (sr * release_ms / 1000.0))
    out = np.empty_like(x)
    prev = 0.0
    for i, v in enumerate(x):
        c = a if v > prev else r
        prev = c * prev + (1 - c) * v
        out[i] = prev
    return out


def process(x, sr, deess=True, excite=True, comp=True, eq=True):
    """x: [ch, n] float32 -> [ch, n] float32"""
    t = torch.from_numpy(np.ascontiguousarray(x))
    if t.shape[0] == 1:
        t = t.repeat(2, 1)

    # 1) 高通 / 低通
    t = AF.highpass_biquad(t, sr, 80.0, Q=0.707)
    t = AF.lowpass_biquad(t, sr, 17000.0, Q=0.707)

    # 2) 存在感
    if eq:
        t = AF.equalizer_biquad(t, sr, 2500.0, gain=2.5, Q=1.0)
        t = AF.equalizer_biquad(t, sr, 350.0, gain=1.0, Q=1.2)

    # 3) 去齿音：高频带单独做动态衰减
    if deess:
        hf = AF.highpass_biquad(t, sr, 5500.0, Q=0.707)
        lf = t - hf
        mono = hf.mean(dim=0).abs().numpy()
        env = _env(mono, sr, 3.0, 60.0)
        thr = np.percentile(env, 92) + 1e-9        # 只有最刺的 8% 被压
        ratio = np.clip(thr / (env + 1e-9), 0.25, 1.0)
        gain = 1.0 - 0.75 * (1.0 - ratio)          # 最多压 12 dB
        g = torch.from_numpy(gain.astype("float32"))
        hf = hf * g
        t = lf + hf

    # 4) 谐波激励（补空气感）
    if excite:
        band = AF.highpass_biquad(t, sr, 3500.0, Q=0.707)
        harm = torch.tanh(band * 3.0) / 3.0
        t = t + harm * 0.10

    # 5) 轻压缩
    if comp:
        mono = t.mean(dim=0).abs().numpy()
        env = _env(mono, sr, 15.0, 150.0)
        env_db = 20 * np.log10(env + 1e-9)
        thr_db, ratio = -20.0, 2.5
        over = np.maximum(env_db - thr_db, 0.0)
        gr_db = over * (1.0 - 1.0 / ratio)
        g = torch.from_numpy((10 ** (-gr_db / 20)).astype("float32"))
        t = t * g
        # 补偿增益
        t = t * 1.35

    # 6) 等响补偿：处理前后 RMS 对齐，保证 A/B 对比公平
    rms_in = float(np.sqrt(np.mean(x ** 2)) + 1e-12)
    rms_out = float(np.sqrt(np.mean(t.numpy() ** 2)) + 1e-12)
    t = t * (rms_in / rms_out)

    # 7) 防削波
    peak = float(t.abs().max()) + 1e-12
    lim = 10 ** (-1.0 / 20)
    if peak > lim:
        t = t * (lim / peak)

    return t.numpy()


def process_file(path, out_path=None):
    """就地处理一个 wav 文件，返回 (rms, peak)"""
    import os
    x, sr = sf.read(path, dtype="float32", always_2d=True)
    y = process(x.T, sr)
    dst = out_path or path
    sf.write(dst, y.T, sr, subtype="PCM_24")
    rms = float(np.sqrt(np.mean(y ** 2)))
    peak = float(np.max(np.abs(y)))
    print(f"[POST] 人声后处理完成: {os.path.basename(dst)}  "
          f"rms={20 * np.log10(rms + 1e-12):.1f} dB")
    return rms, peak


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("input")
    ap.add_argument("output")
    a = ap.parse_args()
    x, sr = sf.read(a.input, dtype="float32", always_2d=True)
    y = process(x.T, sr)
    sf.write(a.output, y.T, sr, subtype="PCM_24")
    print(f"已处理: {a.output}")


if __name__ == "__main__":
    main()
