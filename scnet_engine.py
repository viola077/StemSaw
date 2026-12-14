# -*- coding: utf-8 -*-
"""
SCNet ONNX 分离引擎（StemSaw 专用）
=====================================
模型: scnet_int8_dml.onnx  (SCNet, 4 stem: drums/bass/other/vocals)
规格: mix_spec [1,4,2049,476] -> stems_spec [1,16,2049,476]
      STFT n_fft=4096 hop=1024 矩形窗 normalized  center=True
      4 通道 = 2声道 × (实部,虚部)，顺序 [L_re, L_im, R_re, R_im]

关键点：**逐段峰值归一化**。模型是 int8 量化的，若按全曲峰值缩放，
安静段落信号过小、量化噪声会主导，听起来就是"电流声"（实测高频噪声高 20 dB）。

用法:
    python scnet_engine.py <输入音频> <输出目录> [--model 模型路径] [--device cpu|dml]
"""
import argparse
import os
import time
import numpy as np
import soundfile as sf
import torch
import torchaudio

SR = 44100
N_FFT = 4096
HOP = 1024
FRAMES = 476
SEG_SAMPLES = (FRAMES - 1) * HOP          # 486400 = 11.03s
STRIDE_FRAMES = 119                       # ≈2.76s，与官方 stride_samples 121275 对齐
STEMS = ["drums", "bass", "other", "vocals"]
INSTRUMENT_CN = {"drums": "打击乐", "bass": "贝斯", "other": "其他乐器", "vocals": "人声"}

_DEFAULT_MODEL_CANDIDATES = [
    # 1) 随插件分发的本地副本（推荐，卸载 INTERSECT 也不受影响）
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "models", "scnet_int8_dml.onnx"),
    # 2) 复用 INTERSECT 已下载的模型
    os.path.expandvars(r"%APPDATA%\INTERSECT\models\scnet_int8_dml.onnx"),
    os.path.expandvars(r"%LOCALAPPDATA%\INTERSECT\models\scnet_int8_dml.onnx"),
]


def find_model(explicit=None):
    if explicit and os.path.isfile(explicit):
        return explicit
    env = os.environ.get("STEMSAW_SCNET_MODEL")
    if env and os.path.isfile(env):
        return env
    for p in _DEFAULT_MODEL_CANDIDATES:
        if os.path.isfile(p):
            return p
    return None


def _resample(x, sr_from, sr_to):
    if sr_from == sr_to:
        return x.astype("float32")
    t = torch.from_numpy(x.astype("float32"))
    return torchaudio.functional.resample(t, sr_from, sr_to).numpy()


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


def _stft(x_np):
    W = torch.ones(N_FFT, dtype=torch.float32)
    return torch.stft(torch.from_numpy(x_np), n_fft=N_FFT, hop_length=HOP, window=W,
                      center=True, normalized=True, return_complex=True)


def _istft(spec, length):
    W = torch.ones(N_FFT, dtype=torch.float32)
    return torch.istft(spec, n_fft=N_FFT, hop_length=HOP, window=W,
                       center=True, normalized=True, length=length).numpy()


