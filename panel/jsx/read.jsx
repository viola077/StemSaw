// 音轨锯 · Premiere Pro 读取桥（M2）
// 产出：SS_getPlayheadClips() → 契约 A 的 JSON 字符串（模块接力计划 §0.3-A）
// 契约 D：全部函数 try/catch，错误也返回 JSON，绝不抛裸异常。
// 本文件必须保持 UTF-8 BOM（ExtendScript 无 BOM 会按 cp936 解码中文字面量）。
// ExtendScript 是 ES3 环境：无 JSON 内建、无 Array.isArray、无 let/const/箭头函数。

// PR 内部时间单位：254016000000 ticks/秒（与参考包实测一致，M2 实机复核）
var SS_TPS = 254016000000;

// 开放兼容的 PR 主版本：26.x 完整实测（M2–M5 在 26.5.2.5 闭环）；
// 24/25 于 2026-12-04 放开（25.6.3 实测人声分离回插通过，未做完整回归）。
var SS_TESTED_MAJORS = [24, 25, 26];

// ---------- 最小 JSON 序列化（契约 D：不依赖任何外部库） ----------

function SS_quote(s) {
    s = String(s);
    var out = '"';
    for (var i = 0; i < s.length; i++) {
        var c = s.charAt(i);
        var code = s.charCodeAt(i);
        if (c === '"') { out += '\\"'; }
        else if (c === '\\') { out += '\\\\'; }
        else if (c === '\n') { out += '\\n'; }
        else if (c === '\r') { out += '\\r'; }
        else if (c === '\t') { out += '\\t'; }
        else if (code < 32) { out += '\\u' + ('0000' + code.toString(16)).slice(-4); }
        else { out += c; }
    }
    return out + '"';
}

function SS_isArray(v) {
    // 不用 instanceof Array：跨作用域/宿主边界时不可靠
    try {
        return !!v && typeof v === 'object' &&
            typeof v.length === 'number' &&
            typeof v.push === 'function' && typeof v.join === 'function';
    } catch (e) { return false; }
}

function SS_json(v) {
    if (v === null || typeof v === 'undefined') { return 'null'; }
    var t = typeof v;
    if (t === 'string') { return SS_quote(v); }
    if (t === 'number') { return isFinite(v) ? String(v) : 'null'; }
    if (t === 'boolean') { return v ? 'true' : 'false'; }
    if (t === 'object') {
        var parts = [];
        var i;
        if (SS_isArray(v)) {
            for (i = 0; i < v.length; i++) { parts.push(SS_json(v[i])); }
            return '[' + parts.join(',') + ']';
        }
        for (var k in v) {
            var vt = typeof v[k];
            if (vt === 'function' || vt === 'undefined') { continue; }
            parts.push(SS_quote(k) + ':' + SS_json(v[k]));
        }
        return '{' + parts.join(',') + '}';
    }
    return SS_quote(String(v));
}

function SS_err(msg) {
    return SS_json({ ok: false, error: String(msg) });
}

// ---------- 通用取值/换算工具 ----------

function SS_tryValue(fn) {
    try { return { ok: true, v: fn() }; }
    catch (e) { return { ok: false, e: String(e && e.message ? e.message : e) }; }
}

function SS_callDefault(fn, dflt) {
    try {
        var v = fn();
        if (typeof v === 'undefined' || v === null) { return dflt; }
        return v;
    } catch (e) { return dflt; }
}

function SS_numOrNull(v) {
    if (v === null || typeof v === 'undefined') { return null; }
    var n = Number(v);
    if (isNaN(n) || !isFinite(n)) { return null; }
    return n;
}

function SS_normPath(p) {
    if (typeof p !== 'string' || !p.length) { return null; }
    return p.replace(/\\/g, '/');
}

// Time 对象 → ticks 整数字符串。PR 的 Time.ticks 本身就是字符串，原样保留；
// 万一某版本只给 seconds，则回退为 round(seconds*TPS) 并如实反映。
function SS_timeTicks(t) {
    if (!t) { return null; }
    var v = null;
    try { v = t.ticks; } catch (e) { v = null; }
    if (v !== null && typeof v !== 'undefined') {
        var s = String(v);
        if (s.length && s !== 'undefined' && s !== 'null') { return s; }
    }
    try {
        var sec = SS_numOrNull(t.seconds);
        if (sec !== null) { return String(Math.round(sec * SS_TPS)); }
    } catch (e2) { }
    return null;
}

