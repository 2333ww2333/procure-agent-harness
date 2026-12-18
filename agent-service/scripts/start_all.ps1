# Procure Agent Harness 一键启动（PowerShell 5.1+）
# 用法：powershell -ExecutionPolicy Bypass -File agent-service\scripts\start_all.ps1
# 顺序：MongoDB -> mock_biz(:8081) -> mcp_server(:9000) -> web_main(:8000) -> frontend(:3000)
# 每个服务起在独立 PowerShell 窗口，端口健康检查通过后才拉起下一个；已在运行的端口自动跳过（可重复执行）。

$ErrorActionPreference = "Stop"

$serviceDir  = Split-Path -Parent $PSScriptRoot   # agent-service
$root        = Split-Path -Parent $serviceDir     # 项目根目录
$frontendDir = Join-Path $root "frontend"

if (-not (Test-Path (Join-Path $serviceDir ".env"))) {
    Write-Host "[FAIL] 缺少 agent-service\.env —— 先按 README 复制 .env.example 并填 DEEPSEEK_API_KEY"
    exit 1
}

function Test-PortListening([int]$port) {
    $c = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
    return $null -ne $c
}

function Wait-Port([int]$port, [string]$name, [int]$seconds = 90) {
    $deadline = (Get-Date).AddSeconds($seconds)
    while ((Get-Date) -lt $deadline) {
        if (Test-PortListening $port) {
            Write-Host "[OK] $name :$port 就绪"
            return $true
        }
        Start-Sleep -Seconds 2
    }
    Write-Host "[FAIL] $name :$port 在 $seconds 秒内未就绪，请查看对应窗口里的报错"
    return $false
}

function Start-ServiceWindow([string]$workDir, [string]$cmd) {
    # 清除代理变量：DeepSeek 是国内服务可直连，若继承系统代理（Clash 等）
    # 而代理抖动，LLM 调用会间歇性 502（表现为"服务内部错误: Connection error"）
    Start-Process powershell -ArgumentList "-NoExit", "-Command", "cd '$workDir'; `$env:HTTP_PROXY=''; `$env:HTTPS_PROXY=''; `$env:http_proxy=''; `$env:https_proxy=''; $cmd"
}

# ---- 1/5 MongoDB ----
if (Test-PortListening 27017) {
    Write-Host "[SKIP] MongoDB :27017 已在运行"
} else {
    Write-Host "==> [1/5] MongoDB (docker compose)"
    Push-Location $serviceDir
    docker compose up -d
    Pop-Location
    if (-not (Wait-Port 27017 "MongoDB" 60)) { exit 1 }
}

# ---- 2/5 mock_biz ----
if (Test-PortListening 8081) {
    Write-Host "[SKIP] mock_biz :8081 已在运行"
} else {
    Write-Host "==> [2/5] mock_biz :8081"
    Start-ServiceWindow $serviceDir "uv run python -m deploy.mock_biz"
    if (-not (Wait-Port 8081 "mock_biz")) { exit 1 }
}

# ---- 3/5 mcp_server ----
if (Test-PortListening 9000) {
    Write-Host "[SKIP] mcp_server :9000 已在运行"
} else {
    Write-Host "==> [3/5] mcp_server :9000"
    Start-ServiceWindow $serviceDir "uv run python -m src.mcp_server.server_main"
    if (-not (Wait-Port 9000 "mcp_server")) { exit 1 }
}

# ---- 4/5 web_main ----
if (Test-PortListening 8000) {
    Write-Host "[SKIP] web_main :8000 已在运行"
} else {
    Write-Host "==> [4/5] web_main :8000"
    Start-ServiceWindow $serviceDir "uv run python -m src.api_view.web_main"
    if (-not (Wait-Port 8000 "web_main")) { exit 1 }
}

# ---- 5/5 frontend ----
if (Test-PortListening 3000) {
    Write-Host "[SKIP] frontend :3000 已在运行"
} else {
    Write-Host "==> [5/5] frontend :3000"
    Start-ServiceWindow $frontendDir "npm run dev"
    if (-not (Wait-Port 3000 "frontend" 180)) { exit 1 }
}

Write-Host ""
Write-Host "全部就绪。浏览器打开 http://localhost:3000 开始使用"
Write-Host "停止：powershell -ExecutionPolicy Bypass -File agent-service\scripts\stop_all.ps1"
