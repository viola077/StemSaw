// 音轨锯 · Premiere Pro 时间线回插（M4，契约 B → 契约 C）
// 全部走公开 DOM；QE 自动加轨为可选增强（PR 26.5 实测不可用 → 中文提示手动加空轨）。
// 契约 D：全部函数 try/catch，错误也返回 JSON，绝不抛裸异常。
// 本文件必须 UTF-8 BOM；依赖 read.jsx 的 SS_json / SS_isArray / SS_callDefault /
// SS_tryValue / SS_timeTicks / SS_timeSeconds / SS_normPath。

var SS_M4_BIN_PREFIX = '音轨锯 结果 ';
var SS_M4_POS_MODE = null;   // 位置参数形态缓存：'ticks' | 'seconds' | null(未探测)
var SS_M4_MAX_BIN_NAME = 60;

// ─── 基础工具 ────────────────────────────────────────────────

function SS_m4Err(msg, extra) {
    var o = { ok: false, error: String(msg) };
    if (extra) { for (var k in extra) { o[k] = extra[k]; } }
    return SS_json(o);
}

function SS_m4Parse(text) {
    try {
        var o = eval('(' + text + ')');
        return (o && typeof o === 'object') ? o : null;
    } catch (e) { return null; }
}

function SS_m4App() { return (typeof app !== 'undefined' && app) ? app : null; }

function SS_m4Project() {
    var a = SS_m4App();
    return (a && a.project) ? a.project : null;
}

function SS_m4ProjPath() {
    var p = SS_m4Project();
    if (!p) { return ''; }
    return SS_normPath(SS_callDefault(function () { return p.path; }, '')) || '';
}

function SS_m4Seq() {
    var p = SS_m4Project();
    if (!p) { return null; }
    return p.activeSequence || null;
}

function SS_m4SeqID(seq) {
    return String(SS_callDefault(function () { return seq.sequenceID; }, ''));
}

function SS_m4Timebase(seq) {
    var tb = SS_numOrNull(SS_callDefault(function () { return seq.timebase; }, null));
    return tb;
}

function SS_m4Ticks(t) { return SS_timeTicks(t); }

function SS_m4NumTicks(t) {
    var s = SS_timeTicks(t);
    if (s === null) { return null; }
    var n = Number(s);
    return isNaN(n) ? null : n;
}

function SS_m4TrackClips(track) {
    var out = [];
    try {
        var clips = track.clips;
        var n = Number(clips.numItems) || 0;
        for (var i = 0; i < n; i++) { out.push(clips[i]); }
    } catch (e) { }
    return out;
}

function SS_m4TrackCount(tracks) {
    try { return Number(tracks.numTracks) || 0; } catch (e) { return 0; }
}

// PR 26.5 实测：TrackItem.remove() 不带参数会抛 "Not Enough Parameters"，
// 必须传 (ripple, alignToVideo) 两个参数。这里按兼容顺序逐级尝试。
function SS_m4RemoveClip(clip) {
    var attempts = [
        function () { return clip.remove(false, false); },
        function () { return clip.remove(0, 0); },
        function () { return clip.remove(); }
    ];
    var lastErr = '';
    for (var i = 0; i < attempts.length; i++) {
        try {
            attempts[i]();
            return { ok: true, variant: i };
        } catch (e) {
            lastErr = String(e && e.message ? e.message : e);
        }
    }
    return { ok: false, error: lastErr };
}

function SS_m4Fingerprint(clip) {
    var nid = String(SS_callDefault(function () { return clip.nodeId; }, ''));
    var st = SS_m4Ticks(clip.start);
    var en = SS_m4Ticks(clip.end);
    var it = SS_m4Ticks(clip.inPoint);
    var ot = SS_m4Ticks(clip.outPoint);
    var path = '';
    try {
        var item = clip.projectItem;
        if (item) { path = String(SS_callDefault(function () { return item.getMediaPath(); }, '')); }
    } catch (e) { }
    return nid + '|' + st + '|' + en + '|' + it + '|' + ot + '|' + SS_normPath(path);
}

