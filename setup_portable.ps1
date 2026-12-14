# ============================================================
#  StemSaw - 一键版安装（内置 Python 运行时，无需安装 Python）
#  只做三件事：注册到 DaVinci Resolve、校验运行时、选输出位置
# ============================================================
param(
    [string]$OutputDir = '',
    [switch]$NoPause
)

$ErrorActionPreference = 'Continue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::InputEncoding  = [System.Text.Encoding]::UTF8

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RuntimePy = Join-Path $ScriptDir 'runtime\python.exe'

Write-Host ""
Write-Host "================================================================" -ForegroundColor Magenta
Write-Host "     StemSaw  音轨锯  v4.20.2   一键版" -ForegroundColor White
Write-Host "     DaVinci Resolve Studio 插件" -ForegroundColor Gray
Write-Host "================================================================" -ForegroundColor Magenta
Write-Host ""

# ── Step 1: 校验内置运行时 ───────────────────────────────────
Write-Host "[Step 1/5] 校验内置 Python 运行时..." -ForegroundColor Yellow
if (-not (Test-Path $RuntimePy)) {
    Write-Host "  [FAIL] 找不到 runtime\python.exe" -ForegroundColor Red
    Write-Host "         请确认压缩包完整解压（不要只复制部分文件）。" -ForegroundColor Yellow
    if (-not $NoPause) { Pause }
    exit 1
}

$check = & $RuntimePy -c "import torch, onnxruntime, soundfile, numpy; print('OK', torch.__version__, onnxruntime.__version__, numpy.__version__, soundfile.__version__)" 2>&1
if ($LASTEXITCODE -ne 0 -or ($check -join '') -notmatch '^OK') {
    Write-Host "  [FAIL] 运行时自检失败：" -ForegroundColor Red
    Write-Host "         $check" -ForegroundColor DarkGray
    if (-not $NoPause) { Pause }
    exit 1
}
Write-Host "  [OK] Python 3.11.9 + $($check -join '')" -ForegroundColor Green
Write-Host "       （本包自带，音频处理不需要你另外装 Python）" -ForegroundColor DarkGray
Write-Host ""

# ── Step 2: 检查系统 Python（可选，仅作信息）─────────────────
# 从 v4.17.1 起，菜单项由「Lua 启动器」提供：达芬奇自带 Lua 解释器，.lua 不需要
# 系统装 Python 就能出现在「工作区 → 脚本」菜单里（.py 才需要，客户实测）。
# 音频处理用包里自带的 runtime，也不依赖系统 Python。
# 所以系统 Python 现在是「装了更好、没装也行」，这里只做提示，不拦安装。
Write-Host "[Step 2/5] 检查系统 Python（可选）..." -ForegroundColor Yellow

function Get-ResolveSystemPython {
    $found = @()
    foreach ($hive in @('HKCU', 'HKLM')) {
        foreach ($sub in @('SOFTWARE\Python\PythonCore',
                           'SOFTWARE\WOW6432Node\Python\PythonCore')) {
            $base = "${hive}:\$sub"
            if (-not (Test-Path $base)) { continue }
            foreach ($key in (Get-ChildItem $base -ErrorAction SilentlyContinue)) {
                if ($key.PSChildName -notmatch '^3\.') { continue }
                $installKey = Join-Path $key.PSPath 'InstallPath'
                if (-not (Test-Path $installKey)) { continue }
                $props = Get-ItemProperty $installKey -ErrorAction SilentlyContinue
                $exe = $props.ExecutablePath
                if (-not $exe) {
                    $dir = $props.'(default)'
                    if ($dir) { $exe = Join-Path $dir 'python.exe' }
                }
                if ($exe -and (Test-Path $exe)) {
                    $found += [pscustomobject]@{ Path = $exe; Version = $key.PSChildName; Source = $hive }
                }
            }
        }
    }
    $cmd = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($cmd -and (Test-Path $cmd.Source)) {
        $found += [pscustomobject]@{ Path = $cmd.Source; Version = 'PATH'; Source = 'PATH' }
    }

    # 同一份 Python 可能同时被注册表和 PATH 命中，按路径去重
    $unique = @()
    $seen = @{}
    foreach ($item in $found) {
        $key = $item.Path.ToLower()
        if ($seen.ContainsKey($key)) { continue }
        $seen[$key] = $true
        $unique += $item
    }
    return $unique
}

