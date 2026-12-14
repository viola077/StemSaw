# ============================================================
#  StemSaw - 设置分轨输出目录
#  安装后想改输出位置时运行本脚本（运行插件时不会询问）
#  用法:
#    双击 设置输出目录.bat
#    或 powershell -ExecutionPolicy Bypass -File set_output_dir.ps1
#    或 set_output_dir.ps1 -OutputDir "D:\分轨输出"        （跳过询问）
#    或 set_output_dir.ps1 -Reset                          （改回跟随素材）
# ============================================================
param(
    [string]$OutputDir = '',
    [switch]$Reset,
    [switch]$NoPause
)

$ErrorActionPreference = 'Continue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::InputEncoding = [System.Text.Encoding]::UTF8

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$CfgPath = Join-Path $ScriptDir 'config.json'

Write-Host ""
Write-Host "================================================================" -ForegroundColor Magenta
Write-Host "  StemSaw - 分轨输出位置" -ForegroundColor White
Write-Host "================================================================" -ForegroundColor Gray
Write-Host ""

if (-not (Test-Path $CfgPath)) {
    Write-Host "  [FAIL] 找不到 config.json：$CfgPath" -ForegroundColor Red
    Write-Host "         请确认本脚本与 StemSaw 安装在同一目录。" -ForegroundColor Yellow
    if (-not $NoPause) { Pause }
    exit 1
}

# 读现有配置（保留其它键）
$cfg = $null
try {
    $cfg = Get-Content $CfgPath -Raw -Encoding UTF8 | ConvertFrom-Json
} catch {
    Write-Host "  [FAIL] config.json 解析失败：$_" -ForegroundColor Red
    if (-not $NoPause) { Pause }
    exit 1
}

$current = ''
if ($cfg.PSObject.Properties.Name -contains 'output_dir') {
    $current = [string]$cfg.output_dir
}

Write-Host "  当前设置: $(if ([string]::IsNullOrWhiteSpace($current)) { '跟随素材（在素材旁建『乐器拆解』文件夹）' } else { $current })" -ForegroundColor Gray
Write-Host ""
Write-Host "  直接回车        = 跟随素材（推荐，素材在哪结果就在旁边）" -ForegroundColor Gray
Write-Host "  输入一个路径    = 所有分轨统一放到该目录" -ForegroundColor Gray
if (-not $Reset -and -not $OutputDir) {
    Write-Host ""
    $answer = Read-Host "  新输出目录（回车=跟随素材）"
} else {
    $answer = $OutputDir
}

if ($Reset) { $answer = '' }

if ([string]::IsNullOrWhiteSpace($answer)) {
    $newValue = ''
    Write-Host ""
    Write-Host "  [OK] 已设为：跟随素材" -ForegroundColor Green
} else {
    $expanded = $answer.Trim().Trim('"')
    try {
        $full = [System.IO.Path]::GetFullPath($expanded)
    } catch {
        Write-Host "  [FAIL] 路径不合法：$expanded" -ForegroundColor Red
        if (-not $NoPause) { Pause }
        exit 1
    }
    try {
        New-Item -ItemType Directory -Path $full -Force -ErrorAction Stop | Out-Null
        $probe = Join-Path $full ('.write_test_' + [guid]::NewGuid().ToString('N').Substring(0, 8))
        Set-Content -Path $probe -Value 'x' -Encoding ASCII -ErrorAction Stop
        Remove-Item $probe -Force -ErrorAction SilentlyContinue
    } catch {
        Write-Host "  [FAIL] 该目录不可写：$full" -ForegroundColor Red
        Write-Host "         $($_.Exception.Message)" -ForegroundColor DarkGray
        if (-not $NoPause) { Pause }
        exit 1
    }
    $newValue = $full
    Write-Host ""
    Write-Host "  [OK] 已设为：$newValue" -ForegroundColor Green
}

# 写回 config.json（保留其它键，无 BOM）
$cfg | Add-Member -NotePropertyName 'output_dir' -NotePropertyValue $newValue -Force
$json = $cfg | ConvertTo-Json -Depth 8
[System.IO.File]::WriteAllText($CfgPath, $json, (New-Object System.Text.UTF8Encoding($false)))

Write-Host ""
Write-Host "  配置已保存: $CfgPath" -ForegroundColor Gray
Write-Host "  下次在达芬奇里运行 StemSaw 时生效，不会再询问。" -ForegroundColor Gray
Write-Host ""
if (-not $NoPause) { Pause }
exit 0
