# AIHUB —— 用 Windows 原生 nginx 托管前端（不装 Docker 的部署方式）
#
# 它做什么
# --------
#   1. 把 deploy/nginx/windows/nginx.conf 装到 <nginx>\conf\nginx.conf；
#   2. 把 deploy/nginx/conf.d/aihub.conf 装到 <nginx>\conf\conf.d\aihub.conf，
#      只替换平台相关的值：静态根（ui\dist 的绝对路径）、后端上游（127.0.0.1:8091）
#      与容器内的 mime.types 绝对路径；
#   3. 跑一次 nginx -t 校验语法，并打印启动 / 重载 / 停止命令。
#
# 它不做什么
# ----------
#   不启动、不停止 nginx（避免把进程留在后台），也不改防火墙。
#
# 用法
# ----
#   # 先把 nginx 官方 zip（如 nginx-1.30.8.zip）解压到任意目录，使 <该目录>\nginx.exe 存在。
#   # 在仓库根 .env 里填 NGINX_HOME（参考 .env.windows.example），例如：
#   #   NGINX_HOME=D:\nginx-1.30.8
#   # 命令行 -NginxHome 优先于 .env；两者都没有时脚本报错（不再读取系统环境变量）。
#
#   .\scripts\nginx-windows.ps1                             # 读根 .env 的 NGINX_HOME
#   .\scripts\nginx-windows.ps1 -NginxHome E:\tools\nginx   # 临时指定，覆盖 .env
#   .\scripts\nginx-windows.ps1 -AllowLoopback              # 允许用 localhost/127.0.0.1 访问（本机自测）
#
# 前置：先在仓库根执行 npm run build 产出 ui\dist；server 已启动并监听 8091。
#
# 若提示无法执行脚本：
#   Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass

#Requires -Version 5.1
[CmdletBinding()]
param(
    # 不写死目录：优先用 -NginxHome，其次用仓库根 .env 里的 NGINX_HOME。
    [string] $NginxHome = '',
    [string] $ServerHost = '127.0.0.1:8091',
    [switch] $AllowLoopback
)

$ErrorActionPreference = 'Stop'

$repoRoot = Split-Path -Parent $PSScriptRoot

# 读取根 .env 中指定键的值。处理 UTF-8 BOM、CRLF、首尾空白与成对引号，
# 避免 BOM 吞掉第一个变量或路径带引号被写进 nginx 配置。
function Get-DotEnvValue([string] $Path, [string] $Name) {
    if (-not (Test-Path $Path)) { return '' }
    $text = [IO.File]::ReadAllText($Path)
    if ($text.Length -gt 0 -and $text[0] -eq [char]0xFEFF) {
        $text = $text.Substring(1)
    }
    $found = ''
    foreach ($line in ($text -split "`r?`n")) {
        $trimmed = $line.Trim()
        if (-not $trimmed -or $trimmed.StartsWith('#')) { continue }
        $eq = $trimmed.IndexOf('=')
        if ($eq -lt 1) { continue }
        $key = $trimmed.Substring(0, $eq).Trim()
        if ($key -ne $Name) { continue }
        $value = $trimmed.Substring($eq + 1).Trim()
        if ($value.Length -ge 2) {
            $first = $value[0]
            $last = $value[$value.Length - 1]
            if (($first -eq '"' -and $last -eq '"') -or ($first -eq "'" -and $last -eq "'")) {
                $value = $value.Substring(1, $value.Length - 2)
            }
        }
        $found = $value
    }
    return $found
}

if ([string]::IsNullOrWhiteSpace($NginxHome)) {
    $NginxHome = Get-DotEnvValue (Join-Path $repoRoot '.env') 'NGINX_HOME'
}
if ([string]::IsNullOrWhiteSpace($NginxHome)) {
    throw @"
未指定 nginx 目录。二选一：
  1) 在仓库根 .env 里设置（推荐，参考 .env.windows.example）：
       NGINX_HOME=D:\nginx-1.30.8
  2) 本次显式传入：
       .\scripts\nginx-windows.ps1 -NginxHome D:\nginx-1.30.8