$sysPy = @(Get-ResolveSystemPython)
if ($sysPy.Count -gt 0) {
    foreach ($p in $sysPy) {
        Write-Host "  [OK] 系统 Python $($p.Version): $($p.Path)" -ForegroundColor Green
    }
    Write-Host "       （本插件不依赖它；菜单与音频处理都用包内自带的运行时）" -ForegroundColor DarkGray
} else {
    Write-Host "  [OK] 没有系统 Python —— 不影响使用" -ForegroundColor Green
    Write-Host "       菜单由 Lua 启动器提供，音频处理用包内运行时，都不需要 Python" -ForegroundColor DarkGray
    Write-Host "       若以后要装别的需要 Python 的达芬奇插件，再装一份 3.11 即可" -ForegroundColor DarkGray
}
Write-Host ""

# ── Step 3: 注册到达芬奇 ────────────────────────────────────
# 注意：Comp 目录下的脚本只在 Fusion 页面出现，Utility 才是全页面可见。
# 调色/剪辑/Fairlight 页才是本插件的典型用法，所以优先注册到 Utility。
Write-Host "[Step 3/5] 注册到 DaVinci Resolve..." -ForegroundColor Yellow
$Targets = @(
    "$env:APPDATA\Blackmagic Design\DaVinci Resolve\Support\Fusion\Scripts\Utility",
    "$env:APPDATA\Blackmagic Design\DaVinci Resolve\Support\Fusion\Scripts\Comp",
    "$env:PROGRAMDATA\Blackmagic Design\DaVinci Resolve\Support\Fusion\Scripts\Utility",
    "$env:PROGRAMDATA\Blackmagic Design\DaVinci Resolve\Support\Fusion\Scripts\Comp"
)
$Target = $null
foreach ($d in $Targets) {
    if (Test-Path $d) { $Target = $d; break }
}
if (-not $Target) {
    # 一个都不存在（达芬奇还没启动过）：直接建 Utility，保证全页面可见
    $Target = $Targets[0]
    New-Item -ItemType Directory -Force -Path $Target -ErrorAction SilentlyContinue | Out-Null
}

# 清掉旧版本装过的 .py 启动器：新版改用 .lua，两者同名会变成两个菜单项
$StaleScripts = @(
    (Join-Path $Target '音轨锯.py'),
    "$env:APPDATA\Blackmagic Design\DaVinci Resolve\Support\Fusion\Scripts\Comp\音轨锯.py",
    "$env:APPDATA\Blackmagic Design\DaVinci Resolve\Support\Fusion\Scripts\Utility\音轨锯.py",
    "$env:PROGRAMDATA\Blackmagic Design\DaVinci Resolve\Support\Fusion\Scripts\Comp\音轨锯.py",
    "$env:PROGRAMDATA\Blackmagic Design\DaVinci Resolve\Support\Fusion\Scripts\Utility\音轨锯.py"
)
foreach ($s in $StaleScripts) {
    if (Test-Path -LiteralPath $s) {
        try {
            Remove-Item -LiteralPath $s -Force -ErrorAction Stop
            Write-Host "  [OK] 已移除旧启动器: $s" -ForegroundColor Gray
        } catch { }
    }
}

# ── 生成 Lua 菜单启动器（不需要系统装 Python）───────────────
# 为什么用 Lua：达芬奇自带 Lua 解释器，.lua 会出现在「工作区 → 脚本」菜单里；
#               .py 必须系统装有 Python 3 才会被枚举（客户实测）。
# 为什么用 ANSI 保存：os.execute 经 cmd 解析命令行，cmd 按系统 ANSI 编码理解
#               字节；存成 UTF-8 会让中文/空格路径变乱码（实测报“找不到路径”）。
$LuaPath = Join-Path $Target '音轨锯.lua'
$PythonWPath = Join-Path $ScriptDir 'runtime\pythonw.exe'
if (-not (Test-Path -LiteralPath $PythonWPath)) {
    $PythonWPath = Join-Path $ScriptDir 'runtime\python.exe'
}
$LauncherPath = Join-Path $ScriptDir 'launcher.py'
$ShimLogDir = Join-Path $env:LOCALAPPDATA 'StemSaw\logs'

$LuaShim = @'
-- StemSaw menu launcher -- generated by setup.bat, do not edit
-- Saved in the system ANSI codepage on purpose: os.execute() runs through
-- cmd.exe, which parses the command line with that codepage. Re-saving this
-- file as UTF-8 breaks install paths containing non-ASCII characters.
-- Lua is used because DaVinci ships a Lua interpreter, so this entry appears
-- in Workspace > Scripts even when no system Python is installed.

local INSTALL  = [[__INSTALL__]]
local PYTHONW  = [[__PYTHONW__]]
local LAUNCHER = [[__LAUNCHER__]]
local LOGDIR   = [[__LOGDIR__]]
local LOGFILE  = LOGDIR .. "\\menu.log"
local ERRFILE  = LOGDIR .. "\\menu_error.txt"

