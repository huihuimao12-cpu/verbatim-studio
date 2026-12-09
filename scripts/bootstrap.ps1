<#
.SYNOPSIS
    声稿 Verbatim Studio 智能运行环境检测与自动补装引导脚本。
.DESCRIPTION
    1. 优先复用已有就绪环境（.venv 或 .runtime），已有则瞬间跳过。
    2. 检测本机是否安装兼容 Python 3.10~3.12（自动跳过 Windows 应用商店假占位符）：
       - 已有：直接复用本机 Python 创建隔离 .venv，省去下载 Python。
       - 没有：自动下载官方 Windows 便携版 Python 3.12.10（约 11 MB，内置官方/国内双镜像兜底），
               免管理员权限解压至 .runtime\python 并自举 pip。
    3. 自动调用 nvidia-smi 探测 NVIDIA 独显与驱动版本：
       - 有支持 CUDA 12 的独显（驱动 >= 525）：默认安装 CUDA 加速依赖（用户也可按需改选 CPU 轻量版）。
       - 无独显或旧驱动：自动安装精简 CPU 轻量版（省去约 1.25 GB 无用 CUDA 库）。
    4. 安装后校验核心模块导入成功才写入 .installed 标记，彻底避免半成品虚拟环境卡死。
#>

param(
    [switch]$Auto,
    [ValidateSet("auto", "cpu", "cuda")]
    [string]$Mode = "auto",
    [switch]$ForcePortablePython,
    [string]$AppRootOverride = ""
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$AppRoot = if ($AppRootOverride) { (Resolve-Path $AppRootOverride).Path } else { Split-Path -Parent $PSScriptRoot }
$VenvDir = Join-Path $AppRoot ".venv"
$RuntimeDir = Join-Path $AppRoot ".runtime\python"
$VenvMarker = Join-Path $VenvDir ".installed"
$RuntimeMarker = Join-Path $RuntimeDir ".installed"

# 检查目录是否可写，只读目录回退至 LocalAppData
$StorageRoot = $AppRoot
try {
    $probeDir = Join-Path $AppRoot ".temp"
    New-Item -ItemType Directory -Force -Path $probeDir | Out-Null
    $probeFile = Join-Path $probeDir ".write_test"
    Set-Content -Path $probeFile -Value "ok" -Encoding UTF8
    Remove-Item $probeFile -Force -ErrorAction SilentlyContinue
} catch {
    $StorageRoot = Join-Path $env:LOCALAPPDATA "VerbatimStudio"
    New-Item -ItemType Directory -Force -Path $StorageRoot | Out-Null
}

$TempDir = Join-Path $StorageRoot ".temp"
$ModelsHub = Join-Path $StorageRoot "models\hub"
New-Item -ItemType Directory -Force -Path $TempDir, $ModelsHub | Out-Null

$env:TEMP = $TempDir
$env:TMP = $TempDir
$env:PIP_CACHE_DIR = Join-Path $TempDir "pip-cache"
$env:HF_HOME = Join-Path $StorageRoot "models"
$env:HF_HUB_CACHE = $ModelsHub
$env:HUGGINGFACE_HUB_CACHE = $ModelsHub

Write-Host ""
Write-Host "==========================================================" -ForegroundColor DarkYellow
Write-Host "   声稿 · Verbatim Studio  智能环境检测与自动配置向导" -ForegroundColor White
Write-Host "==========================================================" -ForegroundColor DarkYellow
Write-Host ""

# 快速检测：已有完整就绪环境直接返回
if ((Test-Path (Join-Path $VenvDir "Scripts\python.exe")) -and (Test-Path $VenvMarker)) {
    Write-Host "[OK] 检测到已就绪虚拟环境 (.venv)，跳过安装。" -ForegroundColor Green
    exit 0
}
if ((Test-Path (Join-Path $RuntimeDir "python.exe")) -and (Test-Path $RuntimeMarker)) {
    Write-Host "[OK] 检测到已就绪便携环境 (.runtime)，跳过安装。" -ForegroundColor Green
    exit 0
}

function Download-WithFallback {
    param(
        [string[]]$Urls,
        [string]$OutFile,
        [string]$Label
    )
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    foreach ($url in $Urls) {
        try {
            Write-Host "  -> 正在下载 $Label ($url) ..." -ForegroundColor Cyan
            $prevProgress = $ProgressPreference
            $ProgressPreference = "SilentlyContinue"
            Invoke-WebRequest -Uri $url -OutFile $OutFile -TimeoutSec 60 -UseBasicParsing
            $ProgressPreference = $prevProgress
            if ((Test-Path $OutFile) -and ((Get-Item $OutFile).Length -gt 10240)) {
                return $true
            }
        } catch {
            $ProgressPreference = "Continue"
            Write-Host "     当前源不可用，尝试切换备用镜像源..." -ForegroundColor DarkGray
        }
    }
    return $false
}

function Find-SystemPython {
    $candidates = New-Object System.Collections.Generic.List[string]

    # 1. 优先尝试 Windows py 启动器
    if (Get-Command py -ErrorAction SilentlyContinue) {
        foreach ($ver in @("-3.12", "-3.11", "-3.10")) {
            try {
                $exe = & py $ver -c "import sys; print(sys.executable)" 2>$null
                if ($LASTEXITCODE -eq 0 -and $exe -and (Test-Path $exe.Trim())) {
                    $candidates.Add($exe.Trim())
                }
            } catch {}
        }
    }

    # 2. 检查 PATH 中的 python.exe（严格排除 WindowsApps 商店假占位符）
    try {
        Get-Command python -All -ErrorAction SilentlyContinue | ForEach-Object {
            if ($_.Source -and $_.Source -notlike "*WindowsApps*" -and (Test-Path $_.Source)) {
                $candidates.Add($_.Source)
            }
        }
    } catch {}

    # 3. 常见本机默认安装路径
    $commonPaths = @(
        "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python310\python.exe",
        "C:\Python312\python.exe",
        "C:\Python311\python.exe",
        "C:\Python310\python.exe"
    )
    foreach ($cp in $commonPaths) {
        if (Test-Path $cp) { $candidates.Add($cp) }
    }

    $seen = @{}
    foreach ($cand in $candidates) {
        $norm = $cand.ToLowerInvariant()
        if ($seen.ContainsKey($norm)) { continue }
        $seen[$norm] = $true
        try {
            $out = & $cand -c "import sys, venv; v = sys.version_info[:2]; assert (3, 10) <= v <= (3, 12); print(f'{v[0]}.{v[1]}.{sys.version_info[2]}')" 2>$null
            if ($LASTEXITCODE -eq 0 -and $out) {
                return @{ Exe = $cand; Version = $out.Trim() }
            }
        } catch {}
    }
    return $null
}

# ==========================================================
# 步骤 1：检测本机 Python，缺失时自动下载便携版 Python 3.12
# ==========================================================
Write-Host "[1/3] 正在检测本机 Python (3.10 ~ 3.12) 运行环境..." -ForegroundColor White

$sysPy = if ($ForcePortablePython) { $null } else { Find-SystemPython }
$TargetPython = ""
$MarkerFile = ""

if ($null -ne $sysPy) {
    Write-Host "  ✓ 检测到本机已有 Python $($sysPy.Version)：$($sysPy.Exe)" -ForegroundColor Green
    Write-Host "    已跳过 Python 安装，正在创建独立虚拟环境 (.venv)..." -ForegroundColor Gray

    if (-not (Test-Path (Join-Path $VenvDir "Scripts\python.exe"))) {
        & $sysPy.Exe -m venv $VenvDir
        if ($LASTEXITCODE -ne 0) {
            throw "创建虚拟环境失败，请检查磁盘空间或杀毒软件拦截。"
        }
    }
    $TargetPython = Join-Path $VenvDir "Scripts\python.exe"
    $MarkerFile = $VenvMarker
} else {
    Write-Host "  ! 未检测到兼容的 Python 3.10~3.12，将自动安装独立便携版 Python 3.12.10（约 11 MB）..." -ForegroundColor Yellow
    Write-Host "    （无需管理员权限，不修改系统 PATH，删除文件夹即可彻底卸载）" -ForegroundColor DarkGray

    New-Item -ItemType Directory -Force -Path $RuntimeDir | Out-Null

    if (-not (Test-Path (Join-Path $RuntimeDir "python.exe"))) {
        $pyZip = Join-Path $TempDir "python-3.12.10-embed-amd64.zip"
        $pyUrls = @(
            "https://registry.npmmirror.com/-/binary/python/3.12.10/python-3.12.10-embed-amd64.zip",
            "https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip"
        )
        $ok = Download-WithFallback -Urls $pyUrls -OutFile $pyZip -Label "Python 3.12.10 便携运行库"
        if (-not $ok) {
            throw "无法下载 Python 3.12.10 便携版，请检查网络连接后重试，或手动安装 Python 3.12。"
        }
        Write-Host "  -> 正在解压便携版 Python 至 .runtime\python ..." -ForegroundColor Cyan
        Expand-Archive -Path $pyZip -DestinationPath $RuntimeDir -Force
        Remove-Item $pyZip -Force -ErrorAction SilentlyContinue
    }

    # 启用 site-packages 并把应用根目录加入模块搜索路径
    $pthFile = Join-Path $RuntimeDir "python312._pth"
    if (Test-Path $pthFile) {
        $pthContent = @(
            "python312.zip",
            ".",
            "..\..",
            "Lib\site-packages",
            "import site"
        ) -join "`r`n"
        Set-Content -Path $pthFile -Value $pthContent -Encoding ASCII
    }

    $TargetPython = Join-Path $RuntimeDir "python.exe"
    $MarkerFile = $RuntimeMarker

    # 自举安装 pip
    $hasPip = $false
    try {
        & $TargetPython -m pip --version 2>$null | Out-Null
        if ($LASTEXITCODE -eq 0) { $hasPip = $true }
    } catch {}

    if (-not $hasPip) {
        $getPip = Join-Path $TempDir "get-pip.py"
        $pipUrls = @(
            "https://bootstrap.pypa.io/get-pip.py",
            "https://mirrors.aliyun.com/pypi/get-pip.py"
        )
        $okPip = Download-WithFallback -Urls $pipUrls -OutFile $getPip -Label "pip 引导脚本"
        if (-not $okPip) {
            throw "无法下载 get-pip.py，请检查网络连接后重试。"
        }
        Write-Host "  -> 正在为便携版 Python 初始化 pip..." -ForegroundColor Cyan
        & $TargetPython $getPip --no-warn-script-location --no-cache-dir -i https://pypi.tuna.tsinghua.edu.cn/simple
        if ($LASTEXITCODE -ne 0) {
            & $TargetPython $getPip --no-warn-script-location --no-cache-dir
            if ($LASTEXITCODE -ne 0) {
                throw "初始化 pip 失败，请检查网络或代理设置后重试。"
            }
        }
        Remove-Item $getPip -Force -ErrorAction SilentlyContinue
    }
    Write-Host "  ✓ 便携版 Python 3.12.10 已就绪。" -ForegroundColor Green
}

# ==========================================================
# 步骤 2：自动探测 NVIDIA 独显，匹配最合适的依赖清单
# ==========================================================
Write-Host ""
Write-Host "[2/3] 正在探测本地硬件加速能力..." -ForegroundColor White

$gpuInfo = $null
try {
    $smi = & nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader 2>$null
    if ($LASTEXITCODE -eq 0 -and $smi) {
        $line = ($smi | Select-Object -First 1).ToString().Trim()
        $parts = $line -split ","
        if ($parts.Count -ge 3) {
            $drvMajor = 0
            if ($parts[2].Trim() -match "^(\d+)") { $drvMajor = [int]$Matches[1] }
            $gpuInfo = @{
                Name = $parts[0].Trim()
                Vram = $parts[1].Trim()
                Driver = $parts[2].Trim()
                SupportsCuda12 = ($drvMajor -ge 525)
            }
        }
    }
} catch {}

$selectedMode = $Mode
if ($selectedMode -eq "auto") {
    if ($null -ne $gpuInfo -and $gpuInfo.SupportsCuda12) {
        Write-Host "  ✓ 检测到 NVIDIA 显卡：$($gpuInfo.Name)（显存 $($gpuInfo.Vram)，驱动 $($gpuInfo.Driver)）" -ForegroundColor Green
        if ($Auto) {
            $selectedMode = "cuda"
        } else {
            Write-Host ""
            Write-Host "  请选择要安装的依赖版本：" -ForegroundColor White
            Write-Host "    [1] NVIDIA 显卡加速版（推荐，需多下载约 1.25 GB CUDA 运行库，转写速度提升 15~30 倍）" -ForegroundColor Cyan
            Write-Host "    [2] CPU 通用轻量版（仅下载约 220 MB，安装最快，适合轻度使用）" -ForegroundColor Gray
            $choice = Read-Host "  请输入选项编号并回车（默认 1）"
            if ($choice -eq "2") { $selectedMode = "cpu" } else { $selectedMode = "cuda" }
        }
    } else {
        if ($null -ne $gpuInfo) {
            Write-Host "  ! 检测到 NVIDIA 显卡但驱动版本较旧（$($gpuInfo.Driver) < 525），已自动选择 CPU 通用轻量版。" -ForegroundColor Yellow
        } else {
            Write-Host "  • 未检测到 NVIDIA 独立显卡，已自动选择 CPU 通用轻量版（免下载 1.25 GB 无用 CUDA 库）。" -ForegroundColor Cyan
        }
        $selectedMode = "cpu"
    }
}

$ReqFile = if ($selectedMode -eq "cuda") {
    Join-Path $AppRoot "requirements-cuda.txt"
} else {
    Join-Path $AppRoot "requirements-cpu.txt"
}
if (-not (Test-Path $ReqFile)) {
    $ReqFile = Join-Path $AppRoot "requirements.txt"
}

# ==========================================================
# 步骤 3：安装依赖包（支持国内镜像自动兜底）并验证导入
# ==========================================================
Write-Host ""
Write-Host "[3/3] 正在安装运行依赖（模式：$($selectedMode.ToUpper())，首次运行请耐心等待）..." -ForegroundColor White

$pipArgsBase = @("-m", "pip", "install", "--no-cache-dir", "--no-warn-script-location", "-r", $ReqFile)

# 优先使用清华 PyPI 镜像加快国内安装速度，失败则自动回退官方 PyPI 源
$installOk = $false
$mirrors = @(
    @{ Name = "清华 PyPI 镜像源"; Extra = @("-i", "https://pypi.tuna.tsinghua.edu.cn/simple", "--trusted-host", "pypi.tuna.tsinghua.edu.cn") },
    @{ Name = "PyPI 官方源"; Extra = @() }
)

foreach ($m in $mirrors) {
    Write-Host "  -> 尝试通过 $($m.Name) 安装依赖..." -ForegroundColor Cyan
    $fullArgs = $pipArgsBase + $m.Extra
    & $TargetPython @fullArgs
    if ($LASTEXITCODE -eq 0) {
        $installOk = $true
        break
    }
    Write-Host "     $($m.Name) 安装未成功，正在自动切换备用源重试..." -ForegroundColor Yellow
}

if (-not $installOk) {
    throw "依赖安装失败，请检查网络或代理设置后重新双击 run.bat 重试。"
}

Write-Host "  -> 正在校验核心模块完整性..." -ForegroundColor Cyan
& $TargetPython -c "import PySide6.QtWidgets, faster_whisper, docx, imageio_ffmpeg, numpy; print('ALL_IMPORTS_OK')"
if ($LASTEXITCODE -ne 0) {
    throw "核心依赖校验未通过，请重新运行 run.bat 修复环境。"
}

# 全部通过后才写入完成标记
Set-Content -Path $MarkerFile -Value "mode=$selectedMode;python=$TargetPython;installed_at=$(Get-Date -Format o)" -Encoding UTF8
Write-Host ""
Write-Host "✓ 环境配置全部完成！正在启动 声稿 Verbatim Studio..." -ForegroundColor Green
exit 0