"@
}
# 统一成绝对路径：后面要把它写进 nginx 配置的 root，必须是不依赖 cwd 的绝对路径。
$NginxHome = [IO.Path]::GetFullPath($NginxHome)

$exe = Join-Path $NginxHome 'nginx.exe'

if (-not (Test-Path $exe)) {
    throw "找不到 $exe。请把 nginx 官方 zip（如 nginx-1.30.8.zip）解压到 NGINX_HOME 指向的目录，使 $exe 存在。"
}

$distDir = Join-Path $repoRoot 'ui\dist'
if (-not (Test-Path (Join-Path $distDir 'index.html'))) {
    Write-Host "[提示] $distDir\index.html 不存在，先执行 npm run build，否则站点会 404。" -ForegroundColor Yellow
}

$confDir = Join-Path $NginxHome 'conf'
$siteDir = Join-Path $confDir 'conf.d'
New-Item -ItemType Directory -Force -Path $siteDir | Out-Null

# ---- 1. 主配置 ----
Copy-Item (Join-Path $repoRoot 'deploy\nginx\windows\nginx.conf') (Join-Path $confDir 'nginx.conf') -Force
Write-Host "[ok] 主配置 -> $(Join-Path $confDir 'nginx.conf')"

# ---- 2. 站点配置（替换 root / upstream / mime.types）----
$site = Get-Content (Join-Path $repoRoot 'deploy\nginx\conf.d\aihub.conf') -Raw -Encoding UTF8
$rootAbs = $distDir -replace '\\', '/'
$site = $site -replace 'root /usr/share/nginx/html;', "root $rootAbs;"
$site = $site -replace 'server server:8091;', "server $ServerHost;"
# /assets 块里的 mime.types 是容器内的绝对路径，Windows 下换成 conf\mime.types 的绝对路径。
# 不能删这一行：该 location 自带 types 块会整体覆盖继承的类型表，删了 css/js 会变成
# application/octet-stream。
$mimeAbs = (Join-Path $confDir 'mime.types') -replace '\\', '/'
$site = $site -replace 'include /etc/nginx/mime.types;', "include $mimeAbs;"

# 锚点缺失时旧脚本会静默产出错误配置，这里显式失败并提示按当前 aihub.conf 更新脚本。
if ($site -match 'root /usr/share/nginx/html;' -or
    $site -match 'server server:8091;' -or
    $site -match 'include /etc/nginx/mime.types;') {
    throw '站点配置锚点未全部替换：deploy/nginx/conf.d/aihub.conf 结构已变化，请按当前配置更新 scripts/nginx-windows.ps1 的替换规则。'
}

if ($AllowLoopback) {
    # 站点配置默认拦截回环 Host（保证邮件里的链接是局域网地址）。本机自测时按需放行。
    $site = $site -replace '(?m)^(\s*)(if \(\$host = )', '$1#$2'
    Write-Host '[注意] 已放行 localhost / 127.0.0.1 访问（仅适合本机自测）。' -ForegroundColor Yellow
}

$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[IO.File]::WriteAllText((Join-Path $siteDir 'aihub.conf'), $site, $utf8NoBom)
Write-Host "[ok] 站点配置 -> $(Join-Path $siteDir 'aihub.conf')  (root=$rootAbs, upstream=$ServerHost)"

# ---- 3. 语法校验 ----
Push-Location $NginxHome
try {
    & $exe -t
    if ($LASTEXITCODE -ne 0) {
        throw "nginx -t 校验失败（退出码 $LASTEXITCODE），请按上面的报错修配置。"
    }
}
finally {
    Pop-Location
}

Write-Host ''
Write-Host '下一步：' -ForegroundColor Cyan
Write-Host "  启动  : cd $NginxHome; .\nginx.exe"
Write-Host '  重载  : .\nginx.exe -s reload'
Write-Host '  停止  : .\nginx.exe -s stop'
Write-Host "  访问  : http://<本机局域网IP>:8080   （后端需已监听 $ServerHost）"
