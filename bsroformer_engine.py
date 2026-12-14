# -*- coding: utf-8 -*-
"""
BS-RoFormer 人声分离引擎（StemSaw 专用）
==========================================
模型: bs_roformer_sw_6stem_dml.onnx  (jarredou / BS-ROFO-SW-Fixed, 6 stem)
规格: 波形域, 输入 audio [1,2,131072] -> 输出 stems [1,6,2,131072]
      采样率 44100, 6 个 stem 顺序: bass, drums, other, vocals, guitar, piano
      分块 131072 样本 (2.97s)，推荐 50% 重叠

只输出人声；同时可顺带导出"其余 5 轨之和"，供二次净化（谱减）使用。

v3.4 改动
---------
- 默认**不再逐块峰值归一化**（波形模型对输入幅度敏感，逐块归一化会造成
  相邻块电平起伏 → 忽大忽小 / 水声 artifact）
- 重叠率可调（0.5 / 0.75）
- 可导出 others.wav（其余声部之和）

用法:
    python bsroformer_engine.py <输入音频> <输出目录> [--overlap 0.5] [--norm none|peak]
"""
import argparse
import os
import time
import numpy as np
import soundfile as sf
import torch
import torchaudio

SR = 44100
CHUNK = 131072
STEM_ORDER = ["bass", "drums", "other", "vocals", "guitar", "piano"]
VOCAL_INDEX = STEM_ORDER.index("vocals")

_MODEL_NAME = "bs_roformer_sw_6stem_dml.onnx"

_HERE = os.path.dirname(os.path.abspath(__file__))
_APPDATA = os.environ.get("APPDATA", "")
_LOCALAPPDATA = os.environ.get("LOCALAPPDATA", "")

_CANDIDATES = [os.path.join(_HERE, "models", _MODEL_NAME)]
if _APPDATA:
    _CANDIDATES.append(os.path.join(_APPDATA, "INTERSECT", "models", _MODEL_NAME))
if _LOCALAPPDATA:
    _CANDIDATES.append(os.path.join(_LOCALAPPDATA, "INTERSECT", "models", _MODEL_NAME))


def find_model(explicit=None):
    if explicit and os.path.isfile(explicit):
        return explicit
    env = os.environ.get("STEMSAW_BSR_MODEL")
    if env and os.path.isfile(env):
        return env
    for p in _CANDIDATES:
        if os.path.isfile(p):
            return p
    return None


def _resample(x, sr_from, sr_to):
    if sr_from == sr_to:
        return x.astype("float32")
    return torchaudio.functional.resample(torch.from_numpy(x.astype("float32")),
                                          sr_from, sr_to).numpy()


def _make_session(model_path, device="auto"):
    import onnxruntime as ort
    so = ort.SessionOptions()
    so.log_severity_level = 3
    avail = ort.get_available_providers()
    chain = []
    if device in ("auto", "dml", "gpu") and "DmlExecutionProvider" in avail:
        chain.append("DmlExecutionProvider")
    chain.append("CPUExecutionProvider")
    return ort.InferenceSession(model_path, so, providers=chain), chain[0]