function SS_m4Snapshot(seq) {
    var snap = { audio: [], video: [] };
    var names = ['audio', 'video'];
    for (var k = 0; k < 2; k++) {
        var tracks = (k === 0) ? seq.audioTracks : seq.videoTracks;
        var n = SS_m4TrackCount(tracks);
        for (var i = 0; i < n; i++) {
            var clips = SS_m4TrackClips(tracks[i]);
            var arr = [];
            for (var j = 0; j < clips.length; j++) { arr.push(SS_m4Fingerprint(clips[j])); }
            snap[names[k]].push({ track_index: i + 1, fingerprints: arr });
        }
    }
    return snap;
}

// 原有片段任何一条在放置后找不到 → 返回变动列表（安全网用）
function SS_m4SnapshotDiff(before, after) {
    var changed = [];
    var names = ['audio', 'video'];
    for (var k = 0; k < 2; k++) {
        var kind = names[k];
        var bArr = before[kind] || [];
        var aArr = after[kind] || [];
        for (var i = 0; i < bArr.length; i++) {
            var b = bArr[i];
            var a = aArr[i];
            var aFps = (a && a.fingerprints) ? a.fingerprints : [];
            for (var f = 0; f < b.fingerprints.length; f++) {
                var found = false;
                for (var g = 0; g < aFps.length; g++) {
                    if (aFps[g] === b.fingerprints[f]) { found = true; break; }
                }
                if (!found) {
                    changed.push(kind + ' A' + b.track_index + ' :: ' + b.fingerprints[f]);
                }
            }
        }
    }
    return changed;
}

function SS_m4FindClipByNodeId(seq, nodeId) {
    var lists = [seq.audioTracks, seq.videoTracks];
    var kinds = ['audio', 'video'];
    for (var li = 0; li < 2; li++) {
        var tracks = lists[li];
        var n = SS_m4TrackCount(tracks);
        for (var i = 0; i < n; i++) {
            var clips = SS_m4TrackClips(tracks[i]);
            for (var j = 0; j < clips.length; j++) {
                var c = clips[j];
                var nid = String(SS_callDefault(function () { return c.nodeId; }, ''));
                if (nid === nodeId) {
                    return { clip: c, track_index: i + 1, kind: kinds[li] };
                }
            }
        }
    }
    return null;
}

// ─── 防错位预检（契约 B 的 origin） ─────────────────────────

function SS_m4Preflight(origin) {
    if (!origin || typeof origin !== 'object') {
        return { ok: false, error: '回插请求缺少 origin（防错位校验块）。' };
    }
    var seq = SS_m4Seq();
    if (!seq) {
        return { ok: false, error: '没有活动序列。请先在时间线里打开一个序列。' };
    }
    var projPath = SS_m4ProjPath();
    var oProjPath = SS_normPath(origin.project_path || '') || '';
    if (projPath && oProjPath && projPath !== oProjPath) {
        return { ok: false, error: '项目已切换，已停止回插（防止放错工程）：当前 ' + projPath + '，请求 ' + oProjPath };
    }
    var curSeqId = SS_m4SeqID(seq);
    if (String(origin.sequence_id || '') !== curSeqId) {
        return { ok: false, error: '活动序列已切换，已停止回插（防止放错序列）。' };
    }
    var found = SS_m4FindClipByNodeId(seq, String(origin.clip_node_id || ''));
    if (!found) {
        return { ok: false, error: '找不到原片段（可能已被移动、删除或替换），已停止回插。' };
    }
    var clip = found.clip;
    var item = null;
    try { item = clip.projectItem; } catch (e) { item = null; }
    if (!item) {
        return { ok: false, error: '原片段读不到素材信息，已停止回插。' };
    }
    var clipPath = SS_normPath(SS_callDefault(function () { return item.getMediaPath(); }, '')) || '';
    var oSrcPath = SS_normPath(origin.source_path || '') || '';
    if (oSrcPath && clipPath !== oSrcPath) {
        return { ok: false, error: '原片段的源素材已更换，已停止回插：当前 ' + clipPath + '，请求 ' + oSrcPath };
    }
    var checks = [
        ['时间线起点', SS_m4Ticks(clip.start), origin.timeline_start_ticks],
        ['时间线终点', SS_m4Ticks(clip.end), origin.timeline_end_ticks],
        ['源入点', SS_m4Ticks(clip.inPoint), origin.source_in_ticks],
        ['源出点', SS_m4Ticks(clip.outPoint), origin.source_out_ticks]
    ];
    for (var i = 0; i < checks.length; i++) {
        if (String(checks[i][1]) !== String(checks[i][2])) {
            return { ok: false, error: '原片段的' + checks[i][0] + '已变化，已停止回插（防止错位）。' };
        }
    }
    var speed = null;
    var spRes = SS_tryValue(function () { return clip.getSpeed(); });
    if (spRes.ok) { speed = SS_numOrNull(spRes.v); }
    if (speed !== null && Math.abs(speed - 1) > 1e-6) {
        return { ok: false, error: '原片段已变速，v1 不支持回插。' };
    }
    var rev = null;
    var revRes = SS_tryValue(function () { return clip.isSpeedReversed(); });
    if (revRes.ok) { rev = revRes.v; }
    if (rev === true || rev === 1) {
        return { ok: false, error: '原片段已倒放，v1 不支持回插。' };
    }
    var nested = null;
    var nestRes = SS_tryValue(function () { return item.isSequence(); });
    if (nestRes.ok) { nested = nestRes.v; }
    if (nested === true) {
        return { ok: false, error: '原片段是嵌套序列，v1 不支持回插。' };
    }
    return { ok: true, seq: seq, clip: clip, track_index: found.track_index };
}

