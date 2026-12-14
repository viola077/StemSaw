# -*- coding: utf-8 -*-
"""
音轨锯 · Premiere Pro 端到端流程编排（M5）
============================================
入口（StemSaw.main() 在 --host premiere 时调用）：

    import flow_premiere
    return flow_premiere.run(sys.modules[__name__], sys.argv[1:])

本模块只做「PR 宿主专属的编排」，UI 与引擎全部复用核心 StemSaw 的既有函数：
  - 重叠片段选择：core.select_clip（内部走 tkinter 选择器，同一套视觉/交互）
  - 模式选择：core.show_mode_selector
  - 处理中弹窗 + 取消：core._show_processing_popup
  - 分离引擎：core.run_audio_separation
  - 完成弹窗：core.show_completion_popup
  - 水印/配置/临时目录/持久目录：core._watermark / load_config / TEMP_ROOT / cleanup_temp
  - 上色映射：与 host_resolve.import_all_stems_to_timeline 的乐器→颜色表一一对应，
    再翻译成 PR 的 16 色板索引（label_color）。

数据流（契约 E，见《模块接力计划》§0.3-E）：
  面板写契约 A 文件 → 本模块：准备音频 → 分离 → 复制/水印 → 组装契约 B
  → 面板 SS_planPlacement / SS_placeStems → 回写契约 C → 本模块显示结果、清理。
取消约定：<out_dir>\\cancel 出现即视为用户取消（面板按钮取消或本模块 tkinter 弹窗取消）。

时间字段一律使用契约 A 的 ticks 字符串（TPS=254016000000），不在这里做浮点换算。
"""

import os
import re
import shutil
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import host_premiere as hp  # noqa: E402  （同目录模块；允许被单独 import 做语法/导入自检）


# ═══════════════════════════════════════════════════════════════
#  上色映射：达芬奇版「乐器 → Resolve 颜色名」→ PR 16 色板索引
# ═══════════════════════════════════════════════════════════════
# 达芬奇版在 host_resolve.import_all_stems_to_timeline 里用颜色名（Orange/Blue/…）
# 设轨道色；PR 公开 DOM 只有 projectItem.setColorLabel(n)，取值 0–15。
# 这里保留同一张乐器→颜色名表（数据表，与达芬奇版一一对应），再按同名色系翻译：
#   人声=6（PR 里呈橙色）、伴奏=10（青色），与契约 B 示例一致。
_RESOLVE_NAME_TO_PR_LABEL = {
    'Orange': 6,     # PR「Rose」在时间线上偏橙红：人声/对白沿用它
    'Teal': 10,      # 青色：伴奏
    'Blue': 9,
    'Yellow': 15,
    'Purple': 8,
    'Pink': 11,      # PR「Magenta」
    'Brown': 14,
    'Lavender': 3,
    'Mint': 13,      # PR「Green」
    'Cream': 12,     # PR「Tan」
    'Tan': 12,
    'Olive': 13,
    'Sand': 12,
    'Peach': 6,
    'Cocoa': 14,
    'Salmon': 6,
    'Rose': 11,
}

# 与 host_resolve.import_all_stems_to_timeline 内的 INSTRUMENT_COLOR_MAP 一致
_INSTRUMENT_RESOLVE_COLOR = {
    '打击乐': 'Blue',
    '贝斯': 'Yellow',
    '人声': 'Orange',      # 人声始终橙色
    '吉他': 'Purple',
    '钢琴': 'Pink',
    '小提琴': 'Brown',
    '弦乐': 'Lavender',
    '管乐': 'Mint',
    '大提琴': 'Cream',
    '其他乐器': 'Tan',
    '对白': 'Orange',
    '音乐': 'Blue',
    '音效': 'Mint',
    '伴奏': 'Teal',        # 人声分离的伴奏轨
}

# 未匹配乐器的回退颜色池（与达芬奇版一致）
_FALLBACK_RESOLVE_COLORS = ['Olive', 'Sand', 'Teal', 'Peach', 'Cocoa',
                            'Salmon', 'Rose', 'Blue', 'Yellow', 'Purple']

_VOCAL_KEYWORDS = ['人声', 'vocal', 'voice', 'sing', 'vox']


