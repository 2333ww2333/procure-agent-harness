# Procure Agent Harness 一键停止（PowerShell 5.1+）
# 用法：powershell -ExecutionPolicy Bypass -File agent-service\scripts\stop_all.ps1
# 顺序：frontend(:3000) -> web_main(:8000) -> mcp_server(:9000) -> mock_biz(:8081) -> MongoDB
# MongoDB 走 docker compose stop，数据保留；彻底清库见 17 章第六节。

$serviceDir = Split-Path -Parent $PSScriptRoot   # agent-service

foreach ($port in 3000, 8000, 9000, 8081) {
    $conns = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
    foreach ($c in $conns) {
        $proc = Get-Process -Id $c.OwningProcess -ErrorAction SilentlyContinue
        if ($proc -and $proc.ProcessName -notlike "*docker*") {
            Write-Host "[STOP] :$port  $($proc.ProcessName) (PID $($proc.Id))"
            Stop-Process -Id $proc.Id -Force -Confirm:$false
        }
    }
}

Write-Host "==> MongoDB (docker compose stop)"
Push-Location $serviceDir
docker compose stop
Pop-Location

Write-Host "已全部停止。重新启动：powershell -ExecutionPolicy Bypass -File agent-service\scripts\start_all.ps1"