// ─── 找空轨 ─────────────────────────────────────────────────

function SS_m4FindEmptyTracks(seq, need, startTicks, endTicks) {
    var tracks = seq.audioTracks;
    var n = SS_m4TrackCount(tracks);
    var free = [];
    var skipped = [];
    for (var i = 0; i < n; i++) {
        var tr = tracks[i];
        var muted = false;
        var locked = false;
        try { muted = tr.isMuted() === true; } catch (e) { }
        try { locked = tr.isLocked() === true; } catch (e) { }
        if (muted || locked) {
            skipped.push({ index: i + 1, reason: locked ? '轨道已锁定' : '轨道已静音' });
            continue;
        }
        var clips = SS_m4TrackClips(tr);
        var occupied = false;
        for (var j = 0; j < clips.length; j++) {
            var cs = SS_m4NumTicks(clips[j].start);
            var ce = SS_m4NumTicks(clips[j].end);
            if (cs === null || ce === null) { occupied = true; break; }
            if (cs < endTicks && ce > startTicks) { occupied = true; break; }
        }
        if (!occupied) { free.push(i + 1); }
    }
    return { free: free, skipped: skipped, need: need, available: free.length };
}

function SS_m4Plan(seq, need, startTicks, endTicks) {
    var r = SS_m4FindEmptyTracks(seq, need, startTicks, endTicks);
    if (r.available < need) {
        var hint = '需要 ' + need + ' 条空音频轨，当前只有 ' + r.available + ' 条可用。'
            + '公开接口无法自动加轨（QE 在本机不可用），请手动在时间线上添加 '
            + (need - r.available) + ' 条空音频轨后重试。';
        return { ok: false, error: hint, need: need, available: r.available, skipped: r.skipped };
    }
    return { ok: true, tracks: r.free.slice(0, need), skipped: r.skipped };
}

// ─── 素材箱导入 ─────────────────────────────────────────────

function SS_m4RootItem() {
    var p = SS_m4Project();
    if (!p) { return null; }
    try { return p.rootItem || null; } catch (e) { return null; }
}

function SS_m4FindChildByName(parent, name) {
    var ch = null;
    try { ch = parent.children; } catch (e) { return null; }
    var n = 0;
    try { n = Number(ch.numItems) || 0; } catch (e2) { return null; }
    for (var i = 0; i < n; i++) {
        var it = ch[i];
        var nm = String(SS_callDefault(function () { return it.name; }, ''));
        if (nm === name) { return it; }
    }
    return null;
}

function SS_m4FindChildByNodeId(parent, nodeId) {
    var ch = null;
    try { ch = parent.children; } catch (e) { return null; }
    var n = 0;
    try { n = Number(ch.numItems) || 0; } catch (e2) { return null; }
    for (var i = 0; i < n; i++) {
        var it = ch[i];
        var nid = String(SS_callDefault(function () { return it.nodeId; }, ''));
        if (nid === String(nodeId)) { return it; }
    }
    return null;
}

