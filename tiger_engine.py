# -*- coding: utf-8 -*-
"""
TIGER-DnR 影视三轨引擎（StemSaw v3.6）
========================================
模型: TIGER-DnR (JusperLee)，权重 Apache-2.0，代码 MIT
输出: dialogue / music / effects —— 对白 / 音乐 / 音效

与乐器分离的区别：它不拆乐器，而是判断"这段声音属于对白、配乐还是音效"，
适合给成片做对白提取、配乐去除、音效保留。

规格:
  采样率 44100，单声道模型（左右声道各自作为一个 batch）
  分块 12 秒，步长 4 秒，重叠区按权重平均
  三个 head 分别产出三轨（索引映射见下）

用法:
    python tiger_engine.py <输入音频> <输出目录> [--device cuda|cpu]
"""
import argparse
import json
import os
import sys
import time
import numpy as np
import soundfile as sf
import torch

SR = 44100
CHUNK = SR * 12
HOP = SR * 4
STEMS = ("dialogue", "music", "effects")
INSTRUMENT_CN = {"dialogue": "对白", "music": "音乐", "effects": "音效"}

_HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DIR = os.path.join(_HERE, "models", "tiger_dnr")

_cache = {}


def _model_dir(explicit=None):
    return explicit or os.environ.get("STEMSAW_TIGER_DIR") or DEFAULT_DIR


def find_model(explicit=None):
    d = _model_dir(explicit)
    need = [
        os.path.join(d, "model.safetensors"),
        os.path.join(d, "config.json"),
        os.path.join(d, "code", "look2hear", "models", "tiger_dnr.py"),
    ]
    if all(os.path.isfile(p) for p in need):
        return d
    return None


def _load_model(device):
    if "model" in _cache:
        return _cache["model"]

    d = find_model()
    if not d:
        raise FileNotFoundError(
            "找不到 TIGER-DnR 模型。需要：\n"
            f"  {os.path.join(DEFAULT_DIR, 'model.safetensors')}\n"
            f"  {os.path.join(DEFAULT_DIR, 'config.json')}\n"
            f"  {os.path.join(DEFAULT_DIR, 'code', 'look2hear', ...)}"
        )
    code_dir = os.path.join(d, "code")
    if code_dir not in sys.path:
        sys.path.insert(0, code_dir)

    from safetensors.torch import load_file
    from look2hear.models.tiger_dnr import TIGERDNR

    cfg = json.loads(open(os.path.join(d, "config.json"), encoding="utf-8").read())
    t0 = time.time()
    model = TIGERDNR(**cfg)
    model.load_state_dict(load_file(os.path.join(d, "model.safetensors"), device="cpu"), strict=True)
    model.eval().to(device)
    print(f"[TIGER] 模型加载 {time.time() - t0:.1f}s  "
          f"num_sources={cfg.get('num_sources')}  win={cfg.get('win')}  stride={cfg.get('stride')}")
    _cache["model"] = model
    return model


def _resample(x, sr_from, sr_to):
    if sr_from == sr_to:
        return x.astype("float32")
    import torchaudio
    return torchaudio.functional.resample(torch.from_numpy(x.astype("float32")),
                                          sr_from, sr_to).numpy()


def separate(input_path, output_dir, device="cuda", progress=None):
    if device == "cuda" and not torch.cuda.is_available():
        print("[TIGER] CUDA 不可用，回退 CPU")
        device = "cpu"

    t0 = time.time()
    model = _load_model(device)
    # 上游 forward 从三个独立网络里各取一个索引
    heads = (model.dialog, model.music, model.effect)
    indices = (2, 0, 1)

    with sf.SoundFile(input_path) as f:
        src_sr = f.samplerate
        x = f.read(dtype="float32", always_2d=True).T
    if x.shape[0] == 1:
        x = np.vstack([x, x])
    elif x.shape[0] > 2:
        x = x[:2]
    x = _resample(x, src_sr, SR)
    ch, L = x.shape
    starts = list(range(-(CHUNK - HOP), L, HOP))
    print(f"[TIGER] 输入 {src_sr}Hz -> {SR}Hz, {L / SR:.1f}s, "
          f"分块 {CHUNK / SR:.0f}s 步长 {HOP / SR:.0f}s, 共 {len(starts)} 窗")

    acc = np.zeros((3, ch, L + CHUNK), dtype="float32")
    wsum = np.zeros(L + CHUNK, dtype="float32")

    t_infer = 0.0
    for i, s in enumerate(starts):
        a, b = max(0, s), min(L, s + CHUNK)
        block = x[:, a:b]
        padded = np.zeros((ch, CHUNK), dtype="float32")
        padded[:, a - s:a - s + block.shape[1]] = block

        t1 = time.time()
        # [ch, 1, CHUNK]：每声道作为 batch 的一项（模型是单声道）
        tensor = torch.from_numpy(padded).unsqueeze(1).to(device)
        with torch.inference_mode():
            for k, (head, idx) in enumerate(zip(heads, indices)):
                pred = head(tensor)[:, idx, :].cpu().numpy()      # [ch, CHUNK]
                acc[k, :, a:b] += pred[:, a - s:a - s + (b - a)]
        t_infer += time.time() - t1
        wsum[a:b] += 1.0

        if progress and (i % 3 == 0 or i == len(starts) - 1):
            progress(i + 1, len(starts))

    print(f"[TIGER] 推理 {t_infer:.1f}s（{len(starts)} 窗，{t_infer / max(len(starts), 1):.2f}s/窗）")

    w = np.maximum(wsum[:L], 1e-6)
    run_dir = os.path.join(output_dir, "tiger")
    os.makedirs(run_dir, exist_ok=True)

    stems = []
    for k, name in enumerate(STEMS):
        y = acc[k, :, :L] / w
        peak = float(np.max(np.abs(y))) + 1e-12
        lim = 10 ** (-1.0 / 20)
        if peak > lim:
            y = y * (lim / peak)
        p = os.path.join(run_dir, f"{name}.wav")
        sf.write(p, y.T, SR, subtype="PCM_24")
        rms = float(np.sqrt(np.mean(y ** 2)))
        stems.append({
            "name": name,
            "filename": f"{name}.wav",
            "path": os.path.abspath(p),
            "rms": rms,
            "peak": float(np.max(np.abs(y))),
            "duration": round(L / SR, 2),
            "sample_rate": SR,
            "instrument": INSTRUMENT_CN[name],
        })
        print(f"[TIGER] {INSTRUMENT_CN[name]}: {p}  rms={20 * np.log10(rms + 1e-12):.1f} dB")

    print(f"[TIGER] 总耗时 {time.time() - t0:.1f}s")
    return stems


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("input")
    ap.add_argument("output_dir")
    ap.add_argument("--device", default="cuda")
    a = ap.parse_args()
    res = separate(a.input, a.output_dir, a.device,
                   progress=lambda i, n: print(f"   [{i}/{n}]"))
    for s in res:
        print(f"  {s['instrument']}  {s['path']}")


if __name__ == "__main__":
    main()
