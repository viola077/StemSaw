'use strict';
// 音轨锯 · Premiere Pro 面板正式版（M5）
// ==========================================
// 契约 E 端到端编排（《模块接力计划》§0.3-E）：
//   1) evalScript('SS_getPlayheadClips()') 取契约 A（播放头压住的音频片段）；
//   2) 建作业目录 %TEMP%\StemSaw\job_<毫秒时间戳>，把契约 A 原文写 contract_a.json；
//   3) spawn Python：StemSaw.py --host premiere --clip-json <A> --out-dir <job>；
//   4) 轮询 <job>\contract_b.json（500ms，最长 6 小时），期间显示「处理中…」；
//   5) 读到契约 B → SS_planPlacement → SS_placeStems，把契约 C 原文写 contract_c.json；
//   6) 等 Python 退出后清理作业目录（Python 会先自行清理）。
//
// UI 仍只有一个按钮 + 状态行：处理中按钮变「取消处理」，点它写 <job>\cancel 并结束进程树。
// 不依赖任何外部库；所有回传内容都用 JSON.parse 容错，错误只显示中文，不裸抛。
(function () {
  var path = require('path');
  var fs = require('fs');
  var spawn = require('child_process').spawn;

  var statusEl = document.getElementById('status');
  var startBtn = document.getElementById('start');

  // ─── 契约 E 文件名约定（与 src\host_premiere.py 逐字一致）───
  var CONTRACT_A = 'contract_a.json';
  var CONTRACT_B = 'contract_b.json';
  var CONTRACT_C = 'contract_c.json';
  var CANCEL_FILE = 'cancel';
  var POLL_INTERVAL_MS = 500;
  var B_TIMEOUT_MS = 6 * 60 * 60 * 1000; // 轮询契约 B 最长 6 小时（计划约定）
  var CANCEL_GRACE_MS = 1200;            // 写 cancel 后给 Python 一点自处理时间再杀进程树

  // ─── 开发期候选路径（M6 打包后由安装器写入 pkgpath.txt，下面 DEV_* 仅开发兜底）───
  // 注意：CEP 渲染进程里 __dirname = 扩展根目录（PR 26.5 实测），不是 js 子目录。
  var DEV_PYTHON = 'E:\\铁牛\\乐器拆解器\\PartBox_v2.0\\demucs_env\\Scripts\\python.exe';
  var DEV_FFMPEG = 'E:\\铁牛\\乐器拆解器\\PartBox_v2.0\\tools\\ffmpeg\\ffmpeg.exe';
  var DEV_SCRIPT = 'E:\\铁牛\\编码项目\\分轨锯\\PR适配\\src\\StemSaw.py';
  var DEV_MODELS = 'E:\\铁牛\\乐器拆解器\\PartBox_v2.0\\models';

  // 安装器写入的包根目录（M6）：%APPDATA%\...\StemSaw\pkgpath.txt = 分发包根绝对路径
  var PKG_ROOT = (function () {
    try {
      var f = path.join(__dirname, 'pkgpath.txt');
      if (!fs.existsSync(f)) { return ''; }
      var p = fs.readFileSync(f, 'utf8').replace(/^\s+|\s+$/g, '');
      if (p && fs.existsSync(p)) { return p; }
    } catch (e) { }
    return '';
  })();

  function pkgCandidates(rels, devFallback) {
    var out = [];
    for (var i = 0; i < rels.length; i++) {
      out.push(PKG_ROOT ? path.join(PKG_ROOT, rels[i]) : null);
    }
    if (devFallback) { out.push(devFallback); }
    return out;
  }

  // 模型布局（与 src\bsroformer_engine.py / scnet_engine.py / tiger_engine.py 的 env 约定一致）：
  //   STEMSAW_BSR_MODEL   → bs_roformer_sw_6stem_dml.onnx
  //   STEMSAW_SCNET_MODEL → scnet_int8_dml.onnx
  //   STEMSAW_TIGER_DIR   → tiger_dnr 目录（含 model.safetensors）
  function pickModelEnv(env) {
    var modelsDir = PKG_ROOT ? path.join(PKG_ROOT, 'models') : DEV_MODELS;
    var bsr = path.join(modelsDir, 'bs_roformer_sw_6stem_dml.onnx');
    if (!env.STEMSAW_BSR_MODEL && fileExists(bsr)) { env.STEMSAW_BSR_MODEL = bsr; }
    var scnet = path.join(modelsDir, 'scnet_int8_dml.onnx');
    if (!env.STEMSAW_SCNET_MODEL && fileExists(scnet)) { env.STEMSAW_SCNET_MODEL = scnet; }
    var tiger = path.join(modelsDir, 'tiger_dnr');
    if (!env.STEMSAW_TIGER_DIR && fileExists(path.join(tiger, 'model.safetensors'))) {
      env.STEMSAW_TIGER_DIR = tiger;
    }
  }

  var current = null;        // 当前任务状态；null = 空闲
  var cancelledByUser = false;

  // ─── 状态行（长文本跑马灯，沿用 M1 实现） ──────────────────
  function setStatus(text) {
    statusEl.textContent = text;
    statusEl.classList.remove('marquee');
    statusEl.style.removeProperty('--ss-shift');
    requestAnimationFrame(function () {
      var wrap = document.getElementById('statusWrap');
      var over = statusEl.scrollWidth - wrap.clientWidth;
      if (over > 0) {
        statusEl.style.setProperty('--ss-shift', (-over) + 'px');
        statusEl.classList.add('marquee');
      }
    });
  }

  // ─── 小工具 ────────────────────────────────────────────────
  function errText(e) {
    if (!e) { return '未知错误'; }
    if (typeof e === 'string') { return e; }
    return e.message ? String(e.message) : String(e);
  }

  function logPanel(msg) {
    try {
      var dir = path.join(process.env.LOCALAPPDATA || '', 'StemSaw', 'logs');
      ensureDir(dir);
      var line = '[' + new Date().toISOString() + '] ' + msg + '\r\n';
      fs.appendFileSync(path.join(dir, 'panel.log'), line, 'utf8');
    } catch (e) {
      // 日志失败不影响主流程
    }
  }

  function ensureDir(dir) {
    try {
      if (fs.existsSync(dir)) { return; }
    } catch (e) { }
    var parent = path.dirname(dir);
    if (parent && parent !== dir && !fs.existsSync(parent)) { ensureDir(parent); }
    try {
      fs.mkdirSync(dir);
    } catch (e2) {
      if (!fs.existsSync(dir)) { throw e2; }
    }
  }

  function removeDir(dir) {
    if (!dir) { return; }
    try {
      if (!fs.existsSync(dir)) { return; }
      var names = fs.readdirSync(dir);
      for (var i = 0; i < names.length; i++) {
        var p = path.join(dir, names[i]);
        var st = null;
        try { st = fs.statSync(p); } catch (e) { continue; }
        if (st.isDirectory()) { removeDir(p); }
        else { try { fs.unlinkSync(p); } catch (e2) { } }
      }
      fs.rmdirSync(dir);
    } catch (e3) {
      // 清理失败不影响用户
    }
  }

  function fileExists(p) {
    try { return fs.existsSync(p); } catch (e) { return false; }
  }

  function writeText(file, text) {
    var tmp = file + '.tmp';
    fs.writeFileSync(tmp, text, 'utf8');
    try {
      fs.renameSync(tmp, file);
    } catch (e) {
      try { fs.unlinkSync(tmp); } catch (e2) { }
      fs.writeFileSync(file, text, 'utf8');
    }
  }

  function parseJson(raw) {
    var text = String(raw === null || raw === undefined ? '' : raw).replace(/^\s+|\s+$/g, '');
    if (!text) { return { ok: false, err: '返回内容为空' }; }
    try {
      return { ok: true, data: JSON.parse(text) };
    } catch (e) {
      return { ok: false, err: errText(e), text: text };
    }
  }

  // 把 JSON 文本包成 evalScript 里的 JS 字符串字面量：
  // JSON.stringify 已转义引号/控制字符，这里额外转义 U+2028/U+2029，
  // 避免旧版 ExtendScript 把行分隔符当换行导致语法错误。
  function quoteForEval(text) {
    return JSON.stringify(String(text))
      .replace(/\u2028/g, '\\u2028')
      .replace(/\u2029/g, '\\u2029');
  }

  function tempBase() {
    var t = process.env.TEMP || process.env.TMP || '';
    if (t) { return t; }
    return path.join(process.env.USERPROFILE || '', 'AppData', 'Local', 'Temp');
  }

  function makeJobDir() {
    var dir = path.join(tempBase(), 'StemSaw', 'job_' + Date.now());
    ensureDir(dir);
    return dir;
  }

  function findPython() {
    var cands = [];
    if (PKG_ROOT) { cands.push(path.join(PKG_ROOT, 'runtime', 'python.exe')); }
    for (var i = 0; i < cands.length; i++) { if (fileExists(cands[i])) { return cands[i]; } }
    if (fileExists(DEV_PYTHON)) { return DEV_PYTHON; }
    return null;
  }

  function findScript() {
    // 包内布局候选优先：嵌入式 runtime 的 _pth 不含脚本目录，必须经 pr_run.py 入口桥；
    // 兼容「分发包根 / src 子目录」两种布局；其次「扩展根目录上级」布局；最后开发期路径。
    var cands = pkgCandidates(
      ['pr_run.py', 'src\\pr_run.py', 'src\\StemSaw.py', 'StemSaw.py'], null);
    cands.push(path.join(__dirname, '..', 'src', 'StemSaw.py'));
    cands.push(DEV_SCRIPT);
    for (var i = 0; i < cands.length; i++) {
      if (cands[i] && fileExists(cands[i])) { return cands[i]; }
    }
    return null;
  }

  function childEnv() {
    var env = {};
    for (var k in process.env) {
      if (Object.prototype.hasOwnProperty.call(process.env, k)) { env[k] = process.env[k]; }
    }
    // M3 约定：面板 spawn Python 时必须把 ffmpeg 路径传下去；包内 tools 优先
    if (!env.STEMSAW_FFMPEG) {
      var pkgFfmpeg = PKG_ROOT ? path.join(PKG_ROOT, 'tools', 'ffmpeg', 'ffmpeg.exe') : '';
      if (pkgFfmpeg && fileExists(pkgFfmpeg)) {
        env.STEMSAW_FFMPEG = pkgFfmpeg;
      } else if (fileExists(DEV_FFMPEG)) {
        env.STEMSAW_FFMPEG = DEV_FFMPEG;
      }
    }
    pickModelEnv(env);
    env.PYTHONIOENCODING = 'utf-8';
    return env;
  }

  // ─── 任务收尾 ──────────────────────────────────────────────
  function finalize(text, removeJobDir) {
    if (current) {
      if (current.timer) {
        clearInterval(current.timer);
        current.timer = null;
      }
      if (text) { setStatus(text); }
      current.finished = true;
      current.removeJobDir = removeJobDir !== false;
      var childAlive = current.child && !current.childExited;
      if (childAlive) {
        // Python 还在（通常正在弹完成提示）：保持忙状态，等它退出后由 close 收尾
        startBtn.disabled = true;
        startBtn.textContent = '处理中…';
        return;
      }
    }
    startBtn.textContent = '开始处理';
    startBtn.disabled = false;
    cleanupJob();
    current = null;
  }

  function cleanupJob() {
    if (!current) { return; }
    if (current.removeJobDir !== false && current.jobDir) {
      removeDir(current.jobDir);
    }
    current.jobDir = null;
  }

  function failNow(text) {
    logPanel('失败：' + text);
    finalize(text, true);
  }

  // ─── 1) 取播放头片段（契约 A） ─────────────────────────────
  function onButtonClick() {
    if (current) {
      cancelJob();
      return;
    }
    beginJob();
  }

  function beginJob() {
    cancelledByUser = false;
    current = {
      phase: 'reading',
      jobDir: null,
      child: null,
      timer: null,
      childExited: false,
      cWritten: false,
      finished: false,
      startedAt: Date.now()
    };
    startBtn.textContent = '取消处理';
    startBtn.disabled = false;
    setStatus('正在读取播放头片段…');
    logPanel('新任务开始');
    try {
      window.SS_CEP.evalScript('SS_getPlayheadClips()', onGotClips);
    } catch (e) {
      failNow('读取时间线失败：' + errText(e));
    }
  }

  function onGotClips(raw) {
    if (!current || current.finished) { return; }
    var parsed = parseJson(raw);
    if (!parsed.ok) {
      failNow('读取时间线失败：' + parsed.err);
      return;
    }
    var data = parsed.data;
    if (data && data.ok === false) {
      failNow('读取时间线失败：' + (data.error || '面板未返回原因'));
      return;
    }
    if (!data || data.clips === null || typeof data.clips === 'undefined') {
      failNow('读取时间线失败：返回内容缺少 clips。');
      return;
    }
    if (!data.clips.length) {
      failNow('播放头位置没有音频片段，请把播放头移到目标片段上再试。');
      return;
    }

    try {
      current.jobDir = makeJobDir();
      writeText(path.join(current.jobDir, CONTRACT_A),
                String(raw).replace(/^\s+|\s+$/g, ''));
    } catch (e) {
      failNow('创建临时作业目录失败：' + errText(e));
      return;
    }
    logPanel('契约 A 已写出：' + current.jobDir + '（' + data.clips.length + ' 个候选片段）');

    // ─── 2) spawn Python ────────────────────────────────────
    var python = findPython();
    if (!python) {
      failNow('找不到 Python 运行时（包内 runtime 或开发环境均不存在）。');
      return;
    }
    var script = findScript();
    if (!script) {
      failNow('找不到 StemSaw.py（请检查面板安装目录是否完整）。');
      return;
    }
    var jobDir = current.jobDir;
    var args = [
      script, '--host', 'premiere',
      '--clip-json', path.join(jobDir, CONTRACT_A),
      '--out-dir', jobDir
    ];
    var child = null;
    try {
      child = spawn(python, args, {
        cwd: path.dirname(script), // cwd = StemSaw.py 所在目录，脚本用绝对路径
        env: childEnv(),
        windowsHide: true
      });
    } catch (e2) {
      failNow('启动 Python 失败：' + errText(e2));
      return;
    }

    current.child = child;
    current.phase = 'processing';
    current.startedAt = Date.now();

    // 持续消费 stdout/stderr，避免管道写满卡死；保留末尾一段用于失败提示
    var tail = '';
    function collect(d) {
      tail += d.toString('utf8');
      if (tail.length > 4000) { tail = tail.slice(-4000); }
    }
    if (child.stdout) { child.stdout.on('data', collect); }
    if (child.stderr) { child.stderr.on('data', collect); }

    child.on('error', function (e3) {
      if (!current || current.child !== child) { return; }
      if (current.cancelled) { return; }
      failNow('启动 Python 失败：' + errText(e3));
    });
    child.on('close', function (code) {
      onChildClose(child, jobDir, code, tail);
    });

    setStatus('处理中…');
    current.timer = setInterval(pollContractB, POLL_INTERVAL_MS);
  }

  // ─── 3) 轮询契约 B ─────────────────────────────────────────
  function pollContractB() {
    if (!current || current.finished || current.phase !== 'processing') { return; }
    var jobDir = current.jobDir;
    if (!jobDir) { return; }
    var bPath = path.join(jobDir, CONTRACT_B);

    if (!fileExists(bPath)) {
      if (Date.now() - current.startedAt > B_TIMEOUT_MS) {
        logPanel('等待契约 B 超时（6 小时）');
        killChildTree(current.child);
        setStatus('处理超时（超过 6 小时），已停止。');
        finalize('处理超时（超过 6 小时），已停止。', true);
      }
      return;
    }

    // 契约 B 到位：先停轮询
    if (current.timer) {
      clearInterval(current.timer);
      current.timer = null;
    }

    // Python 侧已取消（tkinter 进度窗取消）：不做回插，等它退出后由 close 收尾
    if (fileExists(path.join(jobDir, CANCEL_FILE))) {
      current.phase = 'waiting-exit';
      setStatus('正在取消…');
      return;
    }

    var bText = '';
    try {
      bText = fs.readFileSync(bPath, 'utf8');
    } catch (e) {
      finishWithContractC({ ok: false, error: '读取契约 B 失败：' + errText(e), phase: 'b' },
                          '处理失败：读取回插请求失败。');
      return;
    }
    var parsedB = parseJson(bText);
    if (!parsedB.ok) {
      finishWithContractC({ ok: false, error: '契约 B 不是合法 JSON：' + parsedB.err, phase: 'b' },
                          '处理失败：回插请求不是合法 JSON。');
      return;
    }

    current.bText = bText;
    current.phase = 'planning';
    startBtn.disabled = true; // 回插阶段不允许取消，避免留下半个状态
    setStatus('正在回插到时间线…');
    try {
      window.SS_CEP.evalScript('SS_planPlacement(' + quoteForEval(bText) + ')', onPlanResult);
    } catch (e2) {
      finishWithContractC({ ok: false, error: '预检调用失败：' + errText(e2), phase: 'plan' },
                          '回插预检失败：' + errText(e2));
    }
  }

  // ─── 4) 预检 → 回插 → 回写契约 C ──────────────────────────
  function onPlanResult(raw) {
    if (!current || current.finished || current.phase !== 'planning') { return; }
    var parsed = parseJson(raw);
    if (!parsed.ok) {
      finishWithContractC({ ok: false, error: '预检返回内容不是 JSON：' + parsed.err, phase: 'plan' },
                          '回插预检失败：返回内容异常。');
      return;
    }
    var plan = parsed.data;
    if (plan && plan.ok === false) {
      finishWithContractC({ ok: false, error: plan.error || '预检未通过', phase: 'plan' },
                          '无法回插：' + (plan.error || '预检未通过'));
      return;
    }

    current.phase = 'placing';
    try {
      window.SS_CEP.evalScript('SS_placeStems(' + quoteForEval(current.bText) + ')', onPlaceResult);
    } catch (e) {
      finishWithContractC({ ok: false, error: '回插调用失败：' + errText(e), phase: 'place' },
                          '回插失败：' + errText(e));
    }
  }

  function onPlaceResult(raw) {
    if (!current || current.finished || current.phase !== 'placing') { return; }
    var parsed = parseJson(raw);
    if (!parsed.ok) {
      finishWithContractC({ ok: false, error: '回插返回内容不是 JSON：' + parsed.err, phase: 'place' },
                          '回插失败：返回内容异常。');
      return;
    }

    var result = parsed.data || {};
    // 契约 C 原样回写（Python 只认 ok/failed/error 等字段）
    if (!writeContractC(String(raw).replace(/^\s+|\s+$/g, ''))) {
      finalize('回插已执行，但结果回写失败（临时目录不可写）。', true);
      return;
    }
    current.cWritten = true;
    current.phase = 'done';

    var text;
    if (result.ok) {
      var placed = result.placed || [];
      var warnings = result.warnings || [];
      text = '完成：已回插 ' + placed.length + ' 个乐器轨道';
      if (warnings.length) { text += '（' + warnings.length + ' 条提醒）'; }
    } else {
      var err = result.error;
      if (!err && result.failed && result.failed[0]) { err = result.failed[0].error; }
      text = '回插失败：' + (err || '未知原因');
    }
    setStatus(text);
    logPanel('契约 C 已回写：' + text);
    // 状态行已定；等 Python 读到契约 C 并退出后由 close 收尾（Python 会先自行清理）
  }

  function writeContractC(payload) {
    if (!current || !current.jobDir) { return false; }
    var text = (typeof payload === 'string') ? payload : JSON.stringify(payload);
    try {
      writeText(path.join(current.jobDir, CONTRACT_C), text);
      return true;
    } catch (e) {
      logPanel('写契约 C 失败：' + errText(e));
      return false;
    }
  }

  // 把「失败阶段的契约 C」写回 Python：写成功→状态行显示失败原因；写失败→提示用户
  function finishWithContractC(payload, text) {
    var wrote = writeContractC(payload);
    finalize(wrote ? text : (text + '（回插结果写回失败，Python 可能等待超时）'), true);
  }

  // ─── 5) 子进程退出收尾 ─────────────────────────────────────
  function onChildClose(child, jobDir, code, tail) {
    logPanel('Python 已退出：code=' + code + '，job=' + jobDir);
    if (!current || current.child !== child) {
      // 旧任务（理论上不会并发）：只清掉它自己的作业目录，防串任务
      removeDir(jobDir);
      return;
    }

    current.childExited = true;
    if (current.timer) {
      clearInterval(current.timer);
      current.timer = null;
    }

    var text = null;
    if (!current.finished && !current.cWritten) {
      var cancelMark = fileExists(path.join(jobDir, CANCEL_FILE));
      if (current.cancelled || cancelledByUser || cancelMark) {
        text = '已取消，未做任何回插。';
      } else {
        var detail = tail ? (' ' + tail.slice(-200).replace(/\s+/g, ' ')) : '';
        text = '处理失败（Python 退出码 ' + code + '）。' + detail;
      }
    }
    current.finished = true;
    current.removeJobDir = true;
    if (text) { setStatus(text); }
    startBtn.textContent = '开始处理';
    startBtn.disabled = false;
    cleanupJob();
    current = null;
  }

  // ─── 取消：写 <job>\cancel + 结束进程树 ───────────────────
  function cancelJob() {
    if (!current || current.finished || current.cancelled) { return; }
    if (current.phase === 'planning' || current.phase === 'placing' ||
        current.phase === 'done' || current.phase === 'waiting-exit') {
      // 回插/收尾阶段不允许取消，避免时间线出现半个状态
      return;
    }

    current.cancelled = true;
    cancelledByUser = true;
    startBtn.disabled = true;
    setStatus('正在取消…');

    var jobDir = current.jobDir;
    if (jobDir) {
      try { writeText(path.join(jobDir, CANCEL_FILE), '1'); } catch (e) { }
    }

    var child = current.child;
    if (!child) {
      // 还在读时间线/建目录阶段：直接收尾
      finalize('已取消，未做任何回插。', true);
      return;
    }
    // 先让 Python 看到 cancel 文件（分离子进程可自行终止），宽限期后终结整棵进程树
    setTimeout(function () {
      if (!child) { return; }
      if (current && current.child === child && !current.childExited) {
        killChildTree(child);
      }
    }, CANCEL_GRACE_MS);
  }

  function killChildTree(child) {
    if (!child) { return; }
    var alive = true;
    try { alive = (child.exitCode === null || typeof child.exitCode === 'undefined'); } catch (e) { alive = false; }
    if (!alive) { return; }

    // Windows 下 child.kill() 只杀 python.exe 本身，audio_processor 子进程会成孤儿；
    // 用系统自带的 taskkill /T /F 终结整棵进程树（不是第三方库）。
    var usedTaskkill = false;
    try {
      var tk = spawn('taskkill', ['/PID', String(child.pid), '/T', '/F'], { windowsHide: true });
      usedTaskkill = true;
      tk.on('error', function () { });
      if (tk.stdout) { tk.stdout.on('data', function () { }); }
      if (tk.stderr) { tk.stderr.on('data', function () { }); }
    } catch (e2) {
      usedTaskkill = false;
    }
    // 兜底：taskkill 不可用/失败时至少杀掉 Python 自身
    setTimeout(function () {
      try {
        var stillAlive = (child.exitCode === null || typeof child.exitCode === 'undefined');
        if (stillAlive) { child.kill(); }
      } catch (e3) {
        if (!usedTaskkill) { logPanel('结束 Python 进程失败：' + errText(e3)); }
      }
    }, 1500);
  }

  startBtn.addEventListener('click', onButtonClick);
  setStatus('就绪');
})();
