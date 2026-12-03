<#
.SYNOPSIS
    一键启动 Antigravity RP Studio（局域网/本机沉浸式角色扮演前端 + 额度监控 / 缓存护盾 / 压缩上下文 / OOC 导演台）。
.EXAMPLE
    .\start.ps1
    .\start.ps1 -Workspace "D:\my-rp" -Port 7681 -Password "yourpass"
#>
param(
    [int]$Port = 7681,
    [string]$HostAddr = "0.0.0.0",
    [string]$Username = "admin",
    [string]$Password = "",
    [string]$Workspace = ""
)

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ServerPy = Join-Path $ScriptDir "server.py"

if (-not (Test-Path $ServerPy)) {
    Write-Error "未找到 server.py：$ServerPy"
    exit 1
}

if ([string]::IsNullOrWhiteSpace($Workspace)) {
    $Workspace = Join-Path $ScriptDir "example-workspace"
}
if (-not (Test-Path $Workspace)) {
    New-Item -ItemType Directory -Force -Path $Workspace | Out-Null
}
$TargetWorkspace = (Resolve-Path $Workspace).Path

if ([string]::IsNullOrWhiteSpace($Password)) {
    $inputPwd = Read-Host "请设置访问密码（直接回车自动生成 6 位随机密码；输入 none 表示无密码仅本机）"
    if ($inputPwd -eq "none") {
        $Password = ""
        $HostAddr = "127.0.0.1"
    } elseif ([string]::IsNullOrWhiteSpace($inputPwd)) {
        $Password = -join ((48..57) | Get-Random -Count 6 | ForEach-Object { [char]$_ })
    } else {
        $Password = $inputPwd
    }
}

$LanIp = (Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
    Where-Object { $_.InterfaceAlias -notmatch 'Loopback|vEthernet' -and $_.IPAddress -notlike '169.254.*' } |
    Select-Object -First 1 -ExpandProperty IPAddress)

Write-Host ""
Write-Host "==============================================" -ForegroundColor Cyan
Write-Host "  Antigravity RP Studio 已准备就绪" -ForegroundColor Green
Write-Host "==============================================" -ForegroundColor Cyan
Write-Host "  本机访问地址 : http://127.0.0.1:${Port}" -ForegroundColor Yellow
if ($HostAddr -eq "0.0.0.0" -and $LanIp) {
    Write-Host "  手机局域网   : http://${LanIp}:${Port}" -ForegroundColor Yellow
}
if ($Password) {
    Write-Host "  登录账号密码 : ${Username} / ${Password}" -ForegroundColor White
} else {
    Write-Host "  访问鉴权     : 已关闭（仅监听 127.0.0.1）" -ForegroundColor DarkYellow
}
Write-Host "  当前工作区   : $TargetWorkspace" -ForegroundColor White
Write-Host "  按 Ctrl+C 可随时停止服务" -ForegroundColor DarkGray
Write-Host "==============================================" -ForegroundColor Cyan
Write-Host ""

$credArg = if ($Password) { "${Username}:${Password}" } else { "" }
python $ServerPy --host $HostAddr --port $Port --credential "$credArg" --workspace "$TargetWorkspace"