def separate(input_path, output_dir, model_path=None, device="auto", progress=None,
             tta=False, overlap=0.5, norm="none", export_others=False, clean=False,
             export_instrumental=True):
    """分离人声

    tta           : 左右声道互换再平均（本曲实测收益极小，默认关）
    overlap       : 分块重叠率 0.5 / 0.75
    norm          : 'none'（默认，推荐）或 'peak'（逐块峰值归一化，旧行为）
    export_others : 额外写出 others.wav（其余 5 轨之和）
    export_instrumental : 同时输出伴奏（= 全部分离轨之和 − 人声），默认开
    clean         : 用 others 做谱减，压掉人声里的伴奏残留
    """
    model_path = find_model(model_path)
    if not model_path:
        raise FileNotFoundError(
            f"找不到人声模型（{_MODEL_NAME}）。\n"
            "请放到 安装目录\\models\\ 下，或设置环境变量 STEMSAW_BSR_MODEL"
        )

    t0 = time.time()
    sess, provider = _make_session(model_path, device)
    print(f"[BSR] 模型: {os.path.basename(model_path)} "
          f"({os.path.getsize(model_path) / 1024 / 1024:.0f} MB)")
    print(f"[BSR] 后端: {provider}   重叠: {overlap:.0%}   归一化: {norm}   "
          f"净化: {'开' if clean else '关'}")

    with sf.SoundFile(input_path) as f:
        src_sr = f.samplerate
        x = f.read(dtype="float32", always_2d=True).T
    if x.shape[0] == 1:
        x = np.vstack([x, x])
    elif x.shape[0] > 2:
        x = x[:2]
    x = _resample(x, src_sr, SR)
    L = x.shape[1]
    print(f"[BSR] 输入 {src_sr}Hz -> {SR}Hz, 时长 {L / SR:.1f}s")

    stride = max(1, int(round(CHUNK * (1.0 - float(overlap)))))
    offsets = list(range(0, L, stride))
    print(f"[BSR] 分块 {len(offsets)} 个（每块 {CHUNK / SR:.2f}s，步长 {stride / SR:.2f}s）")

    acc_v = np.zeros((2, L + CHUNK), dtype="float32")
    acc_o = np.zeros((2, L + CHUNK), dtype="float32")
    wsum = np.zeros(L + CHUNK, dtype="float32")
    win = np.hanning(CHUNK).astype("float32")
    win = np.maximum(win, 1e-4)

    for idx, off in enumerate(offsets):
        chunk = np.zeros((2, CHUNK), dtype="float32")
        avail = min(CHUNK, L - off)
        if avail <= 0:
            break
        chunk[:, :avail] = x[:, off:off + avail]

        if norm == "peak":
            gain = float(np.max(np.abs(chunk)))
            if gain < 1e-5:
                continue
            xn = chunk / gain
        else:
            gain = 1.0
            xn = chunk

        inp = xn[np.newaxis, ...].astype("float32")
        out = sess.run(None, {"audio": inp})[0][0]      # [6,2,CHUNK]
        voc = out[VOCAL_INDEX]
        oth = out.sum(axis=0) - voc

        if tta:
            inp_sw = np.ascontiguousarray(inp[:, ::-1, :])
            o2 = sess.run(None, {"audio": inp_sw})[0][0]
            voc = 0.5 * (voc + o2[VOCAL_INDEX][::-1])
            oth = 0.5 * (oth + (o2.sum(axis=0) - o2[VOCAL_INDEX])[::-1])

        acc_v[:, off:off + CHUNK] += voc * gain * win
        acc_o[:, off:off + CHUNK] += oth * gain * win
        wsum[off:off + CHUNK] += win

        if progress:
            progress(idx + 1, len(offsets))

    print(f"[BSR] 推理完成，耗时 {time.time() - t0:.1f}s")

    w = np.maximum(wsum[:L], 1e-6)
    voc = acc_v[:, :L] / w
    oth = acc_o[:, :L] / w

    run_dir = os.path.join(output_dir, "bsr_vocals")
    os.makedirs(run_dir, exist_ok=True)

    if export_others:
        sf.write(os.path.join(run_dir, "others.wav"), oth.T, SR, subtype="PCM_24")

    if clean:
        import vocal_clean
        print("[BSR] 二次净化（谱减）…")
        voc = vocal_clean.clean(voc, oth, SR)

    # 人声与伴奏必须用同一个增益，否则两者相加不再等于原曲
    lim = 10 ** (-1.0 / 20)
    peak_v = float(np.max(np.abs(voc))) + 1e-12
    peak_o = float(np.max(np.abs(oth))) + 1e-12 if export_instrumental else 0.0
    peak = max(peak_v, peak_o)
    if peak > lim:
        g = lim / peak
        voc = voc * g
        if export_instrumental:
            oth = oth * g
        print(f"[BSR] 衰减 {-20 * np.log10(g):.2f} dB 防削波"
              + ("（人声/伴奏同增益）" if export_instrumental else ""))

    p = os.path.join(run_dir, "vocals.wav")
    sf.write(p, voc.T, SR, subtype="PCM_24")
    rms = float(np.sqrt(np.mean(voc ** 2)))
    print(f"[BSR] 人声: {p}  rms={20 * np.log10(rms + 1e-12):.1f} dB")

    stems = [{
        "name": "vocals",
        "filename": "vocals.wav",
        "path": os.path.abspath(p),
        "rms": rms,
        "peak": float(np.max(np.abs(voc))),
        "duration": round(L / SR, 2),
        "sample_rate": SR,
        "instrument": "人声",
    }]

    if export_instrumental:
        pi = os.path.join(run_dir, "instrumental.wav")
        sf.write(pi, oth.T, SR, subtype="PCM_24")
        rms_i = float(np.sqrt(np.mean(oth ** 2)))
        print(f"[BSR] 伴奏: {pi}  rms={20 * np.log10(rms_i + 1e-12):.1f} dB")
        stems.append({
            "name": "instrumental",
            "filename": "instrumental.wav",
            "path": os.path.abspath(pi),
            "rms": rms_i,
            "peak": float(np.max(np.abs(oth))),
            "duration": round(L / SR, 2),
            "sample_rate": SR,
            "instrument": "伴奏",
        })

    return stems


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("input")
    ap.add_argument("output_dir")
    ap.add_argument("--model", default=None)
    ap.add_argument("--device", default="auto")
    ap.add_argument("--overlap", type=float, default=0.5)
    ap.add_argument("--norm", default="none", choices=["none", "peak"])
    ap.add_argument("--tta", action="store_true")
    ap.add_argument("--clean", action="store_true")
    a = ap.parse_args()
    res = separate(a.input, a.output_dir, a.model, a.device,
                   progress=lambda i, n: print(f"   [{i}/{n}]"),
                   tta=a.tta, overlap=a.overlap, norm=a.norm, clean=a.clean)
    for s in res:
        print(f"  {s['instrument']}  {s['path']}")


if __name__ == "__main__":
    main()
