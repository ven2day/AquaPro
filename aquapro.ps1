<#
.SYNOPSIS
    Single script to start, stop, restart, check status, or view logs for AquaPro (Backend + Frontend).

.EXAMPLE
    .\aquapro.ps1 start
    .\aquapro.ps1 stop
    .\aquapro.ps1 restart
    .\aquapro.ps1 status
    .\aquapro.ps1 logs
#>
param(
    [Parameter(Position = 0)]
    [ValidateSet("start", "stop", "restart", "status", "logs")]
    [string]$Action = "start",
    [int]$BackendPort = 8000,
    [int]$FrontendPort = 3000,
    [switch]$NoBrowser
)

$ErrorActionPreference = "Stop"
$RootDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$StateDir = Join-Path $RootDir ".aquapro_run"
$PidFile = Join-Path $StateDir "pids.json"
$BackendOut = Join-Path $StateDir "backend.out.log"
$BackendErr = Join-Path $StateDir "backend.err.log"
$FrontendOut = Join-Path $StateDir "frontend.out.log"
$FrontendErr = Join-Path $StateDir "frontend.err.log"

$PythonExe = Join-Path $RootDir ".venv\Scripts\python.exe"
$FrontendDir = Join-Path $RootDir "frontend"

function Get-LanIPv4 {
    try {
        $ip = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
            Where-Object {
                $_.IPAddress -notlike "127.*" -and
                $_.IPAddress -notlike "169.254.*" -and
                $_.PrefixOrigin -ne "WellKnown"
            } |
            Sort-Object InterfaceMetric |
            Select-Object -First 1 -ExpandProperty IPAddress
        return $ip
    } catch {
        return $null
    }
}

function Stop-ProcessTree([int]$ProcessId) {
    if ($ProcessId -le 0) { return }
    try {
        & taskkill.exe /PID $ProcessId /T /F 2>$null | Out-Null
    } catch {}
}

function Free-Port([int]$Port) {
    $conns = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
    if ($conns) {
        $pids = $conns | Select-Object -ExpandProperty OwningProcess -Unique
        foreach ($procId in $pids) {
            if ($procId -gt 0) {
                Write-Host "[stop] Freeing port $Port (PID $procId)..." -ForegroundColor Yellow
                Stop-ProcessTree $procId
            }
        }
        Start-Sleep -Milliseconds 600
    }
}

function Stop-AquaPro {
    if (Test-Path $PidFile) {
        try {
            $data = Get-Content $PidFile -Raw | ConvertFrom-Json
            if ($data.backend_pid) { Stop-ProcessTree ([int]$data.backend_pid) }
            if ($data.frontend_pid) { Stop-ProcessTree ([int]$data.frontend_pid) }
        } catch {}
        Remove-Item $PidFile -Force -ErrorAction SilentlyContinue
    }
    Free-Port $BackendPort
    Free-Port $FrontendPort
    Write-Host "[ok] AquaPro backend and frontend stopped." -ForegroundColor Green
}

function Wait-Http([string]$Url, [int]$TimeoutSec = 45) {
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $deadline) {
        try {
            $resp = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 2
            if ($resp.StatusCode -ge 200 -and $resp.StatusCode -lt 500) {
                return $true
            }
        } catch {}
        Start-Sleep -Milliseconds 500
    }
    return $false
}