def separate(input_path, output_dir, model_path=None, device="auto", progress=None,
             stride_frames=STRIDE_FRAMES):
    """返回 stems 列表（与 audio_processor.separate_audio 相同结构）

    stride_frames: 分段步长（帧）。越小重叠越多、边缘越平滑、越慢。
                   119 ≈ 快速；60 ≈ 高品质
    """
    model_path = find_model(model_path)
    if not model_path:
        raise FileNotFoundError("找不到 SCNet 模型文件（scnet_int8_dml.onnx）")

    t0 = time.time()
    sess, provider = _make_session(model_path, device)
    print(f"[SCNet] 模型: {os.path.basename(model_path)}")
    print(f"[SCNet] 推理后端: {provider}")

    # ── 读取 & 重采样到 44.1k ────────────────────────────
    with sf.SoundFile(input_path) as f:
        src_sr = f.samplerate
        x = f.read(dtype="float32", always_2d=True).T
    if x.shape[0] == 1:
        x = np.vstack([x, x])
    elif x.shape[0] > 2:
        x = x[:2]
    x = _resample(x, src_sr, SR)
    L = x.shape[1]
    print(f"[SCNet] 输入 {src_sr}Hz -> {SR}Hz, 时长 {L / SR:.1f}s")

    stride = max(1, int(stride_frames))
    stride_samples = stride * HOP
    offsets = list(range(0, L, stride_samples))

    print(f"[SCNet] 分段 {len(offsets)} 个（步长 {stride} 帧 = {stride_samples / SR:.2f}s，"
          f"每段 {SEG_SAMPLES / SR:.2f}s，逐段归一化）")

    # ── 累加缓冲 ─────────────────────────────────────────
    acc = np.zeros((4, 2, L + SEG_SAMPLES), dtype="float32")
    wsum = np.zeros(L + SEG_SAMPLES, dtype="float32")
    win = np.hanning(SEG_SAMPLES).astype("float32")
    win = np.maximum(win, 1e-4)

    n_used = 0
    for idx, off in enumerate(offsets):
        chunk = np.zeros((2, SEG_SAMPLES), dtype="float32")
        avail = min(SEG_SAMPLES, L - off)
        if avail <= 0:
            break
        chunk[:, :avail] = x[:, off:off + avail]

        # 逐段峰值归一化（int8 模型的关键）
        gain = float(np.max(np.abs(chunk)))
        if gain < 1e-5:                     # 整段静音，跳过，不污染累加
            continue
        xn = chunk / gain

        spec = _stft(xn)                    # [2,2049,476]
        r = torch.view_as_real(spec)        # [2,2049,476,2]
        inp = r.permute(0, 3, 1, 2).reshape(4, 2049, FRAMES).unsqueeze(0)
        out = sess.run(None, {"mix_spec": inp.numpy().astype("float32")})[0]

        t = torch.from_numpy(out[0]).reshape(4, 2, 2, 2049, FRAMES)
        t = t.permute(0, 1, 3, 4, 2).contiguous()          # [4,2,F,T,ri]
        stems_spec = torch.view_as_complex(t)

        for i in range(4):
            y = _istft(stems_spec[i], SEG_SAMPLES) * gain
            acc[i, :, off:off + SEG_SAMPLES] += y * win
        wsum[off:off + SEG_SAMPLES] += win
        n_used += 1

        if progress and (idx % 5 == 0 or idx == len(offsets) - 1):
            progress(idx + 1, len(offsets))

    print(f"[SCNet] 有效分段 {n_used}/{len(offsets)}，分离完成，耗时 {time.time() - t0:.1f}s")

    # ── 归一化累加 & 统一防削波（保持各轨相对电平）────────
    w = np.maximum(wsum[:L], 1e-6)
    stems_y = np.zeros((4, 2, L), dtype="float32")
    peak_all = 0.0
    for i in range(4):
        y = (acc[i, :, :L] / w)
        stems_y[i] = y
        peak_all = max(peak_all, float(np.max(np.abs(y))))

    lim = 10 ** (-1.0 / 20)                 # -1 dBFS
    g_lim = (lim / peak_all) if peak_all > lim else 1.0
    if g_lim < 1.0:
        stems_y *= g_lim
        print(f"[SCNet] 整体衰减 {-20 * np.log10(g_lim):.2f} dB 防削波（各轨同比例）")

    # ── 写盘（丢掉"实际不存在"的声部）────────────────────
    run_dir = os.path.join(output_dir, "scnet")
    os.makedirs(run_dir, exist_ok=True)

    rms_all = [float(np.sqrt(np.mean(stems_y[i] ** 2))) for i in range(4)]
    ref_rms = max(rms_all) + 1e-12
    ref_db = 20 * np.log10(ref_rms + 1e-12)
    drop_below = float(os.environ.get("STEMSAW_STEM_DROP_DB", "25"))

    stems = []
    dropped = []
    for i, name in enumerate(STEMS):
        rdb = 20 * np.log10(rms_all[i] + 1e-12)
        if rdb < ref_db - drop_below:          # 比最响的一轨低 25dB 以上 → 视为不存在
            dropped.append((name, rdb))
            continue
        y = stems_y[i]
        p = os.path.join(run_dir, f"{name}.wav")
        sf.write(p, y.T, SR, subtype="PCM_24")
        stems.append({
            "name": name,
            "filename": f"{name}.wav",
            "path": os.path.abspath(p),
            "rms": rms_all[i],
            "peak": float(np.max(np.abs(y))),
            "duration": round(L / SR, 2),
            "sample_rate": SR,
            "instrument": INSTRUMENT_CN[name],
        })

    if dropped:
        print(f"[SCNet] 跳过实际不存在的声部（比最响轨低 >{drop_below:.0f}dB）: "
              + "、".join(f"{INSTRUMENT_CN[n]}({d:.0f}dB)" for n, d in dropped))
    return stems


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("input")
    ap.add_argument("output_dir")
    ap.add_argument("--model", default=None)
    ap.add_argument("--device", default="auto")
    ap.add_argument("--stride", type=int, default=STRIDE_FRAMES)
    a = ap.parse_args()
    res = separate(a.input, a.output_dir, a.model, a.device,
                   progress=lambda i, n: print(f"   [{i}/{n}]"), stride_frames=a.stride)
    print()
    for s in res:
        print(f"  {s['instrument']:<6} {s['path']}  rms={s['rms']:.4f}")


if __name__ == "__main__":
    main()