// Time 对象 → 秒（double）。秒一律由 ticks 换算，保证与 ticks 双轨严格一致。
function SS_timeSeconds(t) {
    if (!t) { return null; }
    var ticks = SS_timeTicks(t);
    if (ticks !== null) {
        var n = SS_numOrNull(ticks);
        if (n !== null) { return n / SS_TPS; }
    }
    try {
        var sec = SS_numOrNull(t.seconds);
        if (sec !== null) { return sec; }
    } catch (e) { }
    return null;
}

// ---------- 契约 A：单个片段 ----------

function SS_clipObj(clip, trackIndex) {
    var itemRes = SS_tryValue(function () { return clip.projectItem; });
    var item = itemRes.ok ? itemRes.v : null;

    var name = String(SS_callDefault(function () { return clip.name; }, ''));
    var nodeId = String(SS_callDefault(function () { return clip.nodeId; }, ''));
    var mediaPath = null;
    var isNested = null;
    var srcTb = null;
    var itpTb = null;

    if (item) {
        if (!name) { name = String(SS_callDefault(function () { return item.name; }, '')); }
        mediaPath = SS_normPath(SS_callDefault(function () { return item.getMediaPath(); }, ''));
        var nestRes = SS_tryValue(function () { return item.isSequence(); });
        if (nestRes.ok) { isNested = (nestRes.v === true); }
        srcTb = SS_numOrNull(SS_callDefault(function () { return item.sourceTimebase; }, null));
        itpTb = SS_numOrNull(SS_callDefault(function () { return item.interpretedTimebase; }, null));
    }

    var speed = null;
    var speedRes = SS_tryValue(function () { return clip.getSpeed(); });
    if (speedRes.ok) { speed = SS_numOrNull(speedRes.v); }

    var reversed = null;
    var revRes = SS_tryValue(function () { return clip.isSpeedReversed(); });
    // PR 26.5 实测：isSpeedReversed() 返回数字 0/1，不是布尔（真机探针 2026-12-04）
    if (revRes.ok) { reversed = (revRes.v === true || revRes.v === 1); }

    var stRes = SS_tryValue(function () { return clip.start; });
    var enRes = SS_tryValue(function () { return clip.end; });
    var inRes = SS_tryValue(function () { return clip.inPoint; });
    var outRes = SS_tryValue(function () { return clip.outPoint; });

    return {
        id: nodeId || (item ? String(SS_callDefault(function () { return item.nodeId; }, '')) : ''),
        name: name,
        track_index: trackIndex,
        media_path: mediaPath,
        start_ticks: stRes.ok ? SS_timeTicks(stRes.v) : null,
        end_ticks: enRes.ok ? SS_timeTicks(enRes.v) : null,
        in_ticks: inRes.ok ? SS_timeTicks(inRes.v) : null,
        out_ticks: outRes.ok ? SS_timeTicks(outRes.v) : null,
        start_seconds: stRes.ok ? SS_timeSeconds(stRes.v) : null,
        end_seconds: enRes.ok ? SS_timeSeconds(enRes.v) : null,
        in_seconds: inRes.ok ? SS_timeSeconds(inRes.v) : null,
        out_seconds: outRes.ok ? SS_timeSeconds(outRes.v) : null,
        speed: speed,
        is_reversed: reversed,
        is_nested: isNested,
        is_audio: true,
        source_timebase_ticks: (srcTb === null ? null : String(Math.round(srcTb))),
        interpreted_timebase_ticks: (itpTb === null ? null : String(Math.round(itpTb))),
        // 声道数/采样率由 Python 侧 ffprobe 探测回填；jsx 拿不到就填 null（契约 A 允许）
        channels: null,
        sample_rate: null
    };
}

// ---------- 契约 A 主入口 ----------

