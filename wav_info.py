# -*- coding: utf-8 -*-
"""
WAV 元数据写入（RIFF LIST/INFO）
=================================
用途：给分离出来的 WAV 打上品牌标记（artist / comment），
      不影响音频数据，不可听，Resolve / Audacity / ffprobe 都能读到。

实现方式：在文件尾部追加一个 LIST INFO 块，并修正 RIFF 头里的总长度。
          这是 RIFF 规范允许的做法，现有播放器普遍支持。
"""
import struct

_ID_MAP = {
    'title': b'INAM',
    'artist': b'IART',
    'comment': b'ICMT',
    'software': b'ISFT',
    'copyright': b'ICOP',
    'genre': b'IGNR',
    'date': b'ICRD',
}


def _chunk(cid, payload):
    pad = b'\x00' if len(payload) % 2 else b''
    return cid + struct.pack('<I', len(payload)) + payload + pad


def has_info(path):
    """检查文件里是否已经有 LIST INFO 块"""
    try:
        with open(path, 'rb') as f:
            data = f.read()
        return b'LIST' in data and b'INFO' in data
    except OSError:
        return False


def write_info(path, **fields):
    """写入元数据。返回 True 表示已写入，False 表示跳过。"""
    entries = []
    for key, value in fields.items():
        if value is None:
            continue
        text = str(value)
        if not text:
            continue
        cid = _ID_MAP.get(key.lower())
        if not cid:
            continue
        data = text.encode('utf-8') + b'\x00'
        pad = b'\x00' if len(data) % 2 else b''
        entries.append(cid + struct.pack('<I', len(data)) + data + pad)

    if not entries:
        return False

    if has_info(path):
        return False

    block = _chunk(b'LIST', b'INFO' + b''.join(entries))

    with open(path, 'r+b') as f:
        f.seek(0, 2)
        size = f.tell()
        f.write(block)
        f.seek(4)
        f.write(struct.pack('<I', size + len(block) - 8))
    return True


def read_info(path):
    """读回元数据（调试用）"""
    out = {}
    try:
        with open(path, 'rb') as f:
            data = f.read()
    except OSError:
        return out
    pos = data.find(b'INFO')
    if pos < 0:
        return out
    i = pos + 4
    rev = {v: k for k, v in _ID_MAP.items()}
    while i + 8 <= len(data):
        cid = data[i:i + 4]
        if cid == b'LIST' or not cid.strip():
            break
        size = struct.unpack('<I', data[i + 4:i + 8])[0]
        if size > len(data):
            break
        raw = data[i + 8:i + 8 + size].rstrip(b'\x00')
        try:
            out[rev.get(cid, cid.decode('ascii', 'replace'))] = raw.decode('utf-8', 'replace')
        except Exception:
            pass
        i += 8 + size + (size % 2)
    return out


if __name__ == '__main__':
    import os
    import sys
    import tempfile
    import numpy as np
    import soundfile as sf

    tmp = os.path.join(tempfile.gettempdir(), '_wm_test.wav')
    sf.write(tmp, np.zeros((4410, 2), dtype='float32'), 44100, subtype='PCM_24')
    ok = write_info(tmp, artist='tieniu', comment='tieniu | StemSaw', software='StemSaw')
    print('写入:', ok)
    print('回读:', read_info(tmp))
    with sf.SoundFile(tmp) as f:
        print('音频仍可读:', f.frames, '帧', f.samplerate, 'Hz')
    try:
        os.remove(tmp)
    except OSError:
        pass