def label_color_for(instrument, index=0):
    """乐器名 + 顺序 → PR 标签色号（0–15）。规则与达芬奇版上色一致。"""
    instrument = str(instrument or '')
    name_lower = instrument.lower()
    if any(kw in name_lower for kw in _VOCAL_KEYWORDS):
        return _RESOLVE_NAME_TO_PR_LABEL['Orange']
    color = _INSTRUMENT_RESOLVE_COLOR.get(instrument)
    if color is None:
        color = _FALLBACK_RESOLVE_COLORS[int(index) % len(_FALLBACK_RESOLVE_COLORS)]
    return int(_RESOLVE_NAME_TO_PR_LABEL.get(color, 9))


# ═══════════════════════════════════════════════════════════════
#  小工具
# ═══════════════════════════════════════════════════════════════

def _safe_name(text, fallback='stem'):
    """文件名安全化（与达芬奇导入侧同一规则）。"""
    text = re.sub(r'[^\w\s\-.]', '', str(text or '')).strip()
    text = re.sub(r'\s+', '_', text)
    return text or fallback


def _popup(core, success, title, message):
    """完成弹窗（复用核心样式）；弹窗自身失败也不能影响主流程。"""
    print('\n[UI] %s：%s' % (title, str(message).replace('\n', ' ')[:300]))
    try:
        core.show_completion_popup(success=bool(success), title=title, message=message)
    except Exception as e:  # pragma: no cover - 只在极端环境触发
        print('[WARN] 完成弹窗显示失败：%s' % e)


def _start_logging(core):
    """复用核心日志（%LOCALAPPDATA%\\StemSaw\\logs\\last_run.log）。"""
    fn = getattr(core, '_start_logging', None)
    if not fn:
        return None
    try:
        return fn()
    except Exception as e:
        print('[WARN] 日志启动失败：%s' % e)
        return None


def _cleanup(core, out_dir):
    """清理临时作业目录（复用核心 cleanup_temp；额外清理旧作业的逻辑也一并继承）。"""
    fn = getattr(core, 'cleanup_temp', None)
    if fn:
        try:
            fn(out_dir)
            return
        except Exception as e:
            print('[WARN] cleanup_temp 失败：%s' % e)
    try:
        shutil.rmtree(out_dir, ignore_errors=True)
    except Exception:
        pass


def _cancel_and_cleanup(core, out_dir):
    """取消：清理中间文件，但保留 cancel 标记供面板识别（面板收尾时自行删目录）。"""
    _cleanup(core, out_dir)
    hp.write_cancel(out_dir)


def _pick_persistent_dir(core, clip, audio_file, work_dir):
    """选出分离结果的持久保存目录（与达芬奇版规则一致）。

    优先级：
      0) config.json 的 output_dir（用户指定）；
      1) 素材所在目录下的「乐器拆解」（PR 侧用契约 A 的 media_path）；
      2) 本次实际使用的音频文件所在目录；
      3) %USERPROFILE%\\StemSaw\\乐器拆解（兜底）。
    绝不落在临时作业目录里，否则 cleanup_temp 会把已回插的 WAV 一起删掉。
    """
    try:
        cfg = core.load_config() or {}
    except Exception:
        cfg = {}
    custom_out = str(cfg.get('output_dir', '') or '').strip()
    if custom_out and core._is_writable_dir(custom_out):
        print('   [DIR] 使用配置的输出目录：%s' % custom_out)
        return custom_out

    candidates = []
    media_path = (clip or {}).get('media_path')
    if media_path:
        candidates.append(os.path.dirname(os.path.abspath(media_path)))
    if audio_file and os.path.isfile(audio_file):
        candidates.append(os.path.dirname(os.path.abspath(audio_file)))

    temp_root = getattr(core, 'TEMP_ROOT', None)
    for base in candidates:
        if not base:
            continue
        if core._is_within(base, work_dir) or (temp_root and core._is_within(base, temp_root)):
            print('   [WARN] 该位置在临时目录内，跳过：%s' % base)
            continue
        target = os.path.join(base, '乐器拆解')
        if core._is_writable_dir(target):
            return target
        print('   [WARN] 目录不可写，改用下一个位置：%s' % base)

    fallback = os.path.join(os.path.expanduser('~'), 'StemSaw', '乐器拆解')
    os.makedirs(fallback, exist_ok=True)
    return fallback