function SS_m4BinName(jobId) {
    var name = SS_M4_BIN_PREFIX + String(jobId || '');
    if (name.length > SS_M4_MAX_BIN_NAME) { name = name.substring(0, SS_M4_MAX_BIN_NAME); }
    return name;
}

function SS_m4ImportStems(stemPaths, binName) {
    var p = SS_m4Project();
    var root = SS_m4RootItem();
    if (!p || !root) { return { ok: false, error: '读不到项目/根素材箱，无法导入。' }; }
    if (SS_m4FindChildByName(root, binName)) {
        return { ok: false, error: '同名结果素材箱已存在（疑似重复导入），已拒绝：' + binName };
    }
    var bin = null;
    try { bin = root.createBin(binName); } catch (e) {
        return { ok: false, error: '创建结果素材箱失败：' + (e && e.message ? e.message : e) };
    }
    if (!bin) { return { ok: false, error: '创建结果素材箱失败（返回空）。' }; }

    var ret = null;
    try { ret = p.importFiles(stemPaths, true, bin, false); }
    catch (e2) {
        return { ok: false, error: '导入 stem 文件失败：' + (e2 && e2.message ? e2.message : e2), bin: bin };
    }

    var items = [];
    var ch = null;
    try { ch = bin.children; } catch (e3) { ch = null; }
    var n = 0;
    try { n = (ch ? (Number(ch.numItems) || 0) : 0); } catch (e4) { n = 0; }
    for (var s = 0; s < stemPaths.length; s++) {
        var want = SS_normPath(stemPaths[s]);
        var hit = null;
        for (var i = 0; i < n; i++) {
            var mp = SS_normPath(SS_callDefault(function () { return ch[i].getMediaPath(); }, '')) || '';
            if (mp === want) { hit = ch[i]; break; }
        }
        if (!hit) {
            return { ok: false, error: '导入后素材箱里找不到文件：' + stemPaths[s], bin: bin };
        }
        items.push(hit);
    }
    return { ok: true, bin: bin, items: items, importReturn: ret };
}

function SS_m4DeleteBin(bin) {
    var root = SS_m4RootItem();
    var okDel = false;
    if (root) {
        try { root.deleteBin(bin); okDel = true; } catch (e) { okDel = false; }
    }
    if (!okDel) {
        try { bin.deleteBin(); okDel = true; } catch (e2) { okDel = false; }
    }
    return okDel;
}

// ─── 精确放置 + 读回校验 ────────────────────────────────────

function SS_m4FindPlacedClip(track, itemNodeId) {
    var clips = SS_m4TrackClips(track);
    var found = null;
    for (var i = 0; i < clips.length; i++) {
        var c = clips[i];
        var it = null;
        try { it = c.projectItem; } catch (e) { it = null; }
        if (!it) { continue; }
        var nid = String(SS_callDefault(function () { return it.nodeId; }, ''));
        if (nid === itemNodeId) { found = c; }
    }
    return found;
}

// 按「片段 nodeId」查（素材项被删/离线时仍可靠；回滚与移除本次结果用这个）
function SS_m4FindClipOnTrackByClipNodeId(track, clipNodeId) {
    var clips = SS_m4TrackClips(track);
    for (var i = 0; i < clips.length; i++) {
        var c = clips[i];
        var nid = String(SS_callDefault(function () { return c.nodeId; }, ''));
        if (nid === clipNodeId) { return c; }
    }
    return null;
}

