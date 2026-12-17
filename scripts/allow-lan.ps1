# AIHUB —— 放行局域网访问对外端口（Windows 宿主，一次性操作）
#
# 为什么需要它
# ------------
# Windows 防火墙按「网络配置文件」分表：域 / 专用 / 公用 是三张**独立**的规则表，
# 只放行其中一张，切到另一张网络时就访问不了。Docker Desktop 与 nginx 第一次监听
# 端口时，系统弹窗默认只勾了「公用网络」——于是把这台机器的网络改成「专用网络」后，
# 本机能打开 http://127.0.0.1:8080，别的设备却连不上。
#
# 本脚本建一条**按端口**匹配、覆盖三种配置文件的入站规则，所以：
#   - 与哪个进程监听无关（Docker 的 com.docker.backend、原生 nginx 都覆盖）；
#   - 专用 / 公用 都能访问，换网络不用再改。
#
# 用法（必须用**管理员**终端；脚本只做检查，不会自己提权）
# --------------------------------------------------------
#   .\scripts\allow-lan.ps1              # 从 .env 读取对外端口
#   .\scripts\allow-lan.ps1 -Port 9000   # 改了 AIHUB_PUBLIC_PORT 就跑对应端口
#   .\scripts\allow-lan.ps1 -Check       # 只看现状，不改
#   .\scripts\allow-lan.ps1 -Remove      # 撤销本脚本建的规则
#
# 它不改任何 AIHUB 配置，也不碰别的防火墙规则：只管理 DisplayName 为
# "AIHUB LAN <端口>" 的那一条。等价单行命令见 README「Windows 宿主放行 8080」。

#Requires -Version 5.1
[CmdletBinding()]
param(
    [ValidateRange(1,65535)] [int] $Port,
    [string] $DisplayName = '',
    [switch] $Remove,
    # 只读：打印当前规则与网络配置文件，不修改任何东西
    [switch] $Check
)

$ErrorActionPreference = 'Stop'

if (-not $PSBoundParameters.ContainsKey('Port')) {
    . (Join-Path $PSScriptRoot 'windows-env.ps1')
    $Port = Get-AihubPort (Join-Path (Split-Path -Parent $PSScriptRoot) '.env') 'AIHUB_PUBLIC_PORT' 8080
}

if ([string]::IsNullOrWhiteSpace($DisplayName)) {
    $DisplayName = "AIHUB LAN $Port"
}

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
$isAdmin = $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)

function Show-State {
    Write-Host ''
    Write-Host '网络配置文件（Private = 专用网络，Public = 公用网络）：' -ForegroundColor Cyan
    foreach ($profile in (Get-NetConnectionProfile)) {
        Write-Host ('  {0}  [{1}]  {2}' -f $profile.Name, $profile.InterfaceAlias, $profile.NetworkCategory)
    }

    Write-Host ''
    Write-Host ('规则「{0}」：' -f $DisplayName) -ForegroundColor Cyan
    $rule = Get-NetFirewallRule -DisplayName $DisplayName -ErrorAction SilentlyContinue
    if (-not $rule) {
        Write-Host '  不存在（其他设备可能连不上本机端口）' -ForegroundColor Yellow
        return
    }
    $portFilter = $rule | Get-NetFirewallPortFilter
    Write-Host ('  Enabled={0} Action={1} Profile={2} Port={3}' -f `
        $rule.Enabled, $rule.Action, $rule.Profile, ($portFilter.LocalPort -join ','))
    if ($rule.Profile -ne 'Any') {
        Write-Host '  注意：Profile 不是 Any，切到另一种网络时就会失效。' -ForegroundColor Yellow
    }
}

if ($Check) {
    Show-State
    return
}

if (-not $isAdmin) {
    Write-Host '需要管理员权限。请以管理员身份打开终端后重跑，或手动执行：' -ForegroundColor Yellow
    Write-Host ("  New-NetFirewallRule -DisplayName '{0}' -Direction Inbound -Action Allow -Protocol TCP -LocalPort {1} -Profile Any" -f $DisplayName, $Port)
    exit 1
}

$existing = Get-NetFirewallRule -DisplayName $DisplayName -ErrorAction SilentlyContinue

if ($Remove) {
    if (-not $existing) {
        Write-Host ('没有找到规则「{0}」，无需撤销。' -f $DisplayName) -ForegroundColor Yellow
    }
    else {
        Remove-NetFirewallRule -DisplayName $DisplayName
        Write-Host ('已撤销规则「{0}」。' -f $DisplayName) -ForegroundColor Green
    }
}
elseif ($existing) {
    # 已存在就只纠正属性：有人手工把 profile 改回「公用」时，这里能拉回来
    Set-NetFirewallRule -DisplayName $DisplayName -Enabled True -Action Allow -Profile Any -Direction Inbound
    Write-Host ('规则「{0}」已存在，已纠正为：启用 / 允许 / 覆盖专用+公用+域。' -f $DisplayName) -ForegroundColor Green
}
else {
    New-NetFirewallRule -DisplayName $DisplayName -Direction Inbound -Action Allow `
        -Protocol TCP -LocalPort $Port -Profile Any | Out-Null
    Write-Host ('已新建入站规则「{0}」：TCP {1}，覆盖专用+公用+域。' -f $DisplayName, $Port) -ForegroundColor Green
}

Show-State
Write-Host ''
Write-Host ('验证：用另一台设备打开 http://<本机IP>:{0}/api/health，返回 {{"status":"ok"}} 即通。' -f $Port) -ForegroundColor Cyan
Write-Host '注意 127.0.0.1 / localhost 会被站点配置挡成 404（刻意的），本机自测请用局域网 IP。'