def _make_job_id(out_dir):
    """任务唯一标识：优先复用面板作业目录名（job_<毫秒>），否则按时间+进程号生成。"""
    base = os.path.basename(os.path.normpath(out_dir)) if out_dir else ''
    if base.startswith('job_') and base[4:].isdigit():
        return base
    return 'pr_%s_%d' % (time.strftime('%Y%m%d_%H%M%S'), os.getpid())


def _mode_plan(mode):
    """模式 → (quality_preset, max_stems, 中文说明)，逐字对齐达芬奇版 main()。"""
    if mode == 'cinematic':
        return 'cinematic', 3, '影视三轨（对白 / 音乐 / 音效）'
    if mode == 'vocals':
        return 'vocals', 2, '人声分离（人声 + 伴奏）'
    if mode in ('quality', 'high', 'hq'):
        return 'quality', 4, '高品质 4 声部'
    return 'fast', 4, '快速 4 声部'


def _parse_args(argv):
    """解析 --clip-json / --out-dir；返回 (clip_json, out_dir, error)。"""
    clip_json = ''
    out_dir = ''
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ('--clip-json', '--out-dir'):
            if i + 1 >= len(argv):
                return clip_json, out_dir, '参数 %s 缺少数值。' % a
            val = argv[i + 1]
            i += 2
            if a == '--clip-json':
                clip_json = val
            else:
                out_dir = val
            continue
        if a.startswith('--clip-json='):
            clip_json = a.split('=', 1)[1]
        elif a.startswith('--out-dir='):
            out_dir = a.split('=', 1)[1]
        # 其它参数（--host premiere 等）忽略
        i += 1
    return clip_json, out_dir, None


def _print_usage(err=None):
    print('音轨锯 · Premiere Pro 版（由 CEP 面板自动调用，不要手动运行）')
    print('  用法：StemSaw.py --host premiere --clip-json <契约A文件> --out-dir <作业目录>')
    print('  作业目录由面板创建，约定形如：%s' % hp.job_dir())
    if err:
        print('  参数问题：%s' % err)


def write_contract_c(obj, path):
    """契约 C 的写入小工具（主流程只读 C；此函数供离线测试/异常路径模拟）。

    正常链路里契约 C 由面板（jsx 回插结果）产出并写入，Python 只读。
    """
    if not isinstance(obj, dict):
        raise hp.ContractError('契约 C 必须是 JSON 对象。')
    hp._write_json_file(path, obj, '契约 C 文件')
    return path


# ═══════════════════════════════════════════════════════════════
#  主流程
# ═══════════════════════════════════════════════════════════════

def run(core_module, argv=None):
    """PR 全流程入口。返回 0 成功 / 1 失败或取消（与达芬奇 main() 的返回约定一致）。"""
    argv = list(sys.argv[1:] if argv is None else argv)
    clip_json, out_dir, parse_err = _parse_args(argv)
    if parse_err or not clip_json or not out_dir:
        _print_usage(parse_err)
        return 1

    core = core_module
    started_at = time.time()
    _log_handle = _start_logging(core)  # noqa: F841  保持日志句柄存活

    print('\n' + '=' * 60)
    print('  音轨锯 · Premiere Pro 版')
    print('=' * 60 + '\n')
    print('[JOB] 契约 A：%s' % clip_json)
    print('[JOB] 作业目录：%s' % out_dir)

    try:
        os.makedirs(out_dir, exist_ok=True)
    except OSError as e:
        _popup(core, False, '作业目录不可用',
               '无法创建临时作业目录：\n\n%s\n\n（%s）' % (out_dir, e))
        return 1

    try:
        return _run_flow(core, clip_json, out_dir, started_at)
    except hp.ContractCancelled as e:
        print('\n[UI] 已取消：%s' % e)
        _popup(core, False, '已取消', '%s\n\n未执行任何回插，时间线未被改动。' % e)
        _cancel_and_cleanup(core, out_dir)
        return 1
    except hp.ContractError as e:
        print('\n[UI] 契约通信失败：%s' % e)
        _popup(core, False, 'Premiere 适配失败', str(e))
        _cleanup(core, out_dir)
        return 1
    except Exception as e:  # 兜底：任何异常都不裸抛给面板
        import traceback
        traceback.print_exc()
        _popup(core, False, '处理失败', 'Premiere 适配流程出错：\n\n%s' % e)
        _cleanup(core, out_dir)
        return 1


