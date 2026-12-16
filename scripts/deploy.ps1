# AIHUB 一键部署（Windows PowerShell，原生运行）
#
# 适用于：把本项目直接跑在这台 Windows 机器上，用本机 PostgreSQL。
# 想要「一条命令起全部、不装 PostgreSQL」请走 Docker：
#   docker compose up -d --build          # 全栈
#
# 用法：
#   .\scripts\deploy.ps1                  # 首次部署：装依赖 → 建前端 → 初始化 → 启动
#   .\scripts\deploy.ps1 -SkipBuild       # 前端产物已是最新
#   .\scripts\deploy.ps1 -SkipInit        # 已初始化过，只启动
#   .\scripts\deploy.ps1 -Port 9000       # 换端口
#
# 若 PowerShell 拦执行策略：
#   Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass

#Requires -Version 5.1
[CmdletBinding()]
param(
    [switch] $SkipBuild,
    [switch] $SkipInit,
    [string] $ListenHost = '',
    [int] $Port = 0
)

$ErrorActionPreference = 'Stop'

$repoRoot = Split-Path -Parent $PSScriptRoot
$serverDir = Join-Path $repoRoot 'server'
$uiDir = Join-Path $repoRoot 'ui'

function Require-Command([string] $Name, [string] $Hint) {
    if (-not (Get-Command $Name -ErrorAction SilentlyContinue)) {
        Write-Host "缺少 $Name。$Hint" -ForegroundColor Red
        exit 1
    }
}

Require-Command 'uv' '安装：powershell -c "irm https://astral.sh/uv/install.ps1 | iex"'

# ---- 1. 配置文件 ----
$rootEnv = Join-Path $repoRoot '.env'
if (-not (Test-Path $rootEnv)) {
    Copy-Item (Join-Path $repoRoot '.env.windows.example') $rootEnv
    Write-Host "已从 .env.windows.example 生成 .env" -ForegroundColor Yellow
    Write-Host "请打开 $rootEnv，把 DATABASE_URL 的口令与 JWT_SECRET 里的 CHANGE_ME 换成真实值，然后重跑本脚本。" -ForegroundColor Yellow
    exit 1
}

# ---- 2. 前端产物 ----
if (-not $SkipBuild) {
    Require-Command 'npm' '前端构建需要 Node 22+'
    $dist = Join-Path $uiDir 'dist\index.html'
    if (-not (Test-Path $dist)) {
        Write-Host '构建前端产物…' -ForegroundColor Cyan
        Push-Location $uiDir
        try {
            npm run build
            if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        }
        finally { Pop-Location }
    }
    else {
        Write-Host "跳过前端构建（已存在 $dist）。要强制重建请删掉 dist 后重跑。" -ForegroundColor DarkGray
    }
}

# ---- 3. 后端依赖 ----
Write-Host '同步后端依赖…' -ForegroundColor Cyan
Push-Location $serverDir
try {
    & uv sync --extra train
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    # ---- 4. 初始化（幂等：已建过的库会跳过迁移；不建管理员）----
    if (-not $SkipInit) {
        Write-Host '初始化：建目录 → 迁移（不建管理员；首个管理员用 uv run aihub createsuperuser 创建）' -ForegroundColor Cyan
        & uv run aihub init
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }

    # ---- 5. 启动 ----
    $runArgs = @('run')
    if ($ListenHost) { $runArgs += @('--host', $ListenHost) }
    if ($Port -gt 0) { $runArgs += @('--port', [string]$Port) }
    Write-Host ('启动：uv run aihub ' + ($runArgs -join ' ')) -ForegroundColor Cyan
    & uv run aihub @runArgs
    exit $LASTEXITCODE
}
finally {
    Pop-Location
}
