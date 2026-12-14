# ============================================================
#  StemSaw v4.17 - 模型下载器
#  模型体积大，不随安装包分发；首次使用前运行本脚本下载。
#  用法:  右键 -> 使用 PowerShell 运行
#         或  powershell -ExecutionPolicy Bypass -File get_models.ps1
#  可选:  -Only scnet        只下小的（12.9 MB）
#         -Only bsr          只下大的（721 MB）
# ============================================================
param(
    [ValidateSet('all', 'scnet', 'bsr', 'tiger')]
    [string]$Only = 'all'
)

$ErrorActionPreference = 'Stop'
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ModelDir  = Join-Path $ScriptDir 'models'
New-Item -ItemType Directory -Path $ModelDir -Force | Out-Null

# 模型清单：文件名 / 大小 / SHA256 / 下载地址（GitHub 原址，脚本自动套镜像加速）
$Models = @(
    @{
        Name  = 'scnet_int8_dml.onnx'
        Id    = 'scnet'
        Desc  = 'SCNet 4 声部（快速/高品质模式）'
        Bytes = 12907957
        Sha   = '86c35a1f513de688149d5a36c16a0bb1c67c60dcdfa01563ffda7e73708676db'
        Url   = 'https://github.com/tucktuckg00se/intersect-stem-models/releases/download/v0.2.1/scnet_int8_dml.onnx'
    },
    @{
        Name  = 'bs_roformer_sw_6stem_dml.onnx'
        Id    = 'bsr'
        Desc  = 'BS-RoFormer 人声专用（人声分离模式）'
        Bytes = 756271929
        Sha   = '4ceeb595ba701e2ac2bda758c5333ed9736e27644259aa4d77f924aceead26ac'
        Url   = 'https://github.com/tucktuckg00se/intersect-stem-models/releases/download/v0.2.2/bs_roformer_sw_6stem_dml.onnx'
    }
)