def _run_flow(core, clip_json, out_dir, started_at):
    # ─── 1. 读契约 A（面板写出的播放头片段信息） ─────────────
    try:
        contract = hp.load_contract_a(clip_json)
    except hp.ContractError as e:
        _popup(core, False, '读取片段信息失败',
               '面板传来的片段信息不可用：\n\n%s\n\n请重开面板后重试。' % e)
        _cleanup(core, out_dir)
        return 1

    clips = contract.get('clips') or []
    if not clips:
        _popup(core, False, '未找到音频片段',
               '播放头位置未找到音频片段。\n\n请将播放头移到目标音频片段上方后重试。')
        _cleanup(core, out_dir)
        return 1
    sequence = contract.get('sequence') or {}

    # ─── 2. 多片段 → 复用核心片段选择器（达芬奇同款 tkinter 窗口） ──
    clip = clips[0]
    track_index = clip.get('track_index')
    if len(clips) > 1:
        # core.select_clip 期望 (片段, 轨道号, 名称, 起始帧)；PR 片段是契约 A dict，
        # 用元组包装即可复用选择器（选择窗口只读轨道号与名称）。
        wrapped = [(c, c.get('track_index'), c.get('name') or '', None) for c in clips]
        print('\n  播放头下有 %d 个重叠片段，正在弹出选择窗口…' % len(clips))
        picked, track_index = core.select_clip(wrapped)
        if picked is None:
            print('  → 已取消，不处理任何片段')
            # 与达芬奇版一致：主动取消不算失败，弹「已取消」提示后返回 1（面板据此复位）
            _popup(core, True, '已取消',
                   '你取消了片段选择，本次未执行分离。\n\n重新运行插件即可再次选择。')
            _cancel_and_cleanup(core, out_dir)
            return 1
        clip = picked

    clip_name = str(clip.get('name') or '未命名片段')
    print('\n[CLIP] 选中：%s（A%s）' % (clip_name, track_index))
    print('   时间线范围：%s → %s ticks' % (clip.get('start_ticks'), clip.get('end_ticks')))

    # ─── 3. 模式选择（复用核心四模式弹窗） ──────────────────
    mode = core.show_mode_selector()
    if mode is None:
        print('⏹ 用户取消操作')
        _cancel_and_cleanup(core, out_dir)
        return 1
    quality_preset, max_stems, mode_desc = _mode_plan(mode)
    print('[MODE] %s' % mode_desc)

    # Demucs 可用性预检（与达芬奇版一致：仅 demucs 兜底路径需要）
    if quality_preset not in ('vocals', 'cinematic'):
        demucs_ok, demucs_msg = core._check_demucs_available()
        if not demucs_ok:
            print('\n[FAIL] Demucs 环境检测失败！\n   %s' % demucs_msg)
            _popup(core, False, '环境检测失败',
                   '音轨锯运行环境未就绪。\n\n%s' % demucs_msg)
            _cleanup(core, out_dir)
            return 1
        print('[ENV] %s' % demucs_msg)
    else:
        print('[ENV] 该模式不需要 Demucs，跳过检测')

    # ─── 4. 准备音频（M3 适配器：直读 / 采样级裁剪 / 抽音轨 / 中文拒绝） ──
    print('\n[PREP] 准备音频…')
    acquired = hp.acquire_audio(clip, out_dir, sequence)
    if not acquired.get('ok'):
        reason = acquired.get('reason') or '未知原因'
        print('[FAIL] 音频准备失败：%s' % reason)
        _popup(core, False, '音频准备失败',
               '无法处理该片段：\n\n%s\n\n（可在达芬奇/PR 里把片段恢复为 100%% 速度后重试。）'
               % reason)
        _cleanup(core, out_dir)
        return 1
    audio_file = acquired.get('path')
    print('[OK] 音频准备完成（%s）：%s' % (acquired.get('mode'), audio_file))

    # ─── 5. 处理中弹窗 + 分离（复用核心，参数与达芬奇版一致） ──
    close_popup, is_popup_cancelled = core._show_processing_popup(
        '素材：%s' % clip_name, mode=mode_desc)
    cancel_check = hp.make_cancel_checker(out_dir, is_popup_cancelled)
    try:
        separation_dir = os.path.join(out_dir, 'separated')
        os.makedirs(separation_dir, exist_ok=True)
        print('\n[PROC] 分离…')
        sep_started = time.time()
        success, result = core.run_audio_separation(
            input_audio=audio_file,
            output_dir=separation_dir,
            max_stems=max_stems,
            device='cuda',
            shifts=5,
            overlap=0.5,
            quality_preset=quality_preset,
            cancel_check=cancel_check,
        )
        elapsed = time.time() - sep_started

        if not success:
            if result.get('cancelled'):
                _popup(core, False, '已取消',
                       '处理已被用户取消。\n\n未完成任何更改，可以重新选择音频处理。')
                _cancel_and_cleanup(core, out_dir)
                return 1
            _popup(core, False, '分离失败',
                   '乐器分离过程出错：\n\n%s\n\n请检查：\n'
                   '  1. 是否已运行 setup.bat 安装依赖\n'
                   '  2. demucs 是否在虚拟环境中正确安装'
                   % result.get('error', '未知'))
            _cleanup(core, out_dir)
            return 1

        stems = result.get('stems') or []
        if not stems:
            _popup(core, False, '未检测到乐器',
                   '音源分离完成，但未检测到可识别的乐器。\n\n请尝试使用其他音频素材。')
            _cleanup(core, out_dir)
            return 1

        print('\n[OK] 分离完成！耗时 %.0f 秒' % elapsed)
        for i, stem in enumerate(stems, 1):
            print('   %d. %s' % (i, stem.get('instrument', '未知')))

        # ─── 6. 复制到持久目录 + 水印 + 采集 WAV 规格 ─────────
        persistent_dir = _pick_persistent_dir(core, clip, audio_file, out_dir)
        print('[DIR] 分离结果保存到：%s' % persistent_dir)
        watermark = ''
        try:
            watermark = core._watermark() or ''
        except Exception:
            watermark = ''
        print('[WM] 输出水印：%s' % (watermark if watermark else '关闭'))

        orig_safe = _safe_name(clip_name, 'original')
        stem_entries = []
        for i, stem in enumerate(stems):
            if cancel_check():
                print('  → 复制过程中检测到取消')
                _popup(core, False, '已取消',
                       '处理已被用户取消。\n\n未执行回插，时间线未被改动。')
                _cancel_and_cleanup(core, out_dir)
                return 1
            src = stem.get('path') or ''
            if not src or not os.path.isfile(src):
                print('   [WARN] 跳过无效 stem：%s' % (stem.get('instrument'),))
                continue
            instrument = str(stem.get('instrument')
                             or stem.get('name')
                             or ('声部%d' % (i + 1)))
            inst_safe = _safe_name(instrument, 'Instrument_%d' % (i + 1))
            dest_name = '%s_%s.wav' % (inst_safe, orig_safe)
            if watermark:
                dest_name = '%s_%s' % (watermark, dest_name)
            dest = os.path.join(persistent_dir, dest_name)
            try:
                if os.path.abspath(src) != os.path.abspath(dest):
                    shutil.copy2(src, dest)
                if watermark:
                    try:
                        from wav_info import write_info
                        write_info(dest, artist=watermark,
                                   comment='%s | 音轨锯' % watermark,
                                   software='音轨锯')
                    except Exception as wm_err:
                        print('   [WARN] 水印元数据写入失败：%s' % wm_err)
                frames, channels, sample_rate, _bits = hp.wav_frames(dest)
            except (OSError, ValueError) as e:
                print('   [WARN] 保存 stem 失败（%s）：%s' % (instrument, e))
                continue

            entry = {
                'instrument': instrument,
                'path': dest,
                'label_color': label_color_for(instrument, i),
                'channels': channels,
                'sample_rate': sample_rate,
                'frames': frames,
            }
            stem_entries.append(entry)
            print('   [OK] %s（%d 帧 / %dHz / %d 声道）→ %s'
                  % (instrument, frames, sample_rate, channels, dest))

        if not stem_entries:
            _popup(core, False, '分离失败',
                   '分离完成但没有可用的 stem 文件，已停止回插。')
            _cleanup(core, out_dir)
            return 1

        # ─── 7. 组装契约 B（严格 §0.3-B），交给面板回插 ────────
        request = {
            'job_id': _make_job_id(out_dir),
            'origin': {
                'project_path': _as_str(contract.get('project_path')),
                'sequence_id': _as_str(sequence.get('id')),
                'clip_node_id': _as_str(clip.get('id')),
                'source_path': _as_str(clip.get('media_path')),
                'source_in_ticks': _as_str(clip.get('in_ticks')),
                'source_out_ticks': _as_str(clip.get('out_ticks')),
                'timeline_start_ticks': _as_str(clip.get('start_ticks')),
                'timeline_end_ticks': _as_str(clip.get('end_ticks')),
            },
            'original_clip_name': clip_name,
            'stems': stem_entries,
        }

        # 回插阶段面板负责；这里先关掉「处理中」弹窗，避免它与回插竞争取消。
        # （回插本身很快，面板状态行会显示「正在回插到时间线…」。）
        close_popup()

        adapter = hp.PremiereAdapter(sequence=sequence, output_dir=out_dir,
                                     contract_a_source=clip_json)
        try:
            contract_c = adapter.place_stems(
                request,
                timeout_s=hp.CONTRACT_C_TIMEOUT_S,
                cancel_check=lambda: hp.is_cancelled(out_dir),
            )
        except hp.ContractCancelled as e:
            print('\n[UI] 已取消：%s' % e)
            _popup(core, False, '已取消', '%s\n\n时间线未被改动。' % e)
            _cancel_and_cleanup(core, out_dir)
            return 1
        except hp.ContractError as e:
            print('\n[UI] 回插失败：%s' % e)
            _popup(core, False, '回插失败',
                   '把结果放回 Premiere 时间线失败：\n\n%s\n\n'
                   '分离的文件已保存到：\n%s' % (e, persistent_dir))
            _cleanup(core, out_dir)
            return 1

        # ─── 8. 按契约 C 显示结果、清理临时文件 ──────────────
        return _finish_with_contract_c(core, contract_c, persistent_dir,
                                       elapsed, out_dir)
    finally:
        # 任何路径都保证关掉处理中弹窗（重复调用安全）
        try:
            close_popup()
        except Exception:
            pass