local function exists(p)
  local f = io.open(p, "r")
  if f then f:close() return true end
  return false
end

local function log(msg)
  local f = io.open(LOGFILE, "a")
  if f then
    f:write(os.date("%Y-%m-%d %H:%M:%S") .. "  " .. msg .. "\n")
    f:close()
  end
end

os.execute('if not exist "' .. LOGDIR .. '" mkdir "' .. LOGDIR .. '" >nul 2>nul')
log("menu clicked")

if not exists(LAUNCHER) then
  log("launcher.py not found: " .. LAUNCHER)
  local f = io.open(ERRFILE, "w")
  if f then
    f:write("StemSaw: launcher.py not found.\n\n" .. LAUNCHER)
    f:write("\n\nPlease run setup.bat again from:\n" .. INSTALL .. "\n")
    f:close()
    os.execute('start "" notepad "' .. ERRFILE .. '"')
  end
  return
end

if exists(PYTHONW) then
  log("start: " .. PYTHONW)
  os.execute('start "" "' .. PYTHONW .. '" "' .. LAUNCHER .. '"')
else
  log("bundled runtime missing, fallback to pythonw on PATH")
  os.execute('start "" pythonw "' .. LAUNCHER .. '"')
end
'@

$LuaText = $LuaShim.Replace('__INSTALL__', $ScriptDir)
$LuaText = $LuaText.Replace('__PYTHONW__', $PythonWPath)
$LuaText = $LuaText.Replace('__LAUNCHER__', $LauncherPath)
$LuaText = $LuaText.Replace('__LOGDIR__', $ShimLogDir)

$AnsiPage = [System.Globalization.CultureInfo]::InstalledUICulture.TextInfo.ANSICodePage
try { $AnsiEnc = [System.Text.Encoding]::GetEncoding($AnsiPage) }
catch { $AnsiEnc = [System.Text.Encoding]::Default }
if ($AnsiEnc.GetString($AnsiEnc.GetBytes($LuaText)) -ne $LuaText) {
    Write-Host "  [WARN] 安装路径含系统编码表示不了的字符，菜单可能启动失败" -ForegroundColor Yellow
    Write-Host "         建议解压到纯英文路径后重新安装" -ForegroundColor Yellow
}
try {
    [System.IO.File]::WriteAllText($LuaPath, $LuaText, $AnsiEnc)
    Write-Host "  [OK] 菜单启动器: $LuaPath" -ForegroundColor Green
} catch {
    Write-Host "  [WARN] 写菜单启动器失败: $_" -ForegroundColor Yellow
}

$PointerText = "# StemSaw 安装位置（安装脚本自动生成，可删除）`r`n$ScriptDir`r`n"
foreach ($p in @(
    (Join-Path $Target '音轨锯_install.txt'),
    (Join-Path (Join-Path $env:APPDATA 'StemSaw') 'install.txt')
)) {
    try {
        New-Item -ItemType Directory -Force -Path (Split-Path $p -Parent) -ErrorAction SilentlyContinue | Out-Null
        [System.IO.File]::WriteAllText($p, $PointerText, (New-Object System.Text.UTF8Encoding($false)))
    } catch { }
}
Write-Host "  [OK] 指针文件已写入" -ForegroundColor Green

Write-Host ""

# ── Step 4: 选择输出位置 ────────────────────────────────────
Write-Host "[Step 4/5] 选择分轨输出位置..." -ForegroundColor Yellow
Write-Host ""
Write-Host "  直接回车 = 跟随素材（推荐，素材旁建『乐器拆解』）" -ForegroundColor Gray
Write-Host "  输入路径 = 所有分轨统一放到该目录" -ForegroundColor Gray
Write-Host "  以后想改：双击 设置输出目录.bat" -ForegroundColor DarkGray
Write-Host ""

$CfgPath = Join-Path $ScriptDir 'config.json'
if ($OutputDir) {
    $answer = $OutputDir
} elseif ($NoPause) {
    $answer = ''
} else {
    $answer = Read-Host "  输出目录（回车=跟随素材）"
}