function SS_m4PlaceOnTrack(track, item, targetTicksNum) {
    var itemNodeId = String(SS_callDefault(function () { return item.nodeId; }, ''));
    var modes = SS_M4_POS_MODE ? [SS_M4_POS_MODE] : ['ticks', 'seconds'];
    var tried = [];
    for (var m = 0; m < modes.length; m++) {
        var mode = modes[m];
        var pos = (mode === 'ticks') ? String(targetTicksNum) : (targetTicksNum / SS_TPS);
        var threw = null;
        try { track.overwriteClip(item, pos); }
        catch (e) { threw = String(e && e.message ? e.message : e); }
        var clip = SS_m4FindPlacedClip(track, itemNodeId);
        if (clip) {
            var st = SS_m4NumTicks(clip.start);
            if (st !== null && st === targetTicksNum) {
                SS_M4_POS_MODE = mode;
                return { ok: true, clip: clip, mode: mode, tried: tried };
            }
            // 放上了但位置不对：撤掉，试下一种形态
            try { clip.remove(); } catch (e2) { }
        }
        tried.push(mode + (threw ? ('=异常:' + threw) : '=未放上'));
    }
    return { ok: false, error: '无法把 stem 放到目标位置（两种位置参数形态都失败：' + tried.join(' / ') + '）' };
}

// 把放置后片段裁回「原片段时间线跨度」；起点已由上一步保证精确
function SS_m4TrimPlacedClip(clip, expectedSpanTicks, toleranceTicks) {
    var it = SS_m4NumTicks(clip.inPoint);
    if (it === null) { return { ok: false, error: '读不到放置后片段的源入点。' }; }
    var desiredOut = it + expectedSpanTicks;
    var curOut = SS_m4NumTicks(clip.outPoint);
    // 1 采样内视为已精确；否则尝试写回 outPoint 校正到「原片段时间线跨度」
    if (curOut !== null && Math.abs(curOut - desiredOut) <= 1) {
        return { ok: true, corrected: false, out: curOut, desired: desiredOut, diff: (curOut - desiredOut) };
    }
    var setErr = null;
    try {
        var t = new Time();
        t.ticks = String(desiredOut);
        clip.outPoint = t;
    } catch (e) { setErr = String(e && e.message ? e.message : e); }
    var after = SS_m4NumTicks(clip.outPoint);
    var diff = (after === null) ? null : (after - desiredOut);
    if (diff === null || Math.abs(diff) > toleranceTicks) {
        return {
            ok: false,
            error: '放置后片段时长校正失败' + (setErr ? ('（' + setErr + '）') : '') +
                '，偏差 ' + String(diff) + ' ticks。',
            out: after, desired: desiredOut, diff: diff
        };
    }
    return { ok: true, corrected: true, out: after, desired: desiredOut, diff: diff };
}

function SS_m4SetLabel(item, labelColor) {
    var n = SS_numOrNull(labelColor);
    if (n === null) { return { ok: true, skipped: true }; }
    var label = Math.round(n);
    if (label < 0) { label = 0; }
    if (label > 15) { label = 15; }
    try { item.setColorLabel(label); }
    catch (e) { return { ok: false, error: String(e && e.message ? e.message : e) }; }
    return { ok: true };
}

// ─── 契约 D 函数面 ──────────────────────────────────────────

function SS_planPlacement(requestJson) {
    try {
        var req = SS_m4Parse(requestJson);
        if (!req) { return SS_m4Err('回插请求不是合法 JSON。'); }
        var pf = SS_m4Preflight(req.origin);
        if (!pf.ok) { return SS_m4Err(pf.error); }
        var stems = req.stems;
        if (!stems || typeof stems.length !== 'number' || stems.length === 0) {
            return SS_m4Err('回插请求里没有 stems。');
        }
        var seq = pf.seq;
        var startTicks = Number(req.origin.timeline_start_ticks);
        var endTicks = Number(req.origin.timeline_end_ticks);
        if (isNaN(startTicks) || isNaN(endTicks) || endTicks <= startTicks) {
            return SS_m4Err('origin 里的时间线范围异常。');
        }
        var plan = SS_m4Plan(seq, stems.length, startTicks, endTicks);
        if (!plan.ok) { return SS_m4Err(plan.error, { need: plan.need, available: plan.available }); }
        var warnings = [];
        if (plan.skipped && plan.skipped.length) {
            for (var i = 0; i < plan.skipped.length; i++) {
                warnings.push('A' + plan.skipped[i].index + ' 已跳过（' + plan.skipped[i].reason + '）');
            }
        }
        return SS_json({
            ok: true,
            tracks: plan.tracks,
            target_start_ticks: String(req.origin.timeline_start_ticks),
            target_end_ticks: String(req.origin.timeline_end_ticks),
            position_mode: SS_M4_POS_MODE,
            warnings: warnings
        });
    } catch (e) {
        return SS_m4Err('预检失败：' + String(e && e.message ? e.message : e));
    }
}