def _as_str(value):
    """契约 B 的时间/ID 字段统一转字符串（None 保持 None，让预检报明确原因）。"""
    if value is None:
        return None
    return str(value)


def _finish_with_contract_c(core, contract_c, persistent_dir, elapsed, out_dir):
    ok = bool((contract_c or {}).get('ok'))
    placed = (contract_c or {}).get('placed') or []
    warnings = (contract_c or {}).get('warnings') or []

    if ok:
        print('\n[OK] 回插成功：%d 个乐器轨道' % len(placed))
        for item in placed:
            print('   • %s → A%s（起点 %s ticks）'
                  % (item.get('instrument'), item.get('track_index'),
                     item.get('start_ticks')))
        lines = ['成功分离并回插 %d 个乐器轨道：\n' % len(placed)]
        for item in placed:
            lines.append('  • %s → A%s'
                         % (item.get('instrument'), item.get('track_index')))
        if warnings:
            lines.append('\n提醒：')
            lines.extend('  • %s' % w for w in warnings)
        lines.append('\n分离文件已保存到：\n%s' % persistent_dir)
        lines.append('\n总耗时：%.0f 秒' % elapsed)
        _cleanup(core, out_dir)
        _popup(core, True, '乐器拆解完成', '\n'.join(lines))
        return 0

    failed = (contract_c or {}).get('failed') or []
    error = (contract_c or {}).get('error')
    if not error and failed:
        error = failed[0].get('error')
    error = error or '未知原因'
    print('\n[FAIL] 回插失败：%s' % error)
    detail = ['把结果放回 Premiere 时间线失败：\n', error]
    if failed:
        detail.append('\n失败明细：')
        detail.extend('  • %s：%s' % (f.get('instrument'), f.get('error'))
                      for f in failed)
    if warnings:
        detail.append('\n提醒：')
        detail.extend('  • %s' % w for w in warnings)
    detail.append('\n分离的文件已保存到：\n%s' % persistent_dir)
    detail.append('\n请检查时间线（是否需要空音频轨）后手动导入。')
    _cleanup(core, out_dir)
    _popup(core, False, '回插失败', '\n'.join(detail))
    return 1
