# -*- coding: utf-8 -*-
"""
二次净化：用"其余声部之和"对人人声做谱减（抑制伴奏残留）
==========================================================
原理
----
BS-RoFormer 输出的 6 条轨加起来约等于原曲。人声轨里残留的伴奏成分，
在"其余 5 轨之和"里一定也存在（且更强）。

对每个时频点，用两者幅度构造软掩码：

    mask = |V|^p / (|V|^p + (alpha*|O|)^p + eps)

V 是人声谱，O 是其余声部谱。伴奏残留处 |O| 大、掩码小 → 被压掉；
真正的人声处 |V| 远大于 |O| → 掩码接近 1，保留。

alpha 越大压得越狠（但会吃掉与伴奏同频的人声泛音）。

用法:
    python vocal_clean.py <vocals.wav> <others.wav> <输出.wav> [--alpha 0.8]
"""
import argparse
import numpy as np
import soundfile as sf
import torch

N_FFT = 4096
HOP = 1024


def _stft(x):
    w = torch.hann_window(N_FFT)
    return torch.stft(torch.from_numpy(np.ascontiguousarray(x)), n_fft=N_FFT,
                      hop_length=HOP, window=w, center=True,
                      normalized=False, return_complex=True)


def _istft(spec, length):
    w = torch.hann_window(N_FFT)
    return torch.istft(spec, n_fft=N_FFT, hop_length=HOP, window=w,
                       center=True, length=length).numpy()


def clean(voc, oth, sr, alpha=0.8, power=1.0, floor=0.05):
    """voc/oth: [2, L] float32 -> 净化后的 [2, L]"""
    n = min(voc.shape[1], oth.shape[1])
    voc, oth = voc[:, :n], oth[:, :n]

    V = _stft(voc)
    O = _stft(oth)
    aV = torch.abs(V)
    aO = torch.abs(O) * alpha

    mask = aV ** power / (aV ** power + aO ** power + 1e-8)
    mask = torch.clamp(mask, min=floor, max=1.0)

    y = _istft(V * mask, n)
    return y


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("vocals")
    ap.add_argument("others")
    ap.add_argument("output")
    ap.add_argument("--alpha", type=float, default=0.8)
    a = ap.parse_args()

    v, sr = sf.read(a.vocals, dtype="float32", always_2d=True)
    o, _ = sf.read(a.others, dtype="float32", always_2d=True)
    y = clean(v.T, o.T, sr, alpha=a.alpha)

    peak = float(np.max(np.abs(y))) + 1e-12
    lim = 10 ** (-1.0 / 20)
    if peak > lim:
        y = y * (lim / peak)
    sf.write(a.output, y.T, sr, subtype="PCM_24")

    r0 = 20 * np.log10(np.sqrt(np.mean(v ** 2)) + 1e-12)
    r1 = 20 * np.log10(np.sqrt(np.mean(y ** 2)) + 1e-12)
    print(f"净化前 {r0:.1f} dB -> 净化后 {r1:.1f} dB  (alpha={a.alpha})")
    print(f"输出: {a.output}")


if __name__ == "__main__":
    main()