function SS_getPlayheadClips() {
    try {
        if (typeof app === 'undefined' || !app) {
            return SS_err('没有打开的项目。请先在 Premiere 里打开一个工程。');
        }
        if (!app.project) {
            return SS_err('没有打开的项目。请先在 Premiere 里打开一个工程。');
        }

        // 版本入口校验：范围外明确报错，不静默尝试
        var ver = String(SS_callDefault(function () { return app.version; }, ''));
        var major = parseInt(ver, 10);
        if (isNaN(major)) {
            return SS_err('读不到 Premiere 版本号，已停止。');
        }
        var tested = false;
        for (var ti = 0; ti < SS_TESTED_MAJORS.length; ti++) {
            if (SS_TESTED_MAJORS[ti] === major) { tested = true; }
        }
        if (!tested) {
            return SS_err('当前 Premiere 版本 ' + ver + ' 未经实测（本版支持 PR 24–26.x）。' +
                          '为避免时间线错位，已停止执行。');
        }

        var seq = app.project.activeSequence;
        if (!seq) {
            return SS_err('没有活动序列。请先在时间线里打开一个序列。');
        }

        var posRes = SS_tryValue(function () { return seq.getPlayerPosition(); });
        if (!posRes.ok || !posRes.v) {
            return SS_err('读不到播放头位置。');
        }
        var pos = posRes.v;
        var posTicks = SS_timeTicks(pos);
        if (posTicks === null) {
            return SS_err('读不到播放头位置。');
        }
        var posNum = Number(posTicks);
        if (isNaN(posNum)) {
            return SS_err('播放头位置格式异常，已停止。');
        }

        var tracks = seq.audioTracks;
        var trackCount = 0;
        try { trackCount = Number(tracks.numTracks); } catch (e) { trackCount = 0; }
        if (isNaN(trackCount)) { trackCount = 0; }

        var clips = [];
        for (var i = 0; i < trackCount; i++) {
            var track = tracks[i];
            var trackClips = null;
            try { trackClips = track.clips; } catch (e) { trackClips = null; }
            if (!trackClips) { continue; }
            var clipCount = 0;
            try { clipCount = Number(trackClips.numItems); } catch (e2) { clipCount = 0; }
            if (isNaN(clipCount)) { clipCount = 0; }

            for (var j = 0; j < clipCount; j++) {
                var clip = trackClips[j];
                var stRes = SS_tryValue(function () { return clip.start; });
                var enRes = SS_tryValue(function () { return clip.end; });
                if (!stRes.ok || !enRes.ok) { continue; }
                var stTicks = SS_timeTicks(stRes.v);
                var enTicks = SS_timeTicks(enRes.v);
                if (stTicks === null || enTicks === null) { continue; }
                var stNum = Number(stTicks);
                var enNum = Number(enTicks);
                if (isNaN(stNum) || isNaN(enNum)) { continue; }
                // 播放头压住：start <= playhead < end
                if (!(posNum >= stNum && posNum < enNum)) { continue; }
                clips.push(SS_clipObj(clip, i + 1));
            }
        }

        if (!clips.length) {
            return SS_err('播放头位置未找到音频片段。请把播放头停在有声音的片段上再试。');
        }

        // 轨道号升序（与达芬奇版选择器顺序一致）
        clips.sort(function (a, b) { return a.track_index - b.track_index; });

        var timebase = SS_numOrNull(SS_callDefault(function () { return seq.timebase; }, null));
        var fps = null;
        if (timebase !== null && timebase > 0) { fps = SS_TPS / timebase; }

        var out = {
            host: 'premiere',
            project_path: SS_normPath(SS_callDefault(function () { return app.project.path; }, '')),
            sequence: {
                name: String(SS_callDefault(function () { return seq.name; }, '')),
                id: String(SS_callDefault(function () { return seq.sequenceID; }, '')),
                fps: fps,
                timebase_ticks: (timebase === null ? null : String(Math.round(timebase))),
                audio_track_count: trackCount
            },
            playhead_seconds: posNum / SS_TPS,
            clips: clips
        };
        return SS_json(out);
    } catch (e) {
        return SS_err('读取时间线失败：' + String(e && e.message ? e.message : e));
    }
}
