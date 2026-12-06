# AIHUB 命令包装（Windows PowerShell）
#
# 作用只有一件事：让你在任意目录都能用 `aihub` 的子命令，
# 不必记 `cd backend; uv run aihub ...`。真正的逻辑全在 backend/app/cli.py 里，
# 这里不重复实现任何一步——Windows / Linux / macOS / 容器跑的是同一份代码。
#
# 用法：
#   .\scripts\aihub.ps1 init
#   .\scripts\aihub.ps1 doctor
#   .\scripts\aihub.ps1 reset-password admin
#   .\scripts\aihub.ps1 run --port 8092
#
# 若 PowerShell 拦执行策略，先运行：
#   Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass

#Requires -Version 5.1
[CmdletBinding()]
param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]] $Arguments
)

$ErrorActionPreference = 'Stop'

$repoRoot = Split-Path -Parent $PSScriptRoot
$backendDir = Join-Path $repoRoot 'backend'

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host '找不到 uv。安装：powershell -c "irm https://astral.sh/uv/install.ps1 | iex"' -ForegroundColor Red
    exit 1
}

Push-Location $backendDir
try {
    & uv run aihub @Arguments
    exit $LASTEXITCODE
}
finally {
    Pop-Location
}