function SS_placeStems(requestJson) {
    var placedClips = [];
    var bin = null;
    try {
        var req = SS_m4Parse(requestJson);
        if (!req) { return SS_m4Err('回插请求不是合法 JSON。'); }
        var stems = req.stems;
        if (!stems || typeof stems.length !== 'number' || stems.length === 0) {
            return SS_m4Err('回插请求里没有 stems。');
        }
        // 1) 预检（在真正写入前重跑，防预检后状态变化）
        var pf = SS_m4Preflight(req.origin);
        if (!pf.ok) { return SS_m4Err(pf.error); }
        var seq = pf.seq;
        var startTicks = Number(req.origin.timeline_start_ticks);
        var endTicks = Number(req.origin.timeline_end_ticks);
        var expectedSpan = endTicks - startTicks;
        var tb = SS_m4Timebase(seq);
        var tolerance = (tb && tb > 0) ? tb : (SS_TPS / 30);
        // 2) 重复导入检查（先于找空轨，给出准确原因）
        var binName = SS_m4BinName(req.job_id);
        var rootChk = SS_m4RootItem();
        if (rootChk && SS_m4FindChildByName(rootChk, binName)) {
            return SS_m4Err('同名结果素材箱已存在（重复导入同一任务），已拒绝：' + binName);
        }
        // 3) 找空轨
        var plan = SS_m4Plan(seq, stems.length, startTicks, endTicks);
        if (!plan.ok) { return SS_m4Err(plan.error, { need: plan.need, available: plan.available }); }
        // 4) 导入到本次 job 的素材箱
        var paths = [];
        for (var i = 0; i < stems.length; i++) {
            var sp = String(stems[i].path || '');
            if (!sp) { return SS_m4Err('第 ' + (i + 1) + ' 个 stem 没有文件路径。'); }
            paths.push(sp);
        }
        var imp = SS_m4ImportStems(paths, binName);
        bin = imp.bin || null;
        if (!imp.ok) {
            if (bin) { SS_m4DeleteBin(bin); }
            return SS_m4Err(imp.error);
        }
        // 4) 快照（导入不动时间线，放置前拍）
        var before = SS_m4Snapshot(seq);
        // 5) 逐条放置 + 读回
        var placed = [];
        var failed = [];
        var warnings = [];
        for (var s = 0; s < stems.length; s++) {
            var trackIndex = plan.tracks[s];
            var track = seq.audioTracks[trackIndex - 1];
            var item = imp.items[s];
            var pr = SS_m4PlaceOnTrack(track, item, startTicks);
            if (!pr.ok) {
                failed.push({ instrument: String(stems[s].instrument || ''), error: pr.error });
                break;
            }
            placedClips.push(pr.clip);
            var trim = SS_m4TrimPlacedClip(pr.clip, expectedSpan, tolerance);
            if (!trim.ok) {
                failed.push({ instrument: String(stems[s].instrument || ''), error: trim.error });
                break;
            }
            if (!trim.corrected && trim.diff !== null && Math.abs(trim.diff) > 1) {
                warnings.push(String(stems[s].instrument || '') + ' 时长偏差 ' + trim.diff + ' ticks（已容差内）');
            }
            var lab = SS_m4SetLabel(item, stems[s].label_color);
            if (!lab.ok) { warnings.push(String(stems[s].instrument || '') + ' 标签色设置失败：' + lab.error); }
            var stAfter = SS_m4NumTicks(pr.clip.start);
            placed.push({
                instrument: String(stems[s].instrument || ''),
                track_index: trackIndex,
                start_ticks: (stAfter === null ? null : String(stAfter)),
                position_mode: pr.mode
            });
        }
        // 6) 安全网：原有片段必须一条不少
        var after = SS_m4Snapshot(seq);
        var changed = SS_m4SnapshotDiff(before, after);
        if (changed.length) {
            SS_m4Rollback(placedClips, bin);
            return SS_m4Err('放置后检测到原有片段发生变化，已回滚本次全部结果。变动：' + changed.join('; '));
        }
        if (failed.length) {
            var rb = SS_m4Rollback(placedClips, bin);
            return SS_json({
                ok: false,
                error: '回插失败，已回滚：' + failed[0].error,
                placed: placed,
                failed: failed,
                warnings: warnings,
                rollback: rb
            });
        }
        // 7) 成功 + receipt（item_node_ids = 素材项；clip_node_ids = 时间线片段，移除时优先用它）
        var itemNodeIds = [];
        for (var t = 0; t < imp.items.length; t++) {
            var nodeRes = SS_tryValue(function () { return imp.items[t].nodeId; });
            itemNodeIds.push(nodeRes.ok ? String(nodeRes.v) : '');
        }
        var clipNodeIds = [];
        for (var c2 = 0; c2 < placedClips.length; c2++) {
            var cRes = SS_tryValue(function () { return placedClips[c2].nodeId; });
            clipNodeIds.push(cRes.ok ? String(cRes.v) : '');
        }
        var receipt = {
            bin_id: String(SS_callDefault(function () { return bin.nodeId; }, '')),
            bin_name: binName,
            item_node_ids: itemNodeIds,
            clip_node_ids: clipNodeIds,
            track_indexes: plan.tracks.slice(0, placed.length)
        };
        return SS_json({
            ok: true,
            placed: placed,
            failed: [],
            warnings: warnings,
            receipt: receipt
        });
    } catch (e) {
        SS_m4Rollback(placedClips, bin);
        return SS_m4Err('回插过程出错，已尝试回滚：' + String(e && e.message ? e.message : e));
    }
}