function Start-AquaPro {
    if (-not (Test-Path $PythonExe)) {
        throw "Python venv not found at $PythonExe. Run 'uv venv .venv' and install dependencies first."
    }
    if (-not (Test-Path (Join-Path $FrontendDir "node_modules"))) {
        Write-Host "[setup] Installing frontend dependencies..." -ForegroundColor Cyan
        Push-Location $FrontendDir
        npm install --no-audit --no-fund
        Pop-Location
    }

    New-Item -ItemType Directory -Force -Path $StateDir | Out-Null
    Stop-AquaPro

    $lanIp = Get-LanIPv4
    if ($lanIp) {
        $allowedHosts = if ($env:TRADINGAGENTS_ALLOWED_HOSTS) { "$($env:TRADINGAGENTS_ALLOWED_HOSTS),$lanIp" } else { $lanIp }
        $corsOrigins = if ($env:CORS_ORIGINS) { "$($env:CORS_ORIGINS),http://${lanIp}:${FrontendPort}" } else { "http://${lanIp}:${FrontendPort}" }
        $env:TRADINGAGENTS_ALLOWED_HOSTS = $allowedHosts
        $env:CORS_ORIGINS = $corsOrigins
        $env:NEXT_ALLOWED_DEV_ORIGINS = $lanIp
    }

    Write-Host "[start] Launching AquaPro Backend on :$BackendPort..." -ForegroundColor Cyan
    $backendProc = Start-Process -FilePath $PythonExe `
        -ArgumentList "-m", "uvicorn", "backend.app:app", "--host", "0.0.0.0", "--port", "$BackendPort" `
        -WorkingDirectory $RootDir `
        -RedirectStandardOutput $BackendOut `
        -RedirectStandardError $BackendErr `
        -WindowStyle Hidden `
        -PassThru

    Write-Host "[start] Launching AquaPro Frontend on :$FrontendPort..." -ForegroundColor Cyan
    $cmdExe = $env:ComSpec
    $frontendProc = Start-Process -FilePath $cmdExe `
        -ArgumentList "/c", "npm run dev -- --hostname 0.0.0.0 --port $FrontendPort" `
        -WorkingDirectory $FrontendDir `
        -RedirectStandardOutput $FrontendOut `
        -RedirectStandardError $FrontendErr `
        -WindowStyle Hidden `
        -PassThru

    @{
        backend_pid = $backendProc.Id
        frontend_pid = $frontendProc.Id
        backend_port = $BackendPort
        frontend_port = $FrontendPort
        lan_ip = $lanIp
        started_at = (Get-Date).ToString("o")
    } | ConvertTo-Json | Set-Content -Path $PidFile -Encoding UTF8

    $beOk = Wait-Http "http://127.0.0.1:${BackendPort}/api/health" 45
    $feOk = Wait-Http "http://127.0.0.1:${FrontendPort}" 45

    if ($beOk) {
        Write-Host "[ok] Backend healthy:  http://localhost:$BackendPort/api/health" -ForegroundColor Green
    } else {
        Write-Host "[warn] Backend did not respond within 45s. Check logs: .\aquapro.ps1 logs" -ForegroundColor Red
    }

    if ($feOk) {
        Write-Host "[ok] Frontend ready:   http://localhost:$FrontendPort" -ForegroundColor Green
        if ($lanIp) {
            Write-Host "[ok] Network URL:      http://${lanIp}:$FrontendPort" -ForegroundColor Green
        }
    } else {
        Write-Host "[warn] Frontend did not respond within 45s. Check logs: .\aquapro.ps1 logs" -ForegroundColor Red
    }

    if (-not $NoBrowser -and $feOk) {
        Start-Process "http://localhost:$FrontendPort"
    }
}

function Show-Status {
    $be = Get-NetTCPConnection -LocalPort $BackendPort -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    $fe = Get-NetTCPConnection -LocalPort $FrontendPort -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    Write-Host ("Backend  (:{0}): {1}" -f $BackendPort, $(if ($be) { "RUNNING (PID $($be.OwningProcess))" } else { "STOPPED" }))
    Write-Host ("Frontend (:{0}): {1}" -f $FrontendPort, $(if ($fe) { "RUNNING (PID $($fe.OwningProcess))" } else { "STOPPED" }))
}

function Show-Logs {
    foreach ($f in @($BackendOut, $BackendErr, $FrontendOut, $FrontendErr)) {
        if (Test-Path $f) {
            Write-Host "=== $(Split-Path -Leaf $f) ===" -ForegroundColor Cyan
            Get-Content $f -Tail 25
        }
    }
}

switch ($Action) {
    "start"   { Start-AquaPro }
    "stop"    { Stop-AquaPro }
    "restart" { Stop-AquaPro; Start-AquaPro }
    "status"  { Show-Status }
    "logs"    { Show-Logs }
}