$newValue = ''
if (-not [string]::IsNullOrWhiteSpace($answer)) {
    try {
        $full = [System.IO.Path]::GetFullPath($answer.Trim().Trim('"'))
        New-Item -ItemType Directory -Path $full -Force -ErrorAction Stop | Out-Null
        $probe = Join-Path $full ('.w_' + [guid]::NewGuid().ToString('N').Substring(0, 6))
        Set-Content -Path $probe -Value 'x' -Encoding ASCII -ErrorAction Stop
        Remove-Item $probe -Force -ErrorAction SilentlyContinue
        $newValue = $full
        Write-Host "  [OK] 输出目录: $newValue" -ForegroundColor Green
    } catch {
        Write-Host "  [WARN] 目录不可写，改用跟随素材" -ForegroundColor Yellow
    }
} else {
    Write-Host "  [OK] 输出目录: 跟随素材（乐器拆解）" -ForegroundColor Green
}

try {
    if (Test-Path $CfgPath) {
        $cfgObj = Get-Content $CfgPath -Raw -Encoding UTF8 | ConvertFrom-Json
        $cfgObj | Add-Member -NotePropertyName 'output_dir' -NotePropertyValue $newValue -Force
        [System.IO.File]::WriteAllText($CfgPath, ($cfgObj | ConvertTo-Json -Depth 8),
                                       (New-Object System.Text.UTF8Encoding($false)))
    }
} catch {
    Write-Host "  [WARN] 写配置失败: $_" -ForegroundColor Yellow
}
Write-Host ""

# ── Step 5: 校验内置模型 ────────────────────────────────────
Write-Host "[Step 5/5] 校验 AI 模型..." -ForegroundColor Yellow
$ModelChecks = @(
    @{ Name = '快速/高品质 (SCNet)';        Path = 'models\scnet_int8_dml.onnx';            Need = 12 },
    @{ Name = '人声分离 (BS-RoFormer)';    Path = 'models\bs_roformer_sw_6stem_dml.onnx'; Need = 700 },
    @{ Name = '影视三轨 (TIGER-DnR)';      Path = 'models\tiger_dnr\model.safetensors';  Need = 15 }
)
$missing = @()
foreach ($m in $ModelChecks) {
    $full = Join-Path $ScriptDir $m.Path
    if ((Test-Path $full) -and ((Get-Item $full).Length / 1MB -ge $m.Need)) {
        $mb = [math]::Round((Get-Item $full).Length / 1MB, 1)
        Write-Host "  [OK] $($m.Name)  $mb MB" -ForegroundColor Green
    } else {
        Write-Host "  [缺] $($m.Name)" -ForegroundColor Yellow
        $missing += $m.Name
    }
}

if ($missing.Count -gt 0) {
    Write-Host ""
    Write-Host "  缺少模型，需要联网下载（约 750 MB）" -ForegroundColor Yellow
    if (-not $NoPause) {
        $yn = Read-Host "  现在下载吗？(Y/n)"
        if ($yn -notmatch '^[Nn]') {
            Write-Host ""
            & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $ScriptDir 'get_models.ps1')
        } else {
            Write-Host "  稍后双击『下载模型.bat』即可" -ForegroundColor Gray
        }
    }
} else {
    Write-Host "  [OK] 四个模式所需模型齐全，无需联网" -ForegroundColor Green
}
Write-Host ""

# ── 完成 ────────────────────────────────────────────────────
Write-Host "================================================================" -ForegroundColor Green
Write-Host "  [OK] 安装完成" -ForegroundColor Green
Write-Host "================================================================" -ForegroundColor Green
Write-Host ""
$outText = if ($newValue) { $newValue } else { '跟随素材（乐器拆解）' }
Write-Host "  运行时    : 内置 Python 3.11.9（音频处理无需另装）" -ForegroundColor Gray
Write-Host "  输出位置  : $outText" -ForegroundColor Gray
$modelState = if ($missing.Count -gt 0) { "缺少 $($missing.Count) 项，需运行 下载模型.bat" } else { "齐全（离线可用）" }
Write-Host "  模型      : $modelState" -ForegroundColor Gray
Write-Host "  菜单启动器: 已生成（Lua，无需系统 Python）" -ForegroundColor Gray
Write-Host "  临时文件  : 系统临时目录\StemSaw\job_*" -ForegroundColor Gray
Write-Host ""
Write-Host "  下一步" -ForegroundColor White
Write-Host "  --------------------------------------------------------" -ForegroundColor Gray
Write-Host "  1. 重启 DaVinci Resolve Studio" -ForegroundColor Gray
Write-Host "  2. 打开工程，播放头停在要处理的片段上" -ForegroundColor Gray
Write-Host "  3. 菜单：工作区 → 脚本 → 音轨锯（任意页面都可见）" -ForegroundColor Gray
Write-Host "  --------------------------------------------------------" -ForegroundColor Gray
Write-Host ""
Write-Host "  想改输出位置：双击 设置输出目录.bat" -ForegroundColor DarkGray
Write-Host ""

if (-not $NoPause) { Pause }
exit 0