function SS_m4Rollback(placedClips, bin) {
    var removed = 0;
    var errors = [];
    if (placedClips) {
        for (var i = 0; i < placedClips.length; i++) {
            var rr = SS_m4RemoveClip(placedClips[i]);
            if (rr.ok) { removed++; }
            else { errors.push('移除片段失败：' + rr.error); }
        }
    }
    var binDeleted = false;
    if (bin) {
        binDeleted = SS_m4DeleteBin(bin);
        if (!binDeleted) { errors.push('删除结果素材箱失败，请手动清理。'); }
    }
    return { removed_clips: removed, bin_deleted: binDeleted, errors: errors };
}

function SS_revertPlacement(receiptJson) {
    try {
        var receipt = SS_m4Parse(receiptJson);
        if (!receipt) { return SS_m4Err('回执不是合法 JSON。'); }
        var seq = SS_m4Seq();
        if (!seq) { return SS_m4Err('没有活动序列，无法移除本次结果。'); }
        var removed = 0;
        var errors = [];
        var ids = receipt.item_node_ids || [];
        var clipIds = receipt.clip_node_ids || [];
        var tracks = receipt.track_indexes || [];
        var n = ids.length;
        if (clipIds.length > n) { n = clipIds.length; }
        if (tracks.length > n) { n = tracks.length; }
        for (var i = 0; i < n; i++) {
            var idx = Number(tracks[i]);
            if (isNaN(idx) || idx < 1) { continue; }
            var track = seq.audioTracks[idx - 1];
            if (!track) { continue; }
            var clip = null;
            // 优先按片段 nodeId 找（素材箱删除后 itemNodeId 不可靠）
            if (clipIds[i]) {
                clip = SS_m4FindClipOnTrackByClipNodeId(track, String(clipIds[i]));
            }
            if (!clip && ids[i]) {
                clip = SS_m4FindPlacedClip(track, String(ids[i]));
            }
            if (!clip) { continue; }
            var rr = SS_m4RemoveClip(clip);
            if (rr.ok) { removed++; }
            else { errors.push('移除失败：' + rr.error); }
        }
        var bin = null;
        var root = SS_m4RootItem();
        if (root && receipt.bin_id) {
            bin = SS_m4FindChildByNodeId(root, String(receipt.bin_id));
        }
        var binDeleted = false;
        if (bin) { binDeleted = SS_m4DeleteBin(bin); }
        return SS_json({
            ok: errors.length === 0,
            removed_clips: removed,
            bin_deleted: binDeleted,
            errors: errors
        });
    } catch (e) {
        return SS_m4Err('移除本次结果失败：' + String(e && e.message ? e.message : e));
    }
}
