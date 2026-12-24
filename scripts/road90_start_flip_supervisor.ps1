# Research-only starter for the FLIP supervisor (command 90309). Single instance by verified process identity.
# Refuses to start when a live process runs research_road90_flip_supervisor.py from this worktree.
$ErrorActionPreference = "Stop"
$wt = "C:\Users\dj_he\kalshi-bot-dev\wt-pr21"
$py = "C:\Users\dj_he\kalshi-bot-dev\venv\Scripts\python.exe"
$script = Join-Path $wt "scripts\research_road90_flip_supervisor.py"
$home2 = Join-Path $env:USERPROFILE ".kalshi-research"
$logs = Join-Path $home2 "logs"
$lock = Join-Path $home2 "flip_supervisor_starter.lock"
New-Item -ItemType Directory -Force $logs | Out-Null
function Test-SupervisorRunning {
    $hits = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -and $_.CommandLine.Contains("research_road90_flip_supervisor.py") -and $_.CommandLine.Contains($wt) }
    return @($hits).Count -gt 0
}
if (Test-SupervisorRunning) { Write-Output "refused: FLIP supervisor already running"; exit 0 }
$mutex = New-Object System.Threading.Mutex($false, "Global\Road90FlipSupervisorStarter")
if (-not $mutex.WaitOne(0)) { Write-Output "refused: starter already in progress"; exit 0 }
try {
    if (Test-SupervisorRunning) { Write-Output "refused: FLIP supervisor already running"; exit 0 }
    $ts = (Get-Date).ToUniversalTime().ToString("o")
    Add-Content -Path (Join-Path $logs "flip_supervisor_starter.log") -Value "$ts start requested"
    $p = Start-Process -FilePath $py -ArgumentList "-u", $script -WorkingDirectory $wt -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $logs "flip_supervisor_startup.out") `
        -RedirectStandardError (Join-Path $logs "flip_supervisor_startup.err") -PassThru
    Set-Content -Path $lock -Value "$($p.Id)"
    Write-Output "started launcher pid $($p.Id)"
} finally { $mutex.ReleaseMutex(); $mutex.Dispose() }