function Get-ViaMirror {
    param($Url, $Dest, $Bytes)
    # 直连慢，先试镜像；都失败再直连
    $candidates = @(
        ('https://ghfast.top/' + $Url),
        ('https://gh-proxy.com/' + $Url),
        $Url
    )
    foreach ($u in $candidates) {
        Write-Host "    尝试: $u" -ForegroundColor DarkGray
        & curl.exe -sS -L --fail --retry 5 --retry-all-errors --connect-timeout 20 `
            --speed-time 120 --speed-limit 2048 -C - -o $Dest $u 2>$null
        if (Test-Path $Dest) {
            if ($Bytes -le 0) { return $true }
            if ((Get-Item $Dest).Length -eq $Bytes) { return $true }
        }
        Write-Host "    失败，换下一个地址…" -ForegroundColor Yellow
    }
    return $false
}

Write-Host ""
Write-Host "================================================================" -ForegroundColor Magenta
Write-Host "  StemSaw v4.17 - 模型下载" -ForegroundColor White
Write-Host "  目标目录: $ModelDir" -ForegroundColor Gray
Write-Host "================================================================" -ForegroundColor Magenta
Write-Host ""

foreach ($m in $Models) {
    if ($Only -ne 'all' -and $Only -ne $m.Id) { continue }

    $dest = Join-Path $ModelDir $m.Name
    Write-Host "[$($m.Id)] $($m.Desc)" -ForegroundColor Cyan
    Write-Host "   文件: $($m.Name)  ($([math]::Round($m.Bytes/1MB,1)) MB)"

    if (Test-Path $dest) {
        $len = (Get-Item $dest).Length
        if ($len -eq $m.Bytes) {
            $h = (Get-FileHash $dest -Algorithm SHA256).Hash.ToLower()
            if ($h -eq $m.Sha) { Write-Host "   已存在且校验通过，跳过" -ForegroundColor Green; continue }
        }
        Write-Host "   已存在但校验不符，重新下载" -ForegroundColor Yellow
        Remove-Item $dest -Force
    }

    $t0 = Get-Date
    $ok = Get-ViaMirror -Url $m.Url -Dest $dest -Bytes $m.Bytes
    if (-not $ok) {
        Write-Host "   [FAIL] 下载失败。请手动下载后放到:" -ForegroundColor Red
        Write-Host "          $dest" -ForegroundColor Red
        Write-Host "          地址: $($m.Url)" -ForegroundColor Red
        continue
    }

    $h = (Get-FileHash $dest -Algorithm SHA256).Hash.ToLower()
    if ($h -eq $m.Sha) {
        $sec = [math]::Round(((Get-Date) - $t0).TotalSeconds, 1)
        Write-Host "   [OK] 校验通过  耗时 ${sec}s" -ForegroundColor Green
    } else {
        Write-Host "   [FAIL] SHA256 不符！文件可能损坏或被篡改，已删除" -ForegroundColor Red
        Write-Host "          实际: $h" -ForegroundColor DarkGray
        Remove-Item $dest -Force
    }
    Write-Host ""
}

Write-Host "================================================================" -ForegroundColor Magenta
Write-Host ""
# ─── 影视三轨：TIGER-DnR（16 MB 权重 + MIT 代码）──────────
if ($Only -eq 'all' -or $Only -eq 'tiger') {
    $tgDir  = Join-Path $ModelDir 'tiger_dnr'
    $tgCode = Join-Path $tgDir 'code\look2hear'
    New-Item -ItemType Directory -Path (Join-Path $tgCode 'models') -Force | Out-Null
    New-Item -ItemType Directory -Path (Join-Path $tgCode 'layers') -Force | Out-Null

    $HF  = 'https://hf-mirror.com/JusperLee/TIGER-DnR/resolve/main/'
    $REV = '9f18d4a10a7137e1ce8052cfb62215179f1287b6'
    $RAW = "https://ghfast.top/https://github.com/JusperLee/TIGER/raw/$REV/"

    Write-Host "[tiger] TIGER-DnR 影视三轨（对白/音乐/音效，约 16 MB）" -ForegroundColor Cyan

    $tgJobs = @(
        @{ u = $HF + 'model.safetensors'; p = (Join-Path $tgDir 'model.safetensors');
           sha = 'dd1c696e72f6adea0085ef1af640882a8260519ad666422835e387a5b4abdd2a' },
        @{ u = $HF + 'config.json'; p = (Join-Path $tgDir 'config.json'); sha = $null },
        @{ u = $RAW + 'look2hear/__init__.py';               p = (Join-Path $tgCode '__init__.py'); sha = $null },
        @{ u = $RAW + 'look2hear/models/__init__.py';        p = (Join-Path $tgCode 'models\__init__.py'); sha = $null },
        @{ u = $RAW + 'look2hear/models/tiger_dnr.py';       p = (Join-Path $tgCode 'models\tiger_dnr.py'); sha = $null },
        @{ u = $RAW + 'look2hear/models/base_model.py';      p = (Join-Path $tgCode 'models\base_model.py'); sha = $null },
        @{ u = $RAW + 'look2hear/layers/__init__.py';        p = (Join-Path $tgCode 'layers\__init__.py'); sha = $null },
        @{ u = $RAW + 'look2hear/layers/activations.py';     p = (Join-Path $tgCode 'layers\activations.py'); sha = $null },
        @{ u = $RAW + 'look2hear/layers/normalizations.py';  p = (Join-Path $tgCode 'layers\normalizations.py'); sha = $null }
    )

    foreach ($j in $tgJobs) {
        $name = Split-Path $j.p -Leaf
        if (Test-Path $j.p) {
            if (-not $j.sha) { Write-Host "   已存在，跳过 $name" -ForegroundColor Green; continue }
            if ((Get-FileHash $j.p -Algorithm SHA256).Hash.ToLower() -eq $j.sha) {
                Write-Host "   已存在且校验通过，跳过 $name" -ForegroundColor Green; continue
            }
            Remove-Item $j.p -Force
        }
        & curl.exe -sS -L --fail --retry 10 --retry-all-errors --connect-timeout 20 --speed-time 90 --speed-limit 1024 -C - -o $j.p $j.u 2>$null
        if (-not (Test-Path $j.p)) {
            Write-Host "   [FAIL] $name 下载失败：$($j.u)" -ForegroundColor Red
            continue
        }
        if ($j.sha) {
            if ((Get-FileHash $j.p -Algorithm SHA256).Hash.ToLower() -eq $j.sha) {
                Write-Host "   [OK] $name 校验通过" -ForegroundColor Green
            } else {
                Write-Host "   [FAIL] $name SHA256 不符，已删除" -ForegroundColor Red
                Remove-Item $j.p -Force
            }
        } else {
            Write-Host "   [OK] $name" -ForegroundColor Green
        }
    }
    Write-Host ""
    Remove-Item (Join-Path $tgCode 'models\__pycache__') -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host "================================================================" -ForegroundColor Magenta
Write-Host "  完成后启动 DaVinci Resolve，工作区 -> 脚本 -> StemSaw" -ForegroundColor White
Write-Host "================================================================" -ForegroundColor Magenta
Write-Host ""